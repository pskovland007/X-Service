import math
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

# 30 diverse avatars in Variant 2 (Schematic Minimalism):
# crisp dark-slate outlines + harmonious pastel backgrounds + instantly recognizable silhouettes
AVATAR_CATALOG: List[Dict[str, str]] = [
    # --- Люди и мастера (8) ---
    {"id": "cap_master", "name": "Мастер в кепке", "category": "Люди", "bg": "#E6D7EE"},
    {"id": "glasses_spec", "name": "Специалист в очках", "category": "Люди", "bg": "#FBF0C9"},
    {"id": "helmet_eng", "name": "Инженер в каске", "category": "Люди", "bg": "#D5EEF3"},
    {"id": "headset_mgr", "name": "Менеджер с гарнитурой", "category": "Люди", "bg": "#F9DFD8"},
    {"id": "beard_pro", "name": "Бородатый мастер", "category": "Люди", "bg": "#D9F0E1"},
    {"id": "bob_lady", "name": "Девушка с каре", "category": "Люди", "bg": "#F7DFEA"},
    {"id": "tie_office", "name": "Офисный специалист", "category": "Люди", "bg": "#D9E6F7"},
    {"id": "hoodie_dev", "name": "Мастер в худи", "category": "Люди", "bg": "#E1E8ED"},
    # --- Животные (10) ---
    {"id": "bear_hat", "name": "Медведь", "category": "Животные", "bg": "#D3ECE6"},
    {"id": "fox_minimal", "name": "Лиса", "category": "Животные", "bg": "#FCE2D0"},
    {"id": "cat_calm", "name": "Кот", "category": "Животные", "bg": "#FBF1CC"},
    {"id": "owl_wise", "name": "Сова", "category": "Животные", "bg": "#E1DCF5"},
    {"id": "panda_cute", "name": "Панда", "category": "Животные", "bg": "#D6F0DF"},
    {"id": "dog_buddy", "name": "Пёс", "category": "Животные", "bg": "#F6E5D4"},
    {"id": "raccoon_tech", "name": "Енот", "category": "Животные", "bg": "#DCE6EC"},
    {"id": "bunny_soft", "name": "Заяц", "category": "Животные", "bg": "#FBE0EB"},
    {"id": "wolf_grey", "name": "Волк", "category": "Животные", "bg": "#D7E3F0"},
    {"id": "penguin_cool", "name": "Пингвин", "category": "Животные", "bg": "#D3EFF7"},
    {"id": "catfish_whiskers", "name": "Сом", "category": "Животные", "bg": "#CFE8EA"},
    {"id": "perch_striped", "name": "Окунь", "category": "Животные", "bg": "#D7EFE2"},
    {"id": "boar_tusks", "name": "Кабан", "category": "Животные", "bg": "#F1DFD2"},
    {"id": "toad_chill", "name": "Жаба", "category": "Животные", "bg": "#DFF0D0"},
    {"id": "macaque_monkey", "name": "Макака", "category": "Животные", "bg": "#F7E4CF"},
    {"id": "snow_leopard", "name": "Снежный барс", "category": "Животные", "bg": "#DCEBF3"},
    # --- Техника и сервис (6) ---
    {"id": "rocket_go", "name": "Ракета", "category": "Техника", "bg": "#D6EEDC"},
    {"id": "gear_wrench", "name": "Шестерёнка и ключ", "category": "Техника", "bg": "#EAD7EE"},
    {"id": "printer_pro", "name": "Принтер", "category": "Техника", "bg": "#D6E8F6"},
    {"id": "robot_bot", "name": "Робот", "category": "Техника", "bg": "#DCECF0"},
    {"id": "chip_cpu", "name": "Микросхема", "category": "Техника", "bg": "#E0E6F8"},
    {"id": "toner_drop", "name": "Картридж / CMYK", "category": "Техника", "bg": "#D8F2E7"},
    # --- Символы и хобби (6) ---
    {"id": "coffee_cup", "name": "Чашка кофе", "category": "Символы", "bg": "#F5E4D3"},
    {"id": "star_gold", "name": "Звезда", "category": "Символы", "bg": "#FCF2C8"},
    {"id": "bolt_fast", "name": "Молния", "category": "Символы", "bg": "#FDE6C9"},
    {"id": "cactus_pot", "name": "Кактус", "category": "Символы", "bg": "#DDF2D8"},
    {"id": "mountains", "name": "Горы", "category": "Символы", "bg": "#D9EBF6"},
    {"id": "gamepad", "name": "Геймпад", "category": "Символы", "bg": "#E5DCF6"},
]

AVATAR_BY_ID: Dict[str, Dict[str, str]] = {a["id"]: a for a in AVATAR_CATALOG}
AVATAR_CATEGORIES: List[str] = ["Все", "Люди", "Животные", "Техника", "Символы"]

_PIXMAP_CACHE: Dict[Tuple[str, int, bool, bool, int, bool], QPixmap] = {}
_OUTLINE = QColor("#22303C")


