import random
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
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

    # D-pad left
    p.setPen(QPen(col, 6.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(30, 40), QPointF(30, 60))
    p.drawLine(QPointF(20, 50), QPointF(40, 50))

    # Action buttons right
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
        self.setFixedSize(126, 72)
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
    # Subtle top-left highlight & bottom-right shade for authentic crisp retro look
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
        # Classic wall-kick offsets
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

        # Dark well background
        p.fillRect(self.rect(), QColor("#061E26"))

        # Subtle grid lines
        p.setPen(QPen(QColor("#113845"), 1))
        for c in range(self.COLS + 1):
            p.drawLine(ox + c * cs, oy, ox + c * cs, oy + self.ROWS * cs)
        for r in range(self.ROWS + 1):
            p.drawLine(ox, oy + r * cs, ox + self.COLS * cs, oy + r * cs)

        # Locked cells
        for r in range(self.ROWS):
            for c in range(self.COLS):
                sk = self._board[r][c]
                if sk:
                    _draw_bevel_block(p, ox + c * cs, oy + r * cs, cs, QColor(_TETRIS_COLORS[sk]))

        # Active piece & ghost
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

        # Outer border
        p.setPen(QPen(QColor("#247182"), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(1, 1, self.width() - 2, self.height() - 2)

        # Overlay banners (Start / Pause / Game Over)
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
    """

    stats_changed = Signal(int, int, int)  # score, length, speed_level
    game_over_score = Signal(int)

    GRID = 20
    CELL = 21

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

        # Wall or self collision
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

        # Subtle checkerboard grid
        for r in range(self.GRID):
            for c in range(self.GRID):
                if (r + c) % 2 == 1:
                    p.fillRect(ox + c * cs, oy + r * cs, cs, cs, QColor("#092731"))

        # Food (crimson glowing orb)
        fx, fy = self._food
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#E74C3C"))
        p.drawEllipse(QRectF(ox + fx * cs + 3, oy + fy * cs + 3, cs - 6, cs - 6))
        p.setBrush(QColor("#F9E79F"))
        p.drawEllipse(QPointF(ox + fx * cs + 7, oy + fy * cs + 7), 2.3, 2.3)

        # Timed golden bonus (+50)
        if self._bonus_pos is not None:
            bx, by = self._bonus_pos
            p.setBrush(QColor("#F4D03F"))
            p.setPen(QPen(QColor("#F39C12"), 1.5))
            p.drawRoundedRect(QRectF(ox + bx * cs + 2, oy + by * cs + 2, cs - 4, cs - 4), 6, 6)

        # Snake segments
        total_s = max(1, len(self._snake))
        for idx, (sx, sy) in enumerate(self._snake):
            if idx == 0:
                col = QColor("#2ECC71")
            else:
                ratio = idx / float(total_s)
                col = QColor(int(34 + 14 * (1 - ratio)), int(160 - 45 * ratio), int(92 - 20 * ratio))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            pad = 1 if idx == 0 else 2
            p.drawRoundedRect(QRectF(ox + sx * cs + pad, oy + sy * cs + pad, cs - pad * 2, cs - pad * 2), 5, 5)
            if idx == 0:
                # Eyes facing movement direction
                p.setBrush(QColor("#061E26"))
                cx = ox + sx * cs + cs / 2.0
                cy = oy + sy * cs + cs / 2.0
                dx, dy = self._dir
                if dx != 0:
                    ex = cx + dx * 4
                    p.drawEllipse(QPointF(ex, cy - 4), 2.0, 2.0)
                    p.drawEllipse(QPointF(ex, cy + 4), 2.0, 2.0)
                else:
                    ey = cy + dy * 4
                    p.drawEllipse(QPointF(cx - 4, ey), 2.0, 2.0)
                    p.drawEllipse(QPointF(cx + 4, ey), 2.0, 2.0)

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
        box = QRectF(24, self.height() / 2.0 - 54, self.width() - 48, 108)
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


# ==================== MAIN X-ARCADE WINDOW ====================
class ArcadeDialog(QDialog):
    """
    Office retro mini-games center (X-Arcade):
    - Stage 1 (v0.1.54): Classic Tetris + Office Snake + Live Office Leaderboard (Google _Рекорды + LAN)
    - Stage 2 (v0.1.55): Classic Arkanoid with bonuses & boosts
    - Keyboard-only controls for all games; zero focus theft on toolbar buttons.
    """

    score_achieved = Signal(str, int)  # game_id, score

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
        self._game_btns: Dict[str, QPushButton] = {}

        self.setWindowTitle("X-Arcade — Мини-игры и рекорды офиса")
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setFixedSize(810, 560)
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

        # ---- Main Split: Left (Active Game) + Right (Office Leaderboard) ----
        body = QHBoxLayout()
        body.setSpacing(12)

        self.game_stack = QStackedWidget()
        self.game_stack.addWidget(self._build_tetris_page())
        self.game_stack.addWidget(self._build_snake_page())
        self.game_stack.addWidget(self._build_arkanoid_placeholder_page())
        body.addWidget(self.game_stack, 1)

        # Right column: Shared Office Leaderboard
        lb_panel = QFrame()
        lb_panel.setObjectName("ArcadePanel")
        lb_panel.setFixedWidth(286)
        lb_lay = QVBoxLayout(lb_panel)
        lb_lay.setContentsMargins(12, 10, 12, 10)
        lb_lay.setSpacing(6)

        lb_title = QLabel("ТАБЛИЦА РЕКОРДОВ")
        lb_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lb_title.setStyleSheet(
            "QLabel { color: #FFFFFF; font-size: 11.5pt; font-weight: 800; letter-spacing: 0.5px; background: transparent; border: none; }"
        )
        self.lb_sub_lbl = QLabel("Офис · Тетрис")
        self.lb_sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lb_sub_lbl.setStyleSheet(
            "QLabel { color: #8DD4CE; font-size: 8.8pt; font-weight: 600; background: transparent; border: none; }"
        )
        lb_lay.addWidget(lb_title)
        lb_lay.addWidget(self.lb_sub_lbl)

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

        self.my_best_lbl = QLabel("Твой рекорд: 0")
        self.my_best_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.my_best_lbl.setStyleSheet(
            "QLabel { background: #07222B; color: #F7DC6F; border: 1px solid #1E5D6B; "
            "border-radius: 6px; padding: 5px 8px; font-size: 9pt; font-weight: 700; }"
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
        t.setStyleSheet("QLabel { color: #8DD4CE; font-size: 8pt; font-weight: 700; background: transparent; border: none; }")
        v = QLabel(init_val)
        v.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.setStyleSheet(
            "QLabel { color: #F7DC6F; font-family: Consolas, monospace; font-size: 13pt; font-weight: 800; background: transparent; border: none; }"
        )
        l.addWidget(t)
        l.addWidget(v)
        return box, v

    @staticmethod
    def _make_keys_legend(lines: List[Tuple[str, str]]) -> QFrame:
        box = QFrame()
        box.setObjectName("ArcadeStatBox")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(8, 7, 8, 7)
        lay.setSpacing(4)
        hdr = QLabel("УПРАВЛЕНИЕ")
        hdr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hdr.setStyleSheet("QLabel { color: #8DD4CE; font-size: 7.8pt; font-weight: 700; background: transparent; border: none; }")
        lay.addWidget(hdr)
        for k_txt, desc in lines:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(5)
            kb = QLabel(k_txt)
            kb.setStyleSheet(
                "QLabel { background: #144A58; color: #FFFFFF; border: 1px solid #2A7D8F; "
                "border-radius: 4px; padding: 1px 5px; font-size: 7.8pt; font-weight: 700; }"
            )
            dl = QLabel(desc)
            dl.setStyleSheet("QLabel { color: #CFEAEA; font-size: 8pt; background: transparent; border: none; }")
            row.addWidget(kb)
            row.addWidget(dl, 1)
            lay.addLayout(row)
        return box

    def _build_tetris_page(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("ArcadePanel")
        lay = QHBoxLayout(panel)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(12)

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
            "QLabel { color: #F7DC6F; font-size: 8pt; background: transparent; border: none; padding: 2px; }"
        )
        side.addWidget(bonus_note)
        side.addStretch(1)
        lay.addLayout(side, 1)
        return panel

    def _build_arkanoid_placeholder_page(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("ArcadePanel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(12)
        lay.addStretch(1)

        title = QLabel("АРКАНОИД — ЭТАП 2 (v0.1.55)")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("QLabel { color: #F7DC6F; font-size: 13pt; font-weight: 800; background: transparent; border: none; }")
        lay.addWidget(title)

        desc = QLabel(
            "Классический Арканоид с управлением строго на клавиатуре (← / → + Пробел),\n"
            "уровнями, прочными блоками и падающими капсулами-бонусами:\n\n"
            "• [E] Расширение платформы   • [M] Мультимяч ×3\n"
            "• [F] Огненный мяч насквозь   • [L] Лазерные пушки\n"
            "• [S] Замедление мяча   • [C] Магнит   • [+1] Доп. жизнь\n\n"
            "Таблица рекордов для Арканоида уже подключена — добавим движок сразу на следующем шаге!"
        )
        desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        desc.setWordWrap(True)
        desc.setStyleSheet("QLabel { color: #CFEAEA; font-size: 9.5pt; background: transparent; border: none; }")
        lay.addWidget(desc)
        lay.addStretch(1)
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
        self._active_game = game_id if game_id in GAME_NAMES else "tetris"
        idx_map = {"tetris": 0, "snake": 1, "arkanoid": 2}
        self.game_stack.setCurrentIndex(idx_map.get(self._active_game, 0))
        self._style_nav_buttons()
        self.refresh_leaderboard()
        if self._active_game == "tetris":
            self.tetris_board.setFocus()
        elif self._active_game == "snake":
            self.snake_board.setFocus()

    def _on_tetris_stats(self, score: int, lines: int, level: int, next_shape: str) -> None:
        self.tetris_score_lbl.setText(_fmt_score(score))
        self.tetris_lines_lbl.setText(str(lines))
        self.tetris_level_lbl.setText(str(level))
        self.tetris_next.set_shape(next_shape)

    def _on_snake_stats(self, score: int, length: int, speed: int) -> None:
        self.snake_score_lbl.setText(_fmt_score(score))
        self.snake_len_lbl.setText(str(length))
        self.snake_speed_lbl.setText(str(speed))

    def _report_score(self, game_id: str, score: int) -> None:
        if int(score or 0) <= 0:
            return
        self.score_achieved.emit(game_id, int(score))
        self.refresh_leaderboard()

    def refresh_leaderboard(self) -> None:
        gid = self._active_game
        self.lb_sub_lbl.setText(f"Офис · {GAME_NAMES.get(gid, gid)}")

        while self.lb_rows_lay.count() > 1:
            it = self.lb_rows_lay.takeAt(0)
            if it.widget():
                w = it.widget()
                w.hide()
                w.setParent(None)
                w.deleteLater()

        my_uid = str(self.config.get_user_id() or "").strip()
        my_best = self.cache_db.get_arcade_best_score(gid, my_uid)
        self.my_best_lbl.setText(f"Твой рекорд: {_fmt_score(my_best)}")

        rows = self.cache_db.get_arcade_leaderboard(gid, limit=20)
        if not rows:
            empty = QLabel("Рекордов пока нет.\nСтань первым в офисе!")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet(
                "QLabel { color: #7FB3B8; font-size: 9pt; padding: 36px 8px; background: transparent; border: none; }"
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
        # Never let Esc accidentally close the whole Arcade dialog while playing!
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        self.tetris_board.pause_if_running()
        self.snake_board.pause_if_running()
        super().closeEvent(event)
