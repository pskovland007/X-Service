from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, QSize, QStringListModel, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QCompleter,
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QWidget,
)

WEAR_LABELS = {
    0: "Не указано",
    3: "Отличное",
    2: "Хорошее",
    1: "Удовлетворительное",
}


def draw_wear_bars(
    painter: QPainter, x: int, y: int, wear: int, bar_w: int = 10, bar_h: int = 12, gap: int = 3
) -> None:
    """Draws the 3-bar resource scale (3=green, 2=amber, 1=red)."""
    if wear not in (1, 2, 3):
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    if wear == 3:
        fill_color = QColor("#1E8449")
        border_color = QColor("#145A32")
    elif wear == 2:
        fill_color = QColor("#F39C12")
        border_color = QColor("#B9770E")
    else:
        fill_color = QColor("#E74C3C")
        border_color = QColor("#A93226")

    empty_border = QColor("#BFC9CA")

    for i in range(3):
        bx = x + i * (bar_w + gap)
        rect = QRectF(bx, y, bar_w, bar_h)
        if i < wear:
            painter.setBrush(fill_color)
            painter.setPen(QPen(border_color, 1.1))
        else:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(empty_border, 1.1))
        painter.drawRoundedRect(rect, 2.2, 2.2)

    painter.restore()


def draw_comment_bubble(painter: QPainter, x: int, y: int, size: int = 18) -> None:
    """Draws the orange speech bubble with a crisp white exclamation mark."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    bubble_h = int(size * 0.80)
    rect = QRectF(x, y, size, bubble_h)
    fill = QColor("#F36F21")
    border = QColor("#C8520E")

    painter.setBrush(fill)
    painter.setPen(QPen(border, 1.0))
    painter.drawRoundedRect(rect, 4.0, 4.0)

    tail = QPolygonF(
        [
            QPointF(x + size * 0.25, y + bubble_h - 1),
            QPointF(x + size * 0.14, y + size),
            QPointF(x + size * 0.50, y + bubble_h - 1),
        ]
    )
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawPolygon(tail)

    painter.setPen(QColor("#FFFFFF"))
    font = QFont("Segoe UI", max(8, int(size * 0.56)), QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "!")

    painter.restore()


def draw_pending_dot(painter: QPainter, x: int, y: int, size: int = 14) -> None:
    """Draws a small amber clock/sync circle for rows queued offline."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rect = QRectF(x, y, size, size)
    painter.setBrush(QColor("#FEF5E7"))
    painter.setPen(QPen(QColor("#D68910"), 1.4))
    painter.drawEllipse(rect)
    cx = x + size / 2.0
    cy = y + size / 2.0
    painter.drawLine(QPointF(cx, cy), QPointF(cx, y + 3.2))
    painter.drawLine(QPointF(cx, cy), QPointF(x + size - 3.5, cy + 1.5))
    painter.restore()


def make_wear_icon(wear: int) -> QIcon:
    pix = QPixmap(42, 16)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    draw_wear_bars(p, 2, 2, wear, bar_w=10, bar_h=12, gap=3)
    p.end()
    return QIcon(pix)


def make_alert_icon(size: int = 18) -> QIcon:
    pix = QPixmap(size + 2, size + 2)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    draw_comment_bubble(p, 1, 1, size=size)
    p.end()
    return QIcon(pix)


def make_color_dot_icon(hex_color: str, size: int = 12) -> QIcon:
    pix = QPixmap(size + 2, size + 2)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QColor(hex_color))
    p.setPen(QPen(QColor("#566573"), 0.8))
    p.drawEllipse(1, 1, size, size)
    p.end()
    return QIcon(pix)


_BADGE_CACHE: Dict[Tuple[int, bool, bool], QIcon] = {}


