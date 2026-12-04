import math
import random
from datetime import date, datetime
from typing import List, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

# Each tuple: (icon_key, message_text)
MOTIVATION_MESSAGES: List[Tuple[str, str]] = [
    # --- Командные / внутренние шутки ---
    ("sushi", "Суши ждать не будут!"),
    ("coffee", "Чай или кофе?"),
    ("pie", "За пирожком через дорогу?"),
    ("coffee", "Я пол кружечки!"),
    ("smile", "Меня зовут Боис."),
    ("flame", "А может твёрк?"),
    ("sparkles", "Фиолетовая или розовая?"),
    # --- Бодрые и мотивирующие ---
    ("flame", "Ты просто огонь! Так держать!"),
    ("rocket", "Отличный темп — сегодня всё идёт как по маслу!"),
    ("sparkles", "Золотые руки — и этим всё сказано!"),
    ("trophy", "Уровень мастерства: легенда!"),
    ("bolt", "Заряд на максимум — день точно будет удачным!"),
    ("smile", "Всё под контролем, и это красиво!"),
    ("heart", "Без тебя у нас ничего не получится!"),
    ("heart", "Спасибо, что тащишь — команда это реально ценит!"),
    ("star", "С тобой любая запарка не страшна!"),
    ("star", "Клиенты уходят довольными, и в этом твоя заслуга!"),
    ("trophy", "Когда ты на смене, за результат можно не переживать!"),
    ("bolt", "Даже самый упрямый принтер сдастся перед твоим терпением!"),
    ("sparkles", "Плюс один к карме за качественную работу!"),
    ("coffee", "Самое время сделать глоток кофе или чая и выдохнуть пару минут."),
    ("smile", "Разомни плечи и отвлекись от экрана на 30 секунд — глаза скажут спасибо."),
    ("rocket", "Улыбнись — всё получается на 100%!"),
    ("trophy", "Если бы за выдержку давали медали — полка бы уже прогнулась!"),
    ("star", "Главный секрет отличного сервиса — это ты!"),
]

_ICON_CACHE = {}


def plan_daily_motivation_minutes(today: date, seed_salt: str = "") -> List[int]:
    """
    Plans 2 or 3 random times (in minutes since midnight) between 10:15 and 17:45
    with at least 115 minutes spacing between notifications.
    """
    rng = random.Random(f"{today.isoformat()}::{seed_salt}")
    count = rng.choice([2, 3, 3])
    picked: List[int] = []
    for _ in range(80):
        if len(picked) >= count:
            break
        cand = rng.randint(10 * 60 + 15, 17 * 60 + 45)
        if all(abs(cand - x) >= 115 for x in picked):
            picked.append(cand)
    picked.sort()
    return picked


_CONFIRM_BUTTONS_BY_ICON = {
    "sushi": "Заказываем!",
    "coffee": "Наливай!",
    "pie": "Бегу за пирожком!",
    "flame": "Погнали!",
    "rocket": "Летим!",
    "trophy": "Принято!",
    "bolt": "Заряжен!",
    "heart": "Спасибо!",
    "sparkles": "Красота!",
    "smile": "Улыбнулся!",
    "star": "Супер!",
}


def motivation_confirm_label(icon_key: str, text: str = "") -> str:
    low = str(text or "").lower()
    if "боис" in low:
        return "Привет, Боис!"
    if "твёрк" in low or "тверк" in low:
        return "Может быть :)"
    if "фиолетов" in low:
        return "Выбрал!"
    return _CONFIRM_BUTTONS_BY_ICON.get(str(icon_key or ""), "Принято!")


def pick_motivation_message(used_indices: List[int]) -> Tuple[int, str, str]:
    """Returns (index, icon_key, text), avoiding repeats until the whole pool has been shown."""
    used_set = set(int(i) for i in (used_indices or []))
    pool = [i for i in range(len(MOTIVATION_MESSAGES)) if i not in used_set]
    if not pool:
        pool = list(range(len(MOTIVATION_MESSAGES)))
    idx = random.choice(pool)
    icon_key, text = MOTIVATION_MESSAGES[idx]
    return idx, icon_key, text


