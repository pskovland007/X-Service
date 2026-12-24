from pathlib import Path
from datetime import datetime
import os
import uuid
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabBar,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.backup import create_daily_backup_xlsx, create_full_snapshot_zip, restore_from_snapshot_zip
from app.cache_db import CacheDB
from app.catalog_tab import CatalogTab
from app.config import (
    AppConfig,
    extract_spreadsheet_id,
    is_windows_autostart_enabled,
    make_portable_path,
    set_windows_autostart,
)
from app.paths import get_app_dir, get_backups_dir, get_recovery_journal_path
from app.diag_export import export_diagnostic_report, reveal_file_in_explorer
from app.net_bypass import clear_bypass_route_cache, get_bypass_diagnostics
from app.sheets_api import SheetsClient
from app.themes import PASTEL_PRESETS, default_theme_for_index, get_theme_palette
from app.updater import UpdateCheckerThread
from app.ui_scale import clamp_ui_scale_pct, fit_dialog_to_screen, relaunch_application
from app.version import APP_VERSION
from app.local_excel_tab import (
    LOCAL_TEMPLATE_META,
    create_local_excel_workbook,
    resolve_local_excel_path,
)
from app.setup_guide_pdf import make_info_circle_icon, open_setup_guide_pdf
from app.widgets import FlowLayout, make_color_dot_icon, make_palette_icon


class ArchiveLoadWorker(QThread):
    progress = Signal(str)
    finished_ok = Signal(int, list)
    failed = Signal(str)

    def __init__(
        self,
        sheets: SheetsClient,
        tables: List[Dict[str, Any]],
        cache_db: CacheDB,
        active_year: str,
        force: bool = False,
        printers_table: Optional[Dict[str, Any]] = None,
        printers_active_sheet: str = "Принтеры",
        computers_table: Optional[Dict[str, Any]] = None,
        computers_active_sheet: str = "Компьютеры",
    ):
        super().__init__()
        self.sheets = sheets
        self.tables = tables
        self.cache_db = cache_db
        self.active_year = active_year
        self.force = force
        self.printers_table = printers_table
        self.printers_active_sheet = str(printers_active_sheet or "Принтеры").strip() or "Принтеры"
        self.computers_table = computers_table
        self.computers_active_sheet = str(computers_active_sheet or "Компьютеры").strip() or "Компьютеры"

    def run(self) -> None:
        try:
            grand_total = 0
            all_lines: List[str] = []
            for tbl in self.tables:
                self.progress.emit(f"Подключение к «{tbl['name']}»...")
                loaded, lines = self.sheets.sync_archives(
                    tbl,
                    self.cache_db,
                    active_year=self.active_year,
                    force=self.force,
                    progress_cb=self.progress.emit,
                )
                grand_total += loaded
                all_lines.extend(lines)
            if self.printers_table and self.printers_table.get("spreadsheet_id") and self.printers_table.get("spreadsheet_id") != "LOCAL_PRINTERS_TEST":
                ptbl = self.printers_table
                self.progress.emit(f"Подключение к таблице техники «{ptbl['name']}»...")
                p_loaded, p_lines = self.sheets.sync_printer_archives(
                    ptbl,
                    self.cache_db,
                    active_year=self.printers_active_sheet,
                    force=self.force,
                    progress_cb=self.progress.emit,
                )
                grand_total += p_loaded
                all_lines.extend(p_lines)
            if self.computers_table and self.computers_table.get("spreadsheet_id") and self.computers_table.get("spreadsheet_id") != "LOCAL_COMPUTERS_TEST":
                ctbl = self.computers_table
                self.progress.emit(f"Подключение к таблице ПК «{ctbl['name']}»...")
                c_loaded, c_lines = self.sheets.sync_computer_archives(
                    ctbl,
                    self.cache_db,
                    active_sheet=self.computers_active_sheet,
                    force=self.force,
                    progress_cb=self.progress.emit,
                )
                grand_total += c_loaded
                all_lines.extend(c_lines)
            self.finished_ok.emit(grand_total, all_lines)
        except Exception as exc:
            self.failed.emit(str(exc))


class _AllTablesTestWorker(QThread):
    """Runs unified lightweight connection test for all configured tables in background."""

    progress = Signal(int, int, str)
    finished_results = Signal(object)

    def __init__(self, sheets: SheetsClient, targets: List[Dict[str, Any]], parent=None):
        super().__init__(parent)
        self.sheets = sheets
        self.targets = [dict(t) for t in targets]
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        res = self.sheets.test_all_connections(
            self.targets,
            progress_cb=lambda idx, tot, msg: self.progress.emit(idx, tot, msg),
            cancel_check=lambda: self._cancelled,
        )
        if not self._cancelled:
            self.finished_results.emit(res)


class _UnifiedTestReportDialog(QDialog):
    """Clean summary dialog for the unified connection test with 1-click log export."""

    def __init__(
        self,
        summary_title: str,
        report_plain: str,
        report_html: str,
        on_export_log_cb=None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Отчёт проверки связи со всеми таблицами")
        self.setMinimumSize(620, 420)
        self._report_plain = report_plain
        self._on_export_log_cb = on_export_log_cb

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        hdr = QLabel(summary_title)
        hdr.setWordWrap(True)
        hdr.setStyleSheet("QLabel { font-size: 11pt; font-weight: 700; color: #1B4F72; }")
        lay.addWidget(hdr)

        view = QTextEdit()
        view.setReadOnly(True)
        view.setHtml(report_html)
        view.setStyleSheet(
            "QTextEdit { background: #FFFFFF; border: 1px solid #CFD8DC; border-radius: 6px; "
            "padding: 8px; font-size: 9.4pt; }"
        )
        lay.addWidget(view, 1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_export = QPushButton("Выгрузить лог для диагностики")
        btn_export.clicked.connect(self._do_export)
        btn_copy = QPushButton("Копировать отчёт")
        btn_copy.clicked.connect(self._do_copy)
        btn_close = QPushButton("Закрыть")
        btn_close.setObjectName("PrimaryBtn")
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_export)
        btn_row.addWidget(btn_copy)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)
        fit_dialog_to_screen(self, 680, 480)

    def _do_copy(self) -> None:
        QApplication.clipboard().setText(self._report_plain)
        QMessageBox.information(self, "Скопировано", "Отчёт скопирован в буфер обмена.")

    def _do_export(self) -> None:
        if self._on_export_log_cb is not None:
            self._on_export_log_cb(extra_notes=self._report_plain)


class TableEditDialog(QDialog):
    def __init__(
        self,
        name: str = "",
        url: str = "",
        is_main: bool = False,
        theme: str = "mint",
        custom_color: str = "",
        show_main_checkbox: bool = True,
        show_theme_picker: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Подключение Google Таблицы")
        self.resize(540, 230)
        self._custom_hex = custom_color or "#58D68D"

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.name_edit = QLineEdit(name)
        self.name_edit.setPlaceholderText("Например: Костя или Дэн")
        self.url_edit = QLineEdit(url)
        self.url_edit.setPlaceholderText(
            "Вставьте полную ссылку на Google Таблицу (https://docs.google.com/spreadsheets/d/...)"
        )

        theme_row = QHBoxLayout()
        self.theme_combo = QComboBox()
        for preset in PASTEL_PRESETS:
            self.theme_combo.addItem(make_color_dot_icon(preset["dot"]), preset["name"], preset["id"])
        self.theme_combo.addItem(make_color_dot_icon(self._custom_hex), "Свой цвет...", "custom")

        idx = self.theme_combo.findData(theme)
        self.theme_combo.setCurrentIndex(idx if idx >= 0 else 0)

        self.btn_pick_color = QPushButton("Выбрать цвет")
        self.btn_pick_color.clicked.connect(self._pick_custom_color)
        self.btn_pick_color.setEnabled(self.theme_combo.currentData() == "custom")
        self.theme_combo.currentIndexChanged.connect(
            lambda _: self.btn_pick_color.setEnabled(self.theme_combo.currentData() == "custom")
        )

        theme_row.addWidget(self.theme_combo, 1)
        theme_row.addWidget(self.btn_pick_color)

        self.main_chk = QCheckBox("Главная таблица (хранит единый счётчик № и общие списки)")
        self.main_chk.setChecked(is_main)
        self.main_chk.setVisible(show_main_checkbox)

        form.addRow("Название:" if not show_theme_picker else "Название вкладки:", self.name_edit)
        form.addRow("Ссылка / ID:", self.url_edit)
        if show_theme_picker:
            form.addRow("Цветовая схема:", theme_row)
        else:
            self.theme_combo.setVisible(False)
            self.btn_pick_color.setVisible(False)
        if show_main_checkbox:
            form.addRow("", self.main_chk)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._validate)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _pick_custom_color(self) -> None:
        col = QColorDialog.getColor(QColor(self._custom_hex), self, "Выберите базовый цвет вкладки")
        if col.isValid():
            self._custom_hex = col.name()
            idx = self.theme_combo.findData("custom")
            if idx >= 0:
                self.theme_combo.setItemIcon(idx, make_color_dot_icon(self._custom_hex))

    def _validate(self) -> None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Проверка", "Укажите название вкладки (например, Костя).")
            return
        sid = extract_spreadsheet_id(self.url_edit.text())
        if not sid:
            QMessageBox.warning(
                self,
                "Проверка",
                "Не удалось распознать ID Google Таблицы. Скопируйте ссылку из адресной строки браузера.",
            )
            return
        self.accept()

    def get_result(self) -> Dict[str, Any]:
        url = self.url_edit.text().strip()
        theme_id = str(self.theme_combo.currentData() or "mint")
        return {
            "name": self.name_edit.text().strip(),
            "url": url,
            "spreadsheet_id": extract_spreadsheet_id(url),
            "is_main": self.main_chk.isChecked(),
            "theme": theme_id,
            "custom_color": self._custom_hex if theme_id == "custom" else "",
        }


class LocalFileEditDialog(QDialog):
    """Add/Edit/Create dialog for Block 2 local Excel (.xlsx) files (Variant 1: template + auto-header)."""

    def __init__(
        self,
        uid: str = "",
        name: str = "",
        file_path: str = "",
        template: str = "custom",
        theme: str = "mint",
        custom_color: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Подключение локального файла Excel (.xlsx)")
        self.resize(560, 290)
        self._uid = str(uid or "").strip() or f"loc_{uuid.uuid4().hex[:8]}"
        self._custom_hex = custom_color or "#58D68D"

        root = QVBoxLayout(self)
        root.setSpacing(10)
        form = QFormLayout()
        form.setSpacing(8)

        self.name_edit = QLineEdit(name)
        self.name_edit.setPlaceholderText("Например: Заявки, Склад или Прайс (локально)")

        self.tpl_combo = QComboBox()
        for tkey in ("custom", "cartridges", "printers", "price"):
            self.tpl_combo.addItem(LOCAL_TEMPLATE_META[tkey]["label"], tkey)
        t_idx = self.tpl_combo.findData(template)
        self.tpl_combo.setCurrentIndex(t_idx if t_idx >= 0 else 0)
        self.tpl_combo.currentIndexChanged.connect(self._on_template_changed)

        path_row = QHBoxLayout()
        path_row.setSpacing(6)
        self.path_edit = QLineEdit(file_path)
        self.path_edit.setPlaceholderText("Выберите существующий .xlsx или нажмите «Создать новый...»")
        btn_pick = QPushButton("Выбрать .xlsx...")
        btn_pick.clicked.connect(self._browse_existing)
        btn_create = QPushButton("Создать новый...")
        btn_create.setToolTip("Создать чистый файл .xlsx с выбранным шаблоном заголовков")
        btn_create.clicked.connect(self._create_new_file)
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(btn_pick)
        path_row.addWidget(btn_create)

        self.cols_edit = QLineEdit(", ".join(LOCAL_TEMPLATE_META["custom"]["default_headers"]))
        self.cols_edit.setPlaceholderText("Заголовки через запятую (только при создании нового файла)...")

        theme_row = QHBoxLayout()
        self.theme_combo = QComboBox()
        for preset in PASTEL_PRESETS:
            self.theme_combo.addItem(make_color_dot_icon(preset["dot"]), preset["name"], preset["id"])
        self.theme_combo.addItem(make_color_dot_icon(self._custom_hex), "Свой цвет...", "custom")
        c_idx = self.theme_combo.findData(theme)
        self.theme_combo.setCurrentIndex(c_idx if c_idx >= 0 else 0)

        self.btn_pick_color = QPushButton("Выбрать цвет")
        self.btn_pick_color.clicked.connect(self._pick_custom_color)
        self.btn_pick_color.setEnabled(self.theme_combo.currentData() == "custom")
        self.theme_combo.currentIndexChanged.connect(
            lambda _: self.btn_pick_color.setEnabled(self.theme_combo.currentData() == "custom")
        )
        theme_row.addWidget(self.theme_combo, 1)
        theme_row.addWidget(self.btn_pick_color)

        form.addRow("Название вкладки:", self.name_edit)
        form.addRow("Шаблон / шапка:", self.tpl_combo)
        form.addRow("Файл Excel (.xlsx):", path_row)
        form.addRow("Колонки (для нового):", self.cols_edit)
        form.addRow("Цветовая схема:", theme_row)
        root.addLayout(form)

        hint = QLabel(
            "Если выбран существующий .xlsx, программа сама прочитает 1-ю строку заголовков и построит шапку ввода "
            "(для «Дата» — календарь, для «Клиент» — живой поиск клиентов, для «Цена/Сумма» — автоитог)."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("QLabel { color: #566573; font-size: 8.4pt; background: transparent; border: none; }")
        root.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._validate)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self._on_template_changed()

    def _on_template_changed(self) -> None:
        tkey = str(self.tpl_combo.currentData() or "custom")
        defs = LOCAL_TEMPLATE_META.get(tkey, LOCAL_TEMPLATE_META["custom"])["default_headers"]
        self.cols_edit.setText(", ".join(defs))

    def _browse_existing(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите файл Excel (.xlsx)", str(get_app_dir()), "Excel (*.xlsx)"
        )
        if not path:
            return
        self.path_edit.setText(make_portable_path(path))
        if not self.name_edit.text().strip():
            self.name_edit.setText(Path(path).stem)

    def _create_new_file(self) -> None:
        tkey = str(self.tpl_combo.currentData() or "custom")
        def_name = (self.name_edit.text().strip() or LOCAL_TEMPLATE_META[tkey]["default_sheet"]) + ".xlsx"
        default_dir = get_app_dir() / "local_tables"
        default_dir.mkdir(parents=True, exist_ok=True)
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Создать новый локальный Excel (.xlsx)", str(default_dir / def_name), "Excel (*.xlsx)"
        )
        if not path_str:
            return
        if not path_str.lower().endswith(".xlsx"):
            path_str += ".xlsx"
        cols = [c.strip() for c in self.cols_edit.text().split(",") if c.strip()]
        try:
            create_local_excel_workbook(Path(path_str), template=tkey, custom_headers=cols)
            self.path_edit.setText(make_portable_path(path_str))
            if not self.name_edit.text().strip():
                self.name_edit.setText(Path(path_str).stem)
            QMessageBox.information(self, "Файл создан", f"Создан новый Excel-файл:\n{path_str}")
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка создания файла", str(exc))

    def _pick_custom_color(self) -> None:
        col = QColorDialog.getColor(QColor(self._custom_hex), self, "Выберите базовый цвет вкладки")
        if col.isValid():
            self._custom_hex = col.name()
            idx = self.theme_combo.findData("custom")
            if idx >= 0:
                self.theme_combo.setItemIcon(idx, make_color_dot_icon(self._custom_hex))

    def _validate(self) -> None:
        raw_p = self.path_edit.text().strip()
        if not raw_p:
            QMessageBox.warning(self, "Проверка", "Выберите существующий файл .xlsx или нажмите «Создать новый...».")
            return
        resolved = resolve_local_excel_path(raw_p)
        if not resolved.exists():
            QMessageBox.warning(self, "Файл не найден", f"Файл не найден на диске:\n{resolved}")
            return
        if not self.name_edit.text().strip():
            self.name_edit.setText(resolved.stem)
        self.accept()

    def get_result(self) -> Dict[str, Any]:
        theme_id = str(self.theme_combo.currentData() or "mint")
        return {
            "uid": self._uid,
            "name": self.name_edit.text().strip(),
            "file_path": make_portable_path(self.path_edit.text().strip()),
            "template": str(self.tpl_combo.currentData() or "custom"),
            "theme": theme_id,
            "custom_color": self._custom_hex if theme_id == "custom" else "",
        }


class _CompactSheetWorker(QThread):
    progress = Signal(str)
    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(
        self,
        sheets: SheetsClient,
        table_cfg: Dict[str, Any],
        cache_db: CacheDB,
        active_year: str,
        mode: str = "scan",
        parent=None,
    ):
        super().__init__(parent)
        self.sheets = sheets
        self.table_cfg = dict(table_cfg)
        self.cache_db = cache_db
        self.active_year = str(active_year or "2023")
        self.mode = mode

    def run(self) -> None:
        try:
            if self.mode == "scan":
                self.progress.emit(f"Проверка пустых строк в «{self.table_cfg.get('name')}»...")
                res = self.sheets.inspect_cartridge_sheet_gaps(self.table_cfg, active_year=self.active_year)
            else:
                res = self.sheets.compact_cartridge_sheet_gaps(
                    self.table_cfg,
                    self.cache_db,
                    active_year=self.active_year,
                    progress_cb=self.progress.emit,
                )
            self.finished_ok.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))


