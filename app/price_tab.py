import json
from typing import Any, Dict, List, Optional, Set, Tuple

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import CacheDB
from app.config import AppConfig
from app.price_data import (
    CONSTRUCT_REPAIR_PRESETS,
    CONSTRUCT_TYPES_INKJET,
    CONSTRUCT_TYPES_LASER,
    DEFAULT_BRANDS_BY_CATEGORY,
    PRICE_CATEGORIES,
    REPAIR_FIELDS,
    parse_repairs_json,
)
from app.price_print_dialog import PricePrintDialog
from app.themes import get_brand_palette
from app.widgets import FlowLayout, LiveSearchBox, UnifiedSelectBox, make_chevron_icon


def _fmt_price(val: int) -> str:
    if not val or val <= 0:
        return "—"
    return f"{int(val):,} ₽".replace(",", " ")


def _item_key(item: Dict[str, Any]) -> Tuple[str, str, str]:
    return (
        str(item.get("category") or "laser_mono").strip(),
        str(item.get("brand") or "").strip(),
        str(item.get("cartridge") or "").strip(),
    )


class PriceItemEditDialog(QDialog):
    """
    Modal editor for adding/editing a cartridge price card.
    Uses UnifiedSelectBox & LiveSearchBox so every dropdown and spinbox matches X-Service's unified style.
    """

    def __init__(
        self,
        item: Optional[Dict[str, Any]],
        existing_brands: List[str],
        default_category: str = "laser_mono",
        default_brand: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self.orig_item = dict(item) if item else None
        self.setWindowTitle("Редактировать позицию прайса" if item else "Новая модель в прайс")
        self.setMinimumWidth(630)

        root = QVBoxLayout(self)
        root.setSpacing(10)
        root.setContentsMargins(14, 12, 14, 12)

        card = QGroupBox("Основные данные картриджа")
        form = QFormLayout(card)
        form.setSpacing(8)
        form.setContentsMargins(12, 12, 12, 12)

        self.cat_combo = UnifiedSelectBox(min_width=220)
        for code, lbl in PRICE_CATEGORIES:
            self.cat_combo.addItem(lbl, code)
        init_cat = str((item or {}).get("category") or default_category or "laser_mono")
        idx_c = self.cat_combo.findData(init_cat)
        self.cat_combo.setCurrentIndex(idx_c if idx_c >= 0 else 0)

        brands_pool = list(existing_brands)
        for b in DEFAULT_BRANDS_BY_CATEGORY.get(init_cat, []):
            if b not in brands_pool:
                brands_pool.append(b)
        self.brand_edit = LiveSearchBox(placeholder="Например: HP, Canon, Pantum...")
        self.brand_edit.set_items(brands_pool, keep_text=False)
        self.brand_edit.setText(
            str((item or {}).get("brand") or default_brand or (brands_pool[0] if brands_pool else "HP"))
        )

        self.cart_edit = QLineEdit(str((item or {}).get("cartridge") or ""))
        self.cart_edit.setFixedHeight(28)
        self.cart_edit.setPlaceholderText("Например: CE285A (85A) или Kyocera TK-1200")

        self.printers_edit = QLineEdit(str((item or {}).get("printers") or ""))
        self.printers_edit.setFixedHeight(28)
        self.printers_edit.setPlaceholderText("Совместимые принтеры и МФУ через / или запятую")

        ct_row = QHBoxLayout()
        ct_row.setContentsMargins(0, 0, 0, 0)
        ct_row.setSpacing(8)
        self.construct_edit = LiveSearchBox(placeholder="Всё-в-одном, Тонер-картридж, Туба...")
        self.btn_apply_preset = QPushButton("Подобрать узлы по типу")
        self.btn_apply_preset.setFixedHeight(28)
        self.btn_apply_preset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_apply_preset.setToolTip(
            "Автоматически включить/выключить детали ремонта под выбранную конструкцию (например, Туба = только чип)"
        )
        self.btn_apply_preset.clicked.connect(self._apply_construct_preset)
        ct_row.addWidget(self.construct_edit, 1)
        ct_row.addWidget(self.btn_apply_preset)

        num_row = QHBoxLayout()
        num_row.setContentsMargins(0, 0, 0, 0)
        num_row.setSpacing(8)
        self.yield_spin = QSpinBox()
        self.yield_spin.setRange(0, 200000)
        self.yield_spin.setSingleStep(100)
        self.yield_spin.setSuffix(" стр.")
        self.yield_spin.setFixedSize(130, 28)
        self.yield_spin.setValue(int((item or {}).get("yield_pages") or 1600))

        self.vol_lbl = QLabel("Объём:")
        self.vol_edit = QLineEdit(str((item or {}).get("volume_ml") or ""))
        self.vol_edit.setFixedSize(105, 28)
        self.vol_edit.setPlaceholderText("8–15 мл")

        self.chk_ours = QCheckBox("★ Частая модель (наша база)")
        self.chk_ours.setChecked(bool((item or {}).get("is_ours")))

        num_row.addWidget(self.yield_spin)
        num_row.addWidget(self.vol_lbl)
        num_row.addWidget(self.vol_edit)
        num_row.addSpacing(6)
        num_row.addWidget(self.chk_ours)
        num_row.addStretch()

        price_row = QHBoxLayout()
        price_row.setContentsMargins(0, 0, 0, 0)
        price_row.setSpacing(8)
        self.refill_spin = QSpinBox()
        self.refill_spin.setRange(0, 100000)
        self.refill_spin.setSingleStep(50)
        self.refill_spin.setSuffix(" ₽")
        self.refill_spin.setFixedSize(130, 28)
        self.refill_spin.setValue(int((item or {}).get("refill_price") or 500))

        self.orig_lbl = QLabel("Оригинал:")
        self.refill_orig_spin = QSpinBox()
        self.refill_orig_spin.setRange(0, 100000)
        self.refill_orig_spin.setSingleStep(50)
        self.refill_orig_spin.setSuffix(" ₽")
        self.refill_orig_spin.setFixedSize(130, 28)
        self.refill_orig_spin.setValue(int((item or {}).get("refill_orig_price") or 0))

        price_row.addWidget(self.refill_spin)
        price_row.addSpacing(6)
        price_row.addWidget(self.orig_lbl)
        price_row.addWidget(self.refill_orig_spin)
        price_row.addStretch()

        self.note_edit = QLineEdit(str((item or {}).get("note") or ""))
        self.note_edit.setFixedHeight(28)
        self.note_edit.setPlaceholderText("Аналоги, особенности чипа или заправки (необязательно)")

        form.addRow("Категория:", self.cat_combo)
        form.addRow("Производитель:", self.brand_edit)
        form.addRow("Картридж:", self.cart_edit)
        form.addRow("Модели аппаратов:", self.printers_edit)
        form.addRow("Конструкция:", ct_row)
        form.addRow("Ресурс:", num_row)
        form.addRow("Цена заправки:", price_row)
        form.addRow("Примечание:", self.note_edit)
        root.addWidget(card)

        self.repairs_box = QGroupBox("Ремонтные работы (отметьте, что ремонтируется в этой модели)")
        r_grid = QGridLayout(self.repairs_box)
        r_grid.setContentsMargins(12, 12, 12, 12)
        r_grid.setHorizontalSpacing(14)
        r_grid.setVerticalSpacing(8)
        r_grid.setColumnStretch(0, 1)
        r_grid.setColumnStretch(2, 1)

        existing_repairs = parse_repairs_json((item or {}).get("repairs_json") or (item or {}).get("repairs"))
        self._repair_controls: Dict[str, tuple] = {}

        for idx, (rkey, rshort, rlong) in enumerate(REPAIR_FIELDS):
            col_block = (idx % 2) * 2
            row_i = idx // 2
            ent = existing_repairs.get(rkey) or {}
            cb = QCheckBox(rshort)
            cb.setToolTip(rlong)
            cb.setChecked(bool(ent.get("enabled", False)))

            sp = QSpinBox()
            sp.setRange(0, 100000)
            sp.setSingleStep(50)
            sp.setSuffix(" ₽")
            sp.setFixedSize(120, 28)
            sp.setValue(int(ent.get("price") or 0))
            sp.setEnabled(cb.isChecked())
            cb.toggled.connect(sp.setEnabled)

            self._repair_controls[rkey] = (cb, sp, int(ent.get("cogs") or 0))
            r_grid.addWidget(cb, row_i, col_block)
            r_grid.addWidget(sp, row_i, col_block + 1)

        root.addWidget(self.repairs_box)

        self.inkjet_notice = QLabel(
            "Для категории «Струйные» механический ремонт скрыт — задаётся только стоимость заправки "
            "(совместимые и оригинальные чернила)."
        )
        self.inkjet_notice.setWordWrap(True)
        self.inkjet_notice.setStyleSheet(
            "QLabel { background: #EBF5FB; color: #1B4F72; border: 1px solid #AED6F1; border-radius: 6px; padding: 8px 10px; }"
        )
        root.addWidget(self.inkjet_notice)

        # ---- Bottom Action Bar ----
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addStretch()

        btn_cancel = QPushButton("Отмена")
        btn_cancel.setFixedHeight(28)
        btn_cancel.setMinimumWidth(90)
        btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cancel.clicked.connect(self.reject)

        btn_save = QPushButton("Сохранить")
        btn_save.setObjectName("PrimaryBtn")
        btn_save.setFixedHeight(28)
        btn_save.setMinimumWidth(110)
        btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_save.clicked.connect(self._validate)

        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_save)
        root.addLayout(btn_row)

        self.cat_combo.currentIndexChanged.connect(self._on_category_changed)
        self._on_category_changed()
        if item and item.get("construct_type"):
            self.construct_edit.setText(str(item["construct_type"]))
        else:
            is_ink = init_cat == "inkjet"
            self.construct_edit.setText(CONSTRUCT_TYPES_INKJET[0] if is_ink else CONSTRUCT_TYPES_LASER[0])

        self.adjustSize()
        self.resize(max(640, self.sizeHint().width() + 12), self.sizeHint().height() + 6)

    def _on_category_changed(self) -> None:
        cat = str(self.cat_combo.currentData() or "laser_mono")
        is_ink = cat == "inkjet"
        self.repairs_box.setVisible(not is_ink)
        self.inkjet_notice.setVisible(is_ink)
        self.btn_apply_preset.setVisible(not is_ink)
        self.vol_lbl.setVisible(is_ink)
        self.vol_edit.setVisible(is_ink)
        self.orig_lbl.setVisible(is_ink)
        self.refill_orig_spin.setVisible(is_ink)

        cur_ct = self.construct_edit.text().strip()
        self.construct_edit.set_items(CONSTRUCT_TYPES_INKJET if is_ink else CONSTRUCT_TYPES_LASER, keep_text=True)
        if cur_ct:
            self.construct_edit.setText(cur_ct)

    def _apply_construct_preset(self) -> None:
        ct = self.construct_edit.text().strip()
        active_keys = set(CONSTRUCT_REPAIR_PRESETS.get(ct, CONSTRUCT_REPAIR_PRESETS["Всё-в-одном"]))
        default_prices = {
            "drum": 450,
            "blade": 250,
            "pcr": 350,
            "doctor": 300,
            "mag_roller": 400,
            "chip": 300,
            "full": 0,
        }
        for rkey, (cb, sp, _cogs) in self._repair_controls.items():
            should_on = rkey in active_keys
            cb.setChecked(should_on)
            if should_on and sp.value() == 0:
                sp.setValue(default_prices.get(rkey, 300))

    def _validate(self) -> None:
        if not self.cart_edit.text().strip():
            QMessageBox.warning(self, "Проверка", "Укажите название картриджа.")
            return
        if not self.brand_edit.text().strip():
            QMessageBox.warning(self, "Проверка", "Укажите производителя.")
            return
        self.accept()

    def build_item(self) -> Dict[str, Any]:
        cat = str(self.cat_combo.currentData() or "laser_mono")
        is_ink = cat == "inkjet"
        repairs: Dict[str, Dict[str, Any]] = {}
        if not is_ink:
            for rkey, (cb, sp, old_cogs) in self._repair_controls.items():
                repairs[rkey] = {
                    "enabled": cb.isChecked(),
                    "price": int(sp.value()) if cb.isChecked() else 0,
                    "cogs": old_cogs,
                }

        return {
            "id": int((self.orig_item or {}).get("id") or 0),
            "category": cat,
            "brand": self.brand_edit.text().strip(),
            "cartridge": self.cart_edit.text().strip(),
            "printers": self.printers_edit.text().strip(),
            "construct_type": self.construct_edit.text().strip(),
            "yield_pages": int(self.yield_spin.value()),
            "volume_ml": self.vol_edit.text().strip() if is_ink else "",
            "refill_price": int(self.refill_spin.value()),
            "refill_orig_price": int(self.refill_orig_spin.value()) if is_ink else 0,
            "refill_cogs": int((self.orig_item or {}).get("refill_cogs") or 0),
            "repairs_json": json.dumps(repairs, ensure_ascii=False),
            "is_ours": self.chk_ours.isChecked(),
            "note": self.note_edit.text().strip(),
        }


