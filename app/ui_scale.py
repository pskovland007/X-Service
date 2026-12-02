import json
import os
import subprocess
import sys
import base64
import tempfile
from pathlib import Path
from typing import Optional

_CHECK_WHITE_PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAwAAAAMCAYAAABWdVznAAAAoklEQVR4nJXRsW0CQRSE4bccMqIBIiIsWqAPZLkARBG0QEJGQhVYohFLlEAd5iPgoTvgxJlJ9mn233nSbMSbKl0AehEhIqKUogvuDGzC/TwX2GOS2+q0m9GAP111wvTuQUvyCL84Y5ZeFehhiAOWeTHGMdO/m0GBCgPsEpjjJ+evO/ixDWzU2qb30VofqpxXWOfm6mW1/+n9CchNJSL+2n72Akidtob39JCUAAAAAElFTkSuQmCC"


def _ensure_check_icon_posix() -> str:
    try:
        p = Path(tempfile.gettempdir()) / "xservice_check_white_v24.png"
        if not p.exists() or p.stat().st_size < 40:
            p.write_bytes(base64.b64decode(_CHECK_WHITE_PNG_B64))
        return p.resolve().as_posix()
    except Exception:
        return ""


from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from app.paths import get_arrow_down_png, get_arrow_up_png

GLOBAL_ROUNDED_SCROLLBAR_QSS = """
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px 1px 2px 1px;
}
QScrollBar::handle:vertical {
    background: #B8C9BF;
    min-height: 28px;
    border-radius: 4px;
}
QScrollBar::handle:vertical:hover {
    background: #8FA99A;
}
QScrollBar::handle:vertical:pressed {
    background: #198744;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
    subcontrol-origin: margin;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 1px 2px 1px 2px;
}
QScrollBar::handle:horizontal {
    background: #B8C9BF;
    min-width: 28px;
    border-radius: 4px;
}
QScrollBar::handle:horizontal:hover {
    background: #8FA99A;
}
QScrollBar::handle:horizontal:pressed {
    background: #198744;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
    subcontrol-origin: margin;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
}
"""


def clamp_ui_scale_pct(value: int) -> int:
    try:
        iv = int(value)
    except Exception:
        iv = 100
    return max(80, min(130, iv))


