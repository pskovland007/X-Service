import math
import re
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

STICKER_TOKEN_RE = re.compile(r"^\[\[sticker:([a-z0-9_]+)\]\]$")

# (sticker_id, label, category: "work" | "mood")
STICKER_DEFS: List[Tuple[str, str, str]] = [
    # ---- Работа (оригинальные 12 + 6 новых = 18) ----
    ("printer", "Принтер", "work"),
    ("refill", "Заправка", "work"),
    ("repair", "В ремонте", "work"),
    ("urgent", "Срочно!", "work"),
    ("done", "Готово!", "work"),
    ("coffee", "Перерыв", "work"),
    ("call", "Звонит клиент", "work"),
    ("ok", "Принято!", "work"),
    ("help", "Помощь!", "work"),
    ("paid", "Оплачено", "work"),
    ("batch", "Партия", "work"),
    ("wait", "Минутку", "work"),
    ("toner_dust", "Весь в тонере", "work"),
    ("jam", "Замяло...", "work"),
    ("boss", "Босс идёт!", "work"),
    ("whodid", "Кто делал?!", "work"),
    ("where_client", "Где клиент?", "work"),
    ("fast", "Щас сделаю", "work"),
    # ---- Настроение: боевые, усталость, позитив, реакции (22) ----
    ("boom", "Тебе конец", "mood"),
    ("siren", "Аврал!", "mood"),
    ("dont_touch", "Не трогай!", "mood"),
    ("hold_on", "Держись!", "mood"),
    ("tired", "Задолбался", "mood"),
    ("low_bat", "На нуле", "mood"),
    ("boiling", "Мозг кипит", "mood"),
    ("facepalm", "Рукалицо", "mood"),
    ("hard", "Сложно...", "mood"),
    ("sleepy", "Спать хочу", "mood"),
    ("chill", "По кайфу", "mood"),
    ("king", "Красавчик!", "mood"),
    ("lol", "Ржу не могу", "mood"),
    ("magic", "Магия!", "mood"),
    ("easy", "Изи!", "mood"),
    ("lunch", "Обед!", "mood"),
    ("go_home", "Пора домой", "mood"),
    ("friday", "Пятница!", "mood"),
    ("shock", "Шок", "mood"),
    ("coming", "Иду!", "mood"),
    ("thanks", "Спасибо!", "mood"),
    ("shhh", "Тссс...", "mood"),
]

# Backward-compatible export: (sticker_id, label)
WORK_STICKERS: List[Tuple[str, str]] = [(sid, lbl) for sid, lbl, _cat in STICKER_DEFS]
STICKER_LABELS: Dict[str, str] = dict(WORK_STICKERS)
STICKER_CATEGORIES: Dict[str, str] = {sid: cat for sid, _lbl, cat in STICKER_DEFS}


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


def _draw_smiley_base(p: QPainter, fill_hex: str = "#F9E79F", border_hex: str = "#B7950B", radius: float = 21.0) -> None:
    p.setBrush(QColor(fill_hex))
    p.setPen(QPen(QColor(border_hex), 2.1))
    p.drawEllipse(QPointF(0, 0), radius, radius)


def _draw_sparkle(p: QPainter, x: float, y: float, r: float, color_hex: str = "#F1C40F") -> None:
    pen = QPen(QColor(color_hex), 2.0)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.drawLine(QPointF(x - r, y), QPointF(x + r, y))
    p.drawLine(QPointF(x, y - r), QPointF(x, y + r))


