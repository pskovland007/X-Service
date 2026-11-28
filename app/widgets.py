import math
import re
from typing import Callable, List, Optional, Set

from PySide6.QtCore import QDate, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QIcon, QPainter, QPen, QPixmap, QPolygonF, QTextCharFormat
from PySide6.QtWidgets import (
    QApplication,
    QCalendarWidget,
    QCheckBox,
    QDateEdit,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

WEAR_LABELS = {
    0: "Не указано",
    3: "Отличное",
    2: "Хорошее",
    1: "Удовлетворительное",
}

FL_DISPLAY = "Физ. лицо"


def parse_flexible_date(date_str: str) -> Optional[QDate]:
    """Parses dd.MM.yyyy, d.M.yyyy, MM/dd/yyyy, M/d/yyyy, and yyyy-MM-dd."""
    s = (date_str or "").strip()
    if not s:
        return None

    # dd.MM.yyyy or dd.MM.yy
    m = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{2,4})$", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        qd = QDate(y, mo, d)
        return qd if qd.isValid() else None

    # MM/dd/yyyy (common US Google Sheets export format seen in archive sheets like 10/20/2026)
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$", s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        # If first number > 12, it's dd/MM/yyyy; otherwise standard Google MM/dd/yyyy
        if a > 12:
            qd = QDate(y, b, a)
        else:
            qd = QDate(y, a, b)
        return qd if qd.isValid() else None

    # yyyy-MM-dd
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        qd = QDate(y, mo, d)
        return qd if qd.isValid() else None

    return None


def _star_polygon(cx: float, cy: float, r_outer: float, r_inner: float) -> QPolygonF:
    pts = []
    for i in range(10):
        angle = math.radians(-90 + i * 36)
        r = r_outer if i % 2 == 0 else r_inner
        pts.append(QPointF(cx + r * math.cos(angle), cy + r * math.sin(angle)))
    return QPolygonF(pts)


def draw_wear_stars(
    painter: QPainter, x: int, y: int, wear: int, star_size: int = 16, gap: int = 4
) -> None:
    """Draws 3 crisp vector stars: 3 green / 2 yellow / 1 red."""
    if wear not in (1, 2, 3):
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    if wear == 3:
        fill_color = QColor("#229954")
        border_color = QColor("#145A32")
    elif wear == 2:
        fill_color = QColor("#F4C414")
        border_color = QColor("#B7950B")
    else:
        fill_color = QColor("#E74C3C")
        border_color = QColor("#A93226")

    empty_fill = QColor("#F2F4F4")
    empty_border = QColor("#BFC9CA")

    r_out = star_size / 2.0
    r_in = r_out * 0.44
    cy = y + r_out

    for i in range(3):
        cx = x + r_out + i * (star_size + gap)
        poly = _star_polygon(cx, cy, r_out, r_in)
        if i < wear:
            painter.setBrush(fill_color)
            painter.setPen(QPen(border_color, 1.1))
        else:
            painter.setBrush(empty_fill)
            painter.setPen(QPen(empty_border, 1.0))
        painter.drawPolygon(poly)

    painter.restore()


def draw_comment_bubble(painter: QPainter, x: int, y: int, size: int = 18) -> None:
    """Draws crisp orange speech bubble with white exclamation mark '!'."""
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


def draw_pending_clock(painter: QPainter, x: int, y: int, size: int = 14) -> None:
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rect = QRectF(x, y, size, size)
    painter.setBrush(QColor("#FEF5E7"))
    painter.setPen(QPen(QColor("#D68910"), 1.3))
    painter.drawEllipse(rect)
    cx = x + size / 2.0
    cy = y + size / 2.0
    painter.drawLine(QPointF(cx, cy), QPointF(cx, y + 3.0))
    painter.drawLine(QPointF(cx, cy), QPointF(x + size - 3.2, cy + 1.5))
    painter.restore()


def make_stars_icon(wear: int, star_size: int = 15, gap: int = 3) -> QIcon:
    w = 3 * star_size + 2 * gap + 4
    h = star_size + 4
    pix = QPixmap(w, h)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    draw_wear_stars(p, 2, 2, wear, star_size=star_size, gap=gap)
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