def build_app_stylesheet(ui_scale_pct: int = 100) -> str:
    pct = clamp_ui_scale_pct(ui_scale_pct)
    s = pct / 100.0

    base_pt = round(10.0 * s, 1)
    small_pt = round(8.5 * s, 1)
    tiny_pt = round(8.0 * s, 1)
    ctrl_min_h = max(21, int(round(26 * s)))
    ctrl_max_h = max(23, int(round(28 * s)))
    spin_half_h = max(10, int(round(13 * s)))
    btn_pad_v = max(2, int(round(4 * s)))
    btn_pad_h = max(6, int(round(10 * s)))
    tab_pad_v = max(4, int(round(6 * s)))
    tab_pad_h = max(8, int(round(14 * s)))
    hdr_pad_v = max(4, int(round(6 * s)))
    hdr_pad_h = max(5, int(round(8 * s)))

    arrow_down = get_arrow_down_png().resolve().as_posix()
    arrow_up = get_arrow_up_png().resolve().as_posix()
    check_white = _ensure_check_icon_posix()
    chk_sz = max(14, int(round(16 * s)))
    slider_h = max(26, int(round(28 * s)))
    return f"""
QMainWindow, QDialog {{
    background-color: #F4F6F7;
}}
QWidget {{
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: {base_pt}pt;
    color: #1C2833;
}}
QFrame#HeaderCard, QFrame#FormCard {{
    background-color: #FFFFFF;
    border: 1px solid #D5DBDB;
    border-radius: 8px;
}}
QFrame#SubPanel {{
    background-color: #FFFFFF;
    border: 1px solid #E5E8E8;
    border-radius: 6px;
}}
QFrame#UpdateBanner {{
    background-color: #EAFAF1;
    border: 1px solid #2ECC71;
    border-radius: 6px;
}}
QFrame#SetupBanner {{
    background-color: #FEF9E7;
    border: 1px solid #F4D03F;
    border-radius: 6px;
}}
QTabWidget::pane {{
    border: 1px solid #CFD8DC;
    border-radius: 6px;
    background: #FFFFFF;
    top: -1px;
}}
QTabBar::tab {{
    background: #EAECEE;
    border: 1px solid #CFD8DC;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: {tab_pad_v}px {tab_pad_h}px;
    margin-right: 3px;
    font-weight: 500;
}}
QTabBar::tab:selected {{
    background: #FFFFFF;
    font-weight: 700;
    color: #145A32;
}}
QTabBar::tab:hover:!selected {{
    background: #F4F6F7;
}}
QLineEdit {{
    background-color: #FFFFFF;
    border: 1px solid #BDC3C7;
    border-radius: 5px;
    padding: 0px 7px;
    min-height: {ctrl_min_h}px;
}}
QSpinBox {{
    background-color: #FFFFFF;
    border: 1px solid #BDC3C7;
    border-radius: 5px;
    padding: 0px 25px 0px 7px;
    min-height: {ctrl_min_h}px;
    max-height: {ctrl_max_h}px;
}}
QSpinBox:disabled {{
    background-color: #F4F6F7;
    color: #95A5A6;
    border: 1px solid #D5DBDB;
}}
QSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 22px;
    height: {spin_half_h}px;
    background-color: #F8F9F9;
    border-top: 1px solid #BDC3C7;
    border-right: 1px solid #BDC3C7;
    border-left: 1px solid #BDC3C7;
    border-bottom: 1px solid #D5DBDB;
    border-top-right-radius: 5px;
}}
QSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 22px;
    height: {spin_half_h}px;
    background-color: #F8F9F9;
    border-top: none;
    border-right: 1px solid #BDC3C7;
    border-left: 1px solid #BDC3C7;
    border-bottom: 1px solid #BDC3C7;
    border-bottom-right-radius: 5px;
}}
QSpinBox::up-button:disabled, QSpinBox::down-button:disabled {{
    background-color: #F2F4F4;
    border-color: #D5DBDB;
}}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
    background-color: #EAECEE;
}}
QSpinBox::up-arrow {{
    image: url("{arrow_up}");
    width: 8px;
    height: 8px;
}}
QSpinBox::down-arrow {{
    image: url("{arrow_down}");
    width: 8px;
    height: 8px;
}}
QComboBox {{
    background-color: #FFFFFF;
    border: 1px solid #BDC3C7;
    border-radius: 5px;
    padding: 0px 28px 0px 7px;
    min-height: {ctrl_min_h}px;
    max-height: {ctrl_max_h}px;
}}
QComboBox::drop-down {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 26px;
    background-color: #F8F9F9;
    border-top: 1px solid #BDC3C7;
    border-right: 1px solid #BDC3C7;
    border-bottom: 1px solid #BDC3C7;
    border-left: 1px solid #BDC3C7;
    border-top-right-radius: 5px;
    border-bottom-right-radius: 5px;
}}
QComboBox::drop-down:hover {{
    background-color: #EAECEE;
}}
QComboBox::down-arrow {{
    image: url("{arrow_down}");
    width: 9px;
    height: 9px;
}}
QComboBox QAbstractItemView {{
    background-color: #FFFFFF;
    border: 1.5px solid #198744;
    border-radius: 5px;
    selection-background-color: #D4EFDF;
    selection-color: #145A32;
    outline: 0;
    padding: 2px;
}}
QLineEdit#LiveSearchEdit {{
    border-top-right-radius: 0px;
    border-bottom-right-radius: 0px;
    padding: 0px 7px;
    min-height: {ctrl_min_h}px;
}}
QPushButton#UnifiedDropLeft {{
    background-color: #FFFFFF;
    border: 1px solid #BDC3C7;
    border-top-left-radius: 5px;
    border-bottom-left-radius: 5px;
    border-top-right-radius: 0px;
    border-bottom-right-radius: 0px;
    padding: 0px 9px;
}}
QPushButton#UnifiedDropLeft:hover {{
    background-color: #F4F6F7;
}}
QPushButton#UnifiedSelectLeft {{
    background-color: #FFFFFF;
    border: 1px solid #BDC3C7;
    border-top-left-radius: 5px;
    border-bottom-left-radius: 5px;
    border-top-right-radius: 0px;
    border-bottom-right-radius: 0px;
    padding: 0px 8px;
    text-align: left;
}}
QPushButton#UnifiedSelectLeft:hover {{
    background-color: #F8F9F9;
}}
QPushButton#UnifiedSelectLeft:disabled {{
    background-color: #F2F4F4;
    color: #95A5A6;
}}
QPushButton#LiveSearchBtn {{
    background-color: #F8F9F9;
    border: 1px solid #BDC3C7;
    border-left: none;
    border-top-left-radius: 0px;
    border-bottom-left-radius: 0px;
    border-top-right-radius: 5px;
    border-bottom-right-radius: 5px;
    padding: 0px;
    font-size: {tiny_pt}pt;
    color: #566573;
}}
QPushButton#LiveSearchBtn:hover {{
    background-color: #EAECEE;
}}
QPushButton#LiveSearchBtn:disabled {{
    background-color: #F2F4F4;
    color: #BDC3C7;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{
    border: 1.5px solid #198744;
}}
QPushButton {{
    background-color: #FFFFFF;
    border: 1px solid #BDC3C7;
    border-radius: 5px;
    padding: {btn_pad_v}px {btn_pad_h}px;
}}
QPushButton:hover {{
    background-color: #F0F3F4;
    border-color: #85929E;
}}
QPushButton[smallBtn="true"] {{
    padding: 0px;
    font-weight: 700;
}}
QPushButton[tinyLink="true"] {{
    background: transparent;
    border: none;
    color: #2471A3;
    text-decoration: underline;
    padding: 1px 2px;
    font-size: {small_pt}pt;
}}
QPushButton[tinyLink="true"]:hover {{
    color: #1B4F72;
}}
QPushButton#PrimaryBtn {{
    background-color: #198744;
    color: #FFFFFF;
    border: 1px solid #145A32;
    font-weight: 600;
}}
QPushButton#PrimaryBtn:hover {{
    background-color: #1E9E51;
}}
QPushButton#PrimaryBtn:disabled {{
    background-color: #82E0AA;
    border-color: #82E0AA;
}}
QPushButton#AccentSecondaryBtn {{
    background-color: #FEF5E7;
    color: #7D6608;
    border: 1px solid #F5B20C;
    font-weight: 600;
}}
QPushButton#AccentSecondaryBtn:hover {{
    background-color: #FDEBD0;
}}
QPushButton[starBtn="true"] {{
    padding: 2px 6px;
    background-color: #FFFFFF;
    border: 1px solid #CFD8DC;
    border-radius: 5px;
}}
QPushButton[starBtn="true"]:hover {{
    background-color: #F8F9F9;
    border-color: #85929E;
}}
QPushButton[starBtn="true"]:checked {{
    background-color: #EAFAF1;
    border: 1.8px solid #56936D;
}}
QTableView {{
    background-color: #FFFFFF;
    border: 1px solid #D5DBDB;
    border-radius: 6px;
    selection-background-color: #D4EFDF;
    selection-color: #145A32;
}}
QHeaderView {{
    background-color: #145A32;
}}
QHeaderView::section {{
    background-color: #145A32;
    color: #FFFFFF;
    font-weight: 600;
    padding: {hdr_pad_v}px {hdr_pad_h}px;
    border: none;
    border-right: 1px solid #1E8449;
}}
QCheckBox {{
    spacing: 6px;
}}
QCheckBox::indicator {{
    width: {chk_sz}px;
    height: {chk_sz}px;
    border: 1.5px solid #95A5A6;
    border-radius: 4px;
    background-color: #FFFFFF;
}}
QCheckBox::indicator:hover {{
    border: 1.5px solid #198744;
    background-color: #F4FAF6;
}}
QCheckBox::indicator:checked {{
    border: 1.5px solid #198744;
    background-color: #198744;
    image: url("{check_white}");
}}
QCheckBox::indicator:checked:hover {{
    border: 1.5px solid #145A32;
    background-color: #1E9E51;
    image: url("{check_white}");
}}
QCheckBox::indicator:disabled {{
    border: 1.5px solid #D5DBDB;
    background-color: #F2F4F4;
}}
QSlider:horizontal {{
    min-height: {slider_h}px;
    background: transparent;
}}
QSlider::groove:horizontal {{
    border: none;
    height: 6px;
    background: #DCE4E8;
    border-radius: 3px;
}}
QSlider::sub-page:horizontal {{
    border: none;
    background: #198744;
    height: 6px;
    border-radius: 3px;
}}
QSlider::add-page:horizontal {{
    border: none;
    background: #DCE4E8;
    height: 6px;
    border-radius: 3px;
}}
QSlider::handle:horizontal {{
    background: #FFFFFF;
    border: 2px solid #198744;
    width: 14px;
    height: 14px;
    margin: -6px 0px;
    border-radius: 9px;
}}
QSlider::handle:horizontal:hover {{
    background: #EAFAF1;
    border: 2px solid #145A32;
}}
QSlider::handle:horizontal:pressed {{
    background: #198744;
    border: 2px solid #145A32;
}}
{GLOBAL_ROUNDED_SCROLLBAR_QSS}
"""


