import math
import random
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QWidget


def _fmt_score(val: int) -> str:
    return f"{max(0, int(val or 0)):,}".replace(",", " ")


def _classify_key_extra(event) -> str:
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


def _ease_out_cubic(t: float) -> float:
    c = max(0.0, min(1.0, float(t)))
    return 1.0 - ((1.0 - c) ** 3)


def _ease_out_back(t: float) -> float:
    c = max(0.0, min(1.0, float(t)))
    c1 = 1.70158
    c3 = c1 + 1.0
    return 1.0 + c3 * ((c - 1.0) ** 3) + c1 * ((c - 1.0) ** 2)


# ==================== GAME 4: 2048 (SMOOTH 60 FPS SLIDE + MERGE POP + FLOAT SCORE) ====================
def slide_merge_line_2048(line: List[int]) -> Tuple[List[int], int, List[int]]:
    """
    Pure 2048 row/column merge (left-aligned).
    Returns: (new_line_len4, gained_score, merged_indices)
    """
    vals = [int(v) for v in line if int(v) > 0]
    out: List[int] = []
    merged_idx: List[int] = []
    gained = 0
    i = 0
    while i < len(vals):
        if i + 1 < len(vals) and vals[i] == vals[i + 1]:
            nv = vals[i] * 2
            merged_idx.append(len(out))
            out.append(nv)
            gained += nv
            i += 2
        else:
            out.append(vals[i])
            i += 1
    while len(out) < 4:
        out.append(0)
    return out, gained, merged_idx


def compute_2048_move(
    grid: List[List[int]], direction: str
) -> Tuple[List[List[int]], int, bool, List[Dict[str, Any]], List[Tuple[int, int, int]]]:
    """
    Computes a full 4x4 2048 move with exact tile slide trajectories for 60 FPS animation.
    Returns:
      (new_grid, gained_score, moved_bool,
       slides=[{val, from_r, from_c, to_r, to_c}],
       merges=[(to_r, to_c, merged_val)])
    """
    new_grid = [[0] * 4 for _ in range(4)]
    slides: List[Dict[str, Any]] = []
    merges: List[Tuple[int, int, int]] = []
    gained_total = 0

    def _line_coords(idx: int) -> List[Tuple[int, int]]:
        if direction == "left":
            return [(idx, c) for c in range(4)]
        if direction == "right":
            return [(idx, c) for c in range(3, -1, -1)]
        if direction == "up":
            return [(r, idx) for r in range(4)]
        return [(r, idx) for r in range(3, -1, -1)]

    for line_i in range(4):
        coords = _line_coords(line_i)
        non_zero = [(grid[r][c], r, c) for (r, c) in coords if int(grid[r][c]) > 0]
        dst_k = 0
        i = 0
        while i < len(non_zero):
            tr, tc = coords[dst_k]
            v1, r1, c1 = non_zero[i]
            if i + 1 < len(non_zero) and non_zero[i + 1][0] == v1:
                v2, r2, c2 = non_zero[i + 1]
                nv = v1 * 2
                new_grid[tr][tc] = nv
                gained_total += nv
                slides.append({"val": v1, "from_r": r1, "from_c": c1, "to_r": tr, "to_c": tc})
                slides.append({"val": v2, "from_r": r2, "from_c": c2, "to_r": tr, "to_c": tc})
                merges.append((tr, tc, nv))
                i += 2
            else:
                new_grid[tr][tc] = v1
                slides.append({"val": v1, "from_r": r1, "from_c": c1, "to_r": tr, "to_c": tc})
                i += 1
            dst_k += 1

    moved = new_grid != grid
    return new_grid, gained_total, moved, slides, merges


_TILE_COLORS_2048: Dict[int, Tuple[str, str]] = {
    2: ("#175666", "#EAF6F6"),
    4: ("#1E6F7E", "#FFFFFF"),
    8: ("#26A69A", "#FFFFFF"),
    16: ("#2ECC71", "#061E26"),
    32: ("#52BE80", "#061E26"),
    64: ("#F4D03F", "#061E26"),
    128: ("#F39C12", "#061E26"),
    256: ("#E67E22", "#FFFFFF"),
    512: ("#E74C3C", "#FFFFFF"),
    1024: ("#AB47BC", "#FFFFFF"),
    2048: ("#FFD700", "#061E26"),
    4096: ("#FF4081", "#FFFFFF"),
}


