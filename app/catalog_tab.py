import json
from difflib import SequenceMatcher
import re
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import CacheDB
from app.config import AppConfig

_PART_TO_PRICE_KEY: List[Tuple[str, str, Tuple[str, ...]]] = [
    ("Барабан", "drum", ("барабан", "фотовал", "drum")),
    ("Ракель", "blade", ("ракел", "blade")),
    ("Ролик заряда", "pcr", ("ролик заряда", "вал заряда", "pcr")),
    ("Дозирующее", "doctor", ("дозир", "доз.", "doctor")),
    ("Магнитный вал", "mag_roller", ("магнит", "mag")),
    ("Чип", "chip", ("чип", "chip")),
]


def _norm_key(s: str) -> str:
    return re.sub(r"[^a-zа-я0-9]+", "", str(s or "").lower())


def _model_tokens(s: str) -> List[str]:
    raw = str(s or "").lower()
    toks = re.findall(r"[a-zа-я0-9]+", raw)
    stop = {
        "hp", "canon", "kyocera", "samsung", "xerox", "brother", "pantum", "ricoh", "lexmark", "oki", "epson",
        "tk", "ce", "cf", "cb", "q", "mlt", "pc", "tl", "tn", "dr", "cartridge", "картридж",
    }
    return [t for t in toks if len(t) >= 2 and t not in stop]


def _parse_repairs_json(raw: Any) -> Dict[str, Dict[str, Any]]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return {}


