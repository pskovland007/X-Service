import math
from typing import Any, Callable, Dict, List, Optional, Set

from PySide6.QtCore import QDate, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
    QTextCharFormat,
)
from PySide6.QtWidgets import (
    QApplication,
    QCalendarWidget,
    QCheckBox,
    QDateEdit,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from app.date_utils import parse_date_tuple

WEAR_LABELS = {
    0: "Не указано",
    3: "Отличное",
    2: "Хорошее",
    1: "Удовлетворительное",
}

FL_DISPLAY = "Физ. лицо"

# Custom data roles used across EmployeeTableModel and GlobalSearchModel
ROLE_WEAR = Qt.ItemDataRole.UserRole + 20
ROLE_COMMENT = Qt.ItemDataRole.UserRole + 21
ROLE_PENDING = Qt.ItemDataRole.UserRole + 22
ROLE_IS_NEW_DAY = Qt.ItemDataRole.UserRole + 23
ROLE_IS_NEW_CLIENT = Qt.ItemDataRole.UserRole + 24
ROLE_IS_END_CLIENT = Qt.ItemDataRole.UserRole + 25
ROLE_CLIENT_GROUP_PARITY = Qt.ItemDataRole.UserRole + 26
ROLE_IS_BILLED = Qt.ItemDataRole.UserRole + 27


def parse_flexible_date(date_str: str) -> Optional[QDate]:
    parsed = parse_date_tuple(date_str)
    if not parsed:
        return None
    y, mo, d = parsed
    qd = QDate(y, mo, d)
    return qd if qd.isValid() else None


def _star_polygon(cx: float, cy: float, r_outer: float, r_inner: float) -> QPolygonF:
    pts = []
    for i in range(10):
        angle = math.radians(-90 + i * 36)
        r = r_outer if i % 2 == 0 else r_inner
        pts.append(QPointF(cx + r * math.cos(angle), cy + r * math.sin(angle)))
    return QPolygonF(pts)


def draw_wear_stars(
    painter: QPainter, x: int, y: int, wear: int, star_size: int = 15, gap: int = 3
) -> None:
    """Draws 3 calm, pastel-toned vector stars: sage green / soft honey / muted coral."""
    if wear not in (1, 2, 3):
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    if wear == 3:
        fill_color = QColor("#74B48C")
        border_color = QColor("#56936D")
    elif wear == 2:
        fill_color = QColor("#E6C465")
        border_color = QColor("#C29E42")
    else:
        fill_color = QColor("#DE7F75")
        border_color = QColor("#BA5D53")

    empty_fill = QColor("#F5F6F7")
    empty_border = QColor("#D2D7D9")

    r_out = star_size / 2.0
    r_in = r_out * 0.44
    cy = y + r_out

    for i in range(3):
        cx = x + r_out + i * (star_size + gap)
        poly = _star_polygon(cx, cy, r_out, r_in)
        if i < wear:
            painter.setBrush(fill_color)
            painter.setPen(QPen(border_color, 1.0))
        else:
            painter.setBrush(empty_fill)
            painter.setPen(QPen(empty_border, 0.95))
        painter.drawPolygon(poly)

    painter.restore()


def draw_comment_bubble(painter: QPainter, x: int, y: int, size: int = 18) -> None:
    """Draws crisp orange speech bubble with white exclamation mark '!'."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    bubble_h = int(size * 0.80)
    rect = QRectF(x, y, size, bubble_h)
    fill = QColor("#EE8540")
    border = QColor("#CC6824")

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


def draw_pending_clock(painter: QPainter, x: int, y: int, size: int = 13) -> None:
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rect = QRectF(x, y, size, size)
    painter.setBrush(QColor("#FEF5E7"))
    painter.setPen(QPen(QColor("#D68910"), 1.2))
    painter.drawEllipse(rect)
    cx = x + size / 2.0
    cy = y + size / 2.0
    painter.drawLine(QPointF(cx, cy), QPointF(cx, y + 3.0))
    painter.drawLine(QPointF(cx, cy), QPointF(x + size - 3.0, cy + 1.5))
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


def make_gear_icon(color_hex: str = "#FFFFFF", size: int = 16) -> QIcon:
    """Draws a crisp vector gear icon for the table header settings button."""
    S = size * 2
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    cx = cy = S / 2.0
    col = QColor(color_hex)

    # 8 gear teeth
    p.setBrush(col)
    p.setPen(Qt.PenStyle.NoPen)
    for i in range(8):
        p.save()
        p.translate(cx, cy)
        p.rotate(i * 45)
        p.drawRoundedRect(QRectF(-2.6, -S * 0.44, 5.2, S * 0.88), 1.5, 1.5)
        p.restore()

    # Main wheel body
    p.drawEllipse(QPointF(cx, cy), S * 0.32, S * 0.32)

    # Transparent center hole
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
    p.drawEllipse(QPointF(cx, cy), S * 0.14, S * 0.14)
    p.end()

    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


class StyledTableDelegate(QStyledItemDelegate):
    """
    Unified custom delegate for all cells in EmployeeTable and GlobalSearchTable:
    - Clean day gap band on first row of a new day (when prefs['day_gap'] is True)
    - Client batch separation: 'line' (Var 1), 'blocks' (Var 2), 'rail' (Var 3), or 'none'
    - Configurable grid lines: 'both', 'horizontal', 'none'
    - Pastel 3-star wear icons in wear_col
    - Orange '!' comment bubble next to cartridge name in cart_col
    - Green billing fill (#92D050) on client_col
    """

    DAY_GAP_PX = 9

    def __init__(
        self,
        client_col: int,
        cart_col: int,
        wear_col: int,
        palette_cfg: Dict[str, str],
        prefs: Dict[str, Any],
        parent=None,
    ):
        super().__init__(parent)
        self.client_col = client_col
        self.cart_col = cart_col
        self.wear_col = wear_col
        self.palette_cfg = palette_cfg
        self.prefs = prefs

    def set_prefs(self, prefs: Dict[str, Any]) -> None:
        self.prefs = prefs

    def _effective_day_gap(self, index) -> int:
        if not self.prefs.get("day_gap", True):
            return 0
        if index.row() > 0 and bool(index.data(ROLE_IS_NEW_DAY)):
            return self.DAY_GAP_PX
        return 0

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        col = index.column()
        is_selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        day_gap = self._effective_day_gap(index)
        is_new_client = bool(index.data(ROLE_IS_NEW_CLIENT))
        is_end_client = bool(index.data(ROLE_IS_END_CLIENT))
        parity = int(index.data(ROLE_CLIENT_GROUP_PARITY) or 0)
        is_billed = bool(index.data(ROLE_IS_BILLED))
        client_sep = str(self.prefs.get("client_sep", "line"))
        grid_style = str(self.prefs.get("grid_style", "horizontal"))

        r = opt.rect
        content_rect = QRect(r.x(), r.y() + day_gap, r.width(), max(1, r.height() - day_gap))

        painter.save()

        # 1. Paint day-gap band at top of first row of a new day
        if day_gap > 0:
            gap_rect = QRect(r.x(), r.y(), r.width(), day_gap)
            painter.fillRect(gap_rect, QColor(self.palette_cfg.get("bg", "#EEF3F6")))
            painter.setPen(QPen(QColor(self.palette_cfg.get("border", "#CBD5DC")), 1.0))
            painter.drawLine(r.left(), r.top(), r.right(), r.top())
            painter.drawLine(r.left(), r.top() + day_gap - 1, r.right(), r.top() + day_gap - 1)

        # 2. Paint cell background
        if is_selected:
            bg_col = QColor(self.palette_cfg.get("selection", "#D4EFDF"))
        elif col == self.client_col and is_billed:
            bg_col = QColor("#92D050")
        elif client_sep == "blocks":
            bg_col = QColor(self.palette_cfg.get("card", "#F4F9FC")) if (parity % 2 == 1) else QColor("#FFFFFF")
        else:
            bg_col = QColor("#FFFFFF")

        painter.fillRect(content_rect, bg_col)

        # 3. Variant 3: Soft vertical rail along left edge of client column
        if client_sep == "rail" and col == self.client_col and not is_billed:
            rail_col = QColor(self.palette_cfg.get("border", "#AED6F1"))
            if parity % 2 == 1:
                rail_col = QColor(self.palette_cfg.get("dot", "#7FB3D5"))
                rail_col.setAlpha(155)
            top_pad = 3 if is_new_client else 0
            bot_pad = 3 if is_end_client else 0
            rail_rect = QRectF(
                content_rect.x() + 2,
                content_rect.y() + top_pad,
                3.2,
                max(2, content_rect.height() - top_pad - bot_pad),
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(rail_col)
            painter.drawRoundedRect(rail_rect, 1.5, 1.5)

        # 4. Grid lines + Variant 1 client separator line
        faint_grid = QColor("#EDF0F2")
        if grid_style == "both":
            painter.setPen(QPen(faint_grid, 1.0))
            painter.drawLine(content_rect.right(), content_rect.top(), content_rect.right(), content_rect.bottom())
            painter.drawLine(content_rect.left(), content_rect.bottom(), content_rect.right(), content_rect.bottom())
        elif grid_style == "horizontal":
            painter.setPen(QPen(faint_grid, 1.0))
            painter.drawLine(content_rect.left(), content_rect.bottom(), content_rect.right(), content_rect.bottom())

        if client_sep == "line" and is_new_client and day_gap == 0 and index.row() > 0:
            sep_col = QColor(self.palette_cfg.get("border", "#C5D0D8"))
            painter.setPen(QPen(sep_col, 1.2))
            painter.drawLine(content_rect.left(), content_rect.top(), content_rect.right(), content_rect.top())

        # 5. Paint cell foreground content
        text_color = (
            QColor(self.palette_cfg.get("selection_text", "#145A32"))
            if is_selected
            else (opt.palette.text().color())
        )
        fg_data = index.data(Qt.ItemDataRole.ForegroundRole)
        if not is_selected and isinstance(fg_data, QBrush):
            text_color = fg_data.color()

        painter.setFont(opt.font)
        painter.setPen(text_color)

        if col == self.wear_col:
            wear = int(index.data(ROLE_WEAR) or 0)
            pending = bool(index.data(ROLE_PENDING))
            scale = max(0.85, min(1.4, float(self.prefs.get("scale_pct", 100)) / 100.0))
            star_sz = max(12, int(round(15 * scale)))
            gap = 3
            total_w = 3 * star_sz + 2 * gap

            align_str = str((self.prefs.get("alignments") or {}).get(str(col), "center"))
            if align_str == "left":
                sx = content_rect.x() + 8
            elif align_str == "right":
                sx = content_rect.right() - total_w - (22 if pending else 8)
            else:
                sx = content_rect.x() + max(6, (content_rect.width() - total_w) // 2)

            sy = content_rect.y() + (content_rect.height() - star_sz) // 2
            if wear in (1, 2, 3):
                draw_wear_stars(painter, sx, sy, wear, star_size=star_sz, gap=gap)
            if pending:
                px = min(content_rect.right() - 16, sx + total_w + 5)
                py = content_rect.y() + (content_rect.height() - 13) // 2
                draw_pending_clock(painter, px, py, size=13)
        elif col == self.cart_col:
            text = str(opt.text or "")
            comment = str(index.data(ROLE_COMMENT) or "").strip()
            pad_l = 8
            pad_r = 6
            badge_sz = 18 if comment else 0
            avail_w = max(16, content_rect.width() - pad_l - pad_r - (badge_sz + 6 if comment else 0))
            fm = QFontMetrics(opt.font)
            elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, avail_w)

            align_flag = self._alignment_flag(col)
            txt_rect = QRect(content_rect.x() + pad_l, content_rect.y(), avail_w, content_rect.height())
            painter.drawText(txt_rect, int(align_flag | Qt.AlignmentFlag.AlignVCenter), elided)

            if comment:
                drawn_w = min(avail_w, fm.horizontalAdvance(elided))
                bx = content_rect.x() + pad_l + drawn_w + 6
                by = content_rect.y() + (content_rect.height() - badge_sz) // 2
                draw_comment_bubble(painter, bx, by, size=badge_sz)
        else:
            text = str(opt.text or "")
            pad_l = 10 if (client_sep == "rail" and col == self.client_col) else 7
            pad_r = 7
            txt_rect = content_rect.adjusted(pad_l, 2, -pad_r, -2)
            align_flag = self._alignment_flag(col)
            if self.prefs.get("word_wrap", False):
                painter.drawText(
                    txt_rect,
                    int(align_flag | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap),
                    text,
                )
            else:
                fm = QFontMetrics(opt.font)
                elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, max(10, txt_rect.width()))
                painter.drawText(txt_rect, int(align_flag | Qt.AlignmentFlag.AlignVCenter), elided)

        painter.restore()

    def _alignment_flag(self, col: int) -> Qt.AlignmentFlag:
        align_str = str((self.prefs.get("alignments") or {}).get(str(col), "left"))
        if align_str == "center":
            return Qt.AlignmentFlag.AlignHCenter
        if align_str == "right":
            return Qt.AlignmentFlag.AlignRight
        return Qt.AlignmentFlag.AlignLeft


class StarWearSelector(QWidget):
    """3 calm pastel star buttons only (green / yellow / red). Re-click unchecks."""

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


class ThemedCalendarWidget(QCalendarWidget):
    """Unified, unclipped calendar widget matching the app/tab theme cleanly."""

    def __init__(self, header_hex: str = "#1E6F43", accent_hex: str = "#198744", sel_hex: str = "#D4EFDF", parent=None):
        super().__init__(parent)
        self.setGridVisible(False)
        self.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        self.setFirstDayOfWeek(Qt.DayOfWeek.Monday)
        self.setFixedSize(316, 248)
        self.apply_colors(header_hex, accent_hex, sel_hex)

        # Calm weekend color (soft muted red instead of neon red)
        wk_fmt = QTextCharFormat()
        wk_fmt.setForeground(QBrush(QColor("#C06C62")))
        self.setWeekdayTextFormat(Qt.DayOfWeek.Saturday, wk_fmt)
        self.setWeekdayTextFormat(Qt.DayOfWeek.Sunday, wk_fmt)

    def apply_colors(self, header_hex: str, accent_hex: str, sel_hex: str) -> None:
        self.setStyleSheet(
            f"""
            QCalendarWidget {{
                background-color: #FFFFFF;
                border: 1.5px solid {accent_hex};
                border-radius: 6px;
            }}
            QCalendarWidget QWidget#qt_calendar_navigationbar {{
                background-color: {header_hex};
                min-height: 34px;
                border-top-left-radius: 5px;
                border-top-right-radius: 5px;
                padding: 2px 6px;
            }}
            QCalendarWidget QToolButton {{
                color: #FFFFFF;
                background-color: transparent;
                border: none;
                border-radius: 4px;
                font-weight: 600;
                font-size: 10pt;
                padding: 3px 7px;
            }}
            QCalendarWidget QToolButton:hover {{
                background-color: rgba(255, 255, 255, 40);
            }}
            QCalendarWidget QToolButton::menu-indicator {{
                image: none;
            }}
            QCalendarWidget QSpinBox {{
                background-color: rgba(255, 255, 255, 235);
                color: #1C2833;
                border: none;
                border-radius: 4px;
                padding: 2px 6px;
                min-height: 20px;
            }}
            QCalendarWidget QMenu {{
                background-color: #FFFFFF;
                color: #1C2833;
                border: 1px solid #BDC3C7;
            }}
            QCalendarWidget QAbstractItemView:enabled {{
                background-color: #FFFFFF;
                color: #1C2833;
                font-size: 9.5pt;
                selection-background-color: {accent_hex};
                selection-color: #FFFFFF;
                outline: 0;
            }}
            QCalendarWidget QAbstractItemView:disabled {{
                color: #BDC3C7;
            }}
            """
        )


def configure_themed_date_edit(
    date_edit: QDateEdit, header_hex: str = "#1E6F43", accent_hex: str = "#198744", sel_hex: str = "#D4EFDF"
) -> None:
    """Attaches a clean ThemedCalendarWidget to QDateEdit so popup is never clipped or off-theme."""
    date_edit.setCalendarPopup(True)
    cal = ThemedCalendarWidget(header_hex=header_hex, accent_hex=accent_hex, sel_hex=sel_hex)
    date_edit.setCalendarWidget(cal)


class RepairPopupButton(QWidget):
    """
    Floating popup button for Repair checkboxes styled identically to LiveSearchBox:
    clean white button body + identical flat right-side ▼ compartment.
    Floats OVER the table so opening/closing NEVER shifts the layout!
    """

    add_part_requested = Signal()
    selection_changed = Signal()

    def __init__(self, title: str = "Ремонт", accent_hex: str = "#198744", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._base_title = title
        self._accent_hex = accent_hex
        self._checkboxes: List[QCheckBox] = []

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.main_btn = QPushButton(title)
        self.main_btn.setObjectName("UnifiedDropLeft")
        self.main_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.main_btn.setFixedHeight(28)

        self.arrow_btn = QPushButton("▼")
        self.arrow_btn.setObjectName("LiveSearchBtn")
        self.arrow_btn.setFixedSize(26, 28)
        self.arrow_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.arrow_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        lay.addWidget(self.main_btn)
        lay.addWidget(self.arrow_btn)
        self.setFocusProxy(self.main_btn)

        self._popup = QFrame(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self._popup.setObjectName("FloatingPopup")
        self._popup.setStyleSheet(
            f"""
            QFrame#FloatingPopup {{
                background-color: #FFFFFF;
                border: 1.5px solid {self._accent_hex};
                border-radius: 7px;
            }}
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

        self.main_btn.clicked.connect(self._toggle_popup)
        self.arrow_btn.clicked.connect(self._toggle_popup)

    def set_accent(self, accent_hex: str) -> None:
        self._accent_hex = accent_hex
        self._popup.setStyleSheet(
            f"QFrame#FloatingPopup {{ background-color: #FFFFFF; border: 1.5px solid {accent_hex}; border-radius: 7px; }}"
        )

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
            self.main_btn.setText(f"{self._base_title} ({cnt})")
            self.main_btn.setStyleSheet(
                f"QPushButton#UnifiedDropLeft {{ background-color: #EAFAF1; color: #145A32; "
                f"border: 1.5px solid {self._accent_hex}; font-weight: 700; }}"
            )
            self.setToolTip("Выбрано: " + ", ".join(self.selected_parts()))
        else:
            self.main_btn.setText(self._base_title)
            self.main_btn.setStyleSheet("")
            self.setToolTip("Открыть список работ по ремонту (не смещает таблицу)")

    def _toggle_popup(self) -> None:
        if self._popup.isVisible():
            self._popup.hide()
            return
        popup_w = 370
        self._grid_host.setFixedWidth(popup_w - 22)
        h_needed = self._flow.heightForWidth(popup_w - 22) + 56
        pos = self.mapToGlobal(QPoint(0, self.height() + 3))
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            if pos.x() + popup_w > avail.right():
                pos.setX(max(avail.left() + 4, avail.right() - popup_w - 4))
        self._popup.setGeometry(pos.x(), pos.y(), popup_w, max(96, h_needed))
        self._popup.show()