def _pen(w: float = 3.2, color: QColor = _OUTLINE) -> QPen:
    p = QPen(color, w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    return p


def _draw_person_base(p: QPainter, shirt_col: str, skin_col: str = "#F5D9C4") -> None:
    # Shoulders / torso
    p.setPen(_pen(3.2))
    p.setBrush(QColor(shirt_col))
    p.drawRoundedRect(QRectF(23, 66, 54, 34), 18, 18)
    # Neck
    p.setBrush(QColor(skin_col))
    p.drawRoundedRect(QRectF(43, 57, 14, 15), 4, 4)
    # Head oval
    p.drawEllipse(QRectF(31, 24, 38, 40))


def _draw_minimal_eyes(p: QPainter, y: float = 44.0) -> None:
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(_OUTLINE)
    p.drawEllipse(QPointF(42, y), 2.3, 2.3)
    p.drawEllipse(QPointF(58, y), 2.3, 2.3)


def _draw_smile(p: QPainter, y: float = 51.0) -> None:
    p.setPen(_pen(2.4))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(QRectF(43, y - 4, 14, 9), 205 * 16, 130 * 16)


def _draw_avatar_art(p: QPainter, aid: str) -> None:
    """Draws schematic minimalist artwork in normalized 100x100 coordinate space."""
    if aid == "cap_master":
        _draw_person_base(p, "#85B8CB")
        # Cap crown
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#6E9DB5"))
        p.drawChord(QRectF(29, 17, 42, 34), 0, 180 * 16)
        # Cap brim
        p.setBrush(QColor("#527E96"))
        p.drawRoundedRect(QRectF(27, 30, 48, 7), 3.5, 3.5)
        # Collar line
        p.setPen(_pen(2.6))
        p.drawLine(QPointF(42, 68), QPointF(50, 77))
        p.drawLine(QPointF(58, 68), QPointF(50, 77))

    elif aid == "glasses_spec":
        _draw_person_base(p, "#86B5A8")
        # Hair silhouette behind/top
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#B98967"))
        p.drawChord(QRectF(27, 19, 46, 38), 0, 180 * 16)
        p.drawRoundedRect(QRectF(27, 36, 8, 26), 4, 4)
        p.drawRoundedRect(QRectF(65, 36, 8, 26), 4, 4)
        # Round glasses
        p.setBrush(QColor("#EAF6F9"))
        p.drawEllipse(QRectF(34, 38, 13, 12))
        p.drawEllipse(QRectF(53, 38, 13, 12))
        p.drawLine(QPointF(47, 44), QPointF(53, 44))
        _draw_smile(p, 54)

    elif aid == "helmet_eng":
        _draw_person_base(p, "#E2A663")
        # Hard hat
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#F3C754"))
        p.drawChord(QRectF(28, 16, 44, 38), 0, 180 * 16)
        p.drawRoundedRect(QRectF(25, 31, 50, 7), 3.5, 3.5)
        p.drawLine(QPointF(45, 18), QPointF(45, 31))
        p.drawLine(QPointF(55, 18), QPointF(55, 31))
        _draw_minimal_eyes(p, 46)
        _draw_smile(p, 53)

    elif aid == "headset_mgr":
        _draw_person_base(p, "#7E9EC9")
        # Hair cap
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#6E5647"))
        p.drawChord(QRectF(31, 21, 38, 28), 0, 180 * 16)
        # Headset band & earcups
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(23, 17, 54, 48), 0, 180 * 16)
        p.setBrush(QColor("#E37A6B"))
        p.drawRoundedRect(QRectF(21, 37, 9, 16), 4, 4)
        p.drawRoundedRect(QRectF(70, 37, 9, 16), 4, 4)
        # Mic boom
        p.drawLine(QPointF(71, 50), QPointF(56, 56))
        _draw_minimal_eyes(p, 44)

    elif aid == "beard_pro":
        _draw_person_base(p, "#67A981")
        # Hair
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#7B533E"))
        p.drawChord(QRectF(31, 20, 38, 28), 0, 180 * 16)
        # Beard
        p.drawChord(QRectF(31, 34, 38, 32), 180 * 16, 180 * 16)
        _draw_minimal_eyes(p, 42)
        p.setPen(_pen(2.4, QColor("#F5D9C4")))
        p.drawLine(QPointF(45, 53), QPointF(55, 53))

    elif aid == "bob_lady":
        _draw_person_base(p, "#D78BB0")
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#825B4A"))
        path = QPainterPath()
        path.moveTo(26, 62)
        path.lineTo(26, 36)
        path.arcTo(QRectF(26, 18, 48, 38), 180, -180)
        path.lineTo(74, 62)
        path.lineTo(66, 62)
        path.lineTo(66, 39)
        path.lineTo(34, 39)
        path.lineTo(34, 62)
        path.closeSubpath()
        p.drawPath(path)
        _draw_minimal_eyes(p, 45)
        _draw_smile(p, 53)

    elif aid == "tie_office":
        _draw_person_base(p, "#FFFFFF")
        # Hair side part
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#5C6A79"))
        p.drawChord(QRectF(31, 20, 38, 28), 0, 180 * 16)
        # Tie
        p.setBrush(QColor("#4F81BD"))
        p.drawPolygon(QPolygonF([QPointF(46, 67), QPointF(54, 67), QPointF(56, 86), QPointF(50, 93), QPointF(44, 86)]))
        _draw_minimal_eyes(p, 44)
        _draw_smile(p, 52)

    elif aid == "hoodie_dev":
        _draw_person_base(p, "#6F889E")
        # Hoodie hood arch around head
        p.setPen(_pen(3.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(23, 17, 54, 52), -20 * 16, 220 * 16)
        # Hoodie strings
        p.setPen(_pen(2.6))
        p.drawLine(QPointF(43, 68), QPointF(43, 83))
        p.drawLine(QPointF(57, 68), QPointF(57, 83))
        _draw_minimal_eyes(p, 44)
        _draw_smile(p, 52)

    elif aid == "bear_hat":
        # Bear ears
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#B78663"))
        p.drawEllipse(QRectF(23, 25, 18, 18))
        p.drawEllipse(QRectF(59, 25, 18, 18))
        # Head
        p.drawEllipse(QRectF(25, 30, 50, 46))
        # Snout
        p.setBrush(QColor("#F3D5B5"))
        p.drawEllipse(QRectF(37, 50, 26, 21))
        # Nose
        p.setBrush(_OUTLINE)
        p.drawEllipse(QRectF(45, 53, 10, 7))
        p.drawLine(QPointF(50, 60), QPointF(50, 65))
        _draw_minimal_eyes(p, 46)

    elif aid == "fox_minimal":
        p.setPen(_pen(3.2))
        # Ears
        p.setBrush(QColor("#E88B53"))
        p.drawPolygon(QPolygonF([QPointF(24, 48), QPointF(26, 18), QPointF(46, 36)]))
        p.drawPolygon(QPolygonF([QPointF(76, 48), QPointF(74, 18), QPointF(54, 36)]))
        # Face diamond
        p.drawPolygon(QPolygonF([QPointF(22, 46), QPointF(50, 32), QPointF(78, 46), QPointF(50, 78)]))
        # White cheeks
        p.setBrush(QColor("#FFFFFF"))
        p.drawPolygon(QPolygonF([QPointF(22, 46), QPointF(40, 54), QPointF(50, 78)]))
        p.drawPolygon(QPolygonF([QPointF(78, 46), QPointF(60, 54), QPointF(50, 78)]))
        # Nose
        p.setBrush(_OUTLINE)
        p.drawEllipse(QPointF(50, 72), 4.0, 3.2)
        _draw_minimal_eyes(p, 50)

    elif aid == "cat_calm":
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#F2B872"))
        p.drawPolygon(QPolygonF([QPointF(26, 44), QPointF(29, 20), QPointF(46, 35)]))
        p.drawPolygon(QPolygonF([QPointF(74, 44), QPointF(71, 20), QPointF(54, 35)]))
        p.drawEllipse(QRectF(24, 32, 52, 44))
        # Whiskers
        p.setPen(_pen(2.3))
        p.drawLine(QPointF(16, 53), QPointF(30, 55))
        p.drawLine(QPointF(16, 61), QPointF(30, 60))
        p.drawLine(QPointF(84, 53), QPointF(70, 55))
        p.drawLine(QPointF(84, 61), QPointF(70, 60))
        # Nose & mouth
        p.setBrush(QColor("#E38C8C"))
        p.drawPolygon(QPolygonF([QPointF(46, 54), QPointF(54, 54), QPointF(50, 59)]))
        _draw_minimal_eyes(p, 48)

    elif aid == "owl_wise":
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#A392C7"))
        # Body/head
        p.drawRoundedRect(QRectF(26, 26, 48, 52), 22, 22)
        # Ear tufts
        p.drawPolygon(QPolygonF([QPointF(27, 36), QPointF(24, 20), QPointF(40, 28)]))
        p.drawPolygon(QPolygonF([QPointF(73, 36), QPointF(76, 20), QPointF(60, 28)]))
        # Big eyes
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(31, 37, 18, 18))
        p.drawEllipse(QRectF(51, 37, 18, 18))
        p.setBrush(_OUTLINE)
        p.drawEllipse(QPointF(40, 46), 3.3, 3.3)
        p.drawEllipse(QPointF(60, 46), 3.3, 3.3)
        # Beak
        p.setBrush(QColor("#F2B84B"))
        p.drawPolygon(QPolygonF([QPointF(46, 54), QPointF(54, 54), QPointF(50, 63)]))

    elif aid == "panda_cute":
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#36454F"))
        p.drawEllipse(QRectF(22, 22, 18, 18))
        p.drawEllipse(QRectF(60, 22, 18, 18))
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(24, 29, 52, 46))
        # Eye patches
        p.setBrush(QColor("#36454F"))
        p.drawEllipse(QRectF(32, 42, 14, 15))
        p.drawEllipse(QRectF(54, 42, 14, 15))
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QPointF(39, 48), 2.5, 2.5)
        p.drawEllipse(QPointF(61, 48), 2.5, 2.5)
        # Nose
        p.setBrush(_OUTLINE)
        p.drawEllipse(QRectF(45, 57, 10, 6))

    elif aid == "dog_buddy":
        p.setPen(_pen(3.2))
        # Floppy ears
        p.setBrush(QColor("#A6754B"))
        p.drawRoundedRect(QRectF(18, 34, 15, 34), 7, 7)
        p.drawRoundedRect(QRectF(67, 34, 15, 34), 7, 7)
        # Face
        p.setBrush(QColor("#DFB285"))
        p.drawRoundedRect(QRectF(28, 28, 44, 46), 18, 18)
        p.setBrush(QColor("#F7E5D0"))
        p.drawEllipse(QRectF(36, 50, 28, 20))
        p.setBrush(_OUTLINE)
        p.drawEllipse(QRectF(45, 52, 10, 7))
        _draw_minimal_eyes(p, 44)

    elif aid == "raccoon_tech":
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#92A2AE"))
        p.drawPolygon(QPolygonF([QPointF(26, 40), QPointF(29, 20), QPointF(45, 32)]))
        p.drawPolygon(QPolygonF([QPointF(74, 40), QPointF(71, 20), QPointF(55, 32)]))
        p.drawEllipse(QRectF(23, 31, 54, 44))
        # Dark mask
        p.setBrush(QColor("#4A5A67"))
        p.drawRoundedRect(QRectF(28, 42, 44, 15), 7, 7)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QPointF(39, 49), 3.0, 3.0)
        p.drawEllipse(QPointF(61, 49), 3.0, 3.0)
        p.drawEllipse(QRectF(40, 58, 20, 14))
        p.setBrush(_OUTLINE)
        p.drawEllipse(QPointF(50, 63), 3.5, 2.8)

    elif aid == "bunny_soft":
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(32, 13, 13, 34), 6.5, 6.5)
        p.drawRoundedRect(QRectF(55, 13, 13, 34), 6.5, 6.5)
        p.setBrush(QColor("#F7BACF"))
        p.drawRoundedRect(QRectF(35, 18, 7, 22), 3.5, 3.5)
        p.drawRoundedRect(QRectF(58, 18, 7, 22), 3.5, 3.5)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(26, 38, 48, 42))
        p.setBrush(QColor("#F193B2"))
        p.drawEllipse(QPointF(50, 61), 4.0, 3.0)
        _draw_minimal_eyes(p, 53)

    elif aid == "wolf_grey":
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#8096AB"))
        p.drawPolygon(QPolygonF([QPointF(26, 46), QPointF(28, 18), QPointF(45, 34)]))
        p.drawPolygon(QPolygonF([QPointF(74, 46), QPointF(72, 18), QPointF(55, 34)]))
        p.drawPolygon(QPolygonF([QPointF(24, 46), QPointF(50, 30), QPointF(76, 46), QPointF(66, 72), QPointF(50, 79), QPointF(34, 72)]))
        p.setBrush(QColor("#EBF1F6"))
        p.drawPolygon(QPolygonF([QPointF(34, 54), QPointF(50, 48), QPointF(66, 54), QPointF(50, 78)]))
        p.setBrush(_OUTLINE)
        p.drawEllipse(QPointF(50, 71), 4.2, 3.2)
        _draw_minimal_eyes(p, 49)

    elif aid == "penguin_cool":
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#3D5366"))
        p.drawEllipse(QRectF(26, 22, 48, 56))
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(33, 35, 34, 40))
        p.setBrush(QColor("#F39C38"))
        p.drawPolygon(QPolygonF([QPointF(43, 52), QPointF(57, 52), QPointF(50, 62)]))
        _draw_minimal_eyes(p, 45)

    elif aid == "catfish_whiskers":
        p.setPen(_pen(3.2))
        # Side pectoral fins
        p.setBrush(QColor("#6E8B94"))
        p.drawEllipse(QRectF(14, 52, 18, 12))
        p.drawEllipse(QRectF(68, 52, 18, 12))
        # Broad flat catfish head
        p.setBrush(QColor("#7E9BA4"))
        p.drawEllipse(QRectF(20, 29, 60, 44))
        # Pale belly chin
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#C6D9DD"))
        p.drawChord(QRectF(25, 42, 50, 29), 180 * 16, 180 * 16)
        # Re-stroke head outline
        p.setPen(_pen(3.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(20, 29, 60, 44))
        # Long signature catfish whiskers (barbels)
        p.setPen(_pen(2.8))
        w1 = QPainterPath(QPointF(26, 56))
        w1.quadTo(QPointF(14, 62), QPointF(10, 74))
        p.drawPath(w1)
        w2 = QPainterPath(QPointF(74, 56))
        w2.quadTo(QPointF(86, 62), QPointF(90, 74))
        p.drawPath(w2)
        w3 = QPainterPath(QPointF(28, 63))
        w3.quadTo(QPointF(20, 72), QPointF(18, 82))
        p.drawPath(w3)
        w4 = QPainterPath(QPointF(72, 63))
        w4.quadTo(QPointF(80, 72), QPointF(82, 82))
        p.drawPath(w4)
        # Wide grin & wide-set small eyes
        p.setPen(_pen(2.6))
        p.drawArc(QRectF(33, 50, 34, 14), 195 * 16, 150 * 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_OUTLINE)
        p.drawEllipse(QPointF(34, 43), 2.7, 2.7)
        p.drawEllipse(QPointF(66, 43), 2.7, 2.7)

    elif aid == "perch_striped":
        p.setPen(_pen(3.0))
        # Spiky dorsal fin
        p.setBrush(QColor("#6C9B68"))
        p.drawPolygon(QPolygonF([
            QPointF(32, 34), QPointF(38, 19), QPointF(45, 29),
            QPointF(52, 18), QPointF(59, 29), QPointF(66, 22), QPointF(69, 36),
        ]))
        # Red tail & lower fins (signature European perch!)
        p.setBrush(QColor("#E06652"))
        p.drawPolygon(QPolygonF([QPointF(73, 50), QPointF(89, 36), QPointF(86, 50), QPointF(89, 64)]))
        p.drawPolygon(QPolygonF([QPointF(42, 66), QPointF(52, 79), QPointF(58, 66)]))
        # Fish body
        p.setBrush(QColor("#92BD78"))
        p.drawEllipse(QRectF(17, 32, 60, 36))
        # Dark vertical perch stripes
        p.setPen(_pen(3.4, QColor("#36593A")))
        p.drawLine(QPointF(42, 35), QPointF(44, 54))
        p.drawLine(QPointF(53, 34), QPointF(55, 55))
        p.drawLine(QPointF(64, 37), QPointF(65, 53))
        # Eye & gill & smile
        p.setPen(_pen(2.4))
        p.setBrush(QColor("#F7D469"))
        p.drawEllipse(QPointF(29, 46), 4.6, 4.6)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_OUTLINE)
        p.drawEllipse(QPointF(29, 46), 2.2, 2.2)
        p.setPen(_pen(2.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(33, 41, 10, 18), -60 * 16, 120 * 16)

    elif aid == "boar_tusks":
        p.setPen(_pen(3.2))
        # Pointed ears
        p.setBrush(QColor("#8C6750"))
        p.drawPolygon(QPolygonF([QPointF(24, 41), QPointF(23, 21), QPointF(41, 31)]))
        p.drawPolygon(QPolygonF([QPointF(76, 41), QPointF(77, 21), QPointF(59, 31)]))
        # Head
        p.setBrush(QColor("#9F765B"))
        p.drawEllipse(QRectF(23, 28, 54, 48))
        # Mohawk tuft
        p.setBrush(QColor("#694A38"))
        p.drawPolygon(QPolygonF([QPointF(42, 29), QPointF(50, 16), QPointF(58, 29)]))
        # Snout (пятачок)
        p.setBrush(QColor("#D9A690"))
        p.drawEllipse(QRectF(34, 49, 32, 22))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_OUTLINE)
        p.drawEllipse(QPointF(44, 59), 2.8, 3.6)
        p.drawEllipse(QPointF(56, 59), 2.8, 3.6)
        # Curved white tusks!
        p.setPen(_pen(2.8))
        p.setBrush(QColor("#FFFFFF"))
        p.drawPolygon(QPolygonF([QPointF(33, 64), QPointF(24, 51), QPointF(37, 57)]))
        p.drawPolygon(QPolygonF([QPointF(67, 64), QPointF(76, 51), QPointF(63, 57)]))
        # Determined eyebrows & eyes
        p.setPen(_pen(2.6))
        p.drawLine(QPointF(34, 40), QPointF(44, 43))
        p.drawLine(QPointF(66, 40), QPointF(56, 43))
        _draw_minimal_eyes(p, 46)

    elif aid == "toad_chill":
        p.setPen(_pen(3.2))
        # Big bumpy top eyes
        p.setBrush(QColor("#82B366"))
        p.drawEllipse(QRectF(26, 21, 20, 20))
        p.drawEllipse(QRectF(54, 21, 20, 20))
        # Wide toad face
        p.drawEllipse(QRectF(19, 33, 62, 43))
        # Lighter chin
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#CBE3B4"))
        p.drawChord(QRectF(24, 44, 52, 30), 180 * 16, 180 * 16)
        # Cute warts / cheek spots
        p.setBrush(QColor("#6C9A52"))
        p.drawEllipse(QPointF(28, 52), 3.0, 3.0)
        p.drawEllipse(QPointF(72, 52), 3.0, 3.0)
        p.drawEllipse(QPointF(25, 58), 2.0, 2.0)
        p.drawEllipse(QPointF(75, 58), 2.0, 2.0)
        # Re-stroke face
        p.setPen(_pen(3.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(19, 33, 62, 43))
        # Eye whites & pupils
        p.setBrush(QColor("#FFF9D6"))
        p.drawEllipse(QRectF(30, 25, 12, 12))
        p.drawEllipse(QRectF(58, 25, 12, 12))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_OUTLINE)
        p.drawEllipse(QPointF(36, 31), 2.8, 2.8)
        p.drawEllipse(QPointF(64, 31), 2.8, 2.8)
        # Wide chill smile
        p.setPen(_pen(2.8))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(30, 48, 40, 18), 200 * 16, 140 * 16)

    elif aid == "macaque_monkey":
        p.setPen(_pen(3.2))
        # Round side ears with light inner ear
        p.setBrush(QColor("#A9744F"))
        p.drawEllipse(QRectF(15, 36, 17, 19))
        p.drawEllipse(QRectF(68, 36, 17, 19))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#F2CEAE"))
        p.drawEllipse(QRectF(19, 41, 9, 10))
        p.drawEllipse(QRectF(72, 41, 9, 10))
        # Main head & cheeky top fur tuft
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#A9744F"))
        p.drawEllipse(QRectF(24, 24, 52, 51))
        p.drawPolygon(QPolygonF([QPointF(44, 25), QPointF(50, 15), QPointF(56, 25)]))
        # Classic heart-shaped beige macaque face mask
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#F4D4B5"))
        p.drawEllipse(QRectF(31, 32, 22, 22))
        p.drawEllipse(QRectF(47, 32, 22, 22))
        p.drawEllipse(QRectF(31, 46, 38, 28))
        # Subtle muzzle outline & nose dots
        p.setPen(_pen(2.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(34, 52, 32, 20), 200 * 16, 140 * 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_OUTLINE)
        p.drawEllipse(QPointF(46, 54), 1.9, 1.5)
        p.drawEllipse(QPointF(54, 54), 1.9, 1.5)
        # Eyes & friendly grin
        _draw_minimal_eyes(p, 44)
        p.setPen(_pen(2.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(40, 56, 20, 10), 200 * 16, 140 * 16)

    elif aid == "snow_leopard":
        p.setPen(_pen(3.2))
        # Rounded snow leopard ears
        p.setBrush(QColor("#DCE3E8"))
        p.drawEllipse(QRectF(22, 21, 18, 18))
        p.drawEllipse(QRectF(60, 21, 18, 18))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#9EAAB4"))
        p.drawEllipse(QRectF(26, 25, 10, 10))
        p.drawEllipse(QRectF(64, 25, 10, 10))
        # Broad snowy-grey feline head
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#EDF2F5"))
        p.drawEllipse(QRectF(22, 28, 56, 48))
        # Characteristic charcoal leopard spots/rosettes on forehead & cheeks
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#5D6D7E"))
        p.drawEllipse(QPointF(50, 35), 3.4, 2.6)
        p.drawEllipse(QPointF(39, 38), 2.8, 2.2)
        p.drawEllipse(QPointF(61, 38), 2.8, 2.2)
        p.drawEllipse(QPointF(30, 52), 3.2, 2.5)
        p.drawEllipse(QPointF(70, 52), 3.2, 2.5)
        p.drawEllipse(QPointF(33, 62), 2.5, 2.0)
        p.drawEllipse(QPointF(67, 62), 2.5, 2.0)
        # Lighter white muzzle pads
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(36, 52, 15, 14))
        p.drawEllipse(QRectF(49, 52, 15, 14))
        # Icy pale-blue eyes with dark pupils
        p.setPen(_pen(2.2))
        p.setBrush(QColor("#A9D6E5"))
        p.drawEllipse(QPointF(40, 47), 4.6, 4.2)
        p.drawEllipse(QPointF(60, 47), 4.6, 4.2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_OUTLINE)
        p.drawEllipse(QPointF(40, 47), 2.1, 2.3)
        p.drawEllipse(QPointF(60, 47), 2.1, 2.3)
        # Pinkish-slate feline nose & mouth
        p.setPen(_pen(2.2))
        p.setBrush(QColor("#D98880"))
        p.drawPolygon(QPolygonF([QPointF(45, 55), QPointF(55, 55), QPointF(50, 61)]))
        p.drawLine(QPointF(50, 61), QPointF(50, 65))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(42, 61, 8, 6), 190 * 16, 150 * 16)
        p.drawArc(QRectF(50, 61, 8, 6), 200 * 16, 150 * 16)
        # Short crisp whiskers
        p.setPen(_pen(2.0, QColor("#566573")))
        p.drawLine(QPointF(16, 57), QPointF(31, 58))
        p.drawLine(QPointF(17, 63), QPointF(31, 62))
        p.drawLine(QPointF(84, 57), QPointF(69, 58))
        p.drawLine(QPointF(83, 63), QPointF(69, 62))

    elif aid == "rocket_go":
        p.setPen(_pen(3.2))
        # Fins
        p.setBrush(QColor("#E37A6B"))
        p.drawPolygon(QPolygonF([QPointF(38, 54), QPointF(24, 72), QPointF(38, 70)]))
        p.drawPolygon(QPolygonF([QPointF(62, 54), QPointF(76, 72), QPointF(62, 70)]))
        # Flame
        p.setBrush(QColor("#F4B942"))
        p.drawPolygon(QPolygonF([QPointF(43, 72), QPointF(57, 72), QPointF(50, 87)]))
        # Body
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(36, 17, 28, 57))
        # Window
        p.setBrush(QColor("#78B8D8"))
        p.drawEllipse(QPointF(50, 42), 7.5, 7.5)

    elif aid == "gear_wrench":
        p.setPen(_pen(3.0))
        p.setBrush(QColor("#C6D3DC"))
        # Outer gear teeth
        cx, cy = 50.0, 50.0
        for i in range(8):
            p.save()
            p.translate(cx, cy)
            p.rotate(i * 45)
            p.drawRoundedRect(QRectF(-5.5, -33, 11, 66), 2.5, 2.5)
            p.restore()
        p.drawEllipse(QPointF(cx, cy), 24, 24)
        p.setBrush(QColor("#EAD7EE"))
        p.drawEllipse(QPointF(cx, cy), 12, 12)
        # Diagonal wrench bar
        p.save()
        p.translate(cx, cy)
        p.rotate(-45)
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(-5, -24, 10, 48), 3, 3)
        p.restore()

    elif aid == "printer_pro":
        p.setPen(_pen(3.2))
        # Top paper tray
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(33, 19, 34, 20), 3, 3)
        # Body
        p.setBrush(QColor("#8EB9D8"))
        p.drawRoundedRect(QRectF(20, 36, 60, 30), 7, 7)
        # Bottom output paper
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(31, 56, 38, 24), 3, 3)
        p.setPen(_pen(2.2))
        p.drawLine(QPointF(38, 65), QPointF(62, 65))
        p.drawLine(QPointF(38, 72), QPointF(56, 72))
        # Status LED
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#27AE60"))
        p.drawEllipse(QPointF(70, 45), 3.2, 3.2)

    elif aid == "robot_bot":
        p.setPen(_pen(3.2))
        # Antenna
        p.drawLine(QPointF(50, 17), QPointF(50, 29))
        p.setBrush(QColor("#E37A6B"))
        p.drawEllipse(QPointF(50, 16), 4.5, 4.5)
        # Head
        p.setBrush(QColor("#B6D4E0"))
        p.drawRoundedRect(QRectF(23, 29, 54, 46), 12, 12)
        # Screen visor
        p.setBrush(QColor("#324758"))
        p.drawRoundedRect(QRectF(31, 39, 38, 22), 6, 6)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#7CE8C8"))
        p.drawEllipse(QPointF(42, 50), 3.5, 3.5)
        p.drawEllipse(QPointF(58, 50), 3.5, 3.5)

    elif aid == "chip_cpu":
        p.setPen(_pen(3.0))
        # Pins
        for off in (34, 44, 56, 66):
            p.drawLine(QPointF(off, 18), QPointF(off, 28))
            p.drawLine(QPointF(off, 72), QPointF(off, 82))
            p.drawLine(QPointF(18, off), QPointF(28, off))
            p.drawLine(QPointF(72, off), QPointF(82, off))
        # Chip package
        p.setBrush(QColor("#6E87B8"))
        p.drawRoundedRect(QRectF(27, 27, 46, 46), 7, 7)
        p.setBrush(QColor("#F3C754"))
        p.drawRoundedRect(QRectF(38, 38, 24, 24), 4, 4)

    elif aid == "toner_drop":
        p.setPen(_pen(3.2))
        # Stylized cartridge cylinder + 4 CMYK dots
        p.setBrush(QColor("#5FA882"))
        p.drawRoundedRect(QRectF(20, 32, 60, 26), 8, 8)
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(28, 39, 44, 12), 4, 4)
        dots = [(30, "#00AEEF"), (43, "#EC008C"), (57, "#FFF200"), (70, "#22303C")]
        for dx, col in dots:
            p.setBrush(QColor(col))
            p.drawEllipse(QPointF(dx, 70), 5.2, 5.2)

    elif aid == "coffee_cup":
        p.setPen(_pen(3.2))
        # Steam lines
        p.drawArc(QRectF(36, 17, 8, 16), 90 * 16, 180 * 16)
        p.drawArc(QRectF(48, 15, 8, 16), 90 * 16, 180 * 16)
        # Handle
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(61, 41, 18, 22), -90 * 16, 180 * 16)
        # Cup body
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(26, 37, 42, 38), 10, 10)
        p.setBrush(QColor("#B57B50"))
        p.drawRoundedRect(QRectF(28, 49, 38, 12), 3, 3)

    elif aid == "star_gold":
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#F7C948"))
        pts = []
        for i in range(10):
            ang = math.radians(-90 + i * 36)
            rad = 32.0 if i % 2 == 0 else 14.5
            pts.append(QPointF(50 + rad * math.cos(ang), 52 + rad * math.sin(ang)))
        p.drawPolygon(QPolygonF(pts))

    elif aid == "bolt_fast":
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#F5B041"))
        p.drawPolygon(
            QPolygonF([
                QPointF(55, 17),
                QPointF(29, 54),
                QPointF(48, 54),
                QPointF(43, 83),
                QPointF(71, 45),
                QPointF(52, 45),
            ])
        )

    elif aid == "cactus_pot":
        p.setPen(_pen(3.2))
        # Cactus body + arms
        p.setBrush(QColor("#67B578"))
        p.drawRoundedRect(QRectF(42, 22, 16, 40), 8, 8)
        p.drawRoundedRect(QRectF(27, 35, 11, 20), 5.5, 5.5)
        p.drawRoundedRect(QRectF(62, 31, 11, 20), 5.5, 5.5)
        p.drawLine(QPointF(36, 49), QPointF(42, 49))
        p.drawLine(QPointF(58, 45), QPointF(64, 45))
        # Pot
        p.setBrush(QColor("#D9885B"))
        p.drawPolygon(QPolygonF([QPointF(32, 60), QPointF(68, 60), QPointF(62, 81), QPointF(38, 81)]))

    elif aid == "mountains":
        p.setPen(_pen(3.2))
        # Sun
        p.setBrush(QColor("#F7C948"))
        p.drawEllipse(QPointF(68, 30), 8, 8)
        # Back peak
        p.setBrush(QColor("#82A9C9"))
        p.drawPolygon(QPolygonF([QPointF(36, 76), QPointF(60, 36), QPointF(84, 76)]))
        # Front peak
        p.setBrush(QColor("#5C87AD"))
        p.drawPolygon(QPolygonF([QPointF(16, 76), QPointF(42, 34), QPointF(68, 76)]))
        # Snow cap
        p.setBrush(QColor("#FFFFFF"))
        p.drawPolygon(QPolygonF([QPointF(34, 47), QPointF(42, 34), QPointF(50, 47), QPointF(42, 44)]))

    elif aid == "gamepad":
        p.setPen(_pen(3.2))
        p.setBrush(QColor("#9D8AC7"))
        p.drawRoundedRect(QRectF(19, 34, 62, 34), 16, 16)
        # D-pad
        p.setPen(_pen(3.4, QColor("#FFFFFF")))
        p.drawLine(QPointF(33, 45), QPointF(33, 57))
        p.drawLine(QPointF(27, 51), QPointF(39, 51))
        # Buttons
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#F7C948"))
        p.drawEllipse(QPointF(64, 46), 3.6, 3.6)
        p.setBrush(QColor("#6CE0A7"))
        p.drawEllipse(QPointF(71, 53), 3.6, 3.6)
        p.setBrush(QColor("#F18C8E"))
        p.drawEllipse(QPointF(57, 53), 3.6, 3.6)

    else:
        _draw_person_base(p, "#85B8CB")
        _draw_minimal_eyes(p, 44)
        _draw_smile(p, 52)