class WearStarsDelegate(QStyledItemDelegate):
    """Paints large, crisp 3-star wear indicator directly in table cells."""

    WEAR_ROLE = Qt.ItemDataRole.UserRole + 20
    PENDING_ROLE = Qt.ItemDataRole.UserRole + 22

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

        wear = int(index.data(self.WEAR_ROLE) or 0)
        pending = bool(index.data(self.PENDING_ROLE))

        r = opt.rect
        star_size = 15
        gap = 3
        total_w = 3 * star_size + 2 * gap
        start_x = r.x() + 8
        start_y = r.y() + (r.height() - star_size) // 2

        if wear in (1, 2, 3):
            draw_wear_stars(painter, start_x, start_y, wear, star_size=star_size, gap=gap)

        if pending:
            px = start_x + total_w + 8
            py = r.y() + (r.height() - 14) // 2
            draw_pending_clock(painter, px, py, size=14)

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        return QSize(88, 28)


class CartridgeAlertDelegate(QStyledItemDelegate):
    """Paints cartridge model name with an orange '!' speech bubble right next to it if comment exists."""

    COMMENT_ROLE = Qt.ItemDataRole.UserRole + 21

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        comment = str(index.data(self.COMMENT_ROLE) or "").strip()

        if not comment:
            super().paint(painter, option, index)
            return

        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

        painter.save()
        r = opt.rect
        badge_size = 18
        pad_left = 6
        pad_right = 6
        avail_text_w = max(20, r.width() - pad_left - pad_right - badge_size - 6)

        fm = QFontMetrics(opt.font)
        elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, avail_text_w)

        if opt.state & QStyle.StateFlag.State_Selected:
            painter.setPen(opt.palette.highlightedText().color())
        else:
            painter.setPen(opt.palette.text().color())
        painter.setFont(opt.font)

        text_rect = QRect(r.x() + pad_left, r.y(), avail_text_w, r.height())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

        drawn_w = min(avail_text_w, fm.horizontalAdvance(elided))
        badge_x = r.x() + pad_left + drawn_w + 6
        badge_y = r.y() + (r.height() - badge_size) // 2
        draw_comment_bubble(painter, badge_x, badge_y, size=badge_size)
        painter.restore()


class StarWearSelector(QWidget):
    """3 star buttons only (green / yellow / red) with no dash and no text labels. Re-click unchecks."""

    wear_changed = Signal(int)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self._value = 0
        self._buttons = {}

        specs = [
            (3, "Отличное (3 звёздочки — нажмите повторно для снятия)"),
            (2, "Хорошее (2 звёздочки — нажмите повторно для снятия)"),
            (1, "Удовлетворительное (1 звёздочка — нажмите повторно для снятия)"),
        ]

        for val, tip in specs:
            btn = QPushButton()
            btn.setCheckable(True)
            btn.setToolTip(tip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setIcon(make_stars_icon(val, star_size=15, gap=3))
            btn.setIconSize(QSize(56, 19))
            btn.setFixedHeight(28)
            btn.setProperty("starBtn", True)
            btn.clicked.connect(lambda checked, v=val: self._on_btn_clicked(v, checked))
            self._buttons[val] = btn
            layout.addWidget(btn)

    def buttons_in_order(self) -> List[QPushButton]:
        return [self._buttons[3], self._buttons[2], self._buttons[1]]

    def _on_btn_clicked(self, val: int, checked: bool) -> None:
        if checked:
            self._value = val
            for v, b in self._buttons.items():
                if v != val:
                    b.setChecked(False)
        else:
            self._value = 0
        self.wear_changed.emit(self._value)

    def value(self) -> int:
        return self._value

    def set_value(self, wear: int) -> None:
        self._value = wear if wear in (1, 2, 3) else 0
        for v, b in self._buttons.items():
            b.setChecked(v == self._value)


class FlowLayout(QLayout):
    """Compact left-to-right wrapping layout for checkboxes without wasted empty gaps."""

    def __init__(self, parent: Optional[QWidget] = None, margin: int = 4, h_spacing: int = 10, v_spacing: int = 4):
        super().__init__(parent)
        self.setContentsMargins(margin, margin, margin, margin)
        self._h_space = h_spacing
        self._v_space = v_spacing
        self._items = []

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        m = self.contentsMargins()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = eff.x()
        y = eff.y()
        line_h = 0

        for item in self._items:
            hint = item.sizeHint()
            next_x = x + hint.width() + self._h_space
            if next_x - self._h_space > eff.right() and line_h > 0:
                x = eff.x()
                y = y + line_h + self._v_space
                next_x = x + hint.width() + self._h_space
                line_h = 0

            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))

            x = next_x
            line_h = max(line_h, hint.height())

        return y + line_h - rect.y() + m.bottom()