def paint_work_sticker(p: QPainter, rect: QRectF, sticker_id: str, phase: float) -> None:
    """Renders crisp, smooth vector animated stickers (zero external GIFs, Win 7 & Win 11 safe)."""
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

    # ==================== ORIGINAL 12 WORK STICKERS ====================
    if sticker_id == "printer":
        p.setBrush(QColor("#ECF0F1"))
        p.setPen(QPen(QColor("#566573"), 2.0))
        p.drawRoundedRect(QRectF(-15, -24, 30, 14), 3, 3)
        p.setBrush(QColor("#2E86C1"))
        p.setPen(QPen(QColor("#1B4F72"), 2.2))
        p.drawRoundedRect(QRectF(-24, -12, 48, 24), 6, 6)
        led_col = QColor("#2ECC71") if wave > 0 else QColor("#A9DFBF")
        p.setBrush(led_col)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(16, -4), 3.2, 3.2)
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
        p.setBrush(QColor("#F4F6F7"))
        p.setPen(QPen(QColor("#2C3E50"), 2.2))
        p.drawRoundedRect(QRectF(-22, -10, 44, 22), 6, 6)
        fill_frac = 0.25 + 0.70 * (0.5 + 0.5 * wave)
        p.setBrush(QColor("#198744"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(-19, -7, 38 * fill_frac, 16), 4, 4)
        p.setBrush(QColor("#34495E"))
        p.drawRoundedRect(QRectF(-27, -6, 6, 14), 2, 2)
        dy = -24 + 8.0 * ((t % math.pi) / math.pi)
        p.setBrush(QColor("#2C3E50"))
        p.drawEllipse(QPointF(0, dy), 3.6, 4.6)
        _draw_sparkle(p, 18, -19, 3.0 + 1.5 * abs(wave2))

    elif sticker_id == "repair":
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

        p.setPen(QPen(QColor("#F1C40F"), 2.2))
        r1 = 24.0
        r2 = 27.0 + 2.5 * abs(wave2)
        for deg in (30, 150, 210, 330):
            rad = math.radians(deg)
            p.drawLine(QPointF(math.cos(rad) * r1, math.sin(rad) * r1), QPointF(math.cos(rad) * r2, math.sin(rad) * r2))

    elif sticker_id == "coffee":
        p.setPen(QPen(QColor("#85929E"), 2.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for sx in (-8, 0, 8):
            path = QPainterPath()
            y_off = ((t * 4.0 + sx) % 8.0) - 4.0
            path.moveTo(sx, -8)
            path.cubicTo(sx - 4, -14 + y_off * 0.4, sx + 4, -19 + y_off * 0.4, sx, -25)
            p.drawPath(path)

        p.setPen(QPen(QColor("#6E2C00"), 3.5))
        p.drawArc(QRectF(10, -2, 13, 16), -90 * 16, 180 * 16)
        p.setBrush(QColor("#D35400"))
        p.setPen(QPen(QColor("#6E2C00"), 2.2))
        p.drawRoundedRect(QRectF(-17, -5, 31, 25), 5, 5)
        p.setBrush(QColor("#5D2906"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(-1.5, -3), 13, 3.2)

    elif sticker_id == "call":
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
        p.rotate(-8.0 + 14.0 * wave)
        p.setBrush(QColor("#D6EAF8"))
        p.setPen(QPen(QColor("#2874A6"), 2.0))
        p.drawEllipse(QPointF(0, 0), 23, 23)
        p.setBrush(QColor("#2874A6"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(-14, -2, 8, 16), 2, 2)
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
        p.translate(0, -3.5 * abs(wave))
        p.setBrush(QColor("#E59866"))
        p.setPen(QPen(QColor("#873600"), 2.0))
        p.drawRoundedRect(QRectF(-20, -10, 40, 28), 4, 4)
        p.setBrush(QColor("#F0B27A"))
        p.drawPolygon(QPolygonF([QPointF(-20, -10), QPointF(-25, -20), QPointF(-4, -20), QPointF(-2, -10)]))
        p.drawPolygon(QPolygonF([QPointF(20, -10), QPointF(25, -20), QPointF(4, -20), QPointF(2, -10)]))
        p.setBrush(QColor("#198744"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRect(QRectF(-4, -10, 8, 28))

    elif sticker_id == "wait":
        p.setBrush(QColor("#5D6D7E"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(-16, -24, 32, 5), 2, 2)
        p.drawRoundedRect(QRectF(-16, 19, 32, 5), 2, 2)
        p.setBrush(QColor("#EBF5FB"))
        p.setPen(QPen(QColor("#34495E"), 2.0))
        p.drawPolygon(QPolygonF([QPointF(-13, -19), QPointF(13, -19), QPointF(0, 0)]))
        p.drawPolygon(QPolygonF([QPointF(-13, 19), QPointF(13, 19), QPointF(0, 0)]))
        frac = (t % (2.0 * math.pi)) / (2.0 * math.pi)
        p.setBrush(QColor("#F39C12"))
        p.setPen(Qt.PenStyle.NoPen)
        top_w = max(1.0, 10.0 * (1.0 - frac))
        p.drawPolygon(QPolygonF([QPointF(-top_w, -16 * (1.0 - frac)), QPointF(top_w, -16 * (1.0 - frac)), QPointF(0, -1)]))
        bot_h = max(2.0, 15.0 * frac)
        p.drawPolygon(QPolygonF([QPointF(-10, 18), QPointF(10, 18), QPointF(0, 18 - bot_h)]))
        p.setPen(QPen(QColor("#F39C12"), 1.6))
        p.drawLine(QPointF(0, 0), QPointF(0, 17 - bot_h))

    # ==================== NEW 28 ANIMATED STICKERS ====================
    elif sticker_id == "boom":
        # Cartoon bomb shaking with burning spark on fuse ("Тебе конец")
        jitter_x = 1.6 * math.sin(t * 6.0)
        jitter_y = 1.2 * math.cos(t * 5.0)
        p.translate(jitter_x, jitter_y + 3)
        # Bomb cap & body
        p.setBrush(QColor("#2C3E50"))
        p.setPen(QPen(QColor("#17202A"), 2.2))
        p.drawRoundedRect(QRectF(-6, -21, 12, 6), 2, 2)
        p.drawEllipse(QPointF(0, 2), 18, 18)
        # Gloss highlight
        p.setBrush(QColor("#5D6D7E"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(-6, -4), 4.2, 6.0)
        # Fuse curve
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#B7950B"), 2.6))
        fuse = QPainterPath()
        fuse.moveTo(0, -21)
        fuse.cubicTo(4, -29, 14, -28, 17, -21)
        p.drawPath(fuse)
        # Flickering spark at tip
        sp_r = 4.5 + 2.8 * abs(wave2)
        p.setBrush(QColor("#E74C3C") if wave2 > 0 else QColor("#F39C12"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(17, -21), sp_r * 0.7, sp_r * 0.7)
        _draw_sparkle(p, 17, -21, sp_r, "#F4D03F")

    elif sticker_id == "siren":
        # Flashing emergency beacon ("Аврал!")
        glow_r = 25.0 + 4.0 * abs(wave2)
        alpha = int(50 + 80 * abs(wave2))
        p.setBrush(QColor(231, 76, 60, alpha))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(0, -2), glow_r, glow_r)
        # Rays
        p.setPen(QPen(QColor("#E74C3C" if wave > 0 else "#F39C12"), 2.6))
        for deg in (-150, -120, -90, -60, -30):
            rad = math.radians(deg)
            r1 = 19.0
            r2 = 24.5 + 3.0 * abs(wave2)
            p.drawLine(QPointF(math.cos(rad) * r1, -2 + math.sin(rad) * r1), QPointF(math.cos(rad) * r2, -2 + math.sin(rad) * r2))
        # Red dome
        dome = QPainterPath()
        dome.moveTo(-14, 14)
        dome.lineTo(-11, -6)
        dome.cubicTo(-10, -16, 10, -16, 11, -6)
        dome.lineTo(14, 14)
        dome.closeSubpath()
        p.setBrush(QColor("#E74C3C") if wave >= 0 else QColor("#FF6B6B"))
        p.setPen(QPen(QColor("#922B21"), 2.0))
        p.drawPath(dome)
        # Moving specular bar inside dome
        bar_x = 6.0 * wave
        p.setBrush(QColor(255, 255, 255, 170))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(bar_x - 2.5, -10, 5, 18), 2, 2)
        # Base
        p.setBrush(QColor("#34495E"))
        p.setPen(QPen(QColor("#1C2833"), 2.0))
        p.drawRoundedRect(QRectF(-19, 13, 38, 9), 3, 3)

    elif sticker_id == "boss":
        # Darting suspicious eyes ("Босс идёт!")
        px = 5.0 * wave
        for ex in (-12, 12):
            p.setBrush(QColor("#FFFFFF"))
            p.setPen(QPen(QColor("#2C3E50"), 2.2))
            p.drawEllipse(QPointF(ex, 2), 11, 14)
            p.setBrush(QColor("#1C2833"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(ex + px, 3), 4.8, 5.6)
            p.setBrush(QColor("#FFFFFF"))
            p.drawEllipse(QPointF(ex + px - 1.5, 1), 1.6, 1.6)
        # Eyebrows
        pen = QPen(QColor("#2C3E50"), 3.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        brow_y = -15.0 - 1.8 * abs(wave)
        p.drawLine(QPointF(-21, brow_y + 2), QPointF(-4, brow_y - 2))
        p.drawLine(QPointF(4, brow_y - 2), QPointF(21, brow_y + 2))

    elif sticker_id == "dont_touch":
        # High-voltage warning triangle with crackling lightning ("Не трогай!")
        sc_z = 1.0 + 0.05 * abs(wave2)
        p.scale(sc_z, sc_z)
        poly = QPolygonF([QPointF(0, -24), QPointF(25, 20), QPointF(-25, 20)])
        p.setBrush(QColor("#F4D03F"))
        p.setPen(QPen(QColor("#1C2833"), 2.6))
        p.drawPolygon(poly)
        bolt = QPolygonF([
            QPointF(2, -12), QPointF(-7, 3), QPointF(-1, 3),
            QPointF(-4, 15), QPointF(8, -1), QPointF(2, -1),
        ])
        p.setBrush(QColor("#E74C3C") if wave2 > 0 else QColor("#1C2833"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(bolt)

    elif sticker_id == "whodid":
        # Magnifying glass scanning over blinking '?' ("Кто делал?!")
        p.setPen(QColor("#E74C3C") if wave > 0 else QColor("#2874A6"))
        f = QFont("Segoe UI", 24)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(-16, -20, 32, 36), int(Qt.AlignmentFlag.AlignCenter), "?")

        gx = 7.0 * wave
        gy = -3.0 + 3.0 * math.cos(t)
        p.save()
        p.translate(gx, gy)
        pen = QPen(QColor("#34495E"), 4.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(9, 9), QPointF(19, 19))
        p.setBrush(QColor(174, 214, 241, 120))
        p.setPen(QPen(QColor("#2874A6"), 3.2))
        p.drawEllipse(QPointF(0, 0), 13, 13)
        p.restore()

    elif sticker_id == "hold_on":
        # Lifebuoy bobbing on blue waves ("Держись!")
        p.save()
        p.translate(0, -2.5 * wave - 2)
        p.rotate(9.0 * math.cos(t))
        p.setBrush(QColor("#FFFFFF"))
        p.setPen(QPen(QColor("#922B21"), 2.0))
        p.drawEllipse(QPointF(0, 0), 19, 19)
        # 4 red stripes
        p.setBrush(QColor("#E74C3C"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(-4, -19, 8, 9), 2, 2)
        p.drawRoundedRect(QRectF(-4, 10, 8, 9), 2, 2)
        p.drawRoundedRect(QRectF(-19, -4, 9, 8), 2, 2)
        p.drawRoundedRect(QRectF(10, -4, 9, 8), 2, 2)
        # Center hole
        p.setBrush(QColor("#EBF5FB"))
        p.setPen(QPen(QColor("#922B21"), 1.8))
        p.drawEllipse(QPointF(0, 0), 9.5, 9.5)
        p.restore()
        # Animated wave at bottom
        p.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(QColor("#2E86C1"), 3.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        wpath = QPainterPath()
        wy = 19.0
        wpath.moveTo(-25, wy + 2.5 * wave)
        wpath.cubicTo(-12, wy - 4.0 * wave, 0, wy + 4.0 * wave, 12, wy - 3.0 * wave)
        wpath.cubicTo(18, wy - 5.0 * wave, 22, wy + 2.0 * wave, 25, wy)
        p.drawPath(wpath)

    elif sticker_id == "tired":
        # Exhausted face with sliding sweat drop ("Задолбался")
        p.rotate(4.5 * wave)
        _draw_smiley_base(p, "#FDEBD0", "#AF601A", 21)
        # Droopy half-closed eyes + dark bags
        pen = QPen(QColor("#5D4037"), 2.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(-12, -5), QPointF(-4, -3))
        p.drawLine(QPointF(4, -3), QPointF(12, -5))
        p.setPen(QPen(QColor("#B9770E"), 1.5))
        p.drawArc(QRectF(-12, -5, 8, 6), 190 * 16, 160 * 16)
        p.drawArc(QRectF(4, -5, 8, 6), 190 * 16, 160 * 16)
        # Wavy exhausted mouth
        p.setPen(QPen(QColor("#5D4037"), 2.3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        mpath = QPainterPath()
        mpath.moveTo(-9, 10)
        mpath.cubicTo(-4, 6, 4, 13, 9, 8)
        p.drawPath(mpath)
        # Sliding blue sweat drop
        drop_y = -15.0 + 18.0 * ((t % (2.0 * math.pi)) / (2.0 * math.pi))
        p.setBrush(QColor("#3498DB"))
        p.setPen(Qt.PenStyle.NoPen)
        drop = QPainterPath()
        drop.moveTo(15, drop_y - 5)
        drop.cubicTo(19, drop_y, 19, drop_y + 5, 15, drop_y + 5)
        drop.cubicTo(11, drop_y + 5, 11, drop_y, 15, drop_y - 5)
        p.drawPath(drop)

    elif sticker_id == "low_bat":
        # Almost empty battery with blinking red bar ("На нуле")
        p.setBrush(QColor("#FFFFFF"))
        p.setPen(QPen(QColor("#34495E"), 2.6))
        p.drawRoundedRect(QRectF(-24, -12, 44, 24), 4, 4)
        p.setBrush(QColor("#34495E"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(20, -6, 5, 12), 2, 2)
        if wave > -0.2:
            p.setBrush(QColor("#E74C3C"))
            p.drawRoundedRect(QRectF(-20, -8, 8, 16), 2, 2)
        p.setPen(QColor("#C0392B"))
        f = QFont("Segoe UI", 10)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(-9, -10, 26, 20), int(Qt.AlignmentFlag.AlignCenter), "1%")

    elif sticker_id == "boiling":
        # Overheated red face with rising steam puffs ("Мозг кипит")
        p.translate(1.2 * math.sin(t * 5.0), 3)
        _draw_smiley_base(p, "#F1948A", "#922B21", 19)
        # Angry eyes
        p.setPen(QPen(QColor("#641E16"), 2.6))
        p.drawLine(QPointF(-11, -7), QPointF(-4, -3))
        p.drawLine(QPointF(11, -7), QPointF(4, -3))
        p.setBrush(QColor("#641E16"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(-7, -2), 2.3, 2.3)
        p.drawEllipse(QPointF(7, -2), 2.3, 2.3)
        # Gritted teeth rectangle
        p.setBrush(QColor("#FFFFFF"))
        p.setPen(QPen(QColor("#641E16"), 1.8))
        p.drawRoundedRect(QRectF(-9, 6, 18, 7), 3, 3)
        p.drawLine(QPointF(-3, 6), QPointF(-3, 13))
        p.drawLine(QPointF(3, 6), QPointF(3, 13))
        # Rising steam puffs on top
        p.setPen(Qt.PenStyle.NoPen)
        for i, sx in enumerate((-9, 0, 9)):
            prog = ((t * 0.55 + i * 0.33) % 1.0)
            sy = -19.0 - prog * 11.0
            rad = 3.0 + 2.5 * prog
            a = int(200 * (1.0 - prog))
            p.setBrush(QColor(210, 218, 226, max(20, a)))
            p.drawEllipse(QPointF(sx, sy), rad, rad)

    elif sticker_id == "toner_dust":
        # Black toner cloud with blinking white eyes ("Весь в тонере")
        p.translate(0, 1.5 * wave)
        p.setBrush(QColor("#212F3D"))
        p.setPen(QPen(QColor("#17202A"), 1.8))
        p.drawEllipse(QPointF(-11, 2), 13, 13)
        p.drawEllipse(QPointF(11, 2), 13, 13)
        p.drawEllipse(QPointF(0, -6), 15, 14)
        p.drawEllipse(QPointF(0, 8), 14, 11)
        # Blinking eyes
        blink = 0.25 if math.sin(t * 1.5) > 0.85 else 1.0
        for ex in (-7, 7):
            p.setBrush(QColor("#FFFFFF"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(ex, 0), 5.0, max(1.2, 5.5 * blink))
            if blink > 0.5:
                p.setBrush(QColor("#17202A"))
                p.drawEllipse(QPointF(ex, 0.5), 2.2, 2.2)
        # Floating dust specks
        p.setBrush(QColor("#566573"))
        for i, (dx, dy) in enumerate(((-22, -14), (22, -12), (-20, 16), (21, 15))):
            p.drawEllipse(QPointF(dx + 2 * math.sin(t + i), dy + 2 * math.cos(t + i)), 2.2, 2.2)

    elif sticker_id == "jam":
        # Crumpled accordion paper sheet with blinking red X ("Замяло...")
        sq = 0.80 + 0.20 * wave
        p.save()
        p.scale(1.0, sq)
        poly = QPolygonF([
            QPointF(-16, -21), QPointF(16, -21),
            QPointF(12, -8), QPointF(18, 4), QPointF(14, 20),
            QPointF(-14, 20), QPointF(-18, 4), QPointF(-12, -8),
        ])
        p.setBrush(QColor("#FFFFFF"))
        p.setPen(QPen(QColor("#566573"), 2.0))
        p.drawPolygon(poly)
        p.setPen(QPen(QColor("#BDC3C7"), 1.6))
        p.drawLine(QPointF(-12, -8), QPointF(12, -8))
        p.drawLine(QPointF(-18, 4), QPointF(18, 4))
        p.restore()
        # Blinking red X
        if wave2 > -0.4:
            pen = QPen(QColor("#E74C3C"), 4.2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(-9, -9), QPointF(9, 9))
            p.drawLine(QPointF(9, -9), QPointF(-9, 9))

    elif sticker_id == "facepalm":
        # Smiley shaking head with palm over face ("Рукалицо")
        p.rotate(7.0 * wave)
        _draw_smiley_base(p, "#F9E79F", "#B7950B", 21)
        # Visible right squinting eye
        p.setPen(QPen(QColor("#7D6608"), 2.4))
        p.drawLine(QPointF(5, -4), QPointF(12, -2))
        p.drawLine(QPointF(5, -1), QPointF(12, -4))
        # Flat sigh mouth
        p.drawLine(QPointF(-2, 11), QPointF(9, 10))
        # Palm covering left side of face
        p.setBrush(QColor("#F5B041"))
        p.setPen(QPen(QColor("#9A5B06"), 1.8))
        p.drawRoundedRect(QRectF(-16, -8, 16, 22), 6, 6)
        # Fingers
        for fx in (-14, -10, -6):
            p.drawRoundedRect(QRectF(fx, -17, 4.2, 12), 2, 2)

    elif sticker_id == "hard":
        # Meshing gears + floating '?' ("Сложно...")
        for gx, gy, rad, col_f, col_b, sign in (
            (-9, 6, 11.0, "#AED6F1", "#2874A6", 1.0),
            (10, -4, 9.0, "#FAD7A0", "#B9770E", -1.2),
        ):
            p.save()
            p.translate(gx, gy)
            p.rotate((sign * t * 50.0) % 360.0)
            p.setBrush(QColor(col_f))
            p.setPen(QPen(QColor(col_b), 1.8))
            for i in range(6):
                ang = i * math.pi / 3.0
                p.drawRoundedRect(QRectF(math.cos(ang) * rad - 2.6, math.sin(ang) * rad - 2.6, 5.2, 5.2), 1.2, 1.2)
            p.drawEllipse(QPointF(0, 0), rad - 1.0, rad - 1.0)
            p.setBrush(QColor("#FFFFFF"))
            p.drawEllipse(QPointF(0, 0), 3.5, 3.5)
            p.restore()
        p.setPen(QColor("#8E44AD"))
        f = QFont("Segoe UI", 14)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(-22, -26 + 2 * wave, 18, 18), int(Qt.AlignmentFlag.AlignCenter), "?")

    elif sticker_id == "sleepy":
        # Sleepy face with floating Z-z-z ("Спать хочу")
        p.translate(-3, 4)
        _draw_smiley_base(p, "#D6EAF8", "#2E86C1", 19)
        # Closed sleepy arcs
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#1B4F72"), 2.3))
        p.drawArc(QRectF(-12, -5, 8, 7), 200 * 16, 140 * 16)
        p.drawArc(QRectF(4, -5, 8, 7), 200 * 16, 140 * 16)
        # Open yawning mouth
        p.setBrush(QColor("#1B4F72"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(0, 8), 4.0, 4.5 + 1.2 * abs(wave))
        # Floating Z-z-z
        p.setPen(QColor("#2874A6"))
        for i, (zx, zy, sz) in enumerate(((12, -14, 9), (18, -21, 11), (22, -27, 13))):
            dy = -3.0 * ((t * 0.4 + i * 0.3) % 1.0)
            f = QFont("Segoe UI", sz)
            f.setBold(True)
            p.setFont(f)
            p.drawText(QRectF(zx - 6, zy + dy - 6, 16, 16), int(Qt.AlignmentFlag.AlignCenter), "Z")

    elif sticker_id == "chill":
        # Cool smiley in sunglasses with sweeping sheen ("По кайфу")
        p.rotate(6.0 * wave)
        _draw_smiley_base(p, "#F9E79F", "#B7950B", 21)
        # Sunglasses
        p.setBrush(QColor("#1C2833"))
        p.setPen(QPen(QColor("#000000"), 1.6))
        p.drawRoundedRect(QRectF(-16, -8, 14, 10), 3, 3)
        p.drawRoundedRect(QRectF(2, -8, 14, 10), 3, 3)
        p.drawLine(QPointF(-2, -4), QPointF(2, -4))
        # Animated white sheen across lenses
        glint = -5.0 + 10.0 * (0.5 + 0.5 * wave)
        p.setPen(QPen(QColor("#FFFFFF"), 2.0))
        p.drawLine(QPointF(-11 + glint * 0.4, -7), QPointF(-14 + glint * 0.4, 0))
        p.drawLine(QPointF(7 + glint * 0.4, -7), QPointF(4 + glint * 0.4, 0))
        # Confident grin
        p.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(QColor("#7D6608"), 2.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawArc(QRectF(-10, 1, 20, 13), 205 * 16, 130 * 16)

    elif sticker_id == "king":
        # Golden crown bouncing with sparkles ("Красавчик!")
        p.translate(0, -2.5 * abs(wave) + 2)
        crown = QPolygonF([
            QPointF(-20, 13), QPointF(-22, -10), QPointF(-10, 1),
            QPointF(0, -16), QPointF(10, 1), QPointF(22, -10), QPointF(20, 13),
        ])
        p.setBrush(QColor("#F4D03F"))
        p.setPen(QPen(QColor("#B7950B"), 2.2))
        p.drawPolygon(crown)
        p.setBrush(QColor("#E74C3C"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(0, 5), 3.3, 3.3)
        p.setBrush(QColor("#2E86C1"))
        p.drawEllipse(QPointF(-11, 6), 2.5, 2.5)
        p.drawEllipse(QPointF(11, 6), 2.5, 2.5)
        _draw_sparkle(p, -18, -19, 3.0 + 1.6 * abs(wave2), "#F39C12")
        _draw_sparkle(p, 19, -18, 3.0 + 1.6 * abs(wave), "#F39C12")

    elif sticker_id == "lol":
        # Bouncing laughing face with flying tears ("Ржу не могу")
        p.translate(0, -3.5 * abs(wave2))
        p.rotate(6.0 * wave)
        _draw_smiley_base(p, "#F9E79F", "#B7950B", 20)
        # Happy > < eyes
        pen = QPen(QColor("#7D6608"), 2.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(-12, -7), QPointF(-6, -3))
        p.drawLine(QPointF(-6, -3), QPointF(-12, 1))
        p.drawLine(QPointF(12, -7), QPointF(6, -3))
        p.drawLine(QPointF(6, -3), QPointF(12, 1))
        # Big open laughing mouth
        mouth = QPainterPath()
        mouth.moveTo(-11, 4)
        mouth.lineTo(11, 4)
        mouth.cubicTo(11, 17, -11, 17, -11, 4)
        p.setBrush(QColor("#C0392B"))
        p.setPen(QPen(QColor("#7D6608"), 1.8))
        p.drawPath(mouth)
        # Flying blue tears
        spread = 3.0 * abs(wave)
        p.setBrush(QColor("#3498DB"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(-19 - spread, 1), 4.2, 2.8)
        p.drawEllipse(QPointF(19 + spread, 1), 4.2, 2.8)

    elif sticker_id == "magic":
        # Waving magic wand spraying golden stars ("Магия!")
        p.save()
        p.rotate(-12.0 + 16.0 * wave)
        p.setBrush(QColor("#5B2C6F"))
        p.setPen(QPen(QColor("#2C3E50"), 1.8))
        p.drawRoundedRect(QRectF(-22, 4, 34, 6), 3, 3)
        p.setBrush(QColor("#FFFFFF"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(4, 4.8, 7, 4.4), 1.5, 1.5)
        # Star tip
        star = QPolygonF()
        for i in range(10):
            ang = math.radians(-90 + i * 36)
            rr = 11.0 if i % 2 == 0 else 4.8
            star.append(QPointF(12 + math.cos(ang) * rr, -2 + math.sin(ang) * rr))
        p.setBrush(QColor("#F4D03F"))
        p.setPen(QPen(QColor("#B7950B"), 1.6))
        p.drawPolygon(star)
        p.restore()
        _draw_sparkle(p, -10, -16, 3.0 + 2.0 * abs(wave), "#F1C40F")
        _draw_sparkle(p, 18, -19, 2.5 + 1.8 * abs(wave2), "#8E44AD")
        _draw_sparkle(p, 21, 12, 2.5 + 1.5 * abs(wave), "#3498DB")

    elif sticker_id == "easy":
        # Soaring rocket with animated flame ("Изи!")
        p.translate(1.5 * wave, -3.0 * wave2 - 2)
        p.rotate(-35.0)
        # Flame
        fl_h = 11.0 + 6.0 * abs(wave2)
        flame = QPolygonF([QPointF(-5, 14), QPointF(5, 14), QPointF(0, 14 + fl_h)])
        p.setBrush(QColor("#F39C12") if wave2 > 0 else QColor("#E74C3C"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(flame)
        # Fins
        p.setBrush(QColor("#E74C3C"))
        p.drawPolygon(QPolygonF([QPointF(-8, 4), QPointF(-16, 15), QPointF(-7, 14)]))
        p.drawPolygon(QPolygonF([QPointF(8, 4), QPointF(16, 15), QPointF(7, 14)]))
        # Body
        body = QPainterPath()
        body.moveTo(0, -22)
        body.cubicTo(11, -10, 10, 6, 8, 14)
        body.lineTo(-8, 14)
        body.cubicTo(-10, 6, -11, -10, 0, -22)
        p.setBrush(QColor("#ECF0F1"))
        p.setPen(QPen(QColor("#2C3E50"), 2.0))
        p.drawPath(body)
        # Porthole
        p.setBrush(QColor("#3498DB"))
        p.setPen(QPen(QColor("#1B4F72"), 1.8))
        p.drawEllipse(QPointF(0, -3), 4.6, 4.6)

    elif sticker_id == "lunch":
        # Tasty burger with rising warm steam ("Обед!")
        p.setPen(QPen(QColor("#95A5A6"), 2.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for sx in (-9, 0, 9):
            y_off = ((t * 3.5 + sx) % 6.0) - 3.0
            sp = QPainterPath()
            sp.moveTo(sx, -13)
            sp.cubicTo(sx - 3, -18 + y_off * 0.4, sx + 3, -22 + y_off * 0.4, sx, -26)
            p.drawPath(sp)
        # Top bun
        bun = QPainterPath()
        bun.moveTo(-20, -1)
        bun.cubicTo(-20, -15, 20, -15, 20, -1)
        bun.closeSubpath()
        p.setBrush(QColor("#E67E22"))
        p.setPen(QPen(QColor("#9A5B06"), 1.8))
        p.drawPath(bun)
        # Lettuce & patty & cheese
        p.setBrush(QColor("#27AE60"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(-21, -1, 42, 4.5), 2, 2)
        p.setBrush(QColor("#6E2C00"))
        p.drawRoundedRect(QRectF(-20, 3.5, 40, 6.5), 3, 3)
        p.setBrush(QColor("#F4D03F"))
        p.drawPolygon(QPolygonF([QPointF(-12, 3.5), QPointF(12, 3.5), QPointF(0, 9.5)]))
        # Bottom bun
        p.setBrush(QColor("#E67E22"))
        p.setPen(QPen(QColor("#9A5B06"), 1.8))
        p.drawRoundedRect(QRectF(-19, 10, 38, 7), 3.5, 3.5)

    elif sticker_id == "go_home":
        # Happy wall clock at 18:00 bouncing eagerly ("Пора домой")
        p.translate(0, -3.5 * abs(wave))
        p.rotate(5.0 * wave)
        p.setBrush(QColor("#FFFFFF"))
        p.setPen(QPen(QColor("#198744"), 3.0))
        p.drawEllipse(QPointF(0, 2), 20, 20)
        # Bell ears on top
        p.setBrush(QColor("#F4D03F"))
        p.setPen(QPen(QColor("#B7950B"), 1.8))
        p.drawEllipse(QPointF(-14, -17), 5.5, 5.5)
        p.drawEllipse(QPointF(14, -17), 5.5, 5.5)
        # Hands at 6:00 (18:00)
        pen = QPen(QColor("#145A32"), 2.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(0, 2), QPointF(0, -11))
        p.drawLine(QPointF(0, 2), QPointF(0, 12))
        p.setBrush(QColor("#E74C3C"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(0, 2), 2.8, 2.8)

    elif sticker_id == "friday":
        # Party popper shooting colorful confetti ("Пятница!")
        p.save()
        p.translate(-6, 8)
        p.rotate(-8.0 + 10.0 * wave)
        cone = QPolygonF([QPointF(-14, 14), QPointF(-4, -14), QPointF(14, 4)])
        p.setBrush(QColor("#F39C12"))
        p.setPen(QPen(QColor("#9A5B06"), 2.0))
        p.drawPolygon(cone)
        p.setPen(QPen(QColor("#E74C3C"), 2.4))
        p.drawLine(QPointF(-9, 1), QPointF(4, 10))
        p.restore()
        # Animated confetti particles
        prog = (t % (2.0 * math.pi)) / (2.0 * math.pi)
        specs = [
            (0, -10, -10, -14, "#E74C3C"),
            (6, -12, 8, -14, "#3498DB"),
            (10, -4, 14, -6, "#2ECC71"),
            (10, 4, 13, 8, "#9B59B6"),
            (2, -16, 2, -10, "#F1C40F"),
        ]
        p.setPen(Qt.PenStyle.NoPen)
        for sx, sy, vx, vy, col_h in specs:
            px = sx + vx * prog
            py = sy + vy * prog
            p.setBrush(QColor(col_h))
            p.drawEllipse(QPointF(px, py), 3.0, 3.0)

    elif sticker_id == "shock":
        # Wide-eyed shocked face trembling ("Шок")
        p.translate(1.4 * math.sin(t * 7.0), 0)
        _draw_smiley_base(p, "#F9E79F", "#B7950B", 21)
        for ex in (-8, 8):
            p.setBrush(QColor("#FFFFFF"))
            p.setPen(QPen(QColor("#2C3E50"), 1.8))
            p.drawEllipse(QPointF(ex, -5), 5.6, 6.4)
            p.setBrush(QColor("#1C2833"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(ex, -5), 2.0, 2.0)
        # Open trembling O-mouth
        p.setBrush(QColor("#7D3C98"))
        p.setPen(QPen(QColor("#2C3E50"), 1.8))
        p.drawEllipse(QPointF(0, 10), 5.5, 6.8 + 1.2 * wave2)

    elif sticker_id == "coming":
        # Stepping footprints marching forward ("Иду!")
        p.setPen(Qt.PenStyle.NoPen)
        a_left = int(110 + 145 * max(0.0, wave))
        a_right = int(110 + 145 * max(0.0, -wave))
        for fx, fy, a_val in ((-10, 6 - 3 * wave, a_left), (10, -4 + 3 * wave, a_right)):
            p.setBrush(QColor(25, 135, 68, a_val))
            p.drawEllipse(QPointF(fx, fy), 6.2, 9.5)
            p.drawEllipse(QPointF(fx, fy + 11), 4.6, 4.6)

    elif sticker_id == "thanks":
        # Pulsing warm heart with golden sparkles ("Спасибо!")
        sc_h = 1.0 + 0.10 * abs(wave)
        p.scale(sc_h, sc_h)
        heart = QPainterPath()
        heart.moveTo(0, 20)
        heart.cubicTo(-26, 4, -26, -18, -11, -18)
        heart.cubicTo(-3, -18, 0, -11, 0, -9)
        heart.cubicTo(0, -11, 3, -18, 11, -18)
        heart.cubicTo(26, -18, 26, 4, 0, 20)
        p.setBrush(QColor("#E74C3C"))
        p.setPen(QPen(QColor("#922B21"), 2.0))
        p.drawPath(heart)
        _draw_sparkle(p, -20, -18, 2.8 + 1.5 * abs(wave2), "#F1C40F")
        _draw_sparkle(p, 21, -16, 2.8 + 1.5 * abs(wave), "#F1C40F")

    elif sticker_id == "shhh":
        # Sly winking face with finger to lips ("Тссс...")
        _draw_smiley_base(p, "#F9E79F", "#B7950B", 21)
        # Left eye open, right eye winking
        p.setBrush(QColor("#5D4037"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(-8, -5), 2.8, 3.2)
        pen = QPen(QColor("#5D4037"), 2.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(4, -8, 9, 6), 15 * 16, 150 * 16)
        # Small mouth
        p.drawEllipse(QPointF(0, 8), 3.0, 2.5)
        # Finger shushing up/down subtly
        p.setBrush(QColor("#F5B041"))
        p.setPen(QPen(QColor("#9A5B06"), 1.8))
        p.drawRoundedRect(QRectF(-3.5, 2 + 2.0 * wave, 7, 21), 3.5, 3.5)

    elif sticker_id == "where_client":
        # Binoculars panning left & right ("Где клиент?")
        p.rotate(10.0 * wave)
        p.setBrush(QColor("#34495E"))
        p.setPen(QPen(QColor("#1C2833"), 2.0))
        p.drawRoundedRect(QRectF(-6, -8, 12, 12), 2, 2)
        p.drawRoundedRect(QRectF(-21, -15, 16, 26), 6, 6)
        p.drawRoundedRect(QRectF(5, -15, 16, 26), 6, 6)
        # Blue gleaming lenses
        for lx in (-13, 13):
            p.setBrush(QColor("#5DADE2"))
            p.setPen(QPen(QColor("#1B4F72"), 2.0))
            p.drawEllipse(QPointF(lx, 5), 7.5, 7.5)
            p.setBrush(QColor("#FFFFFF"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(lx - 2.2, 2.5), 2.2, 2.2)

    elif sticker_id == "fast":
        # Speed lightning bolt zipping forward ("Щас сделаю")
        p.translate(3.0 * wave, -1.5 * wave2)
        # Speed lines
        pen = QPen(QColor("#82E0AA"), 2.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(-26, -9), QPointF(-13, -9))
        p.drawLine(QPointF(-24, 1), QPointF(-15, 1))
        p.drawLine(QPointF(-26, 11), QPointF(-12, 11))
        # Green/gold lightning bolt
        bolt = QPolygonF([
            QPointF(4, -23), QPointF(-11, 1), QPointF(-1, 1),
            QPointF(-6, 23), QPointF(15, -3), QPointF(4, -3),
        ])
        p.setBrush(QColor("#27AE60") if wave >= 0 else QColor("#F4D03F"))
        p.setPen(QPen(QColor("#145A32"), 2.2))
        p.drawPolygon(bolt)

    p.restore()


class AnimatedStickerWidget(QWidget):
    """
    Lightweight animated vector sticker widget used in chat bubbles and the sticker picker.
    When external_clock=True (inside StickerPickerBody), driven by one shared QTimer for minimal CPU.
    """

    clicked = Signal(str)

    def __init__(
        self,
        sticker_id: str,
        size: int = 64,
        clickable: bool = False,
        external_clock: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.sticker_id = sticker_id
        self._clickable = bool(clickable)
        self._external_clock = bool(external_clock)
        self._phase: float = 0.0
        self.setFixedSize(size, size)
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._timer: Optional[QTimer] = None
        if not self._external_clock:
            self._timer = QTimer(self)
            self._timer.setInterval(80)
            self._timer.timeout.connect(self._tick)

    def set_phase(self, phase: float) -> None:
        self._phase = float(phase)
        self.update()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.24) % (20.0 * math.pi)
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._timer is not None and not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event) -> None:
        if self._timer is not None:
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
    """
    Scrollable grid of 40 animated stickers with 3 compact category filter tabs
    ('Все', 'Работа', 'Настроение') and a single shared QTimer active ONLY while visible.
    """

    sticker_picked = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._active_category: str = "all"
        self._phase: float = 0.0
        self._anim_widgets: List[AnimatedStickerWidget] = []

        self._shared_timer = QTimer(self)
        self._shared_timer.setInterval(85)
        self._shared_timer.timeout.connect(self._on_shared_tick)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        # ---- Top header + compact category tabs ----
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(4)

        self._cat_group = QButtonGroup(self)
        self._cat_group.setExclusive(True)
        work_cnt = sum(1 for _s, _l, c in STICKER_DEFS if c == "work")
        mood_cnt = sum(1 for _s, _l, c in STICKER_DEFS if c == "mood")
        tabs = [
            ("all", f"Все ({len(STICKER_DEFS)})"),
            ("work", f"Работа ({work_cnt})"),
            ("mood", f"Настроение ({mood_cnt})"),
        ]
        for cat_code, cat_label in tabs:
            btn = QPushButton(cat_label)
            btn.setCheckable(True)
            btn.setFixedHeight(24)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                "QPushButton { background: #F4F7F5; color: #34495E; border: 1px solid #CFDAD3; "
                "border-radius: 10px; padding: 0px 9px; font-size: 8.2pt; font-weight: 600; }"
                "QPushButton:hover:!checked { background: #E6F7EC; }"
                "QPushButton:checked { background: #198744; color: #FFFFFF; border-color: #198744; }"
            )
            if cat_code == "all":
                btn.setChecked(True)
            btn.clicked.connect(lambda _chk=False, c=cat_code: self._set_category(c))
            self._cat_group.addButton(btn)
            top_row.addWidget(btn)
        top_row.addStretch(1)
        root.addLayout(top_row)

        # ---- Scrollable 4-column sticker grid ----
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        self._grid_host = QWidget()
        self._grid_host.setStyleSheet("background: transparent;")
        self._grid = QGridLayout(self._grid_host)
        self._grid.setContentsMargins(0, 2, 4, 2)
        self._grid.setSpacing(5)
        self.scroll.setWidget(self._grid_host)
        root.addWidget(self.scroll, 1)

        self._rebuild_grid()

    def _set_category(self, category: str) -> None:
        if category == self._active_category:
            return
        self._active_category = category
        self._rebuild_grid()
        self.scroll.verticalScrollBar().setValue(0)

    def _rebuild_grid(self) -> None:
        self._anim_widgets.clear()
        while self._grid.count():
            it = self._grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        filtered = [
            (sid, lbl)
            for sid, lbl, cat in STICKER_DEFS
            if self._active_category == "all" or cat == self._active_category
        ]

        cols = 4
        for idx, (sid, label) in enumerate(filtered):
            cell = QWidget()
            cell.setObjectName("StickerCell")
            cell.setFixedSize(78, 70)
            cell.setCursor(Qt.CursorShape.PointingHandCursor)
            cell.setToolTip(label)
            cell.setStyleSheet(
                "QWidget#StickerCell { background: #F8FBF9; border: 1px solid #DCE8E0; border-radius: 8px; }"
                "QWidget#StickerCell:hover { background: #D4EFDF; border-color: #198744; }"
            )
            cl = QVBoxLayout(cell)
            cl.setContentsMargins(3, 4, 3, 3)
            cl.setSpacing(1)

            anim = AnimatedStickerWidget(sid, size=42, clickable=True, external_clock=True)
            anim.set_phase(self._phase)
            anim.clicked.connect(self.sticker_picked.emit)
            self._anim_widgets.append(anim)

            lbl = QLabel(label)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet("font-size: 7.4pt; color: #2C3E50; background: transparent; border: none;")

            cl.addWidget(anim, 0, Qt.AlignmentFlag.AlignCenter)
            cl.addWidget(lbl)
            cell.mousePressEvent = lambda ev, s=sid: (
                self.sticker_picked.emit(s) if ev.button() == Qt.MouseButton.LeftButton else None
            )
            self._grid.addWidget(cell, idx // cols, idx % cols)

    def _on_shared_tick(self) -> None:
        if not self.isVisible():
            self._shared_timer.stop()
            return
        self._phase = (self._phase + 0.25) % (20.0 * math.pi)
        vp = self.scroll.viewport()
        vp_rect = vp.rect() if vp is not None else None
        for anim in self._anim_widgets:
            try:
                if vp is not None and vp_rect is not None:
                    # Only repaint stickers currently scrolled into view (zero wasted CPU on Win 7!)
                    tl = anim.mapTo(vp, anim.rect().topLeft())
                    if tl.y() + anim.height() < -10 or tl.y() > vp_rect.height() + 10:
                        continue
                anim.set_phase(self._phase)
            except RuntimeError:
                pass

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._shared_timer.isActive():
            self._shared_timer.start()

    def hideEvent(self, event) -> None:
        self._shared_timer.stop()
        super().hideEvent(event)