def render_avatar_pixmap(
    avatar_id: str,
    size: int = 32,
    online_dot: bool = False,
    highlight_ring: bool = False,
    unread_count: int = 0,
    dimmed: bool = False,
) -> QPixmap:
    """Renders a crisp, 2x supersampled circular minimalist avatar QPixmap."""
    aid = avatar_id if avatar_id in AVATAR_BY_ID else "cap_master"
    uc = max(0, int(unread_count or 0))
    key = (aid, int(size), bool(online_dot), bool(highlight_ring), min(uc, 10), bool(dimmed))
    cached = _PIXMAP_CACHE.get(key)
    if cached is not None:
        return cached

    meta = AVATAR_BY_ID[aid]
    S = max(64, int(size) * 2)
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)

    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    scale = S / 100.0
    p.scale(scale, scale)

    if dimmed:
        p.setOpacity(0.38)

    # Clip inner art to circular badge
    circle = QPainterPath()
    circle.addEllipse(QRectF(4, 4, 92, 92))
    p.fillPath(circle, QColor(meta["bg"]))

    p.save()
    p.setClipPath(circle)
    _draw_avatar_art(p, aid)
    p.restore()

    # Crisp outer circular rim
    rim_color = QColor("#198744") if highlight_ring else _OUTLINE
    rim_w = 4.6 if highlight_ring else 3.4
    p.setPen(_pen(rim_w, rim_color))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(4, 4, 92, 92))

    p.setOpacity(1.0)

    # Optional green online indicator dot at bottom-right
    if online_dot:
        p.setPen(QPen(QColor("#FFFFFF"), 3.2))
        p.setBrush(QColor("#2ECC71"))
        p.drawEllipse(QPointF(83, 83), 11.5, 11.5)

    # Optional red unread message counter badge at top-right
    if uc > 0:
        badge_txt = "9+" if uc > 9 else str(uc)
        badge_rect = QRectF(58, 1, 41, 34) if uc > 9 else QRectF(64, 1, 34, 34)
        p.setPen(QPen(QColor("#FFFFFF"), 3.0))
        p.setBrush(QColor("#E74C3C"))
        p.drawRoundedRect(badge_rect, 16, 16)
        f = QFont("Segoe UI")
        f.setPixelSize(20 if uc > 9 else 22)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_txt)

    p.end()

    out = pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    _PIXMAP_CACHE[key] = out
    return out


def render_avatar_icon(
    avatar_id: str,
    size: int = 32,
    online_dot: bool = False,
    highlight_ring: bool = False,
    unread_count: int = 0,
    dimmed: bool = False,
) -> QIcon:
    return QIcon(
        render_avatar_pixmap(
            avatar_id,
            size=size,
            online_dot=online_dot,
            highlight_ring=highlight_ring,
            unread_count=unread_count,
            dimmed=dimmed,
        )
    )
