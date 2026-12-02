from typing import Any, Dict, List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import CacheDB
from app.config import AppConfig


class CatalogTab(QWidget):
    """
    Unified 3-panel 'Справочники' editor inside Settings:
      - Lazy-initialized on first open + fast display cap (400 rows, expandable) for instant UI response
      - 'Расходные материалы': Name + Category (Laser / Inkjet) only
      - 'Картриджи': Model + Type + Per-cartridge consumable Price & COGS editor
      - 'Работы (Принтеры)': Work name + Guide Price & COGS
      - 'Клиенты': Ctrl/Shift multi-select, bulk delete & merge duplicates
    """

    catalog_changed = Signal()
    toners_changed = Signal()
    typo_services_changed = Signal()

    DEFAULT_DISPLAY_LIMIT = 400

    SECTIONS = [
        ("models", "Картриджи"),
        ("parts", "Расходные материалы"),
        ("toners", "Тонеры"),
        ("printer_works", "Работы (Принтеры)"),
        ("part_brands", "Производители"),
        ("typo_services", "Работы (Типография)"),
        ("orgs", "Клиенты"),
    ]

    def __init__(self, cache_db: CacheDB, config: AppConfig, parent=None):
        super().__init__(parent)
        self.cache_db = cache_db
        self.config = config
        self._active_section: str = "models"
        self._sec_buttons: Dict[str, QPushButton] = {}
        self._sec_badges: Dict[str, QLabel] = {}
        self._current_rows: List[Dict[str, Any]] = []
        self._initialized_data: bool = False
        self._show_all_rows: bool = False

        self._build_ui()

    def ensure_loaded(self) -> None:
        if not self._initialized_data:
            self._initialized_data = True
            self.refresh_all()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(10)

        # ==================== LEFT PANE: Sections ====================
        left_card = QFrame()
        left_card.setObjectName("CatLeftPane")
        left_card.setFixedWidth(226)
        left_card.setStyleSheet(
            """
            QFrame#CatLeftPane {
                background-color: #F8FAFB;
                border: 1px solid #DCE4E8;
                border-radius: 8px;
            }
            """
        )
        l_lay = QVBoxLayout(left_card)
        l_lay.setContentsMargins(8, 10, 8, 10)
        l_lay.setSpacing(6)

        l_hdr = QLabel("РАЗДЕЛЫ")
        l_hdr.setStyleSheet("font-size: 8.5pt; font-weight: 700; color: #7F8C8D; padding-left: 4px;")
        l_lay.addWidget(l_hdr)

        for key, label in self.SECTIONS:
            btn = QPushButton()
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(38)
            bl = QHBoxLayout(btn)
            bl.setContentsMargins(10, 0, 8, 0)
            bl.setSpacing(6)
            lbl_txt = QLabel(label)
            lbl_txt.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            lbl_txt.setStyleSheet("background: transparent; border: none; font-weight: 600;")
            badge = QLabel("—")
            badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setMinimumWidth(36)
            badge.setFixedHeight(20)
            badge.setStyleSheet(
                "background: #EAECEE; color: #566573; border-radius: 10px; "
                "font-size: 8.2pt; font-weight: 700; padding: 0px 6px;"
            )
            bl.addWidget(lbl_txt, 1)
            bl.addWidget(badge)
            btn.clicked.connect(lambda _chk=False, k=key: self._select_section(k))
            self._sec_buttons[key] = btn
            self._sec_badges[key] = badge
            l_lay.addWidget(btn)

        l_lay.addStretch(1)

        hint_card = QFrame()
        hint_card.setStyleSheet(
            "QFrame { background-color: #FEF9E7; border: 1px solid #F7DC6F; border-radius: 6px; }"
        )
        h_lay = QVBoxLayout(hint_card)
        h_lay.setContentsMargins(8, 7, 8, 7)
        h_lay.setSpacing(2)
        ht = QLabel("Мультивыбор:")
        ht.setStyleSheet("font-weight: 700; font-size: 8.5pt; color: #7D6608; border: none; background: transparent;")
        hb = QLabel("• Ctrl + клик — несколько строк\n• Shift + клик — диапазон\n• Удобно для массового удаления")
        hb.setWordWrap(True)
        hb.setStyleSheet("font-size: 8.2pt; color: #5D6D7E; border: none; background: transparent;")
        h_lay.addWidget(ht)
        h_lay.addWidget(hb)
        l_lay.addWidget(hint_card)

        root.addWidget(left_card)

        # ==================== CENTER PANE: Unified Table ====================
        center_lay = QVBoxLayout()
        center_lay.setSpacing(6)

        c_top = QHBoxLayout()
        c_top.setSpacing(8)
        self.sec_title_lbl = QLabel("Картриджи")
        self.sec_title_lbl.setStyleSheet("font-size: 12pt; font-weight: 700; color: #1C2833;")
        self.sel_pill_lbl = QLabel("")
        self.sel_pill_lbl.setVisible(False)
        self.sel_pill_lbl.setStyleSheet(
            "background: #D4EFDF; color: #145A32; border: 1px solid #82E0AA; "
            "border-radius: 10px; padding: 2px 9px; font-size: 8.5pt; font-weight: 700;"
        )
        c_top.addWidget(self.sec_title_lbl)
        c_top.addWidget(self.sel_pill_lbl)
        c_top.addStretch(1)
        center_lay.addLayout(c_top)

        srch_row = QHBoxLayout()
        srch_row.setSpacing(6)
        self.search_edit = QLineEdit()
        self.search_edit.setFixedHeight(28)
        self.search_edit.setPlaceholderText("Поиск по разделу...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._on_search_changed)
        self.count_lbl = QLabel("0")
        self.count_lbl.setStyleSheet("color: #566573; font-size: 9pt; font-weight: 600;")
        self.btn_show_all = QPushButton("Показать все")
        self.btn_show_all.setFixedHeight(26)
        self.btn_show_all.setVisible(False)
        self.btn_show_all.clicked.connect(self._expand_all_rows)
        srch_row.addWidget(self.search_edit, 1)
        srch_row.addWidget(self.count_lbl)
        srch_row.addWidget(self.btn_show_all)
        center_lay.addLayout(srch_row)

        self.table = QTableWidget(0, 2)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.table.setStyleSheet(
            """
            QTableWidget {
                background-color: #FFFFFF;
                alternate-background-color: #F8FBF9;
                border: 1px solid #CFD8DC;
                border-radius: 6px;
                gridline-color: #E5ECE9;
                selection-background-color: #D4EFDF;
                selection-color: #145A32;
            }
            QTableWidget::item {
                padding: 2px 8px;
            }
            """
        )
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        center_lay.addWidget(self.table, 1)

        root.addLayout(center_lay, 1)

        # ==================== RIGHT PANE: Contextual Editor & Actions ====================
        right_card = QFrame()
        right_card.setObjectName("CatRightPane")
        right_card.setFixedWidth(274)
        right_card.setStyleSheet(
            """
            QFrame#CatRightPane {
                background-color: #F8FAFB;
                border: 1px solid #DCE4E8;
                border-radius: 8px;
            }
            """
        )
        r_lay = QVBoxLayout(right_card)
        r_lay.setContentsMargins(12, 10, 12, 10)
        r_lay.setSpacing(7)

        self.ed_header_lbl = QLabel("ДЕЙСТВИЯ")
        self.ed_header_lbl.setStyleSheet("font-size: 8.8pt; font-weight: 700; color: #1B4F72;")
        r_lay.addWidget(self.ed_header_lbl)

        self.ed_sel_info = QLabel("Выберите строку или несколько (Ctrl / Shift)")
        self.ed_sel_info.setWordWrap(True)
        self.ed_sel_info.setStyleSheet("font-size: 8.6pt; color: #566573;")
        r_lay.addWidget(self.ed_sel_info)

        self.btn_del_sel = QPushButton("Удалить выбранные")
        self.btn_del_sel.setFixedHeight(30)
        self.btn_del_sel.setStyleSheet(
            "QPushButton { background-color: #FDEDEC; color: #922B21; border: 1px solid #F1948A; font-weight: 600; }"
            "QPushButton:hover { background-color: #FADBD8; }"
            "QPushButton:disabled { background-color: #F4F6F7; color: #95A5A6; border-color: #D5DBDB; }"
        )
        self.btn_del_sel.clicked.connect(self._delete_selected)
        r_lay.addWidget(self.btn_del_sel)

        self.btn_ctx_bulk = QPushButton("Переключить Лазер ↔ Стр.")
        self.btn_ctx_bulk.setFixedHeight(30)
        self.btn_ctx_bulk.setStyleSheet(
            "QPushButton { background-color: #EBF5FB; color: #1B4F72; border: 1px solid #85C1E9; font-weight: 600; }"
            "QPushButton:hover { background-color: #D6EAF8; }"
            "QPushButton:disabled { background-color: #F4F6F7; color: #95A5A6; border-color: #D5DBDB; }"
        )
        self.btn_ctx_bulk.clicked.connect(self._run_ctx_bulk_action)
        r_lay.addWidget(self.btn_ctx_bulk)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("color: #DCE4E8;")
        r_lay.addWidget(sep)

        self.lbl_name = QLabel("Название:")
        self.lbl_name.setStyleSheet("font-size: 8.8pt; font-weight: 600; color: #34495E;")
        self.ed_name = QLineEdit()
        self.ed_name.setFixedHeight(28)
        self.ed_name.setPlaceholderText("Введите название...")
        r_lay.addWidget(self.lbl_name)
        r_lay.addWidget(self.ed_name)

        self.lbl_type = QLabel("Тип:")
        self.lbl_type.setStyleSheet("font-size: 8.8pt; font-weight: 600; color: #34495E;")
        self.ed_type_combo = QComboBox()
        self.ed_type_combo.setFixedHeight(28)
        self.ed_type_combo.currentIndexChanged.connect(self._on_type_combo_changed)
        r_lay.addWidget(self.lbl_type)
        r_lay.addWidget(self.ed_type_combo)

        # ---- Per-cartridge consumable selector (visible ONLY in 'Картриджи'!) ----
        self.model_part_host = QWidget()
        self.model_part_host.setObjectName("CatModelPartHost")
        self.model_part_host.setStyleSheet("QWidget#CatModelPartHost { background: transparent; }")
        mp_lay = QVBoxLayout(self.model_part_host)
        mp_lay.setContentsMargins(0, 2, 0, 0)
        mp_lay.setSpacing(4)
        lbl_mp = QLabel("Расходник / услуга для этой модели:")
        lbl_mp.setStyleSheet("font-size: 8.5pt; font-weight: 600; color: #1B4F72;")
        self.ed_model_part_combo = QComboBox()
        self.ed_model_part_combo.setFixedHeight(28)
        self.ed_model_part_combo.currentTextChanged.connect(self._load_selected_model_part_price)
        mp_lay.addWidget(lbl_mp)
        mp_lay.addWidget(self.ed_model_part_combo)
        r_lay.addWidget(self.model_part_host)

        # ---- Price & COGS inputs (visible in 'Картриджи' and 'Работы (Принтеры)' ONLY!) ----
        self.price_host = QWidget()
        self.price_host.setObjectName("CatPriceHost")
        self.price_host.setStyleSheet("QWidget#CatPriceHost { background: transparent; }")
        p_lay = QHBoxLayout(self.price_host)
        p_lay.setContentsMargins(0, 0, 0, 0)
        p_lay.setSpacing(8)

        c1 = QVBoxLayout()
        c1.setSpacing(3)
        lp1 = QLabel("Цена (₽):")
        lp1.setStyleSheet("font-size: 8.5pt; font-weight: 600; color: #145A32;")
        self.ed_price = QSpinBox()
        self.ed_price.setRange(0, 500000)
        self.ed_price.setSingleStep(50)
        self.ed_price.setFixedHeight(28)
        c1.addWidget(lp1)
        c1.addWidget(self.ed_price)

        c2 = QVBoxLayout()
        c2.setSpacing(3)
        lp2 = QLabel("Себестоим. (₽):")
        lp2.setStyleSheet("font-size: 8.5pt; font-weight: 600; color: #7D6608;")
        self.ed_cogs = QSpinBox()
        self.ed_cogs.setRange(0, 500000)
        self.ed_cogs.setSingleStep(50)
        self.ed_cogs.setFixedHeight(28)
        c2.addWidget(lp2)
        c2.addWidget(self.ed_cogs)

        p_lay.addLayout(c1, 1)
        p_lay.addLayout(c2, 1)
        r_lay.addWidget(self.price_host)

        # ---- Typography service fields: Category + Unit + Price (NO COGS!) ----
        self.typo_fields_host = QWidget()
        self.typo_fields_host.setObjectName("CatTypoFieldsHost")
        self.typo_fields_host.setStyleSheet("QWidget#CatTypoFieldsHost { background: transparent; }")
        tf_lay = QVBoxLayout(self.typo_fields_host)
        tf_lay.setContentsMargins(0, 0, 0, 0)
        tf_lay.setSpacing(6)

        lbl_tcat = QLabel("Категория:")
        lbl_tcat.setStyleSheet("font-size: 8.5pt; font-weight: 600; color: #34495E;")
        self.ed_typo_cat = QComboBox()
        self.ed_typo_cat.setEditable(True)
        self.ed_typo_cat.setFixedHeight(28)
        tf_lay.addWidget(lbl_tcat)
        tf_lay.addWidget(self.ed_typo_cat)

        tu_row = QHBoxLayout()
        tu_row.setSpacing(8)

        uc1 = QVBoxLayout()
        uc1.setSpacing(3)
        lbl_tu = QLabel("Ед. изм.:")
        lbl_tu.setStyleSheet("font-size: 8.5pt; font-weight: 600; color: #34495E;")
        self.ed_typo_unit = QComboBox()
        self.ed_typo_unit.setEditable(True)
        self.ed_typo_unit.setFixedHeight(28)
        self.ed_typo_unit.addItems(["шт", "стр", "лист", "экз", "компл", "м²", "усл"])
        uc1.addWidget(lbl_tu)
        uc1.addWidget(self.ed_typo_unit)

        uc2 = QVBoxLayout()
        uc2.setSpacing(3)
        lbl_tp = QLabel("Цена (₽):")
        lbl_tp.setStyleSheet("font-size: 8.5pt; font-weight: 600; color: #145A32;")
        self.ed_typo_price = QSpinBox()
        self.ed_typo_price.setRange(0, 500000)
        self.ed_typo_price.setSingleStep(10)
        self.ed_typo_price.setFixedHeight(28)
        uc2.addWidget(lbl_tp)
        uc2.addWidget(self.ed_typo_price)

        tu_row.addLayout(uc1, 1)
        tu_row.addLayout(uc2, 1)
        tf_lay.addLayout(tu_row)
        self.typo_fields_host.setVisible(False)
        r_lay.addWidget(self.typo_fields_host)

        # Summary of configured prices for the currently selected cartridge model
        self.model_prices_summary = QLabel("")
        self.model_prices_summary.setWordWrap(True)
        self.model_prices_summary.setStyleSheet(
            "font-size: 8.2pt; color: #566573; background: #FFFFFF; "
            "border: 1px solid #E5E8E8; border-radius: 5px; padding: 5px 7px;"
        )
        self.model_prices_summary.setVisible(False)
        r_lay.addWidget(self.model_prices_summary)

        act_row = QHBoxLayout()
        act_row.setSpacing(6)
        self.btn_add = QPushButton("+ Добавить")
        self.btn_add.setObjectName("PrimaryBtn")
        self.btn_add.setFixedHeight(32)
        self.btn_add.clicked.connect(self._add_item)

        self.btn_save = QPushButton("Сохранить")
        self.btn_save.setFixedHeight(32)
        self.btn_save.clicked.connect(self._save_selected_item)

        act_row.addWidget(self.btn_add, 1)
        act_row.addWidget(self.btn_save, 1)
        r_lay.addLayout(act_row)

        r_lay.addStretch(1)
        root.addWidget(right_card)

        self._style_section_buttons()

    def _style_section_buttons(self) -> None:
        for key, btn in self._sec_buttons.items():
            is_act = key == self._active_section
            btn.setChecked(is_act)
            if is_act:
                btn.setStyleSheet(
                    "QPushButton { background-color: #EAFAF1; border: 1.5px solid #198744; "
                    "border-radius: 7px; color: #145A32; text-align: left; }"
                )
                self._sec_badges[key].setStyleSheet(
                    "background: #198744; color: #FFFFFF; border-radius: 10px; "
                    "font-size: 8.2pt; font-weight: 700; padding: 0px 6px;"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background-color: #FFFFFF; border: 1px solid #E5E8E8; "
                    "border-radius: 7px; color: #2C3E50; text-align: left; }"
                    "QPushButton:hover { background-color: #F4F8F6; border-color: #BDC3C7; }"
                )
                self._sec_badges[key].setStyleSheet(
                    "background: #EAECEE; color: #566573; border-radius: 10px; "
                    "font-size: 8.2pt; font-weight: 700; padding: 0px 6px;"
                )

    def _select_section(self, key: str) -> None:
        self._active_section = key
        self._show_all_rows = False
        self._style_section_buttons()
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self._configure_right_pane_for_section()
        self._populate_table()

    def _on_search_changed(self, _text: str) -> None:
        self._show_all_rows = False
        self._populate_table()

    def _expand_all_rows(self) -> None:
        self._show_all_rows = True
        self._populate_table()

    def _populate_model_parts_combo(self, is_inkjet: bool) -> None:
        cur = self.ed_model_part_combo.currentText()
        items = ["Заправка"]
        if is_inkjet:
            items.extend(list(self.config.get("inkjet_parts") or ["Промывка", "Прокачка", "Чип"]))
        else:
            items.append("Чип")
            for p in list(self.config.get("repair_parts") or []):
                if p not in items:
                    items.append(p)
        self.ed_model_part_combo.blockSignals(True)
        self.ed_model_part_combo.clear()
        self.ed_model_part_combo.addItems(items)
        idx = self.ed_model_part_combo.findText(cur)
        self.ed_model_part_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.ed_model_part_combo.blockSignals(False)

    def _on_type_combo_changed(self, _idx: int) -> None:
        if self._active_section == "models":
            self._populate_model_parts_combo(bool(self.ed_type_combo.currentData()))
            self._load_selected_model_part_price()

    def _load_selected_model_part_price(self, *_args) -> None:
        if self._active_section != "models":
            return
        model_nm = self.ed_name.text().strip()
        part_nm = self.ed_model_part_combo.currentText().strip()
        pmap = self.config.get_model_part_prices(model_nm) if model_nm else {}
        vals = pmap.get(part_nm) or {"price": 0, "cogs": 0}
        self.ed_price.setValue(int(vals.get("price") or 0))
        self.ed_cogs.setValue(int(vals.get("cogs") or 0))
        self._refresh_model_prices_summary(pmap)

    def _refresh_model_prices_summary(self, pmap: Dict[str, Dict[str, int]]) -> None:
        if self._active_section != "models":
            self.model_prices_summary.setVisible(False)
            return
        if not pmap:
            self.model_prices_summary.setText("Цены расходников для этой модели пока не заданы.")
            self.model_prices_summary.setVisible(True)
            return
        lines = []
        for nm, vals in pmap.items():
            p = int(vals.get("price") or 0)
            c = int(vals.get("cogs") or 0)
            lines.append(f"<b>{nm}:</b> {p} ₽ (себ. {c} ₽)")
        self.model_prices_summary.setText("<br>".join(lines[:6]) + ("<br>…" if len(lines) > 6 else ""))
        self.model_prices_summary.setVisible(True)

    def _populate_typo_categories(self) -> None:
        cur = self.ed_typo_cat.currentText().strip()
        cats = list(self.cache_db.get_typo_service_categories())
        for fallback in ("Печать документов", "Копирование", "Визитки", "Ламинация", "Переплёт", "Прочее"):
            if fallback not in cats:
                cats.append(fallback)
        self.ed_typo_cat.blockSignals(True)
        self.ed_typo_cat.clear()
        self.ed_typo_cat.addItems(cats)
        if cur:
            self.ed_typo_cat.setCurrentText(cur)
        self.ed_typo_cat.blockSignals(False)

    def _queue_typo_services_sync(self) -> None:
        main_tbl = self.config.get_main_table()
        if main_tbl:
            self.cache_db.replace_pending_typo_services_sync(main_tbl["spreadsheet_id"], main_tbl["name"])
        self.typo_services_changed.emit()

    def _configure_right_pane_for_section(self) -> None:
        sec = self._active_section
        title_map = dict(self.SECTIONS)
        self.sec_title_lbl.setText(title_map.get(sec, "Справочник"))
        self.ed_header_lbl.setText(f"ДЕЙСТВИЯ: {title_map.get(sec, '').upper()}")

        self.ed_name.clear()
        self.ed_price.setValue(0)
        self.ed_cogs.setValue(0)
        self.ed_typo_price.setValue(0)
        self.ed_typo_price.setValue(0)
        self.model_prices_summary.setVisible(False)
        self.typo_fields_host.setVisible(False)

        if sec == "orgs":
            self.lbl_type.setVisible(False)
            self.ed_type_combo.setVisible(False)
            self.model_part_host.setVisible(False)
            self.price_host.setVisible(False)
            self.btn_ctx_bulk.setVisible(True)
            self.btn_ctx_bulk.setText("Объединить дубли...")
            self.ed_name.setPlaceholderText("Название организации / клиента...")
        elif sec == "models":
            self.lbl_type.setVisible(True)
            self.lbl_type.setText("Тип картриджа:")
            self.ed_type_combo.setVisible(True)
            self.ed_type_combo.blockSignals(True)
            self.ed_type_combo.clear()
            self.ed_type_combo.addItem("Лазерный (с №)", False)
            self.ed_type_combo.addItem("Струйный (без №)", True)
            self.ed_type_combo.blockSignals(False)
            self._populate_model_parts_combo(False)
            self.model_part_host.setVisible(True)
            self.price_host.setVisible(True)
            self.btn_ctx_bulk.setVisible(True)
            self.btn_ctx_bulk.setText("Переключить Лазер ↔ Стр.")
            self.ed_name.setPlaceholderText("Например: HP 85A или PG-445...")
        elif sec == "parts":
            # ONLY Name + Category (Laser / Inkjet), NO Price/COGS!
            self.lbl_type.setVisible(True)
            self.lbl_type.setText("Принадлежность:")
            self.ed_type_combo.setVisible(True)
            self.ed_type_combo.blockSignals(True)
            self.ed_type_combo.clear()
            self.ed_type_combo.addItem("Лазерный", "repair_parts")
            self.ed_type_combo.addItem("Струйный", "inkjet_parts")
            self.ed_type_combo.blockSignals(False)
            self.model_part_host.setVisible(False)
            self.price_host.setVisible(False)
            self.btn_ctx_bulk.setVisible(False)
            self.ed_name.setPlaceholderText("Например: Барабан, Ракель...")
        elif sec == "printer_works":
            self.lbl_type.setVisible(False)
            self.ed_type_combo.setVisible(False)
            self.model_part_host.setVisible(False)
            self.price_host.setVisible(True)
            self.btn_ctx_bulk.setVisible(False)
            self.ed_name.setPlaceholderText("Например: ТО, Замена печки...")
        elif sec == "typo_services":
            self.lbl_type.setVisible(False)
            self.ed_type_combo.setVisible(False)
            self.model_part_host.setVisible(False)
            self.price_host.setVisible(False)
            self.typo_fields_host.setVisible(True)
            self.btn_ctx_bulk.setVisible(False)
            self._populate_typo_categories()
            self.ed_typo_unit.setCurrentText("шт")
            self.ed_name.setPlaceholderText("Например: Ч/Б печать А4, Ламинация А4...")
        else:
            self.lbl_type.setVisible(False)
            self.ed_type_combo.setVisible(False)
            self.model_part_host.setVisible(False)
            self.price_host.setVisible(False)
            self.btn_ctx_bulk.setVisible(False)
            self.ed_name.setPlaceholderText("Название тонера...")

    def refresh_all(self) -> None:
        self._initialized_data = True
        self._update_section_badges()
        self._configure_right_pane_for_section()
        self._populate_table()

    def _update_section_badges(self) -> None:
        try:
            self.cache_db.ensure_default_typo_services_seeded()
        except Exception:
            pass
        counts = {
            "models": len(self.cache_db.get_all_models(by_frequency=False)),
            "parts": len(self.config.get("repair_parts") or []) + len(self.config.get("inkjet_parts") or []),
            "toners": len(self.config.get("toners") or []),
            "printer_works": len(self.config.get("printer_works") or []),
            "part_brands": len(self.config.get("part_brands") or []),
            "typo_services": self.cache_db.count_typo_services(),
            "orgs": len(self.cache_db.get_all_orgs(by_frequency=False)),
        }
        for k, v in counts.items():
            if k in self._sec_badges:
                self._sec_badges[k].setText(f"{v:,}".replace(",", " "))

    def _format_model_price_col(self, model_name: str) -> str:
        pmap = self.config.get_model_part_prices(model_name)
        if not pmap:
            return "—"
        if "Заправка" in pmap:
            z = pmap["Заправка"]
            base = f"{z['price']} / {z['cogs']} ₽"
            extra = len(pmap) - 1
            return f"{base} (+{extra})" if extra > 0 else base
        return f"Задано: {len(pmap)}"

    def _populate_table(self) -> None:
        sec = self._active_section
        q = self.search_edit.text().strip().lower()
        rows: List[Dict[str, Any]] = []

        if sec == "orgs":
            all_orgs = self.cache_db.get_all_orgs_with_counts(by_frequency=True)
            total_cnt = len(all_orgs)
            for org, cnt in all_orgs:
                if not q or q in org.lower():
                    rows.append({"name": org, "col2": str(cnt)})
            headers = ["Клиент / организация", "Записей"]
        elif sec == "models":
            all_m = self.cache_db.get_all_models_with_counts(by_frequency=True)
            total_cnt = len(all_m)
            for mod, is_ink, cnt in all_m:
                if not q or q in mod.lower():
                    rows.append({
                        "name": mod,
                        "is_inkjet": bool(is_ink),
                        "col2": "Струйный" if is_ink else "Лазерный",
                        "col3": self._format_model_price_col(mod),
                        "col4": str(cnt),
                    })
            headers = ["Модель картриджа", "Тип", "Цена / Себест.", "Записей"]
        elif sec == "parts":
            r_parts = list(self.config.get("repair_parts") or [])
            i_parts = list(self.config.get("inkjet_parts") or [])
            total_cnt = len(r_parts) + len(i_parts)
            for nm in r_parts:
                if not q or q in nm.lower():
                    rows.append({"name": nm, "list_key": "repair_parts", "col2": "Лазерный"})
            for nm in i_parts:
                if not q or q in nm.lower():
                    rows.append({"name": nm, "list_key": "inkjet_parts", "col2": "Струйный"})
            headers = ["Расходник / деталь", "Тип"]
        elif sec == "printer_works":
            works = list(self.config.get("printer_works") or [])
            total_cnt = len(works)
            for nm in works:
                if not q or q in nm.lower():
                    pr = self.config.get_item_pricing("printer_work_prices", nm)
                    rows.append({"name": nm, "price": pr["price"], "cogs": pr["cogs"]})
            headers = ["Работа (Принтеры)", "Цена (₽)", "Себест. (₽)"]
        elif sec == "typo_services":
            try:
                self.cache_db.ensure_default_typo_services_seeded()
            except Exception:
                pass
            all_svcs = self.cache_db.get_typo_services()
            total_cnt = len(all_svcs)
            for sv in all_svcs:
                nm = str(sv.get("name") or "")
                cat = str(sv.get("category") or "")
                if not q or q in nm.lower() or q in cat.lower():
                    rows.append({
                        "id": int(sv.get("id") or 0),
                        "name": nm,
                        "category": cat,
                        "unit": str(sv.get("unit") or "шт"),
                        "price": int(sv.get("price") or 0),
                    })
            headers = ["Услуга / работа", "Категория", "Ед.", "Цена (₽)"]
        else:
            toners = list(self.config.get("toners") or [])
            total_cnt = len(toners)
            for nm in toners:
                if not q or q in nm.lower():
                    rows.append({"name": nm})
            headers = ["Название тонера"]

        matched_cnt = len(rows)
        truncated = (not q) and (not self._show_all_rows) and (matched_cnt > self.DEFAULT_DISPLAY_LIMIT)
        visible_rows = rows[: self.DEFAULT_DISPLAY_LIMIT] if truncated else rows

        self._current_rows = visible_rows
        self.table.setUpdatesEnabled(False)
        self.table.blockSignals(True)
        self.table.clear()
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setRowCount(len(visible_rows))

        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in range(1, len(headers)):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)

        for r_i, item in enumerate(visible_rows):
            self.table.setItem(r_i, 0, QTableWidgetItem(item["name"]))
            if sec == "orgs":
                it1 = QTableWidgetItem(item["col2"])
                it1.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                self.table.setItem(r_i, 1, it1)
            elif sec == "models":
                self.table.setItem(r_i, 1, QTableWidgetItem(item["col2"]))
                it2 = QTableWidgetItem(item["col3"])
                it2.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                it3 = QTableWidgetItem(item["col4"])
                it3.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                self.table.setItem(r_i, 2, it2)
                self.table.setItem(r_i, 3, it3)
            elif sec == "parts":
                self.table.setItem(r_i, 1, QTableWidgetItem(item["col2"]))
            elif sec == "printer_works":
                it1 = QTableWidgetItem(str(item["price"]) if item["price"] > 0 else "—")
                it2 = QTableWidgetItem(str(item["cogs"]) if item["cogs"] > 0 else "—")
                it1.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                it2.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                self.table.setItem(r_i, 1, it1)
                self.table.setItem(r_i, 2, it2)
            elif sec == "typo_services":
                self.table.setItem(r_i, 1, QTableWidgetItem(item["category"]))
                it2 = QTableWidgetItem(item["unit"])
                it2.setTextAlignment(int(Qt.AlignmentFlag.AlignCenter))
                it3 = QTableWidgetItem(str(item["price"]) if item["price"] > 0 else "—")
                it3.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                self.table.setItem(r_i, 2, it2)
                self.table.setItem(r_i, 3, it3)

        self.table.blockSignals(False)
        self.table.setUpdatesEnabled(True)

        if truncated:
            self.count_lbl.setText(f"Топ {len(visible_rows)} из {total_cnt:,}".replace(",", " "))
            self.btn_show_all.setVisible(True)
        else:
            self.count_lbl.setText(f"{matched_cnt:,} / {total_cnt:,}".replace(",", " "))
            self.btn_show_all.setVisible(False)
        self._on_selection_changed()

    def _selected_row_dicts(self) -> List[Dict[str, Any]]:
        sel = self.table.selectionModel()
        if not sel:
            return []
        idxs = sorted({i.row() for i in sel.selectedRows()})
        return [self._current_rows[i] for i in idxs if 0 <= i < len(self._current_rows)]

    def _on_selection_changed(self) -> None:
        sel = self._selected_row_dicts()
        cnt = len(sel)

        if cnt > 0:
            self.sel_pill_lbl.setText(f"Выбрано: {cnt}")
            self.sel_pill_lbl.setVisible(True)
            self.btn_del_sel.setEnabled(True)
            self.btn_del_sel.setText(f"Удалить выбранные ({cnt})")
            self.ed_sel_info.setText(f"Выбрано записей: {cnt}")
        else:
            self.sel_pill_lbl.setVisible(False)
            self.btn_del_sel.setEnabled(False)
            self.btn_del_sel.setText("Удалить выбранные")
            self.ed_sel_info.setText("Выберите строку или несколько (Ctrl / Shift)")

        sec = self._active_section
        if sec == "orgs":
            self.btn_ctx_bulk.setEnabled(cnt >= 2)
        elif sec == "models":
            self.btn_ctx_bulk.setEnabled(cnt >= 1)

        self.btn_save.setEnabled(cnt == 1)

        if cnt == 1:
            row = sel[0]
            self.ed_name.setText(row["name"])
            if sec == "models":
                is_ink = bool(row.get("is_inkjet"))
                self.ed_type_combo.blockSignals(True)
                self.ed_type_combo.setCurrentIndex(1 if is_ink else 0)
                self.ed_type_combo.blockSignals(False)
                self._populate_model_parts_combo(is_ink)
                self._load_selected_model_part_price()
            elif sec == "parts":
                idx = self.ed_type_combo.findData(row.get("list_key", "repair_parts"))
                if idx >= 0:
                    self.ed_type_combo.setCurrentIndex(idx)
            elif sec == "printer_works":
                self.ed_price.setValue(int(row.get("price") or 0))
                self.ed_cogs.setValue(int(row.get("cogs") or 0))
            elif sec == "typo_services":
                self.ed_typo_cat.setCurrentText(str(row.get("category") or "Печать документов"))
                self.ed_typo_unit.setCurrentText(str(row.get("unit") or "шт"))
                self.ed_typo_price.setValue(int(row.get("price") or 0))
        elif sec == "models":
            self.model_prices_summary.setVisible(False)

    def _add_item(self) -> None:
        sec = self._active_section
        name = self.ed_name.text().strip()
        if not name:
            QMessageBox.warning(self, "Проверка", "Введите название в поле справа.")
            self.ed_name.setFocus()
            return

        if sec == "orgs":
            self.cache_db.upsert_org(name)
        elif sec == "models":
            self.cache_db.upsert_model(name, bool(self.ed_type_combo.currentData()))
            part_nm = self.ed_model_part_combo.currentText().strip()
            if part_nm and (self.ed_price.value() > 0 or self.ed_cogs.value() > 0):
                self.config.set_model_part_price(name, part_nm, self.ed_price.value(), self.ed_cogs.value())
        elif sec == "parts":
            lk = str(self.ed_type_combo.currentData() or "repair_parts")
            self.config.add_unique_list_item(lk, name)
            self.toners_changed.emit()
        elif sec == "printer_works":
            self.config.add_unique_list_item("printer_works", name)
            self.config.set_item_pricing("printer_work_prices", name, self.ed_price.value(), self.ed_cogs.value())
            self.toners_changed.emit()
        elif sec == "typo_services":
            cat = self.ed_typo_cat.currentText().strip() or "Печать документов"
            unit = self.ed_typo_unit.currentText().strip() or "шт"
            self.cache_db.upsert_typo_service({
                "category": cat,
                "name": name,
                "unit": unit,
                "price": int(self.ed_typo_price.value()),
            })
            self._populate_typo_categories()
            self._queue_typo_services_sync()
        else:
            self.config.add_unique_list_item("toners", name)
            self.toners_changed.emit()

        self.ed_name.clear()
        self.ed_price.setValue(0)
        self.ed_cogs.setValue(0)
        self._update_section_badges()
        self._populate_table()
        self.catalog_changed.emit()

    def _save_selected_item(self) -> None:
        sel = self._selected_row_dicts()
        if len(sel) != 1:
            return
        old_row = sel[0]
        old_name = old_row["name"]
        new_name = self.ed_name.text().strip()
        if not new_name:
            QMessageBox.warning(self, "Проверка", "Название не может быть пустым.")
            return

        sec = self._active_section
        if sec == "orgs":
            self.cache_db.rename_org(old_name, new_name)
        elif sec == "models":
            self.cache_db.rename_model(old_name, new_name, bool(self.ed_type_combo.currentData()))
            if old_name != new_name:
                self.config.rename_model_part_prices(old_name, new_name, autosave=False)
            part_nm = self.ed_model_part_combo.currentText().strip()
            if part_nm:
                self.config.set_model_part_price(new_name, part_nm, self.ed_price.value(), self.ed_cogs.value())
        elif sec == "parts":
            old_lk = old_row.get("list_key", "repair_parts")
            new_lk = str(self.ed_type_combo.currentData() or old_lk)
            if old_lk == new_lk:
                self.config.rename_list_item(old_lk, old_name, new_name)
            else:
                self.config.delete_list_item(old_lk, old_name)
                self.config.add_unique_list_item(new_lk, new_name)
            self.toners_changed.emit()
        elif sec == "printer_works":
            self.config.rename_list_item("printer_works", old_name, new_name)
            if old_name != new_name:
                self.config.delete_item_pricing("printer_work_prices", old_name, autosave=False)
            self.config.set_item_pricing("printer_work_prices", new_name, self.ed_price.value(), self.ed_cogs.value())
            self.toners_changed.emit()
        elif sec == "typo_services":
            cat = self.ed_typo_cat.currentText().strip() or "Печать документов"
            unit = self.ed_typo_unit.currentText().strip() or "шт"
            self.cache_db.upsert_typo_service({
                "id": int(old_row.get("id") or 0),
                "category": cat,
                "name": new_name,
                "unit": unit,
                "price": int(self.ed_typo_price.value()),
            })
            self._populate_typo_categories()
            self._queue_typo_services_sync()
        else:
            self.config.rename_list_item("toners", old_name, new_name)
            self.toners_changed.emit()

        self._update_section_badges()
        self._populate_table()
        # Re-select saved model so user can immediately enter price for the next consumable!
        if sec == "models":
            for r_i, r_obj in enumerate(self._current_rows):
                if r_obj["name"].lower() == new_name.lower():
                    self.table.selectRow(r_i)
                    break
        self.catalog_changed.emit()

    def _delete_selected(self) -> None:
        sel = self._selected_row_dicts()
        if not sel:
            return
        cnt = len(sel)
        msg = (
            f"Удалить «{sel[0]['name']}» из справочника?"
            if cnt == 1
            else f"Удалить выбранные записи ({cnt} шт.) из справочника?"
        )
        if QMessageBox.question(
            self,
            "Удаление из справочника",
            msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return

        sec = self._active_section
        if sec == "orgs":
            self.cache_db.delete_orgs_batch([r["name"] for r in sel])
        elif sec == "models":
            self.cache_db.delete_models_batch([r["name"] for r in sel])
            for r in sel:
                self.config.delete_model_part_prices(r["name"], autosave=False)
            self.config.save()
        elif sec == "parts":
            for r in sel:
                self.config.delete_list_item(r.get("list_key", "repair_parts"), r["name"])
            self.toners_changed.emit()
        elif sec == "printer_works":
            for r in sel:
                self.config.delete_list_item("printer_works", r["name"])
                self.config.delete_item_pricing("printer_work_prices", r["name"])
            self.toners_changed.emit()
        elif sec == "typo_services":
            for r in sel:
                self.cache_db.delete_typo_service(int(r.get("id") or 0))
            self._populate_typo_categories()
            self._queue_typo_services_sync()
        else:
            for r in sel:
                self.config.delete_list_item("toners", r["name"])
            self.toners_changed.emit()

        self.ed_name.clear()
        self._update_section_badges()
        self._populate_table()
        self.catalog_changed.emit()

    def _run_ctx_bulk_action(self) -> None:
        sel = self._selected_row_dicts()
        if not sel:
            return
        sec = self._active_section
        if sec == "orgs" and len(sel) >= 2:
            names = [r["name"] for r in sel]
            target, ok = QInputDialog.getItem(
                self,
                "Объединить дубли клиентов",
                f"Выбрано {len(names)} записей. Какое название оставить основным?",
                names,
                0,
                True,
            )
            if ok and target.strip():
                self.cache_db.merge_orgs_into(target.strip(), names)
                self._update_section_badges()
                self._populate_table()
                self.catalog_changed.emit()
        elif sec == "models":
            for r in sel:
                self.cache_db.upsert_model(r["name"], not bool(r.get("is_inkjet")))
            self._populate_table()
            self.catalog_changed.emit()
