import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QDate, QPoint, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import CacheDB, is_individual_client
from app.config import AppConfig
from app.themes import get_theme_palette
from app.paths import get_typo_order_dir
from app.typo_data import (
    TYPO_CATEGORIES,
    TYPO_DEADLINE_PRESETS,
    TYPO_STATUS_LABELS,
    TYPO_STATUS_STYLE,
    calc_order_total,
    format_file_size,
    format_order_works_summary,
    format_rub,
    inspect_typo_file,
    is_order_deadline_unconfirmed,
    normalize_typo_status,
    parse_json_list,
    sanitize_typo_filename,
)
from app.widgets import FL_DISPLAY, FlowLayout, LiveSearchBox, ThemedCalendarWidget, make_gear_icon

_PRIMARY_BTN_QSS = (
    "QPushButton { background-color: #198744; border: 1px solid #145A32; border-radius: 6px; "
    "color: #FFFFFF; font-weight: 700; padding: 0px 14px; }"
    "QPushButton:hover { background-color: #145A32; }"
    "QPushButton:pressed { background-color: #0E4325; }"
    "QPushButton:disabled { background-color: #A9DFBF; border-color: #82E0AA; color: #FFFFFF; }"
)
_BLUE_BTN_QSS = (
    "QPushButton { background-color: #EBF5FB; border: 1px solid #85C1E9; border-radius: 6px; "
    "color: #1B4F72; font-weight: 600; padding: 0px 10px; }"
    "QPushButton:hover { background-color: #D6EAF8; }"
)
_SECONDARY_BTN_QSS = (
    "QPushButton { background-color: #FFFFFF; border: 1px solid #C8D6CE; border-radius: 6px; "
    "color: #2C3E50; font-weight: 600; padding: 0px 10px; }"
    "QPushButton:hover { background-color: #F2F7F4; border-color: #95B8A2; }"
    "QPushButton:disabled { background-color: #F7F9F8; color: #A6B2AC; border-color: #E0E7E3; }"
)


# ==================== CRISP VECTOR ICONS (WIN 7 & WIN 11 SAFE) ====================
def _make_clock_pixmap(color_hex: str = "#FFFFFF", size: int = 14) -> QPixmap:
    S = size * 2
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(color_hex), 2.4)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(3.0, 3.0, S - 6.0, S - 6.0))
    c = S / 2.0
    p.drawLine(QPointF(c, c), QPointF(c, c - S * 0.25))
    p.drawLine(QPointF(c, c), QPointF(c + S * 0.20, c + S * 0.08))
    p.end()
    return pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)


def _make_calendar_icon(color_hex: str = "#1B4F72", size: int = 13) -> QIcon:
    S = size * 2
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    col = QColor(color_hex)
    p.setPen(QPen(col, 2.2))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(3.0, 6.0, S - 6.0, S - 9.0), 3.0, 3.0)
    p.setBrush(col)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRect(QRectF(4.0, 7.0, S - 8.0, 5.0))
    p.setPen(QPen(col, 2.4))
    p.drawLine(QPointF(8.0, 3.0), QPointF(8.0, 8.0))
    p.drawLine(QPointF(S - 8.0, 3.0), QPointF(S - 8.0, 8.0))
    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def _make_bolt_icon(color_hex: str = "#FFFFFF", size: int = 18) -> QIcon:
    S = size * 2
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color_hex))
    poly = QPolygonF(
        [
            QPointF(S * 0.58, S * 0.08),
            QPointF(S * 0.22, S * 0.54),
            QPointF(S * 0.48, S * 0.54),
            QPointF(S * 0.38, S * 0.92),
            QPointF(S * 0.78, S * 0.44),
            QPointF(S * 0.52, S * 0.44),
        ]
    )
    p.drawPolygon(poly)
    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def _make_check_icon(color_hex: str = "#FFFFFF", size: int = 18) -> QIcon:
    S = size * 2
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(color_hex), 4.0)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.drawLine(QPointF(S * 0.18, S * 0.54), QPointF(S * 0.42, S * 0.78))
    p.drawLine(QPointF(S * 0.42, S * 0.78), QPointF(S * 0.84, S * 0.26))
    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def _make_backspace_icon(color_hex: str = "#566573", size: int = 14) -> QIcon:
    S = size * 2
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    col = QColor(color_hex)
    pen = QPen(col, 2.2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    path = QPainterPath()
    path.moveTo(S * 0.30, S * 0.22)
    path.lineTo(S * 0.90, S * 0.22)
    path.lineTo(S * 0.90, S * 0.78)
    path.lineTo(S * 0.30, S * 0.78)
    path.lineTo(S * 0.10, S * 0.50)
    path.closeSubpath()
    p.drawPath(path)
    p.drawLine(QPointF(S * 0.48, S * 0.38), QPointF(S * 0.72, S * 0.62))
    p.drawLine(QPointF(S * 0.72, S * 0.38), QPointF(S * 0.48, S * 0.62))
    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))



def _make_flame_pixmap(size: int = 14) -> QPixmap:
    """Crisp color vector flame icon (🔥 lookalike on both Windows 7 and Windows 11 — zero tofu!)."""
    S = size * 2
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)

    # Outer orange-red flame
    outer = QPainterPath()
    outer.moveTo(S * 0.50, S * 0.06)
    outer.cubicTo(S * 0.72, S * 0.28, S * 0.90, S * 0.48, S * 0.84, S * 0.70)
    outer.cubicTo(S * 0.79, S * 0.88, S * 0.65, S * 0.95, S * 0.50, S * 0.95)
    outer.cubicTo(S * 0.31, S * 0.95, S * 0.16, S * 0.84, S * 0.16, S * 0.66)
    outer.cubicTo(S * 0.16, S * 0.50, S * 0.26, S * 0.36, S * 0.34, S * 0.28)
    outer.cubicTo(S * 0.33, S * 0.40, S * 0.40, S * 0.44, S * 0.42, S * 0.34)
    outer.cubicTo(S * 0.45, S * 0.22, S * 0.48, S * 0.14, S * 0.50, S * 0.06)
    outer.closeSubpath()
    p.setBrush(QColor("#E74C3C"))
    p.drawPath(outer)

    # Mid orange body
    mid = QPainterPath()
    mid.moveTo(S * 0.50, S * 0.28)
    mid.cubicTo(S * 0.68, S * 0.46, S * 0.76, S * 0.60, S * 0.72, S * 0.75)
    mid.cubicTo(S * 0.68, S * 0.88, S * 0.59, S * 0.93, S * 0.50, S * 0.93)
    mid.cubicTo(S * 0.38, S * 0.93, S * 0.27, S * 0.84, S * 0.28, S * 0.70)
    mid.cubicTo(S * 0.29, S * 0.56, S * 0.41, S * 0.42, S * 0.50, S * 0.28)
    mid.closeSubpath()
    p.setBrush(QColor("#F39C12"))
    p.drawPath(mid)

    # Inner bright yellow core
    inner = QPainterPath()
    inner.moveTo(S * 0.50, S * 0.52)
    inner.cubicTo(S * 0.61, S * 0.64, S * 0.64, S * 0.76, S * 0.59, S * 0.85)
    inner.cubicTo(S * 0.56, S * 0.90, S * 0.53, S * 0.92, S * 0.50, S * 0.92)
    inner.cubicTo(S * 0.43, S * 0.92, S * 0.37, S * 0.85, S * 0.38, S * 0.75)
    inner.cubicTo(S * 0.39, S * 0.66, S * 0.45, S * 0.58, S * 0.50, S * 0.52)
    inner.closeSubpath()
    p.setBrush(QColor("#F9E79F"))
    p.drawPath(inner)

    p.end()
    return pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)

def _open_local_path(path_str: str) -> None:
    p = Path(path_str)
    if not p.exists():
        return
    if sys.platform.startswith("win"):
        try:
            os.startfile(str(p))
            return
        except Exception:
            pass
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))


def _reveal_local_path(path_str: str) -> None:
    p = Path(path_str)
    if not p.exists():
        return
    if sys.platform.startswith("win"):
        try:
            subprocess.Popen(["explorer", "/select,", str(p)])
            return
        except Exception:
            pass
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.parent if p.is_file() else p)))


def _resolve_order_folder(order: Optional[Dict[str, Any]], fallback_uid: str = "", create: bool = True) -> Path:
    if isinstance(order, dict) and order:
        ouid = str(order.get("order_uid") or fallback_uid or "order")
        onum = int(order.get("order_num") or 0)
        for f in parse_json_list(order.get("files_json")):
            lp = str(f.get("local_path") or "").strip()
            if lp and Path(lp).is_file():
                par = Path(lp).parent
                if not par.name.startswith("_черновик_"):
                    return par
        return get_typo_order_dir(
            ouid,
            order_num=onum,
            client=str(order.get("client") or ""),
            phone=str(order.get("phone") or ""),
            created_at=str(order.get("created_at") or ""),
            create=create,
        )
    return get_typo_order_dir(fallback_uid or "order", create=create)


def _copy_file_into_order_dir(
    src_path: str,
    order_uid: str,
    dest_dir: Optional[Path] = None,
) -> Optional[Tuple[Path, str, int]]:
    src = Path(src_path)
    if not src.exists() or not src.is_file():
        return None
    target_dir = dest_dir if dest_dir is not None else get_typo_order_dir(order_uid)
    target_dir.mkdir(parents=True, exist_ok=True)
    clean_name = sanitize_typo_filename(src.name)
    if src.parent.resolve() == target_dir.resolve():
        return src, src.name, int(src.stat().st_size)

    target = target_dir / clean_name
    if target.exists():
        stem = target.stem
        suf = target.suffix
        target = target_dir / f"{stem}_{uuid.uuid4().hex[:5]}{suf}"
    shutil.copy2(src, target)
    return target, clean_name, int(target.stat().st_size)


def _relocate_draft_files_to_final_dir(
    files: List[Dict[str, Any]],
    final_dir: Path,
) -> List[Dict[str, Any]]:
    final_dir.mkdir(parents=True, exist_ok=True)
    dirs_to_cleanup: Set[Path] = set()
    updated: List[Dict[str, Any]] = []
    for f in files:
        fc = dict(f)
        lp = str(fc.get("local_path") or "").strip()
        if lp:
            src = Path(lp)
            if src.is_file():
                try:
                    if src.parent.resolve() != final_dir.resolve() and src.parent.name.startswith("_черновик_"):
                        dest = final_dir / src.name
                        if dest.exists():
                            dest = final_dir / f"{src.stem}_{uuid.uuid4().hex[:5]}{src.suffix}"
                        old_parent = src.parent
                        shutil.move(str(src), str(dest))
                        fc["local_path"] = str(dest)
                        dirs_to_cleanup.add(old_parent)
                except Exception:
                    pass
        updated.append(fc)

    for d in dirs_to_cleanup:
        try:
            if d.is_dir() and not any(d.iterdir()):
                d.rmdir()
        except Exception:
            pass
    return updated


def _parse_created_date(created_at: str) -> Optional[date]:
    m = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{2,4})", str(created_at or ""))
    if not m:
        return None
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if y < 100:
        y += 2000
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def _normalize_deadline_for_storage(raw_text: str, ref_date: Optional[date] = None) -> str:
    """Converts relative words ('Сегодня к 18:00', 'Завтра к 00:05') into concrete dd.MM.yyyy dates on save."""
    raw = str(raw_text or "").strip()
    if not raw:
        return ""
    anchor = ref_date or date.today()
    m_rel = re.match(r"^(послезавтра|завтра|сегодня|вчера)(?:\s+(.*))?$", raw, flags=re.IGNORECASE)
    if m_rel:
        kw = m_rel.group(1).lower()
        rest = str(m_rel.group(2) or "").strip()
        offs = {"вчера": -1, "сегодня": 0, "завтра": 1, "послезавтра": 2}[kw]
        tgt = anchor + timedelta(days=offs)
        d_str = f"{tgt.day:02d}.{tgt.month:02d}.{tgt.year:04d}"
        return f"{d_str} {rest}".strip()
    return raw


def _resolve_live_deadline_parts(
    raw_text: str,
    created_at: str = "",
    today: Optional[date] = None,
) -> Tuple[str, str]:
    """
    Resolves deadline text dynamically relative to `today`:
      - Yesterday's 'Завтра к 00:05' becomes ('Сегодня', 'к 00:05') today!
      - Concrete '05.12.2026 к 12:00' renders as 'Завтра', 'Сегодня', 'Вчера', or '05.12'.
    """
    raw = str(raw_text or "").strip()
    if not raw:
        return "", ""
    cur_today = today or date.today()
    anchor = _parse_created_date(created_at) or cur_today

    target_d: Optional[date] = None
    rest = ""

    # 1. Explicit full date: dd.MM.yyyy [к HH:MM]
    m_full = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{2,4})(?:\s+(.*))?$", raw)
    if m_full:
        dd, mm, yy = int(m_full.group(1)), int(m_full.group(2)), int(m_full.group(3))
        if yy < 100:
            yy += 2000
        try:
            target_d = date(yy, mm, dd)
            rest = str(m_full.group(4) or "").strip()
        except ValueError:
            target_d = None

    # 2. Explicit short date: dd.MM [к HH:MM]
    if target_d is None:
        m_short = re.match(r"^(\d{1,2})\.(\d{1,2})(?!\.\d)(?:\s+(.*))?$", raw)
        if m_short:
            dd, mm = int(m_short.group(1)), int(m_short.group(2))
            yy = anchor.year
            if anchor.month == 12 and mm == 1:
                yy += 1
            elif anchor.month == 1 and mm == 12:
                yy -= 1
            try:
                target_d = date(yy, mm, dd)
                rest = str(m_short.group(3) or "").strip()
            except ValueError:
                target_d = None

    # 3. Legacy relative wording ('Завтра к 00:05', 'Сегодня к 14:00') anchored to order created_at!
    if target_d is None:
        m_rel = re.match(r"^(послезавтра|завтра|сегодня|вчера)(?:\s+(.*))?$", raw, flags=re.IGNORECASE)
        if m_rel:
            kw = m_rel.group(1).lower()
            rest = str(m_rel.group(2) or "").strip()
            offs = {"вчера": -1, "сегодня": 0, "завтра": 1, "послезавтра": 2}[kw]
            target_d = anchor + timedelta(days=offs)

    if target_d is not None:
        diff = (target_d - cur_today).days
        if diff == 0:
            day_lbl = "Сегодня"
        elif diff == 1:
            day_lbl = "Завтра"
        elif diff == -1:
            day_lbl = "Вчера"
        else:
            day_lbl = f"{target_d.day:02d}.{target_d.month:02d}"
        return day_lbl, rest

    low = raw.lower()
    if " к " in low:
        idx = low.index(" к ")
        return raw[:idx].strip(), raw[idx + 1:].strip()
    if " " in raw and len(raw) > 12:
        p1, p2 = raw.split(" ", 1)
        return p1.strip(), p2.strip()
    return raw, ""