def get_row_status_icon(wear: int, has_comment: bool, is_pending: bool = False) -> Optional[QIcon]:
    """
    Bulletproof cached QIcon for Qt.DecorationRole in table cells.
    Renders 3-bar wear indicator + orange '!' speech bubble + optional offline clock.
    """
    w_val = wear if wear in (1, 2, 3) else 0
    if w_val == 0 and not has_comment and not is_pending:
        return None

    key = (w_val, bool(has_comment), bool(is_pending))
    cached = _BADGE_CACHE.get(key)
    if cached is not None:
        return cached

    pix = QPixmap(86, 22)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    if w_val in (1, 2, 3):
        draw_wear_bars(p, 2, 5, w_val, bar_w=10, bar_h=12, gap=3)
    if has_comment:
        draw_comment_bubble(p, 44, 2, size=18)
    if is_pending:
        draw_pending_dot(p, 68, 4, size=14)
    p.end()

    icon = QIcon(pix)
    _BADGE_CACHE[key] = icon
    return icon


class SearchComboBox(QComboBox):
    """Editable QComboBox with reliable substring live-search autocomplete popup."""

    def __init__(self, placeholder: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        if self.lineEdit():
            self.lineEdit().setPlaceholderText(placeholder)

        self._items_model = QStringListModel([], self)
        self._completer = QCompleter(self._items_model, self)
        self._completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self._completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._completer.setMaxVisibleItems(12)
        self.setCompleter(self._completer)

        if self.lineEdit():
            self.lineEdit().textEdited.connect(self._on_text_edited)

    def _on_text_edited(self, text: str) -> None:
        if text.strip():
            self._completer.setCompletionPrefix(text)
            self._completer.complete()

    def set_items(self, items: List[str], keep_text: bool = True) -> None:
        cur = self.currentText() if keep_text else ""
        self.blockSignals(True)
        self.clear()
        self.addItems(items)
        self._items_model.setStringList(items)
        self.setEditText(cur)
        self.blockSignals(False)


class WearSelectorWidget(QWidget):
    """Compact 1-click selector for cartridge wear state using the 3-bar icons."""

    wear_changed = Signal(int)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        options = [
            (0, "—", "Не указывать износ"),
            (3, "Отличное", "Отличное состояние (3/3)"),
            (2, "Хорошее", "Хорошее состояние (2/3)"),
            (1, "Удовл.", "Удовлетворительное состояние (1/3)"),
        ]

        self._buttons = {}
        for wear_val, label, tip in options:
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setToolTip(tip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if wear_val in (1, 2, 3):
                btn.setIcon(make_wear_icon(wear_val))
                btn.setIconSize(QSize(40, 14))
            btn.setProperty("wearBtn", True)
            self._group.addButton(btn, wear_val)
            self._buttons[wear_val] = btn
            layout.addWidget(btn)

        self._buttons[0].setChecked(True)
        self._group.idClicked.connect(self.wear_changed.emit)

    def value(self) -> int:
        checked_id = self._group.checkedId()
        return checked_id if checked_id >= 0 else 0

    def set_value(self, wear: int) -> None:
        btn = self._buttons.get(wear, self._buttons[0])
        btn.setChecked(True)


def setup_persistent_header(
    header: QHeaderView,
    config,
    table_key: str,
    default_widths: List[int],
) -> None:
    """Makes all columns manually resizable and auto-saves widths to config.json."""
    col_count = len(default_widths)
    header.setStretchLastSection(False)
    for col in range(col_count):
        header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)

    saved = config.get_column_widths(table_key)
    widths = saved if len(saved) == col_count else default_widths
    for col, w in enumerate(widths):
        header.resizeSection(col, max(30, int(w)))

    debounce = QTimer(header)
    debounce.setSingleShot(True)
    debounce.setInterval(450)

    def _save_now() -> None:
        cur = [header.sectionSize(c) for c in range(col_count)]
        config.set_column_widths(table_key, cur)

    debounce.timeout.connect(_save_now)
    header.sectionResized.connect(lambda _idx, _old, _new: debounce.start())
