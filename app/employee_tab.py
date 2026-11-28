import json
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QAbstractTableModel, QDate, QModelIndex, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import CacheDB
from app.config import AppConfig
from app.info_dialog import InfoDialog
from app.print_dialog import PrintPreviewDialog
from app.themes import get_theme_palette
from app.widgets import (
    WEAR_LABELS,
    SearchComboBox,
    WearSelectorWidget,
    get_row_status_icon,
    make_alert_icon,
    setup_persistent_header,
)


class EmployeeTableModel(QAbstractTableModel):
    HEADERS = ["Организация", "Картридж", "№", "Вып. работа", "Сотрудник", "Дата", "Сост. / !"]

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
            if col == 0:
                org = str(rec.get("org", ""))
                return "Физ. лицо (фл)" if org.lower() == "фл" else org
            if col == 1:
                return rec.get("cartridge", "")
            if col == 2:
                return rec.get("number", "")
            if col == 3:
                return rec.get("work", "")
            if col == 4:
                return rec.get("master", "")
            if col == 5:
                return rec.get("date_str", "")
            return ""

        if role == Qt.ItemDataRole.DecorationRole and col == 6:
            return get_row_status_icon(
                int(rec.get("wear") or 0),
                bool(str(rec.get("comment") or "").strip()),
                bool(rec.get("pending")),
            )

        if role == Qt.ItemDataRole.BackgroundRole and col == 0 and rec.get("billed"):
            return QBrush(QColor("#92D050"))

        if role == Qt.ItemDataRole.ForegroundRole and rec.get("pending") and col != 0:
            return QBrush(QColor("#7D6608"))

        if role == Qt.ItemDataRole.TextAlignmentRole and col in (2, 4, 5):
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