def _format_live_deadline_inline(order: Dict[str, Any], today: Optional[date] = None) -> str:
    raw = str(order.get("deadline_agreed") or order.get("deadline_requested") or "").strip()
    if not raw:
        return ""
    d_lbl, rest = _resolve_live_deadline_parts(raw, created_at=str(order.get("created_at") or ""), today=today)
    return f"{d_lbl} {rest}".strip() if rest else d_lbl


def _format_deadline_badge_lines(order: Dict[str, Any], today: Optional[date] = None) -> Tuple[str, str]:
    """Splits live-resolved deadline cleanly into (top_line, bottom_line) for the dark Variant-2 badge."""
    raw = str(order.get("deadline_agreed") or order.get("deadline_requested") or "").strip()
    if not raw:
        created = str(order.get("created_at") or "").strip()
        parts = created.split()
        if len(parts) >= 2:
            return parts[0][:5], parts[1][:5]
        return "КАК ГОТОВО", ""
    d_lbl, rest = _resolve_live_deadline_parts(raw, created_at=str(order.get("created_at") or ""), today=today)
    return d_lbl.upper(), rest


class _TypoServiceEditDialog(QDialog):
    """Add / edit a single service in the Typography services catalog."""

    def __init__(self, item: Optional[Dict[str, Any]], categories: List[str], parent=None):
        super().__init__(parent)
        self.orig_item = dict(item) if item else None
        self.setWindowTitle("Редактировать услугу" if item else "Новая услуга типографии")
        self.setMinimumWidth(460)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)

        cats_pool = list(categories)
        for c in TYPO_CATEGORIES:
            if c not in cats_pool:
                cats_pool.append(c)

        self.cat_edit = LiveSearchBox(placeholder="Например: Фотопечать, Печать документов...")
        self.cat_edit.set_items(cats_pool, keep_text=False)
        self.cat_edit.setText(str((item or {}).get("category") or cats_pool[0]))

        self.name_edit = QLineEdit(str((item or {}).get("name") or ""))
        self.name_edit.setFixedHeight(28)
        self.name_edit.setPlaceholderText("Например: Фото 10×15 глянцевая")

        self.unit_edit = QLineEdit(str((item or {}).get("unit") or "шт"))
        self.unit_edit.setFixedHeight(28)
        self.unit_edit.setMaximumWidth(120)
        self.unit_edit.setPlaceholderText("шт / стр. / лист")

        self.price_spin = QSpinBox()
        self.price_spin.setRange(0, 500000)
        self.price_spin.setSingleStep(5)
        self.price_spin.setSuffix(" ₽")
        self.price_spin.setFixedSize(130, 28)
        self.price_spin.setValue(int((item or {}).get("price") or 0))

        form.addRow("Категория:", self.cat_edit)
        form.addRow("Название услуги:", self.name_edit)
        form.addRow("Ед. измерения:", self.unit_edit)
        form.addRow("Цена за единицу:", self.price_spin)
        root.addLayout(form)

        btns = QHBoxLayout()
        btns.addStretch()
        b_cancel = QPushButton("Отмена")
        b_cancel.setFixedHeight(28)
        b_cancel.clicked.connect(self.reject)
        b_ok = QPushButton("Сохранить")
        b_ok.setStyleSheet(_PRIMARY_BTN_QSS)
        b_ok.setFixedHeight(28)
        b_ok.clicked.connect(self._validate)
        btns.addWidget(b_cancel)
        btns.addWidget(b_ok)
        root.addLayout(btns)

    def _validate(self) -> None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Проверка", "Укажите название услуги.")
            return
        self.accept()

    def build_service(self) -> Dict[str, Any]:
        return {
            "id": int((self.orig_item or {}).get("id") or 0),
            "category": self.cat_edit.text().strip() or "Печать документов",
            "name": self.name_edit.text().strip(),
            "unit": self.unit_edit.text().strip() or "шт",
            "price": int(self.price_spin.value()),
        }


class TypoServiceCatalogDialog(QDialog):
    """Editable catalog of Typography services (add / edit / delete)."""

    services_modified = Signal()

    def __init__(self, cache_db: CacheDB, parent=None):
        super().__init__(parent)
        self.cache_db = cache_db
        self.modified = False
        self._rows: List[Dict[str, Any]] = []

        self.setWindowTitle("Справочник услуг типографии")
        self.resize(720, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(6)
        self.search_edit = QLineEdit()
        self.search_edit.setFixedHeight(28)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setPlaceholderText("Поиск услуги или категории...")
        self.search_edit.textChanged.connect(self._reload)

        btn_add = QPushButton("+ Добавить услугу")
        btn_add.setStyleSheet(_PRIMARY_BTN_QSS)
        btn_add.setFixedHeight(28)
        btn_add.clicked.connect(self._add_service)

        btn_edit = QPushButton("Изменить")
        btn_edit.setFixedHeight(28)
        btn_edit.clicked.connect(self._edit_selected)

        btn_del = QPushButton("Удалить")
        btn_del.setFixedHeight(28)
        btn_del.setStyleSheet(
            "QPushButton { background: #FDEDEC; color: #922B21; border: 1px solid #F5B7B1; border-radius: 5px; padding: 0px 10px; }"
            "QPushButton:hover { background: #FADBD8; }"
        )
        btn_del.clicked.connect(self._delete_selected)

        top.addWidget(self.search_edit, 1)
        top.addWidget(btn_add)
        top.addWidget(btn_edit)
        top.addWidget(btn_del)
        root.addLayout(top)

        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["Категория", "Услуга", "Ед.", "Цена"])
        self.tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.doubleClicked.connect(self._edit_selected)

        hdr = self.tbl.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.tbl, 1)

        bot = QHBoxLayout()
        self.cnt_lbl = QLabel("")
        self.cnt_lbl.setStyleSheet("color: #566573; font-size: 9pt;")
        btn_close = QPushButton("Закрыть")
        btn_close.setFixedHeight(28)
        btn_close.clicked.connect(self.accept)
        bot.addWidget(self.cnt_lbl)
        bot.addStretch()
        bot.addWidget(btn_close)
        root.addLayout(bot)

        self._reload()

    def _reload(self) -> None:
        self._rows = self.cache_db.get_typo_services(query=self.search_edit.text().strip())
        self.tbl.setRowCount(len(self._rows))
        for r, item in enumerate(self._rows):
            self.tbl.setItem(r, 0, QTableWidgetItem(str(item.get("category") or "")))
            self.tbl.setItem(r, 1, QTableWidgetItem(str(item.get("name") or "")))
            u_it = QTableWidgetItem(str(item.get("unit") or "шт"))
            u_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl.setItem(r, 2, u_it)
            p_it = QTableWidgetItem(format_rub(int(item.get("price") or 0)))
            p_it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tbl.setItem(r, 3, p_it)
        self.cnt_lbl.setText(f"Услуг в справочнике: {len(self._rows)}")

    def _selected_service(self) -> Optional[Dict[str, Any]]:
        row = self.tbl.currentRow()
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def _add_service(self) -> None:
        cats = self.cache_db.get_typo_service_categories()
        dlg = _TypoServiceEditDialog(None, cats, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.cache_db.upsert_typo_service(dlg.build_service())
            self.modified = True
            self.services_modified.emit()
            self._reload()

    def _edit_selected(self) -> None:
        item = self._selected_service()
        if not item:
            return
        cats = self.cache_db.get_typo_service_categories()
        dlg = _TypoServiceEditDialog(item, cats, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.cache_db.upsert_typo_service(dlg.build_service())
            self.modified = True
            self.services_modified.emit()
            self._reload()

    def _delete_selected(self) -> None:
        item = self._selected_service()
        if not item:
            return
        ans = QMessageBox.question(
            self,
            "Удалить услугу",
            f"Удалить «{item.get('name', '')}» из справочника?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.cache_db.delete_typo_service(int(item.get("id") or 0))
            self.modified = True
            self.services_modified.emit()
            self._reload()


class TypoServicePickerDialog(QDialog):
    """Fast searchable multi-select service picker for adding works to an order."""

    def __init__(self, cache_db: CacheDB, parent=None):
        super().__init__(parent)
        self.cache_db = cache_db
        self._active_cat = "Все"
        self._selected: List[Dict[str, Any]] = []
        self._rows: List[Dict[str, Any]] = []

        self.setWindowTitle("Выбрать услуги из справочника")
        self.resize(680, 490)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        self.search_edit = QLineEdit()
        self.search_edit.setFixedHeight(30)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setPlaceholderText("Поиск услуги (например: 10×15, А3, ламинирование, визитки)...")
        self.search_edit.textChanged.connect(self._reload_table)
        root.addWidget(self.search_edit)

        cat_row = QHBoxLayout()
        cat_row.setSpacing(5)
        self.cat_grp = QButtonGroup(self)
        self.cat_grp.setExclusive(True)
        cats = ["Все"] + self.cache_db.get_typo_service_categories()
        for c in cats:
            b = QPushButton(c)
            b.setCheckable(True)
            b.setFixedHeight(26)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                """
                QPushButton {
                    background: #FFFFFF; border: 1px solid #C8D6CE; border-radius: 9px;
                    padding: 0px 10px; font-size: 8.8pt; font-weight: 600; color: #34495E;
                }
                QPushButton:hover:!checked { background: #EEF8F1; }
                QPushButton:checked { background: #198744; border-color: #198744; color: #FFFFFF; }
                """
            )
            if c == "Все":
                b.setChecked(True)
            b.clicked.connect(lambda _=False, cat=c: self._pick_cat(cat))
            self.cat_grp.addButton(b)
            cat_row.addWidget(b)
        cat_row.addStretch()
        root.addLayout(cat_row)

        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["Категория", "Услуга", "Ед.", "Цена"])
        self.tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.doubleClicked.connect(self._accept_selected)

        hdr = self.tbl.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.tbl, 1)

        bot = QHBoxLayout()
        qty_lbl = QLabel("Количество:")
        self.qty_spin = QSpinBox()
        self.qty_spin.setRange(1, 99999)
        self.qty_spin.setValue(1)
        self.qty_spin.setFixedSize(85, 28)

        bot.addWidget(qty_lbl)
        bot.addWidget(self.qty_spin)
        bot.addStretch()

        b_cancel = QPushButton("Отмена")
        b_cancel.setFixedHeight(28)
        b_cancel.clicked.connect(self.reject)
        b_add = QPushButton("Добавить выбранные")
        b_add.setStyleSheet(_PRIMARY_BTN_QSS)
        b_add.setFixedHeight(28)
        b_add.clicked.connect(self._accept_selected)
        bot.addWidget(b_cancel)
        bot.addWidget(b_add)
        root.addLayout(bot)

        self._reload_table()

    def _pick_cat(self, cat: str) -> None:
        self._active_cat = cat
        self._reload_table()

    def _reload_table(self) -> None:
        self._rows = self.cache_db.get_typo_services(
            category=self._active_cat,
            query=self.search_edit.text().strip(),
        )
        self.tbl.setRowCount(len(self._rows))
        for r, it in enumerate(self._rows):
            self.tbl.setItem(r, 0, QTableWidgetItem(str(it.get("category") or "")))
            self.tbl.setItem(r, 1, QTableWidgetItem(str(it.get("name") or "")))
            u_it = QTableWidgetItem(str(it.get("unit") or "шт"))
            u_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl.setItem(r, 2, u_it)
            p_it = QTableWidgetItem(format_rub(int(it.get("price") or 0)))
            p_it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tbl.setItem(r, 3, p_it)
        if self._rows:
            self.tbl.selectRow(0)

    def _accept_selected(self) -> None:
        sel_rows = sorted({idx.row() for idx in self.tbl.selectionModel().selectedRows()})
        if not sel_rows:
            return
        qty = int(self.qty_spin.value())
        out = []
        for r in sel_rows:
            if 0 <= r < len(self._rows):
                s = self._rows[r]
                out.append(
                    {
                        "item_uid": uuid.uuid4().hex[:10],
                        "name": str(s.get("name") or ""),
                        "qty": qty,
                        "unit": str(s.get("unit") or "шт"),
                        "price": int(s.get("price") or 0),
                        "done": False,
                    }
                )
        self._selected = out
        self.accept()

    def selected_items(self) -> List[Dict[str, Any]]:
        return list(self._selected)


class _DropFilesFrame(QFrame):
    """Drag-and-drop frame for attaching customer files from flash drive / folder."""

    files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
        event.acceptProposedAction()


