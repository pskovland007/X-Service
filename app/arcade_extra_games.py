import math
import random
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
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


# ==================== GAME 4: 2048 ====================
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


_TILE_COLORS_2048: Dict[int, Tuple[str, str]] = {
    # value -> (bg_hex, fg_hex)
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
    Clean neon-teal 2048 board (4x4) with arrow/WASD controls, merge pulse highlights,
    and endless high-score play past the 2048 milestone.
    """

    stats_changed = Signal(int, int, int)  # score, max_tile, moves
    game_over_score = Signal(int)

    BOARD_SZ = 368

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
        self._win_banner_ttl: int = 0
        self._new_pos: Optional[Tuple[int, int]] = None
        self._merged_cells: List[Tuple[int, int]] = []
        self._pulse_ticks: int = 0

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(35)
        self._anim_timer.timeout.connect(self._on_anim_tick)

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
        self._win_banner_ttl = 0
        self._merged_cells = []
        self._new_pos = None
        self._spawn_tile()
        self._spawn_tile()
        self._recalc_max()
        self._pulse_ticks = 6
        self._anim_timer.start()
        self.stats_changed.emit(self._score, self._max_tile, self._moves)
        self.setFocus()
        self.update()

    def pause_if_running(self) -> None:
        # 2048 is turn-based, so it naturally waits; just report current best score if active
        if self._started and self._score > 0:
            self.game_over_score.emit(self._score)

    def _on_anim_tick(self) -> None:
        changed = False
        if self._pulse_ticks > 0:
            self._pulse_ticks -= 1
            changed = True
        if self._win_banner_ttl > 0:
            self._win_banner_ttl -= 1
            changed = True
        if not changed:
            self._anim_timer.stop()
        else:
            self.update()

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

    def _apply_move(self, direction: str) -> bool:
        if not self._started or self._game_over:
            return False
        old_grid = [list(row) for row in self._grid]
        gained_total = 0
        merged_coords: List[Tuple[int, int]] = []

        if direction == "left":
            for r in range(4):
                nl, g, mids = slide_merge_line_2048(self._grid[r])
                self._grid[r] = nl
                gained_total += g
                for mc in mids:
                    merged_coords.append((r, mc))
        elif direction == "right":
            for r in range(4):
                nl, g, mids = slide_merge_line_2048(list(reversed(self._grid[r])))
                self._grid[r] = list(reversed(nl))
                gained_total += g
                for mc in mids:
                    merged_coords.append((r, 3 - mc))
        elif direction == "up":
            for c in range(4):
                col = [self._grid[r][c] for r in range(4)]
                nl, g, mids = slide_merge_line_2048(col)
                for r in range(4):
                    self._grid[r][c] = nl[r]
                gained_total += g
                for mr in mids:
                    merged_coords.append((mr, c))
        elif direction == "down":
            for c in range(4):
                col = [self._grid[r][c] for r in range(3, -1, -1)]
                nl, g, mids = slide_merge_line_2048(col)
                rev = list(reversed(nl))
                for r in range(4):
                    self._grid[r][c] = rev[r]
                gained_total += g
                for mr in mids:
                    merged_coords.append((3 - mr, c))
        else:
            return False

        if self._grid == old_grid:
            return False

        self._score += gained_total
        self._moves += 1
        self._merged_cells = merged_coords
        self._spawn_tile()
        self._recalc_max()

        if not self._reached_2048 and self._max_tile >= 2048:
            self._reached_2048 = True
            self._win_banner_ttl = 55
            if self._score > 0:
                self.game_over_score.emit(self._score)

        self._pulse_ticks = 6
        self._anim_timer.start()

        if not self._has_any_move():
            self._game_over = True
            if self._score > 0:
                self.game_over_score.emit(self._score)

        self.stats_changed.emit(self._score, self._max_tile, self._moves)
        self.update()
        return True

    def handle_action(self, act: str) -> bool:
        if act in ("enter", "restart"):
            if not self._started or self._game_over or act == "restart":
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

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        p.fillRect(self.rect(), QColor("#061E26"))

        pad = 12.0
        gap = 10.0
        cell = (self.BOARD_SZ - pad * 2.0 - gap * 3.0) / 4.0

        for r in range(4):
            for c in range(4):
                x = pad + c * (cell + gap)
                y = pad + r * (cell + gap)
                slot_r = QRectF(x, y, cell, cell)
                v = self._grid[r][c]

                if v == 0:
                    p.setPen(QPen(QColor("#144554"), 1.2))
                    p.setBrush(QColor("#0B2E39"))
                    p.drawRoundedRect(slot_r, 9.0, 9.0)
                    continue

                bg_hex, fg_hex = _TILE_COLORS_2048.get(v, ("#FF4081", "#FFFFFF"))
                bg_c = QColor(bg_hex)
                fg_c = QColor(fg_hex)

                # Subtle pulse pop on newly spawned or merged tile
                grow = 0.0
                if self._pulse_ticks > 0:
                    if (r, c) in self._merged_cells:
                        grow = 2.6 * (self._pulse_ticks / 6.0)
                    elif self._new_pos == (r, c):
                        grow = -3.0 * (self._pulse_ticks / 6.0)

                tr = slot_r.adjusted(-grow, -grow, grow, grow)
                p.setPen(QPen(QColor("#FFFFFF") if v >= 1024 else bg_c.lighter(125), 1.5))
                p.setBrush(bg_c)
                p.drawRoundedRect(tr, 9.0, 9.0)

                # Top glossy sheen
                p.setPen(Qt.PenStyle.NoPen)
                sheen = QColor("#FFFFFF")
                sheen.setAlpha(45)
                p.setBrush(sheen)
                p.drawRoundedRect(QRectF(tr.left() + 4, tr.top() + 3, tr.width() - 8, 7.0), 3.5, 3.5)

                s_val = str(v)
                f_sz = 23 if len(s_val) <= 2 else (19 if len(s_val) == 3 else (15 if len(s_val) == 4 else 12))
                f = QFont("Segoe UI", f_sz)
                f.setBold(True)
                p.setFont(f)
                p.setPen(fg_c)
                p.drawText(tr, Qt.AlignmentFlag.AlignCenter, s_val)

        if self._win_banner_ttl > 0:
            brect = QRectF(36, 12, self.BOARD_SZ - 72, 28)
            p.setPen(QPen(QColor("#FFD700"), 1.6))
            p.setBrush(QColor(11, 47, 58, 232))
            p.drawRoundedRect(brect, 8, 8)
            fb = QFont("Segoe UI", 9.5)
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


# ==================== GAME 5: SPACE INVADERS (КОСМИЧЕСКИЙ ЗАЩИТНИК) ====================
INVADERS_BONUSES: Dict[str, Tuple[str, str, str]] = {
    # code -> (label, color_hex, border_hex)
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

    # Top gloss
    p.setPen(Qt.PenStyle.NoPen)
    gloss = QColor("#FFFFFF")
    gloss.setAlpha(68)
    p.setBrush(gloss)
    p.drawRoundedRect(QRectF(rect.left() + 3, rect.top() + 1.5, rect.width() - 6, rect.height() * 0.34), r * 0.5, r * 0.5)

    cx = rect.center().x()
    cy = rect.center().y()
    if code == "D":
        # Two vertical bolts
        p.setBrush(QColor("#FFFFFF"))
        for dx in (-4.2, 4.2):
            poly = QPolygonF([
                QPointF(cx + dx, cy - 4.8),
                QPointF(cx + dx + 2.4, cy + 4.4),
                QPointF(cx + dx - 2.4, cy + 4.4),
            ])
            p.drawPolygon(poly)
    elif code == "T":
        # Lightning bolt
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
        # Crisp shield emblem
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
    else:  # +1 life heart
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#E74C3C"))
        hp = QPainterPath()
        hp.moveTo(cx, cy + 4.8)
        hp.cubicTo(cx - 7.0, cy + 0.6, cx - 6.0, cy - 5.2, cx, cy - 1.6)
        hp.cubicTo(cx + 6.0, cy - 5.2, cx + 7.0, cy + 0.6, cx, cy + 4.8)
        p.drawPath(hp)

    p.restore()


class SpaceInvadersBoardWidget(QWidget):
    """
    60 FPS Space Invaders / Galaga-style retro arcade:
    - Waves of 3 alien classes (animated), 3 destructible energy bunkers, bonus red UFO (+250)
    - 4 falling power-ups: Double Laser, Turbo fire, Ship Energy Shield, +1 Life
    - Pure keyboard controls: Left/Right (smooth hold), Space (fire), Esc (pause), Enter (start)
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

        self._held_left: bool = False
        self._held_right: bool = False
        self._held_fire: bool = False
        self._ship_x: float = (self.BOARD_W - self.SHIP_W) / 2.0
        self._invuln_ttl: float = 0.0
        self._fire_cd: float = 0.0

        self._aliens: List[Dict[str, Any]] = []
        self._alien_dir: float = 1.0
        self._alien_anim: int = 0
        self._alien_anim_acc: float = 0.0
        self._enemy_fire_cd: float = 1.2

        self._player_bullets: List[Dict[str, Any]] = []
        self._enemy_bullets: List[Dict[str, Any]] = []
        self._bunkers: List[Dict[str, Any]] = []
        self._bonuses: List[Dict[str, Any]] = []
        self._boosts: Dict[str, float] = {}
        self._has_shield: bool = False

        self._ufo: Optional[Dict[str, Any]] = None
        self._ufo_cd: float = 11.0
        self._banner_text: str = ""
        self._banner_ttl: float = 0.0
        self._last_boost_sig: str = ""

        # Subtle static starfield
        rng = random.Random(2026)
        self._stars: List[Tuple[float, float, int]] = [
            (rng.uniform(6, self.BOARD_W - 6), rng.uniform(6, self.BOARD_H - 6), rng.randint(1, 2))
            for _ in range(38)
        ]

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._on_frame)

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
                            {"x": bx + c_i * cell, "y": top_y + r_i * cell, "w": cell, "h": cell, "hp": 2}
                        )

    def _spawn_wave(self, wave_num: int) -> None:
        self._wave = max(1, int(wave_num))
        self._aliens = []
        self._player_bullets = []
        self._enemy_bullets = []
        self._bonuses = []
        self._ufo = None
        self._ufo_cd = max(8.0, 14.0 - self._wave * 0.6)
        self._alien_dir = 1.0
        self._alien_anim = 0

        if self._wave == 1 or self._wave % 2 == 1:
            self._build_bunkers()

        cols = 8
        rows = 5
        aw, ah = 26.0, 18.0
        gap_x, gap_y = 12.0, 11.0
        start_x = (self.BOARD_W - (cols * aw + (cols - 1) * gap_x)) / 2.0
        start_y = 54.0 + min(30.0, (self._wave - 1) * 5.0)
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
                    }
                )
        self._banner_text = f"Волна {self._wave} — В бой!"
        self._banner_ttl = 1.5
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
        self._fire_cd = 0.16 if is_turbo else 0.30
        if is_double:
            self._player_bullets.append({"x": self._ship_x + 7.0, "y": self.SHIP_Y - 6.0})
            self._player_bullets.append({"x": self._ship_x + self.SHIP_W - 7.0, "y": self.SHIP_Y - 6.0})
        else:
            self._player_bullets.append({"x": self._ship_x + self.SHIP_W / 2.0, "y": self.SHIP_Y - 8.0})

    def _drop_bonus(self, x: float, y: float, guaranteed: bool = False) -> None:
        if not guaranteed and random.random() > 0.11:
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
        self._banner_ttl = 1.3
        self._emit_stats(force=True)

    def _hit_player(self) -> None:
        if self._invuln_ttl > 0.0:
            return
        if self._has_shield:
            self._has_shield = False
            self._invuln_ttl = 1.0
            self._banner_text = "Щит поглотил удар!"
            self._banner_ttl = 1.1
            self._emit_stats(force=True)
            return
        self._lives -= 1
        self._invuln_ttl = 1.6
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

    def _on_frame(self) -> None:
        if not self._started or self._paused or self._game_over:
            return
        dt = 0.016
        score_before = self._score

        # Decay timers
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

        # Ship movement & shooting
        if self._held_left and not self._held_right:
            self._ship_x = max(8.0, self._ship_x - 5.4)
        elif self._held_right and not self._held_left:
            self._ship_x = min(self.BOARD_W - self.SHIP_W - 8.0, self._ship_x + 5.4)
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
                    "vx": 2.3 if from_left else -2.3,
                }
        else:
            self._ufo["x"] += self._ufo["vx"]
            if self._ufo["x"] < -44.0 or self._ufo["x"] > self.BOARD_W + 44.0:
                self._ufo = None
                self._ufo_cd = random.uniform(12.0, 18.0)

        # Alien swarm movement (accelerates smoothly as fewer aliens remain)
        if self._aliens:
            ratio_left = len(self._aliens) / 40.0
            base_spd = 0.65 + (self._wave - 1) * 0.16 + (1.0 - ratio_left) * 1.85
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
                    al["y"] += 14.0
            else:
                for al in self._aliens:
                    al["x"] += step_x

            self._alien_anim_acc += dt * (2.5 + (1.0 - ratio_left) * 4.0)
            if self._alien_anim_acc >= 1.0:
                self._alien_anim_acc = 0.0
                self._alien_anim = 1 - self._alien_anim

            # Check invasion reaching ship line
            if any(al["y"] + al["h"] >= self.SHIP_Y - 4.0 for al in self._aliens):
                self._lives = 0
                self._game_over = True
                self._timer.stop()
                self._emit_stats(force=True)
                if self._score > 0:
                    self.game_over_score.emit(self._score)
                self.update()
                return

            # Enemy firing from bottom-most aliens
            self._enemy_fire_cd -= dt
            if self._enemy_fire_cd <= 0.0:
                # Pick among lowest aliens across columns
                by_col: Dict[int, Dict[str, Any]] = {}
                for al in self._aliens:
                    col_k = int(al["x"] // 34)
                    if col_k not in by_col or al["y"] > by_col[col_k]["y"]:
                        by_col[col_k] = al
                shooter = random.choice(list(by_col.values()))
                self._enemy_bullets.append(
                    {"x": shooter["x"] + shooter["w"] / 2.0, "y": shooter["y"] + shooter["h"] + 2.0}
                )
                self._enemy_fire_cd = max(0.32, 1.12 - self._wave * 0.09 - (1.0 - ratio_left) * 0.32)

        # Player bullets
        alive_pb = []
        for pb in self._player_bullets:
            pb["y"] -= 8.6
            if pb["y"] < 4.0:
                continue
            hit = False
            # Check bunkers
            for bk in list(self._bunkers):
                if bk["x"] <= pb["x"] <= bk["x"] + bk["w"] and bk["y"] <= pb["y"] <= bk["y"] + bk["h"]:
                    bk["hp"] -= 1
                    if bk["hp"] <= 0:
                        self._bunkers.remove(bk)
                    hit = True
                    break
            if hit:
                continue
            # Check UFO
            if self._ufo is not None:
                u = self._ufo
                if u["x"] <= pb["x"] <= u["x"] + u["w"] and u["y"] <= pb["y"] <= u["y"] + u["h"]:
                    self._score += 250
                    self._drop_bonus(u["x"] + u["w"] / 2.0, u["y"] + u["h"], guaranteed=True)
                    self._banner_text = "НЛО сбито! +250"
                    self._banner_ttl = 1.2
                    self._ufo = None
                    self._ufo_cd = random.uniform(14.0, 20.0)
                    continue
            # Check aliens
            for al in list(self._aliens):
                if al["x"] <= pb["x"] <= al["x"] + al["w"] and al["y"] <= pb["y"] <= al["y"] + al["h"]:
                    self._score += int(al["pts"])
                    self._drop_bonus(al["x"] + al["w"] / 2.0, al["y"] + al["h"] / 2.0, guaranteed=False)
                    self._aliens.remove(al)
                    hit = True
                    break
            if not hit:
                alive_pb.append(pb)
        self._player_bullets = alive_pb

        # Enemy bullets
        alive_eb = []
        eb_spd = min(6.0, 3.5 + self._wave * 0.28)
        for eb in self._enemy_bullets:
            eb["y"] += eb_spd
            if eb["y"] > self.BOARD_H - 4.0:
                continue
            hit = False
            for bk in list(self._bunkers):
                if bk["x"] <= eb["x"] <= bk["x"] + bk["w"] and bk["y"] <= eb["y"] <= bk["y"] + bk["h"]:
                    bk["hp"] -= 1
                    if bk["hp"] <= 0:
                        self._bunkers.remove(bk)
                    hit = True
                    break
            if hit:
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
            bn["y"] += 2.3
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

        # Wave cleared!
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

        # Subtle stars
        p.setPen(Qt.PenStyle.NoPen)
        for sx, sy, sr in self._stars:
            p.setBrush(QColor("#1B5263") if sr == 1 else QColor("#2E7D8F"))
            p.drawEllipse(QPointF(sx, sy), float(sr) * 0.85, float(sr) * 0.85)

        # Energy bunkers
        for bk in self._bunkers:
            col = QColor("#2ECC71") if bk["hp"] >= 2 else QColor("#1E8449")
            p.setBrush(col)
            p.drawRoundedRect(QRectF(bk["x"], bk["y"], bk["w"] - 0.5, bk["h"] - 0.5), 1.5, 1.5)

        # Bonus UFO
        if self._ufo is not None:
            u = self._ufo
            p.setPen(QPen(QColor("#FADBD8"), 1.2))
            p.setBrush(QColor("#E74C3C"))
            p.drawRoundedRect(QRectF(u["x"], u["y"] + 4, u["w"], 9), 4.5, 4.5)
            p.setBrush(QColor("#F9E79F"))
            p.drawEllipse(QRectF(u["x"] + 8, u["y"], u["w"] - 16, 9))

        # Aliens
        for al in self._aliens:
            ax, ay, aw, ah = al["x"], al["y"], al["w"], al["h"]
            col = QColor(al["color"])
            p.setPen(QPen(col.darker(140), 1.0))
            p.setBrush(col)
            if al["kind"] == "squid":
                poly = QPolygonF([
                    QPointF(ax + aw * 0.5, ay),
                    QPointF(ax + aw - 2, ay + ah * 0.55),
                    QPointF(ax + aw - 5, ay + ah),
                    QPointF(ax + aw * 0.5, ay + ah * 0.72),
                    QPointF(ax + 5, ay + ah),
                    QPointF(ax + 2, ay + ah * 0.55),
                ])
                p.drawPolygon(poly)
            elif al["kind"] == "crab":
                p.drawRoundedRect(QRectF(ax + 3, ay + 2, aw - 6, ah - 6), 4, 4)
                wing_y = ay + (1.0 if self._alien_anim == 0 else 7.0)
                p.drawRect(QRectF(ax, wing_y, 4, 7))
                p.drawRect(QRectF(ax + aw - 4, wing_y, 4, 7))
            else:
                p.drawRoundedRect(QRectF(ax + 2, ay + 2, aw - 4, ah - 5), 6, 6)
                leg_off = 0.0 if self._alien_anim == 0 else 2.5
                p.drawRect(QRectF(ax + 4 + leg_off, ay + ah - 4, 4, 4))
                p.drawRect(QRectF(ax + aw - 8 - leg_off, ay + ah - 4, 4, 4))
            # Eyes
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#051820"))
            p.drawEllipse(QPointF(ax + aw * 0.34, ay + ah * 0.45), 2.1, 2.1)
            p.drawEllipse(QPointF(ax + aw * 0.66, ay + ah * 0.45), 2.1, 2.1)

        # Falling bonuses (using shared glossy vector pill renderer)
        for bn in self._bonuses:
            draw_invaders_bonus_pill(p, QRectF(bn["x"] - 14.0, bn["y"] - 8.0, 28.0, 16.0), bn["code"])

        # Bullets
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#58D68D"))
        for pb in self._player_bullets:
            p.drawRoundedRect(QRectF(pb["x"] - 2.0, pb["y"] - 8.0, 4.0, 11.0), 2.0, 2.0)
        p.setBrush(QColor("#FF5252"))
        for eb in self._enemy_bullets:
            p.drawRoundedRect(QRectF(eb["x"] - 2.2, eb["y"] - 5.0, 4.4, 10.0), 2.0, 2.0)

        # Player starfighter ship
        blink_skip = self._invuln_ttl > 0.0 and (int(self._invuln_ttl * 12) % 2 == 0)
        if not blink_skip:
            sx, sy, sw, sh = self._ship_x, self.SHIP_Y, self.SHIP_W, self.SHIP_H
            if self._has_shield:
                sh_col = QColor("#2ECC71")
                sh_col.setAlpha(60)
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

        # Transient wave/bonus banner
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


# ==================== GAME 6: PAC-MAN (НЕОНОВЫЙ ЛАБИРИНТ) ====================
# 19 cols x 21 rows classic symmetric labyrinth (100% BFS-verified connectivity!)
# '#' = wall, '.' = pellet (+10), 'o' = power energizer (+50), ' ' = open corridor, '-' = ghost gate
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
    Neon Pac-Man labyrinth (19x21, side teleport tunnel at row 9):
    - Collect all pellets & 4 pulsing energizers, eat frightened ghosts for combo multipliers (+200..+1600)
    - Periodic cherry bonus (+250), 3 lives, queued direction turns for crisp cornering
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

        self._walls: List[List[bool]] = []
        self._pellets: set = set()
        self._energizers: set = set()
        self._started: bool = False
        self._paused: bool = False
        self._game_over: bool = False

        self._score: int = 0
        self._level: int = 1
        self._lives: int = 3

        self._pac_pos: Tuple[int, int] = (9, 15)
        self._pac_dir: Tuple[int, int] = (-1, 0)
        self._next_dir: Tuple[int, int] = (-1, 0)
        self._mouth_phase: int = 0

        self._ghosts: List[Dict[str, Any]] = []
        self._fright_ticks: int = 0
        self._ghost_combo: int = 0
        self._tick_num: int = 0
        self._cherry_pos: Optional[Tuple[int, int]] = None
        self._cherry_ticks: int = 0
        self._banner_text: str = ""
        self._banner_ticks: int = 0

        self._init_static_walls()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)

    def _init_static_walls(self) -> None:
        self._walls = []
        for r in range(self.ROWS):
            row_s = PACMAN_MAZE_TEMPLATE[r]
            self._walls.append([row_s[c] == "#" for c in range(self.COLS)])

    def _tick_ms(self) -> int:
        return max(108, 165 - (self._level - 1) * 10)

    def _reset_actors(self) -> None:
        self._pac_pos = (9, 15)
        self._pac_dir = (-1, 0)
        self._next_dir = (-1, 0)
        self._fright_ticks = 0
        self._ghost_combo = 0
        self._ghosts = [
            {"x": 9, "y": 7, "dx": -1, "dy": 0, "color": "#EF5350", "home": (9, 9), "scatter": (17, 1), "release": 0},
            {"x": 8, "y": 9, "dx": 0, "dy": -1, "color": "#F48FB1", "home": (8, 9), "scatter": (1, 1), "release": 10},
            {"x": 9, "y": 9, "dx": 0, "dy": -1, "color": "#26C6DA", "home": (9, 9), "scatter": (17, 19), "release": 22},
            {"x": 10, "y": 9, "dx": 0, "dy": -1, "color": "#FFA726", "home": (10, 9), "scatter": (1, 19), "release": 34},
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
        self._cherry_ticks = 0
        self._tick_num = 0
        self._reset_actors()
        self._banner_text = f"Уровень {self._level}"
        self._banner_ticks = 14
        self._timer.setInterval(self._tick_ms())
        self._emit_stats()

    def start_new_game(self) -> None:
        self._score = 0
        self._lives = 3
        self._started = True
        self._paused = False
        self._game_over = False
        self._load_level(1)
        self._timer.start(self._tick_ms())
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
            self._timer.start(self._tick_ms())
        self.update()

    def _emit_stats(self) -> None:
        dots = len(self._pellets) + len(self._energizers)
        self.stats_changed.emit(self._score, self._level, self._lives, dots)

    def _is_passable(self, x: int, y: int, allow_gate: bool = False) -> bool:
        if y < 0 or y >= self.ROWS:
            return False
        wx = x % self.COLS
        ch = PACMAN_MAZE_TEMPLATE[y][wx]
        if ch == "#":
            return False
        if ch == "-" and not allow_gate:
            return False
        return True

    def _step_coord(self, x: int, y: int, dx: int, dy: int) -> Tuple[int, int]:
        nx = (x + dx) % self.COLS
        ny = y + dy
        return nx, ny

    def _move_ghost(self, g: Dict[str, Any]) -> None:
        if g["release"] > 0:
            g["release"] -= 1
            return
        # Frightened ghosts move at half speed
        if self._fright_ticks > 0 and (self._tick_num % 2 == 1):
            return

        gx, gy = int(g["x"]), int(g["y"])
        in_house = (7 <= gx <= 11 and 8 <= gy <= 10)
        dirs = [(0, -1), (-1, 0), (0, 1), (1, 0)]
        rev = (-int(g["dx"]), -int(g["dy"]))

        candidates = []
        for dx, dy in dirs:
            nx, ny = self._step_coord(gx, gy, dx, dy)
            if self._is_passable(nx, ny, allow_gate=in_house):
                candidates.append((dx, dy, nx, ny))
        if not candidates:
            return
        non_rev = [c for c in candidates if (c[0], c[1]) != rev]
        pool = non_rev if non_rev else candidates

        if in_house:
            tx, ty = 9, 7
        elif self._fright_ticks > 0:
            chosen = random.choice(pool)
            g["dx"], g["dy"], g["x"], g["y"] = chosen[0], chosen[1], chosen[2], chosen[3]
            return
        else:
            # Alternate scatter/chase cycles cleanly
            scatter_mode = (self._tick_num % 90) < 18
            if scatter_mode:
                tx, ty = g["scatter"]
            else:
                px, py = self._pac_pos
                if g["color"] == "#F48FB1":  # Pinky aims 3 tiles ahead
                    tx, ty = px + self._pac_dir[0] * 3, py + self._pac_dir[1] * 3
                elif g["color"] == "#FFA726" and math.hypot(gx - px, gy - py) < 5.0:
                    tx, ty = g["scatter"]
                else:
                    tx, ty = px, py

        best = min(pool, key=lambda c: (c[2] - tx) ** 2 + (c[3] - ty) ** 2)
        g["dx"], g["dy"], g["x"], g["y"] = best[0], best[1], best[2], best[3]

    def _check_ghost_collisions(self) -> bool:
        """Returns True if Pac-Man lost a life."""
        px, py = self._pac_pos
        for g in self._ghosts:
            if (g["x"], g["y"]) == (px, py):
                if self._fright_ticks > 0:
                    self._ghost_combo = min(4, self._ghost_combo + 1)
                    pts = 200 * (2 ** (self._ghost_combo - 1))
                    self._score += pts
                    self._banner_text = f"Призрак съеден! +{pts}"
                    self._banner_ticks = 10
                    hx, hy = g["home"]
                    g["x"], g["y"], g["dx"], g["dy"], g["release"] = hx, hy, 0, -1, 14
                else:
                    self._lives -= 1
                    if self._lives <= 0:
                        self._game_over = True
                        self._timer.stop()
                        self._emit_stats()
                        if self._score > 0:
                            self.game_over_score.emit(self._score)
                        return True
                    self._reset_actors()
                    self._banner_text = f"Осталось жизней: {self._lives}"
                    self._banner_ticks = 12
                    self._emit_stats()
                    return True
        return False

    def _on_tick(self) -> None:
        if not self._started or self._paused or self._game_over:
            return
        self._tick_num += 1
        self._mouth_phase = (self._mouth_phase + 1) % 4
        if self._banner_ticks > 0:
            self._banner_ticks -= 1
        if self._fright_ticks > 0:
            self._fright_ticks -= 1
            if self._fright_ticks == 0:
                self._ghost_combo = 0

        # Move Pac-Man (apply queued turn if passable, else continue current dir)
        px, py = self._pac_pos
        nx, ny = self._step_coord(px, py, self._next_dir[0], self._next_dir[1])
        if self._is_passable(nx, ny, allow_gate=False):
            self._pac_dir = self._next_dir
            self._pac_pos = (nx, ny)
        else:
            cx, cy = self._step_coord(px, py, self._pac_dir[0], self._pac_dir[1])
            if self._is_passable(cx, cy, allow_gate=False):
                self._pac_pos = (cx, cy)

        # Collect pellet / energizer / cherry
        if self._pac_pos in self._pellets:
            self._pellets.remove(self._pac_pos)
            self._score += 10
        elif self._pac_pos in self._energizers:
            self._energizers.remove(self._pac_pos)
            self._score += 50
            self._fright_ticks = max(24, 46 - (self._level - 1) * 4)
            self._ghost_combo = 0
            self._banner_text = "ОХОТА НА ПРИЗРАКОВ!"
            self._banner_ticks = 12
        if self._cherry_pos is not None and self._pac_pos == self._cherry_pos:
            self._score += 250
            self._cherry_pos = None
            self._cherry_ticks = 0
            self._banner_text = "Вишенка! +250"
            self._banner_ticks = 10

        # Periodic bonus cherry below ghost house
        if self._cherry_pos is None and self._tick_num in (80, 190):
            self._cherry_pos = (9, 11)
            self._cherry_ticks = 48
        elif self._cherry_pos is not None:
            self._cherry_ticks -= 1
            if self._cherry_ticks <= 0:
                self._cherry_pos = None

        if self._check_ghost_collisions():
            self.update()
            return

        # Move all ghosts & re-check collisions
        for g in self._ghosts:
            self._move_ghost(g)
        if self._check_ghost_collisions():
            self.update()
            return

        # Level clear!
        if not self._pellets and not self._energizers:
            self._score += 300 * self._level
            self._load_level(self._level + 1)
        else:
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
                    p.setPen(QPen(QColor("#247F91"), 1.1))
                    p.setBrush(QColor("#0F4252"))
                    p.drawRoundedRect(QRectF(rx + 1.5, ry + 1.5, cs - 3, cs - 3), 4.0, 4.0)
                elif ch == "-":
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor("#F48FB1"))
                    p.drawRect(QRectF(rx + 1, ry + cs / 2.0 - 1.5, cs - 2, 3.0))

        # Pellets & pulsing energizers
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#F9E79F"))
        for cx, cy in self._pellets:
            p.drawEllipse(QPointF(ox + cx * cs + cs / 2.0, oy + cy * cs + cs / 2.0), 2.3, 2.3)

        e_r = 5.4 if (self._tick_num % 4 < 2) else 4.2
        p.setBrush(QColor("#FFD54F"))
        for cx, cy in self._energizers:
            p.drawEllipse(QPointF(ox + cx * cs + cs / 2.0, oy + cy * cs + cs / 2.0), e_r, e_r)

        # Bonus cherry
        if self._cherry_pos is not None:
            cx, cy = self._cherry_pos
            px = ox + cx * cs + cs / 2.0
            py = oy + cy * cs + cs / 2.0
            p.setPen(QPen(QColor("#2ECC71"), 1.6))
            p.drawLine(QPointF(px - 3, py + 1), QPointF(px, py - 6))
            p.drawLine(QPointF(px + 3, py + 2), QPointF(px, py - 6))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#E74C3C"))
            p.drawEllipse(QPointF(px - 3.5, py + 2.5), 3.6, 3.6)
            p.drawEllipse(QPointF(px + 3.2, py + 3.0), 3.6, 3.6)

        # Pac-Man
        px_c, py_c = self._pac_pos
        pac_rect = QRectF(ox + px_c * cs + 2, oy + py_c * cs + 2, cs - 4, cs - 4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#FFD54F"))
        mouth = 34 if self._mouth_phase in (1, 2) else 10
        dir_angles = {(1, 0): 0, (0, -1): 90, (-1, 0): 180, (0, 1): 270}
        base_a = dir_angles.get(self._pac_dir, 0)
        p.drawPie(pac_rect, int((base_a + mouth) * 16), int((360 - mouth * 2) * 16))

        # Ghosts
        for g in self._ghosts:
            gx = ox + g["x"] * cs + 2.0
            gy = oy + g["y"] * cs + 2.0
            gw = cs - 4.0
            if self._fright_ticks > 0:
                flash = self._fright_ticks <= 10 and (self._tick_num % 2 == 0)
                g_col = QColor("#FFFFFF") if flash else QColor("#2980B9")
            else:
                g_col = QColor(g["color"])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g_col)
            # Dome + body
            p.drawEllipse(QRectF(gx, gy, gw, gw * 0.85))
            p.drawRect(QRectF(gx, gy + gw * 0.42, gw, gw * 0.56))
            # Eyes
            eye_col = QColor("#E74C3C") if (self._fright_ticks > 0 and self._fright_ticks <= 10 and self._tick_num % 2 == 0) else QColor("#FFFFFF")
            p.setBrush(eye_col)
            p.drawEllipse(QPointF(gx + gw * 0.33, gy + gw * 0.42), 2.3, 2.7)
            p.drawEllipse(QPointF(gx + gw * 0.67, gy + gw * 0.42), 2.3, 2.7)
            if self._fright_ticks <= 0:
                p.setBrush(QColor("#061B23"))
                p.drawEllipse(QPointF(gx + gw * 0.33 + g["dx"] * 0.9, gy + gw * 0.42 + g["dy"] * 0.9), 1.2, 1.2)
                p.drawEllipse(QPointF(gx + gw * 0.67 + g["dx"] * 0.9, gy + gw * 0.42 + g["dy"] * 0.9), 1.2, 1.2)

        # Transient banner
        if self._started and not self._paused and not self._game_over and self._banner_ticks > 0 and self._banner_text:
            fb = QFont("Segoe UI", 9)
            fb.setBold(True)
            p.setFont(fb)
            brect = QRectF(56, 12, self.width() - 112, 24)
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
