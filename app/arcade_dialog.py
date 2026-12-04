import math
import random
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.avatars import render_avatar_pixmap
from app.cache_db import CacheDB
from app.config import AppConfig

GAME_NAMES: Dict[str, str] = {
    "tetris": "Тетрис",
    "snake": "Змейка",
    "arkanoid": "Арканоид",
}

_MONTH_NAMES_RU: Dict[int, str] = {
    1: "Январь",
    2: "Февраль",
    3: "Март",
    4: "Апрель",
    5: "Май",
    6: "Июнь",
    7: "Июль",
    8: "Август",
    9: "Сентябрь",
    10: "Октябрь",
    11: "Ноябрь",
    12: "Декабрь",
}

LEGACY_MIGRATION_SEASON = "2026-12"


def current_season_tag(now: Optional[datetime] = None) -> str:
    dt = now or datetime.now()
    return f"{dt.year:04d}-{dt.month:02d}"


def prev_season_tag(now: Optional[datetime] = None) -> str:
    dt = now or datetime.now()
    if dt.month == 1:
        return f"{dt.year - 1:04d}-12"
    return f"{dt.year:04d}-{dt.month - 1:02d}"


def season_game_key(base_game_id: str, season: Optional[str] = None) -> str:
    base = str(base_game_id or "").strip().lower().split(":", 1)[0]
    stag = str(season or "").strip() or current_season_tag()
    return f"{base}:{stag}"


def split_season_game_key(raw_key: str) -> Tuple[str, str]:
    s = str(raw_key or "").strip().lower()
    if ":" in s:
        base, stag = s.split(":", 1)
        return base.strip(), stag.strip()
    return s, ""


def format_season_label(season: str) -> str:
    s = str(season or "").strip()
    if len(s) == 7 and s[4] == "-":
        try:
            y = int(s[:4])
            m = int(s[5:7])
            m_name = _MONTH_NAMES_RU.get(m, "")
            if m_name:
                return f"{m_name} {y}"
        except ValueError:
            pass
    return s


def _fmt_score(val: int) -> str:
    return f"{max(0, int(val or 0)):,}".replace(",", " ")


def _classify_key(event) -> str:
    """Maps Arrows / Space / Enter / Esc / WASD / Russian ЦФЫВ / P-З / R-К identically on Win7 & Win11."""
    k = event.key()
    txt = str(event.text() or "").strip().lower()
    if k == Qt.Key.Key_Left or k == Qt.Key.Key_A or txt in ("a", "ф"):
        return "left"
    if k == Qt.Key.Key_Right or k == Qt.Key.Key_D or txt in ("d", "в"):
        return "right"
    if k == Qt.Key.Key_Up or k == Qt.Key.Key_W or txt in ("w", "ц"):
        return "up"
    if k == Qt.Key.Key_Down or k == Qt.Key.Key_S or txt in ("s", "ы"):
        return "down"
    if k == Qt.Key.Key_Space:
        return "space"
    if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
        return "enter"
    if k == Qt.Key.Key_Escape or k == Qt.Key.Key_P or txt in ("p", "з"):
        return "pause"
    if k == Qt.Key.Key_R or txt in ("r", "к"):
        return "restart"
    return ""