class _TypoCalendarTimeDialog(QDialog):
    """
    2-step deadline picker requested by the user:
      Step 1: Pick date on calendar (clicking any date immediately switches to Step 2!)
      Step 2: Pick time (quick hour buttons, +30m/+1h, or exact HH:MM spinners).
    """

    def __init__(self, title_hint: str = "Срок готовности", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title_hint)
        self.setFixedWidth(366)
        self._picked_date: QDate = QDate.currentDate()
        self._result_text: str = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        self.step_lbl = QLabel("<b>Шаг 1 из 2:</b> Выберите дату готовности")
        self.step_lbl.setStyleSheet("font-size: 9.8pt; color: #145A32;")
        root.addWidget(self.step_lbl)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_step1_calendar())
        self.stack.addWidget(self._build_step2_time())
        root.addWidget(self.stack)

    def _build_step1_calendar(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        qrow = QHBoxLayout()
        qrow.setSpacing(6)
        b_today = QPushButton("Сегодня")
        b_today.setStyleSheet(_BLUE_BTN_QSS)
        b_today.setFixedHeight(26)
        b_today.setCursor(Qt.CursorShape.PointingHandCursor)
        b_today.clicked.connect(lambda _=False: self._on_date_picked(QDate.currentDate()))

        b_tom = QPushButton("Завтра")
        b_tom.setStyleSheet(_BLUE_BTN_QSS)
        b_tom.setFixedHeight(26)
        b_tom.setCursor(Qt.CursorShape.PointingHandCursor)
        b_tom.clicked.connect(lambda _=False: self._on_date_picked(QDate.currentDate().addDays(1)))

        qrow.addWidget(b_today, 1)
        qrow.addWidget(b_tom, 1)
        lay.addLayout(qrow)

        self.cal = ThemedCalendarWidget(header_hex="#145A32", accent_hex="#198744", sel_hex="#D4EFDF")
        self.cal.setSelectedDate(self._picked_date)
        self.cal.clicked.connect(self._on_date_picked)
        lay.addWidget(self.cal, 0, Qt.AlignmentFlag.AlignCenter)

        bot = QHBoxLayout()
        bot.addStretch(1)
        b_cancel = QPushButton("Отмена")
        b_cancel.setFixedHeight(28)
        b_cancel.clicked.connect(self.reject)
        b_next = QPushButton("Далее: время →")
        b_next.setStyleSheet(_PRIMARY_BTN_QSS)
        b_next.setFixedHeight(28)
        b_next.clicked.connect(lambda _=False: self._on_date_picked(self.cal.selectedDate()))
        bot.addWidget(b_cancel)
        bot.addWidget(b_next)
        lay.addLayout(bot)
        return page

    def _build_step2_time(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(9)

        self.picked_date_lbl = QLabel("")
        self.picked_date_lbl.setStyleSheet(
            "QLabel { background: #EAFAF1; color: #145A32; border: 1px solid #A9DFBF; "
            "border-radius: 6px; padding: 6px 10px; font-weight: 700; font-size: 9.5pt; }"
        )
        lay.addWidget(self.picked_date_lbl)

        # Quick relative buttons (only meaningful for Today, always handy)
        rel_row = QHBoxLayout()
        rel_row.setSpacing(6)
        for mins, lbl in ((30, "+30 мин"), (60, "+1 час"), (120, "+2 часа")):
            pb = QPushButton(lbl)
            pb.setStyleSheet(_BLUE_BTN_QSS)
            pb.setFixedHeight(26)
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.clicked.connect(lambda _=False, m=mins: self._apply_relative_minutes(m))
            rel_row.addWidget(pb, 1)
        lay.addLayout(rel_row)

        # Grid of standard work hours (09:00..19:00)
        grid = QGridLayout()
        grid.setSpacing(5)
        hours = ["09:00", "10:00", "11:00", "12:00", "13:00", "14:00", "15:00", "16:00", "17:00", "18:00", "18:30", "19:00"]
        for idx, hm in enumerate(hours):
            hb = QPushButton(hm)
            hb.setFixedHeight(28)
            hb.setCursor(Qt.CursorShape.PointingHandCursor)
            hb.setStyleSheet(
                "QPushButton { background: #FFFFFF; color: #1C2833; border: 1px solid #C8D6CE; "
                "border-radius: 5px; font-weight: 600; font-size: 9pt; }"
                "QPushButton:hover { background: #E6F7EC; border-color: #198744; color: #145A32; }"
            )
            hb.clicked.connect(lambda _=False, t=hm: self._pick_hm_and_accept(t))
            grid.addWidget(hb, idx // 4, idx % 4)
        lay.addLayout(grid)

        # Exact hour & minute spinners
        sp_row = QHBoxLayout()
        sp_row.setSpacing(6)
        sp_row.addWidget(QLabel("<b>Точное время:</b>"))
        now = datetime.now() + timedelta(hours=1)
        self.hour_spin = QSpinBox()
        self.hour_spin.setRange(0, 23)
        self.hour_spin.setValue(min(19, max(9, now.hour)))
        self.hour_spin.setFixedSize(62, 28)

        self.min_spin = QSpinBox()
        self.min_spin.setRange(0, 55)
        self.min_spin.setSingleStep(5)
        self.min_spin.setValue((now.minute // 5) * 5)
        self.min_spin.setFixedSize(62, 28)

        sp_row.addWidget(self.hour_spin)
        sp_row.addWidget(QLabel(":"))
        sp_row.addWidget(self.min_spin)
        sp_row.addStretch(1)
        lay.addLayout(sp_row)

        bot = QHBoxLayout()
        b_back = QPushButton("← К дате")
        b_back.setFixedHeight(28)
        b_back.clicked.connect(self._back_to_calendar)
        b_ok = QPushButton("Сохранить")
        b_ok.setStyleSheet(_PRIMARY_BTN_QSS)
        b_ok.setFixedHeight(28)
        b_ok.clicked.connect(self._accept_spinners)
        bot.addWidget(b_back)
        bot.addStretch(1)
        bot.addWidget(b_ok)
        lay.addLayout(bot)
        return page

    def _date_label(self, qd: QDate) -> str:
        today = QDate.currentDate()
        if qd == today:
            return "Сегодня"
        if qd == today.addDays(1):
            return "Завтра"
        return qd.toString("dd.MM")

    def _on_date_picked(self, qd: QDate) -> None:
        if qd and qd.isValid():
            self._picked_date = qd
        lbl = self._date_label(self._picked_date)
        self.picked_date_lbl.setText(f"Выбранная дата: {lbl} ({self._picked_date.toString('dd.MM.yyyy')})")
        self.step_lbl.setText("<b>Шаг 2 из 2:</b> Выберите время готовности")
        self.stack.setCurrentIndex(1)

    def _back_to_calendar(self) -> None:
        self.step_lbl.setText("<b>Шаг 1 из 2:</b> Выберите дату готовности")
        self.stack.setCurrentIndex(0)

    def _apply_relative_minutes(self, mins: int) -> None:
        target = datetime.now() + timedelta(minutes=mins)
        self._picked_date = QDate(target.year, target.month, target.day)
        hm = f"{target.hour:02d}:{target.minute:02d}"
        self._pick_hm_and_accept(hm)

    def _pick_hm_and_accept(self, hm: str) -> None:
        self._result_text = f"{self._picked_date.toString('dd.MM.yyyy')} к {hm}"
        self.accept()

    def _accept_spinners(self) -> None:
        hm = f"{int(self.hour_spin.value()):02d}:{int(self.min_spin.value()):02d}"
        self._result_text = f"{self._picked_date.toString('dd.MM.yyyy')} к {hm}"
        self.accept()

    def deadline_text(self) -> str:
        return self._result_text


class _TypoFileChip(QFrame):
    """Compact 1-click file chip (green = local, blue = LAN pull & open)."""

    open_requested = Signal()
    reveal_requested = Signal()
    remove_requested = Signal()

    def __init__(
        self,
        filename: str,
        size_bytes: int,
        meta_badge: str,
        has_local: bool,
        is_downloading: bool,
        owner_name: str = "",
        peer_online: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("TypoFileChip")
        self.setFixedHeight(28)
        self._has_local = has_local

        if is_downloading:
            bg, bd, fg = "#FEF5E7", "#F5B041", "#9A5B06"
            action_tag = "Скачивание..."
            tip = "Файл скачивается по локальной сети..."
        elif has_local:
            bg, bd, fg = "#EAFAF1", "#82E0AA", "#145A32"
            action_tag = "↗"
            tip = "Нажмите, чтобы открыть файл (ПКМ — папка / удалить)"
        else:
            bg, bd, fg = "#EBF5FB", "#85C1E9", "#1B4F72"
            action_tag = "⬇" if peer_online else f"⬇ ({owner_name or 'коллега'})"
            tip = "Нажмите, чтобы скачать у коллеги и сразу открыть"

        self.setStyleSheet(
            f"QFrame#TypoFileChip {{ background-color: {bg}; border: 1px solid {bd}; border-radius: 6px; }}"
            f"QFrame#TypoFileChip:hover {{ border: 1.5px solid {fg}; }}"
        )

        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 1, 3, 1)
        lay.setSpacing(3)

        short_nm = filename if len(filename) <= 28 else (filename[:18] + "..." + filename[-7:])
        meta_part = f" ({meta_badge})" if meta_badge else (f" ({format_file_size(size_bytes)})" if size_bytes > 0 else "")

        btn_main = QPushButton(f"{short_nm}{meta_part} {action_tag}")
        btn_main.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_main.setToolTip(tip)
        btn_main.setEnabled(not is_downloading)
        btn_main.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; color: {fg}; "
            f"font-size: 8.5pt; font-weight: 700; padding: 0px 3px; text-align: left; }}"
        )
        btn_main.clicked.connect(self.open_requested.emit)
        lay.addWidget(btn_main)

        btn_rm = QToolButton()
        btn_rm.setText("×")
        btn_rm.setFixedSize(18, 18)
        btn_rm.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_rm.setToolTip("Убрать файл из заказа")
        btn_rm.setStyleSheet(
            "QToolButton { background: transparent; color: #7F8C8D; border: none; font-size: 10.5pt; font-weight: 700; }"
            "QToolButton:hover { color: #C0392B; }"
        )
        btn_rm.clicked.connect(self.remove_requested.emit)
        lay.addWidget(btn_rm)

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_menu)

    def _show_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        a_open = QAction("Открыть файл", menu)
        a_open.triggered.connect(self.open_requested.emit)
        menu.addAction(a_open)
        if self._has_local:
            a_dir = QAction("Показать в папке", menu)
            a_dir.triggered.connect(self.reveal_requested.emit)
            menu.addAction(a_dir)
        menu.addSeparator()
        a_del = QAction("Убрать из заказа", menu)
        a_del.triggered.connect(self.remove_requested.emit)
        menu.addAction(a_del)
        menu.exec(self.mapToGlobal(pos))


class _TypoOrderCard(QFrame):
    """Compact clickable card in the left Typography orders queue (unchanged!)."""

    clicked = Signal(str)

    def __init__(self, order: Dict[str, Any], selected: bool = False, my_uid: str = "", palette_cfg: Optional[Dict[str, str]] = None, parent=None):
        super().__init__(parent)
        self.order_uid = str(order.get("order_uid") or "")
        st = normalize_typo_status(order.get("status"))
        st_cfg = TYPO_STATUS_STYLE.get(st, TYPO_STATUS_STYLE["new"])
        st_lbl = TYPO_STATUS_LABELS.get(st, "Новый")
        unconfirmed = is_order_deadline_unconfirmed(order, my_uid=my_uid)
        any_pending = (st != "done") and (str(order.get("deadline_status") or "").strip().lower() == "pending")

        items = parse_json_list(order.get("items_json"))
        files = parse_json_list(order.get("files_json"))
        total = calc_order_total(items)

        self.setObjectName("TypoOrderCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        pal = palette_cfg or {}
        p_sel = pal.get("selection", "#E6F7EC")
        p_acc = pal.get("accent", "#198744")
        p_hdr = pal.get("header", "#145A32")
        if selected:
            self.setStyleSheet(
                f"QFrame#TypoOrderCard {{ background-color: {p_sel}; border: 1.5px solid {p_acc}; border-radius: 8px; }}"
            )
            accent_color = "#E74C3C" if unconfirmed else p_hdr
        elif unconfirmed:
            self.setStyleSheet(
                "QFrame#TypoOrderCard { background-color: #FFF8EB; border: 1.5px solid #E67E22; border-radius: 8px; }"
                "QFrame#TypoOrderCard:hover { background-color: #FEF0D5; border-color: #D35400; }"
            )
            accent_color = "#E74C3C"
        else:
            self.setStyleSheet(
                "QFrame#TypoOrderCard { background-color: #FFFFFF; border: 1px solid #D5E2DA; border-radius: 8px; }"
                "QFrame#TypoOrderCard:hover { background-color: #F4FBF6; border-color: #A9DFBF; }"
            )
            accent_color = st_cfg["dot"]

        outer = QHBoxLayout(self)
        outer.setContentsMargins(6, 7, 10, 7)
        outer.setSpacing(8)

        accent_bar = QFrame()
        accent_bar.setFixedWidth(4)
        accent_bar.setStyleSheet(f"QFrame {{ background-color: {accent_color}; border: none; border-radius: 2px; }}")
        outer.addWidget(accent_bar)

        lay = QVBoxLayout()
        lay.setContentsMargins(0, 1, 0, 1)
        lay.setSpacing(3)

        r1 = QHBoxLayout()
        r1.setContentsMargins(0, 0, 0, 0)
        r1.setSpacing(5)

        client = str(order.get("client") or "Без клиента")
        if is_individual_client(client):
            client = FL_DISPLAY
        if order.get("urgent"):
            fl_lbl = QLabel()
            fl_lbl.setPixmap(_make_flame_pixmap(14))
            fl_lbl.setFixedSize(16, 16)
            fl_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            fl_lbl.setToolTip("Срочный заказ")
            fl_lbl.setStyleSheet("background: transparent; border: none;")
            r1.addWidget(fl_lbl)
        title_lbl = QLabel(f"<b>{escape(client)}</b>")
        title_lbl.setTextFormat(Qt.TextFormat.RichText)
        title_lbl.setStyleSheet("font-size: 9.5pt; color: #1C2833; background: transparent; border: none;")
        r1.addWidget(title_lbl, 1)

        if unconfirmed:
            ub = QLabel("! Новый")
            ub.setStyleSheet(
                "QLabel { background: #FDEDEC; color: #C0392B; border: 1px solid #E74C3C; "
                "border-radius: 8px; padding: 1px 6px; font-size: 7.8pt; font-weight: 800; }"
            )
            r1.addWidget(ub)
        else:
            badge_txt = "Ждёт срока" if (any_pending and st != "done") else st_lbl
            badge = QLabel(badge_txt)
            badge.setStyleSheet(
                f"QLabel {{ background: {st_cfg['bg']}; color: {st_cfg['text']}; "
                f"border: 1px solid {st_cfg['border']}; border-radius: 8px; "
                f"padding: 1px 7px; font-size: 7.9pt; font-weight: 700; }}"
            )
            r1.addWidget(badge)
        lay.addLayout(r1)

        sum_lbl = QLabel(format_order_works_summary(items, max_items=2))
        sum_lbl.setWordWrap(True)
        sum_lbl.setStyleSheet("font-size: 8.4pt; color: #4D5656; background: transparent; border: none;")
        lay.addWidget(sum_lbl)

        r3 = QHBoxLayout()
        r3.setContentsMargins(0, 1, 0, 0)
        r3.setSpacing(6)

        meta_parts = []
        live_dl = _format_live_deadline_inline(order)
        if live_dl:
            if str(order.get("deadline_agreed") or "").strip():
                meta_parts.append(f"<b>{escape(live_dl)}</b>")
            else:
                meta_parts.append(escape(live_dl))
        if files:
            fcnt = len(files)
            f_word = "файл" if fcnt == 1 else ("файла" if 2 <= fcnt <= 4 else "файлов")
            meta_parts.append(f"{fcnt} {f_word}")
        if total > 0:
            meta_parts.append(f"<b>{format_rub(total)}</b>")
        meta_lbl = QLabel("  •  ".join(meta_parts) if meta_parts else "—")
        meta_lbl.setTextFormat(Qt.TextFormat.RichText)
        meta_lbl.setStyleSheet(
            f"font-size: 8.2pt; color: {'#B9770E' if unconfirmed else '#145A32'}; background: transparent; border: none;"
        )

        created_at = str(order.get("created_at") or "")
        short_time = created_at[-5:] if len(created_at) >= 5 else created_at
        tm_lbl = QLabel(short_time)
        tm_lbl.setStyleSheet("font-size: 8pt; color: #7F8C8D; background: transparent; border: none;")

        r3.addWidget(meta_lbl, 1)
        r3.addWidget(tm_lbl)
        lay.addLayout(r3)

        outer.addLayout(lay, 1)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.order_uid)
        super().mousePressEvent(event)


class _TypoFeedRow(_DropFilesFrame):
    """
    Variant 2 Order Row (3 columns):
      Left   (Дата время):       Dark slate deadline badge + [Принять] [Своё ]
      Center (Задание и файлы):  Client + phone/total/⋯ + interactive work checkboxes + 1-click file chips
      Right  (Статус):           Large status button (НОВЫЙ! -> В РАБОТЕ -> ГОТОВ) + [<- Вернуть статус]
    """

    accept_deadline_clicked = Signal(str)
    custom_deadline_clicked = Signal(str)
    advance_status_clicked = Signal(str)
    rollback_status_clicked = Signal(str)
    toggle_work_clicked = Signal(str, int, bool)
    file_open_clicked = Signal(str, str, str, str, str)  # order_uid, file_uid, fname, owner_uid, local_path
    file_reveal_clicked = Signal(str)
    file_remove_clicked = Signal(str, str)
    row_files_dropped = Signal(str, list)
    action_edit_clicked = Signal(str)
    action_add_work_clicked = Signal(str)
    action_add_files_clicked = Signal(str)
    action_open_folder_clicked = Signal(str)
    action_history_clicked = Signal(str)
    action_delete_clicked = Signal(str)

    def __init__(
        self,
        order: Dict[str, Any],
        highlighted: bool = False,
        my_uid: str = "",
        online_peer_uids: Optional[Set[str]] = None,
        downloading_keys: Optional[Set[Tuple[str, str]]] = None,
        palette_cfg: Optional[Dict[str, str]] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.order_uid = str(order.get("order_uid") or "")
        st = normalize_typo_status(order.get("status"))
        dl_st = str(order.get("deadline_status") or "").strip().lower()
        unconfirmed = is_order_deadline_unconfirmed(order, my_uid=my_uid)
        is_urgent = bool(order.get("urgent"))
        online_set = online_peer_uids or set()
        dl_keys = downloading_keys or set()

        self.setObjectName("TypoFeedRow")
        self.files_dropped.connect(lambda paths: self.row_files_dropped.emit(self.order_uid, paths))

        pal = palette_cfg or {}
        if highlighted:
            bg, bd, bw = pal.get("card", "#F2FBF5"), pal.get("accent", "#198744"), 2
        elif unconfirmed:
            bg, bd, bw = "#FFFBF2", "#E67E22", 2
        elif st == "done":
            bg, bd, bw = "#F8FCF9", "#C5E4D0", 1
        else:
            bg, bd, bw = "#FFFFFF", "#D5E2DA", 1

        self.setStyleSheet(
            f"QFrame#TypoFeedRow {{ background-color: {bg}; border: {bw}px solid {bd}; border-radius: 9px; }}"
        )

        outer = QHBoxLayout(self)
        outer.setContentsMargins(10, 9, 10, 9)
        outer.setSpacing(12)

        # ==================== COL 1: ДАТА ВРЕМЯ (162px) ====================
        col1 = QWidget()
        col1.setObjectName("TypoCol1")
        col1.setFixedWidth(162)
        col1.setStyleSheet("QWidget#TypoCol1 { background: transparent; }")
        c1_lay = QVBoxLayout(col1)
        c1_lay.setContentsMargins(0, 0, 0, 0)
        c1_lay.setSpacing(6)

        line1, line2 = _format_deadline_badge_lines(order)
        badge_bg = "#145A32" if st == "done" else ("#B9770E" if (dl_st == "pending" and is_urgent) else "#2C3E50")
        dl_badge = QFrame()
        dl_badge.setStyleSheet(f"QFrame {{ background-color: {badge_bg}; border: none; border-radius: 7px; }}")
        db_lay = QHBoxLayout(dl_badge)
        db_lay.setContentsMargins(8, 7, 8, 7)
        db_lay.setSpacing(6)

        clk_lbl = QLabel()
        clk_lbl.setPixmap(_make_clock_pixmap("#FFFFFF", size=14))
        clk_lbl.setStyleSheet("background: transparent; border: none;")

        dl_txt_html = f"<b>{escape(line1)}</b>" + (f"<br>{escape(line2)}" if line2 else "")
        dl_lbl = QLabel(dl_txt_html)
        dl_lbl.setTextFormat(Qt.TextFormat.RichText)
        dl_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dl_lbl.setStyleSheet("color: #FFFFFF; font-size: 9pt; background: transparent; border: none;")

        db_lay.addWidget(clk_lbl, 0, Qt.AlignmentFlag.AlignTop)
        db_lay.addWidget(dl_lbl, 1)
        c1_lay.addWidget(dl_badge)

        dl_btns = QHBoxLayout()
        dl_btns.setSpacing(5)
        is_pending_dl = (dl_st == "pending") and (st != "done")

        btn_acc = QPushButton("Принять" if is_pending_dl else " Принято")
        btn_acc.setFixedHeight(26)
        btn_acc.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_acc.setEnabled(is_pending_dl)
        if is_pending_dl:
            btn_acc.setStyleSheet(
                "QPushButton { background-color: #198744; color: #FFFFFF; border: 1px solid #145A32; "
                "border-radius: 5px; font-size: 8.4pt; font-weight: 700; padding: 0px 6px; }"
                "QPushButton:hover { background-color: #145A32; }"
            )
        else:
            btn_acc.setIcon(_make_check_icon("#145A32", size=11))
            btn_acc.setIconSize(QSize(11, 11))
            btn_acc.setStyleSheet(
                "QPushButton { background-color: #EAFAF1; color: #145A32; border: 1px solid #A9DFBF; "
                "border-radius: 5px; font-size: 8.2pt; font-weight: 600; padding: 0px 5px; }"
            )
        btn_acc.clicked.connect(lambda _=False: self.accept_deadline_clicked.emit(self.order_uid))

        btn_own = QPushButton("Своё")
        btn_own.setIcon(_make_calendar_icon("#1B4F72", size=13))
        btn_own.setIconSize(QSize(13, 13))
        btn_own.setFixedHeight(26)
        btn_own.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_own.setEnabled(st != "done")
        btn_own.setToolTip("Выбрать свою дату на календаре и время готовности")
        btn_own.setStyleSheet(
            "QPushButton { background-color: #FFFFFF; color: #1B4F72; border: 1px solid #AED6F1; "
            "border-radius: 5px; font-size: 8.4pt; font-weight: 600; padding: 0px 6px; }"
            "QPushButton:hover { background-color: #EBF5FB; border-color: #2E86C1; }"
            "QPushButton:disabled { background-color: #F4F6F7; color: #95A5A6; border-color: #D5DBDB; }"
        )
        btn_own.clicked.connect(lambda _=False: self.custom_deadline_clicked.emit(self.order_uid))

        dl_btns.addWidget(btn_acc, 1)
        dl_btns.addWidget(btn_own, 1)
        c1_lay.addLayout(dl_btns)
        c1_lay.addStretch(1)
        outer.addWidget(col1)

        # Vertical subtle divider
        sep1 = QFrame()
        sep1.setFixedWidth(1)
        sep1.setStyleSheet("QFrame { background-color: #E5ECE8; border: none; }")
        outer.addWidget(sep1)

        # ==================== COL 2: ЗАДАНИЕ И ФАЙЛЫ (stretches) ====================
        c2_lay = QVBoxLayout()
        c2_lay.setContentsMargins(0, 0, 0, 0)
        c2_lay.setSpacing(5)

        top_line = QHBoxLayout()
        top_line.setSpacing(6)

        client = str(order.get("client") or "Без клиента")
        if is_individual_client(client):
            client = FL_DISPLAY
        phone = str(order.get("phone") or "").strip()
        c_name = str(order.get("created_by_name") or "").strip()
        items = parse_json_list(order.get("items_json"))
        total = calc_order_total(items)

        cl_html = f"<b>{escape(client)}</b>"
        if phone:
            cl_html += f" <span style='color:#566573;font-size:8.6pt;'>• {escape(phone)}</span>"
        cl_lbl = QLabel(cl_html)
        cl_lbl.setTextFormat(Qt.TextFormat.RichText)
        cl_lbl.setWordWrap(True)
        cl_lbl.setStyleSheet("font-size: 10pt; color: #1C2833; background: transparent; border: none;")
        top_line.addWidget(cl_lbl, 1)

        if is_urgent:
            u_pill = QLabel("СРОЧНО")
            u_pill.setStyleSheet(
                "QLabel { background: #FDEDEC; color: #C0392B; border: 1px solid #F5B7B1; "
                "border-radius: 7px; padding: 1px 6px; font-size: 7.8pt; font-weight: 800; }"
            )
            top_line.addWidget(u_pill)

        if total > 0:
            tot_lbl = QLabel(format_rub(total))
            tot_lbl.setStyleSheet(
                "QLabel { background: #EAFAF1; color: #145A32; border: 1px solid #A9DFBF; "
                "border-radius: 7px; padding: 1px 8px; font-size: 8.6pt; font-weight: 800; }"
            )
            top_line.addWidget(tot_lbl)

        self._more_btn = QToolButton()
        self._more_btn.setText("⋯")
        self._more_btn.setFixedSize(26, 24)
        self._more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._more_btn.setToolTip("Изменить заказ, добавить работу/файл, папка, история, удалить")
        self._more_btn.setStyleSheet(
            "QToolButton { background: #F4F7F5; color: #2C3E50; border: 1px solid #C8D6CE; "
            "border-radius: 5px; font-size: 11pt; font-weight: 700; }"
            "QToolButton:hover { background: #E6F0EA; }"
        )
        self._more_btn.clicked.connect(self._show_more_menu)
        top_line.addWidget(self._more_btn)
        c2_lay.addLayout(top_line)

        # Interactive work checkboxes
        if items:
            for idx, it in enumerate(items):
                is_done = bool(it.get("done"))
                nm = str(it.get("name") or "")
                qty = int(it.get("qty") or 1)
                unit = str(it.get("unit") or "шт")
                cb = QCheckBox(f"{nm} ({qty} {unit})")
                cb.setChecked(is_done)
                cb.setCursor(Qt.CursorShape.PointingHandCursor)
                if is_done:
                    cb.setStyleSheet(
                        "QCheckBox { font-size: 9pt; color: #6E8276; text-decoration: line-through; background: transparent; }"
                    )
                else:
                    cb.setStyleSheet(
                        "QCheckBox { font-size: 9pt; font-weight: 600; color: #1C2833; background: transparent; }"
                    )
                cb.toggled.connect(lambda checked, i=idx: self.toggle_work_clicked.emit(self.order_uid, i, checked))
                c2_lay.addWidget(cb)
        else:
            no_w = QLabel("Работы не указаны")
            no_w.setStyleSheet("color: #95A5A6; font-size: 8.6pt; background: transparent; border: none;")
            c2_lay.addWidget(no_w)

        comment = str(order.get("comment") or "").strip()
        if comment:
            cm_lbl = QLabel(f"<b>Комментарий:</b> {escape(comment)}")
            cm_lbl.setWordWrap(True)
            cm_lbl.setTextFormat(Qt.TextFormat.RichText)
            cm_lbl.setStyleSheet(
                "QLabel { background: #FEF9E7; color: #7E3507; border: 1px solid #F5B041; "
                "border-radius: 5px; padding: 3px 7px; font-size: 8.5pt; }"
            )
            c2_lay.addWidget(cm_lbl)

        # 1-click file chips
        files = parse_json_list(order.get("files_json"))
        if files:
            f_host = QWidget()
            f_host.setObjectName("TypoFileChipsHost")
            f_host.setStyleSheet("QWidget#TypoFileChipsHost { background: transparent; }")
            f_flow = FlowLayout(f_host, margin=0, h_spacing=5, v_spacing=4)
            for f in files:
                fuid = str(f.get("file_uid") or "")
                fname = str(f.get("name") or "file")
                fsize = int(f.get("size") or 0)
                owner_uid = str(f.get("owner_uid") or "")
                owner_name = str(f.get("owner_name") or "коллеги")
                lpath = str(f.get("local_path") or "").strip()
                has_local = bool(lpath and Path(lpath).is_file())
                mbadge = str(f.get("meta_badge") or "").strip()
                if not mbadge and has_local:
                    mbadge = str(inspect_typo_file(lpath).get("meta_badge") or "")
                chip = _TypoFileChip(
                    filename=fname,
                    size_bytes=fsize,
                    meta_badge=mbadge,
                    has_local=has_local,
                    is_downloading=((self.order_uid, fuid) in dl_keys),
                    owner_name=owner_name,
                    peer_online=(owner_uid in online_set),
                )
                chip.open_requested.connect(
                    lambda ou=self.order_uid, fu=fuid, fn=fname, ow=owner_uid, lp=(lpath if has_local else ""): self.file_open_clicked.emit(ou, fu, fn, ow, lp)
                )
                if has_local:
                    chip.reveal_requested.connect(lambda p=lpath: self.file_reveal_clicked.emit(p))
                chip.remove_requested.connect(lambda ou=self.order_uid, fu=fuid: self.file_remove_clicked.emit(ou, fu))
                f_flow.addWidget(chip)
            c2_lay.addWidget(f_host)

        c2_lay.addStretch(1)
        if c_name:
            acc_row = QHBoxLayout()
            acc_row.setContentsMargins(0, 2, 0, 0)
            acc_row.addStretch(1)
            acc_lbl = QLabel(f"Принял: {c_name}")
            acc_lbl.setStyleSheet(
                "QLabel { color: #7F8C8D; font-size: 8.1pt; font-weight: 600; background: transparent; border: none; }"
            )
            acc_row.addWidget(acc_lbl)
            c2_lay.addLayout(acc_row)
        outer.addLayout(c2_lay, 1)

        # Vertical subtle divider
        sep2 = QFrame()
        sep2.setFixedWidth(1)
        sep2.setStyleSheet("QFrame { background-color: #E5ECE8; border: none; }")
        outer.addWidget(sep2)

        # ==================== COL 3: СТАТУС (164px) ====================
        col3 = QWidget()
        col3.setObjectName("TypoCol3")
        col3.setFixedWidth(164)
        col3.setStyleSheet("QWidget#TypoCol3 { background: transparent; }")
        c3_lay = QVBoxLayout(col3)
        c3_lay.setContentsMargins(0, 0, 0, 0)
        c3_lay.setSpacing(6)

        btn_st = QPushButton()
        btn_st.setFixedHeight(48)
        btn_st.setIconSize(QSize(18, 18))
        btn_st.setCursor(Qt.CursorShape.PointingHandCursor)

        if st == "new":
            btn_st.setText(" НОВЫЙ!")
            btn_st.setIcon(_make_bolt_icon("#FFFFFF", size=18))
            btn_st.setToolTip("Нажмите, чтобы перевести заказ в статус «В РАБОТЕ»")
            btn_st.setStyleSheet(
                "QPushButton { background-color: #E67E22; color: #FFFFFF; border: 1px solid #CA6F1E; "
                "border-radius: 8px; font-size: 10.5pt; font-weight: 800; padding: 0px 10px; }"
                "QPushButton:hover { background-color: #D35400; }"
                "QPushButton:pressed { background-color: #BA4A00; }"
            )
        elif st == "in_progress":
            btn_st.setText(" В РАБОТЕ")
            btn_st.setIcon(make_gear_icon("#FFFFFF", size=18))
            btn_st.setToolTip("Нажмите, чтобы завершить заказ («ГОТОВ»)")
            btn_st.setStyleSheet(
                "QPushButton { background-color: #2E86C1; color: #FFFFFF; border: 1px solid #1F618D; "
                "border-radius: 8px; font-size: 10.2pt; font-weight: 800; padding: 0px 10px; }"
                "QPushButton:hover { background-color: #2471A3; }"
                "QPushButton:pressed { background-color: #1B4F72; }"
            )
        else:
            btn_st.setText(" ГОТОВ")
            btn_st.setIcon(_make_check_icon("#FFFFFF", size=18))
            btn_st.setToolTip("Заказ выполнен. Нажмите ещё раз, чтобы убрать заказ из правой ленты.")
            btn_st.setStyleSheet(
                "QPushButton { background-color: #198744; color: #FFFFFF; border: 1px solid #145A32; "
                "border-radius: 8px; font-size: 10.5pt; font-weight: 800; padding: 0px 10px; }"
                "QPushButton:hover { background-color: #145A32; }"
            )
        btn_st.clicked.connect(lambda _=False: self.advance_status_clicked.emit(self.order_uid))
        c3_lay.addWidget(btn_st)

        btn_undo = QPushButton(" Вернуть статус")
        btn_undo.setIcon(_make_backspace_icon("#566573" if st != "new" else "#B2BABB", size=14))
        btn_undo.setIconSize(QSize(14, 14))
        btn_undo.setFixedHeight(26)
        btn_undo.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_undo.setEnabled(st != "new")
        btn_undo.setToolTip(
            "Откатить статус на шаг назад (Готов → В работе → Новый)"
            if st != "new"
            else "Заказ уже в начальном статусе «Новый»"
        )
        btn_undo.setStyleSheet(
            "QPushButton { background-color: #FFFFFF; color: #34495E; border: 1px solid #C8D6CE; "
            "border-radius: 5px; font-size: 8.3pt; font-weight: 600; padding: 0px 6px; }"
            "QPushButton:hover { background-color: #F4F6F7; border-color: #95A5A6; }"
            "QPushButton:disabled { background-color: #F8FAF9; color: #A6B2AC; border-color: #E5ECE8; }"
        )
        btn_undo.clicked.connect(lambda _=False: self.rollback_status_clicked.emit(self.order_uid))
        c3_lay.addWidget(btn_undo)

        c3_lay.addStretch(1)
        outer.addWidget(col3)

    def _show_more_menu(self) -> None:
        menu = QMenu(self)
        a_ed = QAction("Изменить заказ", menu)
        a_ed.triggered.connect(lambda _=False: self.action_edit_clicked.emit(self.order_uid))
        menu.addAction(a_ed)

        a_w = QAction("+ Добавить работу", menu)
        a_w.triggered.connect(lambda _=False: self.action_add_work_clicked.emit(self.order_uid))
        menu.addAction(a_w)

        a_f = QAction("+ Добавить файлы", menu)
        a_f.triggered.connect(lambda _=False: self.action_add_files_clicked.emit(self.order_uid))
        menu.addAction(a_f)

        a_dir = QAction("Открыть папку заказа", menu)
        a_dir.triggered.connect(lambda _=False: self.action_open_folder_clicked.emit(self.order_uid))
        menu.addAction(a_dir)

        a_hist = QAction("История действий...", menu)
        a_hist.triggered.connect(lambda _=False: self.action_history_clicked.emit(self.order_uid))
        menu.addAction(a_hist)

        menu.addSeparator()
        a_del = QAction("Удалить заказ", menu)
        a_del.triggered.connect(lambda _=False: self.action_delete_clicked.emit(self.order_uid))
        menu.addAction(a_del)

        pos = self._more_btn.mapToGlobal(QPoint(0, self._more_btn.height() + 2))
        menu.exec(pos)


class TypographyTab(QWidget):
    """
    Variant 2 Typography Module («Типография»):
    - Left pane unchanged (Search, Активные/Готовы/Все, compact cards, + Новый заказ, Услуги)
    - Right pane: 5 nearest orders stacked in 3-column rows (Дата время | Задание и файлы | Статус)
      OR quick New/Edit Order form when creating/editing.
    """

    orders_changed = Signal(dict)
    services_changed = Signal()
    download_file_requested = Signal(str, str, str, str)
    status_message = Signal(str)

    FEED_DEFAULT_LIMIT = 5

    def __init__(self, config: AppConfig, cache_db: CacheDB, parent=None):
        super().__init__(parent)
        self.config = config
        self.cache_db = cache_db

        self._status_filter: str = "active"
        self._selected_order_uid: str = ""
        self._show_all_feed: bool = False
        self._editing_order_uid: str = ""
        self._draft_order_uid: str = ""
        self._draft_files: List[Dict[str, Any]] = []
        self._form_service_rows: List[Dict[str, Any]] = []
        self._feed_row_widgets: Dict[str, _TypoFeedRow] = {}
        self._online_peers: List[Dict[str, Any]] = []
        self._downloading_files: Set[Tuple[str, str]] = set()
        self._open_after_download: Set[Tuple[str, str]] = set()
        self._dismissed_done_uids: Set[str] = self._load_dismissed_done_uids()

        tc = config.get_tab_theme("typo", default_theme="peach")
        self._palette_cfg: Dict[str, str] = get_theme_palette(tc["theme"], tc["custom_color"])

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)
        self._search_timer.timeout.connect(self._rebuild_both_panes)

        self._last_rendered_date: date = date.today()
        self._day_rollover_timer = QTimer(self)
        self._day_rollover_timer.setInterval(300_000)
        self._day_rollover_timer.timeout.connect(self._check_day_rollover)
        self._day_rollover_timer.start()

        self.cache_db.ensure_default_typo_services_seeded()
        self._build_ui()
        self._apply_styles()
        self.refresh_all()

    def _load_dismissed_done_uids(self) -> Set[str]:
        try:
            raw = self.cache_db.get_meta("typo_dismissed_done_uids", "")
            if raw:
                arr = json.loads(raw)
                if isinstance(arr, list):
                    return {str(x).strip() for x in arr if str(x).strip()}
        except Exception:
            pass
        return set()

    def _save_dismissed_done_uids(self) -> None:
        try:
            trimmed = sorted(self._dismissed_done_uids)[-250:]
            self.cache_db.set_meta("typo_dismissed_done_uids", json.dumps(trimmed, ensure_ascii=False))
        except Exception:
            pass

    def apply_palette(self, palette_cfg: Dict[str, str]) -> None:
        self._palette_cfg = dict(palette_cfg or {})
        self._apply_styles()
        self._rebuild_both_panes()

    def get_order_dir_for_order(self, order: Optional[Dict[str, Any]], fallback_uid: str = "") -> Path:
        return _resolve_order_folder(order, fallback_uid=fallback_uid, create=True)

    def set_online_peers(self, peers: List[Dict[str, Any]]) -> None:
        self._online_peers = list(peers or [])
        if self.right_stack.currentIndex() == 1:
            self._rebuild_right_feed()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(6)

        # ==================== LEFT PANE (UNCHANGED!) ====================
        left_card = QFrame()
        left_card.setObjectName("TypoLeftCard")
        l_lay = QVBoxLayout(left_card)
        l_lay.setContentsMargins(10, 10, 10, 10)
        l_lay.setSpacing(7)

        top_btns = QHBoxLayout()
        top_btns.setSpacing(6)
        self.btn_new_order = QPushButton("+ Новый заказ")
        self.btn_new_order.setStyleSheet(_PRIMARY_BTN_QSS)
        self.btn_new_order.setFixedHeight(30)
        self.btn_new_order.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_new_order.clicked.connect(self._start_new_order)

        self.btn_catalog = QPushButton("Услуги")
        self.btn_catalog.setStyleSheet(_SECONDARY_BTN_QSS)
        self.btn_catalog.setFixedHeight(30)
        self.btn_catalog.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_catalog.setToolTip("Открыть и редактировать справочник услуг типографии")
        self.btn_catalog.clicked.connect(self._open_services_catalog)

        top_btns.addWidget(self.btn_new_order, 1)
        top_btns.addWidget(self.btn_catalog)
        l_lay.addLayout(top_btns)

        self.search_edit = QLineEdit()
        self.search_edit.setFixedHeight(28)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setPlaceholderText("Поиск: клиент, файл, работа...")
        self.search_edit.textChanged.connect(lambda _: self._search_timer.start())
        l_lay.addWidget(self.search_edit)

        flt_row = QHBoxLayout()
        flt_row.setSpacing(4)
        self.flt_group = QButtonGroup(self)
        self.flt_group.setExclusive(True)
        self._flt_btns: Dict[str, QPushButton] = {}
        for code, lbl in [("active", "Активные"), ("done", "Готовы"), ("all", "Все")]:
            b = QPushButton(lbl)
            b.setCheckable(True)
            b.setProperty("typoFilter", True)
            b.setFixedHeight(26)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, c=code: self._set_status_filter(c))
            self.flt_group.addButton(b)
            self._flt_btns[code] = b
            flt_row.addWidget(b)
        self._flt_btns["active"].setChecked(True)
        l_lay.addLayout(flt_row)

        self.queue_scroll = QScrollArea()
        self.queue_scroll.setObjectName("TypoQueueScroll")
        self.queue_scroll.setWidgetResizable(True)
        self.queue_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.queue_body = QWidget()
        self.queue_body.setObjectName("TypoQueueBody")
        self.queue_lay = QVBoxLayout(self.queue_body)
        self.queue_lay.setContentsMargins(0, 2, 2, 4)
        self.queue_lay.setSpacing(6)
        self.queue_lay.addStretch(1)
        self.queue_scroll.setWidget(self.queue_body)
        l_lay.addWidget(self.queue_scroll, 1)

        # ==================== RIGHT PANE: 5-ORDER VARIANT-2 FEED / FORM ====================
        right_card = QFrame()
        right_card.setObjectName("TypoRightCard")
        r_lay = QVBoxLayout(right_card)
        r_lay.setContentsMargins(0, 0, 0, 0)
        r_lay.setSpacing(0)

        self.right_stack = QStackedWidget()
        self.right_stack.addWidget(self._build_empty_page())
        self.right_stack.addWidget(self._build_feed_page())
        self.right_stack.addWidget(self._build_form_page())
        r_lay.addWidget(self.right_stack, 1)

        self.splitter.addWidget(left_card)
        self.splitter.addWidget(right_card)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([310, 890])
        root.addWidget(self.splitter, 1)

    def _build_empty_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("TypoEmptyBody")
        lay = QVBoxLayout(page)
        lay.addStretch(1)
        lbl = QLabel("<b>Очередь типографии пуста</b><br><br>Нажмите «+ Новый заказ», чтобы добавить первый заказ.")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet("color: #566573; font-size: 10.5pt; background: transparent;")
        btn = QPushButton("+ Новый заказ")
        btn.setStyleSheet(_PRIMARY_BTN_QSS)
        btn.setFixedHeight(32)
        btn.setFixedWidth(180)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(self._start_new_order)
        lay.addWidget(lbl)
        lay.addSpacing(10)
        lay.addWidget(btn, 0, Qt.AlignmentFlag.AlignCenter)
        lay.addStretch(1)
        return page

    def _build_feed_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("TypoFeedPage")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        # Clean 3-column header strip matching Variant 2
        self.feed_hdr_bar = QFrame()
        hdr_bar = self.feed_hdr_bar
        hdr_bar.setObjectName("TypoFeedHeader")
        hdr_bar.setStyleSheet(
            "QFrame#TypoFeedHeader { background-color: #EDF6F0; border: 1px solid #C8DDD0; border-radius: 7px; }"
        )
        hl = QHBoxLayout(hdr_bar)
        hl.setContentsMargins(12, 6, 12, 6)
        hl.setSpacing(12)

        self._feed_h1 = QLabel("Дата время")
        h1 = self._feed_h1
        h1.setFixedWidth(162)
        h1.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h1.setStyleSheet("font-size: 9.2pt; font-weight: 800; color: #145A32; background: transparent;")

        self._feed_h2 = QLabel("Задание и файлы")
        h2 = self._feed_h2
        h2.setStyleSheet("font-size: 9.2pt; font-weight: 800; color: #145A32; background: transparent;")

        self._feed_h3 = QLabel("Статус")
        h3 = self._feed_h3
        h3.setFixedWidth(164)
        h3.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h3.setStyleSheet("font-size: 9.2pt; font-weight: 800; color: #145A32; background: transparent;")

        hl.addWidget(h1)
        hl.addWidget(h2, 1)
        hl.addWidget(h3)
        lay.addWidget(hdr_bar)

        self.feed_scroll = QScrollArea()
        self.feed_scroll.setObjectName("TypoFeedScroll")
        self.feed_scroll.setWidgetResizable(True)
        self.feed_scroll.setFrameShape(QFrame.Shape.NoFrame)

        self.feed_body = QWidget()
        self.feed_body.setObjectName("TypoFeedBody")
        self.feed_lay = QVBoxLayout(self.feed_body)
        self.feed_lay.setContentsMargins(0, 2, 2, 4)
        self.feed_lay.setSpacing(8)
        self.feed_lay.addStretch(1)
        self.feed_scroll.setWidget(self.feed_body)
        lay.addWidget(self.feed_scroll, 1)

        return page

    def _build_form_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setObjectName("TypoFormScroll")

        body = QWidget()
        body.setObjectName("TypoFormBody")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(10)

        self.form_title_lbl = QLabel("Новый заказ")
        self.form_title_lbl.setStyleSheet("font-size: 13.5pt; font-weight: 800; color: #145A32; background: transparent;")
        lay.addWidget(self.form_title_lbl)

        c_row = QHBoxLayout()
        c_row.setSpacing(8)
        self.form_client_box = LiveSearchBox(
            placeholder="Клиент (фирма или Физ. лицо)...",
            pinned_items=[FL_DISPLAY],
            select_all_on_focus=True,
            open_on_empty_click=True,
        )
        self.form_phone_edit = QLineEdit()
        self.form_phone_edit.setFixedHeight(28)
        self.form_phone_edit.setFixedWidth(155)
        self.form_phone_edit.setPlaceholderText("Телефон (необяз.)")

        self.form_urgent_chk = QCheckBox("Срочно")
        self.form_urgent_chk.setStyleSheet("font-weight: 700; color: #C0392B;")

        c_row.addWidget(QLabel("<b>Клиент:</b>"))
        c_row.addWidget(self.form_client_box, 1)
        c_row.addWidget(self.form_phone_edit)
        c_row.addWidget(self.form_urgent_chk)
        lay.addLayout(c_row)

        dl_row = QHBoxLayout()
        dl_row.setSpacing(5)
        self.form_deadline_edit = QLineEdit()
        self.form_deadline_edit.setFixedHeight(28)
        self.form_deadline_edit.setPlaceholderText("Срок (напр.: Сегодня к 17:00)...")
        dl_row.addWidget(QLabel("<b>Срок:</b>"))
        dl_row.addWidget(self.form_deadline_edit, 1)

        btn_form_cal = QPushButton("Календарь")
        btn_form_cal.setIcon(_make_calendar_icon("#1B4F72", size=13))
        btn_form_cal.setIconSize(QSize(13, 13))
        btn_form_cal.setStyleSheet(_BLUE_BTN_QSS)
        btn_form_cal.setFixedHeight(28)
        btn_form_cal.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_form_cal.clicked.connect(self._pick_form_deadline_calendar)
        dl_row.addWidget(btn_form_cal)

        for preset in TYPO_DEADLINE_PRESETS:
            pb = QPushButton(preset)
            pb.setFixedHeight(26)
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.setStyleSheet(
                "QPushButton { background: #F4F7F5; color: #2C3E50; border: 1px solid #C8D6CE; "
                "border-radius: 8px; padding: 0px 8px; font-size: 8.2pt; font-weight: 600; }"
                "QPushButton:hover { background: #E6F7EC; border-color: #198744; color: #145A32; }"
            )
            pb.clicked.connect(lambda _=False, p=preset: self.form_deadline_edit.setText(p))
            dl_row.addWidget(pb)
        lay.addLayout(dl_row)

        self.form_drop_zone = _DropFilesFrame()
        self.form_drop_zone.setObjectName("TypoDropZone")
        self.form_drop_zone.setStyleSheet(
            "QFrame#TypoDropZone { background: #F6FBF8; border: 1.5px dashed #82C99B; border-radius: 8px; }"
        )
        self.form_drop_zone.files_dropped.connect(self._add_draft_files)
        dz_lay = QVBoxLayout(self.form_drop_zone)
        dz_lay.setContentsMargins(10, 8, 10, 8)
        dz_lay.setSpacing(6)

        dz_top = QHBoxLayout()
        dz_hint = QLabel("<b>Файлы:</b> перетащите сюда с флешки / папки или выберите")
        dz_hint.setStyleSheet("color: #2C3E50; font-size: 9pt; background: transparent;")
        btn_pick_f = QPushButton("+ Выбрать файлы...")
        btn_pick_f.setStyleSheet(_SECONDARY_BTN_QSS)
        btn_pick_f.setFixedHeight(26)
        btn_pick_f.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pick_f.clicked.connect(self._pick_draft_files)
        dz_top.addWidget(dz_hint, 1)
        dz_top.addWidget(btn_pick_f)
        dz_lay.addLayout(dz_top)

        self.form_files_host = QWidget()
        self.form_files_host.setObjectName("TypoDraftFilesHost")
        self.form_files_flow = FlowLayout(self.form_files_host, margin=0, h_spacing=6, v_spacing=5)
        dz_lay.addWidget(self.form_files_host)
        lay.addWidget(self.form_drop_zone)

        quick_hdr = QHBoxLayout()
        quick_hdr.setSpacing(6)
        quick_hdr.addWidget(QLabel("<b>Услуги (1 клик — добавить):</b>"))
        quick_hdr.addStretch(1)
        btn_pick_svc = QPushButton("+ Весь справочник")
        btn_pick_svc.setStyleSheet(
            "QPushButton { background: #EAFAF1; color: #145A32; border: 1px solid #82E0AA; "
            "border-radius: 6px; padding: 0px 10px; font-weight: 600; }"
            "QPushButton:hover { background: #D4EFDF; }"
        )
        btn_pick_svc.setFixedHeight(26)
        btn_pick_svc.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pick_svc.clicked.connect(self._pick_services_for_form)

        btn_custom_svc = QPushButton("+ Своя")
        btn_custom_svc.setStyleSheet(_SECONDARY_BTN_QSS)
        btn_custom_svc.setFixedHeight(26)
        btn_custom_svc.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_custom_svc.clicked.connect(
            lambda: self._append_form_service_row({"name": "", "qty": 1, "unit": "шт", "price": 0, "done": False})
        )
        quick_hdr.addWidget(btn_pick_svc)
        quick_hdr.addWidget(btn_custom_svc)
        lay.addLayout(quick_hdr)

        self.quick_svcs_host = QWidget()
        self.quick_svcs_host.setObjectName("TypoQuickSvcsHost")
        self.quick_svcs_flow = FlowLayout(self.quick_svcs_host, margin=0, h_spacing=6, v_spacing=5)
        lay.addWidget(self.quick_svcs_host)

        self.form_works_lay = QVBoxLayout()
        self.form_works_lay.setContentsMargins(0, 0, 0, 0)
        self.form_works_lay.setSpacing(5)
        lay.addLayout(self.form_works_lay)

        cm_row = QHBoxLayout()
        cm_row.addWidget(QLabel("<b>Комментарий:</b>"))
        self.form_comment_edit = QLineEdit()
        self.form_comment_edit.setFixedHeight(28)
        self.form_comment_edit.setPlaceholderText("Бумага, без полей, обрезать край, позвонить по готовности...")
        cm_row.addWidget(self.form_comment_edit, 1)
        lay.addLayout(cm_row)

        bot = QHBoxLayout()
        bot.setSpacing(8)
        self.form_total_lbl = QLabel("Итого: 0 ₽")
        self.form_total_lbl.setStyleSheet("font-size: 12pt; font-weight: 800; color: #145A32; background: transparent;")

        btn_cancel = QPushButton("Отмена")
        btn_cancel.setStyleSheet(_SECONDARY_BTN_QSS)
        btn_cancel.setFixedHeight(32)
        btn_cancel.setMinimumWidth(90)
        btn_cancel.clicked.connect(self._cancel_form)

        self.btn_form_save = QPushButton("+ Добавить в очередь")
        self.btn_form_save.setStyleSheet(_PRIMARY_BTN_QSS)
        self.btn_form_save.setFixedHeight(32)
        self.btn_form_save.setMinimumWidth(180)
        self.btn_form_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_form_save.clicked.connect(self._save_form_order)

        bot.addWidget(self.form_total_lbl)
        bot.addStretch(1)
        bot.addWidget(btn_cancel)
        bot.addWidget(self.btn_form_save)
        lay.addLayout(bot)

        lay.addStretch(1)
        scroll.setWidget(body)
        return scroll

    def _apply_styles(self) -> None:
        p = self._palette_cfg
        bg = p.get("bg", "#F0F4F2")
        card = p.get("card", "#F5FAF7")
        border = p.get("border", "#C8D8CE")
        header = p.get("header", "#145A32")
        accent = p.get("accent", "#198744")
        accent_hover = p.get("accent_hover", "#145A32")
        sel = p.get("selection", "#E6F7EC")

        self.setStyleSheet(
            f"""
            TypographyTab {{
                background-color: {bg};
            }}
            QFrame#TypoLeftCard, QFrame#TypoRightCard {{
                background-color: #FFFFFF;
                border: 1.5px solid {border};
                border-radius: 10px;
            }}
            QScrollArea#TypoQueueScroll, QWidget#TypoQueueBody,
            QScrollArea#TypoFeedScroll, QWidget#TypoFeedBody {{
                background-color: transparent;
            }}
            QWidget#TypoFeedPage, QScrollArea#TypoFormScroll, QWidget#TypoFormBody, QWidget#TypoEmptyBody {{
                background-color: #FFFFFF;
                border-radius: 10px;
            }}
            QWidget#TypoDraftFilesHost, QWidget#TypoQuickSvcsHost {{
                background-color: transparent;
            }}
            QPushButton[typoFilter="true"] {{
                background-color: {card};
                border: 1px solid {border};
                border-radius: 9px;
                padding: 0px 8px;
                font-size: 8.4pt;
                font-weight: 600;
                color: #34495E;
            }}
            QPushButton[typoFilter="true"]:hover:!checked {{
                background-color: {sel};
            }}
            QPushButton[typoFilter="true"]:checked {{
                background-color: {accent};
                border-color: {header};
                color: #FFFFFF;
            }}
            """
        )
        accent_btn_qss = (
            f"QPushButton {{ background-color: {accent}; border: 1px solid {header}; border-radius: 6px; "
            f"color: #FFFFFF; font-weight: 700; padding: 0px 14px; }}"
            f"QPushButton:hover {{ background-color: {accent_hover}; }}"
        )
        self.btn_new_order.setStyleSheet(accent_btn_qss)
        self.btn_form_save.setStyleSheet(accent_btn_qss)
        self.feed_hdr_bar.setStyleSheet(
            f"QFrame#TypoFeedHeader {{ background-color: {card}; border: 1px solid {border}; border-radius: 7px; }}"
        )
        hdr_lbl_qss = f"font-size: 9.2pt; font-weight: 800; color: {header}; background: transparent;"
        self._feed_h1.setStyleSheet(hdr_lbl_qss)
        self._feed_h2.setStyleSheet(hdr_lbl_qss)
        self._feed_h3.setStyleSheet(hdr_lbl_qss)
        self.form_title_lbl.setStyleSheet(f"font-size: 13.5pt; font-weight: 800; color: {header}; background: transparent;")

    @staticmethod
    def _clear_layout_widgets(layout) -> None:
        while layout.count():
            it = layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    # ==================== REFRESH, LEFT QUEUE & RIGHT 5-ORDER FEED ====================
    def refresh_all(self) -> None:
        self.form_client_box.set_items(self.cache_db.get_all_orgs(by_frequency=True), keep_text=True)
        self._update_filter_counts()
        orders = self._query_filtered_orders()
        if not orders and self._status_filter == "active":
            all_orders = self.cache_db.get_typo_orders(status="", query=self.search_edit.text().strip())
            if all_orders:
                self._status_filter = "all"
                self._flt_btns["all"].setChecked(True)
        self._rebuild_both_panes()

    def _check_day_rollover(self) -> None:
        today = date.today()
        if today != self._last_rendered_date:
            self._last_rendered_date = today
            self._rebuild_both_panes()

    def _rebuild_both_panes(self) -> None:
        self._last_rendered_date = date.today()
        self._rebuild_queue()
        if self.right_stack.currentIndex() != 2:
            self._rebuild_right_feed()

    def _query_filtered_orders(self) -> List[Dict[str, Any]]:
        st = "" if self._status_filter == "all" else self._status_filter
        return self.cache_db.get_typo_orders(
            status=st,
            query=self.search_edit.text().strip(),
        )

    def _update_filter_counts(self) -> None:
        counts = self.cache_db.get_typo_status_counts()
        active_cnt = int(counts.get("new", 0)) + int(counts.get("in_progress", 0))
        labels = [
            ("active", "Активные", active_cnt),
            ("done", "Готовы", int(counts.get("done", 0))),
            ("all", "Все", int(counts.get("all", 0))),
        ]
        for code, lbl, cnt in labels:
            btn = self._flt_btns.get(code)
            if btn is not None:
                btn.setText(f"{lbl} ({cnt})" if cnt > 0 else lbl)

    def _set_status_filter(self, code: str) -> None:
        self._status_filter = code
        self._show_all_feed = False
        self._rebuild_both_panes()

    def _rebuild_queue(self) -> None:
        while self.queue_lay.count() > 1:
            it = self.queue_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        orders = self._query_filtered_orders()
        if not orders:
            empty_txt = "Активных заказов нет" if self._status_filter == "active" else "Заказов пока нет"
            empty = QLabel(empty_txt)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet("color: #7F8C8D; padding: 28px 8px; font-size: 9pt; background: transparent;")
            self.queue_lay.insertWidget(0, empty)
            return

        my_uid = str(self.config.get_user_id() or "")
        for idx, o in enumerate(orders):
            uid = str(o.get("order_uid") or "")
            card = _TypoOrderCard(o, selected=(uid == self._selected_order_uid), my_uid=my_uid, palette_cfg=self._palette_cfg)
            card.clicked.connect(self._select_order)
            self.queue_lay.insertWidget(idx, card)

    def _rebuild_right_feed(self) -> None:
        self._feed_row_widgets.clear()
        while self.feed_lay.count() > 1:
            it = self.feed_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        all_filtered = self._query_filtered_orders()
        orders = [
            o for o in all_filtered
            if not (
                normalize_typo_status(o.get("status")) == "done"
                and str(o.get("order_uid") or "") in self._dismissed_done_uids
                and str(o.get("order_uid") or "") != self._selected_order_uid
            )
        ]
        if not orders:
            self.right_stack.setCurrentIndex(0)
            return

        self.right_stack.setCurrentIndex(1)
        limit = len(orders) if self._show_all_feed else self.FEED_DEFAULT_LIMIT
        shown = list(orders[:limit])

        # If user clicked an order outside top-5 on the left, make sure it is shown & scrolled to!
        if self._selected_order_uid and all(str(o.get("order_uid") or "") != self._selected_order_uid for o in shown):
            for o in orders:
                if str(o.get("order_uid") or "") == self._selected_order_uid:
                    shown.insert(0, o)
                    break

        my_uid = str(self.config.get_user_id() or "")
        online_uids = {str(p.get("uid") or "") for p in self._online_peers if p.get("uid")}

        for idx, o in enumerate(shown):
            uid = str(o.get("order_uid") or "")
            row_w = _TypoFeedRow(
                o,
                highlighted=(uid == self._selected_order_uid),
                my_uid=my_uid,
                online_peer_uids=online_uids,
                downloading_keys=self._downloading_files,
                palette_cfg=self._palette_cfg,
            )
            row_w.accept_deadline_clicked.connect(self._accept_order_deadline)
            row_w.custom_deadline_clicked.connect(self._set_custom_order_deadline)
            row_w.advance_status_clicked.connect(self._advance_order_status)
            row_w.rollback_status_clicked.connect(self._rollback_order_status)
            row_w.toggle_work_clicked.connect(self._toggle_work_item_done)
            row_w.file_open_clicked.connect(self._on_row_file_open)
            row_w.file_reveal_clicked.connect(_reveal_local_path)
            row_w.file_remove_clicked.connect(self._remove_file_from_order)
            row_w.row_files_dropped.connect(self._attach_files_to_order)
            row_w.action_edit_clicked.connect(self._edit_order_by_uid)
            row_w.action_add_work_clicked.connect(self._add_work_to_order)
            row_w.action_add_files_clicked.connect(self._pick_files_for_order)
            row_w.action_open_folder_clicked.connect(self._open_order_folder_by_uid)
            row_w.action_history_clicked.connect(self._show_order_history_dialog)
            row_w.action_delete_clicked.connect(self._delete_order_by_uid)

            self._feed_row_widgets[uid] = row_w
            self.feed_lay.insertWidget(idx, row_w)

        if len(orders) > self.FEED_DEFAULT_LIMIT:
            more_btn = QPushButton(
                f"Свернуть до {self.FEED_DEFAULT_LIMIT} ближайших"
                if self._show_all_feed
                else f"Показать все заказы ({len(orders)})"
            )
            more_btn.setStyleSheet(_SECONDARY_BTN_QSS)
            more_btn.setFixedHeight(28)
            more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            more_btn.clicked.connect(self._toggle_show_all_feed)
            self.feed_lay.insertWidget(len(shown), more_btn)

    def _toggle_show_all_feed(self) -> None:
        self._show_all_feed = not self._show_all_feed
        self._rebuild_right_feed()

    def _select_order(self, order_uid: str) -> None:
        if order_uid in self._dismissed_done_uids:
            self._dismissed_done_uids.discard(order_uid)
            self._save_dismissed_done_uids()
        self._selected_order_uid = order_uid
        self._rebuild_queue()
        self._rebuild_right_feed()
        target_w = self._feed_row_widgets.get(order_uid)
        if target_w is not None:
            QTimer.singleShot(20, lambda w=target_w: self.feed_scroll.ensureWidgetVisible(w, 0, 20))

    # ==================== ORDER MUTATIONS ====================
    def _commit_order_update(self, order: Dict[str, Any], history_action: str = "") -> None:
        prof = self.config.get_user_profile()
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M")
        order["updated_by_name"] = prof["user_name"]
        order["updated_at"] = now_str
        order["updated_ts"] = datetime.now().timestamp()

        if history_action:
            hist = parse_json_list(order.get("history_json"))
            hist.append({"ts": now_str[-5:], "user": prof["user_name"], "text": history_action})
            order["history_json"] = json.dumps(hist[-20:], ensure_ascii=False)

        saved = self.cache_db.upsert_typo_order(order, from_remote=False)
        self.cache_db.append_recovery_journal("typo", saved, action="delete" if saved.get("deleted") else "upsert")

        main_tbl = self.config.get_main_table()
        if main_tbl:
            self.cache_db.replace_pending_typo_orders_sync(main_tbl["spreadsheet_id"], main_tbl["name"])

        self._update_filter_counts()
        if saved.get("deleted") and self._selected_order_uid == saved.get("order_uid"):
            self._selected_order_uid = ""
        self.right_stack.setCurrentIndex(1)
        self._rebuild_both_panes()

        broadcast_order = dict(saved)
        clean_files = []
        for f in parse_json_list(saved.get("files_json")):
            fc = dict(f)
            fc.pop("local_path", None)
            clean_files.append(fc)
        broadcast_order["files_json"] = json.dumps(clean_files, ensure_ascii=False)

        self.orders_changed.emit({"order": broadcast_order, "action": history_action})

    def _accept_order_deadline(self, order_uid: str) -> None:
        order = self.cache_db.get_typo_order(order_uid)
        if not order:
            return
        prof = self.config.get_user_profile()
        req = str(order.get("deadline_requested") or "").strip()
        agreed = _normalize_deadline_for_storage(req, ref_date=_parse_created_date(str(order.get("created_at") or ""))) or "Согласовано"
        order["deadline_agreed"] = agreed
        order["deadline_status"] = "accepted"
        order["deadline_by"] = prof["user_name"]
        self._commit_order_update(order, f"Срок согласован: {agreed}")

    def _set_custom_order_deadline(self, order_uid: str) -> None:
        order = self.cache_db.get_typo_order(order_uid)
        if not order:
            return
        client = str(order.get("client") or "Заказ")
        dlg = _TypoCalendarTimeDialog(title_hint=f"Срок готовности — {client}", parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        custom_time = dlg.deadline_text()
        if not custom_time:
            return
        prof = self.config.get_user_profile()
        order["deadline_agreed"] = custom_time
        order["deadline_status"] = "custom"
        order["deadline_by"] = prof["user_name"]
        self._commit_order_update(order, f"Новое время готовности: {custom_time}")

    def _advance_order_status(self, order_uid: str) -> None:
        order = self.cache_db.get_typo_order(order_uid)
        if not order:
            return
        cur = normalize_typo_status(order.get("status"))
        if cur == "new":
            self._dismissed_done_uids.discard(order_uid)
            order["status"] = "in_progress"
            self._commit_order_update(order, "Взят в работу")
        elif cur == "in_progress":
            self._dismissed_done_uids.discard(order_uid)
            order["status"] = "done"
            its = parse_json_list(order.get("items_json"))
            for x in its:
                x["done"] = True
            order["items_json"] = json.dumps(its, ensure_ascii=False)
            if str(order.get("deadline_status") or "").strip().lower() == "pending":
                prof = self.config.get_user_profile()
                order["deadline_status"] = "accepted"
                order["deadline_agreed"] = str(order.get("deadline_requested") or "Выполнено")
                order["deadline_by"] = prof["user_name"]
            self._commit_order_update(order, "Заказ готов")
        elif cur == "done":
            self._dismissed_done_uids.add(order_uid)
            self._save_dismissed_done_uids()
            if self._selected_order_uid == order_uid:
                self._selected_order_uid = ""
            self._rebuild_both_panes()
            self.status_message.emit("Готовый заказ убран из правой ленты (доступен слева в разделе «Готовы»).")

    def _rollback_order_status(self, order_uid: str) -> None:
        order = self.cache_db.get_typo_order(order_uid)
        if not order:
            return
        cur = normalize_typo_status(order.get("status"))
        if cur == "done":
            self._dismissed_done_uids.discard(order_uid)
            self._save_dismissed_done_uids()
            order["status"] = "in_progress"
            self._commit_order_update(order, "Откат статуса: Готов → В работе")
        elif cur == "in_progress":
            order["status"] = "new"
            self._commit_order_update(order, "Откат статуса: В работе → Новый")

    def _toggle_work_item_done(self, order_uid: str, item_idx: int, checked: bool) -> None:
        order = self.cache_db.get_typo_order(order_uid)
        if not order:
            return
        items = parse_json_list(order.get("items_json"))
        if not (0 <= item_idx < len(items)):
            return
        items[item_idx]["done"] = bool(checked)
        order["items_json"] = json.dumps(items, ensure_ascii=False)
        act_txt = f"{'Выполнено' if checked else 'Снято'}: {items[item_idx].get('name', '')}"
        if checked and all(bool(x.get("done")) for x in items):
            order["status"] = "done"
            if str(order.get("deadline_status") or "").strip().lower() == "pending":
                prof = self.config.get_user_profile()
                order["deadline_status"] = "accepted"
                order["deadline_agreed"] = str(order.get("deadline_requested") or "Выполнено")
                order["deadline_by"] = prof["user_name"]
            act_txt = "Все работы выполнены — Заказ готов"
        elif checked and order.get("status") == "new":
            order["status"] = "in_progress"
        elif (not checked) and order.get("status") == "done":
            order["status"] = "in_progress"
        self._commit_order_update(order, act_txt)

    def _on_row_file_open(self, order_uid: str, file_uid: str, fname: str, owner_uid: str, local_path: str) -> None:
        if local_path and Path(local_path).is_file():
            _open_local_path(local_path)
            return
        self._request_file_download(order_uid, file_uid, fname, owner_uid, open_after=True)

    def _add_work_to_order(self, order_uid: str) -> None:
        order = self.cache_db.get_typo_order(order_uid)
        if not order:
            return
        dlg = TypoServicePickerDialog(self.cache_db, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            picked = dlg.selected_items()
            if picked:
                items = parse_json_list(order.get("items_json"))
                items.extend(picked)
                order["items_json"] = json.dumps(items, ensure_ascii=False)
                self._commit_order_update(order, f"Добавил работу ({len(picked)})")

    def _pick_files_for_order(self, order_uid: str) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Выберите файлы для добавления в заказ")
        if paths:
            self._attach_files_to_order(order_uid, paths)

    def _attach_files_to_order(self, order_uid: str, paths: List[str]) -> None:
        order = self.cache_db.get_typo_order(order_uid)
        if not order or not paths:
            return
        prof = self.config.get_user_profile()
        files = parse_json_list(order.get("files_json"))
        added = 0
        order_dir = _resolve_order_folder(order, fallback_uid=order_uid, create=True)
        for p in paths:
            copied = _copy_file_into_order_dir(p, order_uid, dest_dir=order_dir)
            if copied is not None:
                dest_path, clean_name, fsize = copied
                info = inspect_typo_file(str(dest_path))
                files.append(
                    {
                        "file_uid": uuid.uuid4().hex[:10],
                        "name": clean_name,
                        "size": fsize,
                        "owner_uid": prof["user_id"],
                        "owner_name": prof["user_name"],
                        "local_path": str(dest_path),
                        "meta_badge": info.get("meta_badge", ""),
                        "detected_qty": int(info.get("detected_qty") or 0),
                        "unknown_qty": bool(info.get("unknown_qty")),
                    }
                )
                added += 1
        if added > 0:
            order["files_json"] = json.dumps(files, ensure_ascii=False)
            self._commit_order_update(order, f"Добавил файлов: {added}")

    def _remove_file_from_order(self, order_uid: str, file_uid: str) -> None:
        order = self.cache_db.get_typo_order(order_uid)
        if not order:
            return
        files = parse_json_list(order.get("files_json"))
        new_files = [f for f in files if str(f.get("file_uid") or "") != file_uid]
        if len(new_files) != len(files):
            order["files_json"] = json.dumps(new_files, ensure_ascii=False)
            self._commit_order_update(order, "Удалил файл из заказа")

    def _open_order_folder_by_uid(self, order_uid: str) -> None:
        order = self.cache_db.get_typo_order(order_uid)
        d = _resolve_order_folder(order, fallback_uid=order_uid, create=True)
        _open_local_path(str(d))

    def _show_order_history_dialog(self, order_uid: str) -> None:
        order = self.cache_db.get_typo_order(order_uid)
        if not order:
            return
        hist = parse_json_list(order.get("history_json"))
        if not hist:
            QMessageBox.information(self, "История заказа", "История действий по заказу пока пуста.")
            return
        lines = [f"• {h.get('ts', '')} — {h.get('text', '')} ({h.get('user', '')})" for h in hist]
        QMessageBox.information(self, f"История — {order.get('client', '')}", "\n".join(lines))

    def _delete_order_by_uid(self, order_uid: str) -> None:
        order = self.cache_db.get_typo_order(order_uid)
        if not order:
            return
        ans = QMessageBox.question(
            self,
            "Удалить заказ",
            f"Удалить заказ клиента «{order.get('client', '')}»?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            order["deleted"] = 1
            self._commit_order_update(order, "Удалил заказ")

    # ==================== LAN P2P FILE DOWNLOAD ====================
    def _request_file_download(
        self,
        order_uid: str,
        file_uid: str,
        file_name: str,
        owner_uid: str,
        open_after: bool = False,
    ) -> None:
        key = (order_uid, file_uid)
        if key in self._downloading_files:
            return
        self._downloading_files.add(key)
        if open_after:
            self._open_after_download.add(key)
        if self.right_stack.currentIndex() == 1:
            self._rebuild_right_feed()
        self.status_message.emit(f"Скачивание «{file_name}» по локальной сети...")
        self.download_file_requested.emit(order_uid, file_uid, file_name, owner_uid)

    def on_file_downloaded(
        self,
        order_uid: str,
        file_uid: str,
        local_path: str,
        ok: bool,
        err: str,
    ) -> None:
        key = (order_uid, file_uid)
        self._downloading_files.discard(key)
        should_open = key in self._open_after_download
        self._open_after_download.discard(key)

        if ok and local_path:
            self.cache_db.set_typo_file_local_path(order_uid, file_uid, local_path)
            self.status_message.emit(f"Файл загружен: {Path(local_path).name}")
            if should_open:
                _open_local_path(local_path)
        else:
            self.status_message.emit(f"Типография: {err or 'не удалось скачать файл'}")
            QMessageBox.warning(
                self,
                "Скачивание файла по локальной сети",
                f"Не удалось скачать файл:\n{err or 'Компьютер коллеги недоступен.'}\n\n"
                "Убедитесь, что у коллеги открыт X-Сервис в одной локальной сети.",
            )

        if self.right_stack.currentIndex() == 1:
            self._rebuild_right_feed()

    def resolve_local_file_for_peer(self, order_uid: str, file_uid: str) -> Optional[Path]:
        order = self.cache_db.get_typo_order(order_uid)
        if not order:
            return None
        for f in parse_json_list(order.get("files_json")):
            if str(f.get("file_uid") or "") == str(file_uid or ""):
                lp = str(f.get("local_path") or "").strip()
                if lp and Path(lp).is_file():
                    return Path(lp)
        return None

    def on_remote_order_event(self, event_data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
        order_data = event_data.get("order")
        if not isinstance(order_data, dict) or not order_data.get("order_uid"):
            return None, ""
        saved = self.cache_db.upsert_typo_order(order_data, from_remote=True)
        action_txt = str(event_data.get("action") or "")

        self._update_filter_counts()
        self._rebuild_both_panes()
        return saved, action_txt

    # ==================== QUICK NEW / EDIT ORDER FORM ====================
    def _pick_form_deadline_calendar(self) -> None:
        dlg = _TypoCalendarTimeDialog(title_hint="Выбор даты и времени готовности", parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.deadline_text():
            self.form_deadline_edit.setText(dlg.deadline_text())

    def _rebuild_quick_service_pills(self) -> None:
        self._clear_layout_widgets(self.quick_svcs_flow)
        all_svcs = self.cache_db.get_typo_services()
        preferred_keywords = [
            "10×15 глянц",
            "а4 ч/б (80",
            "а4 цветная (текст",
            "а3 ч/б",
            "ламинирование а4",
            "сканирование а4",
            "ксерокопия а4 ч/б",
        ]
        chosen: List[Dict[str, Any]] = []
        used_ids: Set[int] = set()
        for kw in preferred_keywords:
            for s in all_svcs:
                sid = int(s.get("id") or 0)
                if sid not in used_ids and kw in str(s.get("name") or "").lower():
                    chosen.append(s)
                    used_ids.add(sid)
                    break
        for s in all_svcs:
            if len(chosen) >= 7:
                break
            sid = int(s.get("id") or 0)
            if sid not in used_ids:
                chosen.append(s)
                used_ids.add(sid)

        for svc in chosen:
            nm = str(svc.get("name") or "").strip()
            short_nm = nm.replace("Печать ", "").replace(" (80 г/м²)", "").replace(" (текст / графика)", "")
            if len(short_nm) > 22:
                short_nm = short_nm[:20] + "…"
            pr = int(svc.get("price") or 0)
            lbl = f"{short_nm} ({pr} ₽)" if pr > 0 else short_nm
            pb = QPushButton(lbl)
            pb.setFixedHeight(26)
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.setToolTip(f"Добавить в заказ: {nm} ({format_rub(pr)}/{svc.get('unit') or 'шт'})")
            pb.setStyleSheet(
                "QPushButton { background: #FFFFFF; color: #145A32; border: 1px solid #82E0AA; "
                "border-radius: 13px; padding: 0px 10px; font-size: 8.4pt; font-weight: 600; }"
                "QPushButton:hover { background: #E6F7EC; border-color: #198744; }"
            )
            pb.clicked.connect(lambda _=False, s=dict(svc): self._quick_add_service(s))
            self.quick_svcs_flow.addWidget(pb)

    def _quick_add_service(self, svc: Dict[str, Any]) -> None:
        name = str(svc.get("name") or "").strip()
        if not name:
            return
        for r in self._form_service_rows:
            if r["ed_name"].text().strip().lower() == name.lower():
                r["sp_qty"].setValue(int(r["sp_qty"].value()) + 1)
                return
        det_qty = self._detected_total_qty_from_draft_files()
        self._append_form_service_row(
            {
                "item_uid": uuid.uuid4().hex[:10],
                "name": name,
                "qty": max(1, det_qty),
                "unit": str(svc.get("unit") or "шт"),
                "price": int(svc.get("price") or 0),
                "done": False,
            }
        )

    def _start_new_order(self) -> None:
        self._editing_order_uid = ""
        self._draft_order_uid = uuid.uuid4().hex[:14]
        self._draft_files = []
        self._clear_form_service_rows()
        self._rebuild_quick_service_pills()

        self.form_title_lbl.setText("Новый заказ")
        self.btn_form_save.setText("+ Добавить в очередь")
        self.form_client_box.set_items(self.cache_db.get_all_orgs(by_frequency=True), keep_text=False)
        self.form_client_box.setText(FL_DISPLAY)
        self.form_phone_edit.clear()
        self.form_urgent_chk.setChecked(False)
        self.form_deadline_edit.clear()
        self.form_comment_edit.clear()
        self._rebuild_draft_files_ui()
        self._recalc_form_total()
        self.right_stack.setCurrentIndex(2)
        self.form_client_box.setFocus()

    def _edit_order_by_uid(self, order_uid: str) -> None:
        order = self.cache_db.get_typo_order(order_uid)
        if not order:
            return

        self._editing_order_uid = str(order["order_uid"])
        self._draft_order_uid = self._editing_order_uid
        self._draft_files = parse_json_list(order.get("files_json"))
        self._clear_form_service_rows()
        self._rebuild_quick_service_pills()

        self.form_title_lbl.setText(f"Редактировать заказ — {order.get('client', '')}")
        self.btn_form_save.setText("Сохранить изменения")
        self.form_client_box.set_items(self.cache_db.get_all_orgs(by_frequency=True), keep_text=False)
        cl = str(order.get("client") or "")
        self.form_client_box.setText(FL_DISPLAY if is_individual_client(cl) else cl)
        self.form_phone_edit.setText(str(order.get("phone") or ""))
        self.form_urgent_chk.setChecked(bool(order.get("urgent")))
        self.form_deadline_edit.setText(_format_live_deadline_inline({"deadline_requested": order.get("deadline_requested"), "created_at": order.get("created_at")}))
        self.form_comment_edit.setText(str(order.get("comment") or ""))

        for it in parse_json_list(order.get("items_json")):
            self._append_form_service_row(it)

        self._rebuild_draft_files_ui()
        self._recalc_form_total()
        self.right_stack.setCurrentIndex(2)

    def _cancel_form(self) -> None:
        self._rebuild_right_feed()

    def _pick_draft_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Выберите файлы клиента (с флешки, из загрузок...)")
        if paths:
            self._add_draft_files(paths)

    def _add_draft_files(self, paths: List[str]) -> None:
        prof = self.config.get_user_profile()
        existing_ord = self.cache_db.get_typo_order(self._editing_order_uid) if self._editing_order_uid else None
        dest_dir = _resolve_order_folder(existing_ord, fallback_uid=self._draft_order_uid, create=True)
        for p in paths:
            copied = _copy_file_into_order_dir(p, self._draft_order_uid, dest_dir=dest_dir)
            if copied is not None:
                dest_path, clean_name, fsize = copied
                info = inspect_typo_file(str(dest_path))
                self._draft_files.append(
                    {
                        "file_uid": uuid.uuid4().hex[:10],
                        "name": clean_name,
                        "size": fsize,
                        "owner_uid": prof["user_id"],
                        "owner_name": prof["user_name"],
                        "local_path": str(dest_path),
                        "meta_badge": info.get("meta_badge", ""),
                        "detected_qty": int(info.get("detected_qty") or 0),
                        "unknown_qty": bool(info.get("unknown_qty")),
                    }
                )
        self._rebuild_draft_files_ui()
        self._apply_detected_qty_to_form()

    def _rebuild_draft_files_ui(self) -> None:
        self._clear_layout_widgets(self.form_files_flow)
        if not self._draft_files:
            self.form_files_host.setVisible(False)
            return
        self.form_files_host.setVisible(True)
        for idx, f in enumerate(self._draft_files):
            nm = str(f.get("name") or "")
            sz = int(f.get("size") or 0)
            mbadge = str(f.get("meta_badge") or "").strip()
            lpath = str(f.get("local_path") or "").strip()
            chip = _TypoFileChip(
                filename=nm,
                size_bytes=sz,
                meta_badge=mbadge,
                has_local=bool(lpath and Path(lpath).is_file()),
                is_downloading=False,
            )
            if lpath and Path(lpath).is_file():
                chip.open_requested.connect(lambda p=lpath: _open_local_path(p))
                chip.reveal_requested.connect(lambda p=lpath: _reveal_local_path(p))
            chip.remove_requested.connect(lambda i=idx: self._remove_draft_file(i))
            self.form_files_flow.addWidget(chip)

    def _remove_draft_file(self, idx: int) -> None:
        if 0 <= idx < len(self._draft_files):
            self._draft_files.pop(idx)
            self._rebuild_draft_files_ui()

    def _clear_form_service_rows(self) -> None:
        self._form_service_rows.clear()
        self._clear_layout_widgets(self.form_works_lay)

    def _detected_total_qty_from_draft_files(self) -> int:
        return sum(max(0, int(f.get("detected_qty") or 0)) for f in self._draft_files)

    def _apply_detected_qty_to_form(self) -> None:
        det_qty = self._detected_total_qty_from_draft_files()
        if det_qty <= 1:
            return
        for r in self._form_service_rows:
            if int(r["sp_qty"].value()) == 1:
                r["sp_qty"].setValue(det_qty)

    def _pick_services_for_form(self) -> None:
        dlg = TypoServicePickerDialog(self.cache_db, parent=self)
        det_qty = self._detected_total_qty_from_draft_files()
        if det_qty > 1:
            dlg.qty_spin.setValue(det_qty)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            for item in dlg.selected_items():
                self._append_form_service_row(item)

    def _append_form_service_row(self, item: Dict[str, Any]) -> None:
        row_w = QFrame()
        row_w.setStyleSheet("QFrame { background: #FFFFFF; border: 1px solid #DCE6DF; border-radius: 6px; }")
        rl = QHBoxLayout(row_w)
        rl.setContentsMargins(6, 4, 6, 4)
        rl.setSpacing(6)

        ed_name = QLineEdit(str(item.get("name") or ""))
        ed_name.setFixedHeight(26)
        ed_name.setPlaceholderText("Название работы (например: Печать А3 ч/б)")

        sp_qty = QSpinBox()
        sp_qty.setRange(1, 99999)
        sp_qty.setValue(max(1, int(item.get("qty") or 1)))
        sp_qty.setFixedSize(72, 26)

        ed_unit = QLineEdit(str(item.get("unit") or "шт"))
        ed_unit.setFixedSize(50, 26)
        ed_unit.setAlignment(Qt.AlignmentFlag.AlignCenter)

        sp_price = QSpinBox()
        sp_price.setRange(0, 500000)
        sp_price.setSingleStep(5)
        sp_price.setSuffix(" ₽")
        sp_price.setValue(max(0, int(item.get("price") or 0)))
        sp_price.setFixedSize(92, 26)

        sub_lbl = QLabel("")
        sub_lbl.setFixedWidth(72)
        sub_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        sub_lbl.setStyleSheet("font-weight: 700; color: #145A32; border: none; background: transparent;")

        b_rm = QToolButton()
        b_rm.setText("×")
        b_rm.setFixedSize(22, 22)
        b_rm.setStyleSheet("QToolButton { border: none; color: #95A5A6; font-weight: 700; font-size: 11pt; } QToolButton:hover { color: #C0392B; }")

        row_meta = {
            "widget": row_w,
            "item_uid": str(item.get("item_uid") or uuid.uuid4().hex[:10]),
            "done": bool(item.get("done", False)),
            "ed_name": ed_name,
            "sp_qty": sp_qty,
            "ed_unit": ed_unit,
            "sp_price": sp_price,
            "sub_lbl": sub_lbl,
        }

        sp_qty.valueChanged.connect(lambda _v: self._recalc_form_total())
        sp_price.valueChanged.connect(lambda _v: self._recalc_form_total())
        b_rm.clicked.connect(lambda _=False, rm=row_meta: self._remove_form_service_row(rm))

        rl.addWidget(ed_name, 1)
        rl.addWidget(sp_qty)
        rl.addWidget(ed_unit)
        rl.addWidget(sp_price)
        rl.addWidget(sub_lbl)
        rl.addWidget(b_rm)

        self._form_service_rows.append(row_meta)
        self.form_works_lay.addWidget(row_w)
        self._recalc_form_total()

    def _remove_form_service_row(self, row_meta: Dict[str, Any]) -> None:
        if row_meta in self._form_service_rows:
            self._form_service_rows.remove(row_meta)
        w = row_meta.get("widget")
        if w is not None:
            self.form_works_lay.removeWidget(w)
            w.hide()
            w.setParent(None)
            w.deleteLater()
        self._recalc_form_total()

    def _recalc_form_total(self) -> None:
        total = 0
        for r in self._form_service_rows:
            sub = int(r["sp_qty"].value()) * int(r["sp_price"].value())
            r["sub_lbl"].setText(format_rub(sub) if sub > 0 else "—")
            total += sub
        self.form_total_lbl.setText(f"Итого: {format_rub(total)}")

    def _save_form_order(self) -> None:
        raw_client = self.form_client_box.text().strip()
        client = FL_DISPLAY if is_individual_client(raw_client) else raw_client
        if not client:
            QMessageBox.warning(self, "Проверка", "Укажите клиента (или выберите «Физ. лицо»).")
            self.form_client_box.setFocus()
            return

        items_out: List[Dict[str, Any]] = []
        for r in self._form_service_rows:
            nm = r["ed_name"].text().strip()
            if not nm:
                continue
            items_out.append(
                {
                    "item_uid": r["item_uid"],
                    "name": nm,
                    "qty": int(r["sp_qty"].value()),
                    "unit": r["ed_unit"].text().strip() or "шт",
                    "price": int(r["sp_price"].value()),
                    "done": bool(r["done"]),
                }
            )

        if not items_out and not self._draft_files:
            QMessageBox.warning(
                self,
                "Проверка",
                "Добавьте хотя бы одну услугу или прикрепите файл клиента.",
            )
            return

        prof = self.config.get_user_profile()
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M")

        if self._editing_order_uid:
            existing = self.cache_db.get_typo_order(self._editing_order_uid) or {}
            order = dict(existing)
            order["order_uid"] = self._editing_order_uid
            order["client"] = client
            order["phone"] = self.form_phone_edit.text().strip()
            order["urgent"] = 1 if self.form_urgent_chk.isChecked() else 0
            order["items_json"] = json.dumps(items_out, ensure_ascii=False)
            order["files_json"] = json.dumps(self._draft_files, ensure_ascii=False)
            new_req = _normalize_deadline_for_storage(self.form_deadline_edit.text().strip())
            if new_req != str(existing.get("deadline_requested") or "").strip():
                order["deadline_requested"] = new_req
                order["deadline_status"] = "pending"
                order["deadline_agreed"] = ""
                order["deadline_by"] = ""
            order["comment"] = self.form_comment_edit.text().strip()
            self._selected_order_uid = self._editing_order_uid
            self._commit_order_update(order, "Изменил заказ")
        else:
            onum = self.cache_db.next_typo_order_num()
            phone_val = self.form_phone_edit.text().strip()
            final_dir = get_typo_order_dir(
                self._draft_order_uid,
                order_num=onum,
                client=client,
                phone=phone_val,
                created_at=now_str,
                create=bool(self._draft_files),
            )
            if self._draft_files:
                self._draft_files = _relocate_draft_files_to_final_dir(self._draft_files, final_dir)
            order = {
                "order_uid": self._draft_order_uid,
                "order_num": onum,
                "client": client,
                "phone": phone_val,
                "urgent": 1 if self.form_urgent_chk.isChecked() else 0,
                "status": "new",
                "items_json": json.dumps(items_out, ensure_ascii=False),
                "files_json": json.dumps(self._draft_files, ensure_ascii=False),
                "comment": self.form_comment_edit.text().strip(),
                "created_by_uid": prof["user_id"],
                "created_by_name": prof["user_name"],
                "created_by_avatar": prof["user_avatar"],
                "created_at": now_str,
                "history_json": "[]",
                "deleted": 0,
                "deadline_requested": _normalize_deadline_for_storage(self.form_deadline_edit.text().strip()),
                "deadline_agreed": "",
                "deadline_status": "pending",
                "deadline_by": "",
            }
            if self._status_filter == "done":
                self._status_filter = "active"
                self._flt_btns["active"].setChecked(True)
            self._selected_order_uid = self._draft_order_uid
            self._commit_order_update(order, "Создал заказ")

    # ==================== SERVICES CATALOG ====================
    def _open_services_catalog(self) -> None:
        dlg = TypoServiceCatalogDialog(self.cache_db, parent=self)
        dlg.exec()
        if dlg.modified:
            main_tbl = self.config.get_main_table()
            if main_tbl:
                self.cache_db.replace_pending_typo_services_sync(main_tbl["spreadsheet_id"], main_tbl["name"])
            self._rebuild_quick_service_pills()
            self.services_changed.emit()