class RepairPopupButton(QPushButton):
    """
    Floating popup button for Repair checkboxes.
    Floats OVER the table (Qt.WindowType.Popup) so opening/closing NEVER shifts the table layout!
    """

    add_part_requested = Signal()
    selection_changed = Signal()

    def __init__(self, title: str = "Ремонт", parent: Optional[QWidget] = None):
        super().__init__(f"{title} ▾", parent)
        self._base_title = title
        self._checkboxes: List[QCheckBox] = []
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("repairMenuBtn", True)

        self._popup = QFrame(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self._popup.setObjectName("FloatingPopup")
        self._popup.setStyleSheet(
            """
            QFrame#FloatingPopup {
                background-color: #FFFFFF;
                border: 1.5px solid #198744;
                border-radius: 7px;
            }
            """
        )
        self._popup_lay = QVBoxLayout(self._popup)
        self._popup_lay.setContentsMargins(10, 8, 10, 8)
        self._popup_lay.setSpacing(6)

        self._grid_host = QWidget()
        self._flow = FlowLayout(self._grid_host, margin=2, h_spacing=12, v_spacing=6)
        self._popup_lay.addWidget(self._grid_host)

        bottom_row = QHBoxLayout()
        bottom_row.setContentsMargins(0, 2, 0, 0)
        self._btn_add_part = QPushButton("+ Добавить деталь")
        self._btn_add_part.setProperty("smallBtn", True)
        self._btn_add_part.clicked.connect(self._on_add_part)
        self._btn_clear = QPushButton("Сбросить")
        self._btn_clear.setProperty("smallBtn", True)
        self._btn_clear.clicked.connect(self.clear_selection)
        bottom_row.addWidget(self._btn_add_part)
        bottom_row.addStretch()
        bottom_row.addWidget(self._btn_clear)
        self._popup_lay.addLayout(bottom_row)

        self.clicked.connect(self._toggle_popup)

    def set_parts(self, parts: List[str], keep_checked: bool = True) -> None:
        prev = {cb.text().lower() for cb in self._checkboxes if cb.isChecked()} if keep_checked else set()
        while self._flow.count():
            item = self._flow.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._checkboxes.clear()

        for name in parts:
            clean = str(name or "").strip()
            if not clean:
                continue
            cb = QCheckBox(clean)
            if clean.lower() in prev:
                cb.setChecked(True)
            cb.toggled.connect(self._on_cb_toggled)
            self._checkboxes.append(cb)
            self._flow.addWidget(cb)

        self._update_button_label()

    def selected_parts(self) -> List[str]:
        return [cb.text() for cb in self._checkboxes if cb.isChecked()]

    def set_selected_parts(self, names: List[str]) -> None:
        target_low = {str(n).strip().lower() for n in names}
        for cb in self._checkboxes:
            cb.blockSignals(True)
            cb.setChecked(cb.text().lower() in target_low)
            cb.blockSignals(False)
        self._update_button_label()

    def check_by_name(self, name: str) -> None:
        low = (name or "").strip().lower()
        for cb in self._checkboxes:
            if cb.text().lower() == low:
                cb.setChecked(True)
                break
        self._update_button_label()

    def clear_selection(self) -> None:
        for cb in self._checkboxes:
            cb.blockSignals(True)
            cb.setChecked(False)
            cb.blockSignals(False)
        self._update_button_label()
        self.selection_changed.emit()

    def _on_cb_toggled(self, _checked: bool) -> None:
        self._update_button_label()
        self.selection_changed.emit()

    def _on_add_part(self) -> None:
        self._popup.hide()
        self.add_part_requested.emit()

    def _update_button_label(self) -> None:
        cnt = len(self.selected_parts())
        if cnt > 0:
            self.setText(f"{self._base_title} ({cnt}) ▾")
            self.setStyleSheet(
                "QPushButton { background-color: #EAFAF1; color: #145A32; border: 1.5px solid #198744; font-weight: 700; }"
                "QPushButton:hover { background-color: #D4EFDF; }"
            )
            self.setToolTip("Выбрано: " + ", ".join(self.selected_parts()))
        else:
            self.setText(f"{self._base_title} ▾")
            self.setStyleSheet("")
            self.setToolTip("Открыть список работ по ремонту (не смещает таблицу)")

    def _toggle_popup(self) -> None:
        if self._popup.isVisible():
            self._popup.hide()
            return
        popup_w = 370
        self._grid_host.setFixedWidth(popup_w - 22)
        h_needed = self._flow.heightForWidth(popup_w - 22) + 56
        pos = self.mapToGlobal(QPoint(0, self.height() + 3))
        # Keep popup inside screen right edge
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            if pos.x() + popup_w > avail.right():
                pos.setX(max(avail.left() + 4, avail.right() - popup_w - 4))
        self._popup.setGeometry(pos.x(), pos.y(), popup_w, max(96, h_needed))
        self._popup.show()


class CalendarJumpButton(QPushButton):
    """Compact calendar popup button for jumping directly to any day in the sheet."""

    date_selected = Signal(QDate)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__("📅 Календарь", parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Открыть календарь и перейти к выбранному дню")

        self._popup = QFrame(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self._popup.setObjectName("CalPopup")
        self._popup.setStyleSheet(
            "QFrame#CalPopup { background: #FFFFFF; border: 1.5px solid #198744; border-radius: 7px; }"
        )
        p_lay = QVBoxLayout(self._popup)
        p_lay.setContentsMargins(6, 6, 6, 6)
        p_lay.setSpacing(4)

        self._cal = QCalendarWidget()
        self._cal.setGridVisible(True)
        self._cal.setFirstDayOfWeek(Qt.DayOfWeek.Monday)
        self._cal.clicked.connect(self._on_date_clicked)
        p_lay.addWidget(self._cal)

        self._highlighted_dates: Set[QDate] = set()
        self._latest_date: Optional[QDate] = None
        self.clicked.connect(self._toggle_popup)

    def set_available_dates(self, date_strings: List[str]) -> None:
        # Clear previous highlights
        default_fmt = QTextCharFormat()
        for old_d in self._highlighted_dates:
            self._cal.setDateTextFormat(old_d, default_fmt)
        self._highlighted_dates.clear()

        hl_fmt = QTextCharFormat()
        hl_fmt.setBackground(QBrush(QColor("#D4EFDF")))
        hl_fmt.setForeground(QBrush(QColor("#145A32")))
        hl_fmt.setFontWeight(QFont.Weight.Bold)

        latest: Optional[QDate] = None
        for ds in date_strings:
            qd = parse_flexible_date(ds)
            if qd and qd.isValid():
                self._highlighted_dates.add(qd)
                self._cal.setDateTextFormat(qd, hl_fmt)
                if latest is None or qd > latest:
                    latest = qd

        self._latest_date = latest
        if latest is not None:
            self._cal.setSelectedDate(latest)
            self._cal.setCurrentPage(latest.year(), latest.month())

    def _toggle_popup(self) -> None:
        if self._popup.isVisible():
            self._popup.hide()
            return
        if self._latest_date is not None:
            self._cal.setCurrentPage(self._latest_date.year(), self._latest_date.month())
        pos = self.mapToGlobal(QPoint(0, self.height() + 3))
        self._popup.adjustSize()
        self._popup.move(pos)
        self._popup.show()

    def _on_date_clicked(self, qdate: QDate) -> None:
        self._popup.hide()
        self.setText(f"📅 {qdate.toString('dd.MM.yyyy')}")
        self.date_selected.emit(qdate)

    def reset_label(self) -> None:
        self.setText("📅 Календарь")


class InlineNumberPopup(QFrame):
    """Tiny floating popup over a table '№' cell: type manually or press '+ Новый №'."""

    number_confirmed = Signal(str)

    def __init__(self, initial_num: str, grab_new_number_cb: Callable[[], Optional[int]], parent=None):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self._grab_cb = grab_new_number_cb
        self.setObjectName("InlineNumPopup")
        self.setStyleSheet(
            "QFrame#InlineNumPopup { background: #FFFFFF; border: 1.5px solid #198744; border-radius: 6px; }"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 5, 6, 5)
        lay.setSpacing(5)

        self.edit = QLineEdit(initial_num or "")
        self.edit.setPlaceholderText("№ картриджа")
        self.edit.setFixedWidth(96)
        self.edit.returnPressed.connect(self._accept_manual)

        btn_new = QPushButton("+ Новый №")
        btn_new.setObjectName("AccentSecondaryBtn")
        btn_new.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_new.clicked.connect(self._use_new_number)

        btn_ok = QPushButton("✓")
        btn_ok.setObjectName("PrimaryBtn")
        btn_ok.setFixedWidth(30)
        btn_ok.clicked.connect(self._accept_manual)

        lay.addWidget(self.edit)
        lay.addWidget(btn_new)
        lay.addWidget(btn_ok)

    def show_at(self, global_pos: QPoint) -> None:
        self.adjustSize()
        self.move(global_pos)
        self.show()
        self.edit.setFocus()
        self.edit.selectAll()

    def _accept_manual(self) -> None:
        val = self.edit.text().strip()
        self.hide()
        self.number_confirmed.emit(val)

    def _use_new_number(self) -> None:
        num = self._grab_cb()
        if num is not None:
            self.hide()
            self.number_confirmed.emit(str(num))


class LiveSearchBox(QWidget):
    """
    Live-search input with pinned top items (e.g. 'Физ. лицо'),
    popularity-ordered substring filtering, and optional select-all on focus/click.
    """

    textChanged = Signal(str)
    itemSelected = Signal(str)

    def __init__(
        self,
        placeholder: str = "",
        pinned_items: Optional[List[str]] = None,
        select_all_on_focus: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._pinned: List[str] = list(pinned_items or [])
        self._all_items: List[str] = []
        self._select_all_on_focus: bool = select_all_on_focus

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.line_edit = QLineEdit()
        self.line_edit.setPlaceholderText(placeholder)
        self.line_edit.setObjectName("LiveSearchEdit")

        self.drop_btn = QPushButton("▼")
        self.drop_btn.setObjectName("LiveSearchBtn")
        self.drop_btn.setFixedWidth(26)
        self.drop_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.drop_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        lay.addWidget(self.line_edit, 1)
        lay.addWidget(self.drop_btn)

        self.popup = QListWidget(None)
        self.popup.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.popup.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.popup.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.popup.setStyleSheet(
            """
            QListWidget {
                background: #FFFFFF;
                border: 1.5px solid #198744;
                border-radius: 5px;
                padding: 2px;
                font-size: 10pt;
            }
            QListWidget::item {
                padding: 5px 8px;
                border-radius: 3px;
            }
            QListWidget::item:selected, QListWidget::item:hover {
                background: #D4EFDF;
                color: #145A32;
            }
            """
        )

        self.line_edit.textEdited.connect(self._on_user_edited)
        self.line_edit.textChanged.connect(self.textChanged.emit)
        self.drop_btn.clicked.connect(self._toggle_full_popup)
        self.popup.itemClicked.connect(self._on_popup_item_clicked)
        self.line_edit.installEventFilter(self)

        self.setFocusProxy(self.line_edit)

    def set_items(self, items: List[str], keep_text: bool = True) -> None:
        pinned_low = {p.lower() for p in self._pinned}
        cleaned = []
        seen = set()
        for it in items:
            s = str(it or "").strip()
            if s and s.lower() not in pinned_low and s.lower() not in seen:
                seen.add(s.lower())
                cleaned.append(s)
        self._all_items = cleaned
        if not keep_text:
            self.setText("")

    def text(self) -> str:
        return self.line_edit.text()

    def setText(self, text: str) -> None:
        self.line_edit.setText(text or "")

    def clear(self) -> None:
        self.line_edit.clear()

    def _on_user_edited(self, text: str) -> None:
        self._populate_and_show(query=text, show_all=False)

    def _toggle_full_popup(self) -> None:
        if self.popup.isVisible():
            self.popup.hide()
            return
        self.line_edit.setFocus()
        self._populate_and_show(query="", show_all=True)

    def _populate_and_show(self, query: str, show_all: bool) -> None:
        q = (query or "").strip().lower()
        self.popup.clear()

        matches: List[tuple] = []
        if show_all or not q:
            for p in self._pinned:
                matches.append((p, True))
            for it in self._all_items[:80]:
                matches.append((it, False))
        else:
            for p in self._pinned:
                if q in p.lower() or ("физ" in p.lower() and q in ("фл", "физ", "физ.", "физлицо")):
                    matches.append((p, True))

            # Strictly preserve popularity order (self._all_items is sorted by total DB frequency DESC!)
            # Put exact match first if any, then ALL matching items in popularity order!
            exact = []
            popular_matches = []
            for it in self._all_items:
                low = it.lower()
                if low == q:
                    exact.append((it, False))
                elif q in low:
                    popular_matches.append((it, False))
                if len(exact) + len(popular_matches) >= 60:
                    break
            matches.extend(exact)
            matches.extend(popular_matches)

        if not matches:
            self.popup.hide()
            return

        for txt, is_pin in matches:
            item = QListWidgetItem(txt)
            if is_pin:
                f = item.font()
                f.setBold(True)
                item.setFont(f)
                item.setForeground(QColor("#145A32"))
            self.popup.addItem(item)

        self.popup.setCurrentRow(0)
        row_h = max(26, self.popup.sizeHintForRow(0))
        vis_rows = min(10, len(matches))
        pop_h = vis_rows * row_h + 10
        pop_w = max(self.width(), 240)
        pos = self.mapToGlobal(QPoint(0, self.height() + 2))
        self.popup.setGeometry(pos.x(), pos.y(), pop_w, pop_h)
        self.popup.show()

    def _on_popup_item_clicked(self, item: QListWidgetItem) -> None:
        if item:
            val = item.text()
            self.line_edit.setText(val)
            self.popup.hide()
            self.itemSelected.emit(val)

    def hide_popup(self) -> None:
        if self.popup.isVisible():
            self.popup.hide()

    def eventFilter(self, obj, event) -> bool:
        if obj is self.line_edit:
            etype = event.type()
            if etype == QEvent.Type.FocusIn and self._select_all_on_focus:
                if self.line_edit.text():
                    QTimer.singleShot(0, self.line_edit.selectAll)
            elif etype == QEvent.Type.KeyPress:
                key = event.key()
                if key == Qt.Key.Key_Down:
                    if not self.popup.isVisible():
                        self._populate_and_show(
                            query=self.line_edit.text(),
                            show_all=(not self.line_edit.text().strip()),
                        )
                    else:
                        nxt = min(self.popup.count() - 1, self.popup.currentRow() + 1)
                        self.popup.setCurrentRow(nxt)
                    return True
                if key == Qt.Key.Key_Up and self.popup.isVisible():
                    prv = max(0, self.popup.currentRow() - 1)
                    self.popup.setCurrentRow(prv)
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.popup.isVisible():
                    cur = self.popup.currentItem()
                    if cur:
                        self._on_popup_item_clicked(cur)
                        return True
                if key == Qt.Key.Key_Escape and self.popup.isVisible():
                    self.popup.hide()
                    return True
            elif etype == QEvent.Type.FocusOut:
                QTimer.singleShot(140, self._hide_if_unfocused)
        return super().eventFilter(obj, event)

    def _hide_if_unfocused(self) -> None:
        if not self.line_edit.hasFocus():
            self.popup.hide()


class ArrowTabNavigator(QObject):
    """Allows Left/Right arrows (alongside Tab/Shift+Tab) to move smoothly between form controls."""

    def __init__(self, widgets: List[QWidget], parent: Optional[QObject] = None):
        super().__init__(parent)
        self._widgets = widgets
        for w in widgets:
            target = w.line_edit if isinstance(w, LiveSearchBox) else w
            target.installEventFilter(self)

    def _resolve_index(self, obj) -> int:
        for idx, w in enumerate(self._widgets):
            target = w.line_edit if isinstance(w, LiveSearchBox) else w
            if obj is target or obj is w:
                return idx
        return -1

    def _move(self, start_idx: int, step: int) -> bool:
        n = len(self._widgets)
        for offset in range(1, n):
            cand = self._widgets[(start_idx + offset * step) % n]
            target = cand.line_edit if isinstance(cand, LiveSearchBox) else cand
            if cand.isVisible() and cand.isEnabled() and target.isVisible() and target.isEnabled():
                target.setFocus()
                if isinstance(target, QLineEdit):
                    target.selectAll()
                return True
        return False

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                idx = self._resolve_index(obj)
                if idx < 0:
                    return False

                if isinstance(obj, QLineEdit):
                    txt = obj.text()
                    pos = obj.cursorPosition()
                    all_sel = bool(txt) and obj.selectedText() == txt
                    if key == Qt.Key.Key_Right:
                        if txt and pos < len(txt) and not all_sel:
                            return False
                        return self._move(idx, +1)
                    if key == Qt.Key.Key_Left:
                        if txt and pos > 0 and not all_sel:
                            return False
                        return self._move(idx, -1)

                if isinstance(obj, QDateEdit):
                    return False

                return self._move(idx, +1 if key == Qt.Key.Key_Right else -1)
        return super().eventFilter(obj, event)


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
