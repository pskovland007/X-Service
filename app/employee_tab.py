import json
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QAbstractTableModel, QDate, QModelIndex, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFrame,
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
    FL_DISPLAY,
    WEAR_LABELS,
    ArrowTabNavigator,
    CartridgeAlertDelegate,
    FlowLayout,
    LiveSearchBox,
    StarWearSelector,
    WearStarsDelegate,
    make_alert_icon,
    setup_persistent_header,
)


class EmployeeTableModel(QAbstractTableModel):
    HEADERS = ["Клиент", "Картридж", "№", "Вып. работа", "Сотрудник", "Дата", "Износ"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: List[Dict[str, Any]] = []
        self._show_every_date: bool = False

    def set_rows(self, rows: List[Dict[str, Any]], show_every_date: bool = False) -> None:
        self.beginResetModel()
        self._rows = rows
        self._show_every_date = show_every_date
        self.endResetModel()

    def all_rows(self) -> List[Dict[str, Any]]:
        return list(self._rows)

    def row_at(self, row: int) -> Optional[Dict[str, Any]]:
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def find_first_row_for_date(self, date_str: str) -> int:
        target = (date_str or "").strip()
        if not target:
            return -1
        for i, rec in enumerate(self._rows):
            if str(rec.get("date_str") or "").strip() == target:
                return i
        return -1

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
        row_idx = index.row()
        rec = self._rows[row_idx]
        col = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                org = str(rec.get("org", ""))
                return FL_DISPLAY if org.lower() == "фл" else org
            if col == 1:
                return rec.get("cartridge", "")
            if col == 2:
                return rec.get("number", "")
            if col == 3:
                return rec.get("work", "")
            if col == 4:
                return rec.get("master", "")
            if col == 5:
                cur_d = str(rec.get("date_str") or "")
                if not self._show_every_date and row_idx > 0:
                    prev_d = str(self._rows[row_idx - 1].get("date_str") or "")
                    if cur_d and cur_d == prev_d:
                        return ""
                return cur_d
            return ""

        if col == 1 and role == CartridgeAlertDelegate.COMMENT_ROLE:
            return str(rec.get("comment") or "").strip()

        if col == 6:
            if role == WearStarsDelegate.WEAR_ROLE:
                return int(rec.get("wear") or 0)
            if role == WearStarsDelegate.PENDING_ROLE:
                return bool(rec.get("pending"))

        if role == Qt.ItemDataRole.BackgroundRole and col == 0 and rec.get("billed"):
            return QBrush(QColor("#92D050"))

        if role == Qt.ItemDataRole.ForegroundRole and rec.get("pending") and col != 0:
            return QBrush(QColor("#7D6608"))

        if role == Qt.ItemDataRole.TextAlignmentRole and col in (2, 4, 5):
            return int(Qt.AlignmentFlag.AlignCenter)

        if role == Qt.ItemDataRole.ToolTipRole:
            parts = []
            d_str = str(rec.get("date_str") or "").strip()
            if d_str:
                parts.append(f"Дата: {d_str}")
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
    """Tabbed workspace for one employee's sheet with 3-row sketch layout, Undo, Ctrl+P duplicate, and read-only archives."""

    request_flush_queue = Signal()
    request_sync_table = Signal(str)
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
        self._known_models: Dict[str, int] = {}
        self._current_is_inkjet: bool = False
        self._duplicate_mode: bool = False
        self._undo_stack: List[Dict[str, Any]] = []
        self._clipboard_records: List[Dict[str, Any]] = []

        self._build_ui()
        self._apply_pastel_theme()
        self._setup_shortcuts()
        self._setup_keyboard_navigation()
        self.reload_autocomplete()
        self.refresh_sheet_combo()
        self.reload_table(scroll_to_bottom=True)
        self.update_reserve_badge()

    def _is_active_sheet_selected(self) -> bool:
        return (self.sheet_combo.currentText() or self.active_year) == self.active_year

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(7)
        root.setContentsMargins(10, 8, 10, 8)

        # ==================== 3-ROW ENTRY CARD (MATCHING USER SKETCH) ====================
        self.form_card = QFrame()
        self.form_card.setObjectName("EmployeeFormCard")
        card_lay = QVBoxLayout(self.form_card)
        card_lay.setSpacing(7)
        card_lay.setContentsMargins(12, 9, 12, 9)

        # ---- ROW 1: Клиент (pinned "Физ. лицо (фл)" at top of dropdown!) ----
        row1 = QHBoxLayout()
        row1.setSpacing(8)

        lbl_client = QLabel("Клиент:")
        lbl_client.setFixedWidth(68)
        lbl_client.setStyleSheet("font-weight: 600;")

        self.client_box = LiveSearchBox(
            placeholder="Введите название фирмы или выберите «Физ. лицо (фл)» сверху списка...",
            pinned_items=[FL_DISPLAY],
        )

        self.btn_new_client = QPushButton("Новый клиент")
        self.btn_new_client.setToolTip("Очистить поле клиента (пока не нажата — продолжаем этого же клиента)")
        self.btn_new_client.clicked.connect(self._clear_client)

        row1.addWidget(lbl_client)
        row1.addWidget(self.client_box, 1)
        row1.addWidget(self.btn_new_client)
        card_lay.addLayout(row1)

        # ---- ROW 2: Картридж | Номер | Тонер | Ремонт (+ Полный, Новый, Списать) ----
        row2 = QHBoxLayout()
        row2.setSpacing(6)

        lbl_cart = QLabel("Картридж:")
        lbl_cart.setFixedWidth(68)
        lbl_cart.setStyleSheet("font-weight: 600;")

        self.cart_box = LiveSearchBox(placeholder="Модель (85A, 211...)")
        self.cart_box.setMinimumWidth(165)
        self.cart_box.setMaximumWidth(230)
        self.cart_box.textChanged.connect(self._on_cartridge_changed)

        # Subtle inline type pill (expands automatically for brand-new models)
        self.type_frame = QFrame()
        self.type_frame.setObjectName("TypePill")
        tf_lay = QHBoxLayout(self.type_frame)
        tf_lay.setContentsMargins(5, 1, 5, 1)
        tf_lay.setSpacing(4)
        self.type_hint_lbl = QLabel("Лазер")
        self.type_hint_lbl.setStyleSheet("font-size: 8.5pt; color: #566573; font-weight: 600;")
        self.rb_laser = QRadioButton("Лаз.")
        self.rb_inkjet = QRadioButton("Стр.")
        self.rb_laser.setChecked(True)
        self.rb_laser.toggled.connect(self._on_cart_type_toggled)
        self.rb_laser.setVisible(False)
        self.rb_inkjet.setVisible(False)
        self.btn_switch_type = QPushButton("изм.")
        self.btn_switch_type.setProperty("tinyLink", True)
        self.btn_switch_type.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_switch_type.clicked.connect(self._reveal_type_selector)
        tf_lay.addWidget(self.type_hint_lbl)
        tf_lay.addWidget(self.rb_laser)
        tf_lay.addWidget(self.rb_inkjet)
        tf_lay.addWidget(self.btn_switch_type)

        # Laser vs Inkjet inline segment inside Row 2
        self.row2_mode_stack = QStackedWidget()
        self.row2_mode_stack.addWidget(self._build_laser_row2())
        self.row2_mode_stack.addWidget(self._build_inkjet_row2())

        row2.addWidget(lbl_cart)
        row2.addWidget(self.cart_box)
        row2.addWidget(self.type_frame)
        row2.addSpacing(4)
        row2.addWidget(self.row2_mode_stack, 1)
        card_lay.addLayout(row2)

        # Compact expandable repair checkboxes strip (FlowLayout — neat & tight!)
        self.repair_frame = QFrame()
        self.repair_frame.setObjectName("SubPanel")
        self.repair_frame.setVisible(False)
        self.repair_flow = FlowLayout(self.repair_frame, margin=6, h_spacing=12, v_spacing=4)
        self.repair_checkboxes: List[QCheckBox] = []
        self._rebuild_repair_checkboxes()
        self.chk_laser_repair.toggled.connect(self.repair_frame.setVisible)
        card_lay.addWidget(self.repair_frame)

        # Compact inkjet extra works strip (only visible in inkjet mode)
        self.inkjet_sub_frame = QFrame()
        self.inkjet_sub_frame.setObjectName("SubPanel")
        self.inkjet_sub_frame.setVisible(False)
        self.inkjet_sub_flow = FlowLayout(self.inkjet_sub_frame, margin=6, h_spacing=12, v_spacing=4)
        self.inkjet_checkboxes: List[QCheckBox] = []
        self._rebuild_inkjet_checkboxes()
        card_lay.addWidget(self.inkjet_sub_frame)

        # History / duplicate hint banner
        self.history_hint = QLabel("")
        self.history_hint.setWordWrap(True)
        self.history_hint.setVisible(False)
        card_lay.addWidget(self.history_hint)

        # ---- ROW 3: Износ (3 colored stars only) | Комментарий | Дата | Добавить ----
        row3 = QHBoxLayout()
        row3.setSpacing(8)

        lbl_wear = QLabel("Износ:")
        lbl_wear.setFixedWidth(68)
        lbl_wear.setStyleSheet("font-weight: 600;")

        self.wear_selector = StarWearSelector()

        alert_lbl = QLabel()
        alert_lbl.setPixmap(make_alert_icon(18).pixmap(18, 18))
        alert_lbl.setToolTip("Важный комментарий для клиента (появится оранжевый ! рядом с моделью)")

        self.comment_edit = QLineEdit()
        self.comment_edit.setPlaceholderText("Комментарий для клиента (необязательно)...")

        lbl_date = QLabel("Дата:")
        lbl_date.setStyleSheet("font-weight: 600;")
        self.date_edit = QDateEdit(QDate.currentDate())
        self.date_edit.setDisplayFormat("dd.MM.yyyy")
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setFixedWidth(104)
        self.date_edit.setToolTip("Системная дата (в таблице ставится 1 раз в начале дня)")

        self.btn_submit = QPushButton("Добавить")
        self.btn_submit.setObjectName("TabPrimaryBtn")
        self.btn_submit.setMinimumHeight(31)
        self.btn_submit.setMinimumWidth(118)
        self.btn_submit.clicked.connect(self._submit_record)

        row3.addWidget(lbl_wear)
        row3.addWidget(self.wear_selector)
        row3.addSpacing(8)
        row3.addWidget(alert_lbl)
        row3.addWidget(self.comment_edit, 1)
        row3.addSpacing(6)
        row3.addWidget(lbl_date)
        row3.addWidget(self.date_edit)
        row3.addWidget(self.btn_submit)
        card_lay.addLayout(row3)

        root.addWidget(self.form_card)

        # ==================== TOOLBAR ABOVE TABLE ====================
        tb = QHBoxLayout()
        tb.setSpacing(6)

        tb.addWidget(QLabel("Лист:"))
        self.sheet_combo = QComboBox()
        self.sheet_combo.setMinimumWidth(78)
        self.sheet_combo.currentTextChanged.connect(self._on_sheet_changed)
        tb.addWidget(self.sheet_combo)

        self.readonly_badge = QLabel("🔒 Только чтение (архив)")
        self.readonly_badge.setStyleSheet(
            "background: #EAECEE; color: #566573; border: 1px solid #BDC3C7; "
            "font-weight: 600; padding: 2px 8px; border-radius: 4px;"
        )
        self.readonly_badge.setVisible(False)
        tb.addWidget(self.readonly_badge)

        # Jump-to-date dropdown (scrolls right to that day, wheel still scrolls entire sheet!)
        tb.addWidget(QLabel("День:"))
        self.date_jump_combo = QComboBox()
        self.date_jump_combo.setMinimumWidth(105)
        self.date_jump_combo.setToolTip("Выберите дату, чтобы мгновенно перейти к этому дню (колесо мыши листает все дни)")
        self.date_jump_combo.activated.connect(self._on_jump_date_selected)
        tb.addWidget(self.date_jump_combo)

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Фильтр по листу (клиент, картридж, №, работа)...")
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
        self.btn_info.setToolTip("Открыть карточку записи и редактор работ")
        self.btn_info.clicked.connect(self._open_selected_info)

        self.btn_bill = QPushButton("Счёт")
        self.btn_bill.setObjectName("BillGreenBtn")
        self.btn_bill.setToolTip("Отметить выделенные строки как «Счёт выставлен» (#92D050)")
        self.btn_bill.clicked.connect(lambda: self._mark_selected_billed(True))

        self.btn_unbill = QPushButton("Снять счёт")
        self.btn_unbill.clicked.connect(lambda: self._mark_selected_billed(False))

        self.btn_delete = QPushButton("Удалить")
        self.btn_delete.setToolTip("Удалить выделенные записи (Del; отмена по Ctrl+Z)")
        self.btn_delete.clicked.connect(self._delete_selected_records)

        self.btn_undo = QPushButton("↶")
        self.btn_undo.setProperty("smallBtn", True)
        self.btn_undo.setFixedSize(28, 28)
        self.btn_undo.setToolTip("Отменить последнее действие (Ctrl+Z)")
        self.btn_undo.setEnabled(False)
        self.btn_undo.clicked.connect(self._undo_last_action)

        self.btn_print = QPushButton("Печать / PDF")
        self.btn_print.clicked.connect(self._open_print_dialog)

        self.btn_sync = QPushButton("Обновить")
        self.btn_sync.clicked.connect(lambda: self.request_sync_table.emit(self.table_cfg["spreadsheet_id"]))

        self.count_label = QLabel("0")
        self.count_label.setStyleSheet("color: #566573; font-weight: 600; padding: 0 3px;")

        tb.addWidget(self.btn_info)
        tb.addWidget(self.btn_bill)
        tb.addWidget(self.btn_unbill)
        tb.addWidget(self.btn_delete)
        tb.addWidget(self.btn_undo)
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
        self.table_view.setItemDelegateForColumn(1, CartridgeAlertDelegate(self.table_view))
        self.table_view.setItemDelegateForColumn(6, WearStarsDelegate(self.table_view))
        self.table_view.clicked.connect(self._on_cell_clicked)
        self.table_view.doubleClicked.connect(self._on_row_double_click)

        setup_persistent_header(
            self.table_view.horizontalHeader(),
            self.config,
            table_key="employee_table_v2",
            default_widths=[250, 195, 85, 290, 95, 95, 96],
        )

        root.addWidget(self.table_view, 1)

    def _build_laser_row2(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        lbl_num = QLabel("№:")
        lbl_num.setStyleSheet("font-weight: 600;")
        self.num_edit = QLineEdit()
        self.num_edit.setPlaceholderText("Номер")
        self.num_edit.setFixedWidth(92)
        self.num_edit.editingFinished.connect(self._lookup_number)
        self.num_edit.returnPressed.connect(self._on_num_enter_pressed)

        self.btn_new_num = QPushButton("+ Новый №")
        self.btn_new_num.setObjectName("AccentSecondaryBtn")
        self.btn_new_num.clicked.connect(self._assign_new_number)

        self.chk_laser_refill = QCheckBox("Заправка")
        self.chk_laser_refill.setChecked(True)
        self.chk_laser_refill.setStyleSheet("font-weight: 600;")

        self.toner_combo = QComboBox()
        self.toner_combo.setMinimumWidth(96)
        self._populate_toners()
        self.chk_laser_refill.toggled.connect(self.toner_combo.setEnabled)

        btn_add_toner = QPushButton("+")
        btn_add_toner.setProperty("smallBtn", True)
        btn_add_toner.setFixedSize(26, 26)
        btn_add_toner.setToolTip("Добавить новый тонер")
        btn_add_toner.clicked.connect(self._add_toner_inline)

        self.chk_laser_repair = QCheckBox("Ремонт")
        self.chk_laser_repair.setStyleSheet("font-weight: 600;")

        self.chk_flag_full = QCheckBox("Полный")
        self.chk_flag_new = QCheckBox("Новый")
        self.chk_flag_writeoff = QCheckBox("Списать")

        self.laser_extra_edit = QLineEdit()
        self.laser_extra_edit.setPlaceholderText("Доп. работа...")
        self.laser_extra_edit.setMaximumWidth(145)

        lay.addWidget(lbl_num)
        lay.addWidget(self.num_edit)
        lay.addWidget(self.btn_new_num)
        lay.addSpacing(8)
        lay.addWidget(self.chk_laser_refill)
        lay.addWidget(QLabel("Тонер:"))
        lay.addWidget(self.toner_combo)
        lay.addWidget(btn_add_toner)
        lay.addSpacing(8)
        lay.addWidget(self.chk_laser_repair)
        lay.addWidget(self.chk_flag_full)
        lay.addWidget(self.chk_flag_new)
        lay.addWidget(self.chk_flag_writeoff)
        lay.addWidget(self.laser_extra_edit)
        lay.addStretch()
        return w

    def _build_inkjet_row2(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        badge = QLabel("Струйный (без №)")
        badge.setStyleSheet(
            "background: #EBF5FB; color: #1B4F72; border: 1px solid #AED6F1; "
            "padding: 2px 7px; border-radius: 4px; font-weight: 600; font-size: 9pt;"
        )

        self.chk_ink_refill = QCheckBox("Заправка")
        self.chk_ink_refill.setChecked(True)
        self.chk_ink_refill.setStyleSheet("font-weight: 600;")

        self.ink_type_group = QButtonGroup(self)
        self.rb_ink_compat = QRadioButton("Совмест.")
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
        lay.addWidget(badge)
        lay.addWidget(self.chk_ink_refill)
        lay.addWidget(self.rb_ink_compat)
        lay.addWidget(self.rb_ink_orig)
        lay.addWidget(self.chk_ink_ml)
        lay.addWidget(self.ink_ml_spin)

        for ml in (5, 10, 15, 20, 50, 100):
            b = QPushButton(f"{ml}")
            b.setProperty("smallBtn", True)
            b.setFixedSize(32, 26)
            b.setEnabled(False)
            b.clicked.connect(lambda _=False, v=ml: self.ink_ml_spin.setValue(v))
            self.ml_preset_btns.append(b)
            lay.addWidget(b)

        def toggle_ml(checked: bool):
            self.ink_ml_spin.setEnabled(checked)
            for b in self.ml_preset_btns:
                b.setEnabled(checked)

        self.chk_ink_ml.toggled.connect(toggle_ml)
        lay.addStretch()
        return w

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+Z"), self, activated=self._undo_last_action)
        QShortcut(QKeySequence("Ctrl+P"), self, activated=self._duplicate_selected_row)
        QShortcut(QKeySequence("Ctrl+C"), self.table_view, activated=self._copy_selected_rows)
        QShortcut(QKeySequence("Ctrl+V"), self.table_view, activated=self._paste_copied_rows)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), self.table_view, activated=self._delete_selected_records)

    def _setup_keyboard_navigation(self) -> None:
        nav_order = [
            self.client_box,
            self.cart_box,
            self.num_edit,
            self.btn_new_num,
            self.chk_laser_refill,
            self.toner_combo,
            self.chk_laser_repair,
            self.chk_flag_full,
            self.chk_flag_new,
            self.chk_flag_writeoff,
            self.laser_extra_edit,
            *self.wear_selector.buttons_in_order(),
            self.comment_edit,
            self.date_edit,
            self.btn_submit,
        ]
        # Set Qt Tab order cleanly
        for a, b in zip(nav_order, nav_order[1:]):
            w_a = a.line_edit if isinstance(a, LiveSearchBox) else a
            w_b = b.line_edit if isinstance(b, LiveSearchBox) else b
            self.setTabOrder(w_a, w_b)

        self._arrow_nav = ArrowTabNavigator(nav_order, parent=self)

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
        while self.repair_flow.count():
            item = self.repair_flow.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.repair_checkboxes.clear()

        for name in list(self.config.get("repair_parts") or []):
            cb = QCheckBox(name)
            if name in checked_prev:
                cb.setChecked(True)
            self.repair_checkboxes.append(cb)
            self.repair_flow.addWidget(cb)

        btn_add = QPushButton("+ Деталь")
        btn_add.setProperty("smallBtn", True)
        btn_add.setFixedHeight(24)
        btn_add.clicked.connect(self._add_repair_part_inline)
        self.repair_flow.addWidget(btn_add)

    def _rebuild_inkjet_checkboxes(self) -> None:
        checked_prev = {cb.text() for cb in self.inkjet_checkboxes if cb.isChecked()}
        while self.inkjet_sub_flow.count():
            item = self.inkjet_sub_flow.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.inkjet_checkboxes.clear()

        for name in list(self.config.get("inkjet_parts") or ["Промывка", "Прокачка", "Чип"]):
            cb = QCheckBox(name)
            if name in checked_prev:
                cb.setChecked(True)
            self.inkjet_checkboxes.append(cb)
            self.inkjet_sub_flow.addWidget(cb)

        self.chk_ink_new = QCheckBox("Новый")
        self.chk_ink_writeoff = QCheckBox("Списать")
        self.ink_extra_edit = QLineEdit()
        self.ink_extra_edit.setPlaceholderText("Доп. работа...")
        self.ink_extra_edit.setFixedWidth(180)
        btn_add = QPushButton("+ Работа")
        btn_add.setProperty("smallBtn", True)
        btn_add.setFixedHeight(24)
        btn_add.clicked.connect(self._add_inkjet_part_inline)

        self.inkjet_sub_flow.addWidget(self.chk_ink_new)
        self.inkjet_sub_flow.addWidget(self.chk_ink_writeoff)
        self.inkjet_sub_flow.addWidget(self.ink_extra_edit)
        self.inkjet_sub_flow.addWidget(btn_add)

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

    def _clear_client(self) -> None:
        self.client_box.clear()
        self.client_box.setFocus()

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

        self.row2_mode_stack.setCurrentIndex(1 if is_inkjet else 0)
        self.repair_frame.setVisible((not is_inkjet) and self.chk_laser_repair.isChecked())
        self.inkjet_sub_frame.setVisible(is_inkjet)

        if is_new_model:
            self.type_hint_lbl.setText("Новый:")
            self.type_hint_lbl.setStyleSheet("font-size: 8.5pt; color: #B9770E; font-weight: 700;")
            self.type_hint_lbl.setVisible(True)
            self.rb_laser.setVisible(True)
            self.rb_inkjet.setVisible(True)
            self.btn_switch_type.setVisible(False)
            self.type_frame.setStyleSheet(
                "QFrame#TypePill { background: #FEF9E7; border: 1.5px solid #F4D03F; border-radius: 5px; }"
            )
        else:
            self.type_hint_lbl.setText("Стр." if is_inkjet else "Лаз.")
            self.type_hint_lbl.setStyleSheet("font-size: 8.5pt; color: #566573; font-weight: 600;")
            self.type_hint_lbl.setVisible(True)
            self.rb_laser.setVisible(False)
            self.rb_inkjet.setVisible(False)
            self.btn_switch_type.setVisible(True)
            self.type_frame.setStyleSheet("")

    def _on_cart_type_toggled(self) -> None:
        is_inkjet = self.rb_inkjet.isChecked()
        self._current_is_inkjet = is_inkjet
        self.row2_mode_stack.setCurrentIndex(1 if is_inkjet else 0)
        self.repair_frame.setVisible((not is_inkjet) and self.chk_laser_repair.isChecked())
        self.inkjet_sub_frame.setVisible(is_inkjet)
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
            known = self.cache_db.get_model_type(clean)
            if known is not None:
                self._known_models[key] = known
                self._set_cart_type_ui(bool(known == 1), is_new_model=False)
            else:
                self._set_cart_type_ui(self._current_is_inkjet, is_new_model=True)

    def reload_autocomplete(self) -> None:
        orgs = self.cache_db.get_all_orgs(by_frequency=True)
        models_pairs = self.cache_db.get_all_models(by_frequency=True)
        models = [m for m, _ in models_pairs]
        self._known_models = {m.lower(): int(ink) for m, ink in models_pairs}
        self.client_box.set_items(orgs, keep_text=True)
        self.cart_box.set_items(models, keep_text=True)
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
        is_active = self._is_active_sheet_selected()
        self.form_card.setVisible(is_active)
        self.readonly_badge.setVisible(not is_active)
        self.btn_bill.setEnabled(is_active)
        self.btn_unbill.setEnabled(is_active)
        self.btn_delete.setEnabled(is_active)
        self.btn_undo.setEnabled(is_active and len(self._undo_stack) > 0)

    def update_reserve_badge(self) -> None:
        nums = self.config.get_reserved_numbers()
        if nums:
            self.btn_new_num.setToolTip(
                f"Мгновенный уникальный номер из запаса (осталось {len(nums)} шт., след. {nums[0]}). Работает и офлайн."
            )
        else:
            self.btn_new_num.setToolTip("Запас номеров пуст — нажмите для бронирования блока в Google.")

    def _assign_new_number(self) -> None:
        num = self.config.pop_reserved_number()
        if num is None:
            self.request_reserve_numbers.emit()
            QMessageBox.information(
                self,
                "Бронирование номеров",
                "Локальный запас номеров сейчас пополняется из Google.\n"
                "Подождите 1–2 секунды и нажмите «+ Новый №» снова.",
            )
            return

        self.num_edit.setText(str(num))
        if self._duplicate_mode:
            self.history_hint.setText(
                f"Дублирование строки: присвоен <b>№ {num}</b> — нажмите <b>Enter</b> или «Добавить» для сохранения."
            )
        else:
            self.history_hint.setText(f"Присвоен уникальный номер из запаса: <b>{num}</b>")
        self.history_hint.setStyleSheet(
            "background: #EBF5FB; color: #1B4F72; border: 1px solid #AED6F1; padding: 5px 10px; border-radius: 5px;"
        )
        self.history_hint.setVisible(True)
        self.update_reserve_badge()
        self.num_edit.setFocus()

        if len(self.config.get_reserved_numbers()) < 5:
            self.request_reserve_numbers.emit()

    def _on_num_enter_pressed(self) -> None:
        if self._duplicate_mode and self.num_edit.text().strip():
            self._submit_record()
        else:
            self._lookup_number()

    def _lookup_number(self) -> None:
        if self._current_is_inkjet:
            return
        num = self.num_edit.text().strip()
        if not num:
            if not self._duplicate_mode:
                self.history_hint.setVisible(False)
            return

        history = self.cache_db.find_history_by_number(num, limit=10)
        if not history:
            if not self._duplicate_mode:
                self.history_hint.setText(f"№ {num}: записей в истории пока нет (новый картридж).")
                self.history_hint.setStyleSheet(
                    "background: #F4F6F7; color: #566573; padding: 5px 10px; border-radius: 5px;"
                )
                self.history_hint.setVisible(True)
            return

        last = history[0]
        if not self._duplicate_mode:
            if last.get("org") and not self.client_box.text().strip():
                self.client_box.setText(FL_DISPLAY if last["org"].lower() == "фл" else last["org"])
            if last.get("cartridge") and not self.cart_box.text().strip():
                self.cart_box.setText(last["cartridge"])

        last_toner = ""
        if last.get("details_json"):
            try:
                d = json.loads(last["details_json"])
                last_toner = d.get("toner", "")
            except Exception:
                pass

        info_parts = [
            f"<b>№ {num}</b> — визитов: {len(history)}.",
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
                work_parts.append("Заправка")
                details["refill"] = True
                details["toner"] = self.toner_combo.currentText().strip()

            selected_parts = []
            if self.chk_laser_repair.isChecked():
                selected_parts = [cb.text() for cb in self.repair_checkboxes if cb.isChecked()]
                work_parts.extend(selected_parts)
            details["parts"] = selected_parts

            flags = []
            if self.chk_flag_full.isChecked():
                flags.append("Полный")
            if self.chk_flag_new.isChecked():
                flags.append("Новый")
            if self.chk_flag_writeoff.isChecked():
                flags.append("Списать")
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
                    work_parts.append(f"Заправка ({ink_type}, {ml} мл)")
                else:
                    work_parts.append(f"Заправка ({ink_type})")

            selected_parts = [cb.text() for cb in self.inkjet_checkboxes if cb.isChecked()]
            work_parts.extend(selected_parts)
            details["parts"] = selected_parts

            flags = []
            if self.chk_ink_new.isChecked():
                flags.append("Новый")
            if self.chk_ink_writeoff.isChecked():
                flags.append("Списать")
            work_parts.extend(flags)
            details["flags"] = flags

            extra = self.ink_extra_edit.text().strip()
            if extra:
                work_parts.append(extra)
                details["extra"] = extra

        return ", ".join(work_parts), details

    def _submit_record(self) -> None:
        if not self._is_active_sheet_selected():
            return
        raw_client = self.client_box.text().strip()
        org = "фл" if raw_client.lower() in ("фл", "физ. лицо", "физ. лицо (фл)") else raw_client
        cart = self.cart_box.text().strip()
        is_inkjet = self._current_is_inkjet
        num = "" if is_inkjet else self.num_edit.text().strip()
        master = str(self.config.get("current_master", "Костя")).strip()
        date_str = self.date_edit.date().toString("dd.MM.yyyy")
        wear = self.wear_selector.value()
        comment = self.comment_edit.text().strip()
        work_text, details = self._build_work_payload()

        if not org:
            QMessageBox.warning(self, "Проверка", "Укажите клиента (или выберите «Физ. лицо (фл)» в выпадающем списке).")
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

        local_id = self.cache_db.insert_local_record(record, pending=True)
        self.cache_db.enqueue_op(
            op_type="add_record",
            file_id=self.table_cfg["spreadsheet_id"],
            file_name=self.table_cfg["name"],
            sheet_name=self.active_year,
            local_record_id=local_id,
            payload=record,
        )

        self._push_undo({"action": "add", "record_id": local_id, "snapshot": dict(record)})
        self._duplicate_mode = False
        self._reset_after_add()
        self.reload_autocomplete()
        self.reload_table(scroll_to_bottom=True)
        self.data_changed.emit()
        self.request_flush_queue.emit()

    def _reset_after_add(self) -> None:
        # Keep client pinned! Reset cartridge, number, works, wear, comment.
        self.num_edit.clear()
        self.cart_box.clear()
        self.history_hint.setVisible(False)
        self._set_cart_type_ui(False, is_new_model=False)

        self.chk_laser_refill.setChecked(True)
        self.chk_laser_repair.setChecked(False)
        for cb in self.repair_checkboxes:
            cb.setChecked(False)
        self.chk_flag_full.setChecked(False)
        self.chk_flag_new.setChecked(False)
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
        self.cart_box.setFocus()

    def _refresh_date_jump_combo(self, rows: List[Dict[str, Any]]) -> None:
        seen = set()
        unique_dates: List[str] = []
        for r in rows:
            d = str(r.get("date_str") or "").strip()
            if d and d not in seen:
                seen.add(d)
                unique_dates.append(d)
        # Newest dates first in the jump dropdown for convenience
        unique_dates.reverse()

        cur = self.date_jump_combo.currentText()
        self.date_jump_combo.blockSignals(True)
        self.date_jump_combo.clear()
        self.date_jump_combo.addItem("Все дни")
        self.date_jump_combo.addItems(unique_dates)
        idx = self.date_jump_combo.findText(cur)
        self.date_jump_combo.setCurrentIndex(idx if idx > 0 else 0)
        self.date_jump_combo.blockSignals(False)

    def _on_jump_date_selected(self, index: int) -> None:
        if index <= 0:
            return
        target_date = self.date_jump_combo.itemText(index)
        row_idx = self.table_model.find_first_row_for_date(target_date)
        if row_idx >= 0:
            model_idx = self.table_model.index(row_idx, 0)
            self.table_view.scrollTo(model_idx, QTableView.ScrollHint.PositionAtTop)
            self.table_view.selectRow(row_idx)
            self.table_view.setFocus()

    def reload_table(self, scroll_to_bottom: bool = False) -> None:
        sheet = self.sheet_combo.currentText() or self.active_year
        q = self.filter_edit.text().strip()
        only_unb = self.chk_unbilled.isChecked()
        only_c = self.chk_only_comments.isChecked()

        rows = self.cache_db.get_sheet_records(
            self.table_cfg["spreadsheet_id"],
            sheet,
            query=q,
            only_unbilled=only_unb,
            only_comments=only_c,
            chronological=True,
        )
        # Show date once per day in normal view; show on every row when filtered so context is clear
        filtered_mode = bool(q or only_unb or only_c)
        self.table_model.set_rows(rows, show_every_date=filtered_mode)
        self._refresh_date_jump_combo(rows)
        self.count_label.setText(f"Строк: {len(rows)}")
        if scroll_to_bottom and rows:
            QTimer.singleShot(20, self.table_view.scrollToBottom)

    def _selected_records(self) -> List[Dict[str, Any]]:
        sel = self.table_view.selectionModel()
        if not sel:
            return []
        row_indices = sorted({idx.row() for idx in sel.selectedRows()})
        return [r for r in (self.table_model.row_at(i) for i in row_indices) if r]

    def _on_cell_clicked(self, index: QModelIndex) -> None:
        rec = self.table_model.row_at(index.row())
        if not rec:
            return
        # Click on Cartridge column with orange '!' opens Info immediately
        if index.column() == 1 and str(rec.get("comment") or "").strip():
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
        can_edit = self._is_active_sheet_selected() and not bool(rec.get("is_archive"))
        dlg = InfoDialog(rec, self.config, can_edit=can_edit, parent=self)
        dlg.show_history_requested.connect(self.request_global_history.emit)
        dlg.record_edited.connect(lambda upd, orig=dict(rec): self._on_record_edited(orig, upd))
        dlg.exec()

    def _on_record_edited(self, original: Dict[str, Any], updated: Dict[str, Any]) -> None:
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
        self._push_undo({"action": "edit", "record_id": rec_id, "previous": original})
        self.reload_table(scroll_to_bottom=False)
        self.data_changed.emit()
        self.request_flush_queue.emit()

    # ==================== DELETE, UNDO (Ctrl+Z), COPY/PASTE, DUPLICATE (Ctrl+P) ====================
    def _push_undo(self, entry: Dict[str, Any]) -> None:
        self._undo_stack.append(entry)
        if len(self._undo_stack) > 25:
            self._undo_stack.pop(0)
        self.btn_undo.setEnabled(self._is_active_sheet_selected() and len(self._undo_stack) > 0)

    def _delete_selected_records(self) -> None:
        if not self._is_active_sheet_selected():
            return
        recs = self._selected_records()
        if not recs:
            return

        if len(recs) > 1:
            ans = QMessageBox.question(
                self,
                "Удаление записей",
                f"Удалить выбранные записи ({len(recs)} шт.)?\nПоследнее удаление можно отменить по Ctrl+Z.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return

        deleted_snapshots = []
        # Delete highest row_num first so Google Sheets row shifting stays accurate!
        for rec in sorted(recs, key=lambda r: int(r.get("row_num") or 0), reverse=True):
            rec_id = int(rec.get("id") or 0)
            if rec_id <= 0:
                continue
            snap = self.cache_db.delete_local_record(rec_id)
            if snap:
                deleted_snapshots.append(snap)
                if snap.get("pending"):
                    # Never reached Google yet — just drop its pending add/edit ops!
                    self.cache_db.remove_pending_ops_for_record(rec_id)
                else:
                    row_num = int(snap.get("row_num") or 0)
                    if row_num >= 2:
                        self.cache_db.enqueue_op(
                            op_type="delete_record",
                            file_id=self.table_cfg["spreadsheet_id"],
                            file_name=self.table_cfg["name"],
                            sheet_name=str(snap.get("sheet_name") or self.active_year),
                            local_record_id=rec_id,
                            payload={"row_num": row_num},
                        )

        if deleted_snapshots:
            self._push_undo({"action": "delete", "snapshots": list(reversed(deleted_snapshots))})
            self.reload_table(scroll_to_bottom=False)
            self.data_changed.emit()
            self.request_flush_queue.emit()

    def _undo_last_action(self) -> None:
        if not self._is_active_sheet_selected() or not self._undo_stack:
            return

        entry = self._undo_stack.pop()
        self.btn_undo.setEnabled(len(self._undo_stack) > 0)
        act = entry.get("action")

        if act == "add":
            rec_id = int(entry.get("record_id") or 0)
            cur = self.cache_db.delete_local_record(rec_id)
            if cur:
                if cur.get("pending"):
                    self.cache_db.remove_pending_ops_for_record(rec_id)
                elif int(cur.get("row_num") or 0) >= 2:
                    self.cache_db.enqueue_op(
                        op_type="delete_record",
                        file_id=self.table_cfg["spreadsheet_id"],
                        file_name=self.table_cfg["name"],
                        sheet_name=self.active_year,
                        local_record_id=rec_id,
                        payload={"row_num": int(cur["row_num"])},
                    )
        elif act == "delete":
            for snap in entry.get("snapshots") or []:
                restored = dict(snap)
                restored["row_num"] = 0
                new_id = self.cache_db.insert_local_record(restored, pending=True)
                self.cache_db.enqueue_op(
                    op_type="add_record",
                    file_id=self.table_cfg["spreadsheet_id"],
                    file_name=self.table_cfg["name"],
                    sheet_name=self.active_year,
                    local_record_id=new_id,
                    payload=restored,
                )
        elif act == "edit":
            rec_id = int(entry.get("record_id") or 0)
            prev = dict(entry.get("previous") or {})
            if rec_id > 0 and prev:
                prev["pending"] = True
                self.cache_db.update_record_local(rec_id, prev)
                self.cache_db.enqueue_op(
                    op_type="edit_record",
                    file_id=self.table_cfg["spreadsheet_id"],
                    file_name=self.table_cfg["name"],
                    sheet_name=str(prev.get("sheet_name") or self.active_year),
                    local_record_id=rec_id,
                    payload=prev,
                )
        elif act == "bill":
            prev_states = entry.get("previous") or []
            for billed_val in (True, False):
                ids = [int(x["id"]) for x in prev_states if bool(x["billed"]) is billed_val]
                rnums = [int(x["row_num"]) for x in prev_states if bool(x["billed"]) is billed_val and int(x["row_num"]) >= 2]
                if ids:
                    self.cache_db.set_records_billed_local(ids, billed_val)
                    self.cache_db.enqueue_op(
                        op_type="set_billed",
                        file_id=self.table_cfg["spreadsheet_id"],
                        file_name=self.table_cfg["name"],
                        sheet_name=self.active_year,
                        local_record_id=0,
                        payload={"billed": billed_val, "record_ids": ids, "row_nums": rnums},
                    )

        self.reload_table(scroll_to_bottom=False)
        self.data_changed.emit()
        self.request_flush_queue.emit()

    def _copy_selected_rows(self) -> None:
        recs = self._selected_records()
        if not recs:
            return
        self._clipboard_records = [dict(r) for r in recs]
        lines = []
        for r in recs:
            lines.append(
                "\t".join(
                    [
                        str(r.get("org") or ""),
                        str(r.get("cartridge") or ""),
                        str(r.get("number") or ""),
                        str(r.get("work") or ""),
                        str(r.get("master") or ""),
                        str(r.get("date_str") or ""),
                    ]
                )
            )
        QApplication.clipboard().setText("\n".join(lines))

    def _paste_copied_rows(self) -> None:
        if not self._is_active_sheet_selected():
            return
        if not self._clipboard_records:
            return
        today = self.date_edit.date().toString("dd.MM.yyyy")
        master = str(self.config.get("current_master", "Костя")).strip()
        last_id = 0
        for src in self._clipboard_records:
            rec = {
                "file_id": self.table_cfg["spreadsheet_id"],
                "file_name": self.table_cfg["name"],
                "sheet_name": self.active_year,
                "org": src.get("org", ""),
                "cartridge": src.get("cartridge", ""),
                "number": src.get("number", ""),
                "work": src.get("work", ""),
                "master": master,
                "date_str": today,
                "wear": int(src.get("wear") or 0),
                "comment": src.get("comment", ""),
                "billed": False,
                "details_json": src.get("details_json", ""),
                "is_inkjet": bool(src.get("is_inkjet")),
            }
            last_id = self.cache_db.insert_local_record(rec, pending=True)
            self.cache_db.enqueue_op(
                op_type="add_record",
                file_id=self.table_cfg["spreadsheet_id"],
                file_name=self.table_cfg["name"],
                sheet_name=self.active_year,
                local_record_id=last_id,
                payload=rec,
            )
            self._push_undo({"action": "add", "record_id": last_id, "snapshot": rec})

        self.reload_table(scroll_to_bottom=True)
        self.data_changed.emit()
        self.request_flush_queue.emit()

    def _duplicate_selected_row(self) -> None:
        """Ctrl+P: duplicates the selected cartridge into the entry bar and focuses Number field!"""
        if not self._is_active_sheet_selected():
            return
        recs = self._selected_records()
        if not recs:
            return
        rec = recs[-1]

        org = str(rec.get("org") or "")
        self.client_box.setText(FL_DISPLAY if org.lower() == "фл" else org)
        self.cart_box.setText(str(rec.get("cartridge") or ""))

        details = {}
        if rec.get("details_json"):
            try:
                details = json.loads(rec["details_json"])
            except Exception:
                details = {}

        work_low = str(rec.get("work") or "").lower()
        is_ink = details.get("type") == "inkjet" or bool(rec.get("is_inkjet"))
        self._set_cart_type_ui(is_ink, is_new_model=False)

        parts_low = {p.lower() for p in (details.get("parts") or [])}
        flags_low = {f.lower() for f in (details.get("flags") or [])}

        if not is_ink:
            self.chk_laser_refill.setChecked(bool(details.get("refill")) or ("заправка" in work_low))
            if details.get("toner"):
                idx = self.toner_combo.findText(str(details["toner"]))
                if idx >= 0:
                    self.toner_combo.setCurrentIndex(idx)
            any_part = False
            for cb in self.repair_checkboxes:
                hit = (cb.text().lower() in parts_low) or (cb.text().lower() in work_low)
                cb.setChecked(hit)
                if hit:
                    any_part = True
            self.chk_laser_repair.setChecked(any_part)
            self.chk_flag_full.setChecked("полный" in flags_low or "полный" in work_low)
            self.chk_flag_new.setChecked("новый" in flags_low or "новый" in work_low)
            self.chk_flag_writeoff.setChecked("списать" in flags_low or "списать" in work_low)
            self.laser_extra_edit.setText(str(details.get("extra") or ""))
        else:
            self.chk_ink_refill.setChecked(bool(details.get("refill")) or ("заправка" in work_low))
            if str(details.get("ink_type") or "").lower() == "оригинал" or "оригинал" in work_low:
                self.rb_ink_orig.setChecked(True)
            else:
                self.rb_ink_compat.setChecked(True)
            if details.get("ink_ml"):
                self.chk_ink_ml.setChecked(True)
                self.ink_ml_spin.setValue(int(details["ink_ml"]))
            else:
                self.chk_ink_ml.setChecked(False)
            for cb in self.inkjet_checkboxes:
                cb.setChecked((cb.text().lower() in parts_low) or (cb.text().lower() in work_low))
            self.chk_ink_new.setChecked("новый" in flags_low or "новый" in work_low)
            self.chk_ink_writeoff.setChecked("списать" in flags_low or "списать" in work_low)
            self.ink_extra_edit.setText(str(details.get("extra") or ""))

        self.wear_selector.set_value(int(rec.get("wear") or 0))
        self.comment_edit.setText(str(rec.get("comment") or ""))

        self._duplicate_mode = True
        self.num_edit.clear()
        if not is_ink:
            self.history_hint.setText(
                "<b>Дублирование (Ctrl+P):</b> введите № картриджа или нажмите <b>«+ Новый №»</b>, затем <b>Enter</b>."
            )
            self.history_hint.setStyleSheet(
                "background: #EBF5FB; color: #1B4F72; border: 1.5px solid #5DADE2; padding: 5px 10px; border-radius: 5px;"
            )
            self.history_hint.setVisible(True)
            self.num_edit.setFocus()
        else:
            self.history_hint.setText("<b>Дублирование струйного (Ctrl+P):</b> нажмите <b>«Добавить»</b>.")
            self.history_hint.setVisible(True)
            self.btn_submit.setFocus()

    def _mark_selected_billed(self, billed: bool) -> None:
        if not self._is_active_sheet_selected():
            return
        recs = self._selected_records()
        if not recs:
            QMessageBox.information(self, "Счёт", "Выделите одну или несколько строк в таблице.")
            return
        sheet = self.sheet_combo.currentText() or self.active_year
        prev_states = [
            {"id": int(r["id"]), "row_num": int(r.get("row_num") or 0), "billed": bool(r.get("billed"))}
            for r in recs
            if r.get("id")
        ]
        rec_ids = [x["id"] for x in prev_states]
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
        self._push_undo({"action": "bill", "previous": prev_states})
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
