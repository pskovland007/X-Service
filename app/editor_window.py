import json
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QAbstractTableModel, QDate, QModelIndex, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QIcon
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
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
from app.paths import get_icon_png
from app.sheets_api import SheetsClient
from app.version import APP_NAME
from app.widgets import (
    WEAR_LABELS,
    SearchComboBox,
    StatusBadgeDelegate,
    WearSelectorWidget,
    make_alert_icon,
)


class EditorTableModel(QAbstractTableModel):
    HEADERS = ["Организация", "Картридж", "№", "Вып. работа", "Сотрудник", "Дата", "Сост. / !"]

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
            if col == 0:
                return rec.get("org", "")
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

        if role == Qt.BackgroundRole and col == 0 and rec.get("billed"):
            return QBrush(QColor("#92D050"))

        if role == Qt.TextAlignmentRole and col in (2, 4, 5):
            return int(Qt.AlignCenter)

        if col == 6:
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


class SyncSheetWorker(QThread):
    finished_ok = Signal(int)
    failed = Signal(str)

    def __init__(self, sheets: SheetsClient, table_cfg: Dict[str, Any], cache_db: CacheDB, active_year: str):
        super().__init__()
        self.sheets = sheets
        self.table_cfg = table_cfg
        self.cache_db = cache_db
        self.active_year = active_year

    def run(self) -> None:
        try:
            cnt = self.sheets.sync_active_sheet(self.table_cfg, self.cache_db, self.active_year)
            self.finished_ok.emit(cnt)
        except Exception as exc:
            self.failed.emit(str(exc))


class AddRecordWorker(QThread):
    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(self, sheets: SheetsClient, table_cfg: Dict[str, Any], record: Dict[str, Any], active_year: str):
        super().__init__()
        self.sheets = sheets
        self.table_cfg = table_cfg
        self.record = record
        self.active_year = active_year

    def run(self) -> None:
        try:
            row_num = self.sheets.append_work_record(self.table_cfg, self.record, self.active_year)
            result = dict(self.record)
            result["row_num"] = row_num
            self.finished_ok.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))


class NextNumberWorker(QThread):
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, sheets: SheetsClient, main_table: Dict[str, Any]):
        super().__init__()
        self.sheets = sheets
        self.main_table = main_table

    def run(self) -> None:
        try:
            num = self.sheets.get_and_increment_counter(self.main_table)
            self.finished_ok.emit(num)
        except Exception as exc:
            self.failed.emit(str(exc))


