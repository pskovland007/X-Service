from html import escape
import json
import threading
from typing import Any, Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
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
from app.paths import get_app_dir
from app.price_data import (
    CONSTRUCT_REPAIR_PRESETS,
    CONSTRUCT_TYPES_INKJET,
    CONSTRUCT_TYPES_LASER,
    CONSTRUCT_TYPES_SERVICE,
    DEFAULT_BRANDS_BY_CATEGORY,
    DEFAULT_PRICE_ITEMS,
    PRICE_CATEGORIES,
    REPAIR_FIELDS,
    export_price_backup_xlsx,
    format_service_price,
    is_service_category,
    parse_repairs_json,
)
from app.price_print_dialog import PricePrintDialog
from app.themes import get_brand_palette
from app.widgets import FlowLayout, LiveSearchBox, UnifiedSelectBox, make_chevron_icon

DEFAULT_PRICE_COL_WIDTHS: List[int] = [310, 440, 100, 132]

# Global QPixmap cache for accordion chevrons (avoids hundreds of QPainter renders per search!)
_CHEVRON_PIX_CACHE: Dict[Tuple[bool, str], QPixmap] = {}


def _get_chevron_pixmap(down: bool, color_hex: str) -> QPixmap:
    key = (bool(down), str(color_hex or "#566573"))
    pix = _CHEVRON_PIX_CACHE.get(key)
    if pix is None:
        pix = make_chevron_icon(down=key[0], color_hex=key[1], size=10).pixmap(10, 10)
        _CHEVRON_PIX_CACHE[key] = pix
    return pix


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


def _build_item_search_haystack(item: Dict[str, Any]) -> str:
    return " ".join(
        [
            str(item.get("brand") or ""),
            str(item.get("cartridge") or ""),
            str(item.get("printers") or ""),
            str(item.get("construct_type") or ""),
            str(item.get("note") or ""),
        ]
    ).lower()