def render_motivation_icon(icon_key: str, size: int = 34) -> QPixmap:
    """Renders crisp 2x supersampled color vector icons (Win 7 & Win 11 identical, zero emoji tofu)."""
    key = (str(icon_key or "star"), int(size))
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached

    S = max(64, int(size) * 2)
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(S / 100.0, S / 100.0)

    outline = QColor("#22303C")
    pen = QPen(outline, 3.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)

    bg_map = {
        "sushi": "#FCE5DC",
        "coffee": "#F5E4D3",
        "pie": "#FDEBD0",
        "flame": "#FADBD8",
        "rocket": "#D6EAF8",
        "trophy": "#FCF3CF",
        "bolt": "#FEF5E7",
        "star": "#FEF9E7",
        "sparkles": "#F4ECF7",
        "heart": "#D5F5E3",
        "smile": "#FCF3CF",
    }
    bg_col = QColor(bg_map.get(icon_key, "#EAF8EF"))
    p.setPen(QPen(QColor("#D5E3DA"), 3.0))
    p.setBrush(bg_col)
    p.drawEllipse(QRectF(4, 4, 92, 92))

    p.setPen(pen)
    if icon_key == "sushi":
        # Classic maki sushi roll
        p.setBrush(QColor("#2C3E50"))
        p.drawRoundedRect(QRectF(22, 34, 56, 38), 12, 12)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(24, 24, 52, 26))
        p.setBrush(QColor("#E76F51"))
        p.drawEllipse(QRectF(37, 30, 26, 14))
        p.setBrush(QColor("#2ECC71"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(54, 37), 4.0, 3.0)
    elif icon_key == "coffee":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(36, 16, 8, 16), 90 * 16, 180 * 16)
        p.drawArc(QRectF(49, 14, 8, 16), 90 * 16, 180 * 16)
        p.drawArc(QRectF(62, 41, 18, 22), -90 * 16, 180 * 16)
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(25, 37, 43, 38), 10, 10)
        p.setBrush(QColor("#B57B50"))
        p.drawRoundedRect(QRectF(28, 49, 37, 12), 3, 3)
    elif icon_key == "pie":
        # Golden baked pirozhok / bun
        p.setBrush(QColor("#E6A14A"))
        path = QPainterPath()
        path.moveTo(16, 56)
        path.quadTo(50, 20, 84, 56)
        path.quadTo(50, 82, 16, 56)
        path.closeSubpath()
        p.drawPath(path)
        p.setPen(QPen(QColor("#B9770E"), 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(36, 48), QPointF(44, 41))
        p.drawLine(QPointF(50, 45), QPointF(58, 41))
        p.drawLine(QPointF(62, 50), QPointF(69, 46))
    elif icon_key == "flame":
        outer = QPainterPath()
        outer.moveTo(50, 14)
        outer.cubicTo(72, 34, 84, 52, 78, 72)
        outer.cubicTo(74, 84, 62, 88, 50, 88)
        outer.cubicTo(34, 88, 22, 78, 22, 62)
        outer.cubicTo(22, 48, 32, 36, 38, 29)
        outer.cubicTo(37, 40, 44, 42, 46, 33)
        outer.cubicTo(48, 24, 49, 18, 50, 14)
        outer.closeSubpath()
        p.setBrush(QColor("#E74C3C"))
        p.drawPath(outer)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#F7DC6F"))
        p.drawEllipse(QRectF(39, 56, 22, 26))
    elif icon_key == "rocket":
        p.setBrush(QColor("#E74C3C"))
        p.drawPolygon(QPolygonF([QPointF(38, 54), QPointF(24, 72), QPointF(38, 70)]))
        p.drawPolygon(QPolygonF([QPointF(62, 54), QPointF(76, 72), QPointF(62, 70)]))
        p.setBrush(QColor("#F39C12"))
        p.drawPolygon(QPolygonF([QPointF(43, 72), QPointF(57, 72), QPointF(50, 86)]))
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(36, 17, 28, 56))
        p.setBrush(QColor("#5DADE2"))
        p.drawEllipse(QPointF(50, 42), 7.5, 7.5)
    elif icon_key == "trophy":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(20, 28, 18, 22), 90 * 16, 180 * 16)
        p.drawArc(QRectF(62, 28, 18, 22), -90 * 16, 180 * 16)
        p.setBrush(QColor("#F4D03F"))
        p.drawRoundedRect(QRectF(31, 22, 38, 36), 10, 10)
        p.drawRect(QRectF(45, 58, 10, 14))
        p.drawRoundedRect(QRectF(32, 72, 36, 10), 4, 4)
    elif icon_key == "bolt":
        p.setBrush(QColor("#F5B041"))
        p.drawPolygon(
            QPolygonF([
                QPointF(55, 16), QPointF(28, 54), QPointF(48, 54),
                QPointF(43, 84), QPointF(72, 45), QPointF(52, 45),
            ])
        )
    elif icon_key == "heart":
        h = QPainterPath()
        h.moveTo(50, 78)
        h.cubicTo(20, 58, 18, 30, 36, 26)
        h.cubicTo(45, 24, 50, 32, 50, 36)
        h.cubicTo(50, 32, 55, 24, 64, 26)
        h.cubicTo(82, 30, 80, 58, 50, 78)
        h.closeSubpath()
        p.setBrush(QColor("#27AE60"))
        p.drawPath(h)
    elif icon_key == "sparkles":
        # Two colorful stars (violet & pink!)
        def _four_star(cx: float, cy: float, r_out: float, r_in: float, col: str) -> None:
            pts = []
            for i in range(8):
                ang = math.radians(-90 + i * 45)
                r = r_out if i % 2 == 0 else r_in
                pts.append(QPointF(cx + r * math.cos(ang), cy + r * math.sin(ang)))
            p.setBrush(QColor(col))
            p.drawPolygon(QPolygonF(pts))
        _four_star(38, 44, 22, 8, "#9B59B6")
        _four_star(66, 62, 18, 6.5, "#EC709B")
    elif icon_key == "smile":
        p.setBrush(QColor("#F7DC6F"))
        p.drawEllipse(QRectF(20, 20, 60, 60))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(outline)
        p.drawEllipse(QPointF(39, 44), 3.6, 3.6)
        p.drawEllipse(QPointF(61, 44), 3.6, 3.6)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(34, 46, 32, 22), 200 * 16, 140 * 16)
    else:  # star
        p.setBrush(QColor("#F7C948"))
        pts = []
        for i in range(10):
            ang = math.radians(-90 + i * 36)
            rad = 32.0 if i % 2 == 0 else 14.5
            pts.append(QPointF(50 + rad * math.cos(ang), 52 + rad * math.sin(ang)))
        p.drawPolygon(QPolygonF(pts))

    p.end()
    out = pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    _ICON_CACHE[key] = out
    return out
