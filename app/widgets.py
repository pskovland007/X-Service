from typing import List, Optional

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QCompleter,
    QHBoxLayout,
    QPushButton,
    QStyledItemDelegate,
    QStyleOptionViewItem,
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
    painter.setRenderHint(QPainter.Antialiasing, True)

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
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(empty_border, 1.1))
        painter.drawRoundedRect(rect, 2.2, 2.2)

    painter.restore()


def draw_comment_bubble(painter: QPainter, x: int, y: int, size: int = 18) -> None:
    """Draws the orange speech bubble with a crisp white exclamation mark."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)

    bubble_h = int(size * 0.82)
    rect = QRectF(x, y, size, bubble_h)
    fill = QColor("#F36F21")
    border = QColor("#C8520E")

    painter.setBrush(fill)
    painter.setPen(QPen(border, 1.0))
    painter.drawRoundedRect(rect, 4.0, 4.0)

    tail = QPolygonF(
        [
            QPointF(x + size * 0.25, y + bubble_h - 1),
            QPointF(x + size * 0.16, y + size),
            QPointF(x + size * 0.48, y + bubble_h - 1),
        ]
    )
    painter.setPen(Qt.NoPen)
    painter.drawPolygon(tail)

    painter.setPen(QColor("#FFFFFF"))
    font = QFont("Segoe UI", max(8, int(size * 0.56)), QFont.Bold)
    painter.setFont(font)
    painter.drawText(rect, Qt.AlignCenter, "!")

    painter.restore()


def make_wear_icon(wear: int) -> QIcon:
    pix = QPixmap(42, 16)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    draw_wear_bars(p, 2, 2, wear, bar_w=10, bar_h=12, gap=3)
    p.end()
    return QIcon(pix)


def make_alert_icon(size: int = 18) -> QIcon:
    pix = QPixmap(size + 2, size + 2)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    draw_comment_bubble(p, 1, 1, size=size)
    p.end()
    return QIcon(pix)


class StatusBadgeDelegate(QStyledItemDelegate):
    """Table delegate rendering 3-bar wear indicator + orange '!' speech bubble."""

    WEAR_ROLE = Qt.UserRole + 10
    COMMENT_ROLE = Qt.UserRole + 11

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        self.initStyleOption(option, index)
        style = option.widget.style() if option.widget else None
        if style:
            option.text = ""
            style.drawControl(style.CE_ItemViewItem, option, painter, option.widget)

        wear = int(index.data(self.WEAR_ROLE) or 0)
        comment = str(index.data(self.COMMENT_ROLE) or "").strip()

        rect: QRect = option.rect
        cy = rect.y() + (rect.height() - 12) // 2
        cur_x = rect.x() + 8

        if wear in (1, 2, 3):
            draw_wear_bars(painter, cur_x, cy, wear, bar_w=10, bar_h=12, gap=3)
        cur_x += 44

        if comment:
            by = rect.y() + (rect.height() - 18) // 2
            draw_comment_bubble(painter, cur_x, by, size=18)

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        return QSize(82, 26)


class SearchComboBox(QComboBox):
    """Editable QComboBox with substring live-search autocomplete."""

    def __init__(self, placeholder: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        if self.lineEdit():
            self.lineEdit().setPlaceholderText(placeholder)

        completer = QCompleter(self.model(), self)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        completer.setCompletionMode(QCompleter.PopupCompletion)
        self.setCompleter(completer)

    def set_items(self, items: List[str], keep_text: bool = True) -> None:
        cur = self.currentText() if keep_text else ""
        self.blockSignals(True)
        self.clear()
        self.addItems(items)
        self.setEditText(cur)
        self.blockSignals(False)
        if self.completer():
            self.completer().setModel(self.model())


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
            btn.setCursor(Qt.PointingHandCursor)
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
