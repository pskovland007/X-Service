import math
import re
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QGridLayout, QLabel, QToolButton, QVBoxLayout, QWidget

STICKER_TOKEN_RE = re.compile(r"^\[\[sticker:([a-z0-9_]+)\]\]$")

WORK_STICKERS: List[Tuple[str, str]] = [
    ("printer", "Принтер"),
    ("refill", "Заправка"),
    ("repair", "В ремонте"),
    ("urgent", "Срочно!"),
    ("done", "Готово!"),
    ("coffee", "Перерыв"),
    ("call", "Звонит клиент"),
    ("ok", "Принято!"),
    ("help", "Помощь!"),
    ("paid", "Оплачено"),
    ("batch", "Партия"),
    ("wait", "Минутку"),
]

STICKER_LABELS: Dict[str, str] = dict(WORK_STICKERS)


def make_sticker_token(sticker_id: str) -> str:
    return f"[[sticker:{sticker_id}]]"


def parse_sticker_token(text: str) -> Optional[str]:
    m = STICKER_TOKEN_RE.match((text or "").strip())
    if not m:
        return None
    sid = m.group(1)
    return sid if sid in STICKER_LABELS else None


def sticker_preview_text(text: str) -> str:
    sid = parse_sticker_token(text)
    if sid:
        return f"Стикер: {STICKER_LABELS.get(sid, sid)}"
    return str(text or "")


