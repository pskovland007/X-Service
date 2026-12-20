from datetime import date as _py_date, timedelta as _py_timedelta
import re
import math
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QDate, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRegion,
    QTextCharFormat,
)
from PySide6.QtWidgets import (
    QApplication,
    QCalendarWidget,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from app.date_utils import normalize_date_str, parse_date_tuple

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
ROLE_DAY_HEADER = Qt.ItemDataRole.UserRole + 28
ROLE_DAY_HEADER_COUNT = Qt.ItemDataRole.UserRole + 29


def parse_flexible_date(date_str: str) -> Optional[QDate]:
    parsed = parse_date_tuple(date_str)
    if not parsed:
        return None
    y, mo, d = parsed
    qd = QDate(y, mo, d)
    return qd if qd.isValid() else None

_RU_MONTHS_GEN = (
    "",
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)
_RU_WEEKDAYS = (
    "",
    "понедельник",
    "вторник",
    "среда",
    "четверг",
    "пятница",
    "суббота",
    "воскресенье",
)


def format_russian_day_banner(date_str: str) -> str:
    """Formats '02.12.2026' -> 'Сегодня, 2 декабря 2026 (среда)' for table day-header rows."""
    norm = normalize_date_str(date_str)
    qd = parse_flexible_date(norm)
    if not qd or not qd.isValid():
        return norm or "Без даты"
    m_name = _RU_MONTHS_GEN[qd.month()] if 1 <= qd.month() <= 12 else str(qd.month())
    wd = _RU_WEEKDAYS[qd.dayOfWeek()] if 1 <= qd.dayOfWeek() <= 7 else ""
    today = QDate.currentDate()
    base = f"{qd.day()} {m_name} {qd.year()}"
    if wd:
        base = f"{base} ({wd})"
    if qd == today:
        return f"Сегодня, {base}"
    if qd == today.addDays(-1):
        return f"Вчера, {base}"
    return base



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


def make_palette_icon(size: int = 18) -> QIcon:
    """Draws a crisp colorful painter's palette icon for the round custom-color picker button."""
    S = size * 2
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    # Outer wooden/cream palette disc
    p.setBrush(QColor("#F4F6F7"))
    p.setPen(QPen(QColor("#566573"), 2.0))
    p.drawEllipse(QRectF(3.0, 4.0, S - 6.0, S - 8.0))

    # Colorful paint dots arranged cleanly around the palette
    dots = [
        (S * 0.30, S * 0.36, "#E74C3C"),
        (S * 0.50, S * 0.25, "#F39C12"),
        (S * 0.70, S * 0.36, "#27AE60"),
        (S * 0.72, S * 0.58, "#2980B9"),
        (S * 0.32, S * 0.62, "#8E44AD"),
    ]
    r_dot = S * 0.088
    p.setPen(Qt.PenStyle.NoPen)
    for dx, dy, hex_c in dots:
        p.setBrush(QColor(hex_c))
        p.drawEllipse(QPointF(dx, dy), r_dot, r_dot)

    # Thumb hole
    p.setBrush(QColor("#FFFFFF"))
    p.setPen(QPen(QColor("#7F8C8D"), 1.4))
    p.drawEllipse(QPointF(S * 0.53, S * 0.68), S * 0.08, S * 0.065)

    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def make_bell_icon(enabled: bool = True, size: int = 18) -> QIcon:
    """Crisp vector notification bell (on / red-slashed off) — never turns into missing-glyph box on Win7."""
    S = size * 2
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    col = QColor("#145A32") if enabled else QColor("#7F8C8D")
    p.setBrush(col)
    p.setPen(Qt.PenStyle.NoPen)

    # Top knob
    p.drawEllipse(QPointF(S * 0.50, S * 0.16), S * 0.065, S * 0.065)

    # Bell body path
    path = QPainterPath()
    path.moveTo(S * 0.50, S * 0.19)
    path.cubicTo(S * 0.28, S * 0.19, S * 0.25, S * 0.36, S * 0.25, S * 0.52)
    path.lineTo(S * 0.17, S * 0.70)
    path.lineTo(S * 0.83, S * 0.70)
    path.lineTo(S * 0.75, S * 0.52)
    path.cubicTo(S * 0.75, S * 0.36, S * 0.72, S * 0.19, S * 0.50, S * 0.19)
    path.closeSubpath()
    p.drawPath(path)

    # Clapper at bottom
    p.drawEllipse(QPointF(S * 0.50, S * 0.78), S * 0.095, S * 0.08)

    if not enabled:
        # White halo under red slash for crisp contrast
        pen_bg = QPen(QColor("#FFFFFF"), 5.0)
        pen_bg.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen_bg)
        p.drawLine(QPointF(S * 0.16, S * 0.16), QPointF(S * 0.84, S * 0.84))

        pen_red = QPen(QColor("#C0392B"), 2.8)
        pen_red.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen_red)
        p.drawLine(QPointF(S * 0.16, S * 0.16), QPointF(S * 0.84, S * 0.84))

    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def make_clean_files_icon(size: int = 18) -> QIcon:
    """Crisp vector folder/file with small red 'x' badge — clears transferred chat files only."""
    S = size * 2
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    # Document sheet
    p.setBrush(QColor("#FFFFFF"))
    p.setPen(QPen(QColor("#566573"), 2.0))
    p.drawRoundedRect(QRectF(S * 0.16, S * 0.12, S * 0.52, S * 0.70), 3.0, 3.0)

    # Horizontal text lines on document
    p.setPen(QPen(QColor("#95A5A6"), 1.8))
    p.drawLine(QPointF(S * 0.25, S * 0.30), QPointF(S * 0.58, S * 0.30))
    p.drawLine(QPointF(S * 0.25, S * 0.44), QPointF(S * 0.58, S * 0.44))
    p.drawLine(QPointF(S * 0.25, S * 0.58), QPointF(S * 0.48, S * 0.58))

    # Red circle with crisp white 'x' in bottom-right
    cx, cy, r = S * 0.69, S * 0.69, S * 0.22
    p.setBrush(QColor("#E74C3C"))
    p.setPen(QPen(QColor("#FFFFFF"), 2.0))
    p.drawEllipse(QPointF(cx, cy), r, r)

    pen_x = QPen(QColor("#FFFFFF"), 2.4)
    pen_x.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen_x)
    d = r * 0.44
    p.drawLine(QPointF(cx - d, cy - d), QPointF(cx + d, cy + d))
    p.drawLine(QPointF(cx + d, cy - d), QPointF(cx - d, cy + d))

    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def make_unread_alert_icon(size: int = 16, pulse_alt: bool = False) -> QIcon:
    """Vivid circular '!' alert icon for the status bar unread indicator."""
    S = size * 2
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    fill_col = QColor("#F39C12") if pulse_alt else QColor("#E74C3C")
    p.setBrush(fill_col)
    p.setPen(QPen(QColor("#FFFFFF"), 1.6))
    p.drawEllipse(QRectF(2.0, 2.0, S - 4.0, S - 4.0))

    p.setPen(QColor("#FFFFFF"))
    f = QFont("Segoe UI", max(8, int(S * 0.52)))
    f.setBold(True)
    p.setFont(f)
    p.drawText(QRectF(0, -1, S, S), int(Qt.AlignmentFlag.AlignCenter), "!")
    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def make_badged_app_icon(base_icon: QIcon) -> QIcon:
    """Overlays a crisp bright-red circular '!' badge onto every resolution of the app icon for Windows taskbar."""
    out = QIcon()
    for sz in (16, 24, 32, 48, 64, 128, 256):
        if base_icon is not None and not base_icon.isNull():
            pix = base_icon.pixmap(sz, sz)
            if pix.isNull():
                pix = QPixmap(sz, sz)
                pix.fill(Qt.GlobalColor.transparent)
            elif pix.width() != sz or pix.height() != sz:
                pix = pix.scaled(
                    sz, sz, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
        else:
            pix = QPixmap(sz, sz)
            pix.fill(QColor("#145A32"))

        canvas = QPixmap(sz, sz)
        canvas.fill(Qt.GlobalColor.transparent)
        p = QPainter(canvas)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.drawPixmap((sz - pix.width()) // 2, (sz - pix.height()) // 2, pix)

        # Bright red circle with white border in bottom-right corner
        diam = max(9.0, sz * 0.54)
        bx = sz - diam - max(0.5, sz * 0.02)
        by = sz - diam - max(0.5, sz * 0.02)
        border_w = max(1.2, sz * 0.065)

        p.setBrush(QColor("#E74C3C"))
        p.setPen(QPen(QColor("#FFFFFF"), border_w))
        p.drawEllipse(QRectF(bx, by, diam, diam))

        # Crisp vector exclamation mark (cleaner than font at 16px!)
        cx = bx + diam / 2.0
        bar_w = max(1.5, diam * 0.17)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(
            QRectF(cx - bar_w / 2.0, by + diam * 0.20, bar_w, diam * 0.38),
            bar_w / 2.0,
            bar_w / 2.0,
        )
        dot_r = max(1.0, bar_w * 0.62)
        p.drawEllipse(QPointF(cx, by + diam * 0.74), dot_r, dot_r)

        p.end()
        out.addPixmap(canvas)
    return out


def make_paperclip_icon(size: int = 18) -> QIcon:
    """Crisp vector paperclip icon for chat attachment button (no Win7 emoji box)."""
    S = size * 2
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.translate(S * 0.5, S * 0.5)
    p.rotate(-35.0)
    pen = QPen(QColor("#2C3E50"), 2.6)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    path = QPainterPath()
    path.moveTo(-4, -9)
    path.lineTo(-4, 7)
    path.arcTo(QRectF(-4, 3, 8, 8), 180, 180)
    path.lineTo(4, -9)
    path.arcTo(QRectF(-6.5, -14, 10.5, 10), 0, 180)
    path.lineTo(-6.5, 5)
    p.drawPath(path)
    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def make_smiley_icon(size: int = 18) -> QIcon:
    """Crisp vector smiley face icon for animated work stickers button."""
    S = size * 2
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QColor("#F9E79F"))
    p.setPen(QPen(QColor("#B7950B"), 2.2))
    p.drawEllipse(QRectF(3, 3, S - 6, S - 6))
    p.setBrush(QColor("#7D6608"))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(QPointF(S * 0.36, S * 0.40), 2.3, 2.5)
    p.drawEllipse(QPointF(S * 0.64, S * 0.40), 2.3, 2.5)
    pen = QPen(QColor("#7D6608"), 2.3)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(QRectF(S * 0.27, S * 0.34, S * 0.46, S * 0.38), 210 * 16, 120 * 16)
    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def make_gear_icon(color_hex: str = "#FFFFFF", size: int = 16) -> QIcon:
    S = size * 2
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    cx = cy = S / 2.0
    col = QColor(color_hex)

    p.setBrush(col)
    p.setPen(Qt.PenStyle.NoPen)
    for i in range(8):
        p.save()
        p.translate(cx, cy)
        p.rotate(i * 45)
        p.drawRoundedRect(QRectF(-2.6, -S * 0.44, 5.2, S * 0.88), 1.5, 1.5)
        p.restore()

    p.drawEllipse(QPointF(cx, cy), S * 0.32, S * 0.32)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
    p.drawEllipse(QPointF(cx, cy), S * 0.14, S * 0.14)
    p.end()

    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def make_toolbar_gear_button(parent: Optional[QWidget] = None) -> QPushButton:
    """Compact 28x28 toolbar gear button so table headers end cleanly on their last column."""
    btn = QPushButton(parent)
    btn.setObjectName("ToolbarGearBtn")
    btn.setIcon(make_gear_icon("#34495E", size=15))
    btn.setIconSize(QSize(15, 15))
    btn.setFixedSize(28, 28)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setToolTip("Настройки отображения таблицы (обновляются на лету)")
    btn.setStyleSheet(
        "QPushButton#ToolbarGearBtn { background-color: #FFFFFF; border: 1px solid #C8D6CE; "
        "border-radius: 5px; padding: 0px; }"
        "QPushButton#ToolbarGearBtn:hover { background-color: #EBF5FB; border-color: #2874A6; }"
        "QPushButton#ToolbarGearBtn:pressed { background-color: #D6EAF8; }"
    )
    return btn


def make_plus_icon(color_hex: str = "#145A32", size: int = 12) -> QIcon:
    """Draws a crisp, perfectly centered vector '+' icon for action buttons."""
    S = size * 2
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(color_hex), 3.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    mid = S / 2.0
    pad = 4.0
    p.drawLine(QPointF(mid, pad), QPointF(mid, S - pad))
    p.drawLine(QPointF(pad, mid), QPointF(S - pad, mid))
    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def make_chevron_icon(down: bool = True, color_hex: str = "#566573", size: int = 10) -> QIcon:
    """Draws a crisp down/up triangle matching the unified dropdown arrows across the app."""
    S = 40
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QColor(color_hex))
    p.setPen(Qt.PenStyle.NoPen)
    if down:
        poly = QPolygonF([QPointF(6, 12), QPointF(34, 12), QPointF(20, 30)])
    else:
        poly = QPolygonF([QPointF(6, 28), QPointF(34, 28), QPointF(20, 10)])
    p.drawPolygon(poly)
    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def make_nav_chevron_icon(left: bool = True, color_hex: str = "#145A32", size: int = 14) -> QIcon:
    """Draws a crisp, perfectly centered symmetric left/right chevron icon (Win7 & Win11 safe)."""
    S = max(32, int(size) * 2)
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(S / 100.0, S / 100.0)
    pen = QPen(QColor(color_hex), 10.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    if left:
        p.drawLine(QPointF(62, 22), QPointF(34, 50))
        p.drawLine(QPointF(34, 50), QPointF(62, 78))
    else:
        p.drawLine(QPointF(38, 22), QPointF(66, 50))
        p.drawLine(QPointF(66, 50), QPointF(38, 78))
    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


class StyledTableDelegate(QStyledItemDelegate):
    """
    Unified custom delegate for EmployeeTable and GlobalSearchTable:
    - Clean day gap band on first row of a new day
    - Client batch separation: 'line', 'blocks', 'rail', 'none'
    - Crisp outer right border on the last visible column so the table looks grounded on wide monitors
    - Alignment-aware '!' comment bubble next to cartridge name (never overlaps text in left/center/right!)
    - Pastel 3-star wear icons + green billing highlight (#92D050)
    """

    DAY_GAP_PX = 9

    _PRICE_PAREN_RE = re.compile(r"(\(\s*(?:\d[\d\s]*|\?)\s*\))")

    def __init__(
        self,
        client_col: int,
        cart_col: int,
        wear_col: int,
        palette_cfg: Dict[str, str],
        prefs: Dict[str, Any],
        parent=None,
        vertical_lines: bool = False,
        work_price_col: int = -1,
    ):
        super().__init__(parent)
        self.client_col = client_col
        self.cart_col = cart_col
        self.wear_col = wear_col
        self.palette_cfg = palette_cfg
        self.prefs = prefs
        self.vertical_lines = bool(vertical_lines)
        self.work_price_col = int(work_price_col)
        self._first_visible_col: int = 0
        self._last_visible_col: int = wear_col

    def set_prefs(self, prefs: Dict[str, Any], total_cols: int = 7) -> None:
        self.prefs = prefs
        hidden = set(int(c) for c in (prefs.get("hidden_columns") or []))
        vis = [c for c in range(total_cols) if c not in hidden]
        self._first_visible_col = vis[0] if vis else 0
        self._last_visible_col = vis[-1] if vis else (total_cols - 1)

    def _effective_day_gap(self, index) -> int:
        if not self.prefs.get("day_gap", True):
            return 0
        if index.row() > 0 and bool(index.data(ROLE_IS_NEW_DAY)):
            return self.DAY_GAP_PX
        return 0

    def _paint_day_header_row(self, painter: QPainter, option: QStyleOptionViewItem, index, label: str) -> None:
        r = option.rect
        border_col = QColor(self.palette_cfg.get("border", "#BDD4E3"))
        accent_col = QColor(self.palette_cfg.get("accent", "#2874A6"))
        header_col = QColor(self.palette_cfg.get("header", "#1B4F72"))
        card_col = QColor(self.palette_cfg.get("card", "#EBF4FA"))
        # Slightly deeper subtle tint than card so day banner stands out cleanly
        bg_col = QColor(
            max(0, card_col.red() - 10),
            max(0, card_col.green() - 8),
            max(0, card_col.blue() - 5),
        )

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(r, bg_col)

        # Left vertical accent bar (4px)
        painter.fillRect(QRect(r.left(), r.top(), 4, r.height()), accent_col)

        # Crisp top, bottom, and right framing borders
        painter.setPen(QPen(border_col, 1.1))
        if index.row() > 0:
            painter.drawLine(r.left(), r.top(), r.right(), r.top())
        painter.drawLine(r.left(), r.bottom(), r.right(), r.bottom())
        painter.drawLine(r.right(), r.top(), r.right(), r.bottom())

        # Crisp vector calendar icon (Win 7 & Win 11 safe, zero emoji boxes!)
        ico_sz = 13
        ix = r.left() + 12
        iy = r.top() + (r.height() - ico_sz) // 2
        painter.setPen(QPen(header_col, 1.3))
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRoundedRect(QRectF(ix, iy + 1.5, ico_sz, ico_sz - 1.5), 2.0, 2.0)
        painter.setBrush(accent_col)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRect(QRectF(ix + 0.5, iy + 2.0, ico_sz - 1.0, 3.6))
        painter.setPen(QPen(header_col, 1.5))
        painter.drawLine(QPointF(ix + 3.5, iy), QPointF(ix + 3.5, iy + 3.0))
        painter.drawLine(QPointF(ix + ico_sz - 3.5, iy), QPointF(ix + ico_sz - 3.5, iy + 3.0))

        # Bold date label
        scale = max(0.85, min(1.4, float(self.prefs.get("scale_pct", 100)) / 100.0))
        f = QFont(str(self.prefs.get("font_family", "Segoe UI")))
        f.setPointSizeF(max(8.2, round(9.4 * scale, 1)))
        f.setBold(True)
        painter.setFont(f)
        painter.setPen(header_col)

        day_cnt = int(index.data(ROLE_DAY_HEADER_COUNT) or 0)
        right_reserve = 72 if day_cnt > 0 else 12
        text_rect = QRect(ix + ico_sz + 8, r.top(), max(40, r.width() - (ix - r.left()) - ico_sz - 8 - right_reserve), r.height())
        fm = QFontMetrics(f)
        elided = fm.elidedText(label, Qt.TextElideMode.ElideRight, text_rect.width())
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided)

        # Subtle count pill on the right
        if day_cnt > 0:
            cnt_txt = f"{day_cnt} шт."
            f_cnt = QFont(f)
            f_cnt.setPointSizeF(max(7.6, round(8.4 * scale, 1)))
            f_cnt.setBold(False)
            painter.setFont(f_cnt)
            fm_c = QFontMetrics(f_cnt)
            pill_w = fm_c.horizontalAdvance(cnt_txt) + 14
            pill_h = min(r.height() - 6, 18)
            pill_rect = QRectF(r.right() - pill_w - 10, r.top() + (r.height() - pill_h) / 2.0, pill_w, pill_h)
            painter.setPen(QPen(border_col, 1.0))
            painter.setBrush(QColor("#FFFFFF"))
            painter.drawRoundedRect(pill_rect, pill_h / 2.0, pill_h / 2.0)
            painter.setPen(QColor("#566573"))
            painter.drawText(pill_rect, int(Qt.AlignmentFlag.AlignCenter), cnt_txt)

        painter.restore()

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        day_hdr = str(index.data(ROLE_DAY_HEADER) or "").strip()
        if day_hdr:
            self._paint_day_header_row(painter, option, index, day_hdr)
            return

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
        border_col = QColor(self.palette_cfg.get("border", "#CBD5DC"))

        painter.save()

        # 1. Day-gap band
        if day_gap > 0:
            gap_rect = QRect(r.x(), r.y(), r.width(), day_gap)
            painter.fillRect(gap_rect, QColor(self.palette_cfg.get("bg", "#EEF3F6")))
            painter.setPen(QPen(border_col, 1.0))
            painter.drawLine(r.left(), r.top(), r.right(), r.top())
            painter.drawLine(r.left(), r.top() + day_gap - 1, r.right(), r.top() + day_gap - 1)

        # 2. Cell background (keep billed green unmistakably visible even when row is selected!)
        if col == self.client_col and is_billed:
            bg_col = QColor("#74BC34") if is_selected else QColor("#92D050")
        elif is_selected:
            bg_col = QColor(self.palette_cfg.get("selection", "#D4EFDF"))
        elif client_sep == "blocks":
            bg_col = QColor(self.palette_cfg.get("card", "#F4F9FC")) if (parity % 2 == 1) else QColor("#FFFFFF")
        else:
            bg_col = QColor("#FFFFFF")

        painter.fillRect(content_rect, bg_col)
        if col == self.client_col and is_billed and is_selected:
            painter.fillRect(QRect(content_rect.left(), content_rect.top(), 4, content_rect.height()), QColor("#145A32"))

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

        # 4. Grid lines + Client separator + Crisp outer right/bottom sheet borders
        faint_grid = QColor("#E4EBF0") if self.vertical_lines else QColor("#EDF0F2")
        draw_v = (grid_style == "both") or (self.vertical_lines and grid_style != "none")
        draw_h = grid_style in ("both", "horizontal")
        if draw_v or draw_h:
            painter.setPen(QPen(faint_grid, 1.0))
            if draw_v:
                painter.drawLine(content_rect.right(), content_rect.top(), content_rect.right(), content_rect.bottom())
            if draw_h:
                painter.drawLine(content_rect.left(), content_rect.bottom(), content_rect.right(), content_rect.bottom())

        if client_sep == "line" and is_new_client and day_gap == 0 and index.row() > 0:
            painter.setPen(QPen(border_col, 1.2))
            painter.drawLine(content_rect.left(), content_rect.top(), content_rect.right(), content_rect.top())

        # Crisp outer left & right borders ONLY on content_rect (ZERO vertical lines in the gap between days!)
        if col == self._first_visible_col:
            painter.setPen(QPen(border_col, 1.2))
            painter.drawLine(content_rect.left(), content_rect.top(), content_rect.left(), content_rect.bottom())
        if col == self._last_visible_col:
            painter.setPen(QPen(border_col, 1.2))
            painter.drawLine(content_rect.right(), content_rect.top(), content_rect.right(), content_rect.bottom())

        # Crisp outer bottom border on the very last row
        model = index.model()
        if model is not None and index.row() == model.rowCount() - 1:
            painter.setPen(QPen(border_col, 1.2))
            painter.drawLine(content_rect.left(), content_rect.bottom(), content_rect.right(), content_rect.bottom())

        # 5. Foreground content
        if col == self.client_col and is_billed and is_selected:
            text_color = QColor("#0B3815")
            sel_b_font = QFont(opt.font)
            sel_b_font.setBold(True)
            painter.setFont(sel_b_font)
        else:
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
            pad_r = 8
            badge_sz = 18 if comment else 0
            badge_gap = 6 if comment else 0
            avail_text_w = max(16, content_rect.width() - pad_l - pad_r - badge_sz - badge_gap)

            fm = QFontMetrics(opt.font)
            elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, avail_text_w)
            drawn_w = min(avail_text_w, fm.horizontalAdvance(elided))
            block_w = drawn_w + badge_gap + badge_sz

            align_str = str((self.prefs.get("alignments") or {}).get(str(col), "left"))
            if align_str == "center":
                text_x = content_rect.x() + max(pad_l, (content_rect.width() - block_w) // 2)
                badge_x = text_x + drawn_w + badge_gap
            elif align_str == "right":
                if comment:
                    badge_x = content_rect.right() - pad_r - badge_sz
                    text_x = max(content_rect.x() + pad_l, badge_x - badge_gap - drawn_w)
                else:
                    text_x = max(content_rect.x() + pad_l, content_rect.right() - pad_r - drawn_w)
                    badge_x = 0
            else:
                text_x = content_rect.x() + pad_l
                badge_x = text_x + drawn_w + badge_gap

            txt_rect = QRect(text_x, content_rect.y(), drawn_w + 4, content_rect.height())
            painter.drawText(txt_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided)

            if comment:
                by = content_rect.y() + (content_rect.height() - badge_sz) // 2
                draw_comment_bubble(painter, badge_x, by, size=badge_sz)

        elif self.work_price_col >= 0 and col == self.work_price_col and not self.prefs.get("word_wrap", False):
            text = str(opt.text or "")
            txt_rect = content_rect.adjusted(7, 2, -7, -2)
            fm = QFontMetrics(opt.font)
            elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, max(10, txt_rect.width()))
            parts = self._PRICE_PAREN_RE.split(elided)
            if len(parts) <= 1:
                align_flag = self._alignment_flag(col)
                painter.drawText(txt_rect, int(align_flag | Qt.AlignmentFlag.AlignVCenter), elided)
            else:
                bold_font = QFont(opt.font)
                bold_font.setBold(True)
                fm_b = QFontMetrics(bold_font)
                cur_x = txt_rect.left()
                max_x = txt_rect.right()
                for seg in parts:
                    if not seg or cur_x >= max_x:
                        continue
                    is_tag = bool(self._PRICE_PAREN_RE.fullmatch(seg))
                    if is_tag:
                        painter.setFont(bold_font)
                        tag_col = QColor("#B9770E") if "?" in seg else QColor(self.palette_cfg.get("header", "#1B4F72"))
                        painter.setPen(text_color if is_selected else tag_col)
                        seg_w = fm_b.horizontalAdvance(seg)
                    else:
                        painter.setFont(opt.font)
                        painter.setPen(text_color)
                        seg_w = fm.horizontalAdvance(seg)
                    draw_w = min(seg_w + 2, max(1, max_x - cur_x))
                    seg_rect = QRect(cur_x, txt_rect.top(), draw_w, txt_rect.height())
                    painter.drawText(seg_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), seg)
                    cur_x += seg_w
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
    """
    Strictly single-select 3-star wear selector (Win7 PySide2 & Win11 PySide6 safe).
    Selecting 1 or 2 stars opens a floating checklist popup ('Рекомендуется заменить')
    matching RepairPopupButton so engineers can flag parts recommended for replacement.
    """

    wear_changed = Signal(int)
    recommended_changed = Signal(list)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self._value: int = 0
        self._buttons: Dict[int, QPushButton] = {}
        self._base_tips: Dict[int, str] = {
            3: "Отличное (3 звёздочки — нажмите повторно для снятия)",
            2: "Хорошее (2 звёздочки — откроет список рекомендуемых замен)",
            1: "Удовлетворительное (1 звёздочка — откроет список рекомендуемых замен)",
        }
        self._available_parts: List[str] = []
        self._recommended_parts: List[str] = []
        self._rec_checkboxes: List[QCheckBox] = []

        for val in (3, 2, 1):
            btn = QPushButton()
            btn.setCheckable(True)
            btn.setToolTip(self._base_tips[val])
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setIcon(make_stars_icon(val, star_size=15, gap=3))
            btn.setIconSize(QSize(56, 19))
            btn.setMinimumWidth(68)
            btn.setFixedHeight(28)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setProperty("starBtn", True)
            # Zero-arg-safe lambda so PySide2 (Win7) and PySide6 (Win11) ALWAYS pass actual checked state!
            btn.clicked.connect(lambda _chk=False, v=val, b=btn: self._on_btn_clicked(v, b.isChecked()))
            self._buttons[val] = btn
            layout.addWidget(btn)

        # Floating "Рекомендуется заменить" checklist popup (same look & dismissal as RepairPopupButton)
        self._popup = _DismissablePopupFrame(self)
        self._popup.setObjectName("WearRecPopup")
        self._popup.setStyleSheet(
            """
            QFrame#WearRecPopup {
                background-color: #FFFFFF;
                border: 1.5px solid #E67E22;
                border-radius: 7px;
            }
            """
        )
        p_lay = QVBoxLayout(self._popup)
        p_lay.setContentsMargins(10, 8, 10, 8)
        p_lay.setSpacing(6)

        hdr_lbl = QLabel("<b>Рекомендуется заменить:</b>")
        hdr_lbl.setStyleSheet("font-size: 9.2pt; color: #9A5B06; background: transparent; border: none;")
        p_lay.addWidget(hdr_lbl)

        self._rec_grid_host = QWidget()
        self._rec_grid = QGridLayout(self._rec_grid_host)
        self._rec_grid.setContentsMargins(2, 2, 2, 2)
        self._rec_grid.setHorizontalSpacing(14)
        self._rec_grid.setVerticalSpacing(5)
        self._rec_grid.setColumnStretch(0, 1)
        self._rec_grid.setColumnStretch(1, 1)
        p_lay.addWidget(self._rec_grid_host)

        bot_row = QHBoxLayout()
        bot_row.setContentsMargins(0, 2, 0, 0)
        btn_clr = QPushButton("Сбросить")
        btn_clr.setProperty("smallBtn", True)
        btn_clr.clicked.connect(self._clear_recommended)
        btn_ok = QPushButton("Готово")
        btn_ok.setObjectName("PrimaryBtn")
        btn_ok.setProperty("smallBtn", True)
        btn_ok.clicked.connect(self._popup.hide)
        bot_row.addWidget(btn_clr)
        bot_row.addStretch()
        bot_row.addWidget(btn_ok)
        p_lay.addLayout(bot_row)

        self.set_available_parts(["Барабан", "Ракель", "Вал заряда", "Магнитный вал", "Доз. лезвие", "Чип"])

    def buttons_in_order(self) -> List[QPushButton]:
        return [self._buttons[3], self._buttons[2], self._buttons[1]]

    def set_available_parts(self, parts: List[str]) -> None:
        prev_low = {p.lower() for p in self._recommended_parts}
        clean_list: List[str] = []
        seen = set()
        for raw in parts or []:
            s = str(raw or "").strip()
            if s and s.lower() not in seen:
                seen.add(s.lower())
                clean_list.append(s)
        self._available_parts = clean_list

        while self._rec_grid.count():
            it = self._rec_grid.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._rec_checkboxes.clear()

        for idx, pname in enumerate(clean_list):
            cb = QCheckBox(pname)
            cb.setFixedHeight(24)
            if pname.lower() in prev_low:
                cb.setChecked(True)
            cb.toggled.connect(self._on_rec_cb_toggled)
            self._rec_checkboxes.append(cb)
            self._rec_grid.addWidget(cb, idx // 2, idx % 2)

        self._recommended_parts = [cb.text() for cb in self._rec_checkboxes if cb.isChecked()]
        self._refresh_button_visuals()

    def _on_rec_cb_toggled(self, _checked: bool = False) -> None:
        self._recommended_parts = [cb.text() for cb in self._rec_checkboxes if cb.isChecked()]
        self._refresh_button_visuals()
        self.recommended_changed.emit(list(self._recommended_parts))

    def _clear_recommended(self) -> None:
        for cb in self._rec_checkboxes:
            cb.blockSignals(True)
            cb.setChecked(False)
            cb.blockSignals(False)
        self._recommended_parts = []
        self._refresh_button_visuals()
        self.recommended_changed.emit([])

    def _refresh_button_visuals(self) -> None:
        for v, btn in self._buttons.items():
            if v == self._value and v in (1, 2) and self._recommended_parts:
                btn.setToolTip(
                    f"{self._base_tips[v]}\nРекомендуется заменить: {', '.join(self._recommended_parts)}"
                )
                btn.setStyleSheet(
                    "QPushButton { background-color: #FEF5E7; border: 1.5px solid #E67E22; border-radius: 5px; }"
                )
            else:
                btn.setToolTip(self._base_tips[v])
                btn.setStyleSheet("")

    def _show_rec_popup(self, anchor_btn: QPushButton) -> None:
        if not self._rec_checkboxes:
            return
        popup_w = 380
        self._rec_grid_host.setFixedWidth(popup_w - 22)
        rows_cnt = max(1, (len(self._rec_checkboxes) + 1) // 2)
        h_needed = rows_cnt * 29 + 76
        pos = anchor_btn.mapToGlobal(QPoint(0, anchor_btn.height() + 3))
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            if pos.x() + popup_w > avail.right():
                pos.setX(max(avail.left() + 4, avail.right() - popup_w - 4))
            if pos.y() + h_needed > avail.bottom():
                pos.setY(max(avail.top() + 4, anchor_btn.mapToGlobal(QPoint(0, 0)).y() - h_needed - 4))
        self._rec_grid.invalidate()
        self._rec_grid.activate()
        self._popup.setGeometry(pos.x(), pos.y(), popup_w, max(108, h_needed))
        self._popup.show()
        self._popup.raise_()

    def _on_btn_clicked(self, val: int, checked: bool) -> None:
        if checked:
            self._value = val
            for v, b in self._buttons.items():
                if v != val:
                    b.blockSignals(True)
                    b.setChecked(False)
                    b.blockSignals(False)
            if val == 3:
                self._clear_recommended()
                self._popup.hide()
            elif val in (1, 2):
                self._refresh_button_visuals()
                self._show_rec_popup(self._buttons[val])
        else:
            self._value = 0
            self._clear_recommended()
            self._popup.hide()
        self._refresh_button_visuals()
        self.wear_changed.emit(self._value)

    def value(self) -> int:
        return self._value

    def recommended_parts(self) -> List[str]:
        if self._value not in (1, 2):
            return []
        return list(self._recommended_parts)

    def set_recommended_parts(self, parts: List[str]) -> None:
        target_low = {str(p or "").strip().lower() for p in (parts or []) if str(p or "").strip()}
        for cb in self._rec_checkboxes:
            cb.blockSignals(True)
            cb.setChecked(cb.text().lower() in target_low)
            cb.blockSignals(False)
        # Preserve any part names not yet in checkboxes too
        matched = [cb.text() for cb in self._rec_checkboxes if cb.isChecked()]
        matched_low = {m.lower() for m in matched}
        for p in parts or []:
            ps = str(p or "").strip()
            if ps and ps.lower() not in matched_low:
                matched.append(ps)
                matched_low.add(ps.lower())
        self._recommended_parts = matched
        self._refresh_button_visuals()

    def set_value(self, wear: int, recommended: Optional[List[str]] = None) -> None:
        self._value = wear if wear in (1, 2, 3) else 0
        for v, b in self._buttons.items():
            b.blockSignals(True)
            b.setChecked(v == self._value)
            b.blockSignals(False)
        if recommended is not None:
            self.set_recommended_parts(recommended if self._value in (1, 2) else [])
        elif self._value not in (1, 2):
            self._clear_recommended()
        self._refresh_button_visuals()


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


def apply_rounded_popup_mask(widget: QWidget, radius: float = 12.0) -> None:
    """
    Physically clips top-level frameless popup windows to a rounded rectangle using QWidget.setMask().
    Eliminates black/white square corner artifacts on Windows 7, Windows 10, and Windows 11!
    """
    try:
        r = widget.rect()
        if r.width() <= 2 or r.height() <= 2:
            return
        path = QPainterPath()
        path.addRoundedRect(QRectF(r), float(radius), float(radius))
        widget.setMask(QRegion(path.toFillPolygon().toPolygon()))
    except Exception:
        pass


_CAL_MONTHS_RU = (
    "",
    "Январь",
    "Февраль",
    "Март",
    "Апрель",
    "Май",
    "Июнь",
    "Июль",
    "Август",
    "Сентябрь",
    "Октябрь",
    "Ноябрь",
    "Декабрь",
)
_CAL_WEEKDAYS_RU = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")


class _SoftCalendarGrid(QWidget):
    """Custom QPainter rounded day grid (Variant B soft cell fill + crisp hover tooltips, zero clipped rows)."""

    date_clicked = Signal(QDate)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(324, 246)
        self._year: int = QDate.currentDate().year()
        self._month: int = QDate.currentDate().month()
        self._selected: QDate = QDate.currentDate()
        self._accent_hex: str = "#198744"
        self._sel_hex: str = "#D4EFDF"
        self._highlighted_dates: Dict[QDate, Tuple[str, str]] = {}
        self._day_info_provider: Optional[Callable[[Any], Optional[Dict[str, Any]]]] = None
        self._cell_rects: List[Tuple[QRectF, QDate, Optional[Dict[str, Any]]]] = []
        self._hover_date: Optional[QDate] = None

    def set_colors(self, accent_hex: str, sel_hex: str) -> None:
        self._accent_hex = accent_hex or "#198744"
        self._sel_hex = sel_hex or "#D4EFDF"
        self.update()

    def set_page(self, year: int, month: int) -> None:
        self._year = int(year)
        self._month = max(1, min(12, int(month)))
        self.update()

    def set_selected(self, qd: QDate) -> None:
        if qd and qd.isValid():
            self._selected = QDate(qd)
            self.update()

    def set_date_highlight(self, qd: QDate, bg_hex: str, fg_hex: str) -> None:
        if not qd or not qd.isValid():
            return
        if bg_hex:
            self._highlighted_dates[QDate(qd)] = (bg_hex, fg_hex)
        else:
            self._highlighted_dates.pop(QDate(qd), None)
        self.update()

    def set_day_info_provider(self, provider: Optional[Callable[[Any], Optional[Dict[str, Any]]]]) -> None:
        self._day_info_provider = provider
        self.update()

    def _build_grid_dates(self) -> List[QDate]:
        first_d = _py_date(self._year, self._month, 1)
        lead = first_d.weekday()  # Monday = 0
        start_d = first_d - _py_timedelta(days=lead)
        out: List[QDate] = []
        for i in range(42):
            dd = start_d + _py_timedelta(days=i)
            out.append(QDate(dd.year, dd.month, dd.day))
        return out

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#FFFFFF"))

        self._cell_rects = []
        w = float(self.width())
        h = float(self.height())
        pad_x = 8.0
        wd_h = 24.0
        grid_top = wd_h + 4.0
        grid_h = max(120.0, h - grid_top - 4.0)
        col_w = (w - pad_x * 2.0) / 7.0
        row_h = grid_h / 6.0

        # Weekday header row
        f_wd = QFont("Segoe UI", 8.8)
        f_wd.setBold(True)
        p.setFont(f_wd)
        for ci, wd_lbl in enumerate(_CAL_WEEKDAYS_RU):
            rx = pad_x + ci * col_w
            p.setPen(QColor("#C86D63") if ci >= 5 else QColor("#5D7367"))
            p.drawText(QRectF(rx, 2.0, col_w, wd_h), Qt.AlignmentFlag.AlignCenter, wd_lbl)

        # Subtle divider below weekdays
        p.setPen(QPen(QColor("#E6EFEA"), 1.0))
        p.drawLine(QPointF(pad_x + 2, wd_h + 2.0), QPointF(w - pad_x - 2, wd_h + 2.0))

        today_q = QDate.currentDate()
        dates = self._build_grid_dates()
        accent_c = QColor(self._accent_hex)

        f_day = QFont("Segoe UI", 9.6)
        f_day_b = QFont("Segoe UI", 9.6)
        f_day_b.setBold(True)

        for idx, qd in enumerate(dates):
            ri = idx // 7
            ci = idx % 7
            in_month = (qd.month() == self._month and qd.year() == self._year)
            is_today = (qd == today_q)
            is_sel = (qd == self._selected)
            is_hov = (self._hover_date is not None and qd == self._hover_date)
            is_wknd = (ci >= 5)

            cell_r = QRectF(
                pad_x + ci * col_w + 2.5,
                grid_top + ri * row_h + 2.0,
                col_w - 5.0,
                row_h - 4.0,
            )

            info: Optional[Dict[str, Any]] = None
            if self._day_info_provider is not None:
                try:
                    info = self._day_info_provider(_py_date(qd.year(), qd.month(), qd.day()))
                except Exception:
                    info = None

            self._cell_rects.append((cell_r, qd, info))

            # Determine soft tile fill & text color
            bg_c: Optional[QColor] = None
            fg_c = QColor("#1E3127")
            border_c: Optional[QColor] = None
            border_w = 1.0

            if info is not None:
                if not in_month:
                    bg_hex = str(info.get("bg") or "")
                    if bg_hex and bg_hex.upper() != "#FFFFFF":
                        bg_c = QColor(bg_hex)
                        bg_c.setAlpha(110)
                    fg_c = QColor("#B2C0B8") if not is_wknd else QColor("#DFB2AC")
                else:
                    bg_hex = str(info.get("bg") or "")
                    if bg_hex and bg_hex.upper() != "#FFFFFF":
                        bg_c = QColor(bg_hex)
                    if info.get("muted"):
                        fg_c = QColor("#C87C74") if is_wknd else QColor("#B07A74")
                    elif info.get("fg"):
                        fg_c = QColor(str(info["fg"]))
                    else:
                        fg_c = QColor("#1E3127")
                    if info.get("border"):
                        border_c = QColor(str(info["border"]))
            else:
                if not in_month:
                    fg_c = QColor("#B8C4BE") if not is_wknd else QColor("#E2B9B4")
                elif is_wknd:
                    fg_c = QColor("#C06C62")
                hl = self._highlighted_dates.get(qd)
                if hl is not None and in_month:
                    bg_c = QColor(hl[0])
                    if hl[1]:
                        fg_c = QColor(hl[1])

            # Selected date styling:
            # - When workload heat-map provider is active, keep the Variant B soft fill and draw a crisp dark-green 2px border!
            # - In regular tabs, fill selected tile with accent green & crisp white text.
            if is_sel:
                if self._day_info_provider is not None:
                    border_c = accent_c
                    border_w = 2.0
                    if bg_c is None:
                        bg_c = QColor("#EEF7F1")
                else:
                    bg_c = accent_c
                    fg_c = QColor("#FFFFFF")
                    border_c = None
            elif is_hov:
                if bg_c is None:
                    bg_c = QColor("#EEF7F2")
                else:
                    bg_c = bg_c.darker(104)
                border_c = QColor("#8BC4A1")
                border_w = 1.2
            elif is_today:
                border_c = accent_c
                border_w = 1.3

            if bg_c is not None or border_c is not None:
                p.setBrush(bg_c if bg_c is not None else Qt.BrushStyle.NoBrush)
                p.setPen(QPen(border_c, border_w) if border_c is not None else Qt.PenStyle.NoPen)
                p.drawRoundedRect(cell_r, 8.0, 8.0)

            p.setFont(f_day_b if (is_today or is_sel or (self._highlighted_dates.get(qd) is not None and in_month)) else f_day)
            p.setPen(fg_c)
            p.drawText(cell_r, Qt.AlignmentFlag.AlignCenter, str(qd.day()))

            # Tiny green dot under Today's number for instant orientation
            if is_today:
                dot_c = QColor("#FFFFFF") if (is_sel and self._day_info_provider is None) else accent_c
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(dot_c)
                p.drawEllipse(QPointF(cell_r.center().x(), cell_r.bottom() - 4.2), 2.1, 2.1)

        p.end()

    def _hit(self, pos: QPoint) -> Tuple[Optional[QDate], Optional[Dict[str, Any]]]:
        pt = QPointF(pos)
        for rect, qd, info in self._cell_rects:
            if rect.contains(pt):
                return qd, info
        return None, None

    def mouseMoveEvent(self, event) -> None:
        qd, info = self._hit(event.pos())
        if qd != self._hover_date:
            self._hover_date = qd
            self.update()
        if qd is not None:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            tip = str((info or {}).get("tooltip") or "").strip()
            if tip:
                QToolTip.showText(self.mapToGlobal(event.pos()), tip, self)
            else:
                QToolTip.hideText()
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
            QToolTip.hideText()

    def leaveEvent(self, event) -> None:
        if self._hover_date is not None:
            self._hover_date = None
            self.update()
        QToolTip.hideText()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            qd, _info = self._hit(event.pos())
            if qd is not None:
                self._selected = QDate(qd)
                self.update()
                self.date_clicked.emit(QDate(qd))
            event.accept()
            return
        super().mousePressEvent(event)


class ThemedCalendarWidget(QFrame):
    """
    Modern, softly rounded calendar widget matching X-Service's calm green/white aesthetic.
    Replaces boxy QCalendarWidget everywhere in the app while keeping full API compatibility,
    and optionally renders Variant B soft workload heat-map cell fills & hover tooltips.
    """

    clicked = Signal(QDate)

    def __init__(
        self,
        header_hex: str = "#1E6F43",
        accent_hex: str = "#198744",
        sel_hex: str = "#D4EFDF",
        show_today_button: bool = True,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setObjectName("ModernCalendarCard")
        self._header_hex = header_hex or "#1E6F43"
        self._accent_hex = accent_hex or "#198744"
        self._sel_hex = sel_hex or "#D4EFDF"
        cur = QDate.currentDate()
        self._year = cur.year()
        self._month = cur.month()
        self._selected = QDate(cur)

        self.setFixedWidth(346)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(6)

        # Rounded header pill with symmetric vector chevrons
        self._hdr_bar = QFrame()
        self._hdr_bar.setObjectName("ModernCalHeader")
        self._hdr_bar.setFixedHeight(36)
        hl = QHBoxLayout(self._hdr_bar)
        hl.setContentsMargins(6, 3, 6, 3)
        hl.setSpacing(4)

        self._btn_prev = QToolButton()
        self._btn_prev.setFixedSize(28, 28)
        self._btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_prev.setIcon(make_nav_chevron_icon(left=True, color_hex="#FFFFFF", size=13))
        self._btn_prev.setIconSize(QSize(13, 13))
        self._btn_prev.setStyleSheet(
            "QToolButton { background: transparent; border: none; border-radius: 6px; }"
            "QToolButton:hover { background: rgba(255, 255, 255, 45); }"
        )
        self._btn_prev.clicked.connect(lambda: self._step_month(-1))

        self._btn_month_year = QPushButton("")
        self._btn_month_year.setFixedHeight(28)
        self._btn_month_year.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_month_year.setToolTip("Выбрать месяц")
        self._btn_month_year.setStyleSheet(
            "QPushButton { background: transparent; color: #FFFFFF; border: none; border-radius: 6px; "
            "font-size: 10pt; font-weight: 700; padding: 0 10px; }"
            "QPushButton:hover { background: rgba(255, 255, 255, 45); }"
        )
        self._btn_month_year.clicked.connect(self._open_month_menu)

        self._btn_next = QToolButton()
        self._btn_next.setFixedSize(28, 28)
        self._btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_next.setIcon(make_nav_chevron_icon(left=False, color_hex="#FFFFFF", size=13))
        self._btn_next.setIconSize(QSize(13, 13))
        self._btn_next.setStyleSheet(
            "QToolButton { background: transparent; border: none; border-radius: 6px; }"
            "QToolButton:hover { background: rgba(255, 255, 255, 45); }"
        )
        self._btn_next.clicked.connect(lambda: self._step_month(1))

        hl.addWidget(self._btn_prev)
        hl.addStretch(1)
        hl.addWidget(self._btn_month_year)
        hl.addStretch(1)
        hl.addWidget(self._btn_next)
        root.addWidget(self._hdr_bar)

        self._grid = _SoftCalendarGrid(self)
        self._grid.date_clicked.connect(self._on_grid_clicked)
        root.addWidget(self._grid)

        if show_today_button:
            foot = QHBoxLayout()
            foot.setContentsMargins(2, 0, 2, 0)
            foot.addStretch(1)
            self._btn_today = QPushButton("Сегодня")
            self._btn_today.setFixedHeight(28)
            self._btn_today.setCursor(Qt.CursorShape.PointingHandCursor)
            self._btn_today.setStyleSheet(
                "QPushButton { background: #EAFAF1; color: #145A32; border: 1px solid #A9DFBF; "
                "border-radius: 7px; font-weight: 600; font-size: 8.8pt; padding: 0 14px; }"
                "QPushButton:hover { background: #D4EFDF; border-color: #198744; }"
            )
            self._btn_today.clicked.connect(self._pick_today)
            foot.addWidget(self._btn_today)
            root.addLayout(foot)

        self.apply_colors(self._header_hex, self._accent_hex, self._sel_hex)
        self._sync_header_label()

    def apply_colors(self, header_hex: str, accent_hex: str, sel_hex: str) -> None:
        self._header_hex = header_hex or "#1E6F43"
        self._accent_hex = accent_hex or "#198744"
        self._sel_hex = sel_hex or "#D4EFDF"
        self.setStyleSheet(
            f"QFrame#ModernCalendarCard {{ background-color: #FFFFFF; border: 1.5px solid {self._accent_hex}; border-radius: 12px; }}"
        )
        self._hdr_bar.setStyleSheet(
            f"QFrame#ModernCalHeader {{ background-color: {self._header_hex}; border: none; border-radius: 8px; }}"
        )
        self._grid.set_colors(self._accent_hex, self._sel_hex)

    def set_day_info_provider(self, provider: Optional[Callable[[Any], Optional[Dict[str, Any]]]]) -> None:
        self._grid.set_day_info_provider(provider)

    def _sync_header_label(self) -> None:
        m_lbl = _CAL_MONTHS_RU[self._month] if 1 <= self._month <= 12 else str(self._month)
        self._btn_month_year.setText(f"{m_lbl} {self._year}")

    def _step_month(self, delta: int) -> None:
        m = self._month + int(delta)
        y = self._year
        while m < 1:
            m += 12
            y -= 1
        while m > 12:
            m -= 12
            y += 1
        self.setCurrentPage(y, m)

    def _open_month_menu(self) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #FFFFFF; border: 1px solid #BDCAC2; border-radius: 7px; padding: 3px; }"
            "QMenu::item { padding: 5px 14px; border-radius: 4px; color: #1C2833; }"
            "QMenu::item:selected { background: #D4EFDF; color: #145A32; }"
        )
        for m_i in range(1, 13):
            act = menu.addAction(f"{_CAL_MONTHS_RU[m_i]} {self._year}")
            if m_i == self._month:
                f = act.font()
                f.setBold(True)
                act.setFont(f)
            act.triggered.connect(lambda _c=False, mi=m_i: self.setCurrentPage(self._year, mi))
        menu.addSeparator()
        act_py = menu.addAction(f"← {self._year - 1} год")
        act_py.triggered.connect(lambda: self.setCurrentPage(self._year - 1, self._month))
        act_ny = menu.addAction(f"→ {self._year + 1} год")
        act_ny.triggered.connect(lambda: self.setCurrentPage(self._year + 1, self._month))
        pos = self._btn_month_year.mapToGlobal(QPoint(0, self._btn_month_year.height() + 2))
        menu.exec(pos)

    def _on_grid_clicked(self, qd: QDate) -> None:
        self._selected = QDate(qd)
        self.clicked.emit(QDate(qd))

    def _pick_today(self) -> None:
        td = QDate.currentDate()
        self.setSelectedDate(td)
        self.setCurrentPage(td.year(), td.month())
        self.clicked.emit(QDate(td))

    # --- QCalendarWidget-compatible API ---
    def setSelectedDate(self, qdate: QDate) -> None:
        if qdate and qdate.isValid():
            self._selected = QDate(qdate)
            self._grid.set_selected(self._selected)

    def selectedDate(self) -> QDate:
        return QDate(self._selected)

    def setCurrentPage(self, year: int, month: int) -> None:
        self._year = int(year)
        self._month = max(1, min(12, int(month)))
        self._sync_header_label()
        self._grid.set_page(self._year, self._month)

    def setDateTextFormat(self, qdate: QDate, fmt: QTextCharFormat) -> None:
        if not qdate or not qdate.isValid():
            return
        bg = fmt.background().color() if fmt.background().style() != Qt.BrushStyle.NoBrush else None
        fg = fmt.foreground().color() if fmt.foreground().style() != Qt.BrushStyle.NoBrush else None
        if bg is not None and bg.isValid():
            self._grid.set_date_highlight(qdate, bg.name(), fg.name() if (fg is not None and fg.isValid()) else "#145A32")
        else:
            self._grid.set_date_highlight(qdate, "", "")

    def setGridVisible(self, _visible: bool) -> None:
        pass

    def setVerticalHeaderFormat(self, _fmt) -> None:
        pass

    def setFirstDayOfWeek(self, _dow) -> None:
        pass


class _DismissablePopupFrame(QFrame):
    """
    Popup frame that closes immediately on outside click or Esc without swallowing outside clicks.
    When allow_child_popups=True (e.g. QComboBox inside PrinterWorksPopupButton), uses Tool window
    + global app eventFilter so inner dropdowns never prematurely close the outer panel.
    """

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        allow_child_popups: bool = False,
        mask_radius: float = 0.0,
    ):
        self._allow_child_popups = bool(allow_child_popups)
        self._mask_radius: float = float(mask_radius or 0.0)
        flags = (
            (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
            if self._allow_child_popups
            else (Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        )
        super().__init__(parent, flags)
        self.closed_at: float = 0.0
        self._app_filter_installed: bool = False
        if not self._allow_child_popups:
            self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.destroyed.connect(self._remove_app_filter)

    def _install_app_filter(self) -> None:
        if self._allow_child_popups and not self._app_filter_installed:
            app_inst = QApplication.instance()
            if app_inst is not None:
                app_inst.installEventFilter(self)
                self._app_filter_installed = True

    def _remove_app_filter(self, *_args) -> None:
        if self._app_filter_installed:
            app_inst = QApplication.instance()
            if app_inst is not None:
                try:
                    app_inst.removeEventFilter(self)
                except Exception:
                    pass
            self._app_filter_installed = False

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._mask_radius > 0.0:
            apply_rounded_popup_mask(self, self._mask_radius)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._mask_radius > 0.0:
            apply_rounded_popup_mask(self, self._mask_radius)
        self._install_app_filter()

    def hideEvent(self, event) -> None:
        self._remove_app_filter()
        self.closed_at = time.monotonic()
        super().hideEvent(event)

    def eventFilter(self, obj, event) -> bool:
        if self._allow_child_popups and self.isVisible():
            etype = event.type()
            if etype == QEvent.Type.ApplicationDeactivate:
                self.hide()
                return False
            if etype in (QEvent.Type.MouseButtonPress, QEvent.Type.NonClientAreaMouseButtonPress):
                gp = QCursor.pos()
                if self.frameGeometry().contains(gp):
                    return False
                # Ignore clicks inside an open child QComboBox / QMenu popup
                active_pop = QApplication.activePopupWidget()
                if active_pop is not None and active_pop.frameGeometry().contains(gp):
                    return False
                w_at = QApplication.widgetAt(gp)
                if w_at is not None and (w_at is self or self.isAncestorOf(w_at)):
                    return False
                self.hide()
                return False
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)


class UnifiedSelectBox(QWidget):
    """
    Dropdown selector styled 100% identically to LiveSearchBox ('Картридж'):
    clean white button body + identical flat 26px ▼ right compartment + native QMenu popup!
    Using QMenu guarantees instant OS-level dismissal on any outside click or Esc (zero sticking)
    and eliminates the ugly gray QListWidget focus rectangle around the selected item.
    """

    currentTextChanged = Signal(str)
    currentIndexChanged = Signal(int)

    def __init__(
        self,
        min_width: int = 92,
        accent_hex: str = "#198744",
        fixed_width: int = 0,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._items: List[Tuple[str, Any]] = []
        self._index: int = -1
        self._accent_hex = accent_hex
        self._menu_closed_at: float = 0.0

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.main_btn = QPushButton("")
        self.main_btn.setObjectName("UnifiedSelectLeft")
        self.main_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.main_btn.setFixedHeight(28)
        self.main_btn.setMinimumWidth(max(46, (fixed_width or min_width) - 26))

        self.arrow_btn = QPushButton("▼")
        self.arrow_btn.setObjectName("LiveSearchBtn")
        self.arrow_btn.setFixedSize(26, 28)
        self.arrow_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.arrow_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        lay.addWidget(self.main_btn, 1)
        lay.addWidget(self.arrow_btn)
        self.setFixedHeight(28)
        if fixed_width > 0:
            self.setFixedWidth(int(fixed_width))
            self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFocusProxy(self.main_btn)

        self._menu = QMenu(self)
        self._menu.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
        self._menu.aboutToHide.connect(self._on_menu_about_to_hide)
        self._apply_popup_style()

        self.main_btn.clicked.connect(self._toggle_popup)
        self.arrow_btn.clicked.connect(self._toggle_popup)

    def _on_menu_about_to_hide(self) -> None:
        self._menu_closed_at = time.monotonic()

    def _apply_popup_style(self) -> None:
        self._menu.setStyleSheet(
            f"""
            QMenu {{
                background-color: #FFFFFF;
                border: 1.5px solid {self._accent_hex};
                border-radius: 6px;
                padding: 3px;
                font-size: 10pt;
            }}
            QMenu::item {{
                padding: 6px 14px;
                border-radius: 4px;
                color: #1C2833;
                background-color: transparent;
            }}
            QMenu::item:selected {{
                background-color: #D4EFDF;
                color: #145A32;
            }}
            """
        )

    def set_accent(self, accent_hex: str) -> None:
        self._accent_hex = accent_hex
        self._apply_popup_style()

    def clear(self) -> None:
        self._items.clear()
        self._index = -1
        self.main_btn.setText("")

    def addItem(self, text: str, data: Any = None) -> None:
        self._items.append((str(text), data if data is not None else text))
        if self._index < 0:
            self._index = 0
            self.main_btn.setText(self._items[0][0])

    def addItems(self, texts: List[str]) -> None:
        for t in texts:
            self.addItem(t, t)

    def count(self) -> int:
        return len(self._items)

    def itemText(self, idx: int) -> str:
        return self._items[idx][0] if 0 <= idx < len(self._items) else ""

    def currentText(self) -> str:
        return self._items[self._index][0] if 0 <= self._index < len(self._items) else ""

    def currentData(self) -> Any:
        return self._items[self._index][1] if 0 <= self._index < len(self._items) else None

    def currentIndex(self) -> int:
        return self._index

    def findText(self, text: str) -> int:
        t_low = (text or "").strip().lower()
        for i, (lbl, _d) in enumerate(self._items):
            if lbl.lower() == t_low:
                return i
        return -1

    def findData(self, data: Any) -> int:
        for i, (_lbl, d) in enumerate(self._items):
            if d == data:
                return i
        return -1

    def setCurrentIndex(self, idx: int) -> None:
        if 0 <= idx < len(self._items):
            changed = idx != self._index
            self._index = idx
            self.main_btn.setText(self._items[idx][0])
            if changed and not self.signalsBlocked():
                self.currentIndexChanged.emit(idx)
                self.currentTextChanged.emit(self._items[idx][0])

    def setCurrentText(self, text: str) -> None:
        idx = self.findText(text)
        if idx >= 0:
            self.setCurrentIndex(idx)

    def setEnabled(self, enabled: bool) -> None:
        super().setEnabled(enabled)
        self.main_btn.setEnabled(enabled)
        self.arrow_btn.setEnabled(enabled)

    def _toggle_popup(self) -> None:
        if not self.isEnabled() or not self._items:
            return
        if self._menu.isVisible():
            self._menu.close()
            return
        if (time.monotonic() - self._menu_closed_at) < 0.22:
            return

        self._menu.clear()
        self._menu.setMinimumWidth(max(self.width(), 130))
        active_act: Optional[QAction] = None

        for idx, (lbl, _d) in enumerate(self._items):
            act = QAction(lbl, self._menu)
            if idx == self._index:
                f = act.font()
                f.setBold(True)
                act.setFont(f)
                active_act = act
            act.triggered.connect(lambda _chk=False, i=idx: self.setCurrentIndex(i))
            self._menu.addAction(act)

        if active_act is not None:
            self._menu.setActiveAction(active_act)

        pos = self.mapToGlobal(QPoint(0, self.height() + 2))
        self._menu.exec(pos)


class UnifiedDatePicker(QWidget):
    """
    Date input styled 100% identically to LiveSearchBox ('Картридж'):
    generous date QLineEdit (fits '28.11.2026' completely!) + flat 26px ▼ button opening ThemedCalendarWidget.
    """

    dateChanged = Signal(QDate)

    def __init__(
        self,
        initial_date: Optional[QDate] = None,
        header_hex: str = "#1E6F43",
        accent_hex: str = "#198744",
        sel_hex: str = "#D4EFDF",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._date: QDate = initial_date if (initial_date and initial_date.isValid()) else QDate.currentDate()

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.line_edit = QLineEdit(self._date.toString("dd.MM.yyyy"))
        self.line_edit.setObjectName("LiveSearchEdit")
        self.line_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.line_edit.setFixedWidth(96)
        self.line_edit.setFixedHeight(28)
        self.line_edit.editingFinished.connect(self._commit_text)

        self.arrow_btn = QPushButton("▼")
        self.arrow_btn.setObjectName("LiveSearchBtn")
        self.arrow_btn.setFixedSize(26, 28)
        self.arrow_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.arrow_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        lay.addWidget(self.line_edit)
        lay.addWidget(self.arrow_btn)
        self.setFixedSize(122, 28)
        self.setFocusProxy(self.line_edit)

        self._popup = _DismissablePopupFrame(self, mask_radius=12.0)
        self._popup.setStyleSheet("QFrame { background: #FFFFFF; border: none; }")
        p_lay = QVBoxLayout(self._popup)
        p_lay.setContentsMargins(0, 0, 0, 0)
        self._cal = ThemedCalendarWidget(header_hex=header_hex, accent_hex=accent_hex, sel_hex=sel_hex)
        self._cal.clicked.connect(self._on_cal_clicked)
        p_lay.addWidget(self._cal)

        self.arrow_btn.clicked.connect(self._toggle_popup)

    def date(self) -> QDate:
        self._commit_text()
        return self._date

    def setDate(self, qdate: QDate) -> None:
        if qdate and qdate.isValid():
            self._date = qdate
            self.line_edit.setText(qdate.toString("dd.MM.yyyy"))

    def _commit_text(self) -> None:
        qd = parse_flexible_date(self.line_edit.text())
        if qd and qd.isValid():
            changed = qd != self._date
            self._date = qd
            self.line_edit.setText(qd.toString("dd.MM.yyyy"))
            if changed:
                self.dateChanged.emit(qd)
        else:
            self.line_edit.setText(self._date.toString("dd.MM.yyyy"))

    def _toggle_popup(self) -> None:
        if self._popup.isVisible():
            self._popup.hide()
            return
        if (time.monotonic() - self._popup.closed_at) < 0.25:
            return
        self._commit_text()
        self._cal.setSelectedDate(self._date)
        self._cal.setCurrentPage(self._date.year(), self._date.month())
        self._popup.adjustSize()
        pos = self.mapToGlobal(QPoint(0, self.height() + 4))
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            if pos.x() + self._popup.width() > avail.right():
                pos.setX(max(avail.left() + 4, avail.right() - self._popup.width() - 4))
            if pos.y() + self._popup.height() > avail.bottom():
                pos.setY(max(avail.top() + 4, self.mapToGlobal(QPoint(0, 0)).y() - self._popup.height() - 4))
        self._popup.move(pos)
        self._popup.show()

    def _on_cal_clicked(self, qdate: QDate) -> None:
        self._popup.hide()
        self.setDate(qdate)
        self.dateChanged.emit(qdate)


class RepairPopupButton(QWidget):
    """Floating popup button for Repair checkboxes styled identically to LiveSearchBox."""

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
        self.setFixedHeight(28)
        self.setFocusProxy(self.main_btn)

        self._popup = _DismissablePopupFrame(self)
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
        self._grid = QGridLayout(self._grid_host)
        self._grid.setContentsMargins(2, 2, 2, 2)
        self._grid.setHorizontalSpacing(14)
        self._grid.setVerticalSpacing(6)
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, 1)
        self._popup_lay.addWidget(self._grid_host)

        bottom_row = QHBoxLayout()
        bottom_row.setContentsMargins(0, 2, 0, 0)
        bottom_row.setSpacing(6)
        self._btn_add_part = QPushButton("+ Добавить деталь")
        self._btn_add_part.setProperty("smallBtn", True)
        self._btn_add_part.clicked.connect(self._on_add_part)
        self._btn_clear = QPushButton("Сбросить")
        self._btn_clear.setProperty("smallBtn", True)
        self._btn_clear.clicked.connect(self.clear_selection)
        self._btn_apply = QPushButton("Применить")
        self._btn_apply.setObjectName("PrimaryBtn")
        self._btn_apply.setProperty("smallBtn", True)
        self._btn_apply.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_apply.clicked.connect(self._on_apply)
        bottom_row.addWidget(self._btn_add_part)
        bottom_row.addStretch()
        bottom_row.addWidget(self._btn_clear)
        bottom_row.addWidget(self._btn_apply)
        self._popup_lay.addLayout(bottom_row)

        self.main_btn.clicked.connect(self._toggle_popup)
        self.arrow_btn.clicked.connect(self._toggle_popup)

    def set_parts(self, parts: List[str], keep_checked: bool = True) -> None:
        prev = {cb.text().lower() for cb in self._checkboxes if cb.isChecked()} if keep_checked else set()
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._checkboxes.clear()

        idx = 0
        for name in parts:
            clean = str(name or "").strip()
            if not clean:
                continue
            cb = QCheckBox(clean)
            cb.setFixedHeight(24)
            if clean.lower() in prev:
                cb.setChecked(True)
            cb.toggled.connect(self._on_cb_toggled)
            self._checkboxes.append(cb)
            self._grid.addWidget(cb, idx // 2, idx % 2)
            idx += 1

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

    def _on_apply(self) -> None:
        self._popup.hide()
        self.selection_changed.emit()

    def _toggle_popup(self) -> None:
        if self._popup.isVisible():
            self._popup.hide()
            return
        if (time.monotonic() - self._popup.closed_at) < 0.25:
            return
        popup_w = 430
        self._grid_host.setFixedWidth(popup_w - 22)
        rows_cnt = max(1, (len(self._checkboxes) + 1) // 2)
        h_needed = rows_cnt * 30 + 66
        pos = self.mapToGlobal(QPoint(0, self.height() + 3))
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            if pos.x() + popup_w > avail.right():
                pos.setX(max(avail.left() + 4, avail.right() - popup_w - 4))
            if pos.y() + h_needed > avail.bottom():
                pos.setY(max(avail.top() + 4, self.mapToGlobal(QPoint(0, 0)).y() - h_needed - 4))
        self._popup.setGeometry(pos.x(), pos.y(), popup_w, max(100, h_needed))
        self._popup.show()


class CalendarJumpButton(QWidget):
    """Unified-style calendar button opening a clean ThemedCalendarWidget."""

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
        self.setFixedHeight(28)
        self.setToolTip("Открыть календарь и перейти к выбранному дню")

        self._popup = _DismissablePopupFrame(self, mask_radius=12.0)
        self._popup.setStyleSheet("QFrame { background: #FFFFFF; border: none; }")
        p_lay = QVBoxLayout(self._popup)
        p_lay.setContentsMargins(0, 0, 0, 0)

        self._cal = ThemedCalendarWidget(header_hex=header_hex, accent_hex=accent_hex, sel_hex=sel_hex)
        self._cal.clicked.connect(self._on_date_clicked)
        p_lay.addWidget(self._cal)

        self._highlighted_dates: Set[QDate] = set()
        self._latest_date: Optional[QDate] = None
        self.main_btn.clicked.connect(self._toggle_popup)
        self.arrow_btn.clicked.connect(self._toggle_popup)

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
        if (time.monotonic() - self._popup.closed_at) < 0.25:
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

        btn_ok = QPushButton("ОК")
        btn_ok.setObjectName("PrimaryBtn")
        btn_ok.setFixedWidth(46)
        btn_ok.setCursor(Qt.CursorShape.PointingHandCursor)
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
    Live-search input with pinned top items, popularity-ordered filtering,
    select-all on focus, and optional open-on-empty-click (for Клиент).
    """

    textChanged = Signal(str)
    textEdited = Signal(str)
    itemSelected = Signal(str)

    def __init__(
        self,
        placeholder: str = "",
        pinned_items: Optional[List[str]] = None,
        select_all_on_focus: bool = False,
        open_on_empty_click: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._pinned: List[str] = list(pinned_items or [])
        self._all_items: List[str] = []
        self._select_all_on_focus: bool = select_all_on_focus
        self._open_on_empty_click: bool = open_on_empty_click

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.line_edit = QLineEdit()
        self.line_edit.setPlaceholderText(placeholder)
        self.line_edit.setObjectName("LiveSearchEdit")
        self.line_edit.setFixedHeight(28)

        self.drop_btn = QPushButton("▼")
        self.drop_btn.setObjectName("LiveSearchBtn")
        self.drop_btn.setFixedSize(26, 28)
        self.setFixedHeight(28)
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
                outline: 0;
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

        self._global_filter_on: bool = False
        self.line_edit.textEdited.connect(self._on_user_edited)
        self.line_edit.textChanged.connect(self.textChanged.emit)
        self.drop_btn.clicked.connect(self._toggle_full_popup)
        self.popup.itemPressed.connect(self._on_popup_item_clicked)
        self.line_edit.installEventFilter(self)
        self.destroyed.connect(self._uninstall_global_filter)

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
        self.textEdited.emit(text)
        self._populate_and_show(query=text, show_all=False)

    def _toggle_full_popup(self) -> None:
        if self.popup.isVisible():
            self.hide_popup()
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

        # CRITICAL: bind Tool popup to the active top-level window (e.g. modal QDialog)
        # so Windows modal event filtering NEVER blocks clicks with an error beep!
        owner = self.window()
        if owner is not None and owner is not self.popup and self.popup.parentWidget() is not owner:
            self.popup.setParent(
                owner,
                Qt.WindowType.Tool
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint,
            )
            self.popup.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self.popup.setCurrentRow(0)
        row_h = max(26, self.popup.sizeHintForRow(0))
        vis_rows = min(10, len(matches))
        pop_h = vis_rows * row_h + 10
        pop_w = max(self.width(), 240)
        pos = self.mapToGlobal(QPoint(0, self.height() + 2))
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            if pos.x() + pop_w > avail.right():
                pos.setX(max(avail.left() + 4, avail.right() - pop_w - 4))
            if pos.y() + pop_h > avail.bottom():
                pos.setY(max(avail.top() + 4, self.mapToGlobal(QPoint(0, 0)).y() - pop_h - 2))
        self.popup.setGeometry(pos.x(), pos.y(), pop_w, pop_h)
        self.popup.show()
        self.popup.raise_()
        self._install_global_filter()

    def _install_global_filter(self) -> None:
        if not self._global_filter_on:
            app_inst = QApplication.instance()
            if app_inst is not None:
                app_inst.installEventFilter(self)
                self._global_filter_on = True

    def _uninstall_global_filter(self, *_args) -> None:
        if self._global_filter_on:
            app_inst = QApplication.instance()
            if app_inst is not None:
                try:
                    app_inst.removeEventFilter(self)
                except Exception:
                    pass
            self._global_filter_on = False

    def _on_popup_item_clicked(self, item: QListWidgetItem) -> None:
        if item:
            val = item.text()
            self.line_edit.setText(val)
            self.hide_popup()
            self.itemSelected.emit(val)

    def hide_popup(self) -> None:
        self._uninstall_global_filter()
        if self.popup.isVisible():
            self.popup.hide()

    def hideEvent(self, event) -> None:
        self.hide_popup()
        super().hideEvent(event)

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()
        if self.popup.isVisible():
            if etype in (QEvent.Type.ApplicationDeactivate, QEvent.Type.WindowDeactivate):
                if obj is self.window() or etype == QEvent.Type.ApplicationDeactivate:
                    self.hide_popup()
                    return False
            elif etype in (QEvent.Type.MouseButtonPress, QEvent.Type.NonClientAreaMouseButtonPress):
                gp = QCursor.pos()
                in_popup = self.popup.frameGeometry().contains(gp)
                tl = self.mapToGlobal(QPoint(0, 0))
                in_self = QRect(tl.x(), tl.y(), self.width(), self.height()).contains(gp)
                if not in_popup and not in_self:
                    self.hide_popup()
                    return False  # Never swallow the click — pass straight through to the clicked control!
            elif etype in (QEvent.Type.Move, QEvent.Type.Resize) and obj is self.window():
                self.hide_popup()
                return False

        if obj is self.line_edit:
            if etype == QEvent.Type.MouseButtonRelease and self._open_on_empty_click:
                if not self.line_edit.text().strip() and not self.popup.isVisible():
                    self._populate_and_show(query="", show_all=True)
            elif etype == QEvent.Type.FocusIn and self._select_all_on_focus:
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
                    self.hide_popup()
                    return True
            elif etype == QEvent.Type.FocusOut:
                QTimer.singleShot(140, self._hide_if_unfocused)
        return super().eventFilter(obj, event)

    def _hide_if_unfocused(self) -> None:
        if not self.line_edit.hasFocus() and not self.popup.underMouse():
            self.hide_popup()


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
        if isinstance(w, (LiveSearchBox, UnifiedDatePicker)):
            return w.line_edit
        if isinstance(w, (RepairPopupButton, PrinterWorksPopupButton, UnifiedSelectBox)):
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

                return self._move(idx, +1 if key == Qt.Key.Key_Right else -1)
        return super().eventFilter(obj, event)


class TableGearOverlay(QObject):
    """
    Anchors the white ⚙ gear button cleanly right at the end of the visible table columns
    (or clamped to the viewport right edge), finishing the dark header bar cleanly with zero overhang.
    """

    clicked = Signal()

    def __init__(self, table_view: QTableView, header_hex: str = "#145A32", parent=None):
        super().__init__(parent or table_view)
        self._table = table_view
        self.btn = QPushButton(table_view)
        self.btn.setIcon(make_gear_icon("#FFFFFF", size=15))
        self.btn.setIconSize(QSize(15, 15))
        self.btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn.setToolTip("Настройки отображения таблицы (обновляются на лету)")
        self.btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.apply_color(header_hex)
        self.btn.clicked.connect(self.clicked.emit)

        hdr = self._table.horizontalHeader()
        self._table.installEventFilter(self)
        hdr.installEventFilter(self)
        hdr.sectionResized.connect(lambda _i, _o, _n: self.reposition())
        self._table.horizontalScrollBar().valueChanged.connect(lambda _v: self.reposition())
        QTimer.singleShot(0, self.reposition)

    def apply_color(self, header_hex: str) -> None:
        base_col = QColor(header_hex)
        hover_hex = base_col.lighter(120).name()
        press_hex = base_col.darker(112).name()
        self.btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {header_hex};
                border: none;
                border-left: 1px solid rgba(255, 255, 255, 55);
                border-top-left-radius: 0px;
                border-bottom-left-radius: 0px;
                border-bottom-right-radius: 0px;
                border-top-right-radius: 5px;
                padding: 0px;
                margin: 0px;
            }}
            QPushButton:hover {{
                background-color: {hover_hex};
            }}
            QPushButton:pressed {{
                background-color: {press_hex};
            }}
            """
        )

    def reposition(self) -> None:
        hdr = self._table.horizontalHeader()
        hdr_pos = hdr.pos()
        h = max(26, hdr.height())
        w = 32
        cols_right = hdr_pos.x() + hdr.length() - hdr.offset()
        max_x = self._table.width() - w
        # Overlap by 1px on the left so there is ZERO white seam between last column header and gear button
        x = min(cols_right - 1, max_x) if cols_right > 40 else max_x
        x = max(0, x)
        self.btn.setGeometry(x, hdr_pos.y(), w, h)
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
    fallback_key: str = "",
) -> None:
    """
    Makes all columns manually resizable and auto-saves widths to local config.json per PC.
    Preserves saved widths for hidden or stretched columns so startup / toggling never clobbers them.
    """
    col_count = len(default_widths)
    header.setProperty("_restoring_widths", True)
    header.setStretchLastSection(False)
    for col in range(col_count):
        header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)

    saved = config.get_column_widths(table_key, fallback_key=fallback_key)
    widths = list(saved) if len(saved) == col_count else list(default_widths)
    for col, w in enumerate(widths):
        header.resizeSection(col, max(30, int(w)))
    header.setProperty("_restoring_widths", False)

    debounce = QTimer(header)
    debounce.setSingleShot(True)
    debounce.setInterval(350)

    def _save_now() -> None:
        if header.property("_restoring_widths"):
            return
        prev = config.get_column_widths(table_key, fallback_key=fallback_key)
        base = list(prev) if len(prev) == col_count else list(default_widths)
        cur = []
        for c in range(col_count):
            sz = header.sectionSize(c)
            if (
                header.isSectionHidden(c)
                or header.sectionResizeMode(c) == QHeaderView.ResizeMode.Stretch
                or sz < 28
            ):
                cur.append(max(30, int(base[c])))
            else:
                cur.append(max(30, int(sz)))
        config.set_column_widths(table_key, cur)

    def _on_section_resized(col: int, _old: int, new_sz: int) -> None:
        if header.property("_restoring_widths"):
            return
        if col < 0 or col >= col_count:
            return
        if header.isSectionHidden(col) or header.sectionResizeMode(col) == QHeaderView.ResizeMode.Stretch:
            return
        if new_sz >= 28:
            debounce.start()

    def _flush_now() -> None:
        if debounce.isActive():
            debounce.stop()
            _save_now()

    debounce.timeout.connect(_save_now)
    header.sectionResized.connect(_on_section_resized)
    header._flush_column_widths = _flush_now


class PrinterWorksPopupButton(QWidget):
    """
    Standard repair works popup for PrintersTab:
    - Aligned list of works with quick filter
    - Component manufacturer dropdown (—, Ориг., CET, Hi-Black, editable in Catalog) before price
    - Inline price input (clean 'цена' placeholder, no '?' and no 'Ориентир' column)
    - Live formula & total sum preview
    - Formats selected works cleanly: 'Термоплёнка CET (2500)'
    """

    add_work_requested = Signal()
    selection_changed = Signal()

    def __init__(self, title: str = "Типовые работы", accent_hex: str = "#2874A6", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._base_title = title
        self._accent_hex = accent_hex
        self._rows: List[Dict[str, Any]] = []
        self._brands: List[str] = ["Ориг.", "CET", "Hi-Black"]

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
        self.setFixedHeight(28)
        self.setFocusProxy(self.main_btn)

        self._popup = _DismissablePopupFrame(self, allow_child_popups=True)
        self._popup.setObjectName("PrinterWorksPopup")
        self._popup.setStyleSheet(
            f"""
            QFrame#PrinterWorksPopup {{
                background-color: #FFFFFF;
                border: 1.5px solid {self._accent_hex};
                border-radius: 8px;
            }}
            """
        )
        p_lay = QVBoxLayout(self._popup)
        p_lay.setContentsMargins(10, 8, 10, 8)
        p_lay.setSpacing(6)

        self._filter_edit = QLineEdit()
        self._filter_edit.setFixedHeight(28)
        self._filter_edit.setPlaceholderText("Быстрый фильтр работ...")
        self._filter_edit.setClearButtonEnabled(True)
        self._filter_edit.textChanged.connect(self._apply_filter)
        p_lay.addWidget(self._filter_edit)

        hdr_row = QHBoxLayout()
        hdr_row.setContentsMargins(8, 0, 16, 0)
        hdr_row.setSpacing(8)
        h1 = QLabel("Выполненная работа")
        h1.setStyleSheet("font-size: 8.5pt; font-weight: 700; color: #566573;")
        h_brand = QLabel("Производитель")
        h_brand.setFixedWidth(104)
        h_brand.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h_brand.setStyleSheet("font-size: 8.5pt; font-weight: 700; color: #566573;")
        h2 = QLabel("Цена (₽)")
        h2.setFixedWidth(84)
        h2.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h2.setStyleSheet("font-size: 8.5pt; font-weight: 700; color: #566573;")
        hdr_row.addWidget(h1, 1)
        hdr_row.addWidget(h_brand)
        hdr_row.addWidget(h2)
        p_lay.addLayout(hdr_row)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        self._list_host = QWidget()
        self._list_host.setObjectName("PrnWorksListHost")
        self._list_host.setStyleSheet("QWidget#PrnWorksListHost { background: transparent; }")
        self._list_lay = QVBoxLayout(self._list_host)
        self._list_lay.setContentsMargins(0, 0, 4, 0)
        self._list_lay.setSpacing(4)
        self._list_lay.addStretch(1)
        self._scroll.setWidget(self._list_host)
        p_lay.addWidget(self._scroll, 1)

        sum_box = QFrame()
        sum_box.setStyleSheet(
            "QFrame { background-color: #F4F9F6; border: 1px solid #A9DFBF; border-radius: 6px; }"
        )
        sb_lay = QHBoxLayout(sum_box)
        sb_lay.setContentsMargins(10, 6, 10, 6)
        self._formula_lbl = QLabel("Отметьте работы, при необходимости выберите производителя и укажите цены")
        self._formula_lbl.setStyleSheet("color: #566573; font-size: 8.8pt; border: none; background: transparent;")
        self._total_lbl = QLabel("")
        self._total_lbl.setStyleSheet("color: #145A32; font-size: 10pt; font-weight: 700; border: none; background: transparent;")
        sb_lay.addWidget(self._formula_lbl, 1)
        sb_lay.addWidget(self._total_lbl)
        p_lay.addWidget(sum_box)

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        btn_add = QPushButton("+ Своя работа")
        btn_add.setFixedHeight(28)
        btn_add.clicked.connect(self._on_add_work)
        btn_clr = QPushButton("Сброс")
        btn_clr.setFixedHeight(28)
        btn_clr.clicked.connect(self.clear_selection)
        btn_ok = QPushButton("Применить")
        btn_ok.setObjectName("PrimaryBtn")
        btn_ok.setFixedHeight(28)
        btn_ok.clicked.connect(self._on_apply)
        bottom.addWidget(btn_add)
        bottom.addStretch()
        bottom.addWidget(btn_clr)
        bottom.addWidget(btn_ok)
        p_lay.addLayout(bottom)

        self.main_btn.clicked.connect(self._toggle_popup)
        self.arrow_btn.clicked.connect(self._toggle_popup)

    def set_works(
        self,
        works: List[str],
        default_prices: Optional[Dict[str, int]] = None,
        brands: Optional[List[str]] = None,
        keep_checked: bool = True,
    ) -> None:
        if brands is not None:
            clean_brands: List[str] = []
            seen_b = set()
            for b in brands:
                bs = str(b or "").strip()
                if bs and bs.lower() not in seen_b:
                    seen_b.add(bs.lower())
                    clean_brands.append(bs)
            self._brands = clean_brands or ["Ориг.", "CET", "Hi-Black"]

        prev_checked: Dict[str, Tuple[str, str]] = {}
        if keep_checked:
            for r in self._rows:
                if r["cb"].isChecked():
                    b_val = str(r["brand_combo"].currentData() or "")
                    prev_checked[r["name"].lower()] = (r["price_edit"].text().strip(), b_val)

        while self._list_lay.count():
            item = self._list_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._rows.clear()

        price_map = {str(k).strip().lower(): int(v or 0) for k, v in (default_prices or {}).items()}
        seen = set()
        for raw in works:
            clean = str(raw or "").strip()
            if not clean or clean.lower() in seen:
                continue
            seen.add(clean.lower())
            def_p = price_map.get(clean.lower(), 0)

            row_frame = QFrame()
            row_frame.setObjectName("WorkRowCard")
            row_frame.setFixedHeight(34)
            rl = QHBoxLayout(row_frame)
            rl.setContentsMargins(8, 2, 8, 2)
            rl.setSpacing(8)

            cb = QCheckBox(clean)
            cb.setFixedHeight(26)

            bc = QComboBox()
            bc.setFixedSize(104, 26)
            bc.addItem("—", "")
            for b in self._brands:
                bc.addItem(b, b)

            pe = QLineEdit()
            pe.setFixedSize(84, 26)
            pe.setAlignment(Qt.AlignmentFlag.AlignRight)
            pe.setPlaceholderText("цена")

            rl.addWidget(cb, 1)
            rl.addWidget(bc)
            rl.addWidget(pe)

            entry = {
                "name": clean,
                "frame": row_frame,
                "cb": cb,
                "brand_combo": bc,
                "price_edit": pe,
                "default_price": def_p,
            }
            if clean.lower() in prev_checked:
                prev_p, prev_b = prev_checked[clean.lower()]
                cb.setChecked(True)
                pe.setText(prev_p)
                b_idx = bc.findData(prev_b)
                bc.setCurrentIndex(b_idx if b_idx >= 0 else 0)
            else:
                bc.setEnabled(False)
                pe.setEnabled(False)

            cb.toggled.connect(lambda checked, e=entry: self._on_row_toggled(e, checked))
            bc.currentIndexChanged.connect(lambda _i, e=entry: self._on_price_edited(e))
            pe.textChanged.connect(lambda _t, e=entry: self._on_price_edited(e))
            self._style_row_card(entry)
            self._rows.append(entry)
            self._list_lay.addWidget(row_frame)

        self._list_lay.addStretch(1)
        self._update_summary()

    def _style_row_card(self, entry: Dict[str, Any]) -> None:
        checked = entry["cb"].isChecked()
        if checked:
            entry["frame"].setStyleSheet(
                "QFrame#WorkRowCard { background-color: #EAFAF1; border: 1.5px solid #198744; border-radius: 6px; }"
            )
        else:
            entry["frame"].setStyleSheet(
                "QFrame#WorkRowCard { background-color: #FFFFFF; border: 1px solid #DCE4E8; border-radius: 6px; }"
            )

    def _on_row_toggled(self, entry: Dict[str, Any], checked: bool) -> None:
        pe: QLineEdit = entry["price_edit"]
        bc: QComboBox = entry["brand_combo"]
        pe.setEnabled(checked)
        bc.setEnabled(checked)
        if checked and not pe.text().strip() and int(entry["default_price"]) > 0:
            pe.blockSignals(True)
            pe.setText(str(entry["default_price"]))
            pe.blockSignals(False)
        self._style_row_card(entry)
        self._update_summary()
        self.selection_changed.emit()

    def _on_price_edited(self, _entry: Dict[str, Any]) -> None:
        self._update_summary()
        self.selection_changed.emit()

    def _apply_filter(self, text: str) -> None:
        q = (text or "").strip().lower()
        for r in self._rows:
            r["frame"].setVisible((not q) or (q in r["name"].lower()) or r["cb"].isChecked())

    def selected_items(self) -> List[Tuple[str, str, str]]:
        out: List[Tuple[str, str, str]] = []
        for r in self._rows:
            if r["cb"].isChecked():
                b_val = str(r["brand_combo"].currentData() or "").strip()
                out.append((r["name"], b_val, r["price_edit"].text().strip()))
        return out

    def formatted_work_parts(self) -> List[str]:
        parts: List[str] = []
        for name, brand, p_str in self.selected_items():
            clean_p = re.sub(r"\s+", "", p_str or "")
            label = f"{name} {brand}" if brand else name
            if clean_p:
                parts.append(f"{label} ({clean_p})")
            else:
                parts.append(label)
        return parts

    def selected_cost_expression_and_sum(self) -> Tuple[str, int, bool]:
        tokens: List[str] = []
        total = 0
        has_unknown = False
        for _name, _brand, p_str in self.selected_items():
            s = (p_str or "").strip()
            if not s:
                continue
            if "?" in s:
                has_unknown = True
                tokens.append("?")
                continue
            m = re.search(r"\d+(?:[.,]\d+)?", s)
            if m:
                val = int(round(float(m.group(0).replace(",", "."))))
                if val > 0:
                    total += val
                    tokens.append(str(val))
        return " + ".join(tokens), total, has_unknown

    def check_by_name(self, name: str, price_str: str = "") -> None:
        low = (name or "").strip().lower()
        for r in self._rows:
            if r["name"].lower() == low:
                r["cb"].setChecked(True)
                if price_str:
                    r["price_edit"].setText(price_str)
                break
        self._update_summary()

    def clear_selection(self) -> None:
        for r in self._rows:
            r["cb"].blockSignals(True)
            r["cb"].setChecked(False)
            r["cb"].blockSignals(False)
            r["brand_combo"].blockSignals(True)
            r["brand_combo"].setCurrentIndex(0)
            r["brand_combo"].setEnabled(False)
            r["brand_combo"].blockSignals(False)
            r["price_edit"].blockSignals(True)
            r["price_edit"].clear()
            r["price_edit"].setEnabled(False)
            r["price_edit"].blockSignals(False)
            self._style_row_card(r)
        self._update_summary()
        self.selection_changed.emit()

    def _update_summary(self) -> None:
        sel = self.selected_items()
        cnt = len(sel)
        expr, total, has_unk = self.selected_cost_expression_and_sum()
        if expr:
            self._formula_lbl.setText(f"Формула: {expr}")
            tot_txt = f"{total:,} ₽".replace(",", " ") + (" + ?" if has_unk else "")
            self._total_lbl.setText(f"Итого: {tot_txt}")
        elif cnt > 0:
            self._formula_lbl.setText(f"Выбрано работ: {cnt} (цены можно вписать справа)")
            self._total_lbl.setText("")
        else:
            self._formula_lbl.setText("Отметьте работы, выберите производителя и впишите цены")
            self._total_lbl.setText("")

        if cnt > 0:
            lbl = f"{self._base_title} ({cnt})"
            if total > 0:
                lbl = f"{self._base_title} ({cnt} · {total:,} ₽)".replace(",", " ")
            self.main_btn.setText(lbl)
            self.main_btn.setStyleSheet(
                f"QPushButton#UnifiedDropLeft {{ background-color: #EAFAF1; color: #145A32; "
                f"border: 1.5px solid {self._accent_hex}; font-weight: 700; }}"
            )
            self.setToolTip(", ".join(self.formatted_work_parts()))
        else:
            self.main_btn.setText(self._base_title)
            self.main_btn.setStyleSheet("")
            self.setToolTip("Выбрать типовые работы, производителя и указать цены")

    def _on_add_work(self) -> None:
        self._popup.hide()
        self.add_work_requested.emit()

    def _on_apply(self) -> None:
        self._popup.hide()
        self.selection_changed.emit()

    def _toggle_popup(self) -> None:
        if self._popup.isVisible():
            self._popup.hide()
            return
        if (time.monotonic() - self._popup.closed_at) < 0.25:
            return
        self._filter_edit.clear()
        popup_w = 510
        popup_h = min(460, max(230, len(self._rows) * 38 + 150))
        pos = self.mapToGlobal(QPoint(0, self.height() + 3))
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            if pos.x() + popup_w > avail.right():
                pos.setX(max(avail.left() + 4, avail.right() - popup_w - 4))
            if pos.y() + popup_h > avail.bottom():
                pos.setY(max(avail.top() + 4, self.mapToGlobal(QPoint(0, 0)).y() - popup_h - 4))
        self._popup.setGeometry(pos.x(), pos.y(), popup_w, popup_h)
        self._popup.show()
        self._popup.raise_()