class EditorWindow(QMainWindow):
    """Independent window for editing one employee's active year sheet."""

    data_changed = Signal()

    def __init__(
        self,
        table_cfg: Dict[str, Any],
        config: AppConfig,
        cache_db: CacheDB,
        sheets: SheetsClient,
        parent=None,
    ):
        super().__init__(parent)
        self.table_cfg = table_cfg
        self.config = config
        self.cache_db = cache_db
        self.sheets = sheets
        self.active_year = str(config.get("active_year", "2027"))
        self._workers: List[QThread] = []
        self._inkjet_models_lower = set()

        self.setWindowTitle(f"{APP_NAME} — {table_cfg['name']} ({self.active_year})")
        self.resize(1120, 740)
        icon_path = get_icon_png()
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        self._build_ui()
        self._reload_autocomplete()
        self._reload_table_from_cache()

        interval_ms = max(15, int(config.get("sync_interval_sec", 45))) * 1000
        self._sync_timer = QTimer(self)
        self._sync_timer.timeout.connect(self.sync_from_google)
        self._sync_timer.start(interval_ms)

        QTimer.singleShot(250, self.sync_from_google)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setSpacing(8)
        root.setContentsMargins(10, 10, 10, 8)

        form_card = QFrame()
        form_card.setObjectName("FormCard")
        card_lay = QVBoxLayout(form_card)
        card_lay.setSpacing(8)
        card_lay.setContentsMargins(12, 10, 12, 10)

        top_row = QHBoxLayout()
        mode_lbl = QLabel("Тип:")
        mode_lbl.setStyleSheet("font-weight: 600;")
        self.rb_laser = QRadioButton("Лазерный")
        self.rb_inkjet = QRadioButton("Струйный (без №)")
        self.rb_laser.setChecked(True)
        self.rb_laser.toggled.connect(self._on_mode_changed)

        top_row.addWidget(mode_lbl)
        top_row.addWidget(self.rb_laser)
        top_row.addWidget(self.rb_inkjet)
        top_row.addSpacing(20)

        top_row.addWidget(QLabel("Сотрудник:"))
        self.master_combo = QComboBox()
        self.master_combo.setMinimumWidth(110)
        self._populate_masters()
        btn_add_master = QPushButton("+")
        btn_add_master.setFixedWidth(26)
        btn_add_master.setToolTip("Добавить сотрудника")
        btn_add_master.clicked.connect(self._add_master_inline)
        top_row.addWidget(self.master_combo)
        top_row.addWidget(btn_add_master)
        top_row.addSpacing(12)

        top_row.addWidget(QLabel("Дата:"))
        self.date_edit = QDateEdit(QDate.currentDate())
        self.date_edit.setDisplayFormat("dd.MM.yyyy")
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setFixedWidth(115)
        top_row.addWidget(self.date_edit)
        top_row.addStretch()

        card_lay.addLayout(top_row)

        fields_row = QHBoxLayout()
        fields_row.setSpacing(8)

        self.num_edit = QLineEdit()
        self.num_edit.setPlaceholderText("№ картриджа")
        self.num_edit.setFixedWidth(115)
        self.num_edit.editingFinished.connect(self._lookup_number)
        self.num_edit.returnPressed.connect(self._lookup_number)

        self.btn_new_num = QPushButton("+ Новый №")
        self.btn_new_num.setObjectName("AccentSecondaryBtn")
        self.btn_new_num.setToolTip("Получить следующий единый номер из главной таблицы")
        self.btn_new_num.clicked.connect(self._fetch_next_number)

        self.org_combo = SearchComboBox("Начните вводить организацию...")
        self.org_combo.setMinimumWidth(260)

        self.keep_org_chk = QCheckBox("Оставить")
        self.keep_org_chk.setToolTip("Не очищать организацию после добавления (удобно для партии)")

        self.cart_combo = SearchComboBox("Модель картриджа...")
        self.cart_combo.setMinimumWidth(210)
        self.cart_combo.currentTextChanged.connect(self._on_cartridge_changed)

        fields_row.addWidget(QLabel("№:"))
        fields_row.addWidget(self.num_edit)
        fields_row.addWidget(self.btn_new_num)
        fields_row.addSpacing(6)
        fields_row.addWidget(QLabel("Фирма:"))
        fields_row.addWidget(self.org_combo, 2)
        fields_row.addWidget(self.keep_org_chk)
        fields_row.addSpacing(6)
        fields_row.addWidget(QLabel("Картридж:"))
        fields_row.addWidget(self.cart_combo, 1)

        card_lay.addLayout(fields_row)

        self.history_hint = QLabel("")
        self.history_hint.setWordWrap(True)
        self.history_hint.setVisible(False)
        self.history_hint.setObjectName("HistoryHint")
        card_lay.addWidget(self.history_hint)

        self.work_stack = QStackedWidget()
        self.work_stack.addWidget(self._build_laser_panel())
        self.work_stack.addWidget(self._build_inkjet_panel())
        card_lay.addWidget(self.work_stack)

        bottom_form_row = QHBoxLayout()
        bottom_form_row.setSpacing(8)

        bottom_form_row.addWidget(QLabel("Износ:"))
        self.wear_selector = WearSelectorWidget()
        bottom_form_row.addWidget(self.wear_selector)
        bottom_form_row.addSpacing(10)

        alert_lbl = QLabel()
        alert_lbl.setPixmap(make_alert_icon(18).pixmap(18, 18))
        alert_lbl.setToolTip("Комментарий для клиента (появится оранжевый значок ! в строке)")
        self.comment_edit = QLineEdit()
        self.comment_edit.setPlaceholderText("Комментарий для клиента (значок ! — необязательно)...")
        bottom_form_row.addWidget(alert_lbl)
        bottom_form_row.addWidget(self.comment_edit, 1)

        self.btn_submit = QPushButton("Добавить запись")
        self.btn_submit.setObjectName("PrimaryBtn")
        self.btn_submit.setMinimumHeight(34)
        self.btn_submit.setMinimumWidth(155)
        self.btn_submit.clicked.connect(self._submit_record)
        bottom_form_row.addWidget(self.btn_submit)

        card_lay.addLayout(bottom_form_row)
        root.addWidget(form_card)

        filter_row = QHBoxLayout()
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText(f"Фильтр по листу {self.active_year} (фирма, картридж, №, работа)...")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._reload_table_from_cache)

        self.btn_refresh = QPushButton("Обновить из Google")
        self.btn_refresh.clicked.connect(self.sync_from_google)

        self.count_label = QLabel("Записей: 0")
        self.count_label.setStyleSheet("color: #566573; font-weight: 600;")

        filter_row.addWidget(self.filter_edit, 1)
        filter_row.addWidget(self.count_label)
        filter_row.addWidget(self.btn_refresh)
        root.addLayout(filter_row)

        self.table_model = EditorTableModel(self)
        self.table_view = QTableView()
        self.table_view.setModel(self.table_model)
        self.table_view.setSelectionBehavior(QTableView.SelectRows)
        self.table_view.setAlternatingRowColors(True)
        self.table_view.verticalHeader().setDefaultSectionSize(28)
        self.table_view.verticalHeader().setVisible(False)
        self.table_view.setItemDelegateForColumn(6, StatusBadgeDelegate(self.table_view))
        self.table_view.doubleClicked.connect(self._show_row_preview)

        hdr = self.table_view.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.Interactive)
        hdr.resizeSection(1, 170)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(6, QHeaderView.Fixed)
        hdr.resizeSection(6, 92)

        root.addWidget(self.table_view, 1)

        self.statusBar().showMessage(f"Готово к работе — {self.table_cfg['name']} ({self.active_year})")

    def _build_laser_panel(self) -> QWidget:
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(6)

        row1 = QHBoxLayout()
        self.chk_laser_refill = QCheckBox("Заправка")
        self.chk_laser_refill.setChecked(True)
        self.chk_laser_refill.setStyleSheet("font-weight: 600;")

        self.toner_combo = QComboBox()
        self.toner_combo.setMinimumWidth(120)
        self._populate_toners()
        self.chk_laser_refill.toggled.connect(self.toner_combo.setEnabled)

        btn_add_toner = QPushButton("+")
        btn_add_toner.setFixedWidth(26)
        btn_add_toner.setToolTip("Добавить новый тонер")
        btn_add_toner.clicked.connect(self._add_toner_inline)

        self.chk_laser_repair = QCheckBox("Ремонт (запчасти)")
        self.chk_laser_repair.setStyleSheet("font-weight: 600;")

        self.chk_flag_new = QCheckBox("Новый")
        self.chk_flag_replace = QCheckBox("Замена полностью")
        self.chk_flag_writeoff = QCheckBox("Списать")

        self.laser_extra_edit = QLineEdit()
        self.laser_extra_edit.setPlaceholderText("Доп. работа (вручную)...")
        self.laser_extra_edit.setMaximumWidth(200)

        row1.addWidget(self.chk_laser_refill)
        row1.addWidget(QLabel("Тонер:"))
        row1.addWidget(self.toner_combo)
        row1.addWidget(btn_add_toner)
        row1.addSpacing(14)
        row1.addWidget(self.chk_laser_repair)
        row1.addSpacing(14)
        row1.addWidget(self.chk_flag_new)
        row1.addWidget(self.chk_flag_replace)
        row1.addWidget(self.chk_flag_writeoff)
        row1.addWidget(self.laser_extra_edit)
        row1.addStretch()
        lay.addLayout(row1)

        self.repair_frame = QFrame()
        self.repair_frame.setObjectName("SubPanel")
        self.repair_frame.setVisible(False)
        self.repair_grid = QGridLayout(self.repair_frame)
        self.repair_grid.setContentsMargins(8, 6, 8, 6)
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
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(6)

        row1 = QHBoxLayout()
        self.chk_ink_refill = QCheckBox("Заправка чернилами")
        self.chk_ink_refill.setChecked(True)
        self.chk_ink_refill.setStyleSheet("font-weight: 600;")

        self.ink_type_group = QButtonGroup(self)
        self.rb_ink_compat = QRadioButton("Совместимые")
        self.rb_ink_orig = QRadioButton("Оригинал")
        self.rb_ink_compat.setChecked(True)
        self.ink_type_group.addButton(self.rb_ink_compat)
        self.ink_type_group.addButton(self.rb_ink_orig)

        self.chk_ink_ml = QCheckBox("Указать объём:")
        self.ink_ml_spin = QSpinBox()
        self.ink_ml_spin.setRange(1, 2000)
        self.ink_ml_spin.setValue(10)
        self.ink_ml_spin.setSuffix(" мл")
        self.ink_ml_spin.setEnabled(False)

        self.ml_preset_btns: List[QPushButton] = []
        row1.addWidget(self.chk_ink_refill)
        row1.addWidget(self.rb_ink_compat)
        row1.addWidget(self.rb_ink_orig)
        row1.addSpacing(12)
        row1.addWidget(self.chk_ink_ml)
        row1.addWidget(self.ink_ml_spin)

        for ml in (5, 10, 15, 20, 50, 100):
            b = QPushButton(f"{ml}")
            b.setFixedWidth(34)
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
        self.ink_extra_checks_layout = QHBoxLayout()
        self.inkjet_checkboxes: List[QCheckBox] = []
        self._rebuild_inkjet_checkboxes()

        self.chk_ink_new = QCheckBox("Новый")
        self.chk_ink_writeoff = QCheckBox("Списать")
        self.ink_extra_edit = QLineEdit()
        self.ink_extra_edit.setPlaceholderText("Доп. работа (вручную)...")
        self.ink_extra_edit.setMaximumWidth(220)

        row2.addLayout(self.ink_extra_checks_layout)
        row2.addSpacing(12)
        row2.addWidget(self.chk_ink_new)
        row2.addWidget(self.chk_ink_writeoff)
        row2.addWidget(self.ink_extra_edit)
        row2.addStretch()
        lay.addLayout(row2)
        return panel

    def _populate_masters(self) -> None:
        cur = self.master_combo.currentText() or str(self.config.get("current_master", "Костя"))
        self.master_combo.clear()
        self.master_combo.addItems(list(self.config.get("masters") or ["Костя", "Дэн"]))
        idx = self.master_combo.findText(cur)
        if idx >= 0:
            self.master_combo.setCurrentIndex(idx)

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
        btn_add.setFixedWidth(26)
        btn_add.setToolTip("Добавить вид работы для струйных")
        btn_add.clicked.connect(self._add_inkjet_part_inline)
        self.ink_extra_checks_layout.addWidget(btn_add)

    def _push_shared_lists_async(self) -> None:
        main_tbl = self.config.get_main_table()
        if not main_tbl:
            return

        class _PushLists(QThread):
            def __init__(self, sh, tbl):
                super().__init__()
                self.sh = sh
                self.tbl = tbl

            def run(self):
                try:
                    self.sh.sync_shared_lists(self.tbl, push_local=True)
                except Exception:
                    pass

        w = _PushLists(self.sheets, main_tbl)
        self._track_worker(w)
        w.start()

    def _add_toner_inline(self) -> None:
        name, ok = QInputDialog.getText(self, "Новый тонер", "Название тонера:")
        if ok and name.strip():
            self.config.add_unique_list_item("toners", name.strip())
            self._populate_toners()
            self.toner_combo.setCurrentText(name.strip())
            self._push_shared_lists_async()

    def _add_repair_part_inline(self) -> None:
        name, ok = QInputDialog.getText(self, "Новая деталь", "Название детали / операции:")
        if ok and name.strip():
            self.config.add_unique_list_item("repair_parts", name.strip())
            self._rebuild_repair_checkboxes()
            for cb in self.repair_checkboxes:
                if cb.text().lower() == name.strip().lower():
                    cb.setChecked(True)
            self._push_shared_lists_async()

    def _add_inkjet_part_inline(self) -> None:
        name, ok = QInputDialog.getText(self, "Работа для струйного", "Название операции:")
        if ok and name.strip():
            self.config.add_unique_list_item("inkjet_parts", name.strip())
            self._rebuild_inkjet_checkboxes()
            self._push_shared_lists_async()

    def _add_master_inline(self) -> None:
        name, ok = QInputDialog.getText(self, "Новый сотрудник", "Имя сотрудника:")
        if ok and name.strip():
            self.config.add_unique_list_item("masters", name.strip())
            self._populate_masters()
            self.master_combo.setCurrentText(name.strip())
            self._push_shared_lists_async()

    def _on_mode_changed(self) -> None:
        is_laser = self.rb_laser.isChecked()
        self.work_stack.setCurrentIndex(0 if is_laser else 1)
        self.num_edit.setEnabled(is_laser)
        self.btn_new_num.setEnabled(is_laser)
        if not is_laser:
            self.num_edit.clear()
            self.history_hint.setVisible(False)

    def _on_cartridge_changed(self, text: str) -> None:
        key = (text or "").strip().lower()
        if key and key in self._inkjet_models_lower and self.rb_laser.isChecked():
            self.rb_inkjet.setChecked(True)

    def _reload_autocomplete(self) -> None:
        orgs = self.cache_db.get_all_orgs()
        models_pairs = self.cache_db.get_all_models()
        models = [m for m, _ in models_pairs]
        self._inkjet_models_lower = {m.lower() for m, ink in models_pairs if ink == 1}
        self.org_combo.set_items(orgs, keep_text=True)
        self.cart_combo.set_items(models, keep_text=True)

    def _lookup_number(self) -> None:
        if not self.rb_laser.isChecked():
            return
        num = self.num_edit.text().strip()
        if not num:
            self.history_hint.setVisible(False)
            return

        history = self.cache_db.find_history_by_number(num, limit=5)
        if not history:
            self.history_hint.setText(f"№ {num}: записей в истории пока не найдено (новый картридж).")
            self.history_hint.setStyleSheet(
                "background: #F4F6F7; color: #566573; padding: 6px 10px; border-radius: 5px;"
            )
            self.history_hint.setVisible(True)
            return

        last = history[0]
        if last.get("org") and not self.keep_org_chk.isChecked():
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
            f"<b>№ {num}</b> — найдено записей: {len(history)}.",
            f"Последний визит: <b>{last.get('date_str') or '—'}</b> ({last.get('file_name')}/{last.get('sheet_name')}) — {last.get('work') or '—'}",
        ]
        if last_toner:
            info_parts.append(f"[Тонер: <b>{last_toner}</b>]")
        wear = int(last.get("wear") or 0)
        if wear in (1, 2, 3):
            info_parts.append(f"[Износ: <b>{WEAR_LABELS[wear]}</b>]")

        comment = last.get("comment", "").strip()
        if comment:
            info_parts.append(f"<br><span style='color:#C8520E;'><b>! Важно:</b> {comment}</span>")
            self.history_hint.setStyleSheet(
                "background: #FEF5E7; color: #1C2833; border: 1px solid #F5B041; padding: 6px 10px; border-radius: 5px;"
            )
        else:
            self.history_hint.setStyleSheet(
                "background: #EAFAF1; color: #145A32; border: 1px solid #A9DFBF; padding: 6px 10px; border-radius: 5px;"
            )

        self.history_hint.setText(" ".join(info_parts))
        self.history_hint.setVisible(True)

    def _fetch_next_number(self) -> None:
        main_tbl = self.config.get_main_table()
        if not main_tbl:
            QMessageBox.warning(self, "Нет таблицы", "Сначала настройте главную таблицу в Настройках.")
            return
        self.btn_new_num.setEnabled(False)
        self.btn_new_num.setText("...")
        worker = NextNumberWorker(self.sheets, main_tbl)
        worker.finished_ok.connect(self._on_next_number_ready)
        worker.failed.connect(self._on_next_number_failed)
        self._track_worker(worker)
        worker.start()

    def _on_next_number_ready(self, num: str) -> None:
        self.btn_new_num.setEnabled(self.rb_laser.isChecked())
        self.btn_new_num.setText("+ Новый №")
        self.num_edit.setText(num)
        self.history_hint.setText(f"Присвоен новый единый номер: <b>{num}</b>")
        self.history_hint.setStyleSheet(
            "background: #EBF5FB; color: #1B4F72; border: 1px solid #AED6F1; padding: 6px 10px; border-radius: 5px;"
        )
        self.history_hint.setVisible(True)

    def _on_next_number_failed(self, err: str) -> None:
        self.btn_new_num.setEnabled(self.rb_laser.isChecked())
        self.btn_new_num.setText("+ Новый №")
        QMessageBox.critical(self, "Ошибка счётчика", err)

    def _build_work_payload(self) -> Tuple[str, Dict[str, Any]]:
        is_laser = self.rb_laser.isChecked()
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
        org = self.org_combo.currentText().strip()
        cart = self.cart_combo.currentText().strip()
        is_laser = self.rb_laser.isChecked()
        num = self.num_edit.text().strip() if is_laser else ""
        master = self.master_combo.currentText().strip()
        date_str = self.date_edit.date().toString("dd.MM.yyyy")
        wear = self.wear_selector.value()
        comment = self.comment_edit.text().strip()
        work_text, details = self._build_work_payload()

        if not org:
            QMessageBox.warning(self, "Проверка", "Укажите организацию.")
            return
        if not cart:
            QMessageBox.warning(self, "Проверка", "Укажите модель картриджа.")
            return
        if not work_text:
            QMessageBox.warning(self, "Проверка", "Отметьте хотя бы один вид выполненной работы.")
            return

        if master:
            self.config.set("current_master", master)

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
            "is_inkjet": not is_laser,
        }

        self.btn_submit.setEnabled(False)
        self.btn_submit.setText("Сохранение...")
        self.statusBar().showMessage("Отправка записи в Google Таблицу...")

        worker = AddRecordWorker(self.sheets, self.table_cfg, record, self.active_year)
        worker.finished_ok.connect(self._on_record_added)
        worker.failed.connect(self._on_record_add_failed)
        self._track_worker(worker)
        worker.start()

    def _on_record_added(self, saved_rec: Dict[str, Any]) -> None:
        self.btn_submit.setEnabled(True)
        self.btn_submit.setText("Добавить запись")

        self.cache_db.append_single_record(saved_rec)
        self._reload_autocomplete()
        self._reload_table_from_cache()
        self._reset_form_after_add()
        self.statusBar().showMessage(
            f"Запись добавлена в {self.table_cfg['name']} ({self.active_year}, строка {saved_rec.get('row_num') or '?'})"
        )
        self.data_changed.emit()

    def _on_record_add_failed(self, err: str) -> None:
        self.btn_submit.setEnabled(True)
        self.btn_submit.setText("Добавить запись")
        self.statusBar().showMessage("Ошибка сохранения записи")
        QMessageBox.critical(self, "Ошибка сохранения в Google", err)

    def _reset_form_after_add(self) -> None:
        self.num_edit.clear()
        if not self.keep_org_chk.isChecked():
            self.org_combo.setEditText("")
        self.cart_combo.setEditText("")
        self.history_hint.setVisible(False)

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

    def _reload_table_from_cache(self) -> None:
        rows = self.cache_db.get_sheet_records(
            self.table_cfg["spreadsheet_id"],
            self.active_year,
            query=self.filter_edit.text(),
        )
        self.table_model.set_rows(rows)
        self.count_label.setText(f"Записей: {len(rows)}")

    def sync_from_google(self) -> None:
        self.btn_refresh.setEnabled(False)
        self.statusBar().showMessage(f"Синхронизация листа {self.active_year}...")
        worker = SyncSheetWorker(self.sheets, self.table_cfg, self.cache_db, self.active_year)
        worker.finished_ok.connect(self._on_sync_ok)
        worker.failed.connect(self._on_sync_failed)
        self._track_worker(worker)
        worker.start()

    def _on_sync_ok(self, count: int) -> None:
        self.btn_refresh.setEnabled(True)
        self._reload_autocomplete()
        self._reload_table_from_cache()
        self.statusBar().showMessage(f"Синхронизировано ({self.active_year}): {count} записей")
        self.data_changed.emit()

    def _on_sync_failed(self, err: str) -> None:
        self.btn_refresh.setEnabled(True)
        self.statusBar().showMessage(f"Ошибка синхронизации: {err.splitlines()[0]}")

    def _show_row_preview(self, index: QModelIndex) -> None:
        rec = self.table_model.row_at(index.row())
        if not rec:
            return
        lines = [
            f"<b>Организация:</b> {rec.get('org') or '—'}",
            f"<b>Картридж:</b> {rec.get('cartridge') or '—'}   <b>№:</b> {rec.get('number') or 'без №'}",
            f"<b>Вып. работа:</b> {rec.get('work') or '—'}",
            f"<b>Сотрудник:</b> {rec.get('master') or '—'}   <b>Дата:</b> {rec.get('date_str') or '—'}",
        ]
        wear = int(rec.get("wear") or 0)
        if wear in (1, 2, 3):
            lines.append(f"<b>Состояние картриджа:</b> {WEAR_LABELS[wear]}")

        if rec.get("details_json"):
            try:
                d = json.loads(rec["details_json"])
                if d.get("toner"):
                    lines.append(f"<b>Тонер (для инженера):</b> {d['toner']}")
                if d.get("ink_type"):
                    ml_txt = f", {d['ink_ml']} мл" if d.get("ink_ml") else ""
                    lines.append(f"<b>Чернила:</b> {d['ink_type']}{ml_txt}")
                if d.get("parts"):
                    lines.append(f"<b>Детали:</b> {', '.join(d['parts'])}")
            except Exception:
                pass

        if rec.get("comment"):
            lines.append(
                f"<br><span style='color:#C8520E;'><b>! Комментарий для клиента:</b><br>{rec['comment']}</span>"
            )

        QMessageBox.information(self, "Информация о записи (Этап 1)", "<br>".join(lines))

    def _track_worker(self, worker: QThread) -> None:
        self._workers.append(worker)
        worker.finished.connect(lambda: self._workers.remove(worker) if worker in self._workers else None)
