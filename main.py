import ctypes
import os
import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from app.cache_db import CacheDB
from app.config import AppConfig
from app.main_window import MainWindow
from app.paths import get_arrow_down_png, get_icon_png
from app.sheets_api import SheetsClient
from app.version import APP_NAME


def build_stylesheet() -> str:
    arrow_path = get_arrow_down_png().resolve().as_posix()
    return f"""
QMainWindow, QDialog {{
    background-color: #F4F6F7;
}}
QWidget {{
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 10pt;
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
    padding: 6px 14px;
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
QLineEdit, QSpinBox {{
    background-color: #FFFFFF;
    border: 1px solid #BDC3C7;
    border-radius: 5px;
    padding: 3px 7px;
    min-height: 22px;
}}
QComboBox {{
    background-color: #FFFFFF;
    border: 1px solid #BDC3C7;
    border-radius: 5px;
    padding: 3px 28px 3px 7px;
    min-height: 22px;
}}
QComboBox::drop-down {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 26px;
    background-color: #F8F9F9;
    border-left: 1px solid #BDC3C7;
    border-top-right-radius: 5px;
    border-bottom-right-radius: 5px;
}}
QComboBox::drop-down:hover {{
    background-color: #EAECEE;
}}
QComboBox::down-arrow {{
    image: url("{arrow_path}");
    width: 9px;
    height: 9px;
}}
QLineEdit#LiveSearchEdit {{
    border-top-right-radius: 0px;
    border-bottom-right-radius: 0px;
}}
QPushButton#UnifiedDropLeft {{
    background-color: #FFFFFF;
    border: 1px solid #BDC3C7;
    border-top-left-radius: 5px;
    border-bottom-left-radius: 5px;
    border-top-right-radius: 0px;
    border-bottom-right-radius: 0px;
    padding: 3px 9px;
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
    padding: 3px 8px;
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
    font-size: 8pt;
    color: #566573;
    min-height: 26px;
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
    padding: 4px 10px;
}}
QPushButton:hover {{
    background-color: #F0F3F4;
    border-color: #85929E;
}}
QPushButton[smallBtn="true"] {{
    padding: 1px 4px;
    font-weight: 700;
}}
QPushButton[tinyLink="true"] {{
    background: transparent;
    border: none;
    color: #2471A3;
    text-decoration: underline;
    padding: 1px 2px;
    font-size: 8.5pt;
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
    padding: 6px 8px;
    border: none;
    border-right: 1px solid #1E8449;
}}
"""


def set_windows_app_id() -> None:
    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("exelent.pskov.xservice")
        except Exception:
            pass


def main() -> int:
    set_windows_app_id()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName(APP_NAME)
    app.setStyleSheet(build_stylesheet())

    icon_path = get_icon_png()
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    config = AppConfig()
    cache_db = CacheDB()
    sheets = SheetsClient(config)

    window = MainWindow(config, cache_db, sheets)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