class CalendarJumpButton(QWidget):
    """Unified-style calendar button (same ▼ arrow compartment) opening a clean ThemedCalendarWidget."""

    date_selected = Signal(QDate)

    def __init__(self, header_hex: str = "#1E6F43", accent_hex: str = "#198744", sel_hex: str = "#D4EFDF", parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.main_btn = QPushButton("Календарь")
        self.main_btn.setObjectName("UnifiedDropLeft")
        self.main_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.main_btn.setFixedHeight(28)

        self.arrow_btn = QPushButton("▼")
        self.arrow_btn.setObjectName("LiveSearchBtn")
        self.arrow_btn.setFixedSize(26, 28)
        self.arrow_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.arrow_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        lay.addWidget(self.main_btn)
        lay.addWidget(self.arrow_btn)
        self.setToolTip("Открыть календарь и перейти к выбранному дню")

        self._popup = QFrame(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self._popup.setObjectName("CalPopup")
        self._popup.setStyleSheet("QFrame#CalPopup { background: transparent; border: none; }")
        p_lay = QVBoxLayout(self._popup)
        p_lay.setContentsMargins(0, 0, 0, 0)

        self._cal = ThemedCalendarWidget(header_hex=header_hex, accent_hex=accent_hex, sel_hex=sel_hex)
        self._cal.clicked.connect(self._on_date_clicked)
        p_lay.addWidget(self._cal)

        self._highlighted_dates: Set[QDate] = set()
        self._latest_date: Optional[QDate] = None
        self.main_btn.clicked.connect(self._toggle_popup)
        self.arrow_btn.clicked.connect(self._toggle_popup)

    def apply_colors(self, header_hex: str, accent_hex: str, sel_hex: str) -> None:
        self._cal.apply_colors(header_hex, accent_hex, sel_hex)

    def set_available_dates(self, date_strings: List[str]) -> None:
        default_fmt = QTextCharFormat()
        for old_d in self._highlighted_dates:
            self._cal.setDateTextFormat(old_d, default_fmt)
        self._highlighted_dates.clear()

        hl_fmt = QTextCharFormat()
        hl_fmt.setBackground(QBrush(QColor("#E3F2E8")))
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
        pos = self.mapToGlobal(QPoint(0, self.height() + 4))
        self._popup.adjustSize()
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            if pos.x() + self._popup.width() > avail.right():
                pos.setX(max(avail.left() + 4, avail.right() - self._popup.width() - 4))
            if pos.y() + self._popup.height() > avail.bottom():
                pos.setY(max(avail.top() + 4, self.mapToGlobal(QPoint(0, 0)).y() - self._popup.height() - 4))
        self._popup.move(pos)
        self._popup.show()

    def _on_date_clicked(self, qdate: QDate) -> None:
        self._popup.hide()
        self.main_btn.setText(qdate.toString("dd.MM.yyyy"))
        self.date_selected.emit(qdate)

    def reset_label(self) -> None:
        self.main_btn.setText("Календарь")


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
    """Live-search input with pinned top items, popularity-ordered filtering, and unified ▼ button."""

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
            target = self._inner_target(w)
            target.installEventFilter(self)

    @staticmethod
    def _inner_target(w: QWidget) -> QWidget:
        if isinstance(w, LiveSearchBox):
            return w.line_edit
        if isinstance(w, RepairPopupButton):
            return w.main_btn
        return w

    def _resolve_index(self, obj) -> int:
        for idx, w in enumerate(self._widgets):
            if obj is self._inner_target(w) or obj is w:
                return idx
        return -1

    def _move(self, start_idx: int, step: int) -> bool:
        n = len(self._widgets)
        for offset in range(1, n):
            cand = self._widgets[(start_idx + offset * step) % n]
            target = self._inner_target(cand)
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


class TableGearOverlay(QObject):
    """Places a neat white ⚙ gear icon button right on the far-right end of a QTableView's header bar."""

    clicked = Signal()

    def __init__(self, table_view: QTableView, header_hex: str = "#145A32", parent=None):
        super().__init__(parent or table_view)
        self._table = table_view
        self.btn = QPushButton(table_view)
        self.btn.setIcon(make_gear_icon("#FFFFFF", size=16))
        self.btn.setIconSize(QSize(16, 16))
        self.btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn.setToolTip("Настройки отображения таблицы (шрифт, масштаб, выравнивание, разделители)")
        self.btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.apply_color(header_hex)
        self.btn.clicked.connect(self.clicked.emit)
        self._table.installEventFilter(self)
        self._table.horizontalHeader().installEventFilter(self)
        QTimer.singleShot(0, self.reposition)

    def apply_color(self, header_hex: str) -> None:
        self.btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {header_hex};
                border: none;
                border-left: 1px solid rgba(255, 255, 255, 55);
                border-top-right-radius: 5px;
                padding: 0px;
            }}
            QPushButton:hover {{
                background-color: rgba(255, 255, 255, 40);
            }}
            """
        )

    def reposition(self) -> None:
        hdr = self._table.horizontalHeader()
        h = max(26, hdr.height())
        w = 32
        x = self._table.width() - w - 1
        y = 1
        self.btn.setGeometry(x, y, w, h)
        self.btn.raise_()

    def eventFilter(self, obj, event) -> bool:
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.LayoutRequest):
            self.reposition()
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