def find_matching_price_item(
    model_name: str,
    price_items: List[Dict[str, Any]],
    manual_links: Optional[Dict[str, str]] = None,
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """
    Finds matching price_items entry for `model_name`.
    Returns (item_or_None, is_manual_link).
    """
    if not model_name or not price_items:
        return None, False

    links = manual_links or {}
    m_low = model_name.strip().lower()
    linked_cart = str(links.get(m_low) or links.get(model_name.strip()) or "").strip()
    if linked_cart:
        lk_norm = _norm_key(linked_cart)
        for it in price_items:
            c_txt = str(it.get("cartridge") or "").strip()
            if c_txt.lower() == linked_cart.lower() or _norm_key(c_txt) == lk_norm:
                return it, True

    m_norm = _norm_key(model_name)
    m_toks = _model_tokens(model_name)

    best_item: Optional[Dict[str, Any]] = None
    best_score = 0

    for it in price_items:
        if str(it.get("category") or "") in ("repair_office", "repair_pc"):
            continue
        cart_txt = str(it.get("cartridge") or "").strip()
        if not cart_txt:
            continue
        c_norm = _norm_key(cart_txt)
        if not c_norm:
            continue

        if c_norm == m_norm:
            return it, False

        # Split aliases like "CE285A / 85A / 725"
        aliases = [a.strip() for a in re.split(r"[/,;]+", cart_txt) if a.strip()]
        for al in aliases:
            al_norm = _norm_key(al)
            if al_norm == m_norm:
                return it, False
            if len(m_norm) >= 3 and al_norm.endswith(m_norm) and len(al_norm) <= len(m_norm) + 3:
                if 90 > best_score:
                    best_score = 90
                    best_item = it

        if len(m_norm) >= 3 and (m_norm in c_norm or c_norm in m_norm):
            if 75 > best_score:
                best_score = 75
                best_item = it
                continue

        if m_toks:
            c_low = cart_txt.lower()
            matched_toks = [t for t in m_toks if len(t) >= 3 and t in c_low]
            if matched_toks and len(matched_toks) == len([t for t in m_toks if len(t) >= 3]):
                sc = 60 + min(25, len(matched_toks) * 10)
                if sc > best_score:
                    best_score = sc
                    best_item = it

    return best_item, False


class _NoFocusDelegate(QStyledItemDelegate):
    """Eliminates the dotted/square focus frame drawn around the active cell on Windows 7 & 11."""

    def paint(self, painter, option, index) -> None:
        opt = QStyleOptionViewItem(option)
        opt.state &= ~QStyle.StateFlag.State_HasFocus
        super().paint(painter, opt, index)


_HOMOGLYPH_MAP = str.maketrans(
    {
        "а": "a", "в": "b", "с": "c", "е": "e", "н": "h", "к": "k",
        "м": "m", "о": "o", "р": "p", "т": "t", "х": "x", "у": "y",
    }
)
_ORG_STOP_WORDS = {
    "ооо", "ип", "ао", "зао", "пао", "оао", "гбуз", "мбоу", "фгбу", "муп",
    "гуп", "нко", "тсж", "гку", "фку", "мбу", "гау", "мау", "фгуп", "тд", "тк",
}


def _normalize_homoglyphs(text: str) -> str:
    return str(text or "").strip().lower().translate(_HOMOGLYPH_MAP)


def _extract_model_numbers(text: str) -> List[str]:
    norm = _normalize_homoglyphs(text)
    return re.findall(r"\d+", norm)


def _strip_org_noise(text: str) -> str:
    low = str(text or "").strip().lower()
    low = re.sub(r'[«»"\'().,;:/\\-]+', " ", low)
    toks = [t for t in low.split() if t and t not in _ORG_STOP_WORDS]
    return " ".join(toks).translate(_HOMOGLYPH_MAP)


def analyze_merge_similarity(section: str, names: List[str]) -> Tuple[bool, str]:
    """
    Checks whether selected catalog entries look like genuine duplicates or dangerously different items.
    Returns (has_warning, human_readable_warning_message).
      - Models: '85а' & '85a' & '85A ст' -> safe; '85а' & '78а' -> WARNING!
      - Clients: 'ООО АДС' & 'адс' -> safe; 'АДС' & 'Мегахолод' -> WARNING!
    """
    clean = [str(n or "").strip() for n in (names or []) if str(n or "").strip()]
    if len(clean) < 2:
        return False, ""

    if section == "models":
        # Compare numeric signatures first (the strongest signal for cartridge models!)
        distinct_num_sets: List[Tuple[str, str]] = []
        primary_nums: List[str] = []
        for nm in clean:
            nums = _extract_model_numbers(nm)
            p_num = max(nums, key=len) if nums else ""
            primary_nums.append(p_num)
            distinct_num_sets.append((nm, p_num))

        non_empty_nums = sorted({p for p in primary_nums if p})
        if len(non_empty_nums) >= 2:
            # Allow suffix match like "85" vs "285" (CE285A vs 85A), flag truly different numbers like 85 vs 78!
            mismatched_pairs: List[Tuple[str, str]] = []
            for i in range(len(distinct_num_sets)):
                n1, d1 = distinct_num_sets[i]
                for j in range(i + 1, len(distinct_num_sets)):
                    n2, d2 = distinct_num_sets[j]
                    if not d1 or not d2 or d1 == d2:
                        continue
                    if d1.endswith(d2) or d2.endswith(d1):
                        continue
                    mismatched_pairs.append((n1, n2))
            if mismatched_pairs:
                ex1, ex2 = mismatched_pairs[0]
                return (
                    True,
                    f"Внимание! Выбраны сильно отличающиеся модели (разные номера: {', '.join(non_empty_nums[:5])}) — "
                    f"например, «{ex1}» и «{ex2}».",
                )

        # Also check overall normalized text similarity when numeric cores don't already confirm a match
        norms = [re.sub(r"[^a-zа-я0-9]+", "", _normalize_homoglyphs(nm)) for nm in clean]
        for i in range(len(norms)):
            for j in range(i + 1, len(norms)):
                d1, d2 = primary_nums[i], primary_nums[j]
                if d1 and d2 and (d1 == d2 or d1.endswith(d2) or d2.endswith(d1)):
                    continue
                a, b = norms[i], norms[j]
                if not a or not b or a == b or (len(a) >= 2 and a in b) or (len(b) >= 2 and b in a):
                    continue
                if SequenceMatcher(None, a, b).ratio() < 0.62:
                    return (
                        True,
                        f"Внимание! Модели выглядят как разные позиции: «{clean[i]}» и «{clean[j]}».",
                    )
        return False, ""

    # Clients / orgs check
    stripped = [_strip_org_noise(nm) for nm in clean]
    for i in range(len(stripped)):
        for j in range(i + 1, len(stripped)):
            a, b = stripped[i], stripped[j]
            if not a or not b or a == b:
                continue
            if (len(a) >= 3 and a in b) or (len(b) >= 3 and b in a):
                continue
            ta, tb = set(a.split()), set(b.split())
            if ta and tb and (ta & tb):
                continue
            if SequenceMatcher(None, a, b).ratio() < 0.65:
                return (
                    True,
                    f"Внимание! Выбраны непохожие клиенты: «{clean[i]}» и «{clean[j]}».",
                )
    return False, ""


class _MergeDuplicatesDialog(QDialog):
    """Clean themed duplicate-merge dialog (fixes Windows 7 double-border visual glitch in QInputDialog)."""

    def __init__(self, title: str, prompt: str, names: List[str], warning_text: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
        self.setMinimumWidth(440)
        self._result_name: str = ""
        self._warning_text: str = str(warning_text or "").strip()

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        if self._warning_text:
            warn_card = QFrame()
            warn_card.setObjectName("MergeWarnCard")
            warn_card.setStyleSheet(
                "QFrame#MergeWarnCard { background-color: #FDEDEC; border: 1.5px solid #E74C3C; border-radius: 7px; }"
            )
            wl = QVBoxLayout(warn_card)
            wl.setContentsMargins(10, 8, 10, 8)
            wlbl = QLabel(f"<b>{self._warning_text}</b><br>Проверьте выбор перед объединением!")
            wlbl.setWordWrap(True)
            wlbl.setStyleSheet("font-size: 9pt; color: #922B21; background: transparent; border: none;")
            wl.addWidget(wlbl)
            root.addWidget(warn_card)

        lbl = QLabel(prompt)
        lbl.setWordWrap(True)
        lbl.setStyleSheet("font-size: 9.4pt; color: #1C2833;")
        root.addWidget(lbl)

        self.combo = QComboBox()
        self.combo.setEditable(True)
        self.combo.setCompleter(None)
        self.combo.setFixedHeight(30)
        self.combo.addItems(names)
        self.combo.setStyleSheet(
            """
            QComboBox {
                background-color: #FFFFFF;
                border: 1px solid #BDC3C7;
                border-radius: 5px;
                padding: 2px 26px 2px 8px;
                font-size: 9.8pt;
                color: #1C2833;
            }
            QComboBox:focus {
                border: 1px solid #198744;
            }
            QComboBox QLineEdit {
                border: none;
                background: transparent;
                padding: 0px;
                margin: 0px;
                selection-background-color: #D4EFDF;
                selection-color: #145A32;
            }
            QComboBox::drop-down {
                subcontrol-origin: padding;
                subcontrol-position: top right;
                width: 24px;
                border-left: 1px solid #DCE4E8;
                border-top-right-radius: 5px;
                border-bottom-right-radius: 5px;
                background: #F4F7F5;
            }
            """
        )
        le = self.combo.lineEdit()
        if le is not None:
            le.setFrame(False)
            le.deselect()
        root.addWidget(self.combo)

        bot = QHBoxLayout()
        bot.setSpacing(8)
        bot.addStretch(1)
        b_cancel = QPushButton("Отмена")
        b_cancel.setFixedHeight(28)
        b_cancel.setMinimumWidth(84)
        b_cancel.clicked.connect(self.reject)

        b_ok = QPushButton("Объединить")
        b_ok.setObjectName("PrimaryBtn")
        b_ok.setFixedHeight(28)
        b_ok.setMinimumWidth(110)
        b_ok.clicked.connect(self._accept_name)

        bot.addWidget(b_cancel)
        bot.addWidget(b_ok)
        root.addLayout(bot)

    def _accept_name(self) -> None:
        val = self.combo.currentText().strip()
        if not val:
            QMessageBox.warning(self, "Проверка", "Укажите основное название.")
            return
        if self._warning_text:
            ans = QMessageBox.warning(
                self,
                "Подтверждение объединения разных позиций",
                f"{self._warning_text}\n\nВы действительно хотите объединить все выбранные позиции в «{val}»?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
        self._result_name = val
        self.accept()

    def selected_name(self) -> str:
        return self._result_name


class _PriceLinkPickerDialog(QDialog):
    """Searchable picker to manually link a cartridge model in Catalog to a Price list row."""

    def __init__(self, model_name: str, price_items: List[Dict[str, Any]], current_cart: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Привязать «{model_name}» к Прайсу")
        self.resize(660, 460)
        self._all_items = [
            it for it in (price_items or [])
            if str(it.get("category") or "") not in ("repair_office", "repair_pc")
        ]
        self._filtered: List[Dict[str, Any]] = []
        self.selected_item: Optional[Dict[str, Any]] = None
        self.clear_requested: bool = False

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        lbl = QLabel(
            f"Выберите позицию из Прайса для модели <b>{model_name}</b> "
            f"(будет использоваться в Справочниках и в Отчёте по клиенту):"
        )
        lbl.setWordWrap(True)
        root.addWidget(lbl)

        self.search_edit = QLineEdit()
        self.search_edit.setFixedHeight(28)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setPlaceholderText("Поиск по модели, бренду или принтеру...")
        self.search_edit.setText(current_cart or model_name)
        self.search_edit.textChanged.connect(self._reload)
        root.addWidget(self.search_edit)

        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["Бренд", "Картридж в Прайсе", "Принтеры", "Заправка (₽)"])
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.setItemDelegate(_NoFocusDelegate(self.tbl))
        self.tbl.doubleClicked.connect(self._accept_sel)

        hdr = self.tbl.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.tbl, 1)

        bot = QHBoxLayout()
        b_unlink = QPushButton("Сбросить привязку")
        b_unlink.setFixedHeight(28)
        b_unlink.clicked.connect(self._unlink)
        b_cancel = QPushButton("Отмена")
        b_cancel.setFixedHeight(28)
        b_cancel.clicked.connect(self.reject)
        b_ok = QPushButton("Привязать")
        b_ok.setObjectName("PrimaryBtn")
        b_ok.setFixedHeight(28)
        b_ok.clicked.connect(self._accept_sel)
        bot.addWidget(b_unlink)
        bot.addStretch(1)
        bot.addWidget(b_cancel)
        bot.addWidget(b_ok)
        root.addLayout(bot)

        self._reload()

    def _reload(self) -> None:
        q = self.search_edit.text().strip().lower()
        out = []
        for it in self._all_items:
            hay = " ".join(
                [
                    str(it.get("brand") or ""),
                    str(it.get("cartridge") or ""),
                    str(it.get("printers") or ""),
                ]
            ).lower()
            if not q or q in hay:
                out.append(it)
        self._filtered = out
        self.tbl.setRowCount(len(out))
        for r, it in enumerate(out):
            self.tbl.setItem(r, 0, QTableWidgetItem(str(it.get("brand") or "")))
            self.tbl.setItem(r, 1, QTableWidgetItem(str(it.get("cartridge") or "")))
            self.tbl.setItem(r, 2, QTableWidgetItem(str(it.get("printers") or "")))
            rp = int(it.get("refill_price") or 0)
            p_it = QTableWidgetItem(f"{rp} ₽" if rp > 0 else "—")
            p_it.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
            self.tbl.setItem(r, 3, p_it)
        if out:
            self.tbl.selectRow(0)

    def _unlink(self) -> None:
        self.clear_requested = True
        self.selected_item = None
        self.accept()

    def _accept_sel(self) -> None:
        row = self.tbl.currentRow()
        if 0 <= row < len(self._filtered):
            self.selected_item = self._filtered[row]
            self.accept()


class CatalogTab(QWidget):
    """
    Unified 3-panel 'Справочники' editor inside Settings:
      - Clean no-focus-square table styling
      - 'Картриджи': Merge duplicates (summing counts + records), Switch Laser/Inkjet,
        Per-cartridge Price & COGS + Bidirectional link with Price list
      - 'Клиенты': Merge duplicates (summing counts + records), bulk delete
      - 'Расходные материалы', 'Тонеры', 'Работы (Принтеры)', 'Производители', 'Работы (Типография)'
    """

    catalog_changed = Signal()
    toners_changed = Signal()
    typo_services_changed = Signal()
    price_changed = Signal()
    masters_changed = Signal()

    DEFAULT_DISPLAY_LIMIT = 400

    SECTIONS = [
        ("models", "Картриджи"),
        ("parts", "Расходные материалы"),
        ("toners", "Тонеры"),
        ("printer_works", "Работы (Принтеры)"),
        ("computer_works", "Работы (Компьютеры)"),
        ("part_brands", "Производители"),
        ("typo_services", "Работы (Типография)"),
        ("orgs", "Клиенты"),
        ("masters", "Мастера"),
        ("external_masters", "Сторонние мастера"),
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
        self._master_admin_unlocked: bool = False

        self._build_ui()

    def ensure_loaded(self) -> None:
        if not self._initialized_data:
            self._initialized_data = True
            self.refresh_all()

    def _is_admin(self) -> bool:
        return bool(self.config.get("user_is_admin", False))

    def _require_master_admin_password(self, action_label: str = "этого действия") -> bool:
        if self._master_admin_unlocked:
            return True
        pwd, ok = QInputDialog.getText(
            self,
            "Пароль главного администратора",
            f"Для {action_label} в справочнике введите пароль главного администратора:",
            QLineEdit.EchoMode.Password,
        )
        if not ok:
            return False
        expected_pwd = self.config.get_master_admin_password()
        if str(pwd or "").strip() != expected_pwd:
            QMessageBox.warning(self, "Доступ запрещён", "Неверный пароль главного администратора.")
            return False
        self._master_admin_unlocked = True
        return True

    def _get_price_links(self) -> Dict[str, str]:
        raw = self.config.get("model_price_links")
        return dict(raw) if isinstance(raw, dict) else {}

    def _set_price_link(self, model_name: str, price_cartridge: str) -> None:
        links = self._get_price_links()
        key = model_name.strip().lower()
        if price_cartridge.strip():
            links[key] = price_cartridge.strip()
        else:
            links.pop(key, None)
        self.config.set("model_price_links", links)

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
        hb = QLabel("• Ctrl + клик — несколько строк\n• Shift + клик — диапазон\n• Удобно для объединения и удаления")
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
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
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
                outline: 0;
            }
            QTableWidget::item {
                padding: 2px 8px;
                border: none;
            }
            QTableWidget::item:focus {
                outline: none;
                border: none;
            }
            """
        )
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        center_lay.addWidget(self.table, 1)

        root.addLayout(center_lay, 1)

        # ==================== RIGHT PANE: Contextual Editor & Actions ====================
        right_card = QFrame()
        right_card.setObjectName("CatRightPane")
        right_card.setFixedWidth(286)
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
        r_lay.setSpacing(6)

        self.ed_header_lbl = QLabel("ДЕЙСТВИЯ")
        self.ed_header_lbl.setStyleSheet("font-size: 8.8pt; font-weight: 700; color: #1B4F72;")
        r_lay.addWidget(self.ed_header_lbl)

        self.ed_sel_info = QLabel("Выберите строку или несколько (Ctrl / Shift)")
        self.ed_sel_info.setWordWrap(True)
        self.ed_sel_info.setStyleSheet("font-size: 8.5pt; color: #566573;")
        r_lay.addWidget(self.ed_sel_info)

        self.btn_del_sel = QPushButton("Удалить выбранные")
        self.btn_del_sel.setFixedHeight(28)
        self.btn_del_sel.setStyleSheet(
            "QPushButton { background-color: #FDEDEC; color: #922B21; border: 1px solid #F1948A; font-weight: 600; border-radius: 5px; }"
            "QPushButton:hover { background-color: #FADBD8; }"
            "QPushButton:disabled { background-color: #F4F6F7; color: #95A5A6; border-color: #D5DBDB; }"
        )
        self.btn_del_sel.clicked.connect(self._delete_selected)
        r_lay.addWidget(self.btn_del_sel)

        # Dedicated Merge button for BOTH Cartridges & Clients!
        self.btn_merge_sel = QPushButton("Объединить выбранные...")
        self.btn_merge_sel.setFixedHeight(28)
        self.btn_merge_sel.setToolTip("Объединить дубликаты в одно название с суммированием статистики")
        self.btn_merge_sel.setStyleSheet(
            "QPushButton { background-color: #EAFAF1; color: #145A32; border: 1px solid #82E0AA; font-weight: 600; border-radius: 5px; }"
            "QPushButton:hover { background-color: #D4EFDF; }"
            "QPushButton:disabled { background-color: #F4F6F7; color: #95A5A6; border-color: #D5DBDB; }"
        )
        self.btn_merge_sel.clicked.connect(self._merge_selected_duplicates)
        r_lay.addWidget(self.btn_merge_sel)

        self.btn_switch_laser = QPushButton("Переключить Лазер ↔ Стр.")
        self.btn_switch_laser.setFixedHeight(28)
        self.btn_switch_laser.setStyleSheet(
            "QPushButton { background-color: #EBF5FB; color: #1B4F72; border: 1px solid #85C1E9; font-weight: 600; border-radius: 5px; }"
            "QPushButton:hover { background-color: #D6EAF8; }"
            "QPushButton:disabled { background-color: #F4F6F7; color: #95A5A6; border-color: #D5DBDB; }"
        )
        self.btn_switch_laser.clicked.connect(self._toggle_selected_models_type)
        r_lay.addWidget(self.btn_switch_laser)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("color: #DCE4E8;")
        r_lay.addWidget(sep)

        self.lbl_name = QLabel("Название:")
        self.lbl_name.setStyleSheet("font-size: 8.6pt; font-weight: 600; color: #34495E;")
        self.ed_name = QLineEdit()
        self.ed_name.setFixedHeight(27)
        self.ed_name.setPlaceholderText("Введите название...")
        r_lay.addWidget(self.lbl_name)
        r_lay.addWidget(self.ed_name)

        self.lbl_type = QLabel("Тип:")
        self.lbl_type.setStyleSheet("font-size: 8.6pt; font-weight: 600; color: #34495E;")
        self.ed_type_combo = QComboBox()
        self.ed_type_combo.setFixedHeight(27)
        self.ed_type_combo.currentIndexChanged.connect(self._on_type_combo_changed)
        r_lay.addWidget(self.lbl_type)
        r_lay.addWidget(self.ed_type_combo)

        # ---- Per-cartridge consumable selector (visible ONLY in 'Картриджи'!) ----
        self.model_part_host = QWidget()
        self.model_part_host.setObjectName("CatModelPartHost")
        self.model_part_host.setStyleSheet("QWidget#CatModelPartHost { background: transparent; }")
        mp_lay = QVBoxLayout(self.model_part_host)
        mp_lay.setContentsMargins(0, 2, 0, 0)
        mp_lay.setSpacing(3)
        lbl_mp = QLabel("Расходник / услуга для этой модели:")
        lbl_mp.setStyleSheet("font-size: 8.4pt; font-weight: 600; color: #1B4F72;")
        self.ed_model_part_combo = QComboBox()
        self.ed_model_part_combo.setFixedHeight(27)
        self.ed_model_part_combo.currentTextChanged.connect(self._load_selected_model_part_price)
        mp_lay.addWidget(lbl_mp)
        mp_lay.addWidget(self.ed_model_part_combo)
        r_lay.addWidget(self.model_part_host)

        # ---- Price & COGS inputs ----
        self.price_host = QWidget()
        self.price_host.setObjectName("CatPriceHost")
        self.price_host.setStyleSheet("QWidget#CatPriceHost { background: transparent; }")
        p_lay = QHBoxLayout(self.price_host)
        p_lay.setContentsMargins(0, 0, 0, 0)
        p_lay.setSpacing(8)

        c1 = QVBoxLayout()
        c1.setSpacing(2)
        lp1 = QLabel("Цена (₽):")
        lp1.setStyleSheet("font-size: 8.4pt; font-weight: 600; color: #145A32;")
        self.ed_price = QSpinBox()
        self.ed_price.setRange(0, 500000)
        self.ed_price.setSingleStep(50)
        self.ed_price.setFixedHeight(27)
        c1.addWidget(lp1)
        c1.addWidget(self.ed_price)

        c2 = QVBoxLayout()
        c2.setSpacing(2)
        lp2 = QLabel("Себестоим. (₽):")
        lp2.setStyleSheet("font-size: 8.4pt; font-weight: 600; color: #7D6608;")
        self.ed_cogs = QSpinBox()
        self.ed_cogs.setRange(0, 500000)
        self.ed_cogs.setSingleStep(50)
        self.ed_cogs.setFixedHeight(27)
        c2.addWidget(lp2)
        c2.addWidget(self.ed_cogs)

        p_lay.addLayout(c1, 1)
        p_lay.addLayout(c2, 1)
        r_lay.addWidget(self.price_host)

        # ---- Price List Link & Sync Box (visible ONLY in 'Картриджи') ----
        self.price_sync_box = QFrame()
        self.price_sync_box.setObjectName("CatPriceSyncBox")
        self.price_sync_box.setStyleSheet(
            "QFrame#CatPriceSyncBox { background-color: #FFFFFF; border: 1px solid #D5E2DA; border-radius: 6px; }"
        )
        ps_lay = QVBoxLayout(self.price_sync_box)
        ps_lay.setContentsMargins(8, 6, 8, 6)
        ps_lay.setSpacing(5)

        self.price_link_lbl = QLabel("Прайс: выберите модель")
        self.price_link_lbl.setWordWrap(True)
        self.price_link_lbl.setStyleSheet("font-size: 8.2pt; color: #34495E; background: transparent; border: none;")
        ps_lay.addWidget(self.price_link_lbl)

        ps_row1 = QHBoxLayout()
        ps_row1.setSpacing(5)
        self.btn_pull_price = QPushButton("← Из Прайса")
        self.btn_pull_price.setFixedHeight(25)
        self.btn_pull_price.setToolTip("Загрузить цены заправки и деталей из Прайса для этой модели")
        self.btn_pull_price.setStyleSheet(
            "QPushButton { background: #EBF5FB; color: #1B4F72; border: 1px solid #AED6F1; border-radius: 4px; font-size: 8.2pt; font-weight: 600; }"
            "QPushButton:hover { background: #D6EAF8; }"
            "QPushButton:disabled { background: #F4F6F7; color: #95A5A6; border-color: #D5DBDB; }"
        )
        self.btn_pull_price.clicked.connect(self._pull_from_price_list)

        self.btn_push_price = QPushButton("В Прайс →")
        self.btn_push_price.setFixedHeight(25)
        self.btn_push_price.setToolTip("Сохранить цену из этого окна прямо в Прайс (или создать новую позицию в Прайсе)")
        self.btn_push_price.setStyleSheet(
            "QPushButton { background: #EAFAF1; color: #145A32; border: 1px solid #82E0AA; border-radius: 4px; font-size: 8.2pt; font-weight: 600; }"
            "QPushButton:hover { background: #D4EFDF; }"
            "QPushButton:disabled { background: #F4F6F7; color: #95A5A6; border-color: #D5DBDB; }"
        )
        self.btn_push_price.clicked.connect(self._push_to_price_list)

        ps_row1.addWidget(self.btn_pull_price, 1)
        ps_row1.addWidget(self.btn_push_price, 1)
        ps_lay.addLayout(ps_row1)

        self.btn_link_price = QPushButton("Привязать к модели в Прайсе...")
        self.btn_link_price.setFixedHeight(24)
        self.btn_link_price.setToolTip("Указать вручную, какой строке Прайса соответствует этот картридж")
        self.btn_link_price.setStyleSheet(
            "QPushButton { background: #F8F9F9; color: #2C3E50; border: 1px solid #CFD8DC; border-radius: 4px; font-size: 8.1pt; }"
            "QPushButton:hover { background: #EAECEE; }"
            "QPushButton:disabled { color: #95A5A6; }"
        )
        self.btn_link_price.clicked.connect(self._link_model_to_price)
        ps_lay.addWidget(self.btn_link_price)

        r_lay.addWidget(self.price_sync_box)

        # ---- Typography service fields ----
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
        self.ed_typo_cat.setFixedHeight(27)
        tf_lay.addWidget(lbl_tcat)
        tf_lay.addWidget(self.ed_typo_cat)

        tu_row = QHBoxLayout()
        tu_row.setSpacing(8)

        uc1 = QVBoxLayout()
        uc1.setSpacing(2)
        lbl_tu = QLabel("Ед. изм.:")
        lbl_tu.setStyleSheet("font-size: 8.5pt; font-weight: 600; color: #34495E;")
        self.ed_typo_unit = QComboBox()
        self.ed_typo_unit.setEditable(True)
        self.ed_typo_unit.setFixedHeight(27)
        self.ed_typo_unit.addItems(["шт", "стр", "лист", "экз", "компл", "м²", "усл"])
        uc1.addWidget(lbl_tu)
        uc1.addWidget(self.ed_typo_unit)

        uc2 = QVBoxLayout()
        uc2.setSpacing(2)
        lbl_tp = QLabel("Цена (₽):")
        lbl_tp.setStyleSheet("font-size: 8.5pt; font-weight: 600; color: #145A32;")
        self.ed_typo_price = QSpinBox()
        self.ed_typo_price.setRange(0, 500000)
        self.ed_typo_price.setSingleStep(10)
        self.ed_typo_price.setFixedHeight(27)
        uc2.addWidget(lbl_tp)
        uc2.addWidget(self.ed_typo_price)

        tu_row.addLayout(uc1, 1)
        tu_row.addLayout(uc2, 1)
        tf_lay.addLayout(tu_row)
        self.typo_fields_host.setVisible(False)
        r_lay.addWidget(self.typo_fields_host)

        # Summary of configured prices
        self.model_prices_summary = QLabel("")
        self.model_prices_summary.setWordWrap(True)
        self.model_prices_summary.setStyleSheet(
            "font-size: 8pt; color: #566573; background: #FFFFFF; "
            "border: 1px solid #E5E8E8; border-radius: 5px; padding: 4px 6px;"
        )
        self.model_prices_summary.setVisible(False)
        r_lay.addWidget(self.model_prices_summary)

        act_row = QHBoxLayout()
        act_row.setSpacing(6)
        self.btn_add = QPushButton("+ Добавить")
        self.btn_add.setObjectName("PrimaryBtn")
        self.btn_add.setFixedHeight(30)
        self.btn_add.clicked.connect(self._add_item)

        self.btn_save = QPushButton("Сохранить")
        self.btn_save.setFixedHeight(30)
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

    def _refresh_price_link_status(self, model_name: str) -> None:
        if self._active_section != "models":
            return
        if not model_name:
            self.price_link_lbl.setText("Прайс: выберите модель")
            self.btn_pull_price.setEnabled(False)
            self.btn_push_price.setEnabled(False)
            self.btn_link_price.setEnabled(False)
            return
        items = self.cache_db.get_price_items()
        matched, is_manual = find_matching_price_item(model_name, items, self._get_price_links())
        self.btn_link_price.setEnabled(True)
        self.btn_push_price.setEnabled(True)
        if matched is not None:
            tag = "привязано" if is_manual else "найдено"
            rp = int(matched.get("refill_price") or 0)
            rp_txt = f" • {rp} ₽" if rp > 0 else ""
            self.price_link_lbl.setText(
                f"<b>Прайс ({tag}):</b> {matched.get('brand') or ''} {matched.get('cartridge') or ''}{rp_txt}"
            )
            self.btn_pull_price.setEnabled(True)
        else:
            self.price_link_lbl.setText("<span style='color:#B9770E;'>В Прайсе не найдено — можно привязать или добавить</span>")
            self.btn_pull_price.setEnabled(False)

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
        self._refresh_price_link_status(model_nm)

    def _refresh_model_prices_summary(self, pmap: Dict[str, Dict[str, int]]) -> None:
        if self._active_section != "models" or not self._is_admin():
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
        self.model_prices_summary.setText("<br>".join(lines[:5]) + ("<br>…" if len(lines) > 5 else ""))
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
        is_admin = self._is_admin()
        self.model_prices_summary.setVisible(False)
        self.typo_fields_host.setVisible(False)
        self.price_sync_box.setVisible(sec == "models" and is_admin)

        if sec == "orgs":
            self.lbl_type.setVisible(False)
            self.ed_type_combo.setVisible(False)
            self.model_part_host.setVisible(False)
            self.price_host.setVisible(False)
            self.btn_merge_sel.setVisible(True)
            self.btn_merge_sel.setText("Объединить дубли...")
            self.btn_switch_laser.setVisible(False)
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
            self.model_part_host.setVisible(is_admin)
            self.price_host.setVisible(is_admin)
            self.btn_merge_sel.setVisible(True)
            self.btn_merge_sel.setText("Объединить дубли...")
            self.btn_switch_laser.setVisible(True)
            self.ed_name.setPlaceholderText("Например: HP 85A или PG-445...")
            self._refresh_price_link_status("")
        elif sec == "parts":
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
            self.btn_merge_sel.setVisible(False)
            self.btn_switch_laser.setVisible(False)
            self.ed_name.setPlaceholderText("Например: Барабан, Ракель...")
        elif sec == "printer_works":
            self.lbl_type.setVisible(False)
            self.ed_type_combo.setVisible(False)
            self.model_part_host.setVisible(False)
            self.price_host.setVisible(is_admin)
            self.btn_merge_sel.setVisible(False)
            self.btn_switch_laser.setVisible(False)
            self.ed_name.setPlaceholderText("Например: ТО, Замена печки...")
        elif sec == "computer_works":
            self.lbl_type.setVisible(False)
            self.ed_type_combo.setVisible(False)
            self.model_part_host.setVisible(False)
            self.price_host.setVisible(is_admin)
            self.btn_merge_sel.setVisible(False)
            self.btn_switch_laser.setVisible(False)
            self.ed_name.setPlaceholderText("Например: ТО, Установка Windows, Замена SSD...")
        elif sec == "typo_services":
            self.lbl_type.setVisible(False)
            self.ed_type_combo.setVisible(False)
            self.model_part_host.setVisible(False)
            self.price_host.setVisible(False)
            self.typo_fields_host.setVisible(True)
            self.btn_merge_sel.setVisible(False)
            self.btn_switch_laser.setVisible(False)
            self._populate_typo_categories()
            self.ed_typo_unit.setCurrentText("шт")
            self.ed_typo_price.setEnabled(is_admin)
            self.ed_name.setPlaceholderText("Например: Ч/Б печать А4, Ламинация А4...")
        elif sec == "part_brands":
            self.lbl_type.setVisible(False)
            self.ed_type_combo.setVisible(False)
            self.model_part_host.setVisible(False)
            self.price_host.setVisible(False)
            self.btn_merge_sel.setVisible(False)
            self.btn_switch_laser.setVisible(False)
            self.ed_name.setPlaceholderText("Например: CET, Hi-Black, Ориг....")
        elif sec == "masters":
            self.lbl_type.setVisible(False)
            self.ed_type_combo.setVisible(False)
            self.model_part_host.setVisible(False)
            self.price_host.setVisible(False)
            self.btn_merge_sel.setVisible(False)
            self.btn_switch_laser.setVisible(False)
            self.ed_name.setPlaceholderText("Имя мастера (например: Костя, Дэн)...")
        elif sec == "external_masters":
            self.lbl_type.setVisible(False)
            self.ed_type_combo.setVisible(False)
            self.model_part_host.setVisible(False)
            self.price_host.setVisible(False)
            self.btn_merge_sel.setVisible(False)
            self.btn_switch_laser.setVisible(False)
            self.ed_name.setPlaceholderText("Имя стороннего мастера (например: Гена)...")
        else:
            self.lbl_type.setVisible(False)
            self.ed_type_combo.setVisible(False)
            self.model_part_host.setVisible(False)
            self.price_host.setVisible(False)
            self.btn_merge_sel.setVisible(False)
            self.btn_switch_laser.setVisible(False)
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
            "computer_works": len(self.config.get("computer_works") or []),
            "part_brands": len(self.config.get("part_brands") or []),
            "typo_services": self.cache_db.count_typo_services(),
            "orgs": len(self.cache_db.get_all_orgs(by_frequency=False)),
            "masters": len(self.config.get("masters") or []),
            "external_masters": len(self.config.get("external_masters") or []),
        }
        for k, v in counts.items():
            if k in self._sec_badges:
                self._sec_badges[k].setText(f"{v:,}".replace(",", " "))

    def _format_model_price_col(self, model_name: str, price_items: Optional[List[Dict[str, Any]]] = None, links: Optional[Dict[str, str]] = None) -> str:
        pmap = self.config.get_model_part_prices(model_name)
        if pmap:
            if "Заправка" in pmap:
                z = pmap["Заправка"]
                base = f"{z['price']} / {z['cogs']} ₽"
                extra = len(pmap) - 1
                return f"{base} (+{extra})" if extra > 0 else base
            return f"Задано: {len(pmap)}"
        if price_items is not None:
            matched, _m = find_matching_price_item(model_name, price_items, links)
            if matched is not None and int(matched.get("refill_price") or 0) > 0:
                return f"Прайс: {int(matched['refill_price'])} ₽"
        return "—"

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
            price_items = self.cache_db.get_price_items()
            links = self._get_price_links()
            for mod, is_ink, cnt in all_m:
                if not q or q in mod.lower():
                    rows.append({
                        "name": mod,
                        "is_inkjet": bool(is_ink),
                        "col2": "Струйный" if is_ink else "Лазерный",
                        "col3": "",
                        "col4": str(cnt),
                    })
            # Compute price column only for visible rows below for instant speed!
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
        elif sec == "computer_works":
            works = list(self.config.get("computer_works") or [])
            total_cnt = len(works)
            for nm in works:
                if not q or q in nm.lower():
                    pr = self.config.get_item_pricing("computer_work_prices", nm)
                    rows.append({"name": nm, "price": pr["price"], "cogs": pr["cogs"]})
            headers = ["Работа (Компьютеры)", "Цена (₽)", "Себест. (₽)"]
        elif sec == "part_brands":
            brands = list(self.config.get("part_brands") or ["Ориг.", "CET", "Hi-Black"])
            total_cnt = len(brands)
            for nm in brands:
                if not q or q in nm.lower():
                    rows.append({"name": nm})
            headers = ["Производитель комплектующих"]
        elif sec == "masters":
            masters_list = list(self.config.get("masters") or ["Костя", "Дэн"])
            total_cnt = len(masters_list)
            for nm in masters_list:
                if not q or q in nm.lower():
                    rows.append({"name": nm})
            headers = ["Имя мастера"]
        elif sec == "external_masters":
            ext_list = list(self.config.get("external_masters") or ["Гена"])
            total_cnt = len(ext_list)
            for nm in ext_list:
                if not q or q in nm.lower():
                    rows.append({"name": nm})
            headers = ["Сторонний мастер (2-й мастер ПК)"]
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

        if sec == "models":
            p_items = self.cache_db.get_price_items()
            p_links = self._get_price_links()
            for r_obj in visible_rows:
                r_obj["col3"] = self._format_model_price_col(r_obj["name"], p_items, p_links)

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
            elif sec in ("printer_works", "computer_works"):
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
        self.btn_merge_sel.setEnabled(cnt >= 2 and sec in ("orgs", "models"))
        self.btn_switch_laser.setEnabled(cnt >= 1 and sec == "models")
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
            elif sec in ("printer_works", "computer_works"):
                self.ed_price.setValue(int(row.get("price") or 0))
                self.ed_cogs.setValue(int(row.get("cogs") or 0))
            elif sec == "typo_services":
                self.ed_typo_cat.setCurrentText(str(row.get("category") or "Печать документов"))
                self.ed_typo_unit.setCurrentText(str(row.get("unit") or "шт"))
                self.ed_typo_price.setValue(int(row.get("price") or 0))
        elif sec == "models":
            self.model_prices_summary.setVisible(False)
            self._refresh_price_link_status("")

    def _link_model_to_price(self) -> None:
        model_nm = self.ed_name.text().strip()
        if not model_nm:
            return
        items = self.cache_db.get_price_items()
        cur_matched, _ = find_matching_price_item(model_nm, items, self._get_price_links())
        cur_cart = str((cur_matched or {}).get("cartridge") or "")
        dlg = _PriceLinkPickerDialog(model_nm, items, current_cart=cur_cart, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        if dlg.clear_requested:
            self._set_price_link(model_nm, "")
        elif dlg.selected_item is not None:
            self._set_price_link(model_nm, str(dlg.selected_item.get("cartridge") or ""))
        self._refresh_price_link_status(model_nm)
        self._populate_table()
        for r_i, r_obj in enumerate(self._current_rows):
            if r_obj["name"].lower() == model_nm.lower():
                self.table.selectRow(r_i)
                break
        self.catalog_changed.emit()

    def _pull_from_price_list(self) -> None:
        model_nm = self.ed_name.text().strip()
        if not model_nm:
            return
        items = self.cache_db.get_price_items()
        matched, _ = find_matching_price_item(model_nm, items, self._get_price_links())
        if matched is None:
            QMessageBox.information(
                self,
                "Прайс",
                f"Модель «{model_nm}» не найдена в Прайсе.\nНажмите «Привязать к модели в Прайсе...» для ручной привязки.",
            )
            return

        imported = 0
        rp = int(matched.get("refill_price") or 0)
        rc = int(matched.get("refill_cogs") or 0)
        if rp > 0 or rc > 0:
            self.config.set_model_part_price(model_nm, "Заправка", rp, rc, autosave=False)
            imported += 1

        repairs = _parse_repairs_json(matched.get("repairs_json") or matched.get("repairs"))
        for part_ru, rkey, _kws in _PART_TO_PRICE_KEY:
            entry = repairs.get(rkey)
            if isinstance(entry, dict) and entry.get("enabled", True):
                pr = int(entry.get("price") or 0)
                cg = int(entry.get("cogs") or 0)
                if pr > 0 or cg > 0:
                    self.config.set_model_part_price(model_nm, part_ru, pr, cg, autosave=False)
                    imported += 1

        self.config.save()
        self._load_selected_model_part_price()
        self._populate_table()
        for r_i, r_obj in enumerate(self._current_rows):
            if r_obj["name"].lower() == model_nm.lower():
                self.table.selectRow(r_i)
                break
        self.catalog_changed.emit()
        QMessageBox.information(
            self,
            "Цены загружены из Прайса",
            f"Для модели «{model_nm}» подтянуто позиций из Прайса: {imported}.",
        )

    def _push_to_price_list(self) -> None:
        model_nm = self.ed_name.text().strip()
        if not model_nm:
            return
        part_nm = self.ed_model_part_combo.currentText().strip()
        pr_val = int(self.ed_price.value())
        cg_val = int(self.ed_cogs.value())

        # Save current editor value into model_part_prices first
        if part_nm and (pr_val > 0 or cg_val > 0):
            self.config.set_model_part_price(model_nm, part_nm, pr_val, cg_val)

        pmap = self.config.get_model_part_prices(model_nm)
        if not pmap and pr_val <= 0 and cg_val <= 0:
            QMessageBox.information(self, "В Прайс", "Сначала введите цену для этой модели.")
            return

        items = self.cache_db.get_price_items()
        matched, _ = find_matching_price_item(model_nm, items, self._get_price_links())
        is_ink = bool(self.ed_type_combo.currentData())

        if matched is not None:
            target = dict(matched)
            orig_key = (
                str(matched.get("category") or "laser_mono"),
                str(matched.get("brand") or "Прочие"),
                str(matched.get("cartridge") or ""),
            )
            repairs = _parse_repairs_json(target.get("repairs_json") or target.get("repairs"))
        else:
            target = {
                "id": 0,
                "category": "inkjet" if is_ink else "laser_mono",
                "brand": "Прочие",
                "cartridge": model_nm,
                "printers": "",
                "construct_type": "Всё-в-одном",
                "yield_pages": 0,
                "volume_ml": "",
                "refill_price": 0,
                "refill_orig_price": 0,
                "refill_cogs": 0,
                "is_ours": False,
                "note": "",
            }
            orig_key = None
            repairs = {}

        if "Заправка" in pmap:
            z = pmap["Заправка"]
            if int(z.get("price") or 0) > 0:
                target["refill_price"] = int(z["price"])
            if int(z.get("cogs") or 0) > 0:
                target["refill_cogs"] = int(z["cogs"])

        for pname, vals in pmap.items():
            if pname == "Заправка":
                continue
            p_low = pname.lower()
            for _ru, rkey, kws in _PART_TO_PRICE_KEY:
                if any(kw in p_low for kw in kws):
                    cur_e = dict(repairs.get(rkey) or {})
                    if int(vals.get("price") or 0) > 0:
                        cur_e["enabled"] = True
                        cur_e["price"] = int(vals["price"])
                    if int(vals.get("cogs") or 0) > 0:
                        cur_e["cogs"] = int(vals["cogs"])
                    repairs[rkey] = cur_e
                    break

        target["repairs_json"] = json.dumps(repairs, ensure_ascii=False)
        self.cache_db.upsert_price_item(target, orig_key=orig_key)
        self._set_price_link(model_nm, str(target.get("cartridge") or model_nm))

        main_tbl = self.config.get_main_table()
        if main_tbl:
            self.cache_db.replace_pending_price_sync(main_tbl["spreadsheet_id"], main_tbl["name"])

        self._refresh_price_link_status(model_nm)
        self._populate_table()
        for r_i, r_obj in enumerate(self._current_rows):
            if r_obj["name"].lower() == model_nm.lower():
                self.table.selectRow(r_i)
                break
        self.price_changed.emit()
        self.catalog_changed.emit()
        action_word = "обновлена" if matched is not None else "добавлена"
        QMessageBox.information(
            self,
            "Прайс обновлён",
            f"Позиция «{target.get('cartridge')}» {action_word} в Прайсе и поставлена на синхронизацию.",
        )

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
            if self._is_admin():
                part_nm = self.ed_model_part_combo.currentText().strip()
                if part_nm and (self.ed_price.value() > 0 or self.ed_cogs.value() > 0):
                    self.config.set_model_part_price(name, part_nm, self.ed_price.value(), self.ed_cogs.value())
        elif sec == "parts":
            lk = str(self.ed_type_combo.currentData() or "repair_parts")
            self.config.add_unique_list_item(lk, name)
            self.toners_changed.emit()
        elif sec == "printer_works":
            self.config.add_unique_list_item("printer_works", name)
            if self._is_admin():
                self.config.set_item_pricing("printer_work_prices", name, self.ed_price.value(), self.ed_cogs.value())
            self.toners_changed.emit()
        elif sec == "computer_works":
            self.config.add_unique_list_item("computer_works", name)
            if self._is_admin():
                self.config.set_item_pricing("computer_work_prices", name, self.ed_price.value(), self.ed_cogs.value())
            self.toners_changed.emit()
        elif sec == "part_brands":
            self.config.add_unique_list_item("part_brands", name)
            self.toners_changed.emit()
        elif sec == "masters":
            self.config.add_unique_list_item("masters", name)
            self.masters_changed.emit()
            self.toners_changed.emit()
        elif sec == "external_masters":
            self.config.add_unique_list_item("external_masters", name)
            self.masters_changed.emit()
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
                links = self._get_price_links()
                if old_name.lower() in links:
                    links[new_name.lower()] = links.pop(old_name.lower())
                    self.config.set("model_price_links", links, autosave=False)
            if self._is_admin():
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
            if self._is_admin():
                self.config.set_item_pricing("printer_work_prices", new_name, self.ed_price.value(), self.ed_cogs.value())
            self.toners_changed.emit()
        elif sec == "computer_works":
            self.config.rename_list_item("computer_works", old_name, new_name)
            if old_name != new_name:
                self.config.delete_item_pricing("computer_work_prices", old_name, autosave=False)
            if self._is_admin():
                self.config.set_item_pricing("computer_work_prices", new_name, self.ed_price.value(), self.ed_cogs.value())
            self.toners_changed.emit()
        elif sec == "part_brands":
            self.config.rename_list_item("part_brands", old_name, new_name)
            self.toners_changed.emit()
        elif sec == "masters":
            self.config.rename_list_item("masters", old_name, new_name)
            if str(self.config.get("current_master") or "").strip().lower() == old_name.lower():
                self.config.set("current_master", new_name)
            self.masters_changed.emit()
            self.toners_changed.emit()
        elif sec == "external_masters":
            self.config.rename_list_item("external_masters", old_name, new_name)
            self.masters_changed.emit()
            self.toners_changed.emit()
        elif sec == "typo_services":
            cat = self.ed_typo_cat.currentText().strip() or "Печать документов"
            unit = self.ed_typo_unit.currentText().strip() or "шт"
            self.cache_db.upsert_typo_service({
                "id": int(old_row.get("id") or 0),
                "category": cat,
                "name": new_name,
                "unit": unit,
                "price": int(self.ed_typo_price.value()) if self._is_admin() else int(old_row.get("price") or 0),
            })
            self._populate_typo_categories()
            self._queue_typo_services_sync()
        else:
            self.config.rename_list_item("toners", old_name, new_name)
            self.toners_changed.emit()

        self._update_section_badges()
        self._populate_table()
        if sec in ("models", "orgs"):
            for r_i, r_obj in enumerate(self._current_rows):
                if r_obj["name"].lower() == new_name.lower():
                    self.table.selectRow(r_i)
                    break
        self.catalog_changed.emit()

    def _delete_selected(self) -> None:
        sel = self._selected_row_dicts()
        if not sel:
            return
        if not self._require_master_admin_password("удаления записей"):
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
        elif sec == "computer_works":
            for r in sel:
                self.config.delete_list_item("computer_works", r["name"])
                self.config.delete_item_pricing("computer_work_prices", r["name"])
            self.toners_changed.emit()
        elif sec == "part_brands":
            for r in sel:
                self.config.delete_list_item("part_brands", r["name"])
            self.toners_changed.emit()
        elif sec == "masters":
            remaining = [m for m in (self.config.get("masters") or []) if m not in {r["name"] for r in sel}]
            if not remaining:
                QMessageBox.warning(self, "Мастера", "В списке должен остаться хотя бы один мастер.")
                return
            for r in sel:
                self.config.delete_list_item("masters", r["name"])
            if str(self.config.get("current_master") or "").strip() not in remaining:
                self.config.set("current_master", remaining[0])
            self.masters_changed.emit()
            self.toners_changed.emit()
        elif sec == "external_masters":
            for r in sel:
                self.config.delete_list_item("external_masters", r["name"])
            self.masters_changed.emit()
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

    def _merge_selected_duplicates(self) -> None:
        sel = self._selected_row_dicts()
        if len(sel) < 2:
            return
        if not self._require_master_admin_password("объединения дубликатов"):
            return
        sec = self._active_section
        names = [r["name"] for r in sel]
        if sec == "orgs":
            _has_w, warn_txt = analyze_merge_similarity("orgs", names)
            dlg = _MergeDuplicatesDialog(
                "Объединить дубли клиентов",
                f"Выбрано {len(names)} клиентов. Какое название оставить основным?\n"
                f"Счётчик записей просуммируется, а статистика сохранится.",
                names,
                warning_text=warn_txt,
                parent=self,
            )
            ok = dlg.exec() == QDialog.DialogCode.Accepted
            target = dlg.selected_name()
            if ok and target.strip():
                self.cache_db.merge_orgs_into(target.strip(), names)
                self._update_section_badges()
                self._populate_table()
                self.catalog_changed.emit()
        elif sec == "models":
            _has_w, warn_txt = analyze_merge_similarity("models", names)
            dlg = _MergeDuplicatesDialog(
                "Объединить дубли картриджей",
                f"Выбрано {len(names)} моделей. Какое название оставить основным?\n"
                f"Количество записей просуммируется, статистика и отчёты обновятся.",
                names,
                warning_text=warn_txt,
                parent=self,
            )
            ok = dlg.exec() == QDialog.DialogCode.Accepted
            target = dlg.selected_name()
            if ok and target.strip():
                t_clean = target.strip()
                # Preserve existing model prices & price link from merged sources if target doesn't have them yet
                links = self._get_price_links()
                t_low = t_clean.lower()
                for src in names:
                    if src == t_clean:
                        continue
                    src_prices = self.config.get_model_part_prices(src)
                    if src_prices:
                        tgt_prices = self.config.get_model_part_prices(t_clean)
                        for pnm, vals in src_prices.items():
                            if pnm not in tgt_prices:
                                self.config.set_model_part_price(
                                    t_clean, pnm, int(vals.get("price") or 0), int(vals.get("cogs") or 0), autosave=False
                                )
                        self.config.delete_model_part_prices(src, autosave=False)
                    if src.lower() in links and t_low not in links:
                        links[t_low] = links.pop(src.lower())
                    else:
                        links.pop(src.lower(), None)
                self.config.set("model_price_links", links)

                self.cache_db.merge_models_into(t_clean, names)
                self._update_section_badges()
                self._populate_table()
                for r_i, r_obj in enumerate(self._current_rows):
                    if r_obj["name"].lower() == t_low:
                        self.table.selectRow(r_i)
                        break
                self.catalog_changed.emit()

    def _toggle_selected_models_type(self) -> None:
        sel = self._selected_row_dicts()
        if not sel or self._active_section != "models":
            return
        for r in sel:
            self.cache_db.upsert_model(r["name"], not bool(r.get("is_inkjet")))
        self._populate_table()
        self.catalog_changed.emit()