class _PasswordChangeDialog(QDialog):
    """Clean dialog for setting or changing Admin or Price/Reports password with confirmation."""

    def __init__(
        self,
        title: str,
        description: str,
        require_current: bool = False,
        current_expected: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
        self.setMinimumWidth(400)
        self._require_current = bool(require_current)
        self._current_expected = str(current_expected or "")
        self._new_password = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        lbl = QLabel(description)
        lbl.setWordWrap(True)
        lbl.setStyleSheet("QLabel { color: #34495E; font-size: 9pt; background: transparent; border: none; }")
        root.addWidget(lbl)

        form = QFormLayout()
        form.setSpacing(8)

        self.ed_cur = QLineEdit()
        self.ed_cur.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_cur.setFixedHeight(28)
        if self._require_current:
            form.addRow("Текущий пароль:", self.ed_cur)

        self.ed_new = QLineEdit()
        self.ed_new.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_new.setFixedHeight(28)
        self.ed_new.setPlaceholderText("Введите новый пароль...")
        form.addRow("Новый пароль:", self.ed_new)

        self.ed_rep = QLineEdit()
        self.ed_rep.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_rep.setFixedHeight(28)
        self.ed_rep.setPlaceholderText("Повторите новый пароль...")
        form.addRow("Подтверждение:", self.ed_rep)

        self.chk_show = QCheckBox("Показать символы")
        self.chk_show.toggled.connect(self._toggle_echo)
        form.addRow("", self.chk_show)
        root.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("Сохранить пароль")
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        btns.accepted.connect(self._validate)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

    def _toggle_echo(self, show: bool) -> None:
        mode = QLineEdit.EchoMode.Normal if show else QLineEdit.EchoMode.Password
        self.ed_cur.setEchoMode(mode)
        self.ed_new.setEchoMode(mode)
        self.ed_rep.setEchoMode(mode)

    def _validate(self) -> None:
        if self._require_current:
            if self.ed_cur.text().strip() != self._current_expected:
                QMessageBox.warning(self, "Проверка", "Текущий пароль введён неверно.")
                self.ed_cur.setFocus()
                self.ed_cur.selectAll()
                return
        p1 = self.ed_new.text().strip()
        p2 = self.ed_rep.text().strip()
        if len(p1) < 3:
            QMessageBox.warning(self, "Проверка", "Пароль должен содержать не менее 3 символов.")
            self.ed_new.setFocus()
            return
        if p1 != p2:
            QMessageBox.warning(self, "Проверка", "Введённые пароли не совпадают.")
            self.ed_rep.setFocus()
            self.ed_rep.selectAll()
            return
        self._new_password = p1
        self.accept()

    def new_password(self) -> str:
        return self._new_password


class _DeletedTrashDialog(QDialog):
    """30-day Deleted Trash browser: view & restore deleted Cartridges, Printers & Computers in 1 click."""

    restored_any = Signal()

    _KIND_LABELS = {
        "cartridge": "Картридж",
        "printer": "Принтер",
        "computer": "Компьютер",
    }

    def __init__(self, cache_db: CacheDB, parent=None):
        super().__init__(parent)
        self.cache_db = cache_db
        self._items: List[Dict[str, Any]] = []
        self.restored_count: int = 0
        self.setWindowTitle("Корзина удалённых записей (хранение 30 дней)")
        self.resize(780, 480)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        hdr = QLabel(
            "<b>Локальная корзина удалённых записей</b> — при удалении любой строки из Картриджей, "
            "Принтеров или Компьютеров её полная копия хранится здесь 30 дней. "
            "Восстановленная запись вернётся в журнал и автоматически отправится в Google."
        )
        hdr.setWordWrap(True)
        hdr.setStyleSheet("QLabel { color: #34495E; font-size: 9pt; background: transparent; border: none; }")
        root.addWidget(hdr)

        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["Удалено", "Журнал", "Файл / Лист", "Запись"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.verticalHeader().setDefaultSectionSize(28)
        self.tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.tbl.setAlternatingRowColors(True)
        th = self.tbl.horizontalHeader()
        th.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        th.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        th.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        th.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.tbl.setColumnWidth(0, 126)
        self.tbl.setColumnWidth(1, 88)
        self.tbl.setColumnWidth(2, 125)
        root.addWidget(self.tbl, 1)

        btns = QHBoxLayout()
        self.btn_restore = QPushButton("Восстановить выбранные")
        self.btn_restore.setObjectName("PrimaryBtn")
        self.btn_restore.setFixedHeight(30)
        self.btn_restore.clicked.connect(self._restore_selected)
        btn_close = QPushButton("Закрыть")
        btn_close.setFixedHeight(30)
        btn_close.clicked.connect(self.accept)
        btns.addWidget(self.btn_restore)
        btns.addStretch(1)
        btns.addWidget(btn_close)
        root.addLayout(btns)

        self._reload()

    def _reload(self) -> None:
        self._items = self.cache_db.get_deleted_trash(limit=300, include_restored=False)
        self.tbl.setRowCount(len(self._items))
        for r, it in enumerate(self._items):
            kind_lbl = self._KIND_LABELS.get(str(it.get("kind") or ""), str(it.get("kind") or ""))
            scope = f"{it.get('file_name') or ''} / {it.get('sheet_name') or ''}".strip(" /")
            self.tbl.setItem(r, 0, QTableWidgetItem(str(it.get("deleted_at") or "")))
            self.tbl.setItem(r, 1, QTableWidgetItem(kind_lbl))
            self.tbl.setItem(r, 2, QTableWidgetItem(scope))
            self.tbl.setItem(r, 3, QTableWidgetItem(str(it.get("summary") or "")))
        self.btn_restore.setEnabled(bool(self._items))

    def _restore_selected(self) -> None:
        sm = self.tbl.selectionModel()
        if not sm:
            return
        rows = sorted({i.row() for i in sm.selectedRows()})
        if not rows:
            QMessageBox.information(self, "Корзина", "Выделите одну или несколько записей для восстановления.")
            return
        restored_now = 0
        for r_idx in rows:
            if 0 <= r_idx < len(self._items):
                tid = int(self._items[r_idx].get("id") or 0)
                if tid > 0 and self.cache_db.restore_deleted_trash_entry(tid):
                    restored_now += 1
        if restored_now > 0:
            self.restored_count += restored_now
            self.restored_any.emit()
            self._reload()
            QMessageBox.information(
                self,
                "Восстановлено",
                f"Восстановлено записей: {restored_now} шт.\nОни возвращены в журнал и поставлены в очередь отправки в Google.",
            )


class SettingsDialog(QDialog):
    archives_loaded = Signal()
    toners_updated = Signal()
    typo_services_updated = Signal()
    price_updated = Signal()
    open_user_admin_requested = Signal()
    update_install_requested = Signal(str)
    ui_scale_changed = Signal(int)
    update_downloaded = Signal(str, str)
    broadcast_tables_requested = Signal()
    trash_restored = Signal()

    def __init__(self, config: AppConfig, cache_db: CacheDB, sheets_client: SheetsClient, parent=None):
        super().__init__(parent)
        self.config = config
        self.cache_db = cache_db
        self.sheets = sheets_client
        self.system_table_draft: Optional[Dict[str, Any]] = config.get_system_table()
        self.tables_draft: List[Dict[str, Any]] = config.get_tables()
        self.printers_draft: Optional[Dict[str, Any]] = config.get_printers_table()
        self.computers_draft: Optional[Dict[str, Any]] = config.get_computers_table()
        self.local_files_draft: List[Dict[str, Any]] = config.get_local_files()
        self._master_admin_unlocked: bool = False
        self._hidden_tabs_draft: set = set(config.get_hidden_tabs())
        self._tab_colors_draft: Dict[str, Dict[str, str]] = {
            k: dict(v) for k, v in (config.get("tab_colors") or {}).items() if isinstance(v, dict)
        }
        self._tab_vis_checks: Dict[str, QCheckBox] = {}
        self._tab_color_combos: Dict[str, QComboBox] = {}
        self._tab_custom_hex: Dict[str, str] = {}
        self._archive_worker = None
        self._conn_test_worker = None
        self._conn_test_dlg = None
        self._update_worker = None
        self._downloaded_update_path = ""
        self.catalog_was_modified = False
        self._initial_ui_scale = clamp_ui_scale_pct(int(config.get("ui_scale_pct", 100) or 100))
        self._applied_ui_scale = self._initial_ui_scale
        self.restart_requested = False
        self._nav_buttons: List[QPushButton] = []

        self.setWindowTitle("Настройки X-Сервис")

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(10)

        # ==================== Clean Pill Navigation Bar (ZERO weird top line!) ====================
        nav_row = QHBoxLayout()
        nav_row.setContentsMargins(0, 0, 0, 0)
        nav_row.setSpacing(6)
        nav_titles = [
            "Рабочее место",
            "Вкладки и цвета",
            "Таблицы",
            "Справочники",
            "Бэкап",
            "Администрирование",
        ]
        for idx, title in enumerate(nav_titles):
            btn = QPushButton(title)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(34)
            btn.clicked.connect(lambda _chk=False, i=idx: self._switch_nav_page(i))
            self._nav_buttons.append(btn)
            nav_row.addWidget(btn)
        nav_row.addStretch(1)
        root.addLayout(nav_row)

        # Content card wrapping QStackedWidget
        content_frame = QFrame()
        content_frame.setObjectName("SettingsPagesCard")
        content_frame.setStyleSheet(
            "QFrame#SettingsPagesCard { background-color: #FFFFFF; border: 1px solid #CFD8DC; border-radius: 8px; }"
        )
        cf_lay = QVBoxLayout(content_frame)
        cf_lay.setContentsMargins(8, 8, 8, 8)
        self._pages = QStackedWidget()
        cf_lay.addWidget(self._pages, 1)
        root.addWidget(content_frame, 1)

        def _wrap_scroll(inner: QWidget) -> QScrollArea:
            sc = QScrollArea()
            sc.setWidgetResizable(True)
            sc.setFrameShape(QFrame.Shape.NoFrame)
            sc.setStyleSheet("QScrollArea { background: transparent; border: none; }")
            sc.setWidget(inner)
            return sc

        # ==================== Page 0: Рабочее место ====================
        tab_work = QWidget()
        tab_work.setObjectName("SetPageWork")
        tab_work.setStyleSheet("QWidget#SetPageWork { background: transparent; }")
        tw_lay = QVBoxLayout(tab_work)
        tw_lay.setContentsMargins(8, 6, 8, 6)
        tw_lay.setSpacing(10)

        work_box = QGroupBox("Основные параметры рабочего места")
        form = QFormLayout(work_box)
        form.setSpacing(9)

        prof_info = config.get_user_profile()
        prof_row = QHBoxLayout()
        prof_row.setSpacing(8)
        self.pc_profile_lbl = QLabel(
            f"<b>{prof_info['user_name']}</b> "
            f"<span style='color:#566573;'>(сетевой ID: <code>{prof_info['user_id']}</code>)</span>"
        )
        self.btn_new_pc_profile = QPushButton("Новый профиль для этого ПК")
        self.btn_new_pc_profile.setToolTip(
            "Если папку с программой скопировали с другого компьютера: создаст новый уникальный сетевой ID "
            "и очистит чужой запас номеров, сохранив все Google Таблицы и настройки."
        )
        self.btn_new_pc_profile.clicked.connect(self._reset_pc_profile_now)
        prof_row.addWidget(self.pc_profile_lbl, 1)
        prof_row.addWidget(self.btn_new_pc_profile)
        form.addRow("Профиль ПК (сеть):", prof_row)

        masters_quick_row = QHBoxLayout()
        masters_quick_row.setSpacing(8)
        m_list = list(config.get("masters") or [])
        m_preview = ", ".join(m_list[:6]) + ("..." if len(m_list) > 6 else "")
        self.masters_summary_lbl = QLabel(m_preview or "Не заданы")
        self.masters_summary_lbl.setStyleSheet("QLabel { color: #566573; background: transparent; border: none; }")
        btn_edit_masters_jump = QPushButton("Редактировать мастеров →")
        btn_edit_masters_jump.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_edit_masters_jump.setToolTip("Открыть раздел «Справочники → Мастера» для добавления, переименования и удаления мастеров")
        btn_edit_masters_jump.clicked.connect(self._jump_to_masters_catalog)
        masters_quick_row.addWidget(self.masters_summary_lbl, 1)
        masters_quick_row.addWidget(btn_edit_masters_jump)
        form.addRow("Список мастеров:", masters_quick_row)

        sheets_row = QHBoxLayout()
        sheets_row.setSpacing(8)
        self.year_edit = QLineEdit(str(config.get("active_year", "2027")))
        self.year_edit.setFixedWidth(96)
        self.year_edit.setPlaceholderText("2023")
        self.printers_sheet_edit = QLineEdit(config.get_printers_active_sheet())
        self.printers_sheet_edit.setFixedWidth(108)
        self.printers_sheet_edit.setPlaceholderText("Принтеры")
        self.computers_sheet_edit = QLineEdit(config.get_computers_active_sheet())
        self.computers_sheet_edit.setFixedWidth(114)
        self.computers_sheet_edit.setPlaceholderText("Компьютеры")
        lbl_c_sh = QLabel("Картриджи:")
        lbl_c_sh.setStyleSheet("QLabel { color: #34495E; background: transparent; border: none; }")
        lbl_p_sh = QLabel("Принтеры:")
        lbl_p_sh.setStyleSheet("QLabel { color: #34495E; background: transparent; border: none; }")
        lbl_pc_sh = QLabel("Компьютеры:")
        lbl_pc_sh.setStyleSheet("QLabel { color: #34495E; background: transparent; border: none; }")
        sheets_row.addWidget(lbl_c_sh)
        sheets_row.addWidget(self.year_edit)
        sheets_row.addSpacing(6)
        sheets_row.addWidget(lbl_p_sh)
        sheets_row.addWidget(self.printers_sheet_edit)
        sheets_row.addSpacing(6)
        sheets_row.addWidget(lbl_pc_sh)
        sheets_row.addWidget(self.computers_sheet_edit)
        sheets_row.addStretch(1)
        form.addRow("Активные листы:", sheets_row)



        sync_row = QHBoxLayout()
        sync_row.setSpacing(8)
        self.sync_mode_combo = QComboBox()
        self.sync_mode_combo.addItem("Ленивая (только изменённые файлы)", "lazy")
        self.sync_mode_combo.addItem("Периодическая по таймеру", "periodic")
        cur_sync_mode = str(config.get("sync_mode", "lazy") or "lazy")
        sm_idx = self.sync_mode_combo.findData(cur_sync_mode)
        self.sync_mode_combo.setCurrentIndex(sm_idx if sm_idx >= 0 else 0)

        self.sync_spin = QSpinBox()
        self.sync_spin.setRange(30, 600)
        self.sync_spin.setSuffix(" сек.")
        self.sync_spin.setValue(max(30, int(config.get("sync_interval_sec", 120) or 120)))
        self.sync_spin.setMaximumWidth(120)
        self.sync_spin.setEnabled(cur_sync_mode == "periodic")
        self.sync_mode_combo.currentIndexChanged.connect(
            lambda _i: self.sync_spin.setEnabled(str(self.sync_mode_combo.currentData() or "lazy") == "periodic")
        )
        sync_row.addWidget(self.sync_mode_combo, 1)
        sync_row.addWidget(self.sync_spin)
        form.addRow("Синхронизация:", sync_row)

        # UI Scale — applies ONLY when user clicks 'Применить' or 'Сохранить' (ZERO slider lag!)
        ui_scale_row = QHBoxLayout()
        ui_scale_row.setSpacing(8)
        self.ui_scale_slider = QSlider(Qt.Orientation.Horizontal)
        self.ui_scale_slider.setMinimumHeight(28)
        self.ui_scale_slider.setRange(80, 130)
        self.ui_scale_slider.setSingleStep(5)
        self.ui_scale_slider.setPageStep(10)
        self.ui_scale_spin = QSpinBox()
        self.ui_scale_spin.setRange(80, 130)
        self.ui_scale_spin.setSingleStep(5)
        self.ui_scale_spin.setSuffix(" %")
        self.ui_scale_spin.setFixedWidth(104)
        self.ui_scale_slider.setValue(self._initial_ui_scale)
        self.ui_scale_spin.setValue(self._initial_ui_scale)
        self.ui_scale_slider.valueChanged.connect(self.ui_scale_spin.setValue)
        self.ui_scale_spin.valueChanged.connect(self.ui_scale_slider.setValue)

        btn_scale_apply = QPushButton("Применить")
        btn_scale_apply.setObjectName("PrimaryBtn")
        btn_scale_apply.setMinimumWidth(104)
        btn_scale_apply.setFixedHeight(28)
        btn_scale_apply.setToolTip("Сохранить масштаб и быстро перезапустить программу (без зависаний)")
        btn_scale_apply.clicked.connect(self._apply_ui_scale_button)

        btn_scale_reset = QPushButton("100%")
        btn_scale_reset.setFixedSize(64, 28)
        btn_scale_reset.clicked.connect(self._reset_ui_scale_100)

        ui_scale_row.addWidget(self.ui_scale_slider, 1)
        ui_scale_row.addWidget(self.ui_scale_spin)
        ui_scale_row.addWidget(btn_scale_apply)
        ui_scale_row.addWidget(btn_scale_reset)
        form.addRow("Масштаб интерфейса:", ui_scale_row)

        # Local reserved numbers + dynamic '+N в запас' button!
        res_row = QHBoxLayout()
        res_row.setSpacing(8)
        self.reserve_lbl = QLabel()
        self._refresh_reserve_label()
        _cur_bs = max(1, int(config.get("counter_block_size", 5) or 5))
        self.btn_reserve_more = QPushButton(f"+{_cur_bs} в запас")
        self.btn_reserve_more.setToolTip(f"Заранее забронировать ещё {_cur_bs} уникальных номеров в Google для этого ПК")
        self.btn_reserve_more.clicked.connect(self._reserve_extra_block_now)
        res_row.addWidget(self.reserve_lbl, 1)
        res_row.addWidget(self.btn_reserve_more)
        form.addRow("Локальный запас №:", res_row)

        self.chk_autostart = QCheckBox("Запускать Х-Сервис в свёрнутом виде при входе в Windows")
        self.chk_autostart.setToolTip(
            "Программа будет сама открываться при включении компьютера (удобно для быстрого старта на Windows 7 и 11)"
        )
        if os.name == "nt":
            self.chk_autostart.setChecked(is_windows_autostart_enabled())
        else:
            self.chk_autostart.setChecked(bool(config.get("autostart_windows", False)))
            self.chk_autostart.setEnabled(False)
        form.addRow("Автозапуск:", self.chk_autostart)

        self.chk_min_to_tray = QCheckBox("Сворачивать в системный трей при закрытии окна (×)")
        self.chk_min_to_tray.setToolTip(
            "При нажатии крестика программа остаётся работать в трее рядом с часами, "
            "принимает чат и заказы Типографии. Полный выход — через правый клик по значку в трее."
        )
        self.chk_min_to_tray.setChecked(bool(config.get("minimize_to_tray", True)))
        form.addRow("Системный трей:", self.chk_min_to_tray)

        self.typo_notify_combo = QComboBox()
        self.typo_notify_combo.addItem("Печатник (все новые заказы и счётчик)", "printer")
        self.typo_notify_combo.addItem("Приёмщик (только ответы и готовность по своим заказам)", "receiver")
        self.typo_notify_combo.addItem("Выключены (не беспокоить)", "off")
        cur_tn = str(config.get("typo_notify_mode", "printer") or "printer").strip().lower()
        tn_idx = self.typo_notify_combo.findData(cur_tn)
        self.typo_notify_combo.setCurrentIndex(tn_idx if tn_idx >= 0 else 0)
        form.addRow("Уведомления Типографии:", self.typo_notify_combo)

        self.chk_motivation = QCheckBox("Показывать случайные мотивирующие сообщения (2–3 раза в день)")
        self.chk_motivation.setToolTip(
            "Тихие всплывающие сообщения для настроения — без звука и без отвлечения от работы."
        )
        self.chk_motivation.setChecked(bool(config.get("motivation_enabled", True)))
        form.addRow("Настроение:", self.chk_motivation)

        tw_lay.addWidget(work_box)

        # Updates Box on Page 0 (generous vertical padding so status label never clips while downloading!)
        upd_box = QGroupBox("Обновления программы (GitHub Releases)")
        u_lay = QVBoxLayout(upd_box)
        u_lay.setContentsMargins(12, 12, 12, 14)
        u_lay.setSpacing(8)
        u_row = QHBoxLayout()
        self.upd_ver_lbl = QLabel(f"Текущая версия: <b>v{APP_VERSION}</b>")
        self.btn_check_upd = QPushButton("Проверить обновления")
        self.btn_check_upd.clicked.connect(self._check_updates_now)
        self.btn_install_upd = QPushButton("Перезапустить и обновиться")
        self.btn_install_upd.setObjectName("PrimaryBtn")
        self.btn_install_upd.setVisible(False)
        self.btn_install_upd.clicked.connect(self._install_downloaded_update)
        self.btn_export_log_work = QPushButton("Выгрузить лог")
        self.btn_export_log_work.setToolTip("Сохранить файл диагностики X-Service-Log.txt и открыть папку с ним")
        self.btn_export_log_work.clicked.connect(lambda: self._export_diagnostic_log())
        u_row.addWidget(self.upd_ver_lbl)
        u_row.addSpacing(10)
        u_row.addWidget(self.btn_check_upd)
        u_row.addWidget(self.btn_install_upd)
        u_row.addStretch()
        u_row.addWidget(self.btn_export_log_work)
        u_lay.addLayout(u_row)

        self.upd_progress = QProgressBar()
        self.upd_progress.setRange(0, 100)
        self.upd_progress.setVisible(False)
        self.upd_progress.setFixedHeight(18)
        u_lay.addWidget(self.upd_progress)

        self.upd_status_lbl = QLabel("Нажмите «Проверить обновления», чтобы проверить наличие новой версии прямо сейчас.")
        self.upd_status_lbl.setWordWrap(True)
        self.upd_status_lbl.setMinimumHeight(24)
        self.upd_status_lbl.setStyleSheet("QLabel { color: #566573; font-size: 9pt; padding-bottom: 4px; background: transparent; border: none; }")
        u_lay.addWidget(self.upd_status_lbl)
        tw_lay.addWidget(upd_box)
        tw_lay.addSpacing(10)
        tw_lay.addStretch(1)

        self._work_scroll = _wrap_scroll(tab_work)
        self._pages.addWidget(self._work_scroll)

        # ==================== Page 1: Вкладки и цвета (ALL tabs!) ====================
        tab_colors_page = QWidget()
        tab_colors_page.setObjectName("SetPageColors")
        tab_colors_page.setStyleSheet("QWidget#SetPageColors { background: transparent; }")
        tc_lay = QVBoxLayout(tab_colors_page)
        tc_lay.setContentsMargins(8, 6, 8, 6)
        tc_lay.setSpacing(8)

        tc_hint = QLabel(
            "Настройте видимость и <b>индивидуальный цвет</b> для каждой вкладки программы (включая Поиск, "
            "таблицы сотрудников, Принтеры, Типографию, Прайс и Отчёты). Видимость сохраняется отдельно для этого ПК."
        )
        tc_hint.setWordWrap(True)
        tc_hint.setStyleSheet("color: #566573;")
        tc_lay.addWidget(tc_hint)

        self.tabs_colors_table = QTableWidget(0, 4)
        self.tabs_colors_table.setHorizontalHeaderLabels(["Показ", "Вкладка", "Цветовая схема", "Свой цвет"])
        hdr_tc = self.tabs_colors_table.horizontalHeader()
        hdr_tc.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hdr_tc.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr_tc.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        hdr_tc.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.tabs_colors_table.setColumnWidth(0, 66)
        self.tabs_colors_table.setColumnWidth(2, 224)
        self.tabs_colors_table.setColumnWidth(3, 88)
        self.tabs_colors_table.verticalHeader().setVisible(False)
        self.tabs_colors_table.verticalHeader().setDefaultSectionSize(42)
        self.tabs_colors_table.setAlternatingRowColors(True)
        self.tabs_colors_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.tabs_colors_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tabs_colors_table.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.tabs_colors_table.setStyleSheet(
            """
            QTableWidget {
                background-color: #FFFFFF;
                alternate-background-color: #F7FAF8;
                border: 1px solid #CFD8DC;
                border-radius: 6px;
                gridline-color: #E3EAE6;
            }
            QTableWidget QHeaderView::section {
                background-color: #145A32;
                color: #FFFFFF;
                font-weight: 600;
                padding: 7px 10px;
                border: none;
                border-right: 1px solid #1E8449;
                border-bottom: 2px solid #CFD8DC;
            }
            """
        )
        tc_lay.addWidget(self.tabs_colors_table, 1)

        self._pages.addWidget(tab_colors_page)

        # ==================== Page 2: Таблицы (Системная база + Онлайн-таблицы + Рассылка) ====================
        tab_google = QWidget()
        tab_google.setObjectName("SetPageGoogle")
        tab_google.setStyleSheet("QWidget#SetPageGoogle { background: transparent; }")
        t1_layout = QVBoxLayout(tab_google)
        t1_layout.setContentsMargins(8, 6, 8, 6)
        t1_layout.setSpacing(9)

        # ---- БЛОК 1: Онлайн-таблицы (Google Диск) + кнопка i (PDF-инструкция) ----
        b1_hdr_frame = QFrame()
        b1_hdr_frame.setObjectName("TablesBlock1Hdr")
        b1_hdr_frame.setStyleSheet(
            "QFrame#TablesBlock1Hdr { background: #EAFAF1; border: 1px solid #A9DFBF; border-radius: 7px; }"
        )
        b1_hl = QHBoxLayout(b1_hdr_frame)
        b1_hl.setContentsMargins(10, 6, 10, 6)
        b1_hl.setSpacing(8)
        b1_lbl = QLabel("<b>БЛОК 1 · Онлайн-таблицы (Google Диск)</b>")
        b1_lbl.setStyleSheet("QLabel { color: #145A32; font-size: 9.8pt; background: transparent; border: none; }")
        self.btn_google_guide_pdf = QPushButton("  Инструкция (PDF)")
        self.btn_google_guide_pdf.setIcon(make_info_circle_icon(17, bg_hex="#198744"))
        self.btn_google_guide_pdf.setIconSize(QSize(17, 17))
        self.btn_google_guide_pdf.setFixedHeight(28)
        self.btn_google_guide_pdf.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_google_guide_pdf.setToolTip(
            "Открыть подробную пошаговую PDF-инструкцию: как загрузить таблицы на Google Диск и подключить их в программу"
        )
        self.btn_google_guide_pdf.setStyleSheet(
            "QPushButton { background: #FFFFFF; color: #145A32; border: 1.5px solid #82E0AA; "
            "border-radius: 14px; padding: 0 12px 0 8px; font-weight: 700; font-size: 8.8pt; }"
            "QPushButton:hover { background: #D4EFDF; border-color: #198744; }"
        )
        self.btn_google_guide_pdf.clicked.connect(self._open_google_setup_guide_pdf)
        b1_hl.addWidget(b1_lbl, 1)
        b1_hl.addWidget(self.btn_google_guide_pdf)
        t1_layout.addWidget(b1_hdr_frame)

        cred_box = QGroupBox("Ключ доступа Google (credentials.json)")
        cred_lay = QVBoxLayout(cred_box)
        cred_lay.setSpacing(6)

        row_cred = QHBoxLayout()
        self.cred_edit = QLineEdit(str(config.get("credentials_path", "credentials.json")))
        self.cred_edit.setReadOnly(True)
        btn_browse = QPushButton("Выбрать файл... (пароль)")
        btn_browse.clicked.connect(self._browse_cred)
        row_cred.addWidget(self.cred_edit)
        row_cred.addWidget(btn_browse)
        cred_lay.addLayout(row_cred)

        row_email = QHBoxLayout()
        self.email_label = QLabel()
        self.email_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        btn_copy_email = QPushButton("Копировать email робота")
        btn_copy_email.clicked.connect(self._copy_email)
        row_email.addWidget(self.email_label, 1)
        row_email.addWidget(btn_copy_email)
        cred_lay.addLayout(row_email)
        t1_layout.addWidget(cred_box)

        # ---- Dedicated System Table (База X-Сервис) ----
        sys_box = QGroupBox("Системная таблица — База X-Сервис (служебные листы отдельно от журналов)")
        sys_lay = QVBoxLayout(sys_box)
        sys_lay.setSpacing(6)
        self.sys_status_lbl = QLabel("")
        self.sys_status_lbl.setWordWrap(True)
        sys_lay.addWidget(self.sys_status_lbl)

        sys_btns = QHBoxLayout()
        sys_btns.setSpacing(6)
        btn_sys_cfg = QPushButton("Подключить Базу...")
        btn_sys_cfg.setObjectName("PrimaryBtn")
        btn_sys_cfg.clicked.connect(self._edit_system_table)
        btn_sys_clear = QPushButton("Отключить")
        btn_sys_clear.clicked.connect(self._clear_system_table)
        sys_btns.addWidget(btn_sys_cfg)
        sys_btns.addWidget(btn_sys_clear)
        sys_btns.addStretch()
        sys_lay.addLayout(sys_btns)
        t1_layout.addWidget(sys_box)

        # ---- Cartridge Online Tables (Modern X-Service table style, no boxy vertical header!) ----
        tbl_box = QGroupBox("Онлайн-таблицы сотрудников (картриджи)")
        tbl_lay = QVBoxLayout(tbl_box)
        tbl_lay.setSpacing(7)

        self.tbl_widget = QTableWidget(0, 4)
        self.tbl_widget.setHorizontalHeaderLabels(["Вкладка", "Цветовая схема", "ID таблицы", "Главная"])
        self.tbl_widget.verticalHeader().setVisible(False)
        self.tbl_widget.verticalHeader().setDefaultSectionSize(34)
        self.tbl_widget.setAlternatingRowColors(True)
        self.tbl_widget.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl_widget.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.tbl_widget.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_widget.setShowGrid(True)
        self.tbl_widget.setMinimumHeight(132)
        hdr_tbl = self.tbl_widget.horizontalHeader()
        hdr_tbl.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hdr_tbl.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr_tbl.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr_tbl.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr_tbl.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_widget.setStyleSheet(
            """
            QTableWidget {
                background-color: #FFFFFF;
                alternate-background-color: #F7FAF8;
                border: 1px solid #CFD8DC;
                border-radius: 6px;
                gridline-color: #E3EAE6;
                selection-background-color: #D4EFDF;
                selection-color: #145A32;
                outline: 0;
            }
            QTableWidget::item {
                padding: 4px 8px;
                border: none;
            }
            QTableWidget QHeaderView::section {
                background-color: #145A32;
                color: #FFFFFF;
                font-weight: 600;
                padding: 6px 10px;
                border: none;
                border-right: 1px solid #1E8449;
                border-bottom: 2px solid #CFD8DC;
            }
            QTableWidget QHeaderView::section:last {
                border-right: none;
            }
            """
        )
        tbl_lay.addWidget(self.tbl_widget)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        btn_add = QPushButton("+ Добавить таблицу")
        btn_edit = QPushButton("Изменить / Цвет")
        btn_del = QPushButton("Удалить")
        btn_add.clicked.connect(self._add_table)
        btn_edit.clicked.connect(self._edit_table)
        btn_del.clicked.connect(self._del_table)
        btn_row.addWidget(btn_add)
        btn_row.addWidget(btn_edit)
        btn_row.addWidget(btn_del)
        btn_row.addStretch()
        tbl_lay.addLayout(btn_row)
        t1_layout.addWidget(tbl_box)

        prn_box = QGroupBox("Таблица ремонта техники (Принтеры)")
        prn_lay = QVBoxLayout(prn_box)
        prn_lay.setSpacing(6)
        self.prn_status_lbl = QLabel("")
        self.prn_status_lbl.setWordWrap(True)
        prn_lay.addWidget(self.prn_status_lbl)

        prn_btns = QHBoxLayout()
        prn_btns.setSpacing(6)
        btn_prn_cfg = QPushButton("Google Таблица...")
        btn_prn_cfg.clicked.connect(self._edit_printers_table)
        btn_prn_xlsx = QPushButton("Тест: загрузить Excel")
        btn_prn_xlsx.setToolTip("Загрузить локальный файл Принтеры.xlsx в тестовый режим без привязки к Google Диску")
        btn_prn_xlsx.clicked.connect(self._import_local_printers_excel)
        btn_prn_clear = QPushButton("Отключить")
        btn_prn_clear.clicked.connect(self._clear_printers_table)
        prn_btns.addWidget(btn_prn_cfg)
        prn_btns.addWidget(btn_prn_xlsx)
        prn_btns.addWidget(btn_prn_clear)
        prn_btns.addStretch()
        prn_lay.addLayout(prn_btns)
        t1_layout.addWidget(prn_box)

        comp_box = QGroupBox("Таблица ремонта ПК и электроники (Компьютеры)")
        comp_lay = QVBoxLayout(comp_box)
        comp_lay.setSpacing(6)
        self.comp_status_lbl = QLabel("")
        self.comp_status_lbl.setWordWrap(True)
        comp_lay.addWidget(self.comp_status_lbl)

        comp_btns = QHBoxLayout()
        comp_btns.setSpacing(6)
        btn_comp_cfg = QPushButton("Google Таблица...")
        btn_comp_cfg.clicked.connect(self._edit_computers_table)
        btn_comp_xlsx = QPushButton("Тест: загрузить Excel")
        btn_comp_xlsx.setToolTip("Загрузить локальный файл Компьютеры.xlsx в тестовый режим без Google Диска")
        btn_comp_xlsx.clicked.connect(self._import_local_computers_excel)
        btn_comp_clear = QPushButton("Отключить")
        btn_comp_clear.clicked.connect(self._clear_computers_table)
        comp_btns.addWidget(btn_comp_cfg)
        comp_btns.addWidget(btn_comp_xlsx)
        comp_btns.addWidget(btn_comp_clear)
        comp_btns.addStretch()
        comp_lay.addLayout(comp_btns)
        t1_layout.addWidget(comp_box)

        # ---- Unified Connection Test + Built-in TLS/DPI Bypass & Optional External Proxy ----
        net_box = QGroupBox("Проверка связи и обход блокировок Google API")
        net_lay = QVBoxLayout(net_box)
        net_lay.setSpacing(7)

        self.chk_dpi_bypass = QCheckBox(
            "Встроенный обход разрывов TLS / DPI для Google Таблиц (рекомендуется, без Zapret и VPN)"
        )
        self.chk_dpi_bypass.setChecked(bool(config.get("google_dpi_bypass", True)))
        net_lay.addWidget(self.chk_dpi_bypass)

        proxy_row = QHBoxLayout()
        proxy_row.setSpacing(8)
        proxy_lbl = QLabel("Внешний прокси (если нужен):")
        self.proxy_edit = QLineEdit(str(config.get("google_proxy", "") or ""))
        self.proxy_edit.setPlaceholderText("Пусто = встроенный обход, или http://ip:port")
        proxy_row.addWidget(proxy_lbl)
        proxy_row.addWidget(self.proxy_edit, 1)
        net_lay.addLayout(proxy_row)

        test_all_row = QHBoxLayout()
        test_all_row.setSpacing(8)
        self.btn_test_all_tables = QPushButton("Проверить связь со всеми таблицами (единый отчёт)")
        self.btn_test_all_tables.setObjectName("PrimaryBtn")
        self.btn_test_all_tables.setFixedHeight(32)
        self.btn_test_all_tables.clicked.connect(self._test_all_connections)
        self.btn_export_log_tbl = QPushButton("Выгрузить лог")
        self.btn_export_log_tbl.setFixedHeight(32)
        self.btn_export_log_tbl.setToolTip("Сохранить файл диагностики X-Service-Log.txt и открыть папку с ним")
        self.btn_export_log_tbl.clicked.connect(lambda: self._export_diagnostic_log())
        test_all_row.addWidget(self.btn_test_all_tables, 1)
        test_all_row.addWidget(self.btn_export_log_tbl)
        net_lay.addLayout(test_all_row)
        t1_layout.addWidget(net_box)

        # ---- Auto-propagate Tables Config to all office PCs (LAN + Cloud Registry, zero profile reset!) ----
        lan_box = QGroupBox("Автоперенос таблиц на все ПК офиса (без сброса профилей и чатов)")
        lan_lay = QHBoxLayout(lan_box)
        lan_lay.setSpacing(10)
        lan_info = QLabel(
            "Передаст всем открытым ПК офиса ссылки на Системную базу, таблицы картриджей, Принтеры, "
            "активные листы и ключ доступа, а также сохранит реестр в облаке для выключенных ПК."
        )
        lan_info.setWordWrap(True)
        lan_info.setStyleSheet("QLabel { color: #566573; font-size: 8.6pt; background: transparent; border: none; }")
        self.btn_bcast_tables = QPushButton("Разослать коллегам (LAN + облако)")
        self.btn_bcast_tables.setObjectName("PrimaryBtn")
        self.btn_bcast_tables.setFixedHeight(30)
        self.btn_bcast_tables.clicked.connect(self._broadcast_tables_to_office)
        lan_lay.addWidget(lan_info, 1)
        lan_lay.addWidget(self.btn_bcast_tables)
        t1_layout.addWidget(lan_box)

        arch_box = QGroupBox("Архивы прошлых лет (только чтение + зелёные счета + подсказки)")
        arch_lay = QVBoxLayout(arch_box)
        arch_row = QHBoxLayout()
        self.btn_load_arch = QPushButton("Загрузить архивы из Google")
        self.btn_load_arch.setObjectName("PrimaryBtn")
        self.btn_load_arch.clicked.connect(self._start_archive_load)
        self.chk_force_arch = QCheckBox("Перезагрузить все листы заново")
        self.arch_progress = QProgressBar()
        self.arch_progress.setRange(0, 0)
        self.arch_progress.setFixedWidth(140)
        self.arch_progress.setVisible(False)
        arch_row.addWidget(self.btn_load_arch)
        arch_row.addWidget(self.chk_force_arch)
        arch_row.addStretch()
        arch_row.addWidget(self.arch_progress)
        arch_lay.addLayout(arch_row)

        self.arch_status_lbl = QLabel()
        self.arch_status_lbl.setWordWrap(True)
        self.arch_status_lbl.setStyleSheet("color: #566573; font-size: 9pt;")
        self._update_arch_stats_label()
        arch_lay.addWidget(self.arch_status_lbl)
        t1_layout.addWidget(arch_box)

        # ---- БЛОК 2: Локальные файлы (Excel .xlsx, Вариант 1: выбор шаблона + авто-шапка) ----
        b2_hdr_frame = QFrame()
        b2_hdr_frame.setObjectName("TablesBlock2Hdr")
        b2_hdr_frame.setStyleSheet(
            "QFrame#TablesBlock2Hdr { background: #EBF5FB; border: 1px solid #AED6F1; border-radius: 7px; }"
        )
        b2_hl = QHBoxLayout(b2_hdr_frame)
        b2_hl.setContentsMargins(10, 6, 10, 6)
        b2_lbl = QLabel("<b>БЛОК 2 · Локальные файлы (Excel .xlsx на этом ПК)</b>")
        b2_lbl.setStyleSheet("QLabel { color: #1B4F72; font-size: 9.8pt; background: transparent; border: none; }")
        b2_sub = QLabel("Авто-шапка по 1-й строке файла · сохранение прямо в .xlsx")
        b2_sub.setStyleSheet("QLabel { color: #566573; font-size: 8.4pt; background: transparent; border: none; }")
        b2_hl.addWidget(b2_lbl)
        b2_hl.addStretch(1)
        b2_hl.addWidget(b2_sub)
        t1_layout.addWidget(b2_hdr_frame)

        loc_box = QGroupBox("Подключённые локальные файлы (Картриджи / Принтеры / Прайс / Свой журнал)")
        loc_lay = QVBoxLayout(loc_box)
        loc_lay.setSpacing(7)

        self.local_tbl_widget = QTableWidget(0, 4)
        self.local_tbl_widget.setHorizontalHeaderLabels(["Вкладка", "Шаблон", "Файл (.xlsx)", "Цвет"])
        self.local_tbl_widget.verticalHeader().setVisible(False)
        self.local_tbl_widget.verticalHeader().setDefaultSectionSize(32)
        self.local_tbl_widget.setAlternatingRowColors(True)
        self.local_tbl_widget.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.local_tbl_widget.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.local_tbl_widget.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.local_tbl_widget.setMinimumHeight(112)
        hdr_loc = self.local_tbl_widget.horizontalHeader()
        hdr_loc.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hdr_loc.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr_loc.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr_loc.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr_loc.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.local_tbl_widget.setStyleSheet(
            """
            QTableWidget {
                background-color: #FFFFFF;
                alternate-background-color: #F5FAFD;
                border: 1px solid #CFD8DC;
                border-radius: 6px;
                gridline-color: #E3EAE6;
                selection-background-color: #D6EAF8;
                selection-color: #1B4F72;
                outline: 0;
            }
            QTableWidget::item {
                padding: 4px 8px;
                border: none;
            }
            QTableWidget QHeaderView::section {
                background-color: #1B4F72;
                color: #FFFFFF;
                font-weight: 600;
                padding: 6px 10px;
                border: none;
                border-right: 1px solid #2874A6;
                border-bottom: 2px solid #CFD8DC;
            }
            QTableWidget QHeaderView::section:last {
                border-right: none;
            }
            """
        )
        loc_lay.addWidget(self.local_tbl_widget)

        loc_btns = QHBoxLayout()
        loc_btns.setSpacing(6)
        btn_loc_add = QPushButton("+ Добавить файл...")
        btn_loc_edit = QPushButton("Изменить / Цвет")
        btn_loc_del = QPushButton("Удалить")
        btn_loc_open = QPushButton("Открыть в Excel")
        btn_loc_add.clicked.connect(self._add_local_file)
        btn_loc_edit.clicked.connect(self._edit_local_file)
        btn_loc_del.clicked.connect(self._del_local_file)
        btn_loc_open.clicked.connect(self._open_local_file_in_excel)
        loc_btns.addWidget(btn_loc_add)
        loc_btns.addWidget(btn_loc_edit)
        loc_btns.addWidget(btn_loc_del)
        loc_btns.addStretch(1)
        loc_btns.addWidget(btn_loc_open)
        loc_lay.addLayout(loc_btns)
        t1_layout.addWidget(loc_box)

        t1_layout.addStretch(1)

        self._pages.addWidget(_wrap_scroll(tab_google))

        # ==================== Page 3: Справочники (Unified 3-panel CatalogTab) ====================
        self.catalog_tab = CatalogTab(self.cache_db, self.config)
        self.catalog_tab.catalog_changed.connect(self._on_catalog_modified)
        self.catalog_tab.toners_changed.connect(self.toners_updated.emit)
        self.catalog_tab.typo_services_changed.connect(self.typo_services_updated.emit)
        self.catalog_tab.price_changed.connect(self.price_updated.emit)
        self._pages.addWidget(_wrap_scroll(self.catalog_tab))

        # ==================== Page 4: Бэкап (Dedicated tab!) ====================
        tab_bkp = QWidget()
        tab_bkp.setObjectName("SetPageBackup")
        tab_bkp.setStyleSheet("QWidget#SetPageBackup { background: transparent; }")
        tb_lay = QVBoxLayout(tab_bkp)
        tb_lay.setContentsMargins(8, 6, 8, 6)
        tb_lay.setSpacing(10)

        bkp_box = QGroupBox("Ежедневный бэкап (Картриджи + Принтеры + Типография + полный откат .zip)")
        bl1 = QVBoxLayout(bkp_box)
        bl1.setSpacing(8)
        last_bkp = str(config.get("last_backup_date") or "ещё не создавался")
        self.bkp_lbl = QLabel(
            f"Последний бэкап: <b>{last_bkp}</b><br>"
            f"Сохраняются Excel (картриджи, принтеры, типография) и полная точка отката (.zip, хранятся 14 дней).<br>"
            f"Папка хранения: <code>{get_backups_dir()}</code>"
        )
        self.bkp_lbl.setWordWrap(True)
        b_row1 = QHBoxLayout()
        btn_bkp_now = QPushButton("Сделать бэкап сейчас")
        btn_bkp_now.setObjectName("PrimaryBtn")
        btn_bkp_now.clicked.connect(self._run_backup_now)
        btn_restore_bkp = QPushButton("Восстановить из бэкапа (.zip)...")
        btn_restore_bkp.clicked.connect(self._restore_backup_from_zip)
        btn_open_bkp = QPushButton("Открыть папку бэкапов")
        btn_open_bkp.clicked.connect(lambda: self._open_folder(get_backups_dir()))
        b_row1.addWidget(btn_bkp_now)
        b_row1.addWidget(btn_restore_bkp)
        b_row1.addWidget(btn_open_bkp)
        b_row1.addStretch()
        bl1.addWidget(self.bkp_lbl)
        bl1.addLayout(b_row1)
        tb_lay.addWidget(bkp_box)

        trash_box = QGroupBox("Корзина удалённых записей (30 дней) и локальный журнал ввода")
        tr_lay = QVBoxLayout(trash_box)
        tr_lay.setSpacing(7)
        tr_cnt = self.cache_db.count_deleted_trash()
        self.trash_info_lbl = QLabel(
            "В корзине хранятся все удалённые строки из Картриджей, Принтеров и Компьютеров (30 дней). "
            "Дополнительно каждая новая запись дублируется в файл <code>recovery_journal.jsonl</code> (никогда не затирается синхронизацией)."
        )
        self.trash_info_lbl.setWordWrap(True)
        self.trash_info_lbl.setStyleSheet("QLabel { color: #566573; font-size: 8.7pt; background: transparent; border: none; }")
        tr_row = QHBoxLayout()
        tr_row.setSpacing(8)
        self.btn_open_trash = QPushButton(f"Открыть Корзину удалённых ({tr_cnt})...")
        self.btn_open_trash.setObjectName("PrimaryBtn")
        self.btn_open_trash.setFixedHeight(28)
        self.btn_open_trash.clicked.connect(self._open_deleted_trash_dialog)
        btn_open_rjournal = QPushButton("Показать журнал ввода (.jsonl)")
        btn_open_rjournal.setFixedHeight(28)
        btn_open_rjournal.clicked.connect(self._reveal_recovery_journal)
        tr_row.addWidget(self.btn_open_trash)
        tr_row.addWidget(btn_open_rjournal)
        tr_row.addStretch(1)
        tr_lay.addWidget(self.trash_info_lbl)
        tr_lay.addLayout(tr_row)
        tb_lay.addWidget(trash_box)

        price_bkp_box = QGroupBox("Резервная копия прайса (локально в папке программы)")
        bl2 = QVBoxLayout(price_bkp_box)
        bl2.setSpacing(8)
        price_bkp_file = get_app_dir() / "backup" / "Прайс_резерв.xlsx"
        self.price_bkp_lbl = QLabel(
            f"Файл резервной копии прайса обновляется автоматически после каждой правки цен:<br>"
            f"<code>{price_bkp_file}</code>"
        )
        self.price_bkp_lbl.setWordWrap(True)
        b_row2 = QHBoxLayout()
        btn_price_bkp = QPushButton("Обновить резерв прайса (.xlsx)")
        btn_price_bkp.clicked.connect(self._run_price_backup_now)
        btn_open_pbkp = QPushButton("Открыть папку backup/")
        btn_open_pbkp.clicked.connect(lambda: self._open_folder(get_app_dir() / "backup"))
        b_row2.addWidget(btn_price_bkp)
        b_row2.addWidget(btn_open_pbkp)
        b_row2.addStretch()
        bl2.addWidget(self.price_bkp_lbl)
        bl2.addLayout(b_row2)
        tb_lay.addWidget(price_bkp_box)
        tb_lay.addStretch(1)

        self._pages.addWidget(_wrap_scroll(tab_bkp))

        # ==================== Page 5: Администрирование (защищено админ-паролем) ====================
        self._admin_gate_stack = QStackedWidget()

        lock_page = QWidget()
        lock_page.setObjectName("SetAdminLockPage")
        lock_page.setStyleSheet("QWidget#SetAdminLockPage { background: transparent; }")
        lp_lay = QVBoxLayout(lock_page)
        lp_lay.setContentsMargins(20, 20, 20, 20)
        lp_lay.addStretch(1)

        lock_card = QFrame()
        lock_card.setObjectName("AdminLockCard")
        lock_card.setMaximumWidth(460)
        lock_card.setStyleSheet(
            "QFrame#AdminLockCard { background-color: #F8FAFB; border: 1.5px solid #CFD8DC; border-radius: 10px; }"
        )
        lc_lay = QVBoxLayout(lock_card)
        lc_lay.setContentsMargins(22, 18, 22, 18)
        lc_lay.setSpacing(10)

        lc_title = QLabel("🔒 Раздел «Администрирование»")
        lc_title.setStyleSheet("QLabel { font-size: 11.5pt; font-weight: 700; color: #1B4F72; background: transparent; border: none; }")
        lc_desc = QLabel(
            "Здесь находятся системные параметры офиса:<br>"
            "• управление пользователями (Мастер-админ) и удалёнными обновлениями;<br>"
            "• автопереход на лист «2027» в начале года;<br>"
            "• задание стартового номера картриджей в Google и размер пачки бронирования;<br>"
            "• настройка пароля администратора и пароля Прайса / Отчётов."
        )
        lc_desc.setWordWrap(True)
        lc_desc.setStyleSheet("QLabel { color: #566573; font-size: 9pt; background: transparent; border: none; }")

        lp_in_row = QHBoxLayout()
        lp_in_row.setSpacing(8)
        self.admin_unlock_edit = QLineEdit()
        self.admin_unlock_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.admin_unlock_edit.setFixedHeight(30)
        self.admin_unlock_edit.setPlaceholderText("Введите пароль администратора...")
        self.admin_unlock_edit.returnPressed.connect(self._unlock_admin_tab)
        btn_admin_unlock = QPushButton("Разблокировать")
        btn_admin_unlock.setObjectName("PrimaryBtn")
        btn_admin_unlock.setFixedHeight(30)
        btn_admin_unlock.clicked.connect(self._unlock_admin_tab)
        lp_in_row.addWidget(self.admin_unlock_edit, 1)
        lp_in_row.addWidget(btn_admin_unlock)

        self.admin_unlock_err_lbl = QLabel("")
        self.admin_unlock_err_lbl.setStyleSheet("QLabel { color: #C0392B; font-size: 8.8pt; background: transparent; border: none; }")
        self.admin_unlock_err_lbl.setVisible(False)

        lc_lay.addWidget(lc_title)
        lc_lay.addWidget(lc_desc)
        lc_lay.addSpacing(4)
        lc_lay.addLayout(lp_in_row)
        lc_lay.addWidget(self.admin_unlock_err_lbl)

        lp_center = QHBoxLayout()
        lp_center.addStretch(1)
        lp_center.addWidget(lock_card)
        lp_center.addStretch(1)
        lp_lay.addLayout(lp_center)
        lp_lay.addStretch(1)
        self._admin_gate_stack.addWidget(lock_page)

        tab_admin = QWidget()
        tab_admin.setObjectName("SetPageAdmin")
        tab_admin.setStyleSheet("QWidget#SetPageAdmin { background: transparent; }")
        ta_lay = QVBoxLayout(tab_admin)
        ta_lay.setContentsMargins(8, 6, 8, 6)
        ta_lay.setSpacing(10)

        adm_top = QHBoxLayout()
        adm_top_lbl = QLabel("<b>Режим администратора разблокирован</b> — изменения сохранятся при нажатии «Сохранить».")
        adm_top_lbl.setStyleSheet("QLabel { color: #145A32; font-size: 9pt; background: transparent; border: none; }")
        btn_lock_admin = QPushButton("Заблокировать раздел")
        btn_lock_admin.setFixedHeight(26)
        btn_lock_admin.clicked.connect(self._lock_admin_tab)
        adm_top.addWidget(adm_top_lbl, 1)
        adm_top.addWidget(btn_lock_admin)
        ta_lay.addLayout(adm_top)

        adm_users_box = QGroupBox("Пользователи и управление рабочими местами (Мастер-админ)")
        au_lay = QHBoxLayout(adm_users_box)
        au_lay.setSpacing(10)
        au_desc = QLabel(
            "Просмотр всех ПК офиса, версий программы, редактирование и удаление дублей профилей, "
            "а также удалённая рассылка обновлений по локальной сети."
        )
        au_desc.setWordWrap(True)
        au_desc.setStyleSheet("QLabel { color: #566573; font-size: 8.8pt; background: transparent; border: none; }")
        self.btn_user_admin = QPushButton("Открыть Мастер-админ...")
        self.btn_user_admin.setObjectName("PrimaryBtn")
        self.btn_user_admin.setFixedHeight(30)
        self.btn_user_admin.clicked.connect(self.open_user_admin_requested.emit)
        au_lay.addWidget(au_desc, 1)
        au_lay.addWidget(self.btn_user_admin)
        ta_lay.addWidget(adm_users_box)

        adm_num_box = QGroupBox("Нумерация картриджей и переход на новый год")
        an_form = QFormLayout(adm_num_box)
        an_form.setSpacing(9)

        self.chk_auto_2027 = QCheckBox(
            "С 01.01.2027 автоматически создать и перейти на лист «2027» (картриджи, принтеры и компьютеры)"
        )
        self.chk_auto_2027.setToolTip(
            "До Нового года записи идут в текущие активные листы (например, 2023 и Принтеры), "
            "а 1 января 2027 программа сама создаст лист «2027» и переведёт прежние листы в архив."
        )
        self.chk_auto_2027.setChecked(bool(config.get("auto_rollover_2027", True)))
        an_form.addRow("Автопереход года:", self.chk_auto_2027)

        counter_row = QHBoxLayout()
        counter_row.setSpacing(8)
        self.counter_spin = QSpinBox()
        self.counter_spin.setRange(1, 9_999_999)
        self.counter_spin.setValue(int(config.get("counter_start", 38082)))
        self.counter_spin.setMaximumWidth(150)
        btn_apply_counter = QPushButton("Задать стартовый № в Google")
        btn_apply_counter.clicked.connect(self._push_counter)
        counter_row.addWidget(self.counter_spin)
        counter_row.addWidget(btn_apply_counter)
        counter_row.addStretch(1)
        an_form.addRow("Стартовый № картриджей:", counter_row)

        bsize_row = QHBoxLayout()
        bsize_row.setSpacing(8)
        self.block_size_spin = QSpinBox()
        self.block_size_spin.setRange(1, 50)
        self.block_size_spin.setSuffix(" шт.")
        self.block_size_spin.setValue(max(1, min(50, int(config.get("counter_block_size", 5) or 5))))
        self.block_size_spin.setMaximumWidth(110)
        self.block_size_spin.valueChanged.connect(self._on_block_size_changed)
        bsize_hint = QLabel("Бронируется только при нажатии «+ Новый №» (меньше пачка — меньше разрыв между мастерами).")
        bsize_hint.setWordWrap(True)
        bsize_hint.setStyleSheet("QLabel { color: #566573; font-size: 8.5pt; background: transparent; border: none; }")
        bsize_row.addWidget(self.block_size_spin)
        bsize_row.addWidget(bsize_hint, 1)
        an_form.addRow("Размер пачки номеров:", bsize_row)

        ta_lay.addWidget(adm_num_box)

        adm_maint_box = QGroupBox("Обслуживание Google Таблиц (убрать пустые разрывы)")
        am_lay = QVBoxLayout(adm_maint_box)
        am_lay.setSpacing(6)
        am_desc = QLabel(
            "Автоматически находит и безопасно удаляет только полностью пустые строки между записями "
            "на активном листе картриджей (сохраняя все данные, даты и зелёные счета) и обновляет ссылки в листе «Детали»."
        )
        am_desc.setWordWrap(True)
        am_desc.setStyleSheet("QLabel { color: #566573; font-size: 8.7pt; background: transparent; border: none; }")
        am_row = QHBoxLayout()
        am_row.setSpacing(8)
        self.compact_table_combo = QComboBox()
        self.compact_table_combo.setFixedHeight(28)
        self.compact_table_combo.setMinimumWidth(190)
        for _t in config.get_tables():
            if not _t.get("is_local"):
                self.compact_table_combo.addItem(str(_t.get("name") or "Журнал"), dict(_t))
        self.btn_compact_gaps = QPushButton("Проверить и убрать пустые строки...")
        self.btn_compact_gaps.setObjectName("PrimaryBtn")
        self.btn_compact_gaps.setFixedHeight(28)
        self.btn_compact_gaps.clicked.connect(self._start_scan_empty_gaps)
        am_row.addWidget(QLabel("Таблица:"))
        am_row.addWidget(self.compact_table_combo)
        am_row.addWidget(self.btn_compact_gaps)
        am_row.addStretch(1)
        self.compact_status_lbl = QLabel("")
        self.compact_status_lbl.setWordWrap(True)
        self.compact_status_lbl.setStyleSheet("QLabel { color: #1B4F72; font-size: 8.6pt; background: transparent; border: none; }")
        self.compact_status_lbl.setVisible(False)
        am_lay.addWidget(am_desc)
        am_lay.addLayout(am_row)
        am_lay.addWidget(self.compact_status_lbl)
        ta_lay.addWidget(adm_maint_box)

        self._compact_worker: Optional[_CompactSheetWorker] = None

        adm_pwd_box = QGroupBox("Управление паролями")
        ap_form = QFormLayout(adm_pwd_box)
        ap_form.setSpacing(10)

        admin_pwd_row = QHBoxLayout()
        admin_pwd_row.setSpacing(8)
        self.lbl_admin_pwd_state = QLabel("")
        btn_chg_admin_pwd = QPushButton("Изменить пароль администратора...")
        btn_chg_admin_pwd.setFixedHeight(28)
        btn_chg_admin_pwd.clicked.connect(self._change_admin_password_dialog)
        admin_pwd_row.addWidget(self.lbl_admin_pwd_state, 1)
        admin_pwd_row.addWidget(btn_chg_admin_pwd)
        ap_form.addRow("Пароль администратора:", admin_pwd_row)

        price_pwd_row = QHBoxLayout()
        price_pwd_row.setSpacing(8)
        self.lbl_price_pwd_state = QLabel("")
        btn_chg_price_pwd = QPushButton("Задать / Изменить пароль Прайса...")
        btn_chg_price_pwd.setFixedHeight(28)
        btn_chg_price_pwd.clicked.connect(self._change_price_password_dialog)
        price_pwd_row.addWidget(self.lbl_price_pwd_state, 1)
        price_pwd_row.addWidget(btn_chg_price_pwd)
        ap_form.addRow("Пароль Прайса / Отчётов:", price_pwd_row)

        self._refresh_password_status_labels()
        ta_lay.addWidget(adm_pwd_box)
        ta_lay.addStretch(1)

        self._admin_gate_stack.addWidget(_wrap_scroll(tab_admin))
        self._pages.addWidget(self._admin_gate_stack)

        # ==================== Bottom Dialog Buttons ====================
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Сохранить")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self._save_and_close)
        buttons.rejected.connect(self._cancel_and_close)
        root.addWidget(buttons)

        self._refresh_email_label()
        self._refresh_system_table_label()
        self._refresh_table_list(rebuild_colors=False)
        self._refresh_printers_label()
        self._refresh_computers_label()
        self._refresh_local_files_list(rebuild_colors=False)
        self._rebuild_tabs_and_colors_table()
        self._switch_nav_page(0)
        fit_dialog_to_screen(self, 880, 610, parent=parent, min_w=640, min_h=420)

    def _jump_to_masters_catalog(self) -> None:
        self._switch_nav_page(3)
        self.catalog_tab._select_section("masters")

    def _switch_nav_page(self, idx: int) -> None:
        if idx == 0 and hasattr(self, 'masters_summary_lbl'):
            ml = list(self.config.get('masters') or [])
            self.masters_summary_lbl.setText((', '.join(ml[:6]) + ('...' if len(ml) > 6 else '')) or 'Не заданы')
        if idx == 3:
            self.catalog_tab.ensure_loaded()
        if idx == 5:
            self._admin_gate_stack.setCurrentIndex(1 if self._master_admin_unlocked else 0)
            if not self._master_admin_unlocked:
                self.admin_unlock_err_lbl.setVisible(False)
                self.admin_unlock_edit.clear()
                QTimer.singleShot(30, self.admin_unlock_edit.setFocus)
            else:
                self._refresh_password_status_labels()
        self._pages.setCurrentIndex(idx)
        if idx == 1:
            self.tabs_colors_table.updateGeometries()
            self.tabs_colors_table.viewport().update()
        for i, btn in enumerate(self._nav_buttons):
            is_sel = i == idx
            btn.setChecked(is_sel)
            if is_sel:
                btn.setStyleSheet(
                    "QPushButton { background-color: #198744; color: #FFFFFF; border: 1px solid #145A32; "
                    "border-radius: 7px; font-weight: 700; padding: 4px 14px; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background-color: #FFFFFF; color: #34495E; border: 1px solid #CFD8DC; "
                    "border-radius: 7px; font-weight: 500; padding: 4px 14px; }"
                    "QPushButton:hover { background-color: #F4F8F6; border-color: #85929E; }"
                )

    def _refresh_reserve_label(self) -> None:
        res_nums = self.config.get_reserved_numbers()
        if res_nums:
            res_text = f"<b>{len(res_nums)} шт.</b> ({res_nums[0]}–{res_nums[-1]}) — готово для работы онлайн и офлайн"
        else:
            res_text = "Пока 0 шт. (зарезервируется автоматически при подключении)"
        self.reserve_lbl.setText(res_text)

    def _reserve_extra_block_now(self) -> None:
        main_tbl = self.config.get_main_table()
        if not main_tbl:
            QMessageBox.information(self, "Запас номеров", "Сначала подключите основную Google Таблицу.")
            return
        try:
            self._apply_draft_to_config(save=False)
            self.sheets.reset_client()
            b_size = max(1, int(self.block_size_spin.value() if hasattr(self, "block_size_spin") else (self.config.get("counter_block_size", 5) or 5)))
            master = str(self.config.get_user_profile().get("user_name") or self.config.get("current_master") or "Костя")
            s_num, e_num = self.sheets.reserve_number_block(main_tbl, master=master, block_size=b_size)
            self.config.add_reserved_block(s_num, e_num)
            self.counter_spin.setValue(int(self.config.get("counter_start", e_num + 1)))
            self._refresh_reserve_label()
            QMessageBox.information(self, "Запас пополнен", f"Забронирован дополнительный блок: {s_num}–{e_num}.")
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка бронирования", f"Не удалось получить блок номеров из Google:\n{exc}")

    def _reset_pc_profile_now(self) -> None:
        ans = QMessageBox.question(
            self,
            "Новый профиль для этого ПК",
            "Создать отдельный профиль для этого компьютера?\n\n"
            "• Выдаст новый уникальный сетевой ID (коллеги увидят этот ПК в сети)\n"
            "• Очистит чужую переписку, принятые файлы чата, чужой буфер «В работе» и чужой запас номеров\n"
            "• Все подключённые Google Таблицы, ключ, прайс, справочники и настройки сохранятся\n\n"
            "Программа быстро перезапустится и предложит выбрать имя и аватарку.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self._apply_draft_to_config(save=False)
        try:
            self.cache_db.purge_workstation_private_data(get_app_dir())
        except Exception:
            pass
        self.config.reset_workstation_identity(autosave=True)
        self.restart_requested = True
        self.accept()

    def _apply_ui_scale_button(self) -> None:
        val = clamp_ui_scale_pct(int(self.ui_scale_spin.value()))
        self._apply_draft_to_config(save=True)
        self._initial_ui_scale = val
        self._applied_ui_scale = val
        ans = QMessageBox.question(
            self,
            "Масштаб интерфейса",
            f"Масштаб {val}% сохранён. Для плавного и чёткого отображения без зависаний\n"
            f"нужно быстро перезапустить программу (1–2 сек.). Перезапустить сейчас?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.restart_requested = True
            self.accept()

    def _reset_ui_scale_100(self) -> None:
        self.ui_scale_spin.setValue(100)

    def _open_folder(self, folder_path: Any) -> None:
        from pathlib import Path as _P
        p = _P(folder_path)
        p.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.resolve())))

    def _run_price_backup_now(self) -> None:
        try:
            from app.price_data import export_price_backup_xlsx
            out = get_app_dir() / "backup" / "Прайс_резерв.xlsx"
            path = export_price_backup_xlsx(self.cache_db.get_price_items(), out)
            QMessageBox.information(self, "Резервная копия прайса", f"Таблица прайса сохранена:\n{path}")
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка", f"Не удалось сохранить резервную копию прайса:\n{exc}")

    def _on_catalog_modified(self) -> None:
        self.catalog_was_modified = True
        main_tbl = self.config.get_main_table()
        if main_tbl:
            self.cache_db.replace_pending_catalog_sync(main_tbl["spreadsheet_id"], main_tbl["name"])
        self._update_arch_stats_label()

    def _update_arch_stats_label(self) -> None:
        st = self.cache_db.get_stats()
        pst = self.cache_db.get_printer_stats()
        self.arch_status_lbl.setText(
            f"В локальном кэше: картриджи (архив) — <b>{st['archive']:,}</b>, "
            f"принтеры (архив) — <b>{pst['archive']:,}</b>, "
            f"клиентов — <b>{st['orgs']:,}</b>, картриджей — <b>{st['models']:,}</b>, моделей техники — <b>{pst['devices']:,}</b>.".replace(
                ",", " "
            )
        )

    def _start_archive_load(self) -> None:
        self._apply_draft_to_config(save=True)
        active_cart_ids = [str(t.get("spreadsheet_id") or "") for t in self.tables_draft if t.get("spreadsheet_id")]
        prn_id = str((self.printers_draft or {}).get("spreadsheet_id") or "")
        comp_id = str((self.computers_draft or {}).get("spreadsheet_id") or "")
        self.cache_db.purge_disconnected_tables(active_cart_ids, printers_file_id=prn_id, computers_file_id=comp_id)
        self.sheets.reset_client()
        if not self.tables_draft and not self.printers_draft and not self.computers_draft:
            QMessageBox.warning(self, "Нет таблиц", "Сначала добавьте Google Таблицу картриджей, принтеров или компьютеров.")
            return

        self.btn_load_arch.setEnabled(False)
        self.arch_progress.setVisible(True)
        self.arch_status_lbl.setText("Запуск загрузки архивов...")

        active_year = self.year_edit.text().strip() or "2027"
        prn_active_sheet = self.printers_sheet_edit.text().strip() or "Принтеры"
        comp_active_sheet = self.computers_sheet_edit.text().strip() or "Компьютеры"
        self._archive_worker = ArchiveLoadWorker(
            self.sheets,
            self.tables_draft,
            self.cache_db,
            active_year=active_year,
            force=self.chk_force_arch.isChecked(),
            printers_table=self.printers_draft,
            printers_active_sheet=prn_active_sheet,
            computers_table=self.computers_draft,
            computers_active_sheet=comp_active_sheet,
        )
        self._archive_worker.progress.connect(self.arch_status_lbl.setText)
        self._archive_worker.finished_ok.connect(self._on_archive_done)
        self._archive_worker.failed.connect(self._on_archive_failed)
        self._archive_worker.start()

    def _on_archive_done(self, grand_total: int, lines: List[str]) -> None:
        self.btn_load_arch.setEnabled(True)
        self.arch_progress.setVisible(False)
        self.catalog_was_modified = True
        self.catalog_tab.refresh_all()
        self._update_arch_stats_label()
        self.archives_loaded.emit()

        st = self.cache_db.get_stats()
        details = "\n".join(lines) if lines else "Архивных листов (кроме активного года) не обнаружено."
        QMessageBox.information(
            self,
            "Загрузка архивов завершена",
            f"{details}\n\n"
            f"Всего в справочниках теперь:\n"
            f"• Клиентов: {st['orgs']:,}\n"
            f"• Моделей картриджей: {st['models']:,}\n"
            f"• Архивных записей: {st['archive']:,}".replace(",", " "),
        )

    def _on_archive_failed(self, err: str) -> None:
        self.btn_load_arch.setEnabled(True)
        self.arch_progress.setVisible(False)
        self._update_arch_stats_label()
        QMessageBox.critical(self, "Ошибка загрузки архивов", err)

    def _scroll_work_page_to_bottom(self) -> None:
        if getattr(self, "_work_scroll", None) is not None:
            sb = self._work_scroll.verticalScrollBar()
            if sb is not None:
                sb.setValue(sb.maximum())

    def _check_updates_now(self) -> None:
        if self._update_worker is not None and self._update_worker.isRunning():
            return
        self.btn_check_upd.setEnabled(False)
        self.btn_install_upd.setVisible(False)
        self.upd_progress.setRange(0, 0)
        self.upd_progress.setVisible(True)
        self.upd_status_lbl.setStyleSheet("color: #1B4F72; font-size: 9pt;")
        self.upd_status_lbl.setText("Подключение к GitHub Releases...")
        QTimer.singleShot(20, self._scroll_work_page_to_bottom)

        w = UpdateCheckerThread(manual=True)
        w.status_update.connect(self.upd_status_lbl.setText)
        w.download_progress.connect(self._on_upd_progress)
        w.update_ready.connect(self._on_upd_ready)
        w.up_to_date.connect(self._on_upd_uptodate)
        w.check_failed.connect(self._on_upd_failed)
        self._update_worker = w
        w.start()

    def _on_upd_progress(self, new_ver: str, pct: int) -> None:
        self.upd_progress.setRange(0, 100)
        self.upd_progress.setValue(pct)
        self.upd_status_lbl.setText(f"Скачивание X-Сервис v{new_ver}: {pct}%...")

    def _on_upd_ready(self, new_ver: str, file_path: str) -> None:
        self._downloaded_update_path = file_path
        self.btn_check_upd.setEnabled(True)
        self.upd_progress.setRange(0, 100)
        self.upd_progress.setValue(100)
        self.upd_status_lbl.setStyleSheet("color: #145A32; font-weight: 600; font-size: 9.5pt;")
        self.upd_status_lbl.setText(f"Версия v{new_ver} скачана и готова к установке!")
        self.btn_install_upd.setVisible(True)
        QTimer.singleShot(20, self._scroll_work_page_to_bottom)
        self.update_downloaded.emit(new_ver, file_path)

    def _on_upd_uptodate(self, cur_ver: str) -> None:
        self.btn_check_upd.setEnabled(True)
        self.upd_progress.setVisible(False)
        self.upd_status_lbl.setStyleSheet("color: #145A32; font-size: 9pt;")
        self.upd_status_lbl.setText(f"Установлена самая актуальная версия X-Сервис v{cur_ver}.")

    def _on_upd_failed(self, err: str) -> None:
        self.btn_check_upd.setEnabled(True)
        self.upd_progress.setVisible(False)
        self.upd_status_lbl.setStyleSheet("color: #922B21; font-size: 9pt;")
        self.upd_status_lbl.setText(err)

    def _install_downloaded_update(self) -> None:
        if self._downloaded_update_path:
            self.update_install_requested.emit(self._downloaded_update_path)
            self.accept()

    def _open_deleted_trash_dialog(self) -> None:
        dlg = _DeletedTrashDialog(self.cache_db, parent=self)
        dlg.restored_any.connect(self.trash_restored.emit)
        dlg.exec()
        if hasattr(self, "btn_open_trash"):
            self.btn_open_trash.setText(f"Открыть Корзину удалённых ({self.cache_db.count_deleted_trash()})...")

    def _reveal_recovery_journal(self) -> None:
        jp = get_recovery_journal_path()
        if jp.exists():
            reveal_file_in_explorer(jp)
        else:
            QMessageBox.information(
                self,
                "Журнал ввода",
                f"Файл локального журнала ввода ещё пуст (создастся автоматически при добавлении первой новой записи):\n{jp}",
            )

    def _run_backup_now(self) -> None:
        active_year = self.year_edit.text().strip() or "2027"
        try:
            xlsx_path = create_daily_backup_xlsx(self.cache_db, active_year=active_year, force=True)
            snap_path = create_full_snapshot_zip(self.cache_db, self.config, force=True)
            today = datetime.now().strftime("%Y-%m-%d")
            self.config.set("last_backup_date", today)
            self.bkp_lbl.setText(
                f"Последний бэкап: <b>{today}</b><br>"
                f"Сохраняются Excel (картриджи, принтеры, типография) и полная точка отката (.zip, хранятся 14 дней).<br>"
                f"Папка хранения: <code>{get_backups_dir()}</code>"
            )
            parts = []
            if xlsx_path:
                parts.append(f"• Excel (журналы): {xlsx_path}")
            if snap_path:
                parts.append(f"• Полный снимок (.zip): {snap_path}")
            QMessageBox.information(
                self,
                "Бэкап создан",
                "Резервная копия успешно сохранена:\n\n" + "\n".join(parts),
            )
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка бэкапа", str(exc))

    def _restore_backup_from_zip(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "Выберите файл полного бэкапа (X-Service_snapshot_*.zip)",
            str(get_backups_dir()),
            "Архив бэкапа (*.zip);;Все файлы (*.*)",
        )
        if not path_str:
            return
        ans = QMessageBox.question(
            self,
            "Восстановление из бэкапа",
            f"Восстановить базу данных и настройки из файла:\n{Path(path_str).name}?\n\n"
            "Текущие данные будут предварительно сохранены как .pre_restore, "
            "после чего программа перезапустится.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        ok, msg = restore_from_snapshot_zip(Path(path_str))
        if ok:
            QMessageBox.information(
                self,
                "Восстановление завершено",
                f"{msg}\n\nСейчас программа перезапустится для применения восстановленной базы.",
            )
            self.restart_requested = True
            self.accept()
        else:
            QMessageBox.critical(self, "Ошибка восстановления", msg)

    def _refresh_email_label(self) -> None:
        self.config.set("credentials_path", self.cred_edit.text().strip(), autosave=False)
        email = self.config.read_service_account_email()
        if email:
            self.email_label.setText(f"Email робота: <b>{email}</b>")
            self.email_label.setStyleSheet("color: #145A32;")
        else:
            self.email_label.setText("Файл credentials.json пока не найден или повреждён.")
            self.email_label.setStyleSheet("color: #B03A2E;")

    def is_admin_unlocked(self) -> bool:
        return bool(self._master_admin_unlocked)

    def _unlock_admin_tab(self) -> None:
        entered = self.admin_unlock_edit.text().strip()
        expected = self.config.get_master_admin_password()
        if entered != expected:
            self.admin_unlock_err_lbl.setText("Неверный пароль администратора.")
            self.admin_unlock_err_lbl.setVisible(True)
            self.admin_unlock_edit.selectAll()
            self.admin_unlock_edit.setFocus()
            return
        self._master_admin_unlocked = True
        self.admin_unlock_err_lbl.setVisible(False)
        self.admin_unlock_edit.clear()
        self._refresh_password_status_labels()
        self._admin_gate_stack.setCurrentIndex(1)

    def _lock_admin_tab(self) -> None:
        self._master_admin_unlocked = False
        self.admin_unlock_edit.clear()
        self.admin_unlock_err_lbl.setVisible(False)
        self._admin_gate_stack.setCurrentIndex(0)

    def _on_block_size_changed(self, val: int) -> None:
        n = max(1, int(val or 5))
        if hasattr(self, "btn_reserve_more"):
            self.btn_reserve_more.setText(f"+{n} в запас")
            self.btn_reserve_more.setToolTip(f"Заранее забронировать ещё {n} уникальных номеров в Google для этого ПК")

    def _refresh_password_status_labels(self) -> None:
        if not hasattr(self, "lbl_admin_pwd_state"):
            return
        cur_adm = self.config.get_master_admin_password()
        if cur_adm == "55555":
            self.lbl_admin_pwd_state.setText("<span style='color:#B9770E;'>Установлен стандартный (55555) — рекомендуем задать свой</span>")
        else:
            self.lbl_admin_pwd_state.setText(f"<b style='color:#145A32;'>Задан пользовательский пароль</b> ({len(cur_adm)} симв.)")

        cur_pr = str(self.config.get("price_password", "1234") or "").strip()
        if not cur_pr or cur_pr == "1234":
            self.lbl_price_pwd_state.setText("<span style='color:#B9770E;'>Установлен стандартный (1234)</span>")
        else:
            self.lbl_price_pwd_state.setText(f"<b style='color:#145A32;'>Задан пользовательский пароль</b> ({len(cur_pr)} симв.)")

    def _change_admin_password_dialog(self) -> None:
        cur_adm = self.config.get_master_admin_password()
        dlg = _PasswordChangeDialog(
            title="Смена пароля администратора",
            description=(
                "Этот пароль защищает раздел «Администрирование», управление пользователями (Мастер-админ), "
                "подключение таблиц и удаление/склейку записей в справочниках."
            ),
            require_current=True,
            current_expected=cur_adm,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.config.set_master_admin_password(dlg.new_password(), autosave=True)
            self._refresh_password_status_labels()
            QMessageBox.information(self, "Пароль обновлён", "Новый пароль администратора успешно сохранён.")

    def _change_price_password_dialog(self) -> None:
        dlg = _PasswordChangeDialog(
            title="Пароль Прайса и Отчётов",
            description=(
                "Этот пароль используется для разблокировки редактирования Прайса и доступа к разделу Отчётов."
            ),
            require_current=False,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.config.set("price_password", dlg.new_password(), autosave=True)
            self._refresh_password_status_labels()
            QMessageBox.information(self, "Пароль обновлён", "Новый пароль Прайса и Отчётов успешно сохранён.")

    def _ensure_master_admin_unlocked(self, action_label: str = "изменения настроек таблиц") -> bool:
        if self._master_admin_unlocked:
            return True
        pwd, ok = QInputDialog.getText(
            self,
            "Доступ главного администратора",
            f"Для {action_label} введите пароль главного администратора:",
            QLineEdit.EchoMode.Password,
        )
        if not ok:
            return False
        if str(pwd or "").strip() != self.config.get_master_admin_password():
            QMessageBox.warning(self, "Доступ запрещён", "Неверный пароль главного администратора.")
            return False
        self._master_admin_unlocked = True
        if hasattr(self, "_admin_gate_stack"):
            self._admin_gate_stack.setCurrentIndex(1)
            self._refresh_password_status_labels()
        return True

    def _refresh_system_table_label(self) -> None:
        if self.system_table_draft and self.system_table_draft.get("spreadsheet_id"):
            sid = str(self.system_table_draft.get("spreadsheet_id") or "")
            nm = str(self.system_table_draft.get("name") or "База X-Сервис")
            self.sys_status_lbl.setText(
                f"Подключена отдельная База: <b>«{nm}»</b> (ID: <code>{sid[:24]}...</code>). "
                f"Все служебные листы (Прайс, Справочники, Загруженность, Типография, Профили, Счётчик) "
                f"хранятся только здесь — рабочие файлы картриджей и принтеров остаются чистыми."
            )
            self.sys_status_lbl.setStyleSheet("color: #145A32;")
        else:
            self.sys_status_lbl.setText(
                "Не задана (служебные листы хранятся в главной ★ таблице картриджей). "
                "Рекомендуем создать пустую Google Таблицу «База X-Сервис» и подключить её сюда."
            )
            self.sys_status_lbl.setStyleSheet("color: #566573;")

    def _edit_system_table(self) -> None:
        if not self._ensure_master_admin_unlocked("подключения Системной таблицы"):
            return
        cur = self.system_table_draft or {"name": "База X-Сервис", "url": ""}
        dlg = TableEditDialog(
            name=cur.get("name", "База X-Сервис"),
            url=cur.get("url", ""),
            is_main=False,
            show_main_checkbox=False,
            show_theme_picker=False,
            parent=self,
        )
        dlg.setWindowTitle("Подключение Системной таблицы (База X-Сервис)")
        if dlg.exec() == QDialog.DialogCode.Accepted:
            res = dlg.get_result()
            self.system_table_draft = {
                "name": res["name"],
                "url": res["url"],
                "spreadsheet_id": res["spreadsheet_id"],
            }
            self._refresh_system_table_label()

    def _clear_system_table(self) -> None:
        if not self.system_table_draft:
            return
        if not self._ensure_master_admin_unlocked("отключения Системной таблицы"):
            return
        self.system_table_draft = None
        self._refresh_system_table_label()

    def _export_diagnostic_log(self, extra_notes: str = "") -> None:
        try:
            self._apply_draft_to_config(save=False)
            out_path = export_diagnostic_report(self.config, cache_db=self.cache_db, extra_notes=extra_notes)
            reveal_file_in_explorer(out_path)
            QMessageBox.information(
                self,
                "Лог для диагностики сохранён",
                f"Файл создан и открыт в Проводнике:\n{out_path}\n\n"
                "Ключи доступа, пароли и чаты в файл НЕ попадают — можно смело отправлять для разбора ошибок.",
            )
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка выгрузки лога", f"Не удалось сохранить файл диагностики:\n{exc}")

    def _collect_all_test_targets(self) -> List[Dict[str, Any]]:
        targets: List[Dict[str, Any]] = []
        cart_sheet = self.year_edit.text().strip() or "2027"
        prn_sheet = self.printers_sheet_edit.text().strip() or "Принтеры"
        comp_sheet = self.computers_sheet_edit.text().strip() or "Компьютеры"

        if self.system_table_draft and self.system_table_draft.get("spreadsheet_id"):
            targets.append(
                {
                    "label": f"База X-Сервис ({self.system_table_draft.get('name') or 'Системная'})",
                    "spreadsheet_id": str(self.system_table_draft.get("spreadsheet_id") or ""),
                    "expected_sheet": "",
                    "is_local": False,
                }
            )
        for t in self.tables_draft:
            if t and t.get("spreadsheet_id"):
                targets.append(
                    {
                        "label": f"Картриджи · {t.get('name') or 'Сотрудник'}",
                        "spreadsheet_id": str(t.get("spreadsheet_id") or ""),
                        "expected_sheet": cart_sheet,
                        "is_local": False,
                    }
                )
        if self.printers_draft and self.printers_draft.get("spreadsheet_id"):
            sid = str(self.printers_draft.get("spreadsheet_id") or "")
            targets.append(
                {
                    "label": "Принтеры",
                    "spreadsheet_id": sid,
                    "expected_sheet": prn_sheet,
                    "is_local": (sid == "LOCAL_PRINTERS_TEST"),
                }
            )
        if self.computers_draft and self.computers_draft.get("spreadsheet_id"):
            sid = str(self.computers_draft.get("spreadsheet_id") or "")
            targets.append(
                {
                    "label": "Компьютеры",
                    "spreadsheet_id": sid,
                    "expected_sheet": comp_sheet,
                    "is_local": (sid == "LOCAL_COMPUTERS_TEST"),
                }
            )
        return targets

    def _test_all_connections(self) -> None:
        if self._conn_test_worker is not None and self._conn_test_worker.isRunning():
            return
        self._apply_draft_to_config(save=False)
        clear_bypass_route_cache()
        self.sheets.reset_client()

        targets = self._collect_all_test_targets()
        if not targets:
            QMessageBox.information(self, "Проверка связи", "Не подключено ни одной Google Таблицы.")
            return

        prog_dlg = QDialog(self)
        prog_dlg.setWindowTitle("Проверка связи со всеми таблицами")
        prog_dlg.setModal(True)
        prog_dlg.setFixedWidth(430)
        pl = QVBoxLayout(prog_dlg)
        pl.setContentsMargins(16, 14, 16, 14)
        pl.setSpacing(10)
        lbl = QLabel(f"Подключение к Google Таблицам (0/{len(targets)})...")
        lbl.setWordWrap(True)
        bar = QProgressBar()
        bar.setRange(0, len(targets))
        bar.setValue(0)
        bar.setFixedHeight(18)
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_cancel = QPushButton("Отмена")
        btn_row.addWidget(btn_cancel)
        pl.addWidget(lbl)
        pl.addWidget(bar)
        pl.addLayout(btn_row)

        worker = _AllTablesTestWorker(self.sheets, targets, parent=self)
        self._conn_test_worker = worker
        self._conn_test_dlg = prog_dlg

        def _on_prog(idx: int, tot: int, text: str) -> None:
            bar.setRange(0, max(1, tot))
            bar.setValue(max(0, idx - 1))
            lbl.setText(text)

        def _on_cancel() -> None:
            worker.cancel()
            try:
                worker.progress.disconnect()
                worker.finished_results.disconnect()
            except Exception:
                pass
            prog_dlg.reject()

        def _on_done(results: Any) -> None:
            bar.setValue(bar.maximum())
            if prog_dlg.isVisible():
                prog_dlg.accept()
            self._conn_test_dlg = None
            self._show_unified_test_report(list(results or []))

        btn_cancel.clicked.connect(_on_cancel)
        prog_dlg.rejected.connect(worker.cancel)
        worker.progress.connect(_on_prog)
        worker.finished_results.connect(_on_done)
        worker.start()
        prog_dlg.exec()

    def _show_unified_test_report(self, results: List[Dict[str, Any]]) -> None:
        from html import escape as _esc

        ok_cnt = sum(1 for r in results if r.get("status") == "ok")
        warn_cnt = sum(1 for r in results if r.get("status") == "warn")
        err_cnt = sum(1 for r in results if r.get("status") == "error")
        loc_cnt = sum(1 for r in results if r.get("status") == "local")
        total = len(results)

        if err_cnt == 0 and warn_cnt == 0:
            summary_title = f"✅ Все таблицы на связи ({ok_cnt + loc_cnt} из {total} ОК)"
        elif err_cnt == 0:
            summary_title = f"⚠️ Связь есть, но есть замечания по листам: ОК — {ok_cnt}, предупреждений — {warn_cnt}"
        else:
            summary_title = f"❌ Есть проблемы со связью: ОК — {ok_cnt}, предупреждений — {warn_cnt}, ошибок — {err_cnt}"

        plain_lines: List[str] = [summary_title, ""]
        html_blocks: List[str] = []

        for r in results:
            st = str(r.get("status") or "error")
            lbl = str(r.get("label") or "Таблица")
            msg = str(r.get("message") or "")
            if st == "ok":
                ico, bg, bd, fg = "✅", "#EAFAF1", "#A9DFBF", "#145A32"
            elif st == "warn":
                ico, bg, bd, fg = "⚠️", "#FEF9E7", "#F7DC6F", "#7D6608"
            elif st == "local":
                ico, bg, bd, fg = "📄", "#EBF5FB", "#AED6F1", "#1B4F72"
            else:
                ico, bg, bd, fg = "❌", "#FDEDEC", "#F5B7B1", "#922B21"
            plain_lines.append(f"{ico} {lbl}: {msg}")
            html_blocks.append(
                f"<div style='background:{bg}; border:1px solid {bd}; border-radius:6px; "
                f"padding:7px 10px; margin-bottom:7px; color:{fg};'>"
                f"<b>{ico} {_esc(lbl)}</b><br>"
                f"<span style='color:#2C3E50;'>{_esc(msg).replace(chr(10), '<br>')}</span>"
                f"</div>"
            )

        # Append active network route summary from bypass proxy
        bd_info = get_bypass_diagnostics()
        routes = bd_info.get("cached_routes") or {}
        if routes:
            rt_str = ", ".join(f"{h} → {ip}" for h, ip in sorted(routes.items()))
            plain_lines.append("")
            plain_lines.append(f"Маршрут шлюза TLS/DPI: {rt_str}")
            html_blocks.append(
                f"<div style='color:#566573; font-size:8.6pt; margin-top:6px;'>"
                f"<b>Маршрут шлюза TLS/DPI:</b> {_esc(rt_str)}</div>"
            )

        dlg = _UnifiedTestReportDialog(
            summary_title=summary_title,
            report_plain="\n".join(plain_lines),
            report_html="".join(html_blocks),
            on_export_log_cb=self._export_diagnostic_log,
            parent=self,
        )
        dlg.exec()

    def _broadcast_tables_to_office(self) -> None:
        if not self._ensure_master_admin_unlocked("рассылки настроек таблиц коллегам"):
            return
        self._apply_draft_to_config(save=True)
        self.sheets.reset_client()
        self.broadcast_tables_requested.emit()

    def _open_google_setup_guide_pdf(self) -> None:
        self.config.set("credentials_path", self.cred_edit.text().strip(), autosave=False)
        email = self.config.read_service_account_email()
        open_setup_guide_pdf(parent=self, robot_email=email)

    def _refresh_local_files_list(self, rebuild_colors: bool = True) -> None:
        self.local_tbl_widget.setRowCount(len(self.local_files_draft))
        for i, item in enumerate(self.local_files_draft):
            pal = get_theme_palette(item.get("theme", "mint"), item.get("custom_color", ""))
            tpl_lbl = LOCAL_TEMPLATE_META.get(str(item.get("template") or "custom"), LOCAL_TEMPLATE_META["custom"])["label"]
            self.local_tbl_widget.setItem(i, 0, QTableWidgetItem(str(item.get("name") or "")))
            self.local_tbl_widget.setItem(i, 1, QTableWidgetItem(tpl_lbl))
            self.local_tbl_widget.setItem(i, 2, QTableWidgetItem(str(item.get("file_path") or "")))
            self.local_tbl_widget.setItem(i, 3, QTableWidgetItem(make_color_dot_icon(pal["dot"]), pal["name"]))
        if rebuild_colors and hasattr(self, "tabs_colors_table"):
            self._rebuild_tabs_and_colors_table()

    def _add_local_file(self) -> None:
        if not self._ensure_master_admin_unlocked("добавления локального файла"):
            return
        next_theme = default_theme_for_index(len(self.tables_draft) + len(self.local_files_draft) + 1)
        dlg = LocalFileEditDialog(theme=next_theme, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.local_files_draft.append(dlg.get_result())
            self._refresh_local_files_list()

    def _edit_local_file(self) -> None:
        row = self.local_tbl_widget.currentRow()
        if row < 0 or row >= len(self.local_files_draft):
            return
        if not self._ensure_master_admin_unlocked("изменения локального файла"):
            return
        cur = self.local_files_draft[row]
        dlg = LocalFileEditDialog(
            uid=cur.get("uid", ""),
            name=cur.get("name", ""),
            file_path=cur.get("file_path", ""),
            template=cur.get("template", "custom"),
            theme=cur.get("theme", "mint"),
            custom_color=cur.get("custom_color", ""),
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.local_files_draft[row] = dlg.get_result()
            self._refresh_local_files_list()

    def _del_local_file(self) -> None:
        row = self.local_tbl_widget.currentRow()
        if row < 0 or row >= len(self.local_files_draft):
            return
        if not self._ensure_master_admin_unlocked("удаления локального файла из списка"):
            return
        nm = self.local_files_draft[row].get("name", "")
        ans = QMessageBox.question(
            self,
            "Отключить локальный файл",
            f"Убрать вкладку «{nm}» из программы?\n(Сам файл .xlsx на диске останется нетронутым.)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.local_files_draft.pop(row)
            self._refresh_local_files_list()

    def _open_local_file_in_excel(self) -> None:
        row = self.local_tbl_widget.currentRow()
        if row < 0 or row >= len(self.local_files_draft):
            QMessageBox.information(self, "Открыть в Excel", "Выберите файл в списке локальных файлов.")
            return
        fpath = resolve_local_excel_path(str(self.local_files_draft[row].get("file_path") or ""))
        if not fpath.exists():
            QMessageBox.warning(self, "Файл не найден", f"Файл не найден на диске:\n{fpath}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(fpath.resolve())))

    def _browse_cred(self) -> None:
        if not self._ensure_master_admin_unlocked("смены файла ключа credentials.json"):
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите credentials.json", "", "JSON файлы (*.json);;Все файлы (*.*)"
        )
        if path:
            self.cred_edit.setText(make_portable_path(path))
            self._refresh_email_label()

    def _copy_email(self) -> None:
        self.config.set("credentials_path", self.cred_edit.text().strip(), autosave=False)
        email = self.config.read_service_account_email()
        if email:
            QApplication.clipboard().setText(email)
            QMessageBox.information(self, "Скопировано", f"Адрес скопирован в буфер:\n{email}")
        else:
            QMessageBox.warning(self, "Нет ключа", "Сначала выберите корректный credentials.json.")

    def _refresh_table_list(self, rebuild_colors: bool = True) -> None:
        self.tbl_widget.setRowCount(len(self.tables_draft))
        for i, item in enumerate(self.tables_draft):
            pal = get_theme_palette(item.get("theme", "mint"), item.get("custom_color", ""))
            self.tbl_widget.setItem(i, 0, QTableWidgetItem(item["name"]))
            theme_item = QTableWidgetItem(make_color_dot_icon(pal["dot"]), pal["name"])
            self.tbl_widget.setItem(i, 1, theme_item)
            self.tbl_widget.setItem(i, 2, QTableWidgetItem(item["spreadsheet_id"]))
            self.tbl_widget.setItem(i, 3, QTableWidgetItem("★ Да" if item.get("is_main") else ""))
        if rebuild_colors and hasattr(self, "tabs_colors_table"):
            self._rebuild_tabs_and_colors_table()

    def _set_single_main(self, main_index: int) -> None:
        for i, item in enumerate(self.tables_draft):
            item["is_main"] = i == main_index

    def _add_table(self) -> None:
        if not self._ensure_master_admin_unlocked("добавления таблицы"):
            return
        next_theme = default_theme_for_index(len(self.tables_draft))
        dlg = TableEditDialog(is_main=(len(self.tables_draft) == 0), theme=next_theme, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            res = dlg.get_result()
            self.tables_draft.append(res)
            if res["is_main"]:
                self._set_single_main(len(self.tables_draft) - 1)
            self._refresh_table_list()

    def _edit_table(self) -> None:
        if not self._ensure_master_admin_unlocked("изменения таблицы"):
            return
        row = self.tbl_widget.currentRow()
        if row < 0 or row >= len(self.tables_draft):
            return
        cur = self.tables_draft[row]
        dlg = TableEditDialog(
            cur["name"],
            cur["url"],
            cur.get("is_main", False),
            cur.get("theme", "mint"),
            cur.get("custom_color", ""),
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            res = dlg.get_result()
            self.tables_draft[row] = res
            if res["is_main"]:
                self._set_single_main(row)
            self._refresh_table_list()

    def _del_table(self) -> None:
        if not self._ensure_master_admin_unlocked("удаления таблицы"):
            return
        row = self.tbl_widget.currentRow()
        if row < 0 or row >= len(self.tables_draft):
            return
        self.tables_draft.pop(row)
        if self.tables_draft and not any(t.get("is_main") for t in self.tables_draft):
            self.tables_draft[0]["is_main"] = True
        self._refresh_table_list()

    def _test_connections(self) -> None:
        if not self.tables_draft:
            QMessageBox.information(self, "Проверка", "Добавьте хотя бы одну Google Таблицу.")
            return
        self._test_all_connections()

    def _start_scan_empty_gaps(self) -> None:
        if self._compact_worker is not None and self._compact_worker.isRunning():
            return
        tbl = self.compact_table_combo.currentData() if hasattr(self, "compact_table_combo") else None
        if not isinstance(tbl, dict) or not tbl.get("spreadsheet_id"):
            QMessageBox.information(self, "Обслуживание", "Нет подключённых Google Таблиц картриджей.")
            return
        sid = str(tbl["spreadsheet_id"])
        if self.cache_db.has_pending_ops_for_file(sid):
            QMessageBox.warning(
                self,
                "Ожидание синхронизации",
                f"По таблице «{tbl.get('name')}» есть ещё не отправленные локальные записи.\n"
                "Дождитесь статуса «● Онлайн» и повторите проверку.",
            )
            return
        active_year = str(self.config.get("active_year", "2023") or "2023")
        self.btn_compact_gaps.setEnabled(False)
        self.compact_table_combo.setEnabled(False)
        self.compact_status_lbl.setText(f"Сканирование листа «{active_year}» таблицы «{tbl.get('name')}»...")
        self.compact_status_lbl.setVisible(True)

        w = _CompactSheetWorker(self.sheets, tbl, self.cache_db, active_year, mode="scan", parent=self)
        w.progress.connect(self.compact_status_lbl.setText)
        w.finished_ok.connect(lambda res, t=tbl, yr=active_year: self._on_scan_gaps_done(res, t, yr))
        w.failed.connect(self._on_compact_failed)
        self._compact_worker = w
        w.start()

    def _on_scan_gaps_done(self, info: Dict[str, Any], tbl: Dict[str, Any], active_year: str) -> None:
        self.btn_compact_gaps.setEnabled(True)
        self.compact_table_combo.setEnabled(True)
        total_empty = int(info.get("total_empty_rows") or 0)
        total_gaps = int(info.get("total_gaps") or 0)
        non_empty = int(info.get("non_empty_rows") or 0)
        det_cnt = int(info.get("details_to_update") or 0)
        first_gap = int(info.get("first_gap_row") or 0)
        tname = str(tbl.get("name") or "")

        if total_empty <= 0:
            self.compact_status_lbl.setText(f"Готово: в таблице «{tname}» (лист «{active_year}») пустых разрывов нет.")
            QMessageBox.information(
                self,
                "Проверка завершена",
                f"В таблице «{tname}» (лист «{active_year}») пустых разрывов нет — все {non_empty:,} строк уже идут подряд.".replace(",", " "),
            )
            return

        self.compact_status_lbl.setText(
            f"Найдено разрывов: {total_gaps} (пустых строк: {total_empty:,}, начиная со строки {first_gap:,}).".replace(",", " ")
        )
        ans = QMessageBox.question(
            self,
            "Убрать пустые строки",
            f"В таблице «{tname}» (лист «{active_year}») найдено:\n"
            f"• Разрывов между записями: {total_gaps}\n"
            f"• Полностью пустых строк для удаления: {total_empty:,} (начиная со строки {first_gap:,})\n"
            f"• Записей с данными (останутся нетронутыми): {non_empty:,}\n"
            f"• Ссылок в листе «Детали» для автообновления: {det_cnt}\n\n"
            f"Все записи, даты и зелёные счета полностью сохранятся.\n"
            f"Попросите коллег 15 секунд не добавлять новые записи в «{tname}».\n\n"
            f"Выполнить сжатие пустых строк сейчас?".replace(",", " "),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        self.btn_compact_gaps.setEnabled(False)
        self.compact_table_combo.setEnabled(False)
        self.compact_status_lbl.setText("Запуск безопасного сжатия пустых строк...")
        w = _CompactSheetWorker(self.sheets, tbl, self.cache_db, active_year, mode="compact", parent=self)
        w.progress.connect(self.compact_status_lbl.setText)
        w.finished_ok.connect(lambda res, tn=tname, yr=active_year: self._on_compact_done(res, tn, yr))
        w.failed.connect(self._on_compact_failed)
        self._compact_worker = w
        w.start()

    def _on_compact_done(self, res: Dict[str, Any], tname: str, active_year: str) -> None:
        self.btn_compact_gaps.setEnabled(True)
        self.compact_table_combo.setEnabled(True)
        rem_rows = int(res.get("removed_rows") or 0)
        rem_gaps = int(res.get("removed_gaps") or 0)
        upd_det = int(res.get("updated_details") or 0)
        new_last = int(res.get("new_last_row") or 0)
        self.compact_status_lbl.setText(
            f"Выполнено: удалено {rem_rows:,} пустых строк ({rem_gaps} разрывов), обновлено «Детали»: {upd_det}.".replace(",", " ")
        )
        self.archives_loaded.emit()
        QMessageBox.information(
            self,
            "Таблица приведена в порядок",
            f"Таблица «{tname}» (лист «{active_year}») успешно сжата!\n\n"
            f"• Удалено пустых строк: {rem_rows:,} ({rem_gaps} разрывов)\n"
            f"• Обновлено ссылок в листе «Детали»: {upd_det}\n"
            f"• Новая последняя строка листа: {new_last:,}\n\n"
            f"Локальный кэш уже обновлён. Остальные ПК подтянут порядок автоматически (или по кнопке «Обновить»).".replace(",", " "),
        )

    def _on_compact_failed(self, err: str) -> None:
        self.btn_compact_gaps.setEnabled(True)
        self.compact_table_combo.setEnabled(True)
        self.compact_status_lbl.setText(f"Ошибка: {err}")
        QMessageBox.critical(self, "Ошибка обслуживания таблицы", f"Не удалось выполнить сжатие пустых строк:\n\n{err}")

    def _push_counter(self) -> None:
        self._apply_draft_to_config(save=False)
        self.sheets.reset_client()
        main_tbl = self.config.get_main_table()
        if not main_tbl:
            QMessageBox.warning(self, "Нет таблицы", "Сначала добавьте хотя бы одну Google Таблицу.")
            return
        val = self.counter_spin.value()
        block_size = max(1, int(self.block_size_spin.value() if hasattr(self, "block_size_spin") else (self.config.get("counter_block_size", 5) or 5)))
        try:
            self.sheets.set_next_counter_value(main_tbl, val, block_size=block_size)
            self.reserve_lbl.setText("Запас сброшен — новый блок стартует ровно с " + str(val))
            QMessageBox.information(
                self,
                "Счётчик обновлён",
                f"Следующий блок номеров в таблице «{main_tbl['name']}» начнётся с {val}.",
            )
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка", str(exc))

    def _refresh_printers_label(self) -> None:
        if self.printers_draft and self.printers_draft.get("spreadsheet_id"):
            sid = str(self.printers_draft.get("spreadsheet_id") or "")
            pal = get_theme_palette(
                self.printers_draft.get("theme", "sky"),
                self.printers_draft.get("custom_color", ""),
            )
            if sid == "LOCAL_PRINTERS_TEST":
                self.prn_status_lbl.setText(
                    f"<b>Локальный тест: «{self.printers_draft['name']}»</b> "
                    f"(данные из Excel на этом ПК; можно переключить на Google Таблицу в любой момент)"
                )
            else:
                self.prn_status_lbl.setText(
                    f"Подключена вкладка <b>«{self.printers_draft['name']}»</b> "
                    f"(схема: {pal['name']}, ID: <code>{sid[:22]}...</code>)"
                )
            self.prn_status_lbl.setStyleSheet("color: #145A32;")
        else:
            self.prn_status_lbl.setText(
                "Не подключена. Нажмите «Google Таблица...» или «Тест: загрузить Excel» для локальной проверки."
            )
            self.prn_status_lbl.setStyleSheet("color: #566573;")

    def _import_local_printers_excel(self) -> None:
        if not self._ensure_master_admin_unlocked("импорта локального Excel"):
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Выберите файл Excel с ремонтами техники (Принтеры.xlsx)",
            "",
            "Excel (*.xlsx);;Все файлы (*.*)",
        )
        if not path:
            return
        try:
            import re as _re
            import openpyxl
            from datetime import datetime as _dt, date as _date
            from app.date_utils import normalize_date_str
            from app.sheets_api import SERVICE_SHEETS

            wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
            active_year = str(self.config.get("active_year", "2027"))
            total_loaded = 0
            sheets_loaded = 0

            def _cell_str(v) -> str:
                if v is None:
                    return ""
                if isinstance(v, (_dt, _date)):
                    return v.strftime("%d.%m.%Y")
                if isinstance(v, float) and v.is_integer():
                    return str(int(v))
                return str(v).strip()

            def _is_hdr(vals_list) -> bool:
                joined = " ".join(str(c or "").strip().lower() for c in vals_list[:9])
                if not joined:
                    return True
                if ("клиент" in joined and ("принтер" in joined or "работ" in joined or "аппарат" in joined)) or "принтеры-учёт" in joined:
                    return True
                if "записывать технику очень просто" in joined:
                    return True
                return False

            for sname in wb.sheetnames:
                title = str(sname).strip()
                if not title or title in SERVICE_SHEETS:
                    continue
                ws = wb[sname]
                recs = []
                row_idx = 0
                for raw_row in ws.iter_rows(values_only=True):
                    row_idx += 1
                    vals = [_cell_str(x) for x in (raw_row or ())]
                    if not any(vals):
                        continue
                    while len(vals) < 10:
                        vals.append("")
                    if row_idx <= 6 and _is_hdr(vals):
                        continue

                    client = vals[0].strip()
                    device = vals[1].strip()
                    serial = vals[2].strip()
                    counter = vals[3].strip()
                    work = vals[4].strip()
                    date_str = normalize_date_str(vals[5])
                    master = vals[6].strip()
                    work_time = vals[7].strip()
                    cost = vals[8].strip()
                    comment = vals[9].strip()

                    if not (client or device or serial or work):
                        continue

                    # Legacy 6-column sheets without S/n & Counter
                    if not date_str and vals[3].strip() and _re.match(r"^\d{2,4}[-./]\d{1,2}[-./]\d{2,4}", vals[3].strip()):
                        date_str = normalize_date_str(vals[3])
                        work = vals[2].strip()
                        cost = vals[4].strip()
                        master = vals[5].strip()
                        serial = ""
                        counter = ""

                    recs.append(
                        {
                            "row_num": row_idx,
                            "client": client,
                            "device": device,
                            "serial": serial,
                            "counter": counter,
                            "work": work,
                            "date_str": date_str,
                            "master": master,
                            "work_time": work_time,
                            "cost": cost,
                            "comment": comment,
                        }
                    )
                if recs:
                    is_arch = False  # В тестовом режиме Excel все листы открыты с шапкой ввода
                    self.cache_db.replace_printer_sheet_records(
                        "LOCAL_PRINTERS_TEST",
                        "Принтеры (тест)",
                        title,
                        is_archive=is_arch,
                        records=recs,
                    )
                    total_loaded += len(recs)
                    sheets_loaded += 1
            wb.close()

            if total_loaded == 0:
                QMessageBox.warning(self, "Тест Принтеры", "Не удалось найти записи в выбранном Excel-файле.")
                return

            self.printers_draft = {
                "name": "Принтеры (тест)",
                "spreadsheet_id": "LOCAL_PRINTERS_TEST",
                "url": "local://test",
                "theme": "sky",
                "custom_color": "",
                "is_local_test": True,
            }
            self._refresh_printers_label()
            self._update_arch_stats_label()
            QMessageBox.information(
                self,
                "Локальный тест «Принтеры»",
                f"Загружено {total_loaded:,} записей из {sheets_loaded} листов.\n\n"
                "Нажмите «Сохранить» внизу Настроек — откроется вкладка «Принтеры (тест)», "
                "а также «Поиск: Принтеры» и раздел «Отчёты → Техника».".replace(",", " "),
            )
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка импорта Excel", f"Не удалось прочитать Excel-файл:\n{exc}")

    def _edit_printers_table(self) -> None:
        if not self._ensure_master_admin_unlocked("изменения таблицы Принтеров"):
            return
        cur = self.printers_draft or {"name": "Принтеры", "url": "", "theme": "sky", "custom_color": ""}
        dlg = TableEditDialog(
            name=cur.get("name", "Принтеры"),
            url=cur.get("url", ""),
            is_main=False,
            theme=cur.get("theme", "sky"),
            custom_color=cur.get("custom_color", ""),
            show_main_checkbox=False,
            parent=self,
        )
        dlg.setWindowTitle("Подключение Google Таблицы «Принтеры»")
        if dlg.exec() == QDialog.DialogCode.Accepted:
            res = dlg.get_result()
            res.pop("is_main", None)
            self.printers_draft = res
            self._refresh_printers_label()
            self._rebuild_tabs_and_colors_table()

    def _clear_printers_table(self) -> None:
        if not self._ensure_master_admin_unlocked("отключения таблицы Принтеров"):
            return
        if not self.printers_draft:
            return
        self.printers_draft = None
        self._refresh_printers_label()
        self._rebuild_tabs_and_colors_table()

    def _test_printers_connection(self) -> None:
        if self.printers_draft and self.printers_draft.get("spreadsheet_id") == "LOCAL_PRINTERS_TEST":
            QMessageBox.information(self, "Локальный тест", "Сейчас включён локальный тестовый режим из Excel (без Google Диска).")
            return
        if not self.printers_draft or not self.printers_draft.get("spreadsheet_id"):
            QMessageBox.information(self, "Проверка", "Сначала подключите Google Таблицу «Принтеры».")
            return
        self._test_all_connections()

    def _refresh_computers_label(self) -> None:
        if not self.computers_draft or not self.computers_draft.get("spreadsheet_id"):
            self.comp_status_lbl.setText(
                "<span style='color:#7F8C8D;'>Не подключена. Нажмите «Google Таблица...» чтобы подключить "
                "таблицу «Компьютеры» (13 колонок: Тип, Устройство, 2-й мастер, Отдать 2-му, Наша выручка).</span>"
            )
            return
        sid = str(self.computers_draft.get("spreadsheet_id") or "")
        nm = str(self.computers_draft.get("name") or "Компьютеры")
        st = self.cache_db.get_computer_stats()
        if sid == "LOCAL_COMPUTERS_TEST":
            self.comp_status_lbl.setText(
                f"<b style='color:#B9770E;'>Локальный тест: {nm}</b>  •  "
                f"Загружено записей ПК: <b>{st['total']:,}</b>".replace(",", " ")
            )
        else:
            short_id = (sid[:18] + "…") if len(sid) > 20 else sid
            self.comp_status_lbl.setText(
                f"<b style='color:#1E8449;'>Подключена: {nm}</b> (ID: <code>{short_id}</code>)  •  "
                f"В кэше: <b>{st['total']:,}</b> записей ПК".replace(",", " ")
            )

    def _edit_computers_table(self) -> None:
        if not self._ensure_master_admin_unlocked("изменения таблицы Компьютеров"):
            return
        cur = self.computers_draft or {"name": "Компьютеры", "url": "", "theme": "peach", "custom_color": ""}
        dlg = TableEditDialog(
            name=cur.get("name", "Компьютеры"),
            url=cur.get("url", ""),
            is_main=False,
            theme=cur.get("theme", "peach"),
            custom_color=cur.get("custom_color", ""),
            show_main_checkbox=False,
            parent=self,
        )
        dlg.setWindowTitle("Подключение Google Таблицы «Компьютеры»")
        if dlg.exec() == QDialog.DialogCode.Accepted:
            res = dlg.get_result()
            res.pop("is_main", None)
            self.computers_draft = res
            self._refresh_computers_label()
            self._rebuild_tabs_and_colors_table()

    def _clear_computers_table(self) -> None:
        if not self._ensure_master_admin_unlocked("отключения таблицы Компьютеров"):
            return
        if not self.computers_draft:
            return
        self.computers_draft = None
        self._refresh_computers_label()
        self._rebuild_tabs_and_colors_table()

    def _test_computers_connection(self) -> None:
        if self.computers_draft and self.computers_draft.get("spreadsheet_id") == "LOCAL_COMPUTERS_TEST":
            QMessageBox.information(self, "Локальный тест", "Сейчас включён локальный тестовый режим из Excel (без Google Диска).")
            return
        if not self.computers_draft or not self.computers_draft.get("spreadsheet_id"):
            QMessageBox.information(self, "Проверка", "Сначала подключите Google Таблицу «Компьютеры».")
            return
        self._test_all_connections()

    def _import_local_computers_excel(self) -> None:
        if not self._ensure_master_admin_unlocked("импорта тестового Excel Компьютеров"):
            return
        fp, _ = QFileDialog.getOpenFileName(
            self,
            "Выберите файл Excel с ремонтами ПК (Компьютеры.xlsx)",
            "",
            "Excel (*.xlsx)",
        )
        if not fp:
            return
        try:
            import openpyxl
            wb = openpyxl.load_workbook(fp, read_only=True, data_only=True)
            total_loaded = 0
            for sname in wb.sheetnames:
                if sname.strip() == "Сводка":
                    continue
                ws = wb[sname]
                raw_rows = []
                for row in ws.iter_rows(values_only=True):
                    raw_rows.append(["" if v is None else (v.strftime("%d.%m.%Y") if hasattr(v, "strftime") else str(v)) for v in row[:13]])
                recs = self.sheets._parse_computer_rows(raw_rows, start_row=1)
                if recs:
                    total_loaded += self.cache_db.replace_computer_sheet_records(
                        file_id="LOCAL_COMPUTERS_TEST",
                        file_name="Компьютеры (тест)",
                        sheet_name=sname.strip(),
                        is_archive=(sname.strip() != "Компьютеры"),
                        records=recs,
                    )
            wb.close()
            if total_loaded == 0:
                QMessageBox.warning(self, "Тест Компьютеры", "Не удалось найти записи в выбранном Excel-файле.")
                return
            self.computers_draft = {
                "name": "Компьютеры (тест)",
                "url": "LOCAL_COMPUTERS_TEST",
                "spreadsheet_id": "LOCAL_COMPUTERS_TEST",
                "theme": "peach",
                "custom_color": "",
            }
            self._refresh_computers_label()
            self._rebuild_tabs_and_colors_table()
            QMessageBox.information(
                self,
                "Локальный тест «Компьютеры»",
                f"Загружено {total_loaded:,} записей ПК из Excel.\n\n"
                "Нажмите «Сохранить» внизу Настроек — откроется вкладка «Компьютеры (тест)», "
                "а также «Поиск: Техника» и «Отчёты → Компьютеры».".replace(",", " "),
            )
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка чтения Excel", str(exc))


    def _sync_tabs_and_colors_draft(self) -> None:
        for key, cb in self._tab_vis_checks.items():
            if cb.isChecked():
                self._hidden_tabs_draft.discard(key)
            else:
                self._hidden_tabs_draft.add(key)

        for key, combo in self._tab_color_combos.items():
            theme_id = str(combo.currentData() or "mint")
            custom_hex = self._tab_custom_hex.get(key, "") if theme_id == "custom" else ""
            applied = False
            for t in self.tables_draft:
                if str(t.get("spreadsheet_id") or "") == key:
                    t["theme"] = theme_id
                    t["custom_color"] = custom_hex
                    applied = True
                    break
            if not applied and key == "printers" and self.printers_draft:
                self.printers_draft["theme"] = theme_id
                self.printers_draft["custom_color"] = custom_hex
                applied = True
            if not applied and key == "computers" and self.computers_draft:
                self.computers_draft["theme"] = theme_id
                self.computers_draft["custom_color"] = custom_hex
                applied = True
            if not applied and key.startswith("local:"):
                luid = key.split(":", 1)[1]
                for lf in self.local_files_draft:
                    if str(lf.get("uid") or "") == luid:
                        lf["theme"] = theme_id
                        lf["custom_color"] = custom_hex
                        applied = True
                        break
            if not applied:
                self._tab_colors_draft[key] = {"theme": theme_id, "custom_color": custom_hex}

    def _pick_tab_custom_color(self, key: str, combo: QComboBox, btn_pick: Optional[QPushButton] = None) -> None:
        cur = self._tab_custom_hex.get(key) or "#3498DB"
        col = QColorDialog.getColor(QColor(cur), self, "Выберите цвет вкладки")
        if col.isValid():
            hex_c = col.name()
            self._tab_custom_hex[key] = hex_c
            c_idx = combo.findData("custom")
            if c_idx >= 0:
                combo.setItemIcon(c_idx, make_color_dot_icon(hex_c))
                combo.setCurrentIndex(c_idx)
            if btn_pick is not None:
                btn_pick.setStyleSheet(
                    f"QPushButton {{ background-color: #FFFFFF; border: 2px solid {hex_c}; "
                    f"border-radius: 14px; padding: 0px; }}"
                    f"QPushButton:hover {{ background-color: #EAFAF1; border-color: #198744; }}"
                )

    def _rebuild_tabs_and_colors_table(self) -> None:
        if self._tab_vis_checks or self._tab_color_combos:
            self._sync_tabs_and_colors_draft()

        self._tab_vis_checks.clear()
        self._tab_color_combos.clear()

        for old_r in range(self.tabs_colors_table.rowCount()):
            for old_c in range(self.tabs_colors_table.columnCount()):
                old_w = self.tabs_colors_table.cellWidget(old_r, old_c)
                if old_w is not None:
                    self.tabs_colors_table.removeCellWidget(old_r, old_c)
                    old_w.hide()
                    old_w.setParent(None)
                    old_w.deleteLater()
        self.tabs_colors_table.clearContents()
        self.tabs_colors_table.setRowCount(0)

        entries: List[Dict[str, str]] = [
            {
                "key": "search_cartridges",
                "label": "Поиск: Картриджи",
                "default_theme": "mint",
            },
            {
                "key": "search_printers",
                "label": "Поиск: Техника",
                "default_theme": "sky",
            },
        ]
        for idx, t in enumerate(self.tables_draft):
            sid = str(t.get("spreadsheet_id") or "")
            if sid:
                entries.append(
                    {
                        "key": sid,
                        "label": f"Картриджи: {t.get('name', 'Таблица')}",
                        "theme": str(t.get("theme") or default_theme_for_index(idx)),
                        "custom_color": str(t.get("custom_color") or ""),
                    }
                )
        prn_label = f"Техника: {self.printers_draft['name']}" if self.printers_draft else "Принтеры (техника)"
        entries.append(
            {
                "key": "printers",
                "label": prn_label,
                "theme": str((self.printers_draft or {}).get("theme") or "lavender"),
                "custom_color": str((self.printers_draft or {}).get("custom_color") or ""),
            }
        )
        comp_label = f"ПК: {self.computers_draft['name']}" if self.computers_draft else "Компьютеры (ПК и электроника)"
        entries.append(
            {
                "key": "computers",
                "label": comp_label,
                "theme": str((self.computers_draft or {}).get("theme") or "peach"),
                "custom_color": str((self.computers_draft or {}).get("custom_color") or ""),
            }
        )
        for l_idx, lf in enumerate(self.local_files_draft):
            luid = str(lf.get("uid") or "")
            if luid:
                entries.append(
                    {
                        "key": f"local:{luid}",
                        "label": f"Локальный: {lf.get('name', 'Файл')}",
                        "theme": str(lf.get("theme") or default_theme_for_index(l_idx + 2)),
                        "custom_color": str(lf.get("custom_color") or ""),
                    }
                )
        entries.extend(
            [
                {"key": "typo", "label": "Типография", "default_theme": "peach"},
                {"key": "price", "label": "Прайс", "default_theme": "sand"},
                {"key": "reports", "label": "Отчёты", "default_theme": "rose"},
            ]
        )

        self.tabs_colors_table.setRowCount(len(entries))
        for r_i, ent in enumerate(entries):
            key = ent["key"]
            label = ent["label"]

            if "theme" in ent:
                cur_theme = ent["theme"]
                cur_custom = ent.get("custom_color", "")
            else:
                saved = self._tab_colors_draft.get(key) or self.config.get_tab_theme(key, ent.get("default_theme", "mint"))
                cur_theme = str(saved.get("theme") or ent.get("default_theme", "mint"))
                cur_custom = str(saved.get("custom_color") or "")

            self._tab_custom_hex[key] = cur_custom or "#3498DB"

            # Col 0: visibility checkbox centered
            chk_host = QWidget()
            chk_host.setObjectName("TabChkHost")
            chk_host.setStyleSheet("QWidget#TabChkHost { background: transparent; }")
            ch_l = QHBoxLayout(chk_host)
            ch_l.setContentsMargins(0, 0, 0, 0)
            ch_l.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cb = QCheckBox()
            cb.setChecked(key not in self._hidden_tabs_draft)
            ch_l.addWidget(cb)
            self._tab_vis_checks[key] = cb
            self.tabs_colors_table.setCellWidget(r_i, 0, chk_host)

            # Col 1: tab name
            it_lbl = QTableWidgetItem(label)
            self.tabs_colors_table.setItem(r_i, 1, it_lbl)

            # Col 2: color theme combo wrapped with vertical padding so row 0 never merges with header!
            combo_host = QWidget()
            combo_host.setObjectName("TabComboHost")
            combo_host.setStyleSheet("QWidget#TabComboHost { background: transparent; }")
            cm_l = QHBoxLayout(combo_host)
            cm_l.setContentsMargins(6, 5, 6, 5)
            combo = QComboBox()
            combo.setMinimumWidth(206)
            combo.setFixedHeight(28)
            for preset in PASTEL_PRESETS:
                combo.addItem(make_color_dot_icon(preset["dot"]), preset["name"], preset["id"])
            combo.addItem(make_color_dot_icon(self._tab_custom_hex[key]), "Свой цвет...", "custom")
            c_idx = combo.findData(cur_theme)
            combo.setCurrentIndex(c_idx if c_idx >= 0 else 0)
            cm_l.addWidget(combo)
            self._tab_color_combos[key] = combo
            self.tabs_colors_table.setCellWidget(r_i, 2, combo_host)

            # Col 3: clean circular palette icon button
            pal_host = QWidget()
            pal_host.setObjectName("TabPalHost")
            pal_host.setStyleSheet("QWidget#TabPalHost { background: transparent; }")
            pl_l = QHBoxLayout(pal_host)
            pl_l.setContentsMargins(8, 4, 8, 4)
            pl_l.setAlignment(Qt.AlignmentFlag.AlignCenter)
            btn_pick = QPushButton()
            btn_pick.setFixedSize(28, 28)
            btn_pick.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_pick.setIcon(make_palette_icon(18))
            btn_pick.setIconSize(QSize(18, 18))
            btn_pick.setToolTip("Выбрать свой цвет вкладки...")
            ring_col = self._tab_custom_hex[key] if cur_theme == "custom" else "#BDC3C7"
            btn_pick.setStyleSheet(
                f"QPushButton {{ background-color: #FFFFFF; border: 1.5px solid {ring_col}; "
                f"border-radius: 14px; padding: 0px; }}"
                f"QPushButton:hover {{ background-color: #EAFAF1; border-color: #198744; }}"
            )
            btn_pick.clicked.connect(
                lambda _c=False, k=key, cm=combo, bp=btn_pick: self._pick_tab_custom_color(k, cm, bp)
            )
            pl_l.addWidget(btn_pick)
            self.tabs_colors_table.setCellWidget(r_i, 3, pal_host)

    def _apply_draft_to_config(self, save: bool = True) -> None:
        self._sync_tabs_and_colors_draft()
        self.config.set("credentials_path", self.cred_edit.text().strip() or "credentials.json", autosave=False)
        self.config.set("google_dpi_bypass", bool(self.chk_dpi_bypass.isChecked()), autosave=False)
        self.config.set("google_proxy", self.proxy_edit.text().strip(), autosave=False)
        self.config.set_system_table(self.system_table_draft, autosave=False)
        self.config.set("tables", self.tables_draft, autosave=False)
        self.config.set_printers_table(self.printers_draft, autosave=False)
        self.config.set_computers_table(self.computers_draft, autosave=False)
        self.config.set_local_files(self.local_files_draft, autosave=False)
        self.config.set("tab_colors", self._tab_colors_draft, autosave=False)
        self.config.set_hidden_tabs(sorted(self._hidden_tabs_draft), autosave=False)
        new_yr = self.year_edit.text().strip() or "2027"
        new_prn_sh = self.printers_sheet_edit.text().strip() or "Принтеры"
        new_comp_sh = self.computers_sheet_edit.text().strip() or "Компьютеры"
        self.config.set("active_year", new_yr, autosave=False)
        self.config.set("printers_active_sheet", new_prn_sh, autosave=False)
        self.config.set("computers_active_sheet", new_comp_sh, autosave=False)
        self.config.set("auto_rollover_2027", bool(self.chk_auto_2027.isChecked()), autosave=False)
        if new_yr != "2027" or new_prn_sh != "2027" or new_comp_sh != "2027":
            self.config.set("rollover_2027_done", False, autosave=False)
        self.config.set("sync_mode", str(self.sync_mode_combo.currentData() or "lazy"), autosave=False)
        self.config.set("sync_interval_sec", int(self.sync_spin.value()), autosave=False)
        self.config.set("ui_scale_pct", clamp_ui_scale_pct(int(self.ui_scale_spin.value())), autosave=False)
        self.config.set("counter_start", int(self.counter_spin.value()), autosave=False)
        self.config.set("counter_block_size", max(1, int(self.block_size_spin.value())), autosave=False)
        want_autostart = bool(self.chk_autostart.isChecked())
        self.config.set("autostart_windows", want_autostart, autosave=False)
        self.config.set("minimize_to_tray", bool(self.chk_min_to_tray.isChecked()), autosave=False)
        self.config.set("typo_notify_mode", str(self.typo_notify_combo.currentData() or "printer"), autosave=False)
        self.config.set("motivation_enabled", bool(self.chk_motivation.isChecked()), autosave=False)
        if save:
            self.config.save()
            if os.name == "nt":
                ok_auto, err_auto = set_windows_autostart(want_autostart)
                if not ok_auto and err_auto:
                    QMessageBox.warning(
                        self,
                        "Автозапуск Windows",
                        f"Не удалось изменить параметр автозапуска:\n{err_auto}",
                    )

    def _can_safely_close(self) -> bool:
        if self._archive_worker is not None and self._archive_worker.isRunning():
            QMessageBox.information(
                self,
                "Идёт загрузка архивов",
                "Подождите, пожалуйста, завершения загрузки архивов из Google — "
                "закрытие окна во время записи в базу может повредить кэш.",
            )
            return False
        if self._update_worker is not None and self._update_worker.isRunning():
            try:
                self._update_worker.status_update.disconnect()
                self._update_worker.download_progress.disconnect()
                self._update_worker.update_ready.disconnect()
                self._update_worker.up_to_date.disconnect()
                self._update_worker.check_failed.disconnect()
            except Exception:
                pass
            self._update_worker.wait(1200)
        if self._conn_test_worker is not None and self._conn_test_worker.isRunning():
            self._conn_test_worker.cancel()
            try:
                self._conn_test_worker.progress.disconnect()
                self._conn_test_worker.finished_result.disconnect()
            except Exception:
                pass
        return True

    def reject(self) -> None:
        if not self._can_safely_close():
            return
        super().reject()

    def closeEvent(self, event) -> None:
        if not self._can_safely_close():
            event.ignore()
            return
        super().closeEvent(event)

    def _cancel_and_close(self) -> None:
        self.reject()

    def _save_and_close(self) -> None:
        if not self._can_safely_close():
            return
        self._sync_tabs_and_colors_draft()
        if self._tab_vis_checks and not any(cb.isChecked() for cb in self._tab_vis_checks.values()):
            QMessageBox.warning(
                self,
                "Видимые вкладки",
                "Нельзя отключить все вкладки сразу — оставьте включённой хотя бы одну.",
            )
            return
        new_scale = clamp_ui_scale_pct(int(self.ui_scale_spin.value()))
        self._apply_draft_to_config(save=True)
        self.sheets.reset_client()
        if new_scale != self._initial_ui_scale:
            ans = QMessageBox.question(
                self,
                "Масштаб интерфейса",
                f"Новый масштаб ({new_scale}%) применится после перезапуска программы.\nПерезапустить сейчас?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if ans == QMessageBox.StandardButton.Yes:
                self.restart_requested = True
        self.accept()