def make_arcade_gamepad_icon(size: int = 18, color_hex: str = "#145A32") -> QIcon:
    """Crisp vector gamepad icon for top header & tabs (Win7 & Win11 safe)."""
    S = max(32, int(size) * 2)
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(S / 100.0, S / 100.0)

    col = QColor(color_hex)
    p.setPen(QPen(col, 6.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(QColor("#EAF8EF"))
    p.drawRoundedRect(QRectF(10, 26, 80, 48), 22, 22)

    p.setPen(QPen(col, 6.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(30, 40), QPointF(30, 60))
    p.drawLine(QPointF(20, 50), QPointF(40, 50))

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#E74C3C"))
    p.drawEllipse(QPointF(68, 43), 5.2, 5.2)
    p.setBrush(QColor("#2ECC71"))
    p.drawEllipse(QPointF(76, 53), 5.2, 5.2)
    p.setBrush(QColor("#F39C12"))
    p.drawEllipse(QPointF(60, 53), 5.2, 5.2)

    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def _make_mini_game_icon(kind: str, size: int = 20) -> QIcon:
    S = max(36, int(size) * 2)
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(S / 100.0, S / 100.0)

    if kind == "tetris":
        cells = [(18, 56, "#E74C3C"), (40, 56, "#E74C3C"), (40, 34, "#F39C12"), (62, 56, "#3498DB"), (62, 34, "#3498DB")]
        p.setPen(QPen(QColor("#0B2F3A"), 3.5))
        for cx, cy, col in cells:
            p.setBrush(QColor(col))
            p.drawRoundedRect(QRectF(cx, cy, 22, 22), 4, 4)
    elif kind == "snake":
        p.setPen(QPen(QColor("#0B2F3A"), 3.0))
        segs = [(18, 66), (38, 66), (38, 46), (58, 46), (58, 26), (74, 26)]
        for idx, (cx, cy) in enumerate(segs):
            p.setBrush(QColor("#2ECC71" if idx < len(segs) - 1 else "#58D68D"))
            p.drawRoundedRect(QRectF(cx - 8, cy - 8, 18, 18), 5, 5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#E74C3C"))
        p.drawEllipse(QPointF(22, 32), 7.5, 7.5)
    else:  # arkanoid
        p.setPen(QPen(QColor("#0B2F3A"), 2.5))
        for i, col in enumerate(("#E74C3C", "#F39C12", "#3498DB")):
            p.setBrush(QColor(col))
            p.drawRoundedRect(QRectF(12 + i * 26, 20, 23, 14), 3, 3)
        p.setBrush(QColor("#2ECC71"))
        p.drawRoundedRect(QRectF(24, 72, 52, 13), 6, 6)
        p.setBrush(QColor("#F7DC6F"))
        p.drawEllipse(QPointF(54, 52), 7.5, 7.5)

    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


# ==================== GAME 1: CLASSIC TETRIS ====================
_TETRIS_SHAPES: Dict[str, List[List[Tuple[int, int]]]] = {
    "I": [
        [(0, 1), (1, 1), (2, 1), (3, 1)],
        [(2, 0), (2, 1), (2, 2), (2, 3)],
        [(0, 2), (1, 2), (2, 2), (3, 2)],
        [(1, 0), (1, 1), (1, 2), (1, 3)],
    ],
    "O": [
        [(1, 0), (2, 0), (1, 1), (2, 1)],
        [(1, 0), (2, 0), (1, 1), (2, 1)],
        [(1, 0), (2, 0), (1, 1), (2, 1)],
        [(1, 0), (2, 0), (1, 1), (2, 1)],
    ],
    "T": [
        [(1, 0), (0, 1), (1, 1), (2, 1)],
        [(1, 0), (1, 1), (2, 1), (1, 2)],
        [(0, 1), (1, 1), (2, 1), (1, 2)],
        [(1, 0), (0, 1), (1, 1), (1, 2)],
    ],
    "S": [
        [(1, 0), (2, 0), (0, 1), (1, 1)],
        [(1, 0), (1, 1), (2, 1), (2, 2)],
        [(1, 1), (2, 1), (0, 2), (1, 2)],
        [(0, 0), (0, 1), (1, 1), (1, 2)],
    ],
    "Z": [
        [(0, 0), (1, 0), (1, 1), (2, 1)],
        [(2, 0), (1, 1), (2, 1), (1, 2)],
        [(0, 1), (1, 1), (1, 2), (2, 2)],
        [(1, 0), (0, 1), (1, 1), (0, 2)],
    ],
    "J": [
        [(0, 0), (0, 1), (1, 1), (2, 1)],
        [(1, 0), (2, 0), (1, 1), (1, 2)],
        [(0, 1), (1, 1), (2, 1), (2, 2)],
        [(1, 0), (1, 1), (0, 2), (1, 2)],
    ],
    "L": [
        [(2, 0), (0, 1), (1, 1), (2, 1)],
        [(1, 0), (1, 1), (1, 2), (2, 2)],
        [(0, 1), (1, 1), (2, 1), (0, 2)],
        [(0, 0), (1, 0), (1, 1), (1, 2)],
    ],
}

_TETRIS_COLORS: Dict[str, str] = {
    "I": "#26C6DA",
    "O": "#FFD54F",
    "T": "#AB47BC",
    "S": "#66BB6A",
    "Z": "#EF5350",
    "J": "#42A5F5",
    "L": "#FFA726",
}


class _NextPiecePreview(QWidget):
    """Compact preview box displaying the upcoming Tetris piece."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(134, 72)
        self._shape_key: str = ""

    def set_shape(self, shape_key: str) -> None:
        self._shape_key = str(shape_key or "")
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#07222B"))
        p.setPen(QPen(QColor("#1E5D6B"), 1.5))
        p.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 6, 6)

        if self._shape_key in _TETRIS_SHAPES:
            cells = _TETRIS_SHAPES[self._shape_key][0]
            min_x = min(c[0] for c in cells)
            max_x = max(c[0] for c in cells)
            min_y = min(c[1] for c in cells)
            max_y = max(c[1] for c in cells)
            cell_sz = 18
            w_px = (max_x - min_x + 1) * cell_sz
            h_px = (max_y - min_y + 1) * cell_sz
            ox = (self.width() - w_px) / 2.0
            oy = (self.height() - h_px) / 2.0
            base_col = QColor(_TETRIS_COLORS[self._shape_key])
            for cx, cy in cells:
                rx = ox + (cx - min_x) * cell_sz
                ry = oy + (cy - min_y) * cell_sz
                _draw_bevel_block(p, rx, ry, cell_sz, base_col)
        p.end()


def _draw_bevel_block(p: QPainter, x: float, y: float, sz: float, col: QColor) -> None:
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(col)
    p.drawRoundedRect(QRectF(x + 1, y + 1, sz - 2, sz - 2), 3, 3)
    p.setBrush(col.lighter(132))
    p.drawRect(QRectF(x + 2, y + 2, sz - 4, 3))
    p.setBrush(col.darker(130))
    p.drawRect(QRectF(x + 2, y + sz - 4, sz - 4, 2.5))


class TetrisBoardWidget(QWidget):
    """
    Classic 10x20 Tetris with 7-bag randomizer, wall-kick rotation, landing ghost,
    and 100% keyboard-only control.
    """

    stats_changed = Signal(int, int, int, str)  # score, lines, level, next_shape
    game_over_score = Signal(int)

    COLS = 10
    ROWS = 20
    CELL = 23

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(self.COLS * self.CELL + 4, self.ROWS * self.CELL + 4)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._board: List[List[str]] = [["" for _ in range(self.COLS)] for _ in range(self.ROWS)]
        self._bag: List[str] = []
        self._cur_shape: str = ""
        self._cur_rot: int = 0
        self._cur_x: int = 3
        self._cur_y: int = 0
        self._next_shape: str = ""

        self._score: int = 0
        self._lines: int = 0
        self._level: int = 1
        self._started: bool = False
        self._paused: bool = False
        self._game_over: bool = False

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)

    def _refill_bag(self) -> str:
        if not self._bag:
            self._bag = list(_TETRIS_SHAPES.keys())
            random.shuffle(self._bag)
        return self._bag.pop()

    def _drop_interval_ms(self) -> int:
        return max(85, int(680 - (self._level - 1) * 52))

    def start_new_game(self) -> None:
        self._board = [["" for _ in range(self.COLS)] for _ in range(self.ROWS)]
        self._bag = []
        self._score = 0
        self._lines = 0
        self._level = 1
        self._started = True
        self._paused = False
        self._game_over = False
        self._next_shape = self._refill_bag()
        self._spawn_piece()
        self._timer.start(self._drop_interval_ms())
        self.setFocus()
        self.update()

    def pause_if_running(self) -> None:
        if self._started and not self._game_over and not self._paused:
            self._paused = True
            self._timer.stop()
            self.update()

    def toggle_pause(self) -> None:
        if not self._started or self._game_over:
            return
        self._paused = not self._paused
        if self._paused:
            self._timer.stop()
        else:
            self._timer.start(self._drop_interval_ms())
        self.update()

    def _cells_for(self, shape: str, rot: int, ox: int, oy: int) -> List[Tuple[int, int]]:
        return [(ox + dx, oy + dy) for dx, dy in _TETRIS_SHAPES[shape][rot % 4]]

    def _can_place(self, shape: str, rot: int, ox: int, oy: int) -> bool:
        for x, y in self._cells_for(shape, rot, ox, oy):
            if x < 0 or x >= self.COLS or y >= self.ROWS:
                return False
            if y >= 0 and self._board[y][x]:
                return False
        return True

    def _spawn_piece(self) -> None:
        self._cur_shape = self._next_shape or self._refill_bag()
        self._next_shape = self._refill_bag()
        self._cur_rot = 0
        self._cur_x = 3
        self._cur_y = 0
        if not self._can_place(self._cur_shape, self._cur_rot, self._cur_x, self._cur_y):
            self._game_over = True
            self._timer.stop()
            self.stats_changed.emit(self._score, self._lines, self._level, self._next_shape)
            if self._score > 0:
                self.game_over_score.emit(self._score)
            self.update()
            return
        self.stats_changed.emit(self._score, self._lines, self._level, self._next_shape)

    def _lock_piece(self) -> None:
        for x, y in self._cells_for(self._cur_shape, self._cur_rot, self._cur_x, self._cur_y):
            if 0 <= y < self.ROWS and 0 <= x < self.COLS:
                self._board[y][x] = self._cur_shape

        kept = [row for row in self._board if any(c == "" for c in row)]
        cleared = self.ROWS - len(kept)
        if cleared > 0:
            for _ in range(cleared):
                kept.insert(0, ["" for _ in range(self.COLS)])
            self._board = kept
            pts_table = {1: 100, 2: 300, 3: 500, 4: 800}
            self._score += pts_table.get(cleared, 800) * self._level
            self._lines += cleared
            new_lvl = 1 + (self._lines // 10)
            if new_lvl != self._level:
                self._level = new_lvl
                self._timer.setInterval(self._drop_interval_ms())

        self._spawn_piece()
        self.update()

    def _move(self, dx: int, dy: int) -> bool:
        if self._can_place(self._cur_shape, self._cur_rot, self._cur_x + dx, self._cur_y + dy):
            self._cur_x += dx
            self._cur_y += dy
            return True
        return False

    def _rotate(self) -> None:
        new_rot = (self._cur_rot + 1) % 4
        for kick_x in (0, -1, 1, -2, 2):
            if self._can_place(self._cur_shape, new_rot, self._cur_x + kick_x, self._cur_y):
                self._cur_rot = new_rot
                self._cur_x += kick_x
                return

    def _hard_drop(self) -> None:
        dist = 0
        while self._move(0, 1):
            dist += 1
        self._score += dist * 2
        self._lock_piece()

    def _ghost_y(self) -> int:
        gy = self._cur_y
        while self._can_place(self._cur_shape, self._cur_rot, self._cur_x, gy + 1):
            gy += 1
        return gy

    def _on_tick(self) -> None:
        if not self._started or self._paused or self._game_over:
            return
        if not self._move(0, 1):
            self._lock_piece()
        else:
            self.update()

    def handle_action(self, act: str) -> bool:
        if act in ("enter", "restart"):
            if not self._started or self._game_over or act == "restart":
                self.start_new_game()
                return True
        if not self._started:
            if act == "space":
                self.start_new_game()
                return True
            return False
        if act == "pause":
            self.toggle_pause()
            return True
        if self._paused or self._game_over:
            return False
        if act == "left":
            self._move(-1, 0)
            self.update()
            return True
        if act == "right":
            self._move(1, 0)
            self.update()
            return True
        if act == "up":
            self._rotate()
            self.update()
            return True
        if act == "down":
            if self._move(0, 1):
                self._score += 1
                self.stats_changed.emit(self._score, self._lines, self._level, self._next_shape)
            else:
                self._lock_piece()
            self.update()
            return True
        if act == "space":
            self._hard_drop()
            return True
        return False

    def keyPressEvent(self, event) -> None:
        act = _classify_key(event)
        if act and self.handle_action(act):
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cs = self.CELL
        ox, oy = 2, 2

        p.fillRect(self.rect(), QColor("#061E26"))

        p.setPen(QPen(QColor("#113845"), 1))
        for c in range(self.COLS + 1):
            p.drawLine(ox + c * cs, oy, ox + c * cs, oy + self.ROWS * cs)
        for r in range(self.ROWS + 1):
            p.drawLine(ox, oy + r * cs, ox + self.COLS * cs, oy + r * cs)

        for r in range(self.ROWS):
            for c in range(self.COLS):
                sk = self._board[r][c]
                if sk:
                    _draw_bevel_block(p, ox + c * cs, oy + r * cs, cs, QColor(_TETRIS_COLORS[sk]))

        if self._started and not self._game_over and self._cur_shape:
            gy = self._ghost_y()
            g_col = QColor(_TETRIS_COLORS[self._cur_shape])
            g_col.setAlpha(60)
            p.setPen(QPen(QColor(_TETRIS_COLORS[self._cur_shape]), 1.2))
            p.setBrush(g_col)
            for x, y in self._cells_for(self._cur_shape, self._cur_rot, self._cur_x, gy):
                if 0 <= y < self.ROWS:
                    p.drawRoundedRect(QRectF(ox + x * cs + 2, oy + y * cs + 2, cs - 4, cs - 4), 3, 3)

            base_col = QColor(_TETRIS_COLORS[self._cur_shape])
            for x, y in self._cells_for(self._cur_shape, self._cur_rot, self._cur_x, self._cur_y):
                if 0 <= y < self.ROWS:
                    _draw_bevel_block(p, ox + x * cs, oy + y * cs, cs, base_col)

        p.setPen(QPen(QColor("#247182"), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(1, 1, self.width() - 2, self.height() - 2)

        if not self._started:
            self._draw_overlay(p, "ТЕТРИС", "Нажмите Enter или Пробел")
        elif self._paused:
            self._draw_overlay(p, "ПАУЗА", "Нажмите Esc — продолжить")
        elif self._game_over:
            self._draw_overlay(p, "ИГРА ОКОНЧЕНА", f"Счёт: {_fmt_score(self._score)}\nEnter — играть снова")

        p.end()

    def _draw_overlay(self, p: QPainter, title: str, subtitle: str) -> None:
        p.fillRect(self.rect(), QColor(6, 25, 33, 195))
        box = QRectF(14, self.height() / 2.0 - 54, self.width() - 28, 108)
        p.setPen(QPen(QColor("#2ECC71"), 1.6))
        p.setBrush(QColor("#0D3440"))
        p.drawRoundedRect(box, 10, 10)

        f1 = QFont("Segoe UI", 13)
        f1.setBold(True)
        p.setFont(f1)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(QRectF(box.left(), box.top() + 14, box.width(), 32), Qt.AlignmentFlag.AlignCenter, title)

        f2 = QFont("Segoe UI", 9)
        p.setFont(f2)
        p.setPen(QColor("#A9DFBF"))
        p.drawText(QRectF(box.left() + 8, box.top() + 48, box.width() - 16, 48), Qt.AlignmentFlag.AlignCenter, subtitle)


# ==================== GAME 2: OFFICE SNAKE ====================
class SnakeBoardWidget(QWidget):
    """
    Classic 20x20 Snake with 2-step turn queue (prevents accidental self-collision on rapid key taps),
    normal food (+10) + timed golden bonus star (+50 every 5th pickup), keyboard-only controls.
    Compact 17px cell size gives the side stats/legend column generous breathing room!
    """

    stats_changed = Signal(int, int, int)  # score, length, speed_level
    game_over_score = Signal(int)

    GRID = 20
    CELL = 17

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(self.GRID * self.CELL + 4, self.GRID * self.CELL + 4)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._snake: List[Tuple[int, int]] = []
        self._dir: Tuple[int, int] = (1, 0)
        self._dir_queue: List[Tuple[int, int]] = []
        self._food: Tuple[int, int] = (14, 10)
        self._bonus_pos: Optional[Tuple[int, int]] = None
        self._bonus_ticks: int = 0
        self._eaten_count: int = 0

        self._score: int = 0
        self._speed_level: int = 1
        self._started: bool = False
        self._paused: bool = False
        self._game_over: bool = False

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)

    def _interval_ms(self) -> int:
        return max(68, int(155 - (self._speed_level - 1) * 9))

    def start_new_game(self) -> None:
        self._snake = [(8, 10), (7, 10), (6, 10), (5, 10)]
        self._dir = (1, 0)
        self._dir_queue = []
        self._eaten_count = 0
        self._score = 0
        self._speed_level = 1
        self._bonus_pos = None
        self._bonus_ticks = 0
        self._started = True
        self._paused = False
        self._game_over = False
        self._food = self._free_cell()
        self.stats_changed.emit(self._score, len(self._snake), self._speed_level)
        self._timer.start(self._interval_ms())
        self.setFocus()
        self.update()

    def pause_if_running(self) -> None:
        if self._started and not self._game_over and not self._paused:
            self._paused = True
            self._timer.stop()
            self.update()

    def toggle_pause(self) -> None:
        if not self._started or self._game_over:
            return
        self._paused = not self._paused
        if self._paused:
            self._timer.stop()
        else:
            self._timer.start(self._interval_ms())
        self.update()

    def _free_cell(self) -> Tuple[int, int]:
        occupied = set(self._snake)
        if self._bonus_pos is not None:
            occupied.add(self._bonus_pos)
        free = [(x, y) for x in range(self.GRID) for y in range(self.GRID) if (x, y) not in occupied]
        return random.choice(free) if free else (0, 0)

    def _queue_dir(self, nd: Tuple[int, int]) -> None:
        ref = self._dir_queue[-1] if self._dir_queue else self._dir
        if (nd[0] + ref[0] == 0 and nd[1] + ref[1] == 0) or nd == ref:
            return
        if len(self._dir_queue) < 2:
            self._dir_queue.append(nd)

    def _on_tick(self) -> None:
        if not self._started or self._paused or self._game_over:
            return
        if self._dir_queue:
            self._dir = self._dir_queue.pop(0)

        hx, hy = self._snake[0]
        nx, ny = hx + self._dir[0], hy + self._dir[1]

        body_check = self._snake[:-1]
        if nx < 0 or nx >= self.GRID or ny < 0 or ny >= self.GRID or (nx, ny) in body_check:
            self._game_over = True
            self._timer.stop()
            if self._score > 0:
                self.game_over_score.emit(self._score)
            self.update()
            return

        self._snake.insert(0, (nx, ny))
        ate = False
        if (nx, ny) == self._food:
            ate = True
            self._eaten_count += 1
            self._score += 10 * self._speed_level
            self._speed_level = 1 + (self._eaten_count // 5)
            self._timer.setInterval(self._interval_ms())
            self._food = self._free_cell()
            if self._eaten_count % 5 == 0 and self._bonus_pos is None:
                self._bonus_pos = self._free_cell()
                self._bonus_ticks = 38
        elif self._bonus_pos is not None and (nx, ny) == self._bonus_pos:
            ate = True
            self._score += 50 * self._speed_level
            self._bonus_pos = None
            self._bonus_ticks = 0

        if not ate:
            self._snake.pop()

        if self._bonus_pos is not None:
            self._bonus_ticks -= 1
            if self._bonus_ticks <= 0:
                self._bonus_pos = None

        self.stats_changed.emit(self._score, len(self._snake), self._speed_level)
        self.update()

    def handle_action(self, act: str) -> bool:
        if act in ("enter", "restart"):
            if not self._started or self._game_over or act == "restart":
                self.start_new_game()
                return True
        if not self._started:
            if act == "space":
                self.start_new_game()
                return True
            return False
        if act == "pause":
            self.toggle_pause()
            return True
        if self._paused or self._game_over:
            return False
        dir_map = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}
        if act in dir_map:
            self._queue_dir(dir_map[act])
            return True
        return False

    def keyPressEvent(self, event) -> None:
        act = _classify_key(event)
        if act and self.handle_action(act):
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cs = self.CELL
        ox, oy = 2, 2

        p.fillRect(self.rect(), QColor("#061E26"))

        for r in range(self.GRID):
            for c in range(self.GRID):
                if (r + c) % 2 == 1:
                    p.fillRect(ox + c * cs, oy + r * cs, cs, cs, QColor("#092731"))

        fx, fy = self._food
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#E74C3C"))
        p.drawEllipse(QRectF(ox + fx * cs + 2.5, oy + fy * cs + 2.5, cs - 5, cs - 5))
        p.setBrush(QColor("#F9E79F"))
        p.drawEllipse(QPointF(ox + fx * cs + 6, oy + fy * cs + 6), 2.0, 2.0)

        if self._bonus_pos is not None:
            bx, by = self._bonus_pos
            p.setBrush(QColor("#F4D03F"))
            p.setPen(QPen(QColor("#F39C12"), 1.5))
            p.drawRoundedRect(QRectF(ox + bx * cs + 2, oy + by * cs + 2, cs - 4, cs - 4), 5, 5)

        total_s = max(1, len(self._snake))
        for idx, (sx, sy) in enumerate(self._snake):
            if idx == 0:
                col = QColor("#2ECC71")
            else:
                ratio = idx / float(total_s)
                col = QColor(int(34 + 14 * (1 - ratio)), int(160 - 45 * ratio), int(92 - 20 * ratio))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            pad = 1 if idx == 0 else 1.5
            p.drawRoundedRect(QRectF(ox + sx * cs + pad, oy + sy * cs + pad, cs - pad * 2, cs - pad * 2), 4, 4)
            if idx == 0:
                p.setBrush(QColor("#061E26"))
                cx = ox + sx * cs + cs / 2.0
                cy = oy + sy * cs + cs / 2.0
                dx, dy = self._dir
                if dx != 0:
                    ex = cx + dx * 3.2
                    p.drawEllipse(QPointF(ex, cy - 3.2), 1.7, 1.7)
                    p.drawEllipse(QPointF(ex, cy + 3.2), 1.7, 1.7)
                else:
                    ey = cy + dy * 3.2
                    p.drawEllipse(QPointF(cx - 3.2, ey), 1.7, 1.7)
                    p.drawEllipse(QPointF(cx + 3.2, ey), 1.7, 1.7)

        p.setPen(QPen(QColor("#247182"), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(1, 1, self.width() - 2, self.height() - 2)

        if not self._started:
            self._draw_overlay(p, "ЗМЕЙКА", "Нажмите Enter или Пробел")
        elif self._paused:
            self._draw_overlay(p, "ПАУЗА", "Нажмите Esc — продолжить")
        elif self._game_over:
            self._draw_overlay(p, "ИГРА ОКОНЧЕНА", f"Счёт: {_fmt_score(self._score)}\nEnter — играть снова")

        p.end()

    def _draw_overlay(self, p: QPainter, title: str, subtitle: str) -> None:
        p.fillRect(self.rect(), QColor(6, 25, 33, 195))
        box = QRectF(20, self.height() / 2.0 - 52, self.width() - 40, 104)
        p.setPen(QPen(QColor("#2ECC71"), 1.6))
        p.setBrush(QColor("#0D3440"))
        p.drawRoundedRect(box, 10, 10)

        f1 = QFont("Segoe UI", 13)
        f1.setBold(True)
        p.setFont(f1)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(QRectF(box.left(), box.top() + 14, box.width(), 30), Qt.AlignmentFlag.AlignCenter, title)

        f2 = QFont("Segoe UI", 9)
        p.setFont(f2)
        p.setPen(QColor("#A9DFBF"))
        p.drawText(QRectF(box.left() + 8, box.top() + 46, box.width() - 16, 46), Qt.AlignmentFlag.AlignCenter, subtitle)


# ==================== GAME 3: CLASSIC ARKANOID WITH BONUSES & BOOSTS ====================
# 6 handcrafted levels (9 cols x up to 8 rows):
# '1'-'5' = colored normal bricks (1 HP), 'S' = silver (2 HP), 'G' = gold (3 HP), 'X' = steel wall (pierced by Fireball)
_ARKANOID_LEVELS: List[Tuple[str, List[str]]] = [
    (
        "Классика",
        [
            "111111111",
            "222222222",
            "333333333",
            "444444444",
            "555555555",
            ".........",
        ],
    ),
    (
        "Пирамида",
        [
            "....G....",
            "...1S1...",
            "..22S22..",
            ".333S333.",
            "444444444",
            "555555555",
        ],
    ),
    (
        "Крепость",
        [
            "S111G111S",
            "S22SSS22S",
            "S3333333S",
            "X4444444X",
            ".5555555.",
            "X..SSS..X",
        ],
    ),
    (
        "Шахматы",
        [
            "1.S.G.S.1",
            ".2.3.3.2.",
            "S.4.G.4.S",
            ".5.S.S.5.",
            "2.3.4.3.2",
            "555555555",
        ],
    ),
    (
        "Тоннель",
        [
            "GGGGGGGGG",
            "11X222X11",
            "33X444X33",
            "55X555X55",
            "SSX...XSS",
            "..22222..",
        ],
    ),
    (
        "Босс-щит",
        [
            "123GGG321",
            "S45SSS54S",
            "S.12G21.S",
            "XX34S43XX",
            "..55555..",
            "S..121..S",
        ],
    ),
]

_ARKANOID_BRICK_META: Dict[str, Tuple[int, int, str]] = {
    "1": (1, 90, "#EF5350"),   # red
    "2": (1, 80, "#FFA726"),   # orange
    "3": (1, 70, "#FFD54F"),   # amber/gold-yellow
    "4": (1, 60, "#66BB6A"),   # green
    "5": (1, 50, "#42A5F5"),   # blue
    "S": (2, 150, "#B0BEC5"),  # silver (2 HP)
    "G": (3, 250, "#F4D03F"),  # gold (3 HP)
    "X": (999, 300, "#546E7A"),  # indestructible steel (broken only by Fireball!)
}

# Bonus capsules: code -> (short_badge, label, color_hex, weight)
_ARKANOID_BONUSES: Dict[str, Tuple[str, str, str, int]] = {
    "E": ("E", "Шире", "#2ECC71", 18),
    "M": ("M", "×3 Мяч", "#3498DB", 16),
    "F": ("F", "Огонь", "#E67E22", 14),
    "L": ("L", "Лазер", "#E74C3C", 15),
    "S": ("S", "Медл.", "#1ABC9C", 13),
    "C": ("C", "Магнит", "#9B59B6", 12),
    "+1": ("+1", "+Жизнь", "#F1C40F", 6),
    "X": ("X", "Узкая", "#7F8C8D", 8),
}


def _pick_random_arkanoid_bonus() -> str:
    codes = list(_ARKANOID_BONUSES.keys())
    weights = [_ARKANOID_BONUSES[c][3] for c in codes]
    total = sum(weights)
    r = random.uniform(0, total)
    acc = 0.0
    for code, w in zip(codes, weights):
        acc += w
        if r <= acc:
            return code
    return "E"


class ArkanoidBoardWidget(QWidget):
    """
    Classic 60 FPS Arkanoid with pure keyboard controls (smooth hold-key paddle, Space to launch/shoot):
    - 6 cycling handcrafted levels with normal, silver (2 HP), gold (3 HP), and steel bricks
    - 8 classic bonuses/boosts: Expand (E), Multiball (M), Fireball (F), Laser (L), Slow (S), Catch (C), +1 Life, Shrink (X)
    """

    stats_changed = Signal(int, int, int, str)  # score, level, lives, active_boosts_summary
    game_over_score = Signal(int)

    BOARD_W = 368
    BOARD_H = 464
    PADDLE_BASE_W = 84.0
    PADDLE_H = 12.0
    PADDLE_Y = 432.0
    BALL_R = 6.0

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(self.BOARD_W, self.BOARD_H)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._started: bool = False
        self._paused: bool = False
        self._game_over: bool = False
        self._score: int = 0
        self._level: int = 1
        self._level_name: str = _ARKANOID_LEVELS[0][0]
        self._lives: int = 3

        self._held_left: bool = False
        self._held_right: bool = False
        self._paddle_w: float = self.PADDLE_BASE_W
        self._paddle_x: float = (self.BOARD_W - self._paddle_w) / 2.0

        self._bricks: List[Dict[str, Any]] = []
        self._balls: List[Dict[str, Any]] = []
        self._bonuses: List[Dict[str, Any]] = []
        self._lasers: List[Dict[str, Any]] = []
        self._boost_timers: Dict[str, float] = {}  # code -> remaining seconds
        self._laser_cd: float = 0.0
        self._banner_text: str = ""
        self._banner_ttl: float = 0.0
        self._last_boost_sig: str = ""

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._on_frame)

    def _base_ball_speed(self) -> float:
        return min(7.4, 4.35 + (self._level - 1) * 0.35)

    def _effective_ball_speed(self) -> float:
        spd = self._base_ball_speed()
        if self._boost_timers.get("S", 0.0) > 0.0:
            spd *= 0.70
        return max(3.0, spd)

    def _recompute_paddle_width(self) -> None:
        center = self._paddle_x + self._paddle_w / 2.0
        if self._boost_timers.get("E", 0.0) > 0.0:
            self._paddle_w = 124.0
        elif self._boost_timers.get("X", 0.0) > 0.0:
            self._paddle_w = 56.0
        else:
            self._paddle_w = self.PADDLE_BASE_W
        self._paddle_x = max(6.0, min(self.BOARD_W - self._paddle_w - 6.0, center - self._paddle_w / 2.0))

    def _load_level(self, level_num: int) -> None:
        self._level = max(1, int(level_num))
        idx = (self._level - 1) % len(_ARKANOID_LEVELS)
        self._level_name, grid = _ARKANOID_LEVELS[idx]
        self._bricks = []
        self._bonuses = []
        self._lasers = []
        self._boost_timers.clear()
        self._recompute_paddle_width()

        cols = 9
        margin_x = 12.0
        gap_x = 4.0
        gap_y = 4.0
        top_y = 44.0
        bw = (self.BOARD_W - margin_x * 2.0 - gap_x * (cols - 1)) / cols
        bh = 18.0

        for r_i, row_str in enumerate(grid):
            for c_i, ch in enumerate(row_str[:cols]):
                if ch not in _ARKANOID_BRICK_META:
                    continue
                hp, pts, col = _ARKANOID_BRICK_META[ch]
                self._bricks.append(
                    {
                        "x": margin_x + c_i * (bw + gap_x),
                        "y": top_y + r_i * (bh + gap_y),
                        "w": bw,
                        "h": bh,
                        "kind": ch,
                        "hp": hp,
                        "max_hp": hp,
                        "pts": pts,
                        "color": col,
                    }
                )
        self._spawn_stuck_ball()
        self._banner_text = f"Уровень {self._level}: {self._level_name}"
        self._banner_ttl = 1.6
        self._emit_stats(force=True)

    def _spawn_stuck_ball(self) -> None:
        self._paddle_x = (self.BOARD_W - self._paddle_w) / 2.0
        self._balls = [
            {
                "x": self._paddle_x + self._paddle_w / 2.0,
                "y": self.PADDLE_Y - self.BALL_R - 1.0,
                "vx": 0.0,
                "vy": 0.0,
                "stuck": True,
                "stick_offset": 0.0,
            }
        ]

    def _launch_stuck_balls(self) -> bool:
        launched = False
        spd = self._effective_ball_speed()
        for b in self._balls:
            if b.get("stuck"):
                off = float(b.get("stick_offset") or 0.0)
                norm = max(-0.85, min(0.85, off / max(1.0, self._paddle_w / 2.0)))
                if abs(norm) < 0.12:
                    norm = random.choice([-0.28, 0.28])
                ang = norm * math.radians(52.0)
                b["vx"] = spd * math.sin(ang)
                b["vy"] = -spd * math.cos(ang)
                b["stuck"] = False
                launched = True
        return launched

    def _fire_lasers(self) -> None:
        if self._boost_timers.get("L", 0.0) <= 0.0 or self._laser_cd > 0.0:
            return
        self._laser_cd = 0.24
        self._lasers.append({"x": self._paddle_x + 7.0, "y": self.PADDLE_Y - 10.0})
        self._lasers.append({"x": self._paddle_x + self._paddle_w - 7.0, "y": self.PADDLE_Y - 10.0})

    def start_new_game(self) -> None:
        self._score = 0
        self._lives = 3
        self._started = True
        self._paused = False
        self._game_over = False
        self._held_left = False
        self._held_right = False
        self._laser_cd = 0.0
        self._load_level(1)
        self._timer.start()
        self.setFocus()
        self.update()

    def pause_if_running(self) -> None:
        self._held_left = False
        self._held_right = False
        if self._started and not self._game_over and not self._paused:
            self._paused = True
            self._timer.stop()
            self.update()

    def toggle_pause(self) -> None:
        if not self._started or self._game_over:
            return
        self._held_left = False
        self._held_right = False
        self._paused = not self._paused
        if self._paused:
            self._timer.stop()
        else:
            self._timer.start()
        self.update()

    def _active_boosts_summary(self) -> str:
        parts = []
        for code in ("E", "F", "L", "S", "C", "X"):
            rem = self._boost_timers.get(code, 0.0)
            if rem > 0.1:
                parts.append(f"{_ARKANOID_BONUSES[code][1]} {int(math.ceil(rem))}с")
        return " · ".join(parts) if parts else "Нет активных"

    def _emit_stats(self, force: bool = False) -> None:
        sig = self._active_boosts_summary()
        if force or sig != self._last_boost_sig:
            self._last_boost_sig = sig
            self.stats_changed.emit(self._score, self._level, self._lives, sig)

    def _apply_bonus(self, code: str) -> None:
        self._score += 50
        if code == "E":
            self._boost_timers.pop("X", None)
            self._boost_timers["E"] = 14.0
            self._recompute_paddle_width()
            self._banner_text = "Платформа расширена!"
        elif code == "X":
            self._boost_timers.pop("E", None)
            self._boost_timers["X"] = 10.0
            self._recompute_paddle_width()
            self._banner_text = "Ой! Платформа сузилась"
        elif code == "F":
            self._boost_timers["F"] = 10.0
            self._banner_text = "Огненный мяч — насквозь!"
        elif code == "L":
            self._boost_timers["L"] = 12.0
            self._banner_text = "Лазеры! Жми Пробел"
        elif code == "S":
            self._boost_timers["S"] = 10.0
            self._normalize_ball_speeds()
            self._banner_text = "Замедление мяча"
        elif code == "C":
            self._boost_timers["C"] = 14.0
            self._banner_text = "Магнитная платформа!"
        elif code == "+1":
            self._lives = min(5, self._lives + 1)
            self._score += 150
            self._banner_text = "+1 Жизнь!"
        elif code == "M":
            self._spawn_multiball()
            self._banner_text = "Мультимяч ×3!"
        self._banner_ttl = 1.4
        self._emit_stats(force=True)

    def _normalize_ball_speeds(self) -> None:
        spd = self._effective_ball_speed()
        for b in self._balls:
            if b.get("stuck"):
                continue
            cur = math.hypot(b["vx"], b["vy"])
            if cur > 0.01:
                b["vx"] = b["vx"] / cur * spd
                b["vy"] = b["vy"] / cur * spd

    def _spawn_multiball(self) -> None:
        if not self._balls:
            self._spawn_stuck_ball()
            self._launch_stuck_balls()
            return
        self._launch_stuck_balls()
        src = dict(self._balls[0])
        spd = self._effective_ball_speed()
        base_ang = math.atan2(src["vx"], -src["vy"])
        for delta in (-0.36, 0.36):
            if len(self._balls) >= 6:
                break
            ang = max(-1.15, min(1.15, base_ang + delta))
            self._balls.append(
                {
                    "x": src["x"],
                    "y": src["y"],
                    "vx": spd * math.sin(ang),
                    "vy": -abs(spd * math.cos(ang)),
                    "stuck": False,
                    "stick_offset": 0.0,
                }
            )

    def _damage_brick(self, br: Dict[str, Any], from_fireball: bool = False) -> bool:
        """Applies hit to a brick. Returns True if brick was destroyed."""
        if br["kind"] == "X" and not from_fireball:
            return False
        if from_fireball:
            br["hp"] = 0
        else:
            br["hp"] -= 1
        if br["hp"] <= 0:
            self._score += int(br["pts"])
            if random.random() < 0.24:
                self._bonuses.append(
                    {
                        "x": br["x"] + br["w"] / 2.0,
                        "y": br["y"] + br["h"] / 2.0,
                        "code": _pick_random_arkanoid_bonus(),
                    }
                )
            return True
        return False

    def _on_frame(self) -> None:
        if not self._started or self._paused or self._game_over:
            return
        dt = 0.016

        # Decay active boost timers
        timers_changed = False
        for code in list(self._boost_timers.keys()):
            self._boost_timers[code] -= dt
            if self._boost_timers[code] <= 0.0:
                del self._boost_timers[code]
                timers_changed = True
                if code in ("E", "X"):
                    self._recompute_paddle_width()
                elif code == "S":
                    self._normalize_ball_speeds()
                elif code == "C":
                    self._launch_stuck_balls()

        if self._laser_cd > 0.0:
            self._laser_cd = max(0.0, self._laser_cd - dt)
        if self._banner_ttl > 0.0:
            self._banner_ttl = max(0.0, self._banner_ttl - dt)

        # Smooth keyboard paddle movement
        pad_speed = 6.6
        if self._held_left and not self._held_right:
            self._paddle_x = max(6.0, self._paddle_x - pad_speed)
        elif self._held_right and not self._held_left:
            self._paddle_x = min(self.BOARD_W - self._paddle_w - 6.0, self._paddle_x + pad_speed)

        # Update stuck balls to follow paddle
        for b in self._balls:
            if b.get("stuck"):
                b["x"] = self._paddle_x + self._paddle_w / 2.0 + float(b.get("stick_offset") or 0.0)
                b["x"] = max(self._paddle_x + self.BALL_R, min(self._paddle_x + self._paddle_w - self.BALL_R, b["x"]))
                b["y"] = self.PADDLE_Y - self.BALL_R - 1.0

        # Move lasers & check brick hits
        score_before = self._score
        alive_lasers = []
        for lz in self._lasers:
            lz["y"] -= 9.5
            if lz["y"] < 4.0:
                continue
            hit_any = False
            for br in list(self._bricks):
                if br["x"] <= lz["x"] <= br["x"] + br["w"] and br["y"] <= lz["y"] <= br["y"] + br["h"]:
                    if self._damage_brick(br, from_fireball=False):
                        self._bricks.remove(br)
                    hit_any = True
                    break
            if not hit_any:
                alive_lasers.append(lz)
        self._lasers = alive_lasers

        # Sub-stepped ball physics (prevents tunneling through bricks/paddle)
        is_fire = self._boost_timers.get("F", 0.0) > 0.0
        is_catch = self._boost_timers.get("C", 0.0) > 0.0
        spd = self._effective_ball_speed()
        r = self.BALL_R
        alive_balls = []
        for b in self._balls:
            if b.get("stuck"):
                alive_balls.append(b)
                continue
            lost = False
            for _sub in range(2):
                b["x"] += b["vx"] * 0.5
                b["y"] += b["vy"] * 0.5

                # Side & top wall bounces
                if b["x"] - r <= 4.0:
                    b["x"] = 4.0 + r
                    b["vx"] = abs(b["vx"])
                elif b["x"] + r >= self.BOARD_W - 4.0:
                    b["x"] = self.BOARD_W - 4.0 - r
                    b["vx"] = -abs(b["vx"])
                if b["y"] - r <= 4.0:
                    b["y"] = 4.0 + r
                    b["vy"] = abs(b["vy"])

                # Bottom edge -> ball lost
                if b["y"] - r > self.BOARD_H:
                    lost = True
                    break

                # Paddle bounce
                if (
                    b["vy"] > 0.0
                    and (self.PADDLE_Y - r) <= b["y"] <= (self.PADDLE_Y + self.PADDLE_H)
                    and (self._paddle_x - r) <= b["x"] <= (self._paddle_x + self._paddle_w + r)
                ):
                    rel = (b["x"] - (self._paddle_x + self._paddle_w / 2.0)) / max(1.0, self._paddle_w / 2.0)
                    rel = max(-0.92, min(0.92, rel))
                    if is_catch:
                        b["stuck"] = True
                        b["stick_offset"] = rel * (self._paddle_w / 2.0)
                        b["vx"] = 0.0
                        b["vy"] = 0.0
                        b["y"] = self.PADDLE_Y - r - 1.0
                        break
                    ang = rel * math.radians(60.0)
                    b["vx"] = spd * math.sin(ang)
                    b["vy"] = -max(spd * 0.32, spd * math.cos(ang))
                    b["y"] = self.PADDLE_Y - r - 0.5

                # Brick collisions
                for br in list(self._bricks):
                    closest_x = max(br["x"], min(b["x"], br["x"] + br["w"]))
                    closest_y = max(br["y"], min(b["y"], br["y"] + br["h"]))
                    dx = b["x"] - closest_x
                    dy = b["y"] - closest_y
                    if (dx * dx + dy * dy) <= (r * r):
                        destroyed = self._damage_brick(br, from_fireball=is_fire)
                        if destroyed:
                            self._bricks.remove(br)
                        if not is_fire:
                            if abs(dx) > abs(dy):
                                b["vx"] = -b["vx"]
                            else:
                                b["vy"] = -b["vy"]
                            # Guard against flat horizontal traps
                            if abs(b["vy"]) < spd * 0.24:
                                b["vy"] = (1.0 if b["vy"] >= 0 else -1.0) * spd * 0.28
                                cur_m = math.hypot(b["vx"], b["vy"])
                                if cur_m > 0.01:
                                    b["vx"] = b["vx"] / cur_m * spd
                                    b["vy"] = b["vy"] / cur_m * spd
                            break
            if not lost:
                alive_balls.append(b)
        self._balls = alive_balls

        # Falling bonus capsules
        alive_bonuses = []
        for bn in self._bonuses:
            bn["y"] += 2.35
            if bn["y"] > self.BOARD_H + 14:
                continue
            if (
                (self.PADDLE_Y - 10) <= bn["y"] <= (self.PADDLE_Y + self.PADDLE_H + 8)
                and (self._paddle_x - 14) <= bn["x"] <= (self._paddle_x + self._paddle_w + 14)
            ):
                self._apply_bonus(bn["code"])
                continue
            alive_bonuses.append(bn)
        self._bonuses = alive_bonuses

        # Check all balls lost
        if not self._balls:
            self._lives -= 1
            self._bonuses.clear()
            self._lasers.clear()
            self._boost_timers.clear()
            self._recompute_paddle_width()
            if self._lives <= 0:
                self._game_over = True
                self._timer.stop()
                self._emit_stats(force=True)
                if self._score > 0:
                    self.game_over_score.emit(self._score)
                self.update()
                return
            self._spawn_stuck_ball()
            self._emit_stats(force=True)

        # Check level clear (all non-steel bricks destroyed!)
        destructible_left = any(br["kind"] != "X" for br in self._bricks)
        if not destructible_left:
            self._score += 300 * self._level
            self._load_level(self._level + 1)

        if timers_changed or self._score != score_before:
            self._emit_stats(force=(self._score != score_before))
        elif self._boost_timers:
            self._emit_stats(force=False)

        self.update()

    def handle_action(self, act: str) -> bool:
        if act in ("enter", "restart"):
            if not self._started or self._game_over or act == "restart":
                self.start_new_game()
                return True
        if not self._started:
            if act == "space":
                self.start_new_game()
                return True
            return False
        if act == "pause":
            self.toggle_pause()
            return True
        if self._paused or self._game_over:
            return False
        if act == "left":
            self._held_left = True
            return True
        if act == "right":
            self._held_right = True
            return True
        if act == "space":
            if not self._launch_stuck_balls():
                self._fire_lasers()
            return True
        return False

    def handle_key_release(self, act: str) -> bool:
        if act == "left":
            self._held_left = False
            return True
        if act == "right":
            self._held_right = False
            return True
        return False

    def keyPressEvent(self, event) -> None:
        act = _classify_key(event)
        if act and self.handle_action(act):
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:
        if not event.isAutoRepeat():
            act = _classify_key(event)
            if act and self.handle_key_release(act):
                event.accept()
                return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event) -> None:
        self._held_left = False
        self._held_right = False
        super().focusOutEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Deep space-teal background + subtle grid
        p.fillRect(self.rect(), QColor("#061E26"))
        p.setPen(QPen(QColor("#0C2F3B"), 1))
        for gx in range(24, self.BOARD_W, 24):
            p.drawLine(gx, 4, gx, self.BOARD_H - 4)
        for gy in range(24, self.BOARD_H, 24):
            p.drawLine(4, gy, self.BOARD_W - 4, gy)

        # Bricks
        for br in self._bricks:
            rx, ry, rw, rh = br["x"], br["y"], br["w"], br["h"]
            col = QColor(br["color"])
            p.setPen(QPen(col.darker(145), 1.2))
            p.setBrush(col)
            p.drawRoundedRect(QRectF(rx, ry, rw, rh), 3.5, 3.5)
            # Top glossy highlight
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col.lighter(132))
            p.drawRect(QRectF(rx + 2, ry + 1.5, rw - 4, 3.0))
            # Rivets on steel blocks
            if br["kind"] == "X":
                p.setBrush(QColor("#CFD8DC"))
                p.drawEllipse(QPointF(rx + 5, ry + rh / 2.0), 1.8, 1.8)
                p.drawEllipse(QPointF(rx + rw - 5, ry + rh / 2.0), 1.8, 1.8)
            # Damage cracks on multi-HP silver/gold bricks
            elif br["max_hp"] > 1 and br["hp"] < br["max_hp"]:
                p.setPen(QPen(QColor("#1C2833"), 1.4))
                p.drawLine(QPointF(rx + rw * 0.35, ry + 2), QPointF(rx + rw * 0.50, ry + rh * 0.55))
                p.drawLine(QPointF(rx + rw * 0.50, ry + rh * 0.55), QPointF(rx + rw * 0.42, ry + rh - 2))
                if br["max_hp"] >= 3 and br["hp"] == 1:
                    p.drawLine(QPointF(rx + rw * 0.72, ry + 2), QPointF(rx + rw * 0.62, ry + rh - 2))

        # Falling bonus capsules
        f_cap = QFont("Segoe UI", 8)
        f_cap.setBold(True)
        p.setFont(f_cap)
        for bn in self._bonuses:
            badge, _lbl, c_hex, _w = _ARKANOID_BONUSES[bn["code"]]
            crect = QRectF(bn["x"] - 14, bn["y"] - 8, 28, 16)
            p.setPen(QPen(QColor("#FFFFFF"), 1.3))
            p.setBrush(QColor(c_hex))
            p.drawRoundedRect(crect, 7.5, 7.5)
            p.setPen(QColor("#061E26") if bn["code"] == "+1" else QColor("#FFFFFF"))
            p.drawText(crect, Qt.AlignmentFlag.AlignCenter, badge)

        # Laser beams
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#FF5252"))
        for lz in self._lasers:
            p.drawRoundedRect(QRectF(lz["x"] - 2, lz["y"] - 9, 4, 12), 2, 2)

        # Paddle
        has_laser = self._boost_timers.get("L", 0.0) > 0.0
        has_catch = self._boost_timers.get("C", 0.0) > 0.0
        pad_col = QColor("#E74C3C") if has_laser else (QColor("#9B59B6") if has_catch else QColor("#2ECC71"))
        pad_rect = QRectF(self._paddle_x, self.PADDLE_Y, self._paddle_w, self.PADDLE_H)
        p.setPen(QPen(QColor("#FFFFFF"), 1.3))
        p.setBrush(pad_col)
        p.drawRoundedRect(pad_rect, 6, 6)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(pad_col.lighter(135))
        p.drawRoundedRect(QRectF(self._paddle_x + 4, self.PADDLE_Y + 2, self._paddle_w - 8, 3.5), 2, 2)
        if has_laser:
            p.setBrush(QColor("#F7DC6F"))
            p.drawRect(QRectF(self._paddle_x + 5, self.PADDLE_Y - 5, 4, 5))
            p.drawRect(QRectF(self._paddle_x + self._paddle_w - 9, self.PADDLE_Y - 5, 4, 5))

        # Balls
        is_fire = self._boost_timers.get("F", 0.0) > 0.0
        for b in self._balls:
            bx, by = b["x"], b["y"]
            if is_fire:
                p.setPen(QPen(QColor("#FF5722"), 2.0))
                p.setBrush(QColor("#FFD54F"))
            else:
                p.setPen(QPen(QColor("#FFFFFF"), 1.2))
                p.setBrush(QColor("#F7DC6F"))
            p.drawEllipse(QPointF(bx, by), self.BALL_R, self.BALL_R)

        # Transient level / boost banner near top
        if self._started and not self._paused and not self._game_over and self._banner_ttl > 0.0 and self._banner_text:
            f_ban = QFont("Segoe UI", 9)
            f_ban.setBold(True)
            p.setFont(f_ban)
            brect = QRectF(42, 10, self.BOARD_W - 84, 24)
            p.setPen(QPen(QColor("#2ECC71"), 1.2))
            p.setBrush(QColor(11, 47, 58, 220))
            p.drawRoundedRect(brect, 7, 7)
            p.setPen(QColor("#F7DC6F"))
            p.drawText(brect, Qt.AlignmentFlag.AlignCenter, self._banner_text)

        # Outer frame border
        p.setPen(QPen(QColor("#247182"), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(1, 1, self.width() - 2, self.height() - 2)

        if not self._started:
            self._draw_overlay(p, "АРКАНОИД", "Enter или Пробел — старт\n← / → — платформа · Пробел — пуск")
        elif self._paused:
            self._draw_overlay(p, "ПАУЗА", "Нажмите Esc — продолжить")
        elif self._game_over:
            self._draw_overlay(p, "ИГРА ОКОНЧЕНА", f"Счёт: {_fmt_score(self._score)}\nEnter — играть снова")

        p.end()

    def _draw_overlay(self, p: QPainter, title: str, subtitle: str) -> None:
        p.fillRect(self.rect(), QColor(6, 25, 33, 195))
        box = QRectF(24, self.height() / 2.0 - 56, self.width() - 48, 112)
        p.setPen(QPen(QColor("#2ECC71"), 1.6))
        p.setBrush(QColor("#0D3440"))
        p.drawRoundedRect(box, 10, 10)

        f1 = QFont("Segoe UI", 13)
        f1.setBold(True)
        p.setFont(f1)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(QRectF(box.left(), box.top() + 14, box.width(), 30), Qt.AlignmentFlag.AlignCenter, title)

        f2 = QFont("Segoe UI", 8.8)
        p.setFont(f2)
        p.setPen(QColor("#A9DFBF"))
        p.drawText(QRectF(box.left() + 8, box.top() + 48, box.width() - 16, 54), Qt.AlignmentFlag.AlignCenter, subtitle)


# ==================== MAIN X-ARCADE WINDOW ====================
class ArcadeDialog(QDialog):
    """
    Office retro mini-games center (X-Arcade):
    - Classic Tetris, Office Snake, and Classic Arkanoid with 6 levels & 8 bonuses/boosts
    - Monthly Leaderboard auto-resetting on the 1st of each month (YYYY-MM seasons) + Last Month Champion badge
    - Keyboard-only controls for all 3 games; live sync via LAN & Google _Рекорды
    """

    score_achieved = Signal(str, int)  # seasonal game_id (e.g. 'tetris:2026-12'), score

    def __init__(
        self,
        config: AppConfig,
        cache_db: CacheDB,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.config = config
        self.cache_db = cache_db
        self._active_game: str = "tetris"
        self._active_season: str = current_season_tag()
        self._game_btns: Dict[str, QPushButton] = {}

        self.setWindowTitle("X-Arcade — Мини-игры и рекорды офиса")
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setFixedSize(884, 566)
        self.setObjectName("ArcadeRootDialog")
        self.setStyleSheet(
            """
            QDialog#ArcadeRootDialog {
                background-color: #0B2F3A;
                color: #EAF6F6;
            }
            QFrame#ArcadePanel {
                background-color: #0E3946;
                border: 1.5px solid #1E5D6B;
                border-radius: 10px;
            }
            QFrame#ArcadeStatBox {
                background-color: #07222B;
                border: 1px solid #1E5D6B;
                border-radius: 7px;
            }
            QScrollArea#ArcadeLbScroll {
                background-color: #07222B;
                border: 1px solid #1E5D6B;
                border-radius: 8px;
            }
            """
        )

        self._build_ui()
        self._select_game("tetris")

        # Check once per minute in case window stays open across midnight on the 1st of a new month
        self._season_watch = QTimer(self)
        self._season_watch.setInterval(60_000)
        self._season_watch.timeout.connect(self._check_season_rollover)
        self._season_watch.start()

    def _check_season_rollover(self) -> None:
        now_tag = current_season_tag()
        if now_tag != self._active_season:
            self._active_season = now_tag
            self.refresh_leaderboard()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # ---- Top Game Switcher Bar ----
        nav = QHBoxLayout()
        nav.setSpacing(10)
        for gid, label in (("tetris", "ТЕТРИС"), ("snake", "ЗМЕЙКА"), ("arkanoid", "АРКАНОИД")):
            btn = QPushButton(f"  {label}")
            btn.setIcon(_make_mini_game_icon(gid, size=20))
            btn.setIconSize(QSize(20, 20))
            btn.setCheckable(True)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setFixedHeight(38)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, g=gid: self._select_game(g))
            self._game_btns[gid] = btn
            nav.addWidget(btn, 1)
        root.addLayout(nav)

        # ---- Main Split: Left (Active Game) + Right (Monthly Office Leaderboard) ----
        body = QHBoxLayout()
        body.setSpacing(12)

        self.game_stack = QStackedWidget()
        self.game_stack.addWidget(self._build_tetris_page())
        self.game_stack.addWidget(self._build_snake_page())
        self.game_stack.addWidget(self._build_arkanoid_page())
        body.addWidget(self.game_stack, 1)

        # Right column: Shared Monthly Office Leaderboard
        lb_panel = QFrame()
        lb_panel.setObjectName("ArcadePanel")
        lb_panel.setFixedWidth(284)
        lb_lay = QVBoxLayout(lb_panel)
        lb_lay.setContentsMargins(12, 10, 12, 10)
        lb_lay.setSpacing(5)

        lb_title = QLabel("ТАБЛИЦА РЕКОРДОВ")
        lb_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lb_title.setStyleSheet(
            "QLabel { color: #FFFFFF; font-size: 11.2pt; font-weight: 800; letter-spacing: 0.5px; background: transparent; border: none; }"
        )
        self.lb_sub_lbl = QLabel("")
        self.lb_sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lb_sub_lbl.setStyleSheet(
            "QLabel { color: #8DD4CE; font-size: 8.6pt; font-weight: 700; background: transparent; border: none; }"
        )
        lb_reset_hint = QLabel("Обнуляется 1-го числа каждого месяца")
        lb_reset_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lb_reset_hint.setStyleSheet(
            "QLabel { color: #6EA3A8; font-size: 7.5pt; background: transparent; border: none; }"
        )
        lb_lay.addWidget(lb_title)
        lb_lay.addWidget(self.lb_sub_lbl)
        lb_lay.addWidget(lb_reset_hint)

        self.lb_scroll = QScrollArea()
        self.lb_scroll.setObjectName("ArcadeLbScroll")
        self.lb_scroll.setWidgetResizable(True)
        self.lb_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.lb_scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.lb_host = QWidget()
        self.lb_host.setObjectName("ArcadeLbHost")
        self.lb_host.setStyleSheet("QWidget#ArcadeLbHost { background-color: #07222B; }")
        self.lb_rows_lay = QVBoxLayout(self.lb_host)
        self.lb_rows_lay.setContentsMargins(6, 6, 6, 6)
        self.lb_rows_lay.setSpacing(5)
        self.lb_rows_lay.addStretch(1)
        self.lb_scroll.setWidget(self.lb_host)
        lb_lay.addWidget(self.lb_scroll, 1)

        # Previous month champion box (auto-shown once a previous season has a winner)
        self.prev_champ_frame = QFrame()
        self.prev_champ_frame.setObjectName("ArcadePrevChamp")
        self.prev_champ_frame.setVisible(False)
        self.prev_champ_frame.setStyleSheet(
            "QFrame#ArcadePrevChamp { background: #103A46; border: 1px solid #F4D03F; border-radius: 7px; }"
        )
        pc_lay = QHBoxLayout(self.prev_champ_frame)
        pc_lay.setContentsMargins(7, 4, 8, 4)
        pc_lay.setSpacing(6)
        self.prev_champ_av = QLabel()
        self.prev_champ_av.setFixedSize(26, 26)
        self.prev_champ_av.setStyleSheet("QLabel { background: transparent; border: none; }")
        self.prev_champ_lbl = QLabel("")
        self.prev_champ_lbl.setWordWrap(True)
        self.prev_champ_lbl.setStyleSheet(
            "QLabel { color: #F9E79F; font-size: 7.8pt; font-weight: 600; background: transparent; border: none; }"
        )
        pc_lay.addWidget(self.prev_champ_av)
        pc_lay.addWidget(self.prev_champ_lbl, 1)
        lb_lay.addWidget(self.prev_champ_frame)

        self.my_best_lbl = QLabel("Твой рекорд месяца: 0")
        self.my_best_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.my_best_lbl.setStyleSheet(
            "QLabel { background: #07222B; color: #F7DC6F; border: 1px solid #1E5D6B; "
            "border-radius: 6px; padding: 5px 8px; font-size: 8.8pt; font-weight: 700; }"
        )
        lb_lay.addWidget(self.my_best_lbl)

        body.addWidget(lb_panel)
        root.addLayout(body, 1)

    @staticmethod
    def _make_stat_box(title: str, init_val: str = "0") -> Tuple[QFrame, QLabel]:
        box = QFrame()
        box.setObjectName("ArcadeStatBox")
        l = QVBoxLayout(box)
        l.setContentsMargins(8, 5, 8, 5)
        l.setSpacing(1)
        t = QLabel(title)
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        t.setStyleSheet("QLabel { color: #8DD4CE; font-size: 7.8pt; font-weight: 700; background: transparent; border: none; }")
        v = QLabel(init_val)
        v.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.setStyleSheet(
            "QLabel { color: #F7DC6F; font-family: Consolas, monospace; font-size: 12.5pt; font-weight: 800; background: transparent; border: none; }"
        )
        l.addWidget(t)
        l.addWidget(v)
        return box, v

    @staticmethod
    def _make_keys_legend(lines: List[Tuple[str, str]]) -> QFrame:
        box = QFrame()
        box.setObjectName("ArcadeStatBox")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(4)
        hdr = QLabel("УПРАВЛЕНИЕ")
        hdr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hdr.setStyleSheet("QLabel { color: #8DD4CE; font-size: 7.6pt; font-weight: 700; background: transparent; border: none; }")
        lay.addWidget(hdr)
        for k_txt, desc in lines:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(5)
            kb = QLabel(k_txt)
            kb.setStyleSheet(
                "QLabel { background: #144A58; color: #FFFFFF; border: 1px solid #2A7D8F; "
                "border-radius: 4px; padding: 1px 5px; font-size: 7.6pt; font-weight: 700; }"
            )
            dl = QLabel(desc)
            dl.setStyleSheet("QLabel { color: #CFEAEA; font-size: 7.8pt; background: transparent; border: none; }")
            row.addWidget(kb)
            row.addWidget(dl, 1)
            lay.addLayout(row)
        return box

    def _build_tetris_page(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("ArcadePanel")
        lay = QHBoxLayout(panel)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(14)

        self.tetris_board = TetrisBoardWidget()
        self.tetris_board.stats_changed.connect(self._on_tetris_stats)
        self.tetris_board.game_over_score.connect(lambda sc: self._report_score("tetris", sc))
        lay.addWidget(self.tetris_board, 0, Qt.AlignmentFlag.AlignVCenter)

        side = QVBoxLayout()
        side.setSpacing(8)
        nxt_lbl = QLabel("СЛЕДУЮЩАЯ")
        nxt_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        nxt_lbl.setStyleSheet("QLabel { color: #8DD4CE; font-size: 8.2pt; font-weight: 700; background: transparent; border: none; }")
        self.tetris_next = _NextPiecePreview()
        side.addWidget(nxt_lbl)
        side.addWidget(self.tetris_next, 0, Qt.AlignmentFlag.AlignHCenter)

        b_sc, self.tetris_score_lbl = self._make_stat_box("СЧЁТ", "0")
        b_ln, self.tetris_lines_lbl = self._make_stat_box("ЛИНИИ", "0")
        b_lv, self.tetris_level_lbl = self._make_stat_box("УРОВЕНЬ", "1")
        side.addWidget(b_sc)
        side.addWidget(b_ln)
        side.addWidget(b_lv)
        side.addWidget(
            self._make_keys_legend(
                [
                    ("← / →", "движение"),
                    ("↑", "поворот"),
                    ("↓", "ускорение"),
                    ("Пробел", "сброс вниз"),
                    ("Esc", "пауза"),
                    ("Enter", "старт / заново"),
                ]
            )
        )
        side.addStretch(1)
        lay.addLayout(side, 1)
        return panel

    def _build_snake_page(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("ArcadePanel")
        lay = QHBoxLayout(panel)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(12)

        self.snake_board = SnakeBoardWidget()
        self.snake_board.stats_changed.connect(self._on_snake_stats)
        self.snake_board.game_over_score.connect(lambda sc: self._report_score("snake", sc))
        lay.addWidget(self.snake_board, 0, Qt.AlignmentFlag.AlignVCenter)

        side = QVBoxLayout()
        side.setSpacing(8)
        b_sc, self.snake_score_lbl = self._make_stat_box("СЧЁТ", "0")
        b_ln, self.snake_len_lbl = self._make_stat_box("ДЛИНА", "4")
        b_sp, self.snake_speed_lbl = self._make_stat_box("СКОРОСТЬ", "1")
        side.addWidget(b_sc)
        side.addWidget(b_ln)
        side.addWidget(b_sp)
        side.addWidget(
            self._make_keys_legend(
                [
                    ("← ↑ ↓ →", "поворот"),
                    ("W A S D", "альтернатива"),
                    ("Esc", "пауза"),
                    ("Enter", "старт / заново"),
                ]
            )
        )
        bonus_note = QLabel("Золотой квадрат даёт +50×уровень — успей съесть!")
        bonus_note.setWordWrap(True)
        bonus_note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bonus_note.setStyleSheet(
            "QLabel { color: #F7DC6F; font-size: 8pt; background: transparent; border: none; padding: 4px 2px; }"
        )
        side.addWidget(bonus_note)
        side.addStretch(1)
        lay.addLayout(side, 1)
        return panel

    def _build_arkanoid_page(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("ArcadePanel")
        lay = QHBoxLayout(panel)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        self.arkanoid_board = ArkanoidBoardWidget()
        self.arkanoid_board.stats_changed.connect(self._on_arkanoid_stats)
        self.arkanoid_board.game_over_score.connect(lambda sc: self._report_score("arkanoid", sc))
        lay.addWidget(self.arkanoid_board, 0, Qt.AlignmentFlag.AlignVCenter)

        side = QVBoxLayout()
        side.setSpacing(6)
        b_sc, self.ark_score_lbl = self._make_stat_box("СЧЁТ", "0")
        b_lv, self.ark_level_lbl = self._make_stat_box("УРОВЕНЬ", "1")
        b_lf, self.ark_lives_lbl = self._make_stat_box("ЖИЗНИ", "♥♥♥")
        side.addWidget(b_sc)
        side.addWidget(b_lv)
        side.addWidget(b_lf)

        # Active boosts indicator
        boost_box = QFrame()
        boost_box.setObjectName("ArcadeStatBox")
        bl = QVBoxLayout(boost_box)
        bl.setContentsMargins(6, 5, 6, 5)
        bl.setSpacing(2)
        bt = QLabel("БУСТЫ")
        bt.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bt.setStyleSheet("QLabel { color: #8DD4CE; font-size: 7.4pt; font-weight: 700; background: transparent; border: none; }")
        self.ark_boost_lbl = QLabel("Нет активных")
        self.ark_boost_lbl.setWordWrap(True)
        self.ark_boost_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.ark_boost_lbl.setStyleSheet(
            "QLabel { color: #58D68D; font-size: 7.8pt; font-weight: 700; background: transparent; border: none; }"
        )
        bl.addWidget(bt)
        bl.addWidget(self.ark_boost_lbl)
        side.addWidget(boost_box)

        # Compact capsules cheat sheet
        cap_box = QFrame()
        cap_box.setObjectName("ArcadeStatBox")
        cl = QVBoxLayout(cap_box)
        cl.setContentsMargins(6, 5, 6, 5)
        cl.setSpacing(2)
        chdr = QLabel("КАПСУЛЫ")
        chdr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        chdr.setStyleSheet("QLabel { color: #8DD4CE; font-size: 7.4pt; font-weight: 700; background: transparent; border: none; }")
        cl.addWidget(chdr)
        caps_txt = QLabel(
            "<b>E</b> Шире · <b>M</b> ×3 Мяч<br>"
            "<b>F</b> Огонь · <b>L</b> Лазер<br>"
            "<b>S</b> Медл. · <b>C</b> Магнит<br>"
            "<b>+1</b> Жизнь · <b>X</b> Узкая"
        )
        caps_txt.setTextFormat(Qt.TextFormat.RichText)
        caps_txt.setAlignment(Qt.AlignmentFlag.AlignCenter)
        caps_txt.setStyleSheet("QLabel { color: #CFEAEA; font-size: 7.5pt; background: transparent; border: none; }")
        cl.addWidget(caps_txt)
        side.addWidget(cap_box)

        side.addWidget(
            self._make_keys_legend(
                [
                    ("← / →", "платформа"),
                    ("Пробел", "пуск / лазер"),
                    ("Esc", "пауза"),
                    ("Enter", "старт"),
                ]
            )
        )
        side.addStretch(1)
        lay.addLayout(side, 1)
        return panel

    def _style_nav_buttons(self) -> None:
        for gid, btn in self._game_btns.items():
            is_act = gid == self._active_game
            btn.setChecked(is_act)
            if is_act:
                btn.setStyleSheet(
                    "QPushButton { background-color: #145A66; color: #FFFFFF; border: 2px solid #2ECC71; "
                    "border-radius: 8px; font-size: 10pt; font-weight: 800; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background-color: #092A34; color: #A8D4D8; border: 1.5px solid #1E5D6B; "
                    "border-radius: 8px; font-size: 9.5pt; font-weight: 700; }"
                    "QPushButton:hover { background-color: #103D4A; color: #FFFFFF; }"
                )

    def _select_game(self, game_id: str) -> None:
        self.tetris_board.pause_if_running()
        self.snake_board.pause_if_running()
        self.arkanoid_board.pause_if_running()
        self._active_game = game_id if game_id in GAME_NAMES else "tetris"
        idx_map = {"tetris": 0, "snake": 1, "arkanoid": 2}
        self.game_stack.setCurrentIndex(idx_map.get(self._active_game, 0))
        self._style_nav_buttons()
        self.refresh_leaderboard()
        if self._active_game == "tetris":
            self.tetris_board.setFocus()
        elif self._active_game == "snake":
            self.snake_board.setFocus()
        elif self._active_game == "arkanoid":
            self.arkanoid_board.setFocus()

    def _on_tetris_stats(self, score: int, lines: int, level: int, next_shape: str) -> None:
        self.tetris_score_lbl.setText(_fmt_score(score))
        self.tetris_lines_lbl.setText(str(lines))
        self.tetris_level_lbl.setText(str(level))
        self.tetris_next.set_shape(next_shape)

    def _on_snake_stats(self, score: int, length: int, speed: int) -> None:
        self.snake_score_lbl.setText(_fmt_score(score))
        self.snake_len_lbl.setText(str(length))
        self.snake_speed_lbl.setText(str(speed))

    def _on_arkanoid_stats(self, score: int, level: int, lives: int, boosts_txt: str) -> None:
        self.ark_score_lbl.setText(_fmt_score(score))
        self.ark_level_lbl.setText(str(level))
        self.ark_lives_lbl.setText("♥" * max(0, int(lives)) if lives > 0 else "0")
        self.ark_boost_lbl.setText(boosts_txt or "Нет активных")

    def _report_score(self, base_game_id: str, score: int) -> None:
        if int(score or 0) <= 0:
            return
        self._active_season = current_season_tag()
        seasonal_key = season_game_key(base_game_id, self._active_season)
        self.score_achieved.emit(seasonal_key, int(score))
        self.refresh_leaderboard()

    def _load_merged_season_rows(self, base_game_id: str, season: str, limit: int = 20) -> List[Dict[str, Any]]:
        """
        Loads monthly leaderboard rows for (base_game_id, season).
        For the initial Dec 2026 launch month, merges any legacy unseasoned v0.1.54 rows seamlessly.
        Starting Jan 1st (and every 1st of month thereafter), the new season starts completely clean!
        """
        skey = season_game_key(base_game_id, season)
        rows = list(self.cache_db.get_arcade_leaderboard(skey, limit=limit))
        if season == LEGACY_MIGRATION_SEASON:
            legacy_rows = list(self.cache_db.get_arcade_leaderboard(base_game_id, limit=limit))
            if legacy_rows:
                by_uid: Dict[str, Dict[str, Any]] = {}
                for r in rows + legacy_rows:
                    uid = str(r.get("user_id") or "").strip()
                    if not uid:
                        continue
                    prev = by_uid.get(uid)
                    if prev is None or int(r.get("best_score") or 0) > int(prev.get("best_score") or 0):
                        by_uid[uid] = dict(r)
                rows = sorted(
                    by_uid.values(),
                    key=lambda x: (-int(x.get("best_score") or 0), str(x.get("achieved_at") or ""), str(x.get("user_name") or "").lower()),
                )[:limit]
        return rows

    def refresh_leaderboard(self) -> None:
        gid = self._active_game
        self._active_season = current_season_tag()
        season_lbl = format_season_label(self._active_season)
        self.lb_sub_lbl.setText(f"Офис · {GAME_NAMES.get(gid, gid)} · {season_lbl}")

        while self.lb_rows_lay.count() > 1:
            it = self.lb_rows_lay.takeAt(0)
            if it.widget():
                w = it.widget()
                w.hide()
                w.setParent(None)
                w.deleteLater()

        my_uid = str(self.config.get_user_id() or "").strip()
        rows = self._load_merged_season_rows(gid, self._active_season, limit=20)
        my_best = self.cache_db.get_arcade_best_score(season_game_key(gid, self._active_season), my_uid)
        if self._active_season == LEGACY_MIGRATION_SEASON:
            my_best = max(my_best, self.cache_db.get_arcade_best_score(gid, my_uid))
        self.my_best_lbl.setText(f"Твой рекорд месяца: {_fmt_score(my_best)}")

        # Previous month champion badge
        prev_tag = prev_season_tag()
        prev_rows = self._load_merged_season_rows(gid, prev_tag, limit=1)
        if prev_rows:
            ch = prev_rows[0]
            self.prev_champ_av.setPixmap(render_avatar_pixmap(str(ch.get("user_avatar") or "cap_master"), size=24))
            self.prev_champ_lbl.setText(
                f"Чемпион ({format_season_label(prev_tag)}): {ch.get('user_name') or 'Сотрудник'} — {_fmt_score(int(ch.get('best_score') or 0))}"
            )
            self.prev_champ_frame.setVisible(True)
        else:
            self.prev_champ_frame.setVisible(False)

        if not rows:
            empty = QLabel(f"В {season_lbl} рекордов ещё нет.\nСтань первым чемпионом месяца!")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setWordWrap(True)
            empty.setStyleSheet(
                "QLabel { color: #7FB3B8; font-size: 8.8pt; padding: 36px 8px; background: transparent; border: none; }"
            )
            self.lb_rows_lay.insertWidget(0, empty)
            return

        medal_cols = {1: "#F4D03F", 2: "#D5DBDB", 3: "#E59866"}
        for rank, r in enumerate(rows, start=1):
            is_me = str(r.get("user_id") or "") == my_uid
            card = QFrame()
            card.setObjectName("ArcadeLbRow")
            if is_me:
                card.setStyleSheet(
                    "QFrame#ArcadeLbRow { background: #134A56; border: 1.5px solid #2ECC71; border-radius: 7px; }"
                )
            else:
                card.setStyleSheet(
                    "QFrame#ArcadeLbRow { background: #0C323E; border: 1px solid #1B5563; border-radius: 7px; }"
                )
            rl = QHBoxLayout(card)
            rl.setContentsMargins(7, 5, 8, 5)
            rl.setSpacing(7)

            r_lbl = QLabel(f"{rank}.")
            r_lbl.setFixedWidth(22)
            r_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            r_col = medal_cols.get(rank, "#8DD4CE")
            r_lbl.setStyleSheet(
                f"QLabel {{ color: {r_col}; font-size: 9.5pt; font-weight: 800; background: transparent; border: none; }}"
            )

            av_lbl = QLabel()
            av_lbl.setFixedSize(30, 30)
            av_lbl.setStyleSheet("QLabel { background: transparent; border: none; }")
            av_lbl.setPixmap(render_avatar_pixmap(str(r.get("user_avatar") or "cap_master"), size=28))

            name_col = QVBoxLayout()
            name_col.setContentsMargins(0, 0, 0, 0)
            name_col.setSpacing(0)
            nm = str(r.get("user_name") or "Сотрудник")
            nm_lbl = QLabel(nm)
            nm_lbl.setStyleSheet(
                "QLabel { color: #FFFFFF; font-size: 9pt; font-weight: 700; background: transparent; border: none; }"
            )
            dt_lbl = QLabel(str(r.get("achieved_at") or ""))
            dt_lbl.setStyleSheet(
                "QLabel { color: #7FB3B8; font-size: 7.6pt; background: transparent; border: none; }"
            )
            name_col.addWidget(nm_lbl)
            name_col.addWidget(dt_lbl)

            sc_lbl = QLabel(_fmt_score(int(r.get("best_score") or 0)))
            sc_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            sc_lbl.setStyleSheet(
                "QLabel { color: #F7DC6F; font-family: Consolas, monospace; font-size: 10pt; font-weight: 800; background: transparent; border: none; }"
            )

            rl.addWidget(r_lbl)
            rl.addWidget(av_lbl)
            rl.addLayout(name_col, 1)
            rl.addWidget(sc_lbl)

            idx = max(0, self.lb_rows_lay.count() - 1)
            self.lb_rows_lay.insertWidget(idx, card)

    def keyPressEvent(self, event) -> None:
        act = _classify_key(event)
        if act:
            if self._active_game == "tetris" and self.tetris_board.handle_action(act):
                event.accept()
                return
            if self._active_game == "snake" and self.snake_board.handle_action(act):
                event.accept()
                return
            if self._active_game == "arkanoid" and self.arkanoid_board.handle_action(act):
                event.accept()
                return
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:
        if not event.isAutoRepeat() and self._active_game == "arkanoid":
            act = _classify_key(event)
            if act and self.arkanoid_board.handle_key_release(act):
                event.accept()
                return
        super().keyReleaseEvent(event)

    def closeEvent(self, event) -> None:
        self.tetris_board.pause_if_running()
        self.snake_board.pause_if_running()
        self.arkanoid_board.pause_if_running()
        super().closeEvent(event)