class PriceAccordionRow(QFrame):
    """
    Single airy row in Variant 1 list styled in its brand's calm pastel palette.
    Clicking smoothly expands a full 4-sided rounded pastel card with repair price badges underneath.
    """

    edit_requested = Signal(dict)
    delete_requested = Signal(dict)

    def __init__(self, item: Dict[str, Any], edit_mode: bool = False, parent=None):
        super().__init__(parent)
        self.item = item
        self._edit_mode = edit_mode
        self._expanded = False
        self._detail_wrap: Optional[QWidget] = None
        self._pal = get_brand_palette(str(item.get("brand") or ""))

        self.setObjectName("PriceRowCard")
        self.setStyleSheet(
            f"""
            QFrame#PriceRowCard {{
                background-color: #FFFFFF;
                border: none;
                border-bottom: 1px solid #DCE5E0;
            }}
            QFrame#PriceRowHeader {{
                background-color: #FFFFFF;
                border: none;
            }}
            QFrame#PriceRowHeader:hover {{
                background-color: {self._pal['row_hover']};
            }}
            QFrame#PriceRowHeader[expanded="true"] {{
                background-color: {self._pal['row_expanded']};
            }}
            """
        )

        self._main_lay = QVBoxLayout(self)
        self._main_lay.setContentsMargins(0, 0, 0, 0)
        self._main_lay.setSpacing(0)

        # ---- Collapsed Summary Row ----
        self.header_btn = QFrame()
        self.header_btn.setObjectName("PriceRowHeader")
        self.header_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header_btn.mousePressEvent = lambda _ev: self.toggle_expanded()

        h_lay = QHBoxLayout(self.header_btn)
        h_lay.setContentsMargins(14, 10, 14, 10)
        h_lay.setSpacing(12)

        # Col 1: Cartridge + Tube/Star badge
        cart_wrap = QWidget()
        cart_wrap.setObjectName("CartWrap")
        cart_wrap.setStyleSheet("QWidget#CartWrap { background: transparent; }")
        cart_wrap.setFixedWidth(270)
        cart_box = QHBoxLayout(cart_wrap)
        cart_box.setContentsMargins(0, 0, 0, 0)
        cart_box.setSpacing(6)

        cart_lbl = QLabel(str(item.get("cartridge") or ""))
        cart_lbl.setStyleSheet(
            "QLabel { font-weight: 700; font-size: 10.5pt; color: #1C2833; background: transparent; border: none; }"
        )
        cart_box.addWidget(cart_lbl)

        ctype = str(item.get("construct_type") or "").strip()
        if item.get("category") != "inkjet" and ctype.lower() in ("туба", "тонер-картридж"):
            tag = QLabel(ctype)
            tag.setStyleSheet(
                f"QLabel {{ background-color: {self._pal['pill_bg']}; color: {self._pal['pill_text']}; "
                f"border: 1px solid {self._pal['pill_border']}; border-radius: 4px; "
                f"padding: 1px 6px; font-size: 8pt; font-weight: 600; }}"
            )
            cart_box.addWidget(tag)

        if item.get("is_ours"):
            star_tag = QLabel("★")
            star_tag.setToolTip("Популярная модель из вашей базы")
            star_tag.setStyleSheet(
                "QLabel { color: #D4AC0D; font-size: 10.5pt; font-weight: bold; background: transparent; border: none; }"
            )
            cart_box.addWidget(star_tag)

        cart_box.addStretch()

        # Col 2: Printers
        printers_str = str(item.get("printers") or "")
        printers_lbl = QLabel(printers_str)
        printers_lbl.setToolTip(printers_str)
        printers_lbl.setStyleSheet("QLabel { color: #4D5656; font-size: 9.5pt; background: transparent; border: none; }")

        # Col 3: Yield / Volume
        yld = int(item.get("yield_pages") or 0)
        vol = str(item.get("volume_ml") or "").strip()
        if item.get("category") == "inkjet" and vol:
            meta_txt = vol
        elif yld > 0:
            meta_txt = f"{yld:,} стр.".replace(",", " ")
        else:
            meta_txt = "—"
        meta_lbl = QLabel(meta_txt)
        meta_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        meta_lbl.setFixedWidth(96)
        meta_lbl.setStyleSheet("QLabel { color: #566573; font-size: 9.5pt; background: transparent; border: none; }")

        # Col 4: Refill Price
        price_lbl = QLabel(_fmt_price(int(item.get("refill_price") or 0)))
        price_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        price_lbl.setFixedWidth(92)
        price_lbl.setStyleSheet(
            f"QLabel {{ font-weight: 700; font-size: 11pt; color: {self._pal['price_text']}; background: transparent; border: none; }}"
        )

        # Crisp unified dropdown arrow
        self._pix_down = make_chevron_icon(down=True, color_hex="#566573", size=10).pixmap(10, 10)
        self._pix_up = make_chevron_icon(down=False, color_hex=self._pal["accent"], size=10).pixmap(10, 10)
        self.chev_lbl = QLabel()
        self.chev_lbl.setFixedSize(22, 22)
        self.chev_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.chev_lbl.setPixmap(self._pix_down)
        self.chev_lbl.setStyleSheet("QLabel { background: transparent; border: none; }")

        h_lay.addWidget(cart_wrap)
        h_lay.addWidget(printers_lbl, 1)
        h_lay.addWidget(meta_lbl)
        h_lay.addWidget(price_lbl)
        h_lay.addWidget(self.chev_lbl)
        self._main_lay.addWidget(self.header_btn)

    @property
    def is_expanded(self) -> bool:
        return self._expanded

    def item_key(self) -> Tuple[str, str, str]:
        return _item_key(self.item)

    def set_edit_mode(self, enabled: bool) -> None:
        self._edit_mode = enabled
        if self._detail_wrap is not None:
            was_exp = self._expanded
            self._main_lay.removeWidget(self._detail_wrap)
            self._detail_wrap.deleteLater()
            self._detail_wrap = None
            if was_exp:
                self._build_detail_panel()
                self._detail_wrap.setVisible(True)

    def set_expanded(self, expanded: bool) -> None:
        if self._expanded == expanded:
            return
        self.toggle_expanded()

    def toggle_expanded(self) -> None:
        self._expanded = not self._expanded
        if self._expanded:
            if self._detail_wrap is None:
                self._build_detail_panel()
            self._detail_wrap.setVisible(True)
            self.chev_lbl.setPixmap(self._pix_up)
            self.header_btn.setProperty("expanded", True)
        else:
            if self._detail_wrap is not None:
                self._detail_wrap.setVisible(False)
            self.chev_lbl.setPixmap(self._pix_down)
            self.header_btn.setProperty("expanded", False)
        self.header_btn.style().unpolish(self.header_btn)
        self.header_btn.style().polish(self.header_btn)

    def _build_detail_panel(self) -> None:
        wrap = QWidget()
        wrap.setObjectName("PriceExpandedWrap")
        wrap.setStyleSheet("QWidget#PriceExpandedWrap { background-color: #FFFFFF; }")
        w_lay = QVBoxLayout(wrap)
        w_lay.setContentsMargins(14, 4, 14, 12)
        w_lay.setSpacing(0)

        panel = QFrame()
        panel.setObjectName("PriceExpandedBody")
        panel.setStyleSheet(
            f"""
            QFrame#PriceExpandedBody {{
                background-color: {self._pal['card_bg']};
                border: 1.2px solid {self._pal['card_border']};
                border-radius: 9px;
            }}
            """
        )
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(14, 10, 14, 11)
        lay.setSpacing(8)

        brand = str(self.item.get("brand") or "")
        ctype = str(self.item.get("construct_type") or "")
        if brand or ctype:
            info_lbl = QLabel(f"<b>{brand}</b>  •  {ctype}")
            info_lbl.setStyleSheet(
                f"QLabel {{ font-size: 9pt; color: {self._pal['banner_text']}; background: transparent; border: none; }}"
            )
            lay.addWidget(info_lbl)

        pills_host = QWidget()
        pills_host.setObjectName("RepairPillsHost")
        pills_host.setStyleSheet("QWidget#RepairPillsHost { background: transparent; }")
        pills_flow = FlowLayout(pills_host, margin=0, h_spacing=8, v_spacing=6)

        is_ink = self.item.get("category") == "inkjet"
        if is_ink:
            pills_flow.addWidget(
                self._make_pill("Заправка (совместимые)", int(self.item.get("refill_price") or 0), primary=True)
            )
            orig_p = int(self.item.get("refill_orig_price") or 0)
            if orig_p > 0:
                pills_flow.addWidget(self._make_pill("Заправка (оригинал)", orig_p))
            vol = str(self.item.get("volume_ml") or "").strip()
            if vol:
                pills_flow.addWidget(self._make_info_pill(f"Объём: {vol}"))
        else:
            repairs = parse_repairs_json(self.item.get("repairs_json") or self.item.get("repairs"))
            active_count = 0
            for rkey, rshort, _rlong in REPAIR_FIELDS:
                ent = repairs.get(rkey) or {}
                if ent.get("enabled") and int(ent.get("price") or 0) > 0:
                    pills_flow.addWidget(self._make_pill(rshort, int(ent["price"])))
                    active_count += 1
            if active_count == 0:
                pills_flow.addWidget(self._make_info_pill("Для этой модели выполняется только заправка"))

        lay.addWidget(pills_host)

        note = str(self.item.get("note") or "").strip()
        if note or self._edit_mode:
            bot = QHBoxLayout()
            bot.setContentsMargins(0, 2, 0, 0)
            if note:
                n_lbl = QLabel(f"<i>{note}</i>")
                n_lbl.setWordWrap(True)
                n_lbl.setStyleSheet(
                    "QLabel { font-size: 8.8pt; color: #566573; background: transparent; border: none; }"
                )
                bot.addWidget(n_lbl, 1)
            else:
                bot.addStretch()

            if self._edit_mode:
                btn_ed = QPushButton("Изменить")
                btn_ed.setFixedHeight(26)
                btn_ed.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_ed.clicked.connect(lambda: self.edit_requested.emit(dict(self.item)))
                btn_del = QPushButton("Удалить")
                btn_del.setFixedHeight(26)
                btn_del.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_del.setStyleSheet(
                    "QPushButton { background-color: #FDEDEC; color: #922B21; border: 1px solid #F5B7B1; border-radius: 5px; padding: 0px 10px; }"
                    "QPushButton:hover { background-color: #FADBD8; }"
                )
                btn_del.clicked.connect(lambda: self.delete_requested.emit(dict(self.item)))
                bot.addWidget(btn_ed)
                bot.addWidget(btn_del)
            lay.addLayout(bot)

        w_lay.addWidget(panel)
        self._detail_wrap = wrap
        self._main_lay.addWidget(wrap)

    def _make_pill(self, label: str, price: int, primary: bool = False) -> QLabel:
        lbl = QLabel(f"{label} — <b>{_fmt_price(price)}</b>")
        lbl.setFixedHeight(28)
        if primary:
            lbl.setStyleSheet(
                f"QLabel {{ background-color: {self._pal['accent']}; color: #FFFFFF; "
                f"border: 1px solid {self._pal['accent']}; border-radius: 8px; padding: 0px 12px; font-size: 9.2pt; }}"
            )
        else:
            lbl.setStyleSheet(
                f"QLabel {{ background-color: #FFFFFF; color: #1C2833; "
                f"border: 1px solid {self._pal['badge_border']}; border-radius: 8px; padding: 0px 12px; font-size: 9.2pt; }}"
            )
        return lbl

    def _make_info_pill(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setFixedHeight(28)
        lbl.setStyleSheet(
            f"QLabel {{ background-color: #FFFFFF; color: #566573; "
            f"border: 1px solid {self._pal['badge_border']}; border-radius: 8px; padding: 0px 12px; font-size: 9pt; }}"
        )
        return lbl


class PriceTab(QWidget):
    """
    Variant 1 airy accordion Price List tab:
    - Per-brand calm pastel palettes (plus 10 reserve palettes for any new brand/category)
    - Preserves scroll & expanded card across edits and background Google Sheets sync
    - Password-protected editing (1234) and branded A4 Print / PDF
    """

    price_changed = Signal()

    def __init__(self, config: AppConfig, cache_db: CacheDB, parent=None):
        super().__init__(parent)
        self.config = config
        self.cache_db = cache_db
        self._active_category: str = "laser_mono"
        self._active_brand: str = ""
        self._edit_unlocked: bool = False
        self._row_widgets: List[PriceAccordionRow] = []

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)
        self._search_timer.timeout.connect(self._rebuild_list)

        self.cache_db.ensure_default_price_seeded()
        self._build_ui()
        self._apply_styles()
        self.refresh_all()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 8)
        root.setSpacing(10)

        top_bar = QFrame()
        top_bar.setObjectName("PriceTopCard")
        tb_lay = QVBoxLayout(top_bar)
        tb_lay.setContentsMargins(14, 10, 14, 10)
        tb_lay.setSpacing(9)

        row1 = QHBoxLayout()
        row1.setSpacing(8)

        cat_frame = QFrame()
        cat_frame.setObjectName("CatSegFrame")
        cf_lay = QHBoxLayout(cat_frame)
        cf_lay.setContentsMargins(3, 3, 3, 3)
        cf_lay.setSpacing(3)
        self.cat_group = QButtonGroup(self)
        self.cat_group.setExclusive(True)
        self._cat_btns: Dict[str, QPushButton] = {}
        for code, lbl in PRICE_CATEGORIES:
            btn = QPushButton(lbl)
            btn.setCheckable(True)
            btn.setProperty("catSeg", True)
            btn.setFixedHeight(28)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, c=code: self._select_category(c))
            self.cat_group.addButton(btn)
            self._cat_btns[code] = btn
            cf_lay.addWidget(btn)
        self._cat_btns["laser_mono"].setChecked(True)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "Поиск по модели картриджа или принтера (например, 85A, M1132, TK-1200)..."
        )
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedHeight(32)
        self.search_edit.textChanged.connect(lambda _: self._search_timer.start())

        self.btn_add_model = QPushButton("+ Добавить модель")
        self.btn_add_model.setObjectName("PrimaryBtn")
        self.btn_add_model.setFixedHeight(32)
        self.btn_add_model.setVisible(False)
        self.btn_add_model.clicked.connect(self._add_new_item)

        self.btn_lock = QPushButton("🔒 Редактировать")
        self.btn_lock.setFixedHeight(32)
        self.btn_lock.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_lock.setToolTip("Разблокировать правку цен и видов ремонта по паролю")
        self.btn_lock.clicked.connect(self._toggle_edit_mode)

        self.btn_print = QPushButton("Печать прайса / PDF")
        self.btn_print.setFixedHeight(32)
        self.btn_print.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_print.clicked.connect(self._open_print_dialog)

        row1.addWidget(cat_frame)
        row1.addWidget(self.search_edit, 1)
        row1.addWidget(self.btn_add_model)
        row1.addWidget(self.btn_lock)
        row1.addWidget(self.btn_print)
        tb_lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(6)
        self.brand_pills_host = QWidget()
        self.brand_pills_host.setObjectName("BrandPillsHost")
        self.brand_pills_host.setStyleSheet("QWidget#BrandPillsHost { background: transparent; }")
        self.brand_flow = FlowLayout(self.brand_pills_host, margin=0, h_spacing=6, v_spacing=5)
        self.brand_group = QButtonGroup(self)
        self.brand_group.setExclusive(True)

        self.count_lbl = QLabel("")
        self.count_lbl.setStyleSheet(
            "QLabel { color: #5D7366; font-size: 9pt; font-weight: 600; background: transparent; }"
        )

        row2.addWidget(self.brand_pills_host, 1)
        row2.addWidget(self.count_lbl, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        tb_lay.addLayout(row2)

        root.addWidget(top_bar)

        list_container = QFrame()
        list_container.setObjectName("PriceListContainer")
        lc_lay = QVBoxLayout(list_container)
        lc_lay.setContentsMargins(0, 0, 0, 0)
        lc_lay.setSpacing(0)

        hdr = QFrame()
        hdr.setObjectName("PriceListHeader")
        h_lay = QHBoxLayout(hdr)
        h_lay.setContentsMargins(14, 9, 14, 9)
        h_lay.setSpacing(12)

        h_cart = QLabel("Картридж")
        h_cart.setFixedWidth(270)
        h_dev = QLabel("Модели аппаратов")
        self.h_meta = QLabel("Ресурс")
        self.h_meta.setFixedWidth(96)
        self.h_meta.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        h_price = QLabel("Заправка")
        h_price.setFixedWidth(92)
        h_price.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        h_sp = QLabel("")
        h_sp.setFixedWidth(22)

        for lbl in (h_cart, h_dev, self.h_meta, h_price):
            lbl.setStyleSheet("QLabel { font-weight: 700; color: #566573; font-size: 9.2pt; background: transparent; }")

        h_lay.addWidget(h_cart)
        h_lay.addWidget(h_dev, 1)
        h_lay.addWidget(self.h_meta)
        h_lay.addWidget(h_price)
        h_lay.addWidget(h_sp)
        lc_lay.addWidget(hdr)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("PriceScrollArea")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet(
            "QScrollArea#PriceScrollArea { background-color: #FFFFFF; border-bottom-left-radius: 8px; border-bottom-right-radius: 8px; }"
        )

        self.list_body = QWidget()
        self.list_body.setObjectName("PriceListBody")
        self.list_body.setStyleSheet("QWidget#PriceListBody { background-color: #FFFFFF; }")
        self.list_layout = QVBoxLayout(self.list_body)
        self.list_layout.setContentsMargins(0, 0, 0, 12)
        self.list_layout.setSpacing(0)
        self.list_layout.addStretch()

        self.scroll.setWidget(self.list_body)
        lc_lay.addWidget(self.scroll, 1)
        root.addWidget(list_container, 1)

    def _apply_styles(self) -> None:
        pal = get_brand_palette(self._active_brand)
        self.setStyleSheet(
            f"""
            PriceTab {{
                background-color: {pal['card_bg']};
            }}
            QFrame#PriceTopCard {{
                background-color: #FFFFFF;
                border: 1px solid {pal['card_border']};
                border-radius: 10px;
            }}
            QFrame#CatSegFrame {{
                background-color: {pal['pill_bg']};
                border: 1px solid {pal['pill_border']};
                border-radius: 12px;
            }}
            QFrame#CatSegFrame QPushButton[catSeg="true"] {{
                background-color: transparent;
                border: none;
                border-radius: 10px;
                padding: 0px 14px;
                font-weight: 600;
                color: {pal['pill_text']};
            }}
            QFrame#CatSegFrame QPushButton[catSeg="true"]:hover:!checked {{
                background-color: {pal['pill_hover']};
            }}
            QFrame#CatSegFrame QPushButton[catSeg="true"]:checked {{
                background-color: {pal['accent']};
                color: #FFFFFF;
            }}
            QFrame#PriceListContainer {{
                background-color: #FFFFFF;
                border: 1px solid {pal['card_border']};
                border-radius: 10px;
            }}
            QFrame#PriceListHeader {{
                background-color: {pal['banner_bg']};
                border-bottom: 1.5px solid {pal['card_border']};
                border-top-left-radius: 9px;
                border-top-right-radius: 9px;
            }}
            """
        )

    @staticmethod
    def _style_brand_pill(btn: QPushButton, brand_name: str) -> None:
        pal = get_brand_palette(brand_name)
        btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {pal['pill_bg']};
                border: 1px solid {pal['pill_border']};
                border-radius: 10px;
                padding: 0px 13px;
                font-size: 9.2pt;
                font-weight: 600;
                color: {pal['pill_text']};
            }}
            QPushButton:hover:!checked {{
                background-color: {pal['pill_hover']};
                border-color: {pal['accent']};
            }}
            QPushButton:checked {{
                background-color: {pal['accent']};
                border: 1px solid {pal['accent']};
                color: #FFFFFF;
                font-weight: 700;
            }}
            """
        )

    def refresh_all(
        self,
        preserve_state: bool = False,
        expand_key: Optional[Tuple[str, str, str]] = None,
    ) -> None:
        expanded_keys: Set[Tuple[str, str, str]] = set()
        saved_scroll = 0
        if preserve_state:
            saved_scroll = self.scroll.verticalScrollBar().value()
            for rw in self._row_widgets:
                if rw.is_expanded:
                    expanded_keys.add(rw.item_key())
        if expand_key is not None:
            expanded_keys.add(expand_key)

        self._apply_styles()
        self._rebuild_brand_pills()
        self._rebuild_list(expanded_keys=expanded_keys)

        if preserve_state and saved_scroll > 0:
            QTimer.singleShot(0, lambda v=saved_scroll: self.scroll.verticalScrollBar().setValue(v))

    def _select_category(self, category_code: str) -> None:
        if category_code == self._active_category:
            return
        self._active_category = category_code
        self._active_brand = ""
        self.h_meta.setText("Объём" if category_code == "inkjet" else "Ресурс")
        self._apply_styles()
        self._rebuild_brand_pills()
        self._rebuild_list()

    def _select_brand(self, brand_name: str) -> None:
        self._active_brand = brand_name
        self._apply_styles()
        self._rebuild_list()

    def _rebuild_brand_pills(self) -> None:
        while self.brand_flow.count():
            it = self.brand_flow.takeAt(0)
            if it.widget():
                self.brand_group.removeButton(it.widget())
                it.widget().deleteLater()

        brands = self.cache_db.get_price_brands(self._active_category)
        if self._active_brand and self._active_brand not in brands:
            self._active_brand = ""

        all_btn = QPushButton("Все")
        all_btn.setCheckable(True)
        all_btn.setFixedHeight(28)
        all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._style_brand_pill(all_btn, "")
        all_btn.setChecked(self._active_brand == "")
        all_btn.clicked.connect(lambda: self._select_brand(""))
        self.brand_group.addButton(all_btn)
        self.brand_flow.addWidget(all_btn)

        for b in brands:
            btn = QPushButton(b)
            btn.setCheckable(True)
            btn.setFixedHeight(28)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._style_brand_pill(btn, b)
            btn.setChecked(self._active_brand == b)
            btn.clicked.connect(lambda _=False, br=b: self._select_brand(br))
            self.brand_group.addButton(btn)
            self.brand_flow.addWidget(btn)

    def _rebuild_list(self, expanded_keys: Optional[Set[Tuple[str, str, str]]] = None) -> None:
        self._row_widgets.clear()
        while self.list_layout.count() > 1:
            it = self.list_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        q = self.search_edit.text().strip()
        brand_filter = "" if q else self._active_brand
        items = self.cache_db.get_price_items(
            category=self._active_category,
            brand=brand_filter,
            query=q,
        )

        if not items:
            empty = QLabel("По вашему запросу моделей не найдено.")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet("QLabel { color: #7F8C8D; padding: 40px; font-size: 10.5pt; background: transparent; }")
            self.list_layout.insertWidget(0, empty)
            self.count_lbl.setText("Позиций: 0")
            return

        cur_brand_banner = ""
        show_brand_banners = not brand_filter
        exp_set = expanded_keys or set()

        insert_pos = 0
        for rec in items:
            br = str(rec.get("brand") or "Прочие")
            if show_brand_banners and br != cur_brand_banner:
                cur_brand_banner = br
                b_pal = get_brand_palette(br)
                b_lbl = QLabel(f"  {br}")
                b_lbl.setStyleSheet(
                    f"QLabel {{ background-color: {b_pal['banner_bg']}; color: {b_pal['banner_text']}; "
                    f"font-weight: 700; font-size: 9.5pt; padding: 6px 12px; "
                    f"border-left: 4px solid {b_pal['accent']}; border-bottom: 1px solid {b_pal['card_border']}; }}"
                )
                self.list_layout.insertWidget(insert_pos, b_lbl)
                insert_pos += 1

            row_w = PriceAccordionRow(rec, edit_mode=self._edit_unlocked)
            row_w.edit_requested.connect(self._edit_item)
            row_w.delete_requested.connect(self._delete_item)
            if row_w.item_key() in exp_set:
                row_w.set_expanded(True)
            self._row_widgets.append(row_w)
            self.list_layout.insertWidget(insert_pos, row_w)
            insert_pos += 1

        self.count_lbl.setText(f"Позиций: {len(items)}")

    def _toggle_edit_mode(self) -> None:
        if self._edit_unlocked:
            self._edit_unlocked = False
            self.btn_lock.setText("🔒 Редактировать")
            self.btn_lock.setStyleSheet("")
            self.btn_add_model.setVisible(False)
            for rw in self._row_widgets:
                rw.set_edit_mode(False)
            return

        expected = str(self.config.get("price_password", "1234"))
        pwd, ok = QInputDialog.getText(
            self,
            "Доступ к редактированию прайса",
            "Введите пароль для изменения цен и состава работ:",
            QLineEdit.EchoMode.Password,
        )
        if not ok:
            return
        if pwd != expected:
            QMessageBox.warning(self, "Неверный пароль", "Пароль не подходит. Прайс остался в режиме просмотра.")
            return

        self._edit_unlocked = True
        self.btn_lock.setText("🔓 Завершить правку")
        self.btn_lock.setStyleSheet(
            "QPushButton { background-color: #FEF9E7; color: #7D6608; border: 1.5px solid #F4D03F; font-weight: 700; }"
        )
        self.btn_add_model.setVisible(True)
        for rw in self._row_widgets:
            rw.set_edit_mode(True)

    def _add_new_item(self) -> None:
        if not self._edit_unlocked:
            return
        brands = self.cache_db.get_price_brands(self._active_category)
        dlg = PriceItemEditDialog(
            item=None,
            existing_brands=brands,
            default_category=self._active_category,
            default_brand=self._active_brand,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            new_item = dlg.build_item()
            self.cache_db.upsert_price_item(new_item)
            self._active_category = new_item["category"]
            self._cat_btns[self._active_category].setChecked(True)
            self._notify_price_changed()
            self.refresh_all(preserve_state=True, expand_key=_item_key(new_item))

    def _edit_item(self, item: Dict[str, Any]) -> None:
        if not self._edit_unlocked:
            return
        orig_key = _item_key(item)
        brands = self.cache_db.get_price_brands(str(item.get("category") or self._active_category))
        dlg = PriceItemEditDialog(item=item, existing_brands=brands, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            updated = dlg.build_item()
            self.cache_db.upsert_price_item(updated, orig_key=orig_key)
            if updated["category"] != self._active_category:
                self._active_category = updated["category"]
                self._cat_btns[self._active_category].setChecked(True)
            self._notify_price_changed()
            self.refresh_all(preserve_state=True, expand_key=_item_key(updated))

    def _delete_item(self, item: Dict[str, Any]) -> None:
        if not self._edit_unlocked:
            return
        name = str(item.get("cartridge") or "")
        ans = QMessageBox.question(
            self,
            "Удалить позицию из прайса",
            f"Удалить «{name}» из прайс-листа?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.cache_db.delete_price_item(int(item.get("id") or 0), orig_key=_item_key(item))
            self._notify_price_changed()
            self.refresh_all(preserve_state=True)

    def _notify_price_changed(self) -> None:
        main_tbl = self.config.get_main_table()
        if main_tbl:
            self.cache_db.replace_pending_price_sync(main_tbl["spreadsheet_id"], main_tbl["name"])
        self.price_changed.emit()

    def _open_print_dialog(self) -> None:
        all_items = self.cache_db.get_price_items()
        dlg = PricePrintDialog(
            all_items=all_items,
            config=self.config,
            initial_category=self._active_category,
            parent=self,
        )
        dlg.exec()
