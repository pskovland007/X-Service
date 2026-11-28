import json
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import CacheDB
from app.config import AppConfig
from app.editor_window import EditorWindow
from app.paths import get_icon_png
from app.settings_dialog import SettingsDialog
from app.sheets_api import SheetsClient
from app.updater import UpdateCheckerThread, apply_update_and_restart
from app.version import APP_NAME, APP_VERSION
from app.widgets import WEAR_LABELS, StatusBadgeDelegate


class GlobalSearchModel(QAbstractTableModel):
    HEADERS = ["Файл", "Лист", "Организация", "Картридж", "№", "Вып. работа", "Мастер", "Дата", "Сост. / !"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: List[Dict[str, Any]] = []

    def set_rows(self, rows: List[Dict[str, Any]]) -> None:
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def row_at(self, row: int) -> Optional[Dict[str, Any]]:
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def rowCount(self, parent=QModelIndex()) -> int:
        return len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self.HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        rec = self._rows[index.row()]
        col = index.column()

        if role == Qt.DisplayRole:
            mapping = (
                rec.get("file_name", ""),
                rec.get("sheet_name", ""),
                rec.get("org", ""),
                rec.get("cartridge", ""),
                rec.get("number", ""),
                rec.get("work", ""),
                rec.get("master", ""),
                rec.get("date_str", ""),
                "",
            )
            return mapping[col]

        if role == Qt.BackgroundRole and col == 2 and rec.get("billed"):
            return QBrush(QColor("#92D050"))

        if role == Qt.TextAlignmentRole and col in (0, 1, 4, 6, 7):
            return int(Qt.AlignCenter)

        if col == 8:
            if role == StatusBadgeDelegate.WEAR_ROLE:
                return int(rec.get("wear") or 0)
            if role == StatusBadgeDelegate.COMMENT_ROLE:
                return rec.get("comment", "")

        if role == Qt.ToolTipRole:
            parts = []
            wear = int(rec.get("wear") or 0)
            if wear in (1, 2, 3):
                parts.append(f"Износ: {WEAR_LABELS[wear]}")
            comment = rec.get("comment", "").strip()
            if comment:
                parts.append(f"Важно для клиента: {comment}")
            if parts:
                return "\n".join(parts)

        return None


class FullSyncWorker(QThread):
    progress = Signal(str)
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(
        self,
        sheets: SheetsClient,
        config: AppConfig,
        cache_db: CacheDB,
        include_archives: bool = False,
        force_archives: bool = False,
    ):
        super().__init__()
        self.sheets = sheets
        self.config = config
        self.cache_db = cache_db
        self.include_archives = include_archives
        self.force_archives = force_archives

    def run(self) -> None:
        try:
            tables = self.config.get_tables()
            if not tables:
                self.failed.emit("Не подключено ни одной Google Таблицы. Откройте «Настройки».")
                return

            active_year = str(self.config.get("active_year", "2027"))
            main_tbl = self.config.get_main_table()
            if main_tbl:
                self.progress.emit("Синхронизация общих справочников и счётчика №...")
                self.sheets.sync_shared_lists(main_tbl, push_local=False)

            active_total = 0
            archive_total = 0
            for tbl in tables:
                self.progress.emit(f"Синхронизация «{tbl['name']}» → лист {active_year}...")
                active_total += self.sheets.sync_active_sheet(tbl, self.cache_db, active_year)
                if self.include_archives:
                    archive_total += self.sheets.sync_archives(
                        tbl,
                        self.cache_db,
                        active_year=active_year,
                        force=self.force_archives,
                        progress_cb=self.progress.emit,
                    )

            if self.include_archives:
                msg = f"Готово! Активный год: {active_total}, загружено из архивов: {archive_total}"
            else:
                msg = f"Активные листы ({active_year}) обновлены: {active_total} записей"
            self.finished_ok.emit(msg)
        except Exception as exc:
            self.failed.emit(str(exc))


class MainWindow(QMainWindow):
    def __init__(self, config: AppConfig, cache_db: CacheDB, sheets: SheetsClient):
        super().__init__()
        self.config = config
        self.cache_db = cache_db
        self.sheets = sheets
        self.editor_windows: Dict[str, EditorWindow] = {}
        self._workers: List[QThread] = []
        self._pending_update_path: str = ""

        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        self.resize(1220, 760)
        icon_path = get_icon_png()
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        self._search_debounce = QTimer(self)
        self._search_debounce.setSingleShot(True)
        self._search_debounce.setInterval(180)
        self._search_debounce.timeout.connect(self._run_search)

        self._build_ui()
        self._rebuild_file_buttons()
        self._refresh_filter_combos()
        self._run_search()
        self._update_stats_bar()

        self._start_update_check()

        if self.config.get_tables() and self.config.resolve_credentials_path().exists():
            QTimer.singleShot(600, lambda: self._start_sync(include_archives=False))

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setSpacing(8)
        root.setContentsMargins(12, 10, 12, 8)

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

        header_card = QFrame()
        header_card.setObjectName("HeaderCard")
        hdr_lay = QHBoxLayout(header_card)
        hdr_lay.setContentsMargins(12, 10, 12, 10)
        hdr_lay.setSpacing(10)

        brand_box = QVBoxLayout()
        brand_box.setSpacing(0)
        lbl_title = QLabel(f"{APP_NAME}")
        lbl_title.setStyleSheet("font-size: 18px; font-weight: 700; color: #145A32;")
        lbl_sub = QLabel(f"v{APP_VERSION} • Учёт картриджей (Экселент)")
        lbl_sub.setStyleSheet("font-size: 11px; color: #566573;")
        brand_box.addWidget(lbl_title)
        brand_box.addWidget(lbl_sub)
        hdr_lay.addLayout(brand_box)

        hdr_lay.addSpacing(12)

        self.files_btn_layout = QHBoxLayout()
        self.files_btn_layout.setSpacing(6)
        hdr_lay.addLayout(self.files_btn_layout)
        hdr_lay.addStretch()

        self.btn_sync_active = QPushButton("Обновить 2027")
        self.btn_sync_active.clicked.connect(lambda: self._start_sync(include_archives=False))

        self.btn_sync_archives = QPushButton("Загрузить архивы")
        self.btn_sync_archives.setToolTip(
            "Скачать старые листы (2006, 2015, 2023...) в локальный кэш для быстрого поиска"
        )
        self.btn_sync_archives.clicked.connect(self._prompt_load_archives)

        self.btn_settings = QPushButton("Настройки")
        self.btn_settings.clicked.connect(self._open_settings)

        hdr_lay.addWidget(self.btn_sync_active)
        hdr_lay.addWidget(self.btn_sync_archives)
        hdr_lay.addWidget(self.btn_settings)
        root.addWidget(header_card)

        self.setup_banner = QFrame()
        self.setup_banner.setObjectName("SetupBanner")
        sb_lay = QHBoxLayout(self.setup_banner)
        sb_lay.setContentsMargins(12, 8, 12, 8)
        sb_lbl = QLabel(
            "Для начала работы нажмите <b>«Настройки»</b>, выберите файл <b>credentials.json</b> "
            "и добавьте ссылки на Google Таблицы сотрудников."
        )
        btn_go_setup = QPushButton("Открыть настройки")
        btn_go_setup.setObjectName("PrimaryBtn")
        btn_go_setup.clicked.connect(self._open_settings)
        sb_lay.addWidget(sb_lbl, 1)
        sb_lay.addWidget(btn_go_setup)
        root.addWidget(self.setup_banner)

        search_row = QHBoxLayout()
        search_row.setSpacing(8)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "Сквозной поиск по всем файлам и годам: № картриджа, организация, модель или работа..."
        )
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumHeight(34)
        self.search_edit.textChanged.connect(lambda _: self._search_debounce.start())

        self.file_filter_combo = QComboBox()
        self.file_filter_combo.setMinimumWidth(130)
        self.file_filter_combo.currentIndexChanged.connect(self._run_search)

        self.sheet_filter_combo = QComboBox()
        self.sheet_filter_combo.setMinimumWidth(100)
        self.sheet_filter_combo.currentIndexChanged.connect(self._run_search)

        self.chk_only_comments = QCheckBox("Только с !")
        self.chk_only_comments.toggled.connect(self._run_search)

        search_row.addWidget(self.search_edit, 1)
        search_row.addWidget(QLabel("Файл:"))
        search_row.addWidget(self.file_filter_combo)
        search_row.addWidget(QLabel("Лист:"))
        search_row.addWidget(self.sheet_filter_combo)
        search_row.addWidget(self.chk_only_comments)
        root.addLayout(search_row)

        self.search_model = GlobalSearchModel(self)
        self.table_view = QTableView()
        self.table_view.setModel(self.search_model)
        self.table_view.setSelectionBehavior(QTableView.SelectRows)
        self.table_view.setAlternatingRowColors(True)
        self.table_view.verticalHeader().setDefaultSectionSize(28)
        self.table_view.verticalHeader().setVisible(False)
        self.table_view.setItemDelegateForColumn(8, StatusBadgeDelegate(self.table_view))
        self.table_view.doubleClicked.connect(self._on_row_double_click)

        hdr = self.table_view.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.Interactive)
        hdr.resizeSection(3, 160)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.Stretch)
        hdr.setSectionResizeMode(6, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(7, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(8, QHeaderView.Fixed)
        hdr.resizeSection(8, 92)

        root.addWidget(self.table_view, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFixedWidth(150)
        self.progress_bar.setVisible(False)
        self.status_stats_label = QLabel("")
        self.statusBar().addPermanentWidget(self.status_stats_label)
        self.statusBar().addPermanentWidget(self.progress_bar)

    def _rebuild_file_buttons(self) -> None:
        while self.files_btn_layout.count():
            item = self.files_btn_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        tables = self.config.get_tables()
        self.setup_banner.setVisible(
            (len(tables) == 0) or (not self.config.resolve_credentials_path().exists())
        )
        active_year = str(self.config.get("active_year", "2027"))
        self.btn_sync_active.setText(f"Обновить {active_year}")

        for tbl in tables:
            btn = QPushButton(f"Открыть: {tbl['name']}")
            btn.setObjectName("PrimaryBtn")
            btn.setMinimumHeight(32)
            btn.setToolTip(f"Открыть отдельное окно редактирования для «{tbl['name']}» ({active_year})")
            btn.clicked.connect(lambda _=False, t=tbl: self._open_editor_window(t))
            self.files_btn_layout.addWidget(btn)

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

    def _open_editor_window(self, table_cfg: Dict[str, Any]) -> None:
        sid = table_cfg["spreadsheet_id"]
        win = self.editor_windows.get(sid)
        if win is None or not win.isVisible():
            win = EditorWindow(table_cfg, self.config, self.cache_db, self.sheets)
            win.data_changed.connect(self._on_editor_data_changed)
            self.editor_windows[sid] = win
            win.show()
        else:
            win.raise_()
            win.activateWindow()

    def _on_editor_data_changed(self) -> None:
        self._refresh_filter_combos()
        self._run_search()
        self._update_stats_bar()

    def _run_search(self) -> None:
        rows, total = self.cache_db.search_records(
            query=self.search_edit.text(),
            file_id=str(self.file_filter_combo.currentData() or ""),
            sheet_name=str(self.sheet_filter_combo.currentData() or ""),
            only_comments=self.chk_only_comments.isChecked(),
            limit=1000,
        )
        self.search_model.set_rows(rows)
        if total > len(rows):
            self.statusBar().showMessage(
                f"Показано {len(rows)} из {total:,} найденных записей (уточните запрос для сужения)".replace(",", " ")
            )
        else:
            self.statusBar().showMessage(f"Найдено записей: {total:,}".replace(",", " "))

    def _update_stats_bar(self) -> None:
        st = self.cache_db.get_stats()
        self.status_stats_label.setText(
            f"В базе: {st['total']:,} (активных: {st['active']:,}, архив: {st['archive']:,})  |  Синхр.: {st['last_sync']}".replace(
                ",", " "
            )
        )

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self.config, self.sheets, parent=self)
        if dlg.exec():
            self._rebuild_file_buttons()
            self._refresh_filter_combos()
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
            QMessageBox.Yes | QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            self._start_sync(include_archives=True, force_archives=False)

    def _start_sync(self, include_archives: bool = False, force_archives: bool = False) -> None:
        self.btn_sync_active.setEnabled(False)
        self.btn_sync_archives.setEnabled(False)
        self.progress_bar.setVisible(True)

        worker = FullSyncWorker(
            self.sheets,
            self.config,
            self.cache_db,
            include_archives=include_archives,
            force_archives=force_archives,
        )
        worker.progress.connect(self.statusBar().showMessage)
        worker.finished_ok.connect(self._on_sync_done)
        worker.failed.connect(self._on_sync_error)
        self._track_worker(worker)
        worker.start()

    def _on_sync_done(self, msg: str) -> None:
        self.btn_sync_active.setEnabled(True)
        self.btn_sync_archives.setEnabled(True)
        self.progress_bar.setVisible(False)
        self._refresh_filter_combos()
        self._run_search()
        self._update_stats_bar()
        self.statusBar().showMessage(msg)

    def _on_sync_error(self, err: str) -> None:
        self.btn_sync_active.setEnabled(True)
        self.btn_sync_archives.setEnabled(True)
        self.progress_bar.setVisible(False)
        self.statusBar().showMessage("Ошибка синхронизации")
        QMessageBox.critical(self, "Ошибка синхронизации Google", err)

    def _on_row_double_click(self, index: QModelIndex) -> None:
        rec = self.search_model.row_at(index.row())
        if not rec:
            return
        lines = [
            f"<b>Файл / лист:</b> {rec.get('file_name')} / {rec.get('sheet_name')} (строка {rec.get('row_num')})",
            f"<b>Организация:</b> {rec.get('org') or '—'}",
            f"<b>Картридж:</b> {rec.get('cartridge') or '—'}   <b>№:</b> {rec.get('number') or 'без №'}",
            f"<b>Вып. работа:</b> {rec.get('work') or '—'}",
            f"<b>Сотрудник:</b> {rec.get('master') or '—'}   <b>Дата:</b> {rec.get('date_str') or '—'}",
        ]
        wear = int(rec.get("wear") or 0)
        if wear in (1, 2, 3):
            lines.append(f"<b>Износ:</b> {WEAR_LABELS[wear]}")
        if rec.get("details_json"):
            try:
                d = json.loads(rec["details_json"])
                if d.get("toner"):
                    lines.append(f"<b>Тонер:</b> {d['toner']}")
                if d.get("ink_type"):
                    ml_txt = f", {d['ink_ml']} мл" if d.get("ink_ml") else ""
                    lines.append(f"<b>Чернила:</b> {d['ink_type']}{ml_txt}")
            except Exception:
                pass
        if rec.get("comment"):
            lines.append(f"<br><span style='color:#C8520E;'><b>! Комментарий:</b> {rec['comment']}</span>")

        box = QMessageBox(self)
        box.setWindowTitle("Карточка записи")
        box.setTextFormat(Qt.RichText)
        box.setText("<br>".join(lines))
        btn_hist = None
        if rec.get("number"):
            btn_hist = box.addButton(f"История № {rec['number']}", QMessageBox.ActionRole)
        box.addButton("Закрыть", QMessageBox.AcceptRole)
        box.exec()

        if btn_hist and box.clickedButton() == btn_hist:
            self.file_filter_combo.setCurrentIndex(0)
            self.sheet_filter_combo.setCurrentIndex(0)
            self.chk_only_comments.setChecked(False)
            self.search_edit.setText(str(rec["number"]))
            self._run_search()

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
        for win in list(self.editor_windows.values()):
            win.close()
        event.accept()