class _PriceHeaderModel(QAbstractTableModel):
    """Minimal 4-column model backing the resizable QHeaderView in PriceTab."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._headers = ["Картридж", "Модели аппаратов", "Ресурс", "Заправка"]

    def set_category_headers(self, category_code: str) -> None:
        if is_service_category(category_code):
            new_h = ["Услуга", "Техника / описание", "Условия", "Цена"]
        elif category_code == "inkjet":
            new_h = ["Картридж", "Модели аппаратов", "Ресурс", "Заправка"]
        else:
            new_h = ["Картридж", "Модели аппаратов", "Ресурс", "Заправка"]
        if self._headers != new_h:
            self._headers = new_h
            self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, 3)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 4

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        return None

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and 0 <= section < 4:
            if role == Qt.ItemDataRole.DisplayRole:
                return self._headers[section]
            if role == Qt.ItemDataRole.TextAlignmentRole:
                if section in (2, 3):
                    return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return None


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
            if is_service_category(init_cat):
                self.construct_edit.setText(CONSTRUCT_TYPES_SERVICE[0])
            elif init_cat == "inkjet":
                self.construct_edit.setText(CONSTRUCT_TYPES_INKJET[0])
            else:
                self.construct_edit.setText(CONSTRUCT_TYPES_LASER[0])

        self.adjustSize()
        self.resize(max(640, self.sizeHint().width() + 12), self.sizeHint().height() + 6)

    def _on_category_changed(self) -> None:
        cat = str(self.cat_combo.currentData() or "laser_mono")
        is_ink = cat == "inkjet"
        is_svc = is_service_category(cat)
        self.repairs_box.setVisible(not is_ink and not is_svc)
        self.inkjet_notice.setVisible(is_ink)
        self.btn_apply_preset.setVisible(not is_ink and not is_svc)
        self.yield_spin.setVisible(not is_svc)
        self.vol_lbl.setVisible(is_svc)
        self.vol_lbl.setText("Условие:")
        self.vol_edit.setVisible(is_svc)
        self.vol_edit.setPlaceholderText("от цены / При отказе" if is_svc else "8–15 мл")
        self.orig_lbl.setVisible(is_ink)
        self.refill_orig_spin.setVisible(is_ink)

        if is_svc:
            self.cart_edit.setPlaceholderText("Название услуги (например: Чистка ноутбука от пыли)")
            self.printers_edit.setPlaceholderText("К какой технике относится (А4, А3, плоттер, ноутбук...)")
            ct_items = CONSTRUCT_TYPES_SERVICE
        elif is_ink:
            self.cart_edit.setPlaceholderText("Например: PG-445 / HP 121")
            self.printers_edit.setPlaceholderText("Совместимые принтеры и МФУ через /")
            ct_items = CONSTRUCT_TYPES_INKJET
        else:
            self.cart_edit.setPlaceholderText("Например: CE285A (85A) или Kyocera TK-1200")
            self.printers_edit.setPlaceholderText("Совместимые принтеры и МФУ через /")
            ct_items = CONSTRUCT_TYPES_LASER

        cur_ct = self.construct_edit.text().strip()
        self.construct_edit.set_items(ct_items, keep_text=True)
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
        is_svc = is_service_category(cat)
        repairs: Dict[str, Dict[str, Any]] = {}
        if not is_ink and not is_svc:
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
            "yield_pages": 0 if is_svc else int(self.yield_spin.value()),
            "volume_ml": self.vol_edit.text().strip() if is_svc else "",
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
    - Columns sync 1:1 with the resizable QHeaderView above
    - Uses shared cached chevron pixmaps for instant creation on low-end PCs / Win7
    - Clicking smoothly expands a full 4-sided rounded pastel card with bold repair price badges
    """

    edit_requested = Signal(dict)
    delete_requested = Signal(dict)

    def __init__(
        self,
        item: Dict[str, Any],
        col_widths: List[int],
        edit_mode: bool = False,
        parent=None,
    ):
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

        self.header_btn = QFrame()
        self.header_btn.setObjectName("PriceRowHeader")
        self.header_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header_btn.mousePressEvent = lambda _ev: self.toggle_expanded()

        h_lay = QHBoxLayout(self.header_btn)
        h_lay.setContentsMargins(0, 9, 0, 9)
        h_lay.setSpacing(0)

        # Col 0: Cartridge name + star + optional Туба / Тонер-картридж badge
        self.col0_wrap = QWidget()
        self.col0_wrap.setObjectName("PriceCol0")
        self.col0_wrap.setStyleSheet("QWidget#PriceCol0 { background: transparent; }")
        c0_lay = QVBoxLayout(self.col0_wrap)
        c0_lay.setContentsMargins(14, 0, 10, 0)
        c0_lay.setSpacing(3)

        cart_text = escape(str(item.get("cartridge") or ""))
        if item.get("is_ours"):
            cart_html = f'<b>{cart_text}</b> <span style="color:#D4AC0D;">★</span>'
        else:
            cart_html = f"<b>{cart_text}</b>"
        cart_lbl = QLabel(cart_html)
        cart_lbl.setWordWrap(True)
        cart_lbl.setTextFormat(Qt.TextFormat.RichText)
        cart_lbl.setToolTip(str(item.get("cartridge") or ""))
        cart_lbl.setStyleSheet(
            "QLabel { font-weight: 700; font-size: 10.4pt; color: #1C2833; background: transparent; border: none; }"
        )
        c0_lay.addWidget(cart_lbl)

        ctype = str(item.get("construct_type") or "").strip()
        if item.get("category") != "inkjet" and ctype.lower() in ("туба", "тонер-картридж"):
            badge_row = QHBoxLayout()
            badge_row.setContentsMargins(0, 0, 0, 0)
            badge_row.setSpacing(0)
            tag = QLabel(ctype)
            tag.setStyleSheet(
                f"QLabel {{ background-color: {self._pal['pill_bg']}; color: {self._pal['pill_text']}; "
                f"border: 1px solid {self._pal['pill_border']}; border-radius: 4px; "
                f"padding: 1px 6px; font-size: 7.8pt; font-weight: 600; }}"
            )
            badge_row.addWidget(tag, 0, Qt.AlignmentFlag.AlignLeft)
            badge_row.addStretch()
            c0_lay.addLayout(badge_row)

        # Col 1: Compatible Printers
        self.col1_wrap = QWidget()
        self.col1_wrap.setObjectName("PriceCol1")
        self.col1_wrap.setStyleSheet("QWidget#PriceCol1 { background: transparent; }")
        c1_lay = QVBoxLayout(self.col1_wrap)
        c1_lay.setContentsMargins(8, 0, 10, 0)
        c1_lay.setSpacing(0)

        printers_str = str(item.get("printers") or "")
        printers_lbl = QLabel(printers_str)
        printers_lbl.setWordWrap(True)
        printers_lbl.setToolTip(printers_str)
        printers_lbl.setStyleSheet(
            "QLabel { color: #4D5656; font-size: 9.5pt; background: transparent; border: none; }"
        )
        c1_lay.addWidget(printers_lbl)

        # Col 2: Yield / Volume
        self.col2_wrap = QWidget()
        self.col2_wrap.setObjectName("PriceCol2")
        self.col2_wrap.setStyleSheet("QWidget#PriceCol2 { background: transparent; }")
        c2_lay = QVBoxLayout(self.col2_wrap)
        c2_lay.setContentsMargins(6, 0, 10, 0)
        c2_lay.setSpacing(0)

        cat_code = str(item.get("category") or "laser_mono")
        is_svc = is_service_category(cat_code)
        yld = int(item.get("yield_pages") or 0)
        vol = str(item.get("volume_ml") or "").strip()
        if is_svc:
            meta_txt = vol or "—"
        elif yld > 0:
            meta_txt = f"{yld:,} стр.".replace(",", " ")
        else:
            meta_txt = "—"
        meta_lbl = QLabel(meta_txt)
        meta_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        meta_lbl.setStyleSheet("QLabel { color: #566573; font-size: 9.5pt; background: transparent; border: none; }")
        c2_lay.addWidget(meta_lbl)

        # Col 3: Bold Price + Cached Chevron
        self.col3_wrap = QWidget()
        self.col3_wrap.setObjectName("PriceCol3")
        self.col3_wrap.setStyleSheet("QWidget#PriceCol3 { background: transparent; }")
        c3_lay = QHBoxLayout(self.col3_wrap)
        c3_lay.setContentsMargins(6, 0, 12, 0)
        c3_lay.setSpacing(8)

        if is_svc:
            price_str = format_service_price(int(item.get("refill_price") or 0), str(item.get("construct_type") or ""))
        else:
            price_str = _fmt_price(int(item.get("refill_price") or 0))
        price_lbl = QLabel(f"<b>{price_str}</b>")
        price_lbl.setTextFormat(Qt.TextFormat.RichText)
        price_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        price_lbl.setStyleSheet(
            f"QLabel {{ font-weight: 800; font-size: 11.4pt; color: {self._pal['price_text']}; background: transparent; border: none; }}"
        )

        self._pix_down = _get_chevron_pixmap(True, "#566573")
        self._pix_up = _get_chevron_pixmap(False, self._pal["accent"])
        self.chev_lbl = QLabel()
        self.chev_lbl.setFixedSize(18, 18)
        self.chev_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.chev_lbl.setPixmap(self._pix_down)
        self.chev_lbl.setStyleSheet("QLabel { background: transparent; border: none; }")

        c3_lay.addWidget(price_lbl, 1)
        c3_lay.addWidget(self.chev_lbl)

        h_lay.addWidget(self.col0_wrap)
        h_lay.addWidget(self.col1_wrap)
        h_lay.addWidget(self.col2_wrap)
        h_lay.addWidget(self.col3_wrap)
        h_lay.addStretch(1)

        self.apply_column_widths(col_widths)
        self._main_lay.addWidget(self.header_btn)

    def apply_column_widths(self, widths: List[int]) -> None:
        if len(widths) < 4:
            return
        self.col0_wrap.setFixedWidth(max(80, int(widths[0])))
        self.col1_wrap.setFixedWidth(max(80, int(widths[1])))
        self.col2_wrap.setFixedWidth(max(65, int(widths[2])))
        self.col3_wrap.setFixedWidth(max(95, int(widths[3])))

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
            info_lbl = QLabel(f"<b>{escape(brand)}</b>  •  {escape(ctype)}")
            info_lbl.setStyleSheet(
                f"QLabel {{ font-size: 9pt; color: {self._pal['banner_text']}; background: transparent; border: none; }}"
            )
            lay.addWidget(info_lbl)

        pills_host = QWidget()
        pills_host.setObjectName("RepairPillsHost")
        pills_host.setStyleSheet("QWidget#RepairPillsHost { background: transparent; }")
        pills_flow = FlowLayout(pills_host, margin=0, h_spacing=8, v_spacing=6)

        cat_code = str(self.item.get("category") or "laser_mono")
        is_ink = cat_code == "inkjet"
        is_svc = is_service_category(cat_code)
        if is_svc:
            sp_txt = format_service_price(int(self.item.get("refill_price") or 0), str(self.item.get("construct_type") or ""))
            p_lbl = QLabel(f'Стоимость услуги — <b style="font-weight:800;font-size:10pt;">{escape(sp_txt)}</b>')
            p_lbl.setTextFormat(Qt.TextFormat.RichText)
            p_lbl.setFixedHeight(28)
            p_lbl.setStyleSheet(
                f"QLabel {{ background-color: {self._pal['accent']}; color: #FFFFFF; "
                f"border: 1px solid {self._pal['accent']}; border-radius: 8px; padding: 0px 12px; font-size: 9.3pt; }}"
            )
            pills_flow.addWidget(p_lbl)
        elif is_ink:
            pills_flow.addWidget(
                self._make_pill("Заправка (совместимые)", int(self.item.get("refill_price") or 0), primary=True)
            )
            orig_p = int(self.item.get("refill_orig_price") or 0)
            if orig_p > 0:
                pills_flow.addWidget(self._make_pill("Заправка (оригинал)", orig_p))
            yld_ink = int(self.item.get("yield_pages") or 0)
            if yld_ink > 0:
                pills_flow.addWidget(self._make_info_pill(f"Ресурс: {yld_ink:,} стр.".replace(",", " ")))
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
                n_lbl = QLabel(f"<i>{escape(note)}</i>")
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
        p_txt = _fmt_price(price)
        if primary:
            lbl = QLabel(f'{escape(label)} — <b style="font-weight:800;font-size:10pt;">{p_txt}</b>')
            lbl.setTextFormat(Qt.TextFormat.RichText)
            lbl.setFixedHeight(28)
            lbl.setStyleSheet(
                f"QLabel {{ background-color: {self._pal['accent']}; color: #FFFFFF; "
                f"border: 1px solid {self._pal['accent']}; border-radius: 8px; padding: 0px 12px; font-size: 9.3pt; }}"
            )
        else:
            lbl = QLabel(
                f'{escape(label)} — <b style="font-weight:800;font-size:10pt;color:{self._pal["price_text"]};">{p_txt}</b>'
            )
            lbl.setTextFormat(Qt.TextFormat.RichText)
            lbl.setFixedHeight(28)
            lbl.setStyleSheet(
                f"QLabel {{ background-color: #FFFFFF; color: #1C2833; "
                f"border: 1px solid {self._pal['badge_border']}; border-radius: 8px; padding: 0px 12px; font-size: 9.3pt; }}"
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
    Variant 1 airy accordion Price List tab — optimized for instant typing & zero UI freezes:
    - In-memory category item cache (0 SQLite queries while typing!)
    - Capped row rendering (50 rows max until user clicks "Показать все" or narrows search)
    - Global chevron pixmap cache + 260ms search debounce + non-blocking config state persistence
    """

    price_changed = Signal()

    def __init__(self, config: AppConfig, cache_db: CacheDB, parent=None):
        super().__init__(parent)
        self.config = config
        self.cache_db = cache_db

        valid_cats = {"all_cartridges"} | {c for c, _ in PRICE_CATEGORIES}
        saved_cat = str(config.get("price_last_category", "laser_mono") or "laser_mono")
        self._active_category: str = saved_cat if saved_cat in valid_cats else "laser_mono"
        self._active_brand: str = str(config.get("price_last_brand", "") or "")
        self._edit_unlocked: bool = bool(config.get("user_is_admin", False))
        self._row_widgets: List[PriceAccordionRow] = []
        self._show_all_rows: bool = False
        self._last_style_brand: Optional[str] = None
        self._last_render_sig: Optional[Tuple[Any, ...]] = None

        # In-memory category cache: list of (item_dict, lower_search_haystack)
        self._cat_cache_code: str = ""
        self._cat_cache_items: List[Tuple[Dict[str, Any], str]] = []
        self._cat_cache_valid: bool = False

        saved_w = config.get_column_widths("price_table_v1")
        self._col_widths: List[int] = (
            [max(70, int(w)) for w in saved_w] if len(saved_w) == 4 else list(DEFAULT_PRICE_COL_WIDTHS)
        )

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(260)
        self._search_timer.timeout.connect(self._on_search_timer_fired)

        self._col_save_timer = QTimer(self)
        self._col_save_timer.setSingleShot(True)
        self._col_save_timer.setInterval(450)
        self._col_save_timer.timeout.connect(self._save_col_widths_now)

        self._loaded: bool = False
        self._build_ui()
        self._apply_styles()
        self.apply_admin_mode()

    def _invalidate_items_cache(self) -> None:
        self._cat_cache_valid = False
        self._last_render_sig = None

    def _get_category_items_cached(self) -> List[Tuple[Dict[str, Any], str]]:
        if self._cat_cache_valid and self._cat_cache_code == self._active_category:
            return self._cat_cache_items
        raw_items = self.cache_db.get_price_items(category=self._active_category, brand="", query="")
        self._cat_cache_items = [(rec, _build_item_search_haystack(rec)) for rec in raw_items]
        self._cat_cache_code = self._active_category
        self._cat_cache_valid = True
        return self._cat_cache_items

    def _filter_items_in_memory(self, brand_filter: str, query: str) -> List[Dict[str, Any]]:
        pool = self._get_category_items_cached()
        q_low = (query or "").strip().lower()
        br_low = (brand_filter or "").strip().lower()
        if not q_low and not br_low:
            return [rec for rec, _hay in pool]
        tokens = [t for t in q_low.split() if t]
        out: List[Dict[str, Any]] = []
        for rec, hay in pool:
            if br_low and str(rec.get("brand") or "").strip().lower() != br_low:
                continue
            if tokens and not all(tok in hay for tok in tokens):
                continue
            out.append(rec)
        return out

    def ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        seeded = self.cache_db.ensure_default_price_seeded()
        self._ensure_price_excel_backup(force=seeded)
        self.refresh_all()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._loaded:
            self.ensure_loaded()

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
        cat_buttons_spec = [("all_cartridges", "Все")] + list(PRICE_CATEGORIES)
        for code, lbl in cat_buttons_spec:
            btn = QPushButton(lbl)
            btn.setCheckable(True)
            btn.setProperty("catSeg", True)
            btn.setFixedHeight(28)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if code == "all_cartridges":
                btn.setToolTip("Все картриджи: лазерные Ч/Б, цветные и струйные")
            btn.clicked.connect(lambda _=False, c=code: self._select_category(c))
            self.cat_group.addButton(btn)
            self._cat_btns[code] = btn
            cf_lay.addWidget(btn)
        self._cat_btns[self._active_category].setChecked(True)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "Поиск по модели картриджа или принтера (например, 85A, M1132, TK-1200)..."
        )
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedHeight(32)
        self.search_edit.textChanged.connect(self._on_search_text_changed)

        self.btn_add_model = QPushButton("+ Добавить")
        self.btn_add_model.setObjectName("PrimaryBtn")
        self.btn_add_model.setFixedHeight(32)
        self.btn_add_model.setVisible(False)
        self.btn_add_model.clicked.connect(self._add_new_item)

        self.btn_reload_tpl = QPushButton("↻ Прайс 13.02.26")
        self.btn_reload_tpl.setFixedHeight(32)
        self.btn_reload_tpl.setVisible(False)
        self.btn_reload_tpl.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reload_tpl.setToolTip("Обновить цены и добавить все недостающие модели из прайса от 13.02.26")
        self.btn_reload_tpl.clicked.connect(self._apply_builtin_price_template)

        self.btn_lock = QPushButton("Редактировать")
        self.btn_lock.setFixedHeight(32)
        self.btn_lock.setVisible(False)

        self.btn_print = QPushButton("Печать прайса / PDF")
        self.btn_print.setFixedHeight(32)
        self.btn_print.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_print.clicked.connect(self._open_print_dialog)

        row1.addWidget(cat_frame)
        row1.addWidget(self.search_edit, 1)
        row1.addWidget(self.btn_add_model)
        row1.addWidget(self.btn_reload_tpl)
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

        self._header_model = _PriceHeaderModel(self)
        self._header_model.set_category_headers(self._active_category)

        self.col_header = QHeaderView(Qt.Orientation.Horizontal)
        self.col_header.setObjectName("PriceColHeader")
        self.col_header.setModel(self._header_model)
        self.col_header.setFixedHeight(34)
        self.col_header.setHighlightSections(False)
        self.col_header.setSectionsClickable(False)
        self.col_header.setStretchLastSection(False)
        self.col_header.setMinimumSectionSize(75)
        self.col_header.setToolTip("Потяните границу между столбцами, чтобы настроить ширину")

        self.col_header.blockSignals(True)
        for idx, w in enumerate(self._col_widths):
            self.col_header.setSectionResizeMode(idx, QHeaderView.ResizeMode.Interactive)
            self.col_header.resizeSection(idx, w)
        self.col_header.blockSignals(False)
        self.col_header.sectionResized.connect(self._on_col_resized)
        lc_lay.addWidget(self.col_header)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("PriceScrollArea")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet(
            "QScrollArea#PriceScrollArea { background-color: #FFFFFF; border-bottom-left-radius: 8px; border-bottom-right-radius: 8px; }"
        )
        self.scroll.horizontalScrollBar().valueChanged.connect(self.col_header.setOffset)

        self.list_body = QWidget()
        self.list_body.setObjectName("PriceListBody")
        self.list_body.setStyleSheet("QWidget#PriceListBody { background-color: #FFFFFF; }")
        self.list_body.setMinimumWidth(sum(self._col_widths))
        self.list_layout = QVBoxLayout(self.list_body)
        self.list_layout.setContentsMargins(0, 0, 0, 12)
        self.list_layout.setSpacing(0)
        self.list_layout.addStretch()

        self.scroll.setWidget(self.list_body)
        lc_lay.addWidget(self.scroll, 1)
        root.addWidget(list_container, 1)

    def _on_search_text_changed(self, _text: str) -> None:
        self._show_all_rows = False
        self._search_timer.start()

    def _on_search_timer_fired(self) -> None:
        self._rebuild_list()

    def _on_col_resized(self, _logical_idx: int, _old_size: int, _new_size: int) -> None:
        self._col_widths = [max(75, self.col_header.sectionSize(i)) for i in range(4)]
        self.list_body.setMinimumWidth(sum(self._col_widths))
        for rw in self._row_widgets:
            rw.apply_column_widths(self._col_widths)
        self._col_save_timer.start()

    def _save_col_widths_now(self) -> None:
        self.config.set_column_widths("price_table_v1", list(self._col_widths))

    def flush_ui_state(self) -> None:
        if self._col_save_timer.isActive():
            self._col_save_timer.stop()
            self._save_col_widths_now()
        self.config.set("price_last_category", self._active_category, autosave=False)
        self.config.set("price_last_brand", self._active_brand, autosave=False)

    def _apply_styles(self) -> None:
        if self._last_style_brand == self._active_brand:
            return
        self._last_style_brand = self._active_brand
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
                padding: 0px 10px;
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
            QHeaderView#PriceColHeader {{
                background-color: {pal['banner_bg']};
                border: none;
                border-bottom: 1.5px solid {pal['card_border']};
                border-top-left-radius: 9px;
                border-top-right-radius: 9px;
            }}
            QHeaderView#PriceColHeader::section {{
                background-color: {pal['banner_bg']};
                color: {pal['banner_text']};
                font-weight: 700;
                font-size: 9.3pt;
                padding: 6px 12px;
                border: none;
                border-right: 1px solid {pal['pill_border']};
            }}
            QHeaderView#PriceColHeader::section:last {{
                border-right: none;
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
        if not self._loaded:
            self.ensure_loaded()
            return
        self._invalidate_items_cache()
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
        self._rebuild_list(expanded_keys=expanded_keys, force=True)

        if preserve_state and saved_scroll > 0:
            QTimer.singleShot(0, lambda v=saved_scroll: self.scroll.verticalScrollBar().setValue(v))

    def _select_category(self, category_code: str) -> None:
        if category_code == self._active_category:
            return
        self._active_category = category_code
        self._active_brand = ""
        self._show_all_rows = False
        self._invalidate_items_cache()
        self.config.set("price_last_category", self._active_category, autosave=False)
        self.config.set("price_last_brand", "", autosave=False)
        self._header_model.set_category_headers(category_code)
        self._apply_styles()
        self._rebuild_brand_pills()
        self._rebuild_list(force=True)

    def _select_brand(self, brand_name: str) -> None:
        self._active_brand = brand_name
        self._show_all_rows = False
        self.config.set("price_last_brand", self._active_brand, autosave=False)
        self._apply_styles()
        self._rebuild_list(force=True)

    def _rebuild_brand_pills(self) -> None:
        while self.brand_flow.count():
            it = self.brand_flow.takeAt(0)
            if it.widget():
                self.brand_group.removeButton(it.widget())
                it.widget().deleteLater()

        # Derive brand list from the already-cached category items (avoids extra SQLite roundtrip!)
        pool = self._get_category_items_cached()
        brands_seen: List[str] = []
        seen_set: Set[str] = set()
        for rec, _hay in pool:
            b = str(rec.get("brand") or "").strip()
            if b and b not in seen_set:
                seen_set.add(b)
                brands_seen.append(b)
        brands = brands_seen if brands_seen else self.cache_db.get_price_brands(self._active_category)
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

    def _show_all_price_rows(self) -> None:
        self._show_all_rows = True
        self._rebuild_list(force=True)

    def _rebuild_list(
        self,
        expanded_keys: Optional[Set[Tuple[str, str, str]]] = None,
        force: bool = False,
    ) -> None:
        q = self.search_edit.text().strip()
        brand_filter = "" if q else self._active_brand
        render_sig = (self._active_category, brand_filter, q.lower(), self._show_all_rows, self._edit_unlocked)
        if not force and expanded_keys is None and render_sig == self._last_render_sig:
            return
        self._last_render_sig = render_sig

        items = self._filter_items_in_memory(brand_filter=brand_filter, query=q)

        self.list_body.setUpdatesEnabled(False)
        try:
            self._row_widgets.clear()
            while self.list_layout.count() > 1:
                it = self.list_layout.takeAt(0)
                if it.widget():
                    w_old = it.widget()
                    w_old.hide()
                    w_old.setParent(None)
                    w_old.deleteLater()

            if not items:
                empty = QLabel("По вашему запросу моделей не найдено.")
                empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
                empty.setStyleSheet("QLabel { color: #7F8C8D; padding: 40px; font-size: 10.5pt; background: transparent; }")
                self.list_layout.insertWidget(0, empty)
                self.count_lbl.setText("Позиций: 0")
                return

            # Cap rendered rows BOTH in "Все" view AND during broad 1-2 char searches so typing NEVER freezes!
            cap = 55
            truncated = (not self._show_all_rows) and (len(items) > cap)
            visible_items = items[:cap] if truncated else items

            cur_brand_banner = ""
            show_brand_banners = not brand_filter
            exp_set = expanded_keys or set()

            insert_pos = 0
            for rec in visible_items:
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

                row_w = PriceAccordionRow(rec, col_widths=self._col_widths, edit_mode=self._edit_unlocked)
                row_w.edit_requested.connect(self._edit_item)
                row_w.delete_requested.connect(self._delete_item)
                if row_w.item_key() in exp_set:
                    row_w.set_expanded(True)
                self._row_widgets.append(row_w)
                self.list_layout.insertWidget(insert_pos, row_w)
                insert_pos += 1

            if truncated:
                rem = len(items) - len(visible_items)
                more_wrap = QWidget()
                more_wrap.setObjectName("PriceMoreWrap")
                more_wrap.setStyleSheet("QWidget#PriceMoreWrap { background: #FFFFFF; }")
                ml = QHBoxLayout(more_wrap)
                ml.setContentsMargins(14, 10, 14, 6)
                btn_more = QPushButton(f"Показать все найденные позиции (+ ещё {rem} шт.)")
                btn_more.setFixedHeight(32)
                btn_more.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_more.setStyleSheet(
                    "QPushButton { background: #F4FBF6; color: #145A32; border: 1px solid #A9DFBF; "
                    "border-radius: 7px; padding: 0px 18px; font-weight: 700; }"
                    "QPushButton:hover { background: #E6F7EC; border-color: #198744; }"
                )
                btn_more.clicked.connect(self._show_all_price_rows)
                ml.addStretch(1)
                ml.addWidget(btn_more)
                ml.addStretch(1)
                self.list_layout.insertWidget(insert_pos, more_wrap)

            if truncated:
                self.count_lbl.setText(f"Показано: {len(visible_items)} из {len(items)}")
            else:
                self.count_lbl.setText(f"Позиций: {len(items)}")
        finally:
            self.list_body.setUpdatesEnabled(True)

    def apply_admin_mode(self) -> None:
        """Automatically enables Price editing for Admin users and locks it to view-only for regular users."""
        is_admin = bool(self.config.get("user_is_admin", False))
        self._edit_unlocked = is_admin
        self.btn_lock.setVisible(False)
        self.btn_add_model.setVisible(is_admin)
        self.btn_reload_tpl.setVisible(is_admin)
        for rw in self._row_widgets:
            rw.set_edit_mode(is_admin)

    def _apply_builtin_price_template(self) -> None:
        if not self._edit_unlocked:
            return
        box = QMessageBox(self)
        box.setWindowTitle("Обновление прайса (13.02.26)")
        box.setText(
            f"В обновлённом шаблоне {len(DEFAULT_PRICE_ITEMS)} позиций: все модели картриджей, "
            f"актуальные цены, редкие бренды в разделе «Прочие», а также разделы "
            f"«Ремонт оргтехники» и «Ремонт ПК и ноутбуков».\n\n"
            f"Как применить обновление?"
        )
        btn_replace = box.addButton("Заменить весь прайс (актуальные цены)", QMessageBox.ButtonRole.AcceptRole)
        btn_merge = box.addButton("Только добавить недостающие", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        box.exec()

        clicked = box.clickedButton()
        if clicked == btn_replace:
            cnt = self.cache_db.replace_all_price_items(DEFAULT_PRICE_ITEMS)
            self._notify_price_changed()
            self.refresh_all(preserve_state=False)
            QMessageBox.information(
                self,
                "Прайс обновлён",
                f"Загружено {cnt} актуальных позиций. Резервная таблица обновлена в папке backup.",
            )
        elif clicked == btn_merge:
            added = self.cache_db.merge_missing_price_items(DEFAULT_PRICE_ITEMS)
            if added > 0:
                self._notify_price_changed()
                self.refresh_all(preserve_state=True)
            QMessageBox.information(
                self,
                "Прайс дополнен",
                f"Добавлено новых позиций: {added}."
                + (" Резервная таблица обновлена в папке backup." if added > 0 else " Все модели уже есть в прайсе."),
            )

    def _add_new_item(self) -> None:
        if not self._edit_unlocked:
            return
        add_def_cat = "laser_mono" if self._active_category == "all_cartridges" else self._active_category
        brands = self.cache_db.get_price_brands(add_def_cat)
        dlg = PriceItemEditDialog(
            item=None,
            existing_brands=brands,
            default_category=add_def_cat,
            default_brand=self._active_brand,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            new_item = dlg.build_item()
            self.cache_db.upsert_price_item(new_item)
            self._active_category = new_item["category"]
            self.config.set("price_last_category", self._active_category, autosave=False)
            self._cat_btns[self._active_category].setChecked(True)
            self._header_model.set_category_headers(self._active_category)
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
                self.config.set("price_last_category", self._active_category, autosave=False)
                self._cat_btns[self._active_category].setChecked(True)
                self._header_model.set_category_headers(self._active_category)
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

    def _price_backup_path(self):
        return get_app_dir() / "backup" / "Прайс_Экселент-Псков_резерв.xlsx"

    def _ensure_price_excel_backup(self, force: bool = False) -> None:
        try:
            bpath = self._price_backup_path()
            if not force and bpath.exists():
                return
            items_snap = self.cache_db.get_price_items()

            def _bg_export() -> None:
                try:
                    export_price_backup_xlsx(items_snap, bpath)
                except Exception:
                    pass

            threading.Thread(target=_bg_export, name="PriceExcelBackup", daemon=True).start()
        except Exception:
            pass

    def _notify_price_changed(self) -> None:
        self._invalidate_items_cache()
        self._ensure_price_excel_backup(force=True)
        self.price_changed.emit()

    def _open_print_dialog(self) -> None:
        all_items = self.cache_db.get_price_items()
        dlg = PricePrintDialog(
            all_items=all_items,
            config=self.config,
            initial_category=("laser_mono" if self._active_category == "all_cartridges" else self._active_category),
            parent=self,
        )
        dlg.exec()
