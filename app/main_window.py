from typing import Any, Dict, List, Optional

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import CacheDB
from app.catalog_tab import CatalogTab
from app.config import AppConfig
from app.employee_tab import EmployeeTab
from app.info_dialog import InfoDialog
from app.paths import get_icon_png
from app.print_dialog import PrintPreviewDialog
from app.settings_dialog import SettingsDialog
from app.sheets_api import SheetsClient
from app.themes import get_theme_palette
from app.updater import UpdateCheckerThread, apply_update_and_restart
from app.version import APP_NAME, APP_VERSION
from app.widgets import (
    WEAR_LABELS,
    get_row_status_icon,
    make_color_dot_icon,
    setup_persistent_header,
)


class GlobalSearchModel(QAbstractTableModel):
    HEADERS = ["Файл", "Лист", "Организация", "Картридж", "№", "Вып. работа", "Мастер", "Дата", "Сост. / !"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: List[Dict[str, Any]] = []

    def set_rows(self, rows: List[Dict[str, Any]]) -> None:
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def all_rows(self) -> List[Dict[str, Any]]:
        return list(self._rows)

    def row_at(self, row: int) -> Optional[Dict[str, Any]]:
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def rowCount(self, parent=QModelIndex()) -> int:
        return len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self.HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        rec = self._rows[index.row()]
        col = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            org = str(rec.get("org", ""))
            org_disp = "Физ. лицо (фл)" if org.lower() == "фл" else org
            mapping = (
                rec.get("file_name", ""),
                rec.get("sheet_name", ""),
                org_disp,
                rec.get("cartridge", ""),
                rec.get("number", ""),
                rec.get("work", ""),
                rec.get("master", ""),
                rec.get("date_str", ""),
                "",
            )
            return mapping[col]

        if role == Qt.ItemDataRole.DecorationRole and col == 8:
            return get_row_status_icon(
                int(rec.get("wear") or 0),
                bool(str(rec.get("comment") or "").strip()),
                bool(rec.get("pending")),
            )

        if role == Qt.ItemDataRole.BackgroundRole and col == 2 and rec.get("billed"):
            return QBrush(QColor("#92D050"))

        if role == Qt.ItemDataRole.TextAlignmentRole and col in (0, 1, 4, 6, 7):
            return int(Qt.AlignmentFlag.AlignCenter)

        if role == Qt.ItemDataRole.ToolTipRole:
            parts = []
            wear = int(rec.get("wear") or 0)
            if wear in (1, 2, 3):
                parts.append(f"Износ: {WEAR_LABELS[wear]}")
            comment = str(rec.get("comment") or "").strip()
            if comment:
                parts.append(f"! Важно для клиента: {comment}")
            if rec.get("pending"):
                parts.append("Ожидает отправки в Google (офлайн-очередь)")
            if parts:
                return "\n".join(parts)

        return None


class SyncWorker(QThread):
    progress = Signal(str)
    finished_ok = Signal(str, bool)  # (message, is_online)
    failed = Signal(str, bool)  # (error, is_offline_likely)

    def __init__(
        self,
        sheets: SheetsClient,
        config: AppConfig,
        cache_db: CacheDB,
        target_file_id: str = "",
        include_archives: bool = False,
        only_flush_queue: bool = False,
    ):
        super().__init__()
        self.sheets = sheets
        self.config = config
        self.cache_db = cache_db
        self.target_file_id = target_file_id
        self.include_archives = include_archives
        self.only_flush_queue = only_flush_queue

    def run(self) -> None:
        try:
            tables = self.config.get_tables()
            if not tables:
                self.finished_ok.emit("Подключите Google Таблицу в Настройках", True)
                return

            # Step 1: Always flush offline queue first!
            flushed, remaining, err = self.sheets.flush_pending_ops(self.cache_db)
            if remaining > 0:
                self.failed.emit(err or "Нет связи с Google", True)
                return

            if self.only_flush_queue:
                msg = f"Отправлено из очереди: {flushed}" if flushed else "Онлайн — все данные синхронизированы"
                self.finished_ok.emit(msg, True)
                return

            active_year = str(self.config.get("active_year", "2027"))
            main_tbl = self.config.get_main_table()
            if main_tbl and not self.target_file_id:
                self.progress.emit("Синхронизация общих справочников...")
                self.sheets.sync_shared_lists(main_tbl, push_local=False)

                # Replenish local unique number pool if low (< 5)
                if len(self.config.get_reserved_numbers()) < 5:
                    self.progress.emit("Бронирование локального запаса номеров...")
                    b_size = int(self.config.get("counter_block_size", 15))
                    master = str(self.config.get("current_master", "Костя"))
                    s_num, e_num = self.sheets.reserve_number_block(main_tbl, master=master, block_size=b_size)
                    self.config.add_reserved_block(s_num, e_num)

            active_total = 0
            archive_total = 0
            for tbl in tables:
                if self.target_file_id and tbl["spreadsheet_id"] != self.target_file_id:
                    continue
                self.progress.emit(f"Синхронизация «{tbl['name']}» → {active_year}...")
                active_total += self.sheets.sync_active_sheet(tbl, self.cache_db, active_year)
                if self.include_archives:
                    archive_total += self.sheets.sync_archives(
                        tbl,
                        self.cache_db,
                        active_year=active_year,
                        force=False,
                        progress_cb=self.progress.emit,
                    )

            if self.include_archives:
                msg = f"Готово! Активный год: {active_total}, архивов: {archive_total}"
            elif flushed > 0:
                msg = f"Отправлено из очереди: {flushed}, синхронизировано ({active_year}): {active_total}"
            else:
                msg = f"Синхронизировано ({active_year}): {active_total} записей"
            self.finished_ok.emit(msg, True)
        except Exception as exc:
            self.failed.emit(str(exc), True)


class ReserveNumbersWorker(QThread):
    finished_ok = Signal(int, int)
    failed = Signal(str)

    def __init__(self, sheets: SheetsClient, config: AppConfig):
        super().__init__()
        self.sheets = sheets
        self.config = config

    def run(self) -> None:
        try:
            main_tbl = self.config.get_main_table()
            if not main_tbl:
                return
            b_size = int(self.config.get("counter_block_size", 15))
            master = str(self.config.get("current_master", "Костя"))
            s_num, e_num = self.sheets.reserve_number_block(main_tbl, master=master, block_size=b_size)
            self.config.add_reserved_block(s_num, e_num)
            self.finished_ok.emit(s_num, e_num)
        except Exception as exc:
            self.failed.emit(str(exc))


class PushListsWorker(QThread):
    def __init__(self, sheets: SheetsClient, main_table: Dict[str, Any]):
        super().__init__()
        self.sheets = sheets
        self.main_table = main_table

    def run(self) -> None:
        try:
            self.sheets.sync_shared_lists(self.main_table, push_local=True)
        except Exception:
            pass


class MainWindow(QMainWindow):
    def __init__(self, config: AppConfig, cache_db: CacheDB, sheets: SheetsClient):
        super().__init__()
        self.config = config
        self.cache_db = cache_db
        self.sheets = sheets
        self.employee_tabs: Dict[str, EmployeeTab] = {}
        self._workers: List[QThread] = []
        self._sync_busy: bool = False
        self._is_online: bool = True
        self._pending_update_path: str = ""

        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        self._restore_window_geometry()
        icon_path = get_icon_png()
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        self._search_debounce = QTimer(self)
        self._search_debounce.setSingleShot(True)
        self._search_debounce.setInterval(180)
        self._search_debounce.timeout.connect(self._run_search)

        self._build_ui()
        self._rebuild_tabs()
        self._refresh_filter_combos()
        self._run_search()
        self._update_status_indicators()

        # Silent GitHub Releases updater
        self._start_update_check()

        # Background periodic sync + offline queue retry
        interval_ms = max(15, int(config.get("sync_interval_sec", 40))) * 1000
        self._bg_timer = QTimer(self)
        self._bg_timer.timeout.connect(self._on_background_tick)
        self._bg_timer.start(interval_ms)

        if self.config.get_tables() and self.config.resolve_credentials_path().exists():
            QTimer.singleShot(450, lambda: self._start_sync(include_archives=False))

    def _restore_window_geometry(self) -> None:
        geom = self.config.get("window_geometry") or {}
        w = int(geom.get("width") or 1260)
        h = int(geom.get("height") or 780)
        self.resize(max(920, w), max(600, h))
        if geom.get("maximized"):
            self.setWindowState(Qt.WindowState.WindowMaximized)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setSpacing(6)
        root.setContentsMargins(10, 8, 10, 6)

        # ---- Silent Update Ready Banner ----
        self.update_banner = QFrame()
        self.update_banner.setObjectName("UpdateBanner")
        self.update_banner.setVisible(False)
        ub_lay = QHBoxLayout(self.update_banner)
        ub_lay.setContentsMargins(12, 6, 12, 6)
        self.update_label = QLabel("")
        self.update_label.setStyleSheet("font-weight: 600; color: #145A32;")
        btn_apply_upd = QPushButton("Перезапустить и обновиться")
        btn_apply_upd.setObjectName("PrimaryBtn")
        btn_apply_upd.clicked.connect(self._apply_update)
        ub_lay.addWidget(self.update_label, 1)
        ub_lay.addWidget(btn_apply_upd)
        root.addWidget(self.update_banner)

        # ---- Compact Top Bar (Brand + Online/Offline Pill + Top-Right Master & Tools) ----
        header_card = QFrame()
        header_card.setObjectName("HeaderCard")
        hdr_lay = QHBoxLayout(header_card)
        hdr_lay.setContentsMargins(12, 7, 12, 7)
        hdr_lay.setSpacing(10)

        lbl_title = QLabel(f"{APP_NAME}")
        lbl_title.setStyleSheet("font-size: 16px; font-weight: 700; color: #145A32;")
        lbl_ver = QLabel(f"v{APP_VERSION}")
        lbl_ver.setStyleSheet("font-size: 11px; color: #566573; padding-top: 3px;")
        hdr_lay.addWidget(lbl_title)
        hdr_lay.addWidget(lbl_ver)
        hdr_lay.addSpacing(8)

        # Online / Offline + Queue Indicator Button (click forces retry)
        self.btn_conn_status = QPushButton("● Онлайн")
        self.btn_conn_status.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_conn_status.setToolTip("Нажмите для немедленной синхронизации и отправки очереди")
        self.btn_conn_status.clicked.connect(lambda: self._start_sync(include_archives=False))
        hdr_lay.addWidget(self.btn_conn_status)

        hdr_lay.addStretch()

        self.btn_sync_archives = QPushButton("Загрузить архивы")
        self.btn_sync_archives.setToolTip("Скачать старые листы (2006, 2015, 2023...) в локальный кэш")
        self.btn_sync_archives.clicked.connect(self._prompt_load_archives)

        self.btn_settings = QPushButton("Настройки")
        self.btn_settings.clicked.connect(self._open_settings)

        # Master selector pinned cleanly to the far right
        hdr_lay.addWidget(self.btn_sync_archives)
        hdr_lay.addWidget(self.btn_settings)
        hdr_lay.addSpacing(10)
        hdr_lay.addWidget(QLabel("Мастер:"))
        self.master_combo = QComboBox()
        self.master_combo.setMinimumWidth(105)
        self._populate_masters()
        self.master_combo.currentTextChanged.connect(self._on_master_changed)
        btn_add_master = QPushButton("+")
        btn_add_master.setProperty("smallBtn", True)
        btn_add_master.setFixedSize(28, 28)
        btn_add_master.setToolTip("Добавить сотрудника")
        btn_add_master.clicked.connect(self._add_master_inline)
        hdr_lay.addWidget(self.master_combo)
        hdr_lay.addWidget(btn_add_master)

        root.addWidget(header_card)

        # ---- Setup Notice Banner ----
        self.setup_banner = QFrame()
        self.setup_banner.setObjectName("SetupBanner")
        sb_lay = QHBoxLayout(self.setup_banner)
        sb_lay.setContentsMargins(12, 7, 12, 7)
        sb_lbl = QLabel(
            "Для начала работы нажмите <b>«Настройки»</b>, проверьте ключ <b>credentials.json</b> "
            "и добавьте ссылки на Google Таблицы сотрудников."
        )
        btn_go_setup = QPushButton("Открыть настройки")
        btn_go_setup.setObjectName("PrimaryBtn")
        btn_go_setup.clicked.connect(self._open_settings)
        sb_lay.addWidget(sb_lbl, 1)
        sb_lay.addWidget(btn_go_setup)
        root.addWidget(self.setup_banner)

        # ==================== UNIFIED TAB WIDGET ====================
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(False)
        root.addWidget(self.tabs, 1)

        # Tab 0: Global Search Page (built once, kept permanently at index 0)
        self.search_page = self._build_search_tab()
        self.catalog_tab = CatalogTab(self.cache_db)
        self.catalog_tab.catalog_changed.connect(self._on_catalog_changed)

        # ---- Status bar ----
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFixedWidth(130)
        self.progress_bar.setVisible(False)
        self.status_stats_label = QLabel("")
        self.statusBar().addPermanentWidget(self.status_stats_label)
        self.statusBar().addPermanentWidget(self.progress_bar)

    def _build_search_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)

        search_row = QHBoxLayout()
        search_row.setSpacing(6)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "Сквозной поиск по всем файлам и годам: № картриджа, организация, модель, работа или дата..."
        )
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumHeight(32)
        self.search_edit.textChanged.connect(lambda _: self._search_debounce.start())

        self.file_filter_combo = QComboBox()
        self.file_filter_combo.setMinimumWidth(115)
        self.file_filter_combo.currentIndexChanged.connect(self._run_search)

        self.sheet_filter_combo = QComboBox()
        self.sheet_filter_combo.setMinimumWidth(90)
        self.sheet_filter_combo.currentIndexChanged.connect(self._run_search)

        self.chk_only_unbilled = QCheckBox("Без счёта")
        self.chk_only_unbilled.toggled.connect(self._run_search)

        self.chk_only_comments = QCheckBox("С !")
        self.chk_only_comments.toggled.connect(self._run_search)

        btn_info = QPushButton("ℹ Инфо")
        btn_info.clicked.connect(self._open_selected_search_info)

        btn_print = QPushButton("Печать / PDF")
        btn_print.clicked.connect(self._print_search_results)

        search_row.addWidget(self.search_edit, 1)
        search_row.addWidget(QLabel("Файл:"))
        search_row.addWidget(self.file_filter_combo)
        search_row.addWidget(QLabel("Лист:"))
        search_row.addWidget(self.sheet_filter_combo)
        search_row.addWidget(self.chk_only_unbilled)
        search_row.addWidget(self.chk_only_comments)
        search_row.addWidget(btn_info)
        search_row.addWidget(btn_print)
        lay.addLayout(search_row)

        self.search_model = GlobalSearchModel(self)
        self.search_table = QTableView()
        self.search_table.setModel(self.search_model)
        self.search_table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.search_table.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.search_table.setAlternatingRowColors(True)
        self.search_table.verticalHeader().setDefaultSectionSize(28)
        self.search_table.verticalHeader().setVisible(False)
        self.search_table.clicked.connect(self._on_search_cell_clicked)
        self.search_table.doubleClicked.connect(self._on_search_double_click)

        setup_persistent_header(
            self.search_table.horizontalHeader(),
            self.config,
            table_key="global_search_table",
            default_widths=[90, 70, 260, 160, 80, 250, 90, 95, 100],
        )

        lay.addWidget(self.search_table, 1)
        return page

    def _populate_masters(self) -> None:
        cur = str(self.config.get("current_master", "Костя"))
        self.master_combo.blockSignals(True)
        self.master_combo.clear()
        self.master_combo.addItems(list(self.config.get("masters") or ["Костя", "Дэн"]))
        idx = self.master_combo.findText(cur)
        if idx >= 0:
            self.master_combo.setCurrentIndex(idx)
        self.master_combo.blockSignals(False)

    def _on_master_changed(self, text: str) -> None:
        clean = (text or "").strip()
        if clean:
            self.config.set("current_master", clean)

    def _add_master_inline(self) -> None:
        name, ok = QInputDialog.getText(self, "Новый сотрудник", "Имя сотрудника:")
        if ok and name.strip():
            self.config.add_unique_list_item("masters", name.strip())
            self._populate_masters()
            self.master_combo.setCurrentText(name.strip())
            self._push_lists_async()

    def _rebuild_tabs(self) -> None:
        prev_tab_text = self.tabs.tabText(self.tabs.currentIndex()) if self.tabs.count() > 0 else ""

        # Detach permanent pages safely before clearing
        while self.tabs.count():
            self.tabs.removeTab(0)

        for old_tab in self.employee_tabs.values():
            old_tab.deleteLater()
        self.employee_tabs.clear()

        tables = self.config.get_tables()
        self.setup_banner.setVisible(
            (len(tables) == 0) or (not self.config.resolve_credentials_path().exists())
        )

        # 1. Global Search Tab
        self.tabs.addTab(self.search_page, "Поиск по всей базе")

        # 2. Employee Tabs with pastel dot icons
        for tbl in tables:
            pal = get_theme_palette(tbl.get("theme", "mint"), tbl.get("custom_color", ""))
            emp_tab = EmployeeTab(tbl, self.config, self.cache_db)
            emp_tab.request_flush_queue.connect(lambda: self._start_sync(only_flush_queue=True))
            emp_tab.request_sync_table.connect(lambda sid: self._start_sync(target_file_id=sid))
            emp_tab.request_reserve_numbers.connect(self._reserve_numbers_async)
            emp_tab.request_push_lists.connect(self._push_lists_async)
            emp_tab.request_global_history.connect(self._jump_to_global_history)
            emp_tab.data_changed.connect(self._on_any_data_changed)
            self.employee_tabs[tbl["spreadsheet_id"]] = emp_tab
            self.tabs.addTab(emp_tab, make_color_dot_icon(pal["dot"], size=11), tbl["name"])

        # 3. Models & Orgs Catalog Tab
        self.tabs.addTab(self.catalog_tab, "База моделей и фирм")

        # Restore previously active tab or focus first employee tab if tables exist
        restored = False
        if prev_tab_text:
            for i in range(self.tabs.count()):
                if self.tabs.tabText(i) == prev_tab_text:
                    self.tabs.setCurrentIndex(i)
                    restored = True
                    break
        if not restored and len(tables) > 0:
            self.tabs.setCurrentIndex(1)

    def _on_any_data_changed(self) -> None:
        self._refresh_filter_combos()
        self._run_search()
        self.catalog_tab.refresh_all()
        self._update_status_indicators()

    def _on_catalog_changed(self) -> None:
        for tab in self.employee_tabs.values():
            tab.reload_autocomplete()

    def _refresh_filter_combos(self) -> None:
        cur_file = self.file_filter_combo.currentData()
        self.file_filter_combo.blockSignals(True)
        self.file_filter_combo.clear()
        self.file_filter_combo.addItem("Все файлы", "")
        for tbl in self.config.get_tables():
            self.file_filter_combo.addItem(tbl["name"], tbl["spreadsheet_id"])
        idx = self.file_filter_combo.findData(cur_file)
        if idx >= 0:
            self.file_filter_combo.setCurrentIndex(idx)
        self.file_filter_combo.blockSignals(False)

        cur_sheet = self.sheet_filter_combo.currentData()
        self.sheet_filter_combo.blockSignals(True)
        self.sheet_filter_combo.clear()
        self.sheet_filter_combo.addItem("Все годы", "")
        for s in self.cache_db.get_distinct_sheets():
            self.sheet_filter_combo.addItem(s, s)
        idx_s = self.sheet_filter_combo.findData(cur_sheet)
        if idx_s >= 0:
            self.sheet_filter_combo.setCurrentIndex(idx_s)
        self.sheet_filter_combo.blockSignals(False)

    def _run_search(self) -> None:
        rows, total = self.cache_db.search_records(
            query=self.search_edit.text(),
            file_id=str(self.file_filter_combo.currentData() or ""),
            sheet_name=str(self.sheet_filter_combo.currentData() or ""),
            only_comments=self.chk_only_comments.isChecked(),
            only_unbilled=self.chk_only_unbilled.isChecked(),
            limit=1500,
        )
        self.search_model.set_rows(rows)
        if total > len(rows):
            self.statusBar().showMessage(
                f"Показано {len(rows)} из {total:,} найденных записей".replace(",", " ")
            )
        else:
            self.statusBar().showMessage(f"Найдено записей: {total:,}".replace(",", " "))

    def _update_status_indicators(self) -> None:
        st = self.cache_db.get_stats()
        pending = st["pending"]
        reserve = len(self.config.get_reserved_numbers())

        if not self._is_online or pending > 0:
            if not self._is_online and pending > 0:
                txt = f"● Офлайн • в очереди: {pending}"
            elif not self._is_online:
                txt = "● Офлайн"
            else:
                txt = f"● Отправка очереди: {pending}"
            self.btn_conn_status.setText(txt)
            self.btn_conn_status.setStyleSheet(
                "QPushButton { background: #FEF5E7; color: #B9770E; border: 1.5px solid #F5B041; "
                "font-weight: 700; padding: 4px 10px; border-radius: 12px; }"
                "QPushButton:hover { background: #FDEBD0; }"
            )
        else:
            self.btn_conn_status.setText("● Онлайн")
            self.btn_conn_status.setStyleSheet(
                "QPushButton { background: #EAFAF1; color: #145A32; border: 1px solid #82E0AA; "
                "font-weight: 600; padding: 4px 10px; border-radius: 12px; }"
                "QPushButton:hover { background: #D4EFDF; }"
            )

        self.status_stats_label.setText(
            f"В базе: {st['total']:,} (активных: {st['active']:,}, архив: {st['archive']:,})  |  "
            f"Запас №: {reserve}  |  Синхр.: {st['last_sync']}".replace(",", " ")
        )
        for tab in self.employee_tabs.values():
            tab.update_reserve_badge()

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self.config, self.sheets, parent=self)
        if dlg.exec():
            self._populate_masters()
            self._rebuild_tabs()
            self._refresh_filter_combos()
            self._update_status_indicators()
            if self.config.get_tables() and self.config.resolve_credentials_path().exists():
                self._start_sync(include_archives=False)

    def _prompt_load_archives(self) -> None:
        if not self.config.get_tables():
            QMessageBox.warning(self, "Нет таблиц", "Сначала подключите таблицы в Настройках.")
            return
        reply = QMessageBox.question(
            self,
            "Загрузка архивов",
            "Загрузить все старые листы (2006, 2015, 2023...) из подключённых Google Таблиц в локальный кэш?\n\n"
            "Уже скачанные листы будут пропущены. Первичная загрузка 150+ тыс. строк занимает около 1–2 минут.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._start_sync(include_archives=True)

    def _on_background_tick(self) -> None:
        if not self.config.get_tables() or not self.config.resolve_credentials_path().exists():
            return
        self._start_sync(include_archives=False, silent=True)

    def _start_sync(
        self,
        target_file_id: str = "",
        include_archives: bool = False,
        only_flush_queue: bool = False,
        silent: bool = False,
    ) -> None:
        if self._sync_busy:
            return
        self._sync_busy = True
        self.btn_sync_archives.setEnabled(False)
        if not silent:
            self.progress_bar.setVisible(True)

        worker = SyncWorker(
            self.sheets,
            self.config,
            self.cache_db,
            target_file_id=target_file_id,
            include_archives=include_archives,
            only_flush_queue=only_flush_queue,
        )
        worker.progress.connect(self.statusBar().showMessage)
        worker.finished_ok.connect(lambda msg, online: self._on_sync_done(msg, online))
        worker.failed.connect(lambda err, offline: self._on_sync_error(err, offline, silent=silent))
        self._track_worker(worker)
        worker.start()

    def _on_sync_done(self, msg: str, online: bool) -> None:
        self._sync_busy = False
        self._is_online = online
        self.btn_sync_archives.setEnabled(True)
        self.progress_bar.setVisible(False)
        self._populate_masters()
        self._refresh_filter_combos()
        self._run_search()
        self.catalog_tab.refresh_all()
        for tab in self.employee_tabs.values():
            tab.reload_autocomplete()
            tab.refresh_sheet_combo()
            tab.reload_table(scroll_to_bottom=False)
        self._update_status_indicators()
        self.statusBar().showMessage(msg)

    def _on_sync_error(self, err: str, offline_likely: bool, silent: bool = False) -> None:
        self._sync_busy = False
        self._is_online = not offline_likely
        self.btn_sync_archives.setEnabled(True)
        self.progress_bar.setVisible(False)
        self._update_status_indicators()
        short_err = (err or "Нет связи с Google").splitlines()[0]
        self.statusBar().showMessage(f"Офлайн / ошибка связи: {short_err}")
        if not silent and self.cache_db.count_pending_ops() == 0:
            QMessageBox.warning(
                self,
                "Нет связи с Google",
                f"Не удалось связаться с Google Таблицей (программа продолжает работать в офлайн-режиме):\n\n{err}",
            )

    def _reserve_numbers_async(self) -> None:
        if not self.config.get_main_table():
            return
        w = ReserveNumbersWorker(self.sheets, self.config)
        w.finished_ok.connect(self._on_reserve_done)
        w.failed.connect(lambda _err: self._on_reserve_failed())
        self._track_worker(w)
        w.start()

    def _on_reserve_done(self, start_n: int, end_n: int) -> None:
        self._is_online = True
        self._update_status_indicators()
        self.statusBar().showMessage(f"Забронирован запас номеров: {start_n}–{end_n}")

    def _on_reserve_failed(self) -> None:
        self._is_online = False
        self._update_status_indicators()

    def _push_lists_async(self) -> None:
        main_tbl = self.config.get_main_table()
        if not main_tbl:
            return
        w = PushListsWorker(self.sheets, main_tbl)
        self._track_worker(w)
        w.start()

    def _jump_to_global_history(self, number: str) -> None:
        self.tabs.setCurrentIndex(0)
        self.file_filter_combo.setCurrentIndex(0)
        self.sheet_filter_combo.setCurrentIndex(0)
        self.chk_only_comments.setChecked(False)
        self.chk_only_unbilled.setChecked(False)
        self.search_edit.setText(number)
        self._run_search()

    def _selected_search_records(self) -> List[Dict[str, Any]]:
        sel = self.search_table.selectionModel()
        if not sel:
            return []
        idxs = sorted({i.row() for i in sel.selectedRows()})
        return [r for r in (self.search_model.row_at(i) for i in idxs) if r]

    def _on_search_cell_clicked(self, index: QModelIndex) -> None:
        if index.column() == 8:
            rec = self.search_model.row_at(index.row())
            if rec and (rec.get("comment") or rec.get("wear") or rec.get("details_json")):
                self._open_search_info_for(rec)

    def _on_search_double_click(self, index: QModelIndex) -> None:
        rec = self.search_model.row_at(index.row())
        if rec:
            self._open_search_info_for(rec)

    def _open_selected_search_info(self) -> None:
        recs = self._selected_search_records()
        if not recs:
            QMessageBox.information(self, "Инфо", "Выберите строку в таблице поиска.")
            return
        self._open_search_info_for(recs[0])

    def _open_search_info_for(self, rec: Dict[str, Any]) -> None:
        dlg = InfoDialog(rec, self.config, can_edit=True, parent=self)
        dlg.show_history_requested.connect(self._jump_to_global_history)
        dlg.record_edited.connect(self._on_search_record_edited)
        dlg.exec()

    def _on_search_record_edited(self, updated: Dict[str, Any]) -> None:
        rec_id = int(updated.get("id") or 0)
        if rec_id <= 0:
            return
        updated["pending"] = True
        self.cache_db.update_record_local(rec_id, updated)
        self.cache_db.enqueue_op(
            op_type="edit_record",
            file_id=str(updated.get("file_id") or ""),
            file_name=str(updated.get("file_name") or ""),
            sheet_name=str(updated.get("sheet_name") or self.config.get("active_year", "2027")),
            local_record_id=rec_id,
            payload=updated,
        )
        self._on_any_data_changed()
        for tab in self.employee_tabs.values():
            tab.reload_table(scroll_to_bottom=False)
        self._start_sync(only_flush_queue=True, silent=True)

    def _print_search_results(self) -> None:
        rows = self._selected_search_records()
        if not rows:
            rows = self.search_model.all_rows()
        if not rows:
            QMessageBox.information(self, "Печать", "Нет строк для печати.")
            return
        dlg = PrintPreviewDialog(rows, parent=self)
        dlg.exec()

    def _start_update_check(self) -> None:
        checker = UpdateCheckerThread()
        checker.update_ready.connect(self._on_update_ready)
        self._track_worker(checker)
        checker.start()

    def _on_update_ready(self, new_ver: str, file_path: str) -> None:
        self._pending_update_path = file_path
        self.update_label.setText(
            f"Доступна новая версия X-Сервис v{new_ver} — обновление уже загружено в фоне."
        )
        self.update_banner.setVisible(True)

    def _apply_update(self) -> None:
        ok, msg = apply_update_and_restart(self._pending_update_path)
        if ok:
            QApplication.quit()
        else:
            QMessageBox.information(self, "Обновление", msg)

    def _track_worker(self, worker: QThread) -> None:
        self._workers.append(worker)
        worker.finished.connect(lambda: self._workers.remove(worker) if worker in self._workers else None)

    def closeEvent(self, event) -> None:
        self.config.set(
            "window_geometry",
            {
                "width": self.width(),
                "height": self.height(),
                "maximized": self.isMaximized(),
            },
        )
        event.accept()