class EmployeeTab(QWidget):
    """Tabbed workspace for a single employee's Google Sheet with pastel theme and offline queue."""

    request_flush_queue = Signal()
    request_sync_table = Signal(str)  # spreadsheet_id
    request_reserve_numbers = Signal()
    request_push_lists = Signal()
    request_global_history = Signal(str)
    data_changed = Signal()

    def __init__(
        self,
        table_cfg: Dict[str, Any],
        config: AppConfig,
        cache_db: CacheDB,
        parent=None,
    ):
        super().__init__(parent)
        self.table_cfg = table_cfg
        self.config = config
        self.cache_db = cache_db
        self.active_year = str(config.get("active_year", "2027"))
        self.palette_cfg = get_theme_palette(
            table_cfg.get("theme", "mint"),
            table_cfg.get("custom_color", ""),
        )
        self._known_models: Dict[str, int] = {}  # lower -> 0(laser) / 1(inkjet)
        self._current_is_inkjet: bool = False

        self._build_ui()
        self._apply_pastel_theme()
        self.reload_autocomplete()
        self.refresh_sheet_combo()
        self.reload_table(scroll_to_bottom=True)
        self.update_reserve_badge()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(8)
        root.setContentsMargins(10, 8, 10, 8)

        # ==================== STEP-BY-STEP ENTRY CARD ====================
        self.form_card = QFrame()
        self.form_card.setObjectName("EmployeeFormCard")
        card_lay = QVBoxLayout(self.form_card)
        card_lay.setSpacing(7)
        card_lay.setContentsMargins(12, 9, 12, 9)

        # ---- Step 1: Client (Org vs Individual "фл") + Cartridge + New-Model Type ----
        row1 = QHBoxLayout()
        row1.setSpacing(6)

        self.client_group = QButtonGroup(self)
        self.rb_org = QRadioButton("Организация")
        self.rb_fl = QRadioButton("Физ. лицо (фл)")
        self.rb_org.setChecked(True)
        self.client_group.addButton(self.rb_org)
        self.client_group.addButton(self.rb_fl)
        self.rb_org.toggled.connect(self._on_client_mode_changed)

        self.org_combo = SearchComboBox("Начните вводить фирму...")
        self.org_combo.setMinimumWidth(240)

        self.btn_new_client = QPushButton("Новый клиент")
        self.btn_new_client.setToolTip("Сбросить фирму для перехода к следующему клиенту (для партии не нажимайте)")
        self.btn_new_client.clicked.connect(self._clear_client)

        self.cart_combo = SearchComboBox("Картридж (например 85A, 211)...")
        self.cart_combo.setMinimumWidth(200)
        self.cart_combo.currentTextChanged.connect(self._on_cartridge_changed)

        # Inline type selector: highlighted for brand-new models, always accessible if override needed
        self.type_frame = QFrame()
        self.type_frame.setObjectName("TypePill")
        tf_lay = QHBoxLayout(self.type_frame)
        tf_lay.setContentsMargins(6, 2, 6, 2)
        tf_lay.setSpacing(6)
        self.type_hint_lbl = QLabel("Лазерный")
        self.type_hint_lbl.setStyleSheet("font-size: 9pt; color: #566573; font-weight: 600;")
        self.rb_laser = QRadioButton("Лазер")
        self.rb_inkjet = QRadioButton("Струйн.")
        self.rb_laser.setChecked(True)
        self.rb_laser.toggled.connect(self._on_cart_type_toggled)
        self.rb_laser.setVisible(False)
        self.rb_inkjet.setVisible(False)
        self.btn_switch_type = QPushButton("изменить")
        self.btn_switch_type.setProperty("tinyLink", True)
        self.btn_switch_type.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_switch_type.clicked.connect(self._reveal_type_selector)

        tf_lay.addWidget(self.type_hint_lbl)
        tf_lay.addWidget(self.rb_laser)
        tf_lay.addWidget(self.rb_inkjet)
        tf_lay.addWidget(self.btn_switch_type)

        row1.addWidget(self.rb_org)
        row1.addWidget(self.rb_fl)
        row1.addWidget(self.org_combo, 2)
        row1.addWidget(self.btn_new_client)
        row1.addSpacing(8)
        row1.addWidget(QLabel("Картридж:"))
        row1.addWidget(self.cart_combo, 1)
        row1.addWidget(self.type_frame)
        card_lay.addLayout(row1)

        # ---- Step 2: Number (for laser) + Work controls ----
        self.work_stack = QStackedWidget()
        self.work_stack.addWidget(self._build_laser_panel())
        self.work_stack.addWidget(self._build_inkjet_panel())
        card_lay.addWidget(self.work_stack)

        # History hint banner (shown on existing № lookup)
        self.history_hint = QLabel("")
        self.history_hint.setWordWrap(True)
        self.history_hint.setVisible(False)
        card_lay.addWidget(self.history_hint)

        # ---- Step 3: Wear + Client Comment + Mini System Date + Add Button ----
        row3 = QHBoxLayout()
        row3.setSpacing(8)

        row3.addWidget(QLabel("Износ:"))
        self.wear_selector = WearSelectorWidget()
        row3.addWidget(self.wear_selector)
        row3.addSpacing(6)

        alert_lbl = QLabel()
        alert_lbl.setPixmap(make_alert_icon(18).pixmap(18, 18))
        alert_lbl.setToolTip("Важный комментарий для клиента (появится оранжевый значок ! в таблице)")
        self.comment_edit = QLineEdit()
        self.comment_edit.setPlaceholderText("Комментарий для клиента (значок ! — необязательно)...")
        row3.addWidget(alert_lbl)
        row3.addWidget(self.comment_edit, 1)

        # Compact system date picker (auto today, rarely touched)
        self.date_edit = QDateEdit(QDate.currentDate())
        self.date_edit.setDisplayFormat("dd.MM.yyyy")
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setFixedWidth(104)
        self.date_edit.setToolTip("Системная дата (в Google Таблицу пишется только в первой строке дня)")
        row3.addWidget(self.date_edit)

        self.btn_submit = QPushButton("Добавить запись")
        self.btn_submit.setObjectName("TabPrimaryBtn")
        self.btn_submit.setMinimumHeight(33)
        self.btn_submit.setMinimumWidth(148)
        self.btn_submit.clicked.connect(self._submit_record)
        row3.addWidget(self.btn_submit)

        card_lay.addLayout(row3)
        root.addWidget(self.form_card)

        # ==================== TOOLBAR ABOVE TABLE ====================
        tb = QHBoxLayout()
        tb.setSpacing(6)

        tb.addWidget(QLabel("Лист:"))
        self.sheet_combo = QComboBox()
        self.sheet_combo.setMinimumWidth(82)
        self.sheet_combo.currentTextChanged.connect(self._on_sheet_changed)
        tb.addWidget(self.sheet_combo)

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Фильтр по листу (фирма, картридж, №, работа, дата)...")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(lambda _: self.reload_table(scroll_to_bottom=False))
        tb.addWidget(self.filter_edit, 1)

        self.chk_unbilled = QCheckBox("Без счёта")
        self.chk_unbilled.toggled.connect(lambda _: self.reload_table(scroll_to_bottom=False))
        self.chk_only_comments = QCheckBox("С !")
        self.chk_only_comments.toggled.connect(lambda _: self.reload_table(scroll_to_bottom=False))
        tb.addWidget(self.chk_unbilled)
        tb.addWidget(self.chk_only_comments)

        self.btn_info = QPushButton("ℹ Инфо")
        self.btn_info.setToolTip("Открыть карточку выбранной записи (или кликните по ! / двойной клик)")
        self.btn_info.clicked.connect(self._open_selected_info)

        self.btn_bill = QPushButton("Счёт выставлен")
        self.btn_bill.setObjectName("BillGreenBtn")
        self.btn_bill.setToolTip("Закрасить столбец «Организация» у выделенных строк в #92D050")
        self.btn_bill.clicked.connect(lambda: self._mark_selected_billed(True))

        self.btn_unbill = QPushButton("Снять счёт")
        self.btn_unbill.setToolTip("Снять зелёную заливку с выделенных строк")
        self.btn_unbill.clicked.connect(lambda: self._mark_selected_billed(False))

        self.btn_print = QPushButton("Печать / PDF")
        self.btn_print.setToolTip("Печать выделенных строк (или всего отфильтрованного списка)")
        self.btn_print.clicked.connect(self._open_print_dialog)

        self.btn_sync = QPushButton("Обновить")
        self.btn_sync.clicked.connect(lambda: self.request_sync_table.emit(self.table_cfg["spreadsheet_id"]))

        self.count_label = QLabel("0")
        self.count_label.setStyleSheet("color: #566573; font-weight: 600; padding: 0 4px;")

        tb.addWidget(self.btn_info)
        tb.addWidget(self.btn_bill)
        tb.addWidget(self.btn_unbill)
        tb.addWidget(self.btn_print)
        tb.addWidget(self.btn_sync)
        tb.addWidget(self.count_label)
        root.addLayout(tb)

        # ==================== FULL SHEET TABLE (EXCEL ORDER) ====================
        self.table_model = EmployeeTableModel(self)
        self.table_view = QTableView()
        self.table_view.setObjectName("EmployeeTable")
        self.table_view.setModel(self.table_model)
        self.table_view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table_view.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.table_view.setAlternatingRowColors(True)
        self.table_view.verticalHeader().setDefaultSectionSize(28)
        self.table_view.verticalHeader().setVisible(False)
        self.table_view.clicked.connect(self._on_cell_clicked)
        self.table_view.doubleClicked.connect(self._on_row_double_click)

        setup_persistent_header(
            self.table_view.horizontalHeader(),
            self.config,
            table_key="employee_table",
            default_widths=[270, 175, 85, 290, 95, 95, 100],
        )

        root.addWidget(self.table_view, 1)

    def _build_laser_panel(self) -> QWidget:
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)

        row = QHBoxLayout()
        row.setSpacing(6)

        self.num_edit = QLineEdit()
        self.num_edit.setPlaceholderText("№ картриджа")
        self.num_edit.setFixedWidth(105)
        self.num_edit.editingFinished.connect(self._lookup_number)
        self.num_edit.returnPressed.connect(self._lookup_number)

        self.btn_new_num = QPushButton("+ Новый №")
        self.btn_new_num.setObjectName("AccentSecondaryBtn")
        self.btn_new_num.clicked.connect(self._assign_new_number)

        self.chk_laser_refill = QCheckBox("Заправка")
        self.chk_laser_refill.setChecked(True)
        self.chk_laser_refill.setStyleSheet("font-weight: 600;")

        self.toner_combo = QComboBox()
        self.toner_combo.setMinimumWidth(105)
        self._populate_toners()
        self.chk_laser_refill.toggled.connect(self.toner_combo.setEnabled)

        btn_add_toner = QPushButton("+")
        btn_add_toner.setProperty("smallBtn", True)
        btn_add_toner.setFixedSize(28, 28)
        btn_add_toner.setToolTip("Добавить новый тонер")
        btn_add_toner.clicked.connect(self._add_toner_inline)

        self.chk_laser_repair = QCheckBox("Ремонт")
        self.chk_laser_repair.setStyleSheet("font-weight: 600;")

        self.chk_flag_new = QCheckBox("Новый")
        self.chk_flag_replace = QCheckBox("Замена")
        self.chk_flag_writeoff = QCheckBox("Списать")

        self.laser_extra_edit = QLineEdit()
        self.laser_extra_edit.setPlaceholderText("Доп. работа...")
        self.laser_extra_edit.setMaximumWidth(180)

        row.addWidget(QLabel("№:"))
        row.addWidget(self.num_edit)
        row.addWidget(self.btn_new_num)
        row.addSpacing(10)
        row.addWidget(self.chk_laser_refill)
        row.addWidget(QLabel("Тонер:"))
        row.addWidget(self.toner_combo)
        row.addWidget(btn_add_toner)
        row.addSpacing(10)
        row.addWidget(self.chk_laser_repair)
        row.addSpacing(10)
        row.addWidget(self.chk_flag_new)
        row.addWidget(self.chk_flag_replace)
        row.addWidget(self.chk_flag_writeoff)
        row.addWidget(self.laser_extra_edit)
        row.addStretch()
        lay.addLayout(row)

        self.repair_frame = QFrame()
        self.repair_frame.setObjectName("SubPanel")
        self.repair_frame.setVisible(False)
        self.repair_grid = QGridLayout(self.repair_frame)
        self.repair_grid.setContentsMargins(8, 5, 8, 5)
        self.repair_grid.setHorizontalSpacing(14)
        self.repair_grid.setVerticalSpacing(4)
        self.repair_checkboxes: List[QCheckBox] = []
        self._rebuild_repair_checkboxes()

        self.chk_laser_repair.toggled.connect(self.repair_frame.setVisible)
        lay.addWidget(self.repair_frame)
        return panel

    def _build_inkjet_panel(self) -> QWidget:
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)

        row1 = QHBoxLayout()
        row1.setSpacing(6)
        badge = QLabel("Струйный (без №)")
        badge.setStyleSheet(
            "background: #EBF5FB; color: #1B4F72; border: 1px solid #AED6F1; "
            "padding: 2px 8px; border-radius: 4px; font-weight: 600;"
        )
        self.chk_ink_refill = QCheckBox("Заправка чернилами")
        self.chk_ink_refill.setChecked(True)
        self.chk_ink_refill.setStyleSheet("font-weight: 600;")

        self.ink_type_group = QButtonGroup(self)
        self.rb_ink_compat = QRadioButton("Совместимые")
        self.rb_ink_orig = QRadioButton("Оригинал")
        self.rb_ink_compat.setChecked(True)
        self.ink_type_group.addButton(self.rb_ink_compat)
        self.ink_type_group.addButton(self.rb_ink_orig)

        self.chk_ink_ml = QCheckBox("Объём:")
        self.ink_ml_spin = QSpinBox()
        self.ink_ml_spin.setRange(1, 2000)
        self.ink_ml_spin.setValue(10)
        self.ink_ml_spin.setSuffix(" мл")
        self.ink_ml_spin.setEnabled(False)

        self.ml_preset_btns: List[QPushButton] = []
        row1.addWidget(badge)
        row1.addSpacing(8)
        row1.addWidget(self.chk_ink_refill)
        row1.addWidget(self.rb_ink_compat)
        row1.addWidget(self.rb_ink_orig)
        row1.addSpacing(8)
        row1.addWidget(self.chk_ink_ml)
        row1.addWidget(self.ink_ml_spin)

        for ml in (5, 10, 15, 20, 50, 100):
            b = QPushButton(f"{ml}")
            b.setProperty("smallBtn", True)
            b.setFixedSize(34, 26)
            b.setEnabled(False)
            b.clicked.connect(lambda _=False, v=ml: self.ink_ml_spin.setValue(v))
            self.ml_preset_btns.append(b)
            row1.addWidget(b)

        def toggle_ml(checked: bool):
            self.ink_ml_spin.setEnabled(checked)
            for b in self.ml_preset_btns:
                b.setEnabled(checked)

        self.chk_ink_ml.toggled.connect(toggle_ml)
        row1.addStretch()
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(6)
        self.ink_extra_checks_layout = QHBoxLayout()
        self.inkjet_checkboxes: List[QCheckBox] = []
        self._rebuild_inkjet_checkboxes()

        self.chk_ink_new = QCheckBox("Новый")
        self.chk_ink_writeoff = QCheckBox("Списать")
        self.ink_extra_edit = QLineEdit()
        self.ink_extra_edit.setPlaceholderText("Доп. работа...")
        self.ink_extra_edit.setMaximumWidth(200)

        row2.addLayout(self.ink_extra_checks_layout)
        row2.addSpacing(10)
        row2.addWidget(self.chk_ink_new)
        row2.addWidget(self.chk_ink_writeoff)
        row2.addWidget(self.ink_extra_edit)
        row2.addStretch()
        lay.addLayout(row2)
        return panel

    def _apply_pastel_theme(self) -> None:
        p = self.palette_cfg
        self.setStyleSheet(
            f"""
            EmployeeTab {{
                background-color: {p['bg']};
            }}
            QFrame#EmployeeFormCard {{
                background-color: {p['card']};
                border: 1.5px solid {p['border']};
                border-radius: 8px;
            }}
            QFrame#TypePill {{
                background-color: #FFFFFF;
                border: 1px solid {p['border']};
                border-radius: 5px;
            }}
            QPushButton#TabPrimaryBtn {{
                background-color: {p['accent']};
                color: #FFFFFF;
                border: 1px solid {p['header']};
                font-weight: 600;
            }}
            QPushButton#TabPrimaryBtn:hover {{
                background-color: {p['accent_hover']};
            }}
            QPushButton#BillGreenBtn {{
                background-color: #EAFAF1;
                color: #145A32;
                border: 1px solid #82E0AA;
                font-weight: 600;
            }}
            QPushButton#BillGreenBtn:hover {{
                background-color: #D4EFDF;
            }}
            QTableView#EmployeeTable {{
                background-color: #FFFFFF;
                alternate-background-color: {p['card']};
                border: 1px solid {p['border']};
                border-radius: 6px;
                selection-background-color: {p['selection']};
                selection-color: {p['selection_text']};
            }}
            QTableView#EmployeeTable QHeaderView::section {{
                background-color: {p['header']};
                color: #FFFFFF;
                font-weight: 600;
                padding: 6px 8px;
                border: none;
                border-right: 1px solid {p['header_sep']};
            }}
            """
        )

    def _populate_toners(self) -> None:
        cur = self.toner_combo.currentText()
        self.toner_combo.clear()
        self.toner_combo.addItems(list(self.config.get("toners") or ["ХБ", "Handan", "SC", "3190", "Cactus"]))
        idx = self.toner_combo.findText(cur)
        if idx >= 0:
            self.toner_combo.setCurrentIndex(idx)

    def _rebuild_repair_checkboxes(self) -> None:
        checked_prev = {cb.text() for cb in self.repair_checkboxes if cb.isChecked()}
        while self.repair_grid.count():
            item = self.repair_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.repair_checkboxes.clear()

        parts = list(self.config.get("repair_parts") or [])
        cols = 6
        for i, name in enumerate(parts):
            cb = QCheckBox(name)
            if name in checked_prev:
                cb.setChecked(True)
            self.repair_checkboxes.append(cb)
            self.repair_grid.addWidget(cb, i // cols, i % cols)

        btn_add = QPushButton("+ Деталь")
        btn_add.setProperty("smallBtn", True)
        btn_add.setFixedWidth(84)
        btn_add.clicked.connect(self._add_repair_part_inline)
        idx = len(parts)
        self.repair_grid.addWidget(btn_add, idx // cols, idx % cols)

    def _rebuild_inkjet_checkboxes(self) -> None:
        checked_prev = {cb.text() for cb in self.inkjet_checkboxes if cb.isChecked()}
        while self.ink_extra_checks_layout.count():
            item = self.ink_extra_checks_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.inkjet_checkboxes.clear()

        for name in list(self.config.get("inkjet_parts") or ["Промывка", "Прокачка", "Чип"]):
            cb = QCheckBox(name)
            if name in checked_prev:
                cb.setChecked(True)
            self.inkjet_checkboxes.append(cb)
            self.ink_extra_checks_layout.addWidget(cb)

        btn_add = QPushButton("+")
        btn_add.setProperty("smallBtn", True)
        btn_add.setFixedSize(28, 26)
        btn_add.setToolTip("Добавить вид работы для струйных")
        btn_add.clicked.connect(self._add_inkjet_part_inline)
        self.ink_extra_checks_layout.addWidget(btn_add)

    def _add_toner_inline(self) -> None:
        name, ok = QInputDialog.getText(self, "Новый тонер", "Название тонера:")
        if ok and name.strip():
            self.config.add_unique_list_item("toners", name.strip())
            self._populate_toners()
            self.toner_combo.setCurrentText(name.strip())
            self.request_push_lists.emit()

    def _add_repair_part_inline(self) -> None:
        name, ok = QInputDialog.getText(self, "Новая деталь", "Название детали / операции:")
        if ok and name.strip():
            self.config.add_unique_list_item("repair_parts", name.strip())
            self._rebuild_repair_checkboxes()
            for cb in self.repair_checkboxes:
                if cb.text().lower() == name.strip().lower():
                    cb.setChecked(True)
            self.request_push_lists.emit()

    def _add_inkjet_part_inline(self) -> None:
        name, ok = QInputDialog.getText(self, "Работа для струйного", "Название операции:")
        if ok and name.strip():
            self.config.add_unique_list_item("inkjet_parts", name.strip())
            self._rebuild_inkjet_checkboxes()
            self.request_push_lists.emit()

    def _on_client_mode_changed(self) -> None:
        is_org = self.rb_org.isChecked()
        self.org_combo.setEnabled(is_org)
        self.btn_new_client.setEnabled(is_org)

    def _clear_client(self) -> None:
        self.rb_org.setChecked(True)
        self.org_combo.setEditText("")
        self.org_combo.setFocus()

    def _reveal_type_selector(self) -> None:
        self.type_hint_lbl.setVisible(False)
        self.btn_switch_type.setVisible(False)
        self.rb_laser.setVisible(True)
        self.rb_inkjet.setVisible(True)

    def _set_cart_type_ui(self, is_inkjet: bool, is_new_model: bool) -> None:
        self._current_is_inkjet = is_inkjet
        self.rb_laser.blockSignals(True)
        self.rb_inkjet.blockSignals(True)
        self.rb_inkjet.setChecked(is_inkjet)
        self.rb_laser.setChecked(not is_inkjet)
        self.rb_laser.blockSignals(False)
        self.rb_inkjet.blockSignals(False)
        self.work_stack.setCurrentIndex(1 if is_inkjet else 0)

        if is_new_model:
            self.type_hint_lbl.setText("Новая модель:")
            self.type_hint_lbl.setStyleSheet("font-size: 9pt; color: #B9770E; font-weight: 700;")
            self.type_hint_lbl.setVisible(True)
            self.rb_laser.setVisible(True)
            self.rb_inkjet.setVisible(True)
            self.btn_switch_type.setVisible(False)
            self.type_frame.setStyleSheet(
                "QFrame#TypePill { background: #FEF9E7; border: 1.5px solid #F4D03F; border-radius: 5px; }"
            )
        else:
            self.type_hint_lbl.setText("Струйный" if is_inkjet else "Лазерный")
            self.type_hint_lbl.setStyleSheet("font-size: 9pt; color: #566573; font-weight: 600;")
            self.type_hint_lbl.setVisible(True)
            self.rb_laser.setVisible(False)
            self.rb_inkjet.setVisible(False)
            self.btn_switch_type.setVisible(True)
            self.type_frame.setStyleSheet("")

    def _on_cart_type_toggled(self) -> None:
        is_inkjet = self.rb_inkjet.isChecked()
        self._current_is_inkjet = is_inkjet
        self.work_stack.setCurrentIndex(1 if is_inkjet else 0)
        if is_inkjet:
            self.num_edit.clear()
            self.history_hint.setVisible(False)

    def _on_cartridge_changed(self, text: str) -> None:
        clean = (text or "").strip()
        if not clean:
            self._set_cart_type_ui(False, is_new_model=False)
            return
        key = clean.lower()
        if key in self._known_models:
            self._set_cart_type_ui(bool(self._known_models[key] == 1), is_new_model=False)
        else:
            # Query DB fallback in case history knows it
            known = self.cache_db.get_model_type(clean)
            if known is not None:
                self._known_models[key] = known
                self._set_cart_type_ui(bool(known == 1), is_new_model=False)
            else:
                # Brand new model: ask user to confirm laser vs inkjet inline
                self._set_cart_type_ui(self._current_is_inkjet, is_new_model=True)

    def reload_autocomplete(self) -> None:
        orgs = self.cache_db.get_all_orgs()
        models_pairs = self.cache_db.get_all_models()
        models = [m for m, _ in models_pairs]
        self._known_models = {m.lower(): int(ink) for m, ink in models_pairs}
        self.org_combo.set_items(orgs, keep_text=True)
        self.cart_combo.set_items(models, keep_text=True)
        self._populate_toners()
        self._rebuild_repair_checkboxes()
        self._rebuild_inkjet_checkboxes()

    def refresh_sheet_combo(self) -> None:
        cur = self.sheet_combo.currentText() or self.active_year
        sheets = self.cache_db.get_distinct_sheets(self.table_cfg["spreadsheet_id"])
        if self.active_year not in sheets:
            sheets = [self.active_year] + sheets
        self.sheet_combo.blockSignals(True)
        self.sheet_combo.clear()
        self.sheet_combo.addItems(sheets)
        idx = self.sheet_combo.findText(cur)
        self.sheet_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.sheet_combo.blockSignals(False)
        self._update_editable_state()

    def _on_sheet_changed(self, _sheet: str) -> None:
        self._update_editable_state()
        self.reload_table(scroll_to_bottom=True)

    def _update_editable_state(self) -> None:
        is_active = (self.sheet_combo.currentText() or self.active_year) == self.active_year
        self.form_card.setVisible(is_active)
        self.btn_bill.setEnabled(is_active)
        self.btn_unbill.setEnabled(is_active)

    def update_reserve_badge(self) -> None:
        nums = self.config.get_reserved_numbers()
        if nums:
            self.btn_new_num.setToolTip(
                f"Мгновенный уникальный номер из локального запаса (осталось {len(nums)} шт., след. {nums[0]}). Работает и офлайн."
            )
        else:
            self.btn_new_num.setToolTip("Запас номеров пуст — нажмите для бронирования блока в Google.")

    def _assign_new_number(self) -> None:
        num = self.config.pop_reserved_number()
        if num is None:
            # Trigger immediate reservation attempt
            self.request_reserve_numbers.emit()
            QMessageBox.information(
                self,
                "Бронирование номеров",
                "Локальный запас номеров сейчас пополняется из Google.\n"
                "Подождите 1–2 секунды и нажмите «+ Новый №» снова (если нет интернета — проверьте связь).",
            )
            return

        self.num_edit.setText(str(num))
        self.history_hint.setText(f"Присвоен уникальный номер из запаса: <b>{num}</b>")
        self.history_hint.setStyleSheet(
            "background: #EBF5FB; color: #1B4F72; border: 1px solid #AED6F1; padding: 5px 10px; border-radius: 5px;"
        )
        self.history_hint.setVisible(True)
        self.update_reserve_badge()

        # Replenish in background when < 5 left
        if len(self.config.get_reserved_numbers()) < 5:
            self.request_reserve_numbers.emit()

    def _lookup_number(self) -> None:
        if self._current_is_inkjet:
            return
        num = self.num_edit.text().strip()
        if not num:
            self.history_hint.setVisible(False)
            return

        history = self.cache_db.find_history_by_number(num, limit=10)
        if not history:
            self.history_hint.setText(f"№ {num}: записей в истории пока нет (новый картридж).")
            self.history_hint.setStyleSheet(
                "background: #F4F6F7; color: #566573; padding: 5px 10px; border-radius: 5px;"
            )
            self.history_hint.setVisible(True)
            return

        last = history[0]
        # Auto-fill client only if empty (preserve pinned batch org!)
        if last.get("org") and not self.org_combo.currentText().strip() and self.rb_org.isChecked():
            if last["org"].lower() == "фл":
                self.rb_fl.setChecked(True)
            else:
                self.org_combo.setEditText(last["org"])
        if last.get("cartridge"):
            self.cart_combo.setEditText(last["cartridge"])

        last_toner = ""
        if last.get("details_json"):
            try:
                d = json.loads(last["details_json"])
                last_toner = d.get("toner", "")
            except Exception:
                pass

        info_parts = [
            f"<b>№ {num}</b> — визитов в истории: {len(history)}.",
            f"Последний: <b>{last.get('date_str') or '—'}</b> ({last.get('file_name')}/{last.get('sheet_name')}) — {last.get('work') or '—'}",
        ]
        if last_toner:
            info_parts.append(f"[Тонер: <b>{last_toner}</b>]")
        wear = int(last.get("wear") or 0)
        if wear in (1, 2, 3):
            info_parts.append(f"[Износ: <b>{WEAR_LABELS[wear]}</b>]")

        comment = str(last.get("comment") or "").strip()
        if comment:
            info_parts.append(f"<br><span style='color:#C8520E;'><b>! Важно:</b> {comment}</span>")
            self.history_hint.setStyleSheet(
                "background: #FEF5E7; color: #1C2833; border: 1px solid #F5B041; padding: 5px 10px; border-radius: 5px;"
            )
        else:
            self.history_hint.setStyleSheet(
                "background: #EAFAF1; color: #145A32; border: 1px solid #A9DFBF; padding: 5px 10px; border-radius: 5px;"
            )

        self.history_hint.setText(" ".join(info_parts))
        self.history_hint.setVisible(True)

    def _build_work_payload(self) -> Tuple[str, Dict[str, Any]]:
        is_laser = not self._current_is_inkjet
        work_parts: List[str] = []
        details: Dict[str, Any] = {"type": "laser" if is_laser else "inkjet"}

        if is_laser:
            if self.chk_laser_refill.isChecked():
                work_parts.append("заправка")
                details["refill"] = True
                details["toner"] = self.toner_combo.currentText().strip()

            selected_parts = []
            if self.chk_laser_repair.isChecked():
                selected_parts = [cb.text() for cb in self.repair_checkboxes if cb.isChecked()]
                work_parts.extend(p.lower() for p in selected_parts)
            details["parts"] = selected_parts

            flags = []
            if self.chk_flag_new.isChecked():
                flags.append("новый")
            if self.chk_flag_replace.isChecked():
                flags.append("замена полностью")
            if self.chk_flag_writeoff.isChecked():
                flags.append("списать")
            work_parts.extend(flags)
            details["flags"] = flags

            extra = self.laser_extra_edit.text().strip()
            if extra:
                work_parts.append(extra)
                details["extra"] = extra
        else:
            if self.chk_ink_refill.isChecked():
                ink_type = "оригинал" if self.rb_ink_orig.isChecked() else "совместимые"
                details["refill"] = True
                details["ink_type"] = ink_type
                if self.chk_ink_ml.isChecked():
                    ml = int(self.ink_ml_spin.value())
                    details["ink_ml"] = ml
                    work_parts.append(f"заправка ({ink_type}, {ml} мл)")
                else:
                    work_parts.append(f"заправка ({ink_type})")

            selected_parts = [cb.text() for cb in self.inkjet_checkboxes if cb.isChecked()]
            work_parts.extend(p.lower() for p in selected_parts)
            details["parts"] = selected_parts

            flags = []
            if self.chk_ink_new.isChecked():
                flags.append("новый")
            if self.chk_ink_writeoff.isChecked():
                flags.append("списать")
            work_parts.extend(flags)
            details["flags"] = flags

            extra = self.ink_extra_edit.text().strip()
            if extra:
                work_parts.append(extra)
                details["extra"] = extra

        return ", ".join(work_parts), details

    def _submit_record(self) -> None:
        org = "фл" if self.rb_fl.isChecked() else self.org_combo.currentText().strip()
        cart = self.cart_combo.currentText().strip()
        is_inkjet = self._current_is_inkjet
        num = "" if is_inkjet else self.num_edit.text().strip()
        master = str(self.config.get("current_master", "Костя")).strip()
        date_str = self.date_edit.date().toString("dd.MM.yyyy")
        wear = self.wear_selector.value()
        comment = self.comment_edit.text().strip()
        work_text, details = self._build_work_payload()

        if not org:
            QMessageBox.warning(self, "Проверка", "Укажите организацию или выберите «Физ. лицо (фл)».")
            return
        if not cart:
            QMessageBox.warning(self, "Проверка", "Укажите модель картриджа.")
            return
        if not work_text:
            QMessageBox.warning(self, "Проверка", "Отметьте хотя бы один вид выполненной работы.")
            return

        record = {
            "file_id": self.table_cfg["spreadsheet_id"],
            "file_name": self.table_cfg["name"],
            "sheet_name": self.active_year,
            "org": org,
            "cartridge": cart,
            "number": num,
            "work": work_text,
            "master": master,
            "date_str": date_str,
            "wear": wear,
            "comment": comment,
            "billed": False,
            "details_json": json.dumps(details, ensure_ascii=False),
            "is_inkjet": is_inkjet,
        }

        # Instant local save + enqueue offline-safe sync op!
        local_id = self.cache_db.insert_local_record(record, pending=True)
        self.cache_db.enqueue_op(
            op_type="add_record",
            file_id=self.table_cfg["spreadsheet_id"],
            file_name=self.table_cfg["name"],
            sheet_name=self.active_year,
            local_record_id=local_id,
            payload=record,
        )

        # Keep client pinned for multi-cartridge batch! Reset only cartridge/number/work/wear/comment
        self._reset_after_add()
        self.reload_autocomplete()
        self.reload_table(scroll_to_bottom=True)
        self.data_changed.emit()
        self.request_flush_queue.emit()

    def _reset_after_add(self) -> None:
        self.num_edit.clear()
        self.cart_combo.setEditText("")
        self.history_hint.setVisible(False)
        self._set_cart_type_ui(False, is_new_model=False)

        self.chk_laser_refill.setChecked(True)
        self.chk_laser_repair.setChecked(False)
        for cb in self.repair_checkboxes:
            cb.setChecked(False)
        self.chk_flag_new.setChecked(False)
        self.chk_flag_replace.setChecked(False)
        self.chk_flag_writeoff.setChecked(False)
        self.laser_extra_edit.clear()

        self.chk_ink_refill.setChecked(True)
        self.chk_ink_ml.setChecked(False)
        for cb in self.inkjet_checkboxes:
            cb.setChecked(False)
        self.chk_ink_new.setChecked(False)
        self.chk_ink_writeoff.setChecked(False)
        self.ink_extra_edit.clear()

        self.wear_selector.set_value(0)
        self.comment_edit.clear()
        self.cart_combo.setFocus()

    def reload_table(self, scroll_to_bottom: bool = False) -> None:
        sheet = self.sheet_combo.currentText() or self.active_year
        rows = self.cache_db.get_sheet_records(
            self.table_cfg["spreadsheet_id"],
            sheet,
            query=self.filter_edit.text(),
            only_unbilled=self.chk_unbilled.isChecked(),
            only_comments=self.chk_only_comments.isChecked(),
            chronological=True,
        )
        self.table_model.set_rows(rows)
        self.count_label.setText(f"Строк: {len(rows)}")
        if scroll_to_bottom and rows:
            QTimer.singleShot(20, self.table_view.scrollToBottom)

    def _selected_records(self) -> List[Dict[str, Any]]:
        sel = self.table_view.selectionModel()
        if not sel:
            return []
        row_indices = sorted({idx.row() for idx in sel.selectedRows()})
        out = []
        for r in row_indices:
            rec = self.table_model.row_at(r)
            if rec:
                out.append(rec)
        return out

    def _on_cell_clicked(self, index: QModelIndex) -> None:
        # Single-click on Wear / ! column opens Info card immediately if record has comment or wear
        if index.column() == 6:
            rec = self.table_model.row_at(index.row())
            if rec and (rec.get("comment") or rec.get("wear") or rec.get("details_json")):
                self._open_info_for(rec)

    def _on_row_double_click(self, index: QModelIndex) -> None:
        rec = self.table_model.row_at(index.row())
        if rec:
            self._open_info_for(rec)

    def _open_selected_info(self) -> None:
        recs = self._selected_records()
        if not recs:
            QMessageBox.information(self, "Инфо", "Выберите строку в таблице.")
            return
        self._open_info_for(recs[0])

    def _open_info_for(self, rec: Dict[str, Any]) -> None:
        dlg = InfoDialog(rec, self.config, can_edit=True, parent=self)
        dlg.show_history_requested.connect(self.request_global_history.emit)
        dlg.record_edited.connect(self._on_record_edited)
        dlg.exec()

    def _on_record_edited(self, updated: Dict[str, Any]) -> None:
        rec_id = int(updated.get("id") or 0)
        if rec_id <= 0:
            return
        updated["pending"] = True
        self.cache_db.update_record_local(rec_id, updated)
        self.cache_db.enqueue_op(
            op_type="edit_record",
            file_id=self.table_cfg["spreadsheet_id"],
            file_name=self.table_cfg["name"],
            sheet_name=str(updated.get("sheet_name") or self.active_year),
            local_record_id=rec_id,
            payload=updated,
        )
        self.reload_table(scroll_to_bottom=False)
        self.data_changed.emit()
        self.request_flush_queue.emit()

    def _mark_selected_billed(self, billed: bool) -> None:
        recs = self._selected_records()
        if not recs:
            QMessageBox.information(self, "Счёт", "Выделите одну или несколько строк в таблице.")
            return
        sheet = self.sheet_combo.currentText() or self.active_year
        rec_ids = [int(r["id"]) for r in recs if r.get("id")]
        row_nums = [int(r["row_num"]) for r in recs if int(r.get("row_num") or 0) >= 2 and not r.get("pending")]

        self.cache_db.set_records_billed_local(rec_ids, billed)
        self.cache_db.enqueue_op(
            op_type="set_billed",
            file_id=self.table_cfg["spreadsheet_id"],
            file_name=self.table_cfg["name"],
            sheet_name=sheet,
            local_record_id=0,
            payload={"billed": billed, "record_ids": rec_ids, "row_nums": row_nums},
        )
        self.reload_table(scroll_to_bottom=False)
        self.data_changed.emit()
        self.request_flush_queue.emit()

    def _open_print_dialog(self) -> None:
        rows = self._selected_records()
        if not rows:
            rows = self.table_model.all_rows()
        if not rows:
            QMessageBox.information(self, "Печать", "Нет строк для печати.")
            return
        dlg = PrintPreviewDialog(rows, parent=self)
        dlg.exec()