def apply_ui_scale(app: Optional[QApplication], ui_scale_pct: int = 100) -> int:
    pct = clamp_ui_scale_pct(ui_scale_pct)
    if app is None:
        return pct
    base_pt = round(10.0 * (pct / 100.0), 1)
    f = QFont("Segoe UI")
    f.setPointSizeF(base_pt)
    app.setFont(f)
    app.setStyleSheet(build_app_stylesheet(pct))
    return pct


def fit_dialog_to_screen(
    dlg: QDialog,
    preferred_w: int,
    preferred_h: int,
    parent: Optional[QWidget] = None,
    min_w: int = 480,
    min_h: int = 380,
) -> None:
    """Clamps dialog dimensions to available screen geometry (above taskbar) and centers it."""
    screen = None
    try:
        if parent is not None and parent.window() is not None:
            wh = parent.window().windowHandle()
            if wh is not None:
                screen = wh.screen()
    except Exception:
        screen = None
    if screen is None:
        app_inst = QApplication.instance()
        if app_inst is not None:
            screen = app_inst.primaryScreen()
    if screen is None:
        dlg.resize(preferred_w, preferred_h)
        return

    avail = screen.availableGeometry()
    max_w = max(min_w, avail.width() - 36)
    max_h = max(min_h, avail.height() - 56)
    final_w = min(max(min_w, int(preferred_w)), max_w)
    final_h = min(max(min_h, int(preferred_h)), max_h)
    dlg.resize(final_w, final_h)

    x = avail.x() + max(0, (avail.width() - final_w) // 2)
    y = avail.y() + max(0, (avail.height() - final_h) // 2)
    dlg.move(x, y)


def read_saved_ui_scale_pct() -> int:
    """Lightweight pre-QApplication reader for ui_scale_pct from config.json."""
    try:
        from app.paths import get_config_path
        cfg_path = get_config_path()
        if cfg_path.exists():
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return clamp_ui_scale_pct(int(data.get("ui_scale_pct", 100) or 100))
    except Exception:
        pass
    return 100


def configure_qt_scale_env() -> int:
    """
    Clears any inherited QT_SCALE_FACTOR (which clips widgets on Qt5/Win7 when < 1.0)
    and returns the saved ui_scale_pct to be applied once at startup via QSS.
    """
    os.environ.pop("QT_SCALE_FACTOR", None)
    os.environ.pop("QT_AUTO_SCREEN_SCALE_FACTOR", None)
    return read_saved_ui_scale_pct()


def relaunch_application() -> bool:
    """Spawns a clean new instance of X-Service (handles PyInstaller --onefile env cleanly)."""
    try:
        env = dict(os.environ)
        for k in list(env.keys()):
            if k in ("_MEIPASS2", "QT_SCALE_FACTOR", "QT_AUTO_SCREEN_SCALE_FACTOR") or k.startswith("_PYI_"):
                env.pop(k, None)
        if getattr(sys, "frozen", False):
            cmd = [sys.executable] + list(sys.argv[1:])
        else:
            cmd = [sys.executable, os.path.abspath(sys.argv[0])] + list(sys.argv[1:])
        subprocess.Popen(cmd, env=env, close_fds=False)
        return True
    except Exception:
        return False