def paint_work_sticker(p: QPainter, rect: QRectF, sticker_id: str, phase: float) -> None:
    """Renders crisp, smooth vector animated work stickers (zero external GIFs, Win7 & Win11 safe)."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    cx = rect.center().x()
    cy = rect.center().y()
    S = min(rect.width(), rect.height())
    p.translate(cx, cy)
    sc = S / 64.0
    p.scale(sc, sc)

    t = float(phase)
    wave = math.sin(t)
    wave2 = math.sin(t * 2.0)

    if sticker_id == "printer":
        # Top paper tray
        p.setBrush(QColor("#ECF0F1"))
        p.setPen(QPen(QColor("#566573"), 2.0))
        p.drawRoundedRect(QRectF(-15, -24, 30, 14), 3, 3)
        # Printer body
        p.setBrush(QColor("#2E86C1"))
        p.setPen(QPen(QColor("#1B4F72"), 2.2))
        p.drawRoundedRect(QRectF(-24, -12, 48, 24), 6, 6)
        # Blinking green status LED
        led_col = QColor("#2ECC71") if wave > 0 else QColor("#A9DFBF")
        p.setBrush(led_col)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(16, -4), 3.2, 3.2)
        # Animated emerging sheet of paper
        shift = (t % (2.0 * math.pi)) / (2.0 * math.pi)
        paper_h = 10.0 + 11.0 * shift
        p.setBrush(QColor("#FFFFFF"))
        p.setPen(QPen(QColor("#566573"), 1.8))
        p.drawRoundedRect(QRectF(-14, 6, 28, paper_h), 2, 2)
        p.setPen(QPen(QColor("#85929E"), 1.6))
        if paper_h > 12:
            p.drawLine(QPointF(-9, 11), QPointF(9, 11))
        if paper_h > 16:
            p.drawLine(QPointF(-9, 15.5), QPointF(6, 15.5))

    elif sticker_id == "refill":
        # Toner cartridge cylinder filling up with animated level + sparkles
        p.setBrush(QColor("#F4F6F7"))
        p.setPen(QPen(QColor("#2C3E50"), 2.2))
        p.drawRoundedRect(QRectF(-22, -10, 44, 22), 6, 6)
        fill_frac = 0.25 + 0.70 * (0.5 + 0.5 * wave)
        p.setBrush(QColor("#198744"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(-19, -7, 38 * fill_frac, 16), 4, 4)
        # Gear cap on left
        p.setBrush(QColor("#34495E"))
        p.drawRoundedRect(QRectF(-27, -6, 6, 14), 2, 2)
        # Animated pouring toner drop above
        dy = -24 + 8.0 * ((t % math.pi) / math.pi)
        p.setBrush(QColor("#2C3E50"))
        p.drawEllipse(QPointF(0, dy), 3.6, 4.6)
        # Sparkle
        p.setPen(QPen(QColor("#F1C40F"), 2.0))
        sp = 3.0 + 1.5 * abs(wave2)
        p.drawLine(QPointF(18 - sp, -19), QPointF(18 + sp, -19))
        p.drawLine(QPointF(18, -19 - sp), QPointF(18, -19 + sp))

    elif sticker_id == "repair":
        # Rotating gear + rocking wrench
        p.save()
        p.translate(-8, 4)
        p.rotate((t * 45.0) % 360.0)
        p.setBrush(QColor("#AED6F1"))
        p.setPen(QPen(QColor("#2874A6"), 2.0))
        for i in range(8):
            ang = i * math.pi / 4.0
            p.drawRoundedRect(QRectF(math.cos(ang) * 11 - 3, math.sin(ang) * 11 - 3, 6, 6), 1.5, 1.5)
        p.drawEllipse(QPointF(0, 0), 11, 11)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QPointF(0, 0), 4.5, 4.5)
        p.restore()

        p.save()
        p.translate(10, -4)
        p.rotate(-22.0 + 18.0 * wave)
        p.setBrush(QColor("#F39C12"))
        p.setPen(QPen(QColor("#9A5B06"), 2.0))
        p.drawRoundedRect(QRectF(-4, -18, 8, 34), 3, 3)
        p.drawEllipse(QPointF(0, -18), 8, 7)
        p.setBrush(QColor("#FFFFFF"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRect(QRectF(-3.5, -26, 7, 9))
        p.restore()

    elif sticker_id == "urgent":
        # Flickering flame
        s_y = 1.0 + 0.08 * wave2
        p.scale(1.0, s_y)
        outer = QPainterPath()
        outer.moveTo(0, -25 + 2 * wave)
        outer.cubicTo(14, -10, 22, 2, 16, 16)
        outer.cubicTo(11, 25, -11, 25, -16, 16)
        outer.cubicTo(-22, 2, -14, -10, 0, -25 + 2 * wave)
        p.setBrush(QColor("#E74C3C"))
        p.setPen(QPen(QColor("#922B21"), 1.8))
        p.drawPath(outer)

        inner = QPainterPath()
        inner.moveTo(0, -10 - 2 * wave)
        inner.cubicTo(8, 0, 11, 10, 7, 17)
        inner.cubicTo(4, 21, -4, 21, -7, 17)
        inner.cubicTo(-11, 10, -8, 0, 0, -10 - 2 * wave)
        p.setBrush(QColor("#F4D03F"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPath(inner)

    elif sticker_id == "done":
        # Bouncing green circle with crisp checkmark & radiating sparks
        bounce = -3.0 * abs(wave)
        p.translate(0, bounce)
        p.setBrush(QColor("#198744"))
        p.setPen(QPen(QColor("#145A32"), 2.2))
        p.drawEllipse(QPointF(0, 0), 21, 21)

        pen = QPen(QColor("#FFFFFF"), 4.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(-9, 1), QPointF(-2, 8))
        p.drawLine(QPointF(-2, 8), QPointF(10, -8))

        # Subtle rays
        p.setPen(QPen(QColor("#F1C40F"), 2.2))
        r1 = 24.0
        r2 = 27.0 + 2.5 * abs(wave2)
        for deg in (30, 150, 210, 330):
            rad = math.radians(deg)
            p.drawLine(QPointF(math.cos(rad) * r1, math.sin(rad) * r1), QPointF(math.cos(rad) * r2, math.sin(rad) * r2))

    elif sticker_id == "coffee":
        # Coffee mug with rising animated steam waves
        p.setPen(QPen(QColor("#85929E"), 2.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for sx in (-8, 0, 8):
            path = QPainterPath()
            y_off = ((t * 4.0 + sx) % 8.0) - 4.0
            path.moveTo(sx, -8)
            path.cubicTo(sx - 4, -14 + y_off * 0.4, sx + 4, -19 + y_off * 0.4, sx, -25)
            p.drawPath(path)

        # Handle
        p.setPen(QPen(QColor("#6E2C00"), 3.5))
        p.drawArc(QRectF(10, -2, 13, 16), -90 * 16, 180 * 16)
        # Mug body
        p.setBrush(QColor("#D35400"))
        p.setPen(QPen(QColor("#6E2C00"), 2.2))
        p.drawRoundedRect(QRectF(-17, -5, 31, 25), 5, 5)
        # Coffee rim
        p.setBrush(QColor("#5D2906"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(-1.5, -3), 13, 3.2)

    elif sticker_id == "call":
        # Vibrating phone handset + ringing arcs
        p.save()
        p.rotate(10.0 * math.sin(t * 3.0))
        p.setBrush(QColor("#27AE60"))
        p.setPen(QPen(QColor("#145A32"), 2.0))
        path = QPainterPath()
        path.moveTo(-16, -14)
        path.cubicTo(-22, -4, -12, 14, 14, 18)
        path.lineTo(18, 10)
        path.lineTo(8, 5)
        path.cubicTo(2, 6, -5, -2, -4, -8)
        path.lineTo(-9, -18)
        path.closeSubpath()
        p.drawPath(path)
        p.restore()

        p.setBrush(Qt.BrushStyle.NoBrush)
        for idx, r in enumerate((12, 19)):
            alpha = int(130 + 120 * math.sin(t * 2.5 - idx * 1.1))
            col = QColor(41, 128, 185, max(40, min(255, alpha)))
            p.setPen(QPen(col, 2.4))
            p.drawArc(QRectF(2 - r, -16 - r, r * 2, r * 2), 10 * 16, 75 * 16)

    elif sticker_id == "ok":
        # Rocking thumbs-up badge
        p.rotate(-8.0 + 14.0 * wave)
        p.setBrush(QColor("#D6EAF8"))
        p.setPen(QPen(QColor("#2874A6"), 2.0))
        p.drawEllipse(QPointF(0, 0), 23, 23)
        # Cuff
        p.setBrush(QColor("#2874A6"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(-14, -2, 8, 16), 2, 2)
        # Hand + thumb
        p.setBrush(QColor("#F5B041"))
        p.setPen(QPen(QColor("#9A5B06"), 1.6))
        hand = QPainterPath()
        hand.moveTo(-5, 0)
        hand.lineTo(-1, -13)
        hand.cubicTo(2, -16, 6, -13, 4, -5)
        hand.lineTo(13, -5)
        hand.cubicTo(17, -5, 17, 13, 11, 13)
        hand.lineTo(-5, 13)
        hand.closeSubpath()
        p.drawPath(hand)

    elif sticker_id == "help":
        # Pulsing amber/red alert triangle with '!'
        sc_p = 1.0 + 0.08 * abs(wave)
        p.scale(sc_p, sc_p)
        poly = QPolygonF([QPointF(0, -23), QPointF(24, 19), QPointF(-24, 19)])
        p.setBrush(QColor("#F39C12") if wave >= 0 else QColor("#E74C3C"))
        p.setPen(QPen(QColor("#7E5109"), 2.2))
        p.drawPolygon(poly)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(-3, -10, 6, 16), 3, 3)
        p.drawEllipse(QPointF(0, 12), 3.3, 3.3)

    elif sticker_id == "paid":
        # Shimmering spinning gold ruble coin
        sx = max(0.32, abs(math.cos(t * 0.85)))
        p.scale(sx, 1.0)
        p.setBrush(QColor("#F4D03F"))
        p.setPen(QPen(QColor("#B7950B"), 2.6))
        p.drawEllipse(QPointF(0, 0), 22, 22)
        p.setPen(QPen(QColor("#FCF3CF"), 1.8))
        p.drawEllipse(QPointF(0, 0), 17, 17)
        p.setPen(QColor("#7D6608"))
        f = QFont("Segoe UI", 22)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(-18, -18, 36, 36), int(Qt.AlignmentFlag.AlignCenter), "₽")

    elif sticker_id == "batch":
        # Bouncing box of cartridges
        p.translate(0, -3.5 * abs(wave))
        p.setBrush(QColor("#E59866"))
        p.setPen(QPen(QColor("#873600"), 2.0))
        p.drawRoundedRect(QRectF(-20, -10, 40, 28), 4, 4)
        # Box flaps
        p.setBrush(QColor("#F0B27A"))
        p.drawPolygon(QPolygonF([QPointF(-20, -10), QPointF(-25, -20), QPointF(-4, -20), QPointF(-2, -10)]))
        p.drawPolygon(QPolygonF([QPointF(20, -10), QPointF(25, -20), QPointF(4, -20), QPointF(2, -10)]))
        # Tape stripe
        p.setBrush(QColor("#198744"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRect(QRectF(-4, -10, 8, 28))

    elif sticker_id == "wait":
        # Animated hourglass
        p.setBrush(QColor("#5D6D7E"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(-16, -24, 32, 5), 2, 2)
        p.drawRoundedRect(QRectF(-16, 19, 32, 5), 2, 2)

        p.setBrush(QColor("#EBF5FB"))
        p.setPen(QPen(QColor("#34495E"), 2.0))
        top_tri = QPolygonF([QPointF(-13, -19), QPointF(13, -19), QPointF(0, 0)])
        bot_tri = QPolygonF([QPointF(-13, 19), QPointF(13, 19), QPointF(0, 0)])
        p.drawPolygon(top_tri)
        p.drawPolygon(bot_tri)

        frac = (t % (2.0 * math.pi)) / (2.0 * math.pi)
        p.setBrush(QColor("#F39C12"))
        p.setPen(Qt.PenStyle.NoPen)
        top_w = max(1.0, 10.0 * (1.0 - frac))
        p.drawPolygon(QPolygonF([QPointF(-top_w, -16 * (1.0 - frac)), QPointF(top_w, -16 * (1.0 - frac)), QPointF(0, -1)]))
        bot_h = max(2.0, 15.0 * frac)
        p.drawPolygon(QPolygonF([QPointF(-10, 18), QPointF(10, 18), QPointF(0, 18 - bot_h)]))
        p.setPen(QPen(QColor("#F39C12"), 1.6))
        p.drawLine(QPointF(0, 0), QPointF(0, 17 - bot_h))

    p.end() if False else None
    p.restore()


class AnimatedStickerWidget(QWidget):
    """Lightweight animated vector sticker widget used in chat bubbles and the sticker picker."""

    clicked = Signal(str)

    def __init__(
        self,
        sticker_id: str,
        size: int = 64,
        clickable: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.sticker_id = sticker_id
        self._clickable = clickable
        self._phase: float = 0.0
        self.setFixedSize(size, size)
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._timer = QTimer(self)
        self._timer.setInterval(75)
        self._timer.timeout.connect(self._tick)

    def _tick(self) -> None:
        self._phase = (self._phase + 0.24) % (20.0 * math.pi)
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def mousePressEvent(self, event) -> None:
        if self._clickable and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.sticker_id)
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        paint_work_sticker(p, QRectF(2, 2, self.width() - 4, self.height() - 4), self.sticker_id, self._phase)
        p.end()


class StickerPickerBody(QWidget):
    """Grid of 12 animated work stickers with labels."""

    sticker_picked = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        hdr = QLabel("Рабочие стикеры (анимация)")
        hdr.setStyleSheet("font-size: 8.8pt; font-weight: 700; color: #145A32; background: transparent;")
        root.addWidget(hdr)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(5)

        for idx, (sid, label) in enumerate(WORK_STICKERS):
            cell = QWidget()
            cell.setObjectName("StickerCell")
            cell.setCursor(Qt.CursorShape.PointingHandCursor)
            cell.setStyleSheet(
                "QWidget#StickerCell { background: #F8FBF9; border: 1px solid #DCE8E0; border-radius: 8px; }"
                "QWidget#StickerCell:hover { background: #D4EFDF; border-color: #198744; }"
            )
            cl = QVBoxLayout(cell)
            cl.setContentsMargins(4, 4, 4, 4)
            cl.setSpacing(2)

            anim = AnimatedStickerWidget(sid, size=44, clickable=True)
            anim.clicked.connect(self.sticker_picked.emit)
            lbl = QLabel(label)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet("font-size: 7.8pt; color: #2C3E50; background: transparent; border: none;")

            cl.addWidget(anim, 0, Qt.AlignmentFlag.AlignCenter)
            cl.addWidget(lbl)
            cell.mousePressEvent = lambda ev, s=sid: (
                self.sticker_picked.emit(s) if ev.button() == Qt.MouseButton.LeftButton else None
            )
            grid.addWidget(cell, idx // 4, idx % 4)

        root.addLayout(grid)