class Game2048BoardWidget(QWidget):
    """
    Smooth 60 FPS neon-teal 2048 board (4x4):
    - Cubic ease-out tile sliding (170 ms) -> gentle merge pop + golden glow + rising +N score (150 ms)
    - Smooth spawn scale-in from cell center
    - Rapid inputs cleanly finish in-flight slide so no arrow press is ever dropped
    """

    stats_changed = Signal(int, int, int)  # score, max_tile, moves
    game_over_score = Signal(int)

    BOARD_SZ = 368
    SLIDE_DUR = 0.170
    POP_DUR = 0.155

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(self.BOARD_SZ, self.BOARD_SZ)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._grid: List[List[int]] = [[0] * 4 for _ in range(4)]
        self._score: int = 0
        self._moves: int = 0
        self._max_tile: int = 0
        self._started: bool = False
        self._game_over: bool = False
        self._reached_2048: bool = False
        self._win_banner_ttl: float = 0.0

        # Smooth 60 FPS animation state
        self._anim_phase: str = "idle"  # 'idle' | 'slide' | 'pop'
        self._anim_t: float = 0.0
        self._slides: List[Dict[str, Any]] = []
        self._pending_grid: Optional[List[List[int]]] = None
        self._pending_gain: int = 0
        self._pending_merges: List[Tuple[int, int, int]] = []
        self._merged_cells: Dict[Tuple[int, int], int] = {}
        self._new_pos: Optional[Tuple[int, int]] = None
        self._floats: List[Dict[str, Any]] = []

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._on_anim_frame)

    def current_score(self) -> int:
        return int(self._score)

    def start_new_game(self) -> None:
        self._grid = [[0] * 4 for _ in range(4)]
        self._score = 0
        self._moves = 0
        self._max_tile = 2
        self._started = True
        self._game_over = False
        self._reached_2048 = False
        self._win_banner_ttl = 0.0
        self._anim_phase = "pop"
        self._anim_t = 0.0
        self._slides = []
        self._pending_grid = None
        self._pending_gain = 0
        self._pending_merges = []
        self._merged_cells = {}
        self._floats = []
        self._spawn_tile()
        self._spawn_tile()
        self._recalc_max()
        self._anim_timer.start()
        self.stats_changed.emit(self._score, self._max_tile, self._moves)
        self.setFocus()
        self.update()

    def pause_if_running(self) -> None:
        self._finish_slide_immediately()
        if self._started and self._score > 0:
            self.game_over_score.emit(self._score)

    def _recalc_max(self) -> None:
        self._max_tile = max(max(row) for row in self._grid) if self._grid else 0

    def _spawn_tile(self) -> bool:
        empties = [(r, c) for r in range(4) for c in range(4) if self._grid[r][c] == 0]
        if not empties:
            return False
        r, c = random.choice(empties)
        self._grid[r][c] = 4 if random.random() < 0.12 else 2
        self._new_pos = (r, c)
        return True

    def _has_any_move(self) -> bool:
        for r in range(4):
            for c in range(4):
                v = self._grid[r][c]
                if v == 0:
                    return True
                if c + 1 < 4 and self._grid[r][c + 1] == v:
                    return True
                if r + 1 < 4 and self._grid[r + 1][c] == v:
                    return True
        return False

    def _cell_rect(self, r: float, c: float) -> QRectF:
        pad = 12.0
        gap = 10.0
        cell = (self.BOARD_SZ - pad * 2.0 - gap * 3.0) / 4.0
        return QRectF(pad + c * (cell + gap), pad + r * (cell + gap), cell, cell)

    def _commit_slide_result(self) -> None:
        if self._pending_grid is None:
            self._anim_phase = "idle"
            return
        self._grid = self._pending_grid
        self._pending_grid = None
        self._score += self._pending_gain
        self._pending_gain = 0
        self._moves += 1

        self._merged_cells = {(mr, mc): mv for (mr, mc, mv) in self._pending_merges}
        for mr, mc, mv in self._pending_merges:
            cr = self._cell_rect(mr, mc)
            self._floats.append(
                {
                    "x": cr.center().x(),
                    "y": cr.center().y() - 6.0,
                    "text": f"+{mv}",
                    "ttl": 0.62,
                    "max_ttl": 0.62,
                }
            )
        self._pending_merges = []
        self._slides = []

        self._spawn_tile()
        self._recalc_max()

        if not self._reached_2048 and self._max_tile >= 2048:
            self._reached_2048 = True
            self._win_banner_ttl = 2.6
            if self._score > 0:
                self.game_over_score.emit(self._score)

        if not self._has_any_move():
            self._game_over = True
            if self._score > 0:
                self.game_over_score.emit(self._score)

        self.stats_changed.emit(self._score, self._max_tile, self._moves)
        self._anim_phase = "pop"
        self._anim_t = 0.0

    def _finish_slide_immediately(self) -> None:
        if self._anim_phase == "slide" and self._pending_grid is not None:
            self._commit_slide_result()
        if self._anim_phase == "pop":
            self._anim_phase = "idle"
            self._anim_t = 0.0
            self._merged_cells = {}
            self._new_pos = None

    def _on_anim_frame(self) -> None:
        dt = 0.016
        active = False

        if self._anim_phase == "slide":
            self._anim_t += dt
            active = True
            if self._anim_t >= self.SLIDE_DUR:
                self._commit_slide_result()
        elif self._anim_phase == "pop":
            self._anim_t += dt
            active = True
            if self._anim_t >= self.POP_DUR:
                self._anim_phase = "idle"
                self._anim_t = 0.0
                self._merged_cells = {}
                self._new_pos = None

        if self._win_banner_ttl > 0.0:
            self._win_banner_ttl = max(0.0, self._win_banner_ttl - dt)
            active = True

        alive_floats = []
        for fl in self._floats:
            fl["ttl"] -= dt
            fl["y"] -= 26.0 * dt
            if fl["ttl"] > 0.0:
                alive_floats.append(fl)
        self._floats = alive_floats
        if self._floats:
            active = True

        if not active:
            self._anim_timer.stop()
        self.update()

    def _apply_move(self, direction: str) -> bool:
        if not self._started or self._game_over:
            return False
        if self._anim_phase != "idle":
            self._finish_slide_immediately()
            if self._game_over:
                self.update()
                return False

        new_grid, gained, moved, slides, merges = compute_2048_move(self._grid, direction)
        if not moved:
            return False

        self._pending_grid = new_grid
        self._pending_gain = gained
        self._pending_merges = merges
        self._slides = slides
        self._merged_cells = {}
        self._new_pos = None
        self._anim_phase = "slide"
        self._anim_t = 0.0
        self._anim_timer.start()
        self.update()
        return True

    def handle_action(self, act: str) -> bool:
        if act in ("enter", "restart"):
            if not self._started or self._game_over or act == "restart":
                self._finish_slide_immediately()
                if self._started and self._score > 0:
                    self.game_over_score.emit(self._score)
                self.start_new_game()
                return True
        if not self._started:
            if act == "space":
                self.start_new_game()
                return True
            return False
        if self._game_over:
            return False
        if act in ("left", "right", "up", "down"):
            self._apply_move(act)
            return True
        return False

    def keyPressEvent(self, event) -> None:
        act = _classify_key_extra(event)
        if act and self.handle_action(act):
            event.accept()
            return
        super().keyPressEvent(event)

    def _draw_tile(
        self, p: QPainter, rect: QRectF, val: int, scale: float = 1.0, glow_alpha: int = 0
    ) -> None:
        cx, cy = rect.center().x(), rect.center().y()
        w = max(4.0, rect.width() * scale)
        h = max(4.0, rect.height() * scale)
        tr = QRectF(cx - w / 2.0, cy - h / 2.0, w, h)

        bg_hex, fg_hex = _TILE_COLORS_2048.get(val, ("#FF4081", "#FFFFFF"))
        bg_c = QColor(bg_hex)
        fg_c = QColor(fg_hex)

        # Golden merge halo when tiles combine
        if glow_alpha > 0:
            glow_c = QColor("#FFD700")
            glow_c.setAlpha(max(0, min(220, glow_alpha)))
            p.setPen(QPen(glow_c, 3.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(tr.adjusted(-2.5, -2.5, 2.5, 2.5), 11.0, 11.0)

        # Soft drop shadow
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(3, 14, 18, 120))
        p.drawRoundedRect(tr.translated(0.0, 2.5), 9.0, 9.0)

        # Smooth vertical gradient body
        grad = QLinearGradient(tr.left(), tr.top(), tr.left(), tr.bottom())
        grad.setColorAt(0.0, bg_c.lighter(114))
        grad.setColorAt(1.0, bg_c.darker(108))
        p.setPen(QPen(QColor("#FFF59D") if val >= 1024 else bg_c.lighter(132), 1.4))
        p.setBrush(grad)
        p.drawRoundedRect(tr, 9.0, 9.0)

        # Glossy top rim
        p.setPen(Qt.PenStyle.NoPen)
        sheen = QColor("#FFFFFF")
        sheen.setAlpha(46)
        p.setBrush(sheen)
        p.drawRoundedRect(QRectF(tr.left() + 5, tr.top() + 3, max(2.0, tr.width() - 10), max(2.0, tr.height() * 0.14)), 3.5, 3.5)

        if scale >= 0.45:
            s_val = str(val)
            f_sz = 23 if len(s_val) <= 2 else (19 if len(s_val) == 3 else (15 if len(s_val) == 4 else 12))
            f = QFont("Segoe UI", max(8, int(round(f_sz * min(1.08, scale)))))
            f.setBold(True)
            p.setFont(f)
            p.setPen(fg_c)
            p.drawText(tr, Qt.AlignmentFlag.AlignCenter, s_val)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        p.fillRect(self.rect(), QColor("#061E26"))

        # Draw 4x4 recessed slots
        for r in range(4):
            for c in range(4):
                slot_r = self._cell_rect(r, c)
                p.setPen(QPen(QColor("#144554"), 1.2))
                p.setBrush(QColor("#0B2E39"))
                p.drawRoundedRect(slot_r, 9.0, 9.0)

        if self._anim_phase == "slide" and self._slides:
            prog = _ease_out_cubic(self._anim_t / max(0.001, self.SLIDE_DUR))
            for sl in self._slides:
                cur_r = sl["from_r"] + (sl["to_r"] - sl["from_r"]) * prog
                cur_c = sl["from_c"] + (sl["to_c"] - sl["from_c"]) * prog
                self._draw_tile(p, self._cell_rect(cur_r, cur_c), sl["val"], scale=1.0)
        else:
            pop_p = min(1.0, self._anim_t / max(0.001, self.POP_DUR)) if self._anim_phase == "pop" else 1.0
            for r in range(4):
                for c in range(4):
                    v = self._grid[r][c]
                    if v <= 0:
                        continue
                    sc = 1.0
                    glow = 0
                    if self._anim_phase == "pop":
                        if (r, c) in self._merged_cells:
                            sc = 1.0 + 0.14 * math.sin(pop_p * math.pi)
                            glow = int(190 * (1.0 - pop_p))
                        elif self._new_pos == (r, c):
                            sc = max(0.18, _ease_out_back(pop_p))
                    self._draw_tile(p, self._cell_rect(r, c), v, scale=sc, glow_alpha=glow)

        # Rising +N merge popups
        if self._floats:
            ff = QFont("Segoe UI", 10)
            ff.setBold(True)
            p.setFont(ff)
            for fl in self._floats:
                alpha = int(255 * max(0.0, min(1.0, fl["ttl"] / fl["max_ttl"])))
                col = QColor("#FFF59D")
                col.setAlpha(alpha)
                p.setPen(col)
                p.drawText(QRectF(fl["x"] - 36, fl["y"] - 12, 72, 24), Qt.AlignmentFlag.AlignCenter, fl["text"])

        if self._win_banner_ttl > 0.0:
            brect = QRectF(32, 12, self.BOARD_SZ - 64, 28)
            p.setPen(QPen(QColor("#FFD700"), 1.6))
            p.setBrush(QColor(11, 47, 58, 232))
            p.drawRoundedRect(brect, 8, 8)
            fb = QFont("Segoe UI", 9.4)
            fb.setBold(True)
            p.setFont(fb)
            p.setPen(QColor("#FFD700"))
            p.drawText(brect, Qt.AlignmentFlag.AlignCenter, "2048 СОБРАНО! Играй дальше на рекорд!")

        p.setPen(QPen(QColor("#247182"), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(1, 1, self.width() - 2, self.height() - 2)

        if not self._started:
            self._draw_overlay(p, "2048", "Enter или Пробел — старт\nСтрелки / WASD — сдвиг плиток")
        elif self._game_over:
            self._draw_overlay(p, "ХОДОВ НЕТ", f"Счёт: {_fmt_score(self._score)}\nМакс. плитка: {self._max_tile} · Enter — заново")

        p.end()

    def _draw_overlay(self, p: QPainter, title: str, subtitle: str) -> None:
        p.fillRect(self.rect(), QColor(6, 25, 33, 198))
        box = QRectF(24, self.height() / 2.0 - 56, self.width() - 48, 112)
        p.setPen(QPen(QColor("#2ECC71"), 1.6))
        p.setBrush(QColor("#0D3440"))
        p.drawRoundedRect(box, 10, 10)

        f1 = QFont("Segoe UI", 14)
        f1.setBold(True)
        p.setFont(f1)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(QRectF(box.left(), box.top() + 14, box.width(), 32), Qt.AlignmentFlag.AlignCenter, title)

        f2 = QFont("Segoe UI", 8.8)
        p.setFont(f2)
        p.setPen(QColor("#A9DFBF"))
        p.drawText(QRectF(box.left() + 8, box.top() + 48, box.width() - 16, 52), Qt.AlignmentFlag.AlignCenter, subtitle)


# ==================== GAME 5: SPACE INVADERS (COMFORTABLE START + FULL CRATER SHIELDS + PARTICLES) ====================
INVADERS_BONUSES: Dict[str, Tuple[str, str, str]] = {
    "D": ("×2 Лазер", "#3498DB", "#85C1E9"),
    "T": ("Турбо", "#E67E22", "#F8C471"),
    "S": ("Щит", "#2ECC71", "#82E0AA"),
    "+1": ("+Жизнь", "#F1C40F", "#F9E79F"),
}


def draw_invaders_bonus_pill(p: QPainter, rect: QRectF, code: str) -> None:
    """Draws glossy Space Invaders power-up pill with vector icon (identical on board & legend)."""
    _lbl, c_hex, bd_hex = INVADERS_BONUSES.get(code, ("Бонус", "#3498DB", "#FFFFFF"))
    bg = QColor(c_hex)
    r = rect.height() / 2.0

    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(QColor(bd_hex), 1.3))
    p.setBrush(bg)
    p.drawRoundedRect(rect, r, r)

    p.setPen(Qt.PenStyle.NoPen)
    gloss = QColor("#FFFFFF")
    gloss.setAlpha(68)
    p.setBrush(gloss)
    p.drawRoundedRect(QRectF(rect.left() + 3, rect.top() + 1.5, rect.width() - 6, rect.height() * 0.34), r * 0.5, r * 0.5)

    cx = rect.center().x()
    cy = rect.center().y()
    if code == "D":
        p.setBrush(QColor("#FFFFFF"))
        for dx in (-4.2, 4.2):
            poly = QPolygonF([
                QPointF(cx + dx, cy - 4.8),
                QPointF(cx + dx + 2.4, cy + 4.4),
                QPointF(cx + dx - 2.4, cy + 4.4),
            ])
            p.drawPolygon(poly)
    elif code == "T":
        p.setBrush(QColor("#FFF9C4"))
        poly = QPolygonF([
            QPointF(cx + 1.5, cy - 5.2),
            QPointF(cx - 4.2, cy + 0.5),
            QPointF(cx - 0.3, cy + 0.5),
            QPointF(cx - 1.8, cy + 5.2),
            QPointF(cx + 4.2, cy - 0.7),
            QPointF(cx + 0.4, cy - 0.7),
        ])
        p.drawPolygon(poly)
    elif code == "S":
        p.setPen(QPen(QColor("#FFFFFF"), 1.5))
        p.setBrush(QColor("#A9DFBF"))
        poly = QPolygonF([
            QPointF(cx, cy - 5.0),
            QPointF(cx + 4.6, cy - 2.6),
            QPointF(cx + 3.6, cy + 2.6),
            QPointF(cx, cy + 5.2),
            QPointF(cx - 3.6, cy + 2.6),
            QPointF(cx - 4.6, cy - 2.6),
        ])
        p.drawPolygon(poly)
    else:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#E74C3C"))
        hp = QPainterPath()
        hp.moveTo(cx, cy + 4.8)
        hp.cubicTo(cx - 7.0, cy + 0.6, cx - 6.0, cy - 5.2, cx, cy - 1.6)
        hp.cubicTo(cx + 6.0, cy - 5.2, cx + 7.0, cy + 0.6, cx, cy + 4.8)
        p.drawPath(hp)

    p.restore()


def carve_bunker_crater(
    bunkers: List[Dict[str, Any]], hit_x: float, hit_y: float, radius: float = 8.2
) -> Tuple[List[Dict[str, Any]], int]:
    """
    Destroys every bunker sub-block within `radius` of (hit_x, hit_y) so bunkers erode cleanly
    all the way down to zero with realistic blast craters!
    """
    kept: List[Dict[str, Any]] = []
    removed = 0
    r2 = float(radius) * float(radius)
    for bk in bunkers:
        cx = bk["x"] + bk["w"] * 0.5
        cy = bk["y"] + bk["h"] * 0.5
        dx = cx - hit_x
        dy = cy - hit_y
        if (dx * dx + dy * dy) <= r2 or (
            bk["x"] - 1.0 <= hit_x <= bk["x"] + bk["w"] + 1.0
            and bk["y"] - 1.0 <= hit_y <= bk["y"] + bk["h"] + 1.0
        ):
            removed += 1
        else:
            kept.append(bk)
    return kept, removed


class SpaceInvadersBoardWidget(QWidget):
    """
    Polished 60 FPS Space Invaders:
    - Calm, fair starting speed on Wave 1 (0.28 swarm speed, 2.25 enemy bolts, 1.65 s fire interval)
    - Fully destructible energy shields (1 HP per sub-block + 8.2 px crater blast radius + sparks)
    - Drifting twinkling stars, animated aliens, flickering ship thruster, particle explosions
    """

    stats_changed = Signal(int, int, int, str)  # score, wave, lives, active_boosts
    game_over_score = Signal(int)

    BOARD_W = 368
    BOARD_H = 464
    SHIP_W = 34.0
    SHIP_H = 16.0
    SHIP_Y = 432.0

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(self.BOARD_W, self.BOARD_H)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._started: bool = False
        self._paused: bool = False
        self._game_over: bool = False
        self._score: int = 0
        self._wave: int = 1
        self._lives: int = 3
        self._elapsed: float = 0.0

        self._held_left: bool = False
        self._held_right: bool = False
        self._held_fire: bool = False
        self._ship_x: float = (self.BOARD_W - self.SHIP_W) / 2.0
        self._invuln_ttl: float = 0.0
        self._fire_cd: float = 0.0

        self._aliens: List[Dict[str, Any]] = []
        self._alien_dir: float = 1.0
        self._alien_phase: float = 0.0
        self._enemy_fire_cd: float = 1.65

        self._player_bullets: List[Dict[str, Any]] = []
        self._enemy_bullets: List[Dict[str, Any]] = []
        self._bunkers: List[Dict[str, Any]] = []
        self._bonuses: List[Dict[str, Any]] = []
        self._particles: List[Dict[str, Any]] = []
        self._boosts: Dict[str, float] = {}
        self._has_shield: bool = False

        self._ufo: Optional[Dict[str, Any]] = None
        self._ufo_cd: float = 13.0
        self._banner_text: str = ""
        self._banner_ttl: float = 0.0
        self._last_boost_sig: str = ""

        # Drifting twinkling starfield: [x, y, speed, size, phase]
        rng = random.Random(2026)
        self._stars: List[List[float]] = [
            [
                rng.uniform(6, self.BOARD_W - 6),
                rng.uniform(6, self.BOARD_H - 6),
                rng.uniform(6.0, 22.0),
                rng.uniform(0.9, 1.9),
                rng.uniform(0.0, 6.28),
            ]
            for _ in range(44)
        ]

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._on_frame)

    def _spawn_particles(self, x: float, y: float, color_hex: str, count: int = 10, speed: float = 90.0) -> None:
        for _ in range(count):
            ang = random.uniform(0.0, math.tau)
            spd = random.uniform(speed * 0.35, speed)
            ttl = random.uniform(0.22, 0.48)
            self._particles.append(
                {
                    "x": x,
                    "y": y,
                    "vx": math.cos(ang) * spd,
                    "vy": math.sin(ang) * spd,
                    "color": color_hex,
                    "ttl": ttl,
                    "max_ttl": ttl,
                    "r": random.uniform(1.4, 2.8),
                }
            )

    def _build_bunkers(self) -> None:
        self._bunkers = []
        cell = 6.0
        shape = [
            ".XXXXXXX.",
            "XXXXXXXXX",
            "XXXXXXXXX",
            "XXX...XXX",
        ]
        bw = len(shape[0]) * cell
        xs = [48.0, (self.BOARD_W - bw) / 2.0, self.BOARD_W - 48.0 - bw]
        top_y = 376.0
        for bx in xs:
            for r_i, row_s in enumerate(shape):
                for c_i, ch in enumerate(row_s):
                    if ch == "X":
                        self._bunkers.append(
                            {"x": bx + c_i * cell, "y": top_y + r_i * cell, "w": cell, "h": cell, "hp": 1}
                        )

    def _spawn_wave(self, wave_num: int) -> None:
        self._wave = max(1, int(wave_num))
        self._aliens = []
        self._player_bullets = []
        self._enemy_bullets = []
        self._bonuses = []
        self._ufo = None
        self._ufo_cd = max(9.0, 15.0 - self._wave * 0.6)
        self._alien_dir = 1.0
        self._alien_phase = 0.0
        self._enemy_fire_cd = max(0.75, 1.65 - (self._wave - 1) * 0.12)

        if self._wave == 1 or self._wave % 2 == 1:
            self._build_bunkers()

        cols = 8
        rows = 5
        aw, ah = 26.0, 18.0
        gap_x, gap_y = 12.0, 11.0
        start_x = (self.BOARD_W - (cols * aw + (cols - 1) * gap_x)) / 2.0
        start_y = 54.0 + min(26.0, (self._wave - 1) * 4.5)
        row_meta = [
            ("squid", 40, "#AB47BC"),
            ("crab", 30, "#42A5F5"),
            ("crab", 25, "#26C6DA"),
            ("octo", 15, "#66BB6A"),
            ("octo", 10, "#FFA726"),
        ]
        for r in range(rows):
            kind, pts, col = row_meta[r]
            for c in range(cols):
                self._aliens.append(
                    {
                        "x": start_x + c * (aw + gap_x),
                        "y": start_y + r * (ah + gap_y),
                        "w": aw,
                        "h": ah,
                        "kind": kind,
                        "pts": pts,
                        "color": col,
                        "col_idx": c,
                    }
                )
        self._banner_text = f"Волна {self._wave} — В бой!"
        self._banner_ttl = 1.6
        self._emit_stats(force=True)

    def start_new_game(self) -> None:
        self._score = 0
        self._lives = 3
        self._started = True
        self._paused = False
        self._game_over = False
        self._held_left = False
        self._held_right = False
        self._held_fire = False
        self._ship_x = (self.BOARD_W - self.SHIP_W) / 2.0
        self._invuln_ttl = 0.0
        self._fire_cd = 0.0
        self._particles = []
        self._boosts.clear()
        self._has_shield = False
        self._spawn_wave(1)
        self._timer.start()
        self.setFocus()
        self.update()

    def pause_if_running(self) -> None:
        self._held_left = False
        self._held_right = False
        self._held_fire = False
        if self._started and not self._game_over and not self._paused:
            self._paused = True
            self._timer.stop()
            self.update()

    def toggle_pause(self) -> None:
        if not self._started or self._game_over:
            return
        self._held_left = False
        self._held_right = False
        self._held_fire = False
        self._paused = not self._paused
        if self._paused:
            self._timer.stop()
        else:
            self._timer.start()
        self.update()

    def _boost_summary(self) -> str:
        parts = []
        if self._has_shield:
            parts.append("Щит")
        for c in ("D", "T"):
            rem = self._boosts.get(c, 0.0)
            if rem > 0.1:
                parts.append(f"{INVADERS_BONUSES[c][0]} {int(math.ceil(rem))}с")
        return " · ".join(parts) if parts else "Нет активных"

    def _emit_stats(self, force: bool = False) -> None:
        sig = self._boost_summary()
        if force or sig != self._last_boost_sig:
            self._last_boost_sig = sig
            self.stats_changed.emit(self._score, self._wave, self._lives, sig)

    def _fire_player_weapon(self) -> None:
        if self._fire_cd > 0.0:
            return
        is_turbo = self._boosts.get("T", 0.0) > 0.0
        is_double = self._boosts.get("D", 0.0) > 0.0
        self._fire_cd = 0.17 if is_turbo else 0.32
        if is_double:
            self._player_bullets.append({"x": self._ship_x + 7.0, "y": self.SHIP_Y - 6.0})
            self._player_bullets.append({"x": self._ship_x + self.SHIP_W - 7.0, "y": self.SHIP_Y - 6.0})
        else:
            self._player_bullets.append({"x": self._ship_x + self.SHIP_W / 2.0, "y": self.SHIP_Y - 8.0})

    def _drop_bonus(self, x: float, y: float, guaranteed: bool = False) -> None:
        if not guaranteed and random.random() > 0.12:
            return
        code = random.choices(["D", "T", "S", "+1"], weights=[32, 30, 26, 12], k=1)[0]
        self._bonuses.append({"x": x, "y": y, "code": code})

    def _apply_bonus(self, code: str) -> None:
        self._score += 50
        if code == "D":
            self._boosts["D"] = 12.0
            self._banner_text = "Двойной лазер!"
        elif code == "T":
            self._boosts["T"] = 10.0
            self._banner_text = "Турбо-скорострельность!"
        elif code == "S":
            self._has_shield = True
            self._banner_text = "Энергощит активирован!"
        elif code == "+1":
            self._lives = min(5, self._lives + 1)
            self._banner_text = "+1 Жизнь!"
        self._spawn_particles(self._ship_x + self.SHIP_W / 2.0, self.SHIP_Y, "#F7DC6F", count=10, speed=75.0)
        self._banner_ttl = 1.3
        self._emit_stats(force=True)

    def _hit_player(self) -> None:
        if self._invuln_ttl > 0.0:
            return
        cx = self._ship_x + self.SHIP_W / 2.0
        if self._has_shield:
            self._has_shield = False
            self._invuln_ttl = 1.0
            self._spawn_particles(cx, self.SHIP_Y, "#58D68D", count=14, speed=95.0)
            self._banner_text = "Щит поглотил удар!"
            self._banner_ttl = 1.1
            self._emit_stats(force=True)
            return
        self._spawn_particles(cx, self.SHIP_Y + 6.0, "#FF7043", count=18, speed=110.0)
        self._lives -= 1
        self._invuln_ttl = 1.7
        self._boosts.clear()
        if self._lives <= 0:
            self._game_over = True
            self._timer.stop()
            self._emit_stats(force=True)
            if self._score > 0:
                self.game_over_score.emit(self._score)
            return
        self._ship_x = (self.BOARD_W - self.SHIP_W) / 2.0
        self._emit_stats(force=True)

    def _check_bullet_bunker_hit(self, x: float, y1: float, y2: float) -> Optional[Tuple[float, float]]:
        """Swept vertical segment check against bunker sub-blocks so thin remnants are never skipped."""
        lo_y = min(y1, y2) - 2.0
        hi_y = max(y1, y2) + 2.0
        for bk in self._bunkers:
            if (bk["x"] - 2.0) <= x <= (bk["x"] + bk["w"] + 2.0):
                if hi_y >= bk["y"] and lo_y <= bk["y"] + bk["h"]:
                    return x, bk["y"] + bk["h"] * 0.5
        return None

    def _on_frame(self) -> None:
        if not self._started or self._paused or self._game_over:
            return
        dt = 0.016
        self._elapsed += dt
        score_before = self._score

        # Drift starfield gently downward
        for st in self._stars:
            st[1] += st[2] * dt
            if st[1] > self.BOARD_H - 4.0:
                st[1] = 4.0
                st[0] = random.uniform(6.0, self.BOARD_W - 6.0)

        # Decay active timers
        timers_changed = False
        for c in list(self._boosts.keys()):
            self._boosts[c] -= dt
            if self._boosts[c] <= 0.0:
                del self._boosts[c]
                timers_changed = True
        if self._invuln_ttl > 0.0:
            self._invuln_ttl = max(0.0, self._invuln_ttl - dt)
        if self._fire_cd > 0.0:
            self._fire_cd = max(0.0, self._fire_cd - dt)
        if self._banner_ttl > 0.0:
            self._banner_ttl = max(0.0, self._banner_ttl - dt)

        # Update particle sparks
        alive_part = []
        for pt in self._particles:
            pt["ttl"] -= dt
            if pt["ttl"] > 0.0:
                pt["x"] += pt["vx"] * dt
                pt["y"] += pt["vy"] * dt
                pt["vx"] *= 0.96
                pt["vy"] *= 0.96
                alive_part.append(pt)
        self._particles = alive_part

        # Ship movement & shooting
        if self._held_left and not self._held_right:
            self._ship_x = max(8.0, self._ship_x - 4.8)
        elif self._held_right and not self._held_left:
            self._ship_x = min(self.BOARD_W - self.SHIP_W - 8.0, self._ship_x + 4.8)
        if self._held_fire:
            self._fire_player_weapon()

        # UFO spawn & movement
        if self._ufo is None:
            self._ufo_cd -= dt
            if self._ufo_cd <= 0.0:
                from_left = random.choice([True, False])
                self._ufo = {
                    "x": -34.0 if from_left else float(self.BOARD_W + 4),
                    "y": 22.0,
                    "w": 32.0,
                    "h": 14.0,
                    "vx": 1.65 if from_left else -1.65,
                }
        else:
            self._ufo["x"] += self._ufo["vx"]
            if self._ufo["x"] < -44.0 or self._ufo["x"] > self.BOARD_W + 44.0:
                self._ufo = None
                self._ufo_cd = random.uniform(13.0, 19.0)

        # Comfortable alien swarm movement (gentle Wave 1 start, smooth ramp)
        if self._aliens:
            ratio_left = len(self._aliens) / 40.0
            base_spd = 0.28 + (self._wave - 1) * 0.085 + (1.0 - ratio_left) * 0.95
            step_x = self._alien_dir * base_spd
            hit_edge = False
            for al in self._aliens:
                nx = al["x"] + step_x
                if nx < 10.0 or nx + al["w"] > self.BOARD_W - 10.0:
                    hit_edge = True
                    break
            if hit_edge:
                self._alien_dir = -self._alien_dir
                for al in self._aliens:
                    al["y"] += 10.0
            else:
                for al in self._aliens:
                    al["x"] += step_x

            self._alien_phase += dt * (3.2 + (1.0 - ratio_left) * 3.5)

            # Aliens physically chew through any bunker blocks they descend into
            if self._bunkers:
                for al in self._aliens:
                    if al["y"] + al["h"] >= 372.0:
                        self._bunkers = [
                            bk for bk in self._bunkers
                            if not (
                                bk["x"] < al["x"] + al["w"]
                                and bk["x"] + bk["w"] > al["x"]
                                and bk["y"] < al["y"] + al["h"]
                                and bk["y"] + bk["h"] > al["y"]
                            )
                        ]

            if any(al["y"] + al["h"] >= self.SHIP_Y - 4.0 for al in self._aliens):
                self._lives = 0
                self._game_over = True
                self._timer.stop()
                self._emit_stats(force=True)
                if self._score > 0:
                    self.game_over_score.emit(self._score)
                self.update()
                return

            # Enemy firing (comfortable cadence on Wave 1)
            self._enemy_fire_cd -= dt
            if self._enemy_fire_cd <= 0.0:
                by_col: Dict[int, Dict[str, Any]] = {}
                for al in self._aliens:
                    col_k = int(al["col_idx"])
                    if col_k not in by_col or al["y"] > by_col[col_k]["y"]:
                        by_col[col_k] = al
                shooter = random.choice(list(by_col.values()))
                self._enemy_bullets.append(
                    {"x": shooter["x"] + shooter["w"] / 2.0, "y": shooter["y"] + shooter["h"] + 2.0}
                )
                self._enemy_fire_cd = max(0.45, 1.65 - (self._wave - 1) * 0.12 - (1.0 - ratio_left) * 0.35)

        # Player bullets (with swept bunker crater destruction!)
        alive_pb = []
        for pb in self._player_bullets:
            old_y = pb["y"]
            pb["y"] -= 7.8
            if pb["y"] < 4.0:
                continue
            b_hit = self._check_bullet_bunker_hit(pb["x"], old_y, pb["y"])
            if b_hit is not None:
                self._bunkers, _rem = carve_bunker_crater(self._bunkers, b_hit[0], b_hit[1], radius=8.2)
                self._spawn_particles(b_hit[0], b_hit[1], "#58D68D", count=7, speed=65.0)
                continue
            if self._ufo is not None:
                u = self._ufo
                if u["x"] <= pb["x"] <= u["x"] + u["w"] and u["y"] <= pb["y"] <= u["y"] + u["h"]:
                    self._score += 250
                    self._spawn_particles(u["x"] + u["w"] / 2.0, u["y"] + u["h"] / 2.0, "#F4D03F", count=18, speed=110.0)
                    self._drop_bonus(u["x"] + u["w"] / 2.0, u["y"] + u["h"], guaranteed=True)
                    self._banner_text = "НЛО сбито! +250"
                    self._banner_ttl = 1.3
                    self._ufo = None
                    self._ufo_cd = random.uniform(14.0, 20.0)
                    continue
            hit = False
            for al in list(self._aliens):
                if al["x"] <= pb["x"] <= al["x"] + al["w"] and al["y"] <= pb["y"] <= al["y"] + al["h"]:
                    self._score += int(al["pts"])
                    self._spawn_particles(al["x"] + al["w"] / 2.0, al["y"] + al["h"] / 2.0, al["color"], count=10, speed=85.0)
                    self._drop_bonus(al["x"] + al["w"] / 2.0, al["y"] + al["h"] / 2.0, guaranteed=False)
                    self._aliens.remove(al)
                    hit = True
                    break
            if not hit:
                alive_pb.append(pb)
        self._player_bullets = alive_pb

        # Enemy bullets (slower, fairer speed + full crater destruction on bunkers!)
        alive_eb = []
        eb_spd = min(4.6, 2.25 + (self._wave - 1) * 0.22)
        for eb in self._enemy_bullets:
            old_y = eb["y"]
            eb["y"] += eb_spd
            if eb["y"] > self.BOARD_H - 4.0:
                continue
            b_hit = self._check_bullet_bunker_hit(eb["x"], old_y, eb["y"])
            if b_hit is not None:
                self._bunkers, _rem = carve_bunker_crater(self._bunkers, b_hit[0], b_hit[1], radius=8.5)
                self._spawn_particles(b_hit[0], b_hit[1], "#2ECC71", count=8, speed=70.0)
                continue
            if (
                self._ship_x <= eb["x"] <= self._ship_x + self.SHIP_W
                and self.SHIP_Y <= eb["y"] <= self.SHIP_Y + self.SHIP_H
            ):
                self._hit_player()
                continue
            alive_eb.append(eb)
        self._enemy_bullets = alive_eb

        # Falling power-up pills
        alive_bon = []
        for bn in self._bonuses:
            bn["y"] += 1.95
            if bn["y"] > self.BOARD_H + 12.0:
                continue
            if (
                (self._ship_x - 14.0) <= bn["x"] <= (self._ship_x + self.SHIP_W + 14.0)
                and (self.SHIP_Y - 10.0) <= bn["y"] <= (self.SHIP_Y + self.SHIP_H + 8.0)
            ):
                self._apply_bonus(bn["code"])
                continue
            alive_bon.append(bn)
        self._bonuses = alive_bon

        if not self._aliens and not self._game_over:
            self._score += 200 * self._wave
            self._spawn_wave(self._wave + 1)

        if timers_changed or self._score != score_before:
            self._emit_stats(force=(self._score != score_before))
        elif self._boosts:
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
        if act in ("space", "up"):
            self._held_fire = True
            self._fire_player_weapon()
            return True
        return False

    def handle_key_release(self, act: str) -> bool:
        if act == "left":
            self._held_left = False
            return True
        if act == "right":
            self._held_right = False
            return True
        if act in ("space", "up"):
            self._held_fire = False
            return True
        return False

    def keyPressEvent(self, event) -> None:
        act = _classify_key_extra(event)
        if act and self.handle_action(act):
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:
        if not event.isAutoRepeat():
            act = _classify_key_extra(event)
            if act and self.handle_key_release(act):
                event.accept()
                return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event) -> None:
        self._held_left = False
        self._held_right = False
        self._held_fire = False
        super().focusOutEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        p.fillRect(self.rect(), QColor("#051820"))

        # Twinkling drifting stars
        p.setPen(Qt.PenStyle.NoPen)
        for sx, sy, _spd, sr, ph in self._stars:
            tw = 0.55 + 0.45 * math.sin(self._elapsed * 2.6 + ph)
            c = QColor(95, 195, 215, int(70 + 140 * tw))
            p.setBrush(c)
            p.drawEllipse(QPointF(sx, sy), sr * 0.85, sr * 0.85)

        # Energy bunkers (crisp glowing blocks that erode completely via blast craters)
        for bk in self._bunkers:
            p.setBrush(QColor("#2ECC71"))
            p.drawRoundedRect(QRectF(bk["x"], bk["y"], bk["w"] - 0.6, bk["h"] - 0.6), 1.4, 1.4)

        # Bonus UFO with subtle dome glow
        if self._ufo is not None:
            u = self._ufo
            p.setPen(QPen(QColor("#FADBD8"), 1.2))
            p.setBrush(QColor("#E74C3C"))
            p.drawRoundedRect(QRectF(u["x"], u["y"] + 4, u["w"], 9), 4.5, 4.5)
            p.setBrush(QColor("#F9E79F"))
            p.drawEllipse(QRectF(u["x"] + 8, u["y"], u["w"] - 16, 9))

        # Smoothly animated aliens
        bob_global = math.sin(self._alien_phase)
        for al in self._aliens:
            ax = al["x"]
            ay = al["y"] + math.sin(self._alien_phase + al["col_idx"] * 0.55) * 1.4
            aw, ah = al["w"], al["h"]
            col = QColor(al["color"])
            p.setPen(QPen(col.darker(140), 1.0))
            p.setBrush(col)
            if al["kind"] == "squid":
                spread = 2.0 * bob_global
                poly = QPolygonF([
                    QPointF(ax + aw * 0.5, ay),
                    QPointF(ax + aw - 2, ay + ah * 0.55),
                    QPointF(ax + aw - 4 + spread, ay + ah),
                    QPointF(ax + aw * 0.5, ay + ah * 0.72),
                    QPointF(ax + 4 - spread, ay + ah),
                    QPointF(ax + 2, ay + ah * 0.55),
                ])
                p.drawPolygon(poly)
            elif al["kind"] == "crab":
                p.drawRoundedRect(QRectF(ax + 3, ay + 2, aw - 6, ah - 6), 4, 4)
                wing_y = ay + 4.0 + bob_global * 3.0
                p.drawRoundedRect(QRectF(ax, wing_y, 4.2, 6.5), 1.5, 1.5)
                p.drawRoundedRect(QRectF(ax + aw - 4.2, wing_y, 4.2, 6.5), 1.5, 1.5)
            else:
                p.drawRoundedRect(QRectF(ax + 2, ay + 2, aw - 4, ah - 5), 6, 6)
                leg_off = 1.4 + bob_global * 1.4
                p.drawRoundedRect(QRectF(ax + 3.5 + leg_off, ay + ah - 4, 4, 4), 1.2, 1.2)
                p.drawRoundedRect(QRectF(ax + aw - 7.5 - leg_off, ay + ah - 4, 4, 4), 1.2, 1.2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#051820"))
            p.drawEllipse(QPointF(ax + aw * 0.34, ay + ah * 0.45), 2.1, 2.1)
            p.drawEllipse(QPointF(ax + aw * 0.66, ay + ah * 0.45), 2.1, 2.1)

        # Falling power-up pills
        for bn in self._bonuses:
            draw_invaders_bonus_pill(p, QRectF(bn["x"] - 14.0, bn["y"] - 8.0, 28.0, 16.0), bn["code"])

        # Glowing laser bolts
        p.setPen(Qt.PenStyle.NoPen)
        for pb in self._player_bullets:
            p.setBrush(QColor(88, 214, 141, 110))
            p.drawRoundedRect(QRectF(pb["x"] - 3.4, pb["y"] - 9.5, 6.8, 14.0), 3.0, 3.0)
            p.setBrush(QColor("#E8F8F5"))
            p.drawRoundedRect(QRectF(pb["x"] - 1.5, pb["y"] - 8.0, 3.0, 11.0), 1.5, 1.5)
        for eb in self._enemy_bullets:
            p.setBrush(QColor(255, 82, 82, 115))
            p.drawRoundedRect(QRectF(eb["x"] - 3.6, eb["y"] - 6.0, 7.2, 12.0), 3.0, 3.0)
            p.setBrush(QColor("#FFCDD2"))
            p.drawRoundedRect(QRectF(eb["x"] - 1.6, eb["y"] - 4.5, 3.2, 9.0), 1.5, 1.5)

        # Explosion sparks
        for pt in self._particles:
            c = QColor(pt["color"])
            c.setAlpha(int(240 * max(0.0, pt["ttl"] / pt["max_ttl"])))
            p.setBrush(c)
            p.drawEllipse(QPointF(pt["x"], pt["y"]), pt["r"], pt["r"])

        # Player starfighter + flickering thruster flame
        blink_skip = self._invuln_ttl > 0.0 and (int(self._invuln_ttl * 12) % 2 == 0)
        if not blink_skip:
            sx, sy, sw, sh = self._ship_x, self.SHIP_Y, self.SHIP_W, self.SHIP_H
            if self._started and not self._paused and not self._game_over:
                flame_h = 5.5 + 3.0 * math.sin(self._elapsed * 32.0)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#FF7043"))
                p.drawPolygon(QPolygonF([
                    QPointF(sx + sw * 0.36, sy + sh),
                    QPointF(sx + sw * 0.64, sy + sh),
                    QPointF(sx + sw * 0.50, sy + sh + flame_h),
                ]))
                p.setBrush(QColor("#FFF59D"))
                p.drawPolygon(QPolygonF([
                    QPointF(sx + sw * 0.43, sy + sh),
                    QPointF(sx + sw * 0.57, sy + sh),
                    QPointF(sx + sw * 0.50, sy + sh + flame_h * 0.6),
                ]))

            if self._has_shield:
                sh_col = QColor("#2ECC71")
                sh_col.setAlpha(55)
                p.setBrush(sh_col)
                p.setPen(QPen(QColor("#58D68D"), 1.6))
                p.drawEllipse(QRectF(sx - 6, sy - 9, sw + 12, sh + 14))
            p.setPen(QPen(QColor("#FFFFFF"), 1.2))
            p.setBrush(QColor("#2ECC71"))
            ship_poly = QPolygonF([
                QPointF(sx + sw / 2.0, sy - 6.0),
                QPointF(sx + sw * 0.68, sy + 4.0),
                QPointF(sx + sw, sy + sh),
                QPointF(sx, sy + sh),
                QPointF(sx + sw * 0.32, sy + 4.0),
            ])
            p.drawPolygon(ship_poly)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#F7DC6F"))
            p.drawEllipse(QPointF(sx + sw / 2.0, sy + 6.5), 3.0, 3.0)

        # Transient banner
        if self._started and not self._paused and not self._game_over and self._banner_ttl > 0.0 and self._banner_text:
            fb = QFont("Segoe UI", 9)
            fb.setBold(True)
            p.setFont(fb)
            brect = QRectF(42, 8, self.BOARD_W - 84, 24)
            p.setPen(QPen(QColor("#2ECC71"), 1.2))
            p.setBrush(QColor(11, 47, 58, 224))
            p.drawRoundedRect(brect, 7, 7)
            p.setPen(QColor("#F7DC6F"))
            p.drawText(brect, Qt.AlignmentFlag.AlignCenter, self._banner_text)

        p.setPen(QPen(QColor("#247182"), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(1, 1, self.width() - 2, self.height() - 2)

        if not self._started:
            self._draw_overlay(p, "КОСМИЧЕСКИЙ ЗАЩИТНИК", "Enter или Пробел — старт\n← / → — полёт · Пробел — огонь")
        elif self._paused:
            self._draw_overlay(p, "ПАУЗА", "Нажмите Esc — продолжить")
        elif self._game_over:
            self._draw_overlay(p, "ИГРА ОКОНЧЕНА", f"Счёт: {_fmt_score(self._score)}\nEnter — играть снова")

        p.end()

    def _draw_overlay(self, p: QPainter, title: str, subtitle: str) -> None:
        p.fillRect(self.rect(), QColor(6, 25, 33, 195))
        box = QRectF(20, self.height() / 2.0 - 56, self.width() - 40, 112)
        p.setPen(QPen(QColor("#2ECC71"), 1.6))
        p.setBrush(QColor("#0D3440"))
        p.drawRoundedRect(box, 10, 10)

        f1 = QFont("Segoe UI", 12)
        f1.setBold(True)
        p.setFont(f1)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(QRectF(box.left(), box.top() + 14, box.width(), 30), Qt.AlignmentFlag.AlignCenter, title)

        f2 = QFont("Segoe UI", 8.8)
        p.setFont(f2)
        p.setPen(QColor("#A9DFBF"))
        p.drawText(QRectF(box.left() + 8, box.top() + 48, box.width() - 16, 54), Qt.AlignmentFlag.AlignCenter, subtitle)


# ==================== GAME 6: PAC-MAN (60 FPS SUB-PIXEL GLIDE + CALM START + ANIMATED GHOSTS) ====================
PACMAN_MAZE_TEMPLATE: List[str] = [
    "###################",
    "#........#........#",
    "#o##.###.#.###.##o#",
    "#.................#",
    "#.##.#.#####.#.##.#",
    "#....#...#...#....#",
    "####.###.#.###.####",
    "   #.#.......#.#   ",
    "####.#.##-##.#.####",
    "    ...#   #...    ",
    "####.#.#####.#.####",
    "   #.#.......#.#   ",
    "####.#.#####.#.####",
    "#........#........#",
    "#.##.###.#.###.##.#",
    "#o.#...........#.o#",
    "##.#.#.#####.#.#.##",
    "#....#...#...#....#",
    "#.######.#.######.#",
    "#.................#",
    "###################",
]


class PacManBoardWidget(QWidget):
    """
    Smooth 60 FPS continuous sub-pixel Pac-Man (19x21 neon labyrinth):
    - Calm, comfortable Level 1 speed (3.2 tiles/s Pac-Man, 2.5 tiles/s ghosts, 1.5 frightened)
    - Continuous mouth animation, wavy animated ghost skirts, glowing energizers, bobbing cherry
    - Floating combo scores (+200..+1600), "ПРИГОТОВЬСЯ!" ready pause, smooth death dissolve animation
    """

    stats_changed = Signal(int, int, int, int)  # score, level, lives, dots_left
    game_over_score = Signal(int)

    COLS = 19
    ROWS = 21
    CELL = 20

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(self.COLS * self.CELL + 4, self.ROWS * self.CELL + 4)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._pellets: set = set()
        self._energizers: set = set()
        self._started: bool = False
        self._paused: bool = False
        self._game_over: bool = False

        self._score: int = 0
        self._level: int = 1
        self._lives: int = 3
        self._elapsed: float = 0.0
        self._level_time: float = 0.0

        # Continuous tile-space coordinates (center of tile (c, r) is (float(c), float(r)))
        self._pac_x: float = 9.0
        self._pac_y: float = 15.0
        self._pac_dir: Tuple[int, int] = (-1, 0)
        self._next_dir: Tuple[int, int] = (-1, 0)
        self._pac_moving: bool = False

        self._ghosts: List[Dict[str, Any]] = []
        self._fright_ttl: float = 0.0
        self._ghost_combo: int = 0
        self._ready_ttl: float = 0.0
        self._death_ttl: float = 0.0

        self._cherry_pos: Optional[Tuple[int, int]] = None
        self._cherry_ttl: float = 0.0
        self._cherry_stage: int = 0
        self._floats: List[Dict[str, Any]] = []
        self._banner_text: str = ""
        self._banner_ttl: float = 0.0

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._on_frame)

    def _pac_speed(self) -> float:
        return min(5.2, 3.2 + (self._level - 1) * 0.25)

    def _ghost_speed(self) -> float:
        if self._fright_ttl > 0.0:
            return 1.5
        return min(4.6, 2.5 + (self._level - 1) * 0.22)

    def _reset_actors(self) -> None:
        self._pac_x = 9.0
        self._pac_y = 15.0
        self._pac_dir = (-1, 0)
        self._next_dir = (-1, 0)
        self._pac_moving = False
        self._fright_ttl = 0.0
        self._ghost_combo = 0
        self._ready_ttl = 1.15
        self._death_ttl = 0.0
        self._ghosts = [
            {"x": 9.0, "y": 7.0, "dx": -1, "dy": 0, "color": "#EF5350", "home": (9.0, 9.0), "scatter": (17, 1), "release": 0.0, "last_tile": (-1, -1)},
            {"x": 8.0, "y": 9.0, "dx": 0, "dy": -1, "color": "#F48FB1", "home": (8.0, 9.0), "scatter": (1, 1), "release": 2.4, "last_tile": (-1, -1)},
            {"x": 9.0, "y": 9.0, "dx": 0, "dy": -1, "color": "#26C6DA", "home": (9.0, 9.0), "scatter": (17, 19), "release": 5.2, "last_tile": (-1, -1)},
            {"x": 10.0, "y": 9.0, "dx": 0, "dy": -1, "color": "#FFA726", "home": (10.0, 9.0), "scatter": (1, 19), "release": 8.0, "last_tile": (-1, -1)},
        ]

    def _load_level(self, lvl: int) -> None:
        self._level = max(1, int(lvl))
        self._pellets = set()
        self._energizers = set()
        for r in range(self.ROWS):
            row_s = PACMAN_MAZE_TEMPLATE[r]
            for c in range(self.COLS):
                if row_s[c] == ".":
                    self._pellets.add((c, r))
                elif row_s[c] == "o":
                    self._energizers.add((c, r))
        self._pellets.discard((9, 15))
        self._cherry_pos = None
        self._cherry_ttl = 0.0
        self._cherry_stage = 0
        self._level_time = 0.0
        self._floats = []
        self._reset_actors()
        self._banner_text = f"Уровень {self._level} — ПРИГОТОВЬСЯ!"
        self._banner_ttl = 1.25
        self._emit_stats()

    def start_new_game(self) -> None:
        self._score = 0
        self._lives = 3
        self._started = True
        self._paused = False
        self._game_over = False
        self._load_level(1)
        self._timer.start()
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
            self._timer.start()
        self.update()

    def _emit_stats(self) -> None:
        dots = len(self._pellets) + len(self._energizers)
        self.stats_changed.emit(self._score, self._level, self._lives, dots)

    def _is_passable(self, col: int, row: int, allow_gate: bool = False) -> bool:
        if row < 0 or row >= self.ROWS:
            return False
        wx = col % self.COLS
        ch = PACMAN_MAZE_TEMPLATE[row][wx]
        if ch == "#":
            return False
        if ch == "-" and not allow_gate:
            return False
        return True

    def _add_float(self, tile_x: float, tile_y: float, text: str, color_hex: str = "#FFF59D") -> None:
        self._floats.append(
            {
                "x": 2.0 + (tile_x + 0.5) * self.CELL,
                "y": 2.0 + (tile_y + 0.5) * self.CELL,
                "text": text,
                "color": color_hex,
                "ttl": 0.95,
                "max_ttl": 0.95,
            }
        )

    def _step_pacman(self, dt: float) -> None:
        dist = self._pac_speed() * dt
        dx, dy = self._pac_dir
        ndx, ndy = self._next_dir

        # Instant 180-degree reversal anywhere in a corridor!
        if (ndx, ndy) == (-dx, -dy) and (ndx != 0 or ndy != 0):
            self._pac_dir = (ndx, ndy)
            dx, dy = ndx, ndy

        tc = int(round(self._pac_x)) % self.COLS
        tr = int(round(self._pac_y))
        near_cx = abs(self._pac_x - round(self._pac_x)) <= 0.16
        near_cy = abs(self._pac_y - round(self._pac_y)) <= 0.16

        # Crisp corner turning when near tile center
        if (ndx, ndy) != (dx, dy) and near_cx and near_cy:
            if self._is_passable(tc + ndx, tr + ndy, allow_gate=False):
                self._pac_x = float(tc)
                self._pac_y = float(tr)
                self._pac_dir = (ndx, ndy)
                dx, dy = ndx, ndy

        # Move forward & clamp cleanly at wall center
        nx = self._pac_x + dx * dist
        ny = self._pac_y + dy * dist
        if dx != 0:
            # Align Y neatly to corridor center
            self._pac_y = float(tr)
            next_col = (tc + dx) % self.COLS
            if not self._is_passable(next_col, tr, allow_gate=False):
                if (dx > 0 and nx > float(tc)) or (dx < 0 and nx < float(tc)):
                    nx = float(tc)
                    self._pac_moving = False
                else:
                    self._pac_moving = True
            else:
                self._pac_moving = True
            self._pac_x = nx % float(self.COLS)
        elif dy != 0:
            self._pac_x = float(tc)
            next_row = tr + dy
            if not self._is_passable(tc, next_row, allow_gate=False):
                if (dy > 0 and ny > float(tr)) or (dy < 0 and ny < float(tr)):
                    ny = float(tr)
                    self._pac_moving = False
                else:
                    self._pac_moving = True
            else:
                self._pac_moving = True
            self._pac_y = ny

    def _choose_ghost_dir(self, g: Dict[str, Any], tc: int, tr: int) -> Tuple[int, int]:
        in_house = (7 <= tc <= 11 and 8 <= tr <= 10)
        dirs = [(0, -1), (-1, 0), (0, 1), (1, 0)]
        rev = (-int(g["dx"]), -int(g["dy"]))

        candidates = []
        for dx, dy in dirs:
            nc = (tc + dx) % self.COLS
            nr = tr + dy
            if self._is_passable(nc, nr, allow_gate=in_house):
                candidates.append((dx, dy, nc, nr))
        if not candidates:
            return int(g["dx"]), int(g["dy"])

        non_rev = [c for c in candidates if (c[0], c[1]) != rev]
        pool = non_rev if non_rev else candidates

        if in_house:
            tx, ty = 9.0, 7.0
        elif self._fright_ttl > 0.0:
            ch = random.choice(pool)
            return ch[0], ch[1]
        else:
            scatter_mode = (self._level_time % 20.0) < 4.5
            if scatter_mode:
                tx, ty = float(g["scatter"][0]), float(g["scatter"][1])
            else:
                if g["color"] == "#F48FB1":
                    tx = self._pac_x + self._pac_dir[0] * 3.0
                    ty = self._pac_y + self._pac_dir[1] * 3.0
                elif g["color"] == "#FFA726" and math.hypot(tc - self._pac_x, tr - self._pac_y) < 5.0:
                    tx, ty = float(g["scatter"][0]), float(g["scatter"][1])
                else:
                    tx, ty = self._pac_x, self._pac_y

        best = min(pool, key=lambda c: (c[2] - tx) ** 2 + (c[3] - ty) ** 2)
        return best[0], best[1]

    def _step_ghost(self, g: Dict[str, Any], dt: float) -> None:
        if g["release"] > 0.0:
            g["release"] = max(0.0, g["release"] - dt)
            return
        spd = self._ghost_speed()
        dist = spd * dt
        tc = int(round(g["x"])) % self.COLS
        tr = int(round(g["y"]))

        near_center = abs(g["x"] - round(g["x"])) <= 0.12 and abs(g["y"] - round(g["y"])) <= 0.12
        if near_center and g["last_tile"] != (tc, tr):
            g["x"] = float(tc)
            g["y"] = float(tr)
            ndx, ndy = self._choose_ghost_dir(g, tc, tr)
            g["dx"], g["dy"] = ndx, ndy
            g["last_tile"] = (tc, tr)

        dx, dy = int(g["dx"]), int(g["dy"])
        in_house = (7 <= tc <= 11 and 8 <= tr <= 10)
        nx = g["x"] + dx * dist
        ny = g["y"] + dy * dist

        if dx != 0:
            next_c = (tc + dx) % self.COLS
            if not self._is_passable(next_c, tr, allow_gate=in_house) and (
                (dx > 0 and nx > float(tc)) or (dx < 0 and nx < float(tc))
            ):
                g["x"] = float(tc)
                g["last_tile"] = (-1, -1)
            else:
                g["x"] = nx % float(self.COLS)
        elif dy != 0:
            next_r = tr + dy
            if not self._is_passable(tc, next_r, allow_gate=in_house) and (
                (dy > 0 and ny > float(tr)) or (dy < 0 and ny < float(tr))
            ):
                g["y"] = float(tr)
                g["last_tile"] = (-1, -1)
            else:
                g["y"] = ny

    def _on_frame(self) -> None:
        if not self._started or self._paused or self._game_over:
            return
        dt = 0.016
        self._elapsed += dt

        # Update floating score texts
        alive_fl = []
        for fl in self._floats:
            fl["ttl"] -= dt
            fl["y"] -= 22.0 * dt
            if fl["ttl"] > 0.0:
                alive_fl.append(fl)
        self._floats = alive_fl

        if self._banner_ttl > 0.0:
            self._banner_ttl = max(0.0, self._banner_ttl - dt)

        # Smooth death dissolve animation
        if self._death_ttl > 0.0:
            self._death_ttl = max(0.0, self._death_ttl - dt)
            if self._death_ttl <= 0.0:
                self._lives -= 1
                if self._lives <= 0:
                    self._game_over = True
                    self._timer.stop()
                    self._emit_stats()
                    if self._score > 0:
                        self.game_over_score.emit(self._score)
                else:
                    self._reset_actors()
                    self._banner_text = f"ПРИГОТОВЬСЯ! Жизней: {self._lives}"
                    self._banner_ttl = 1.15
                    self._emit_stats()
            self.update()
            return

        # Brief ready pause at level start / respawn
        if self._ready_ttl > 0.0:
            self._ready_ttl = max(0.0, self._ready_ttl - dt)
            self.update()
            return

        self._level_time += dt
        if self._fright_ttl > 0.0:
            self._fright_ttl = max(0.0, self._fright_ttl - dt)
            if self._fright_ttl <= 0.0:
                self._ghost_combo = 0

        self._step_pacman(dt)

        # Collect pellet / energizer / cherry when crossing tile center
        pac_tile = (int(round(self._pac_x)) % self.COLS, int(round(self._pac_y)))
        score_changed = False
        if pac_tile in self._pellets:
            self._pellets.remove(pac_tile)
            self._score += 10
            score_changed = True
        elif pac_tile in self._energizers:
            self._energizers.remove(pac_tile)
            self._score += 50
            self._fright_ttl = max(4.5, 8.0 - (self._level - 1) * 0.5)
            self._ghost_combo = 0
            # Reverse ghost directions cleanly when frightened
            for g in self._ghosts:
                g["dx"], g["dy"] = -int(g["dx"]), -int(g["dy"])
                g["last_tile"] = (-1, -1)
            self._banner_text = "ОХОТА НА ПРИЗРАКОВ!"
            self._banner_ttl = 1.4
            score_changed = True

        if self._cherry_pos is not None and pac_tile == self._cherry_pos:
            self._score += 250
            self._add_float(float(self._cherry_pos[0]), float(self._cherry_pos[1]), "+250", "#FF8A80")
            self._cherry_pos = None
            self._cherry_ttl = 0.0
            score_changed = True

        # Periodic bonus cherry
        if self._cherry_pos is None and self._cherry_stage == 0 and self._level_time >= 14.0:
            self._cherry_pos = (9, 11)
            self._cherry_ttl = 10.0
            self._cherry_stage = 1
        elif self._cherry_pos is None and self._cherry_stage == 1 and self._level_time >= 36.0:
            self._cherry_pos = (9, 11)
            self._cherry_ttl = 10.0
            self._cherry_stage = 2
        elif self._cherry_pos is not None:
            self._cherry_ttl -= dt
            if self._cherry_ttl <= 0.0:
                self._cherry_pos = None

        # Move ghosts & check smooth distance collisions
        for g in self._ghosts:
            self._step_ghost(g, dt)
            dx_c = abs(g["x"] - self._pac_x)
            dx_c = min(dx_c, self.COLS - dx_c)
            dy_c = abs(g["y"] - self._pac_y)
            if math.hypot(dx_c, dy_c) < 0.62:
                if self._fright_ttl > 0.0:
                    self._ghost_combo = min(4, self._ghost_combo + 1)
                    pts = 200 * (2 ** (self._ghost_combo - 1))
                    self._score += pts
                    self._add_float(g["x"], g["y"], f"+{pts}", "#80DEEA")
                    hx, hy = g["home"]
                    g["x"], g["y"], g["dx"], g["dy"], g["release"], g["last_tile"] = hx, hy, 0, -1, 2.5, (-1, -1)
                    score_changed = True
                else:
                    self._death_ttl = 0.85
                    self.update()
                    return

        if not self._pellets and not self._energizers:
            self._score += 300 * self._level
            self._load_level(self._level + 1)
        elif score_changed:
            self._emit_stats()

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
            self._next_dir = dir_map[act]
            return True
        return False

    def keyPressEvent(self, event) -> None:
        act = _classify_key_extra(event)
        if act and self.handle_action(act):
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cs = self.CELL
        ox, oy = 2, 2

        p.fillRect(self.rect(), QColor("#061B23"))

        # Neon maze walls & ghost gate
        for r in range(self.ROWS):
            row_s = PACMAN_MAZE_TEMPLATE[r]
            for c in range(self.COLS):
                ch = row_s[c]
                rx, ry = ox + c * cs, oy + r * cs
                if ch == "#":
                    p.setPen(QPen(QColor("#26889B"), 1.15))
                    p.setBrush(QColor("#0F4252"))
                    p.drawRoundedRect(QRectF(rx + 1.5, ry + 1.5, cs - 3, cs - 3), 4.5, 4.5)
                elif ch == "-":
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor("#F48FB1"))
                    p.drawRect(QRectF(rx + 1, ry + cs / 2.0 - 1.5, cs - 2, 3.0))

        # Pellets
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#F9E79F"))
        for cx, cy in self._pellets:
            p.drawEllipse(QPointF(ox + cx * cs + cs / 2.0, oy + cy * cs + cs / 2.0), 2.3, 2.3)

        # Pulsing energizers with soft halo
        pulse = 0.5 + 0.5 * math.sin(self._elapsed * 6.5)
        e_r = 4.3 + pulse * 1.5
        for cx, cy in self._energizers:
            ex = ox + cx * cs + cs / 2.0
            ey = oy + cy * cs + cs / 2.0
            halo = QColor("#FFD54F")
            halo.setAlpha(int(45 + 65 * pulse))
            p.setBrush(halo)
            p.drawEllipse(QPointF(ex, ey), e_r + 2.8, e_r + 2.8)
            p.setBrush(QColor("#FFF59D"))
            p.drawEllipse(QPointF(ex, ey), e_r, e_r)

        # Bobbing bonus cherry
        if self._cherry_pos is not None:
            cx, cy = self._cherry_pos
            px = ox + cx * cs + cs / 2.0
            py = oy + cy * cs + cs / 2.0 + math.sin(self._elapsed * 5.0) * 1.6
            p.setPen(QPen(QColor("#2ECC71"), 1.6))
            p.drawLine(QPointF(px - 3, py + 1), QPointF(px, py - 6))
            p.drawLine(QPointF(px + 3, py + 2), QPointF(px, py - 6))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#E74C3C"))
            p.drawEllipse(QPointF(px - 3.5, py + 2.5), 3.7, 3.7)
            p.drawEllipse(QPointF(px + 3.2, py + 3.0), 3.7, 3.7)
            p.setBrush(QColor("#FFCDD2"))
            p.drawEllipse(QPointF(px - 4.5, py + 1.2), 1.1, 1.1)
            p.drawEllipse(QPointF(px + 2.2, py + 1.7), 1.1, 1.1)

        # Pac-Man (smooth mouth chomp or smooth death dissolve!)
        pac_cx = ox + (self._pac_x + 0.5) * cs
        pac_cy = oy + (self._pac_y + 0.5) * cs
        pac_r = (cs - 3.5) / 2.0
        pac_rect = QRectF(pac_cx - pac_r, pac_cy - pac_r, pac_r * 2.0, pac_r * 2.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#FFD54F"))
        dir_angles = {(1, 0): 0, (0, -1): 90, (-1, 0): 180, (0, 1): 270}
        base_a = dir_angles.get(self._pac_dir, 0)
        if self._death_ttl > 0.0:
            dp = 1.0 - (self._death_ttl / 0.85)
            mouth = int(12 + dp * 168)
            if mouth < 178:
                p.drawPie(pac_rect, int((90 + mouth) * 16), int((360 - mouth * 2) * 16))
        else:
            mouth_f = (0.5 + 0.5 * math.sin(self._elapsed * 16.0)) if self._pac_moving else 0.35
            mouth = int(6 + mouth_f * 34)
            p.drawPie(pac_rect, int((base_a + mouth) * 16), int((360 - mouth * 2) * 16))

        # Ghosts with animated wavy skirts & expressive eyes
        wave_shift = self._elapsed * 12.0
        for idx_g, g in enumerate(self._ghosts):
            gx = ox + g["x"] * cs + 2.0
            gy = oy + g["y"] * cs + 2.0
            gw = cs - 4.0
            if self._fright_ttl > 0.0:
                flash = self._fright_ttl <= 2.0 and (int(self._fright_ttl * 8) % 2 == 0)
                g_col = QColor("#FFFFFF") if flash else QColor("#2980B9")
            else:
                g_col = QColor(g["color"])

            # Ghost dome + wavy skirt path
            gp = QPainterPath()
            gp.moveTo(gx, gy + gw * 0.52)
            gp.arcTo(QRectF(gx, gy, gw, gw * 0.88), 180.0, -180.0)
            gp.lineTo(gx + gw, gy + gw)
            # 3 smooth animated skirt waves across bottom
            segs_w = 3
            seg_w = gw / float(segs_w)
            for k in range(segs_w - 1, -1, -1):
                x_r = gx + (k + 1) * seg_w
                x_l = gx + k * seg_w
                x_m = (x_r + x_l) * 0.5
                wob = math.sin(wave_shift + idx_g * 1.4 + k * 2.1) * 1.5
                gp.quadTo(x_m, gy + gw - 3.2 + wob, x_l, gy + gw)
            gp.closeSubpath()

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g_col)
            p.drawPath(gp)

            # Eyes / frightened face
            if self._fright_ttl > 0.0:
                flash = self._fright_ttl <= 2.0 and (int(self._fright_ttl * 8) % 2 == 0)
                face_c = QColor("#E74C3C") if flash else QColor("#EBF5FB")
                p.setBrush(face_c)
                p.drawEllipse(QPointF(gx + gw * 0.34, gy + gw * 0.42), 1.7, 1.9)
                p.drawEllipse(QPointF(gx + gw * 0.66, gy + gw * 0.42), 1.7, 1.9)
                p.setPen(QPen(face_c, 1.2))
                p.drawLine(QPointF(gx + gw * 0.25, gy + gw * 0.66), QPointF(gx + gw * 0.38, gy + gw * 0.60))
                p.drawLine(QPointF(gx + gw * 0.38, gy + gw * 0.60), QPointF(gx + gw * 0.50, gy + gw * 0.66))
                p.drawLine(QPointF(gx + gw * 0.50, gy + gw * 0.66), QPointF(gx + gw * 0.62, gy + gw * 0.60))
                p.drawLine(QPointF(gx + gw * 0.62, gy + gw * 0.60), QPointF(gx + gw * 0.75, gy + gw * 0.66))
                p.setPen(Qt.PenStyle.NoPen)
            else:
                p.setBrush(QColor("#FFFFFF"))
                p.drawEllipse(QPointF(gx + gw * 0.33, gy + gw * 0.42), 2.3, 2.7)
                p.drawEllipse(QPointF(gx + gw * 0.67, gy + gw * 0.42), 2.3, 2.7)
                p.setBrush(QColor("#061B23"))
                p.drawEllipse(QPointF(gx + gw * 0.33 + g["dx"] * 1.0, gy + gw * 0.42 + g["dy"] * 1.0), 1.25, 1.25)
                p.drawEllipse(QPointF(gx + gw * 0.67 + g["dx"] * 1.0, gy + gw * 0.42 + g["dy"] * 1.0), 1.25, 1.25)

        # Floating combo scores (+200..+1600, +250)
        if self._floats:
            ff = QFont("Segoe UI", 8.8)
            ff.setBold(True)
            p.setFont(ff)
            for fl in self._floats:
                c = QColor(fl["color"])
                c.setAlpha(int(255 * max(0.0, min(1.0, fl["ttl"] / fl["max_ttl"]))))
                p.setPen(c)
                p.drawText(QRectF(fl["x"] - 28, fl["y"] - 10, 56, 20), Qt.AlignmentFlag.AlignCenter, fl["text"])

        # Transient banner
        if self._started and not self._paused and not self._game_over and self._banner_ttl > 0.0 and self._banner_text:
            fb = QFont("Segoe UI", 9)
            fb.setBold(True)
            p.setFont(fb)
            brect = QRectF(42, 12, self.width() - 84, 24)
            p.setPen(QPen(QColor("#2ECC71"), 1.2))
            p.setBrush(QColor(11, 47, 58, 224))
            p.drawRoundedRect(brect, 7, 7)
            p.setPen(QColor("#F7DC6F"))
            p.drawText(brect, Qt.AlignmentFlag.AlignCenter, self._banner_text)

        p.setPen(QPen(QColor("#247182"), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(1, 1, self.width() - 2, self.height() - 2)

        if not self._started:
            self._draw_overlay(p, "ПАКМАН", "Enter или Пробел — старт\nСтрелки / WASD — движение")
        elif self._paused:
            self._draw_overlay(p, "ПАУЗА", "Нажмите Esc — продолжить")
        elif self._game_over:
            self._draw_overlay(p, "ИГРА ОКОНЧЕНА", f"Счёт: {_fmt_score(self._score)}\nEnter — играть снова")

        p.end()

    def _draw_overlay(self, p: QPainter, title: str, subtitle: str) -> None:
        p.fillRect(self.rect(), QColor(6, 25, 33, 195))
        box = QRectF(26, self.height() / 2.0 - 54, self.width() - 52, 108)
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
        p.drawText(QRectF(box.left() + 8, box.top() + 48, box.width() - 16, 48), Qt.AlignmentFlag.AlignCenter, subtitle)
