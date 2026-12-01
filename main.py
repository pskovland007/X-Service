import ctypes
import os
import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from app.cache_db import CacheDB
from app.config import AppConfig
from app.main_window import MainWindow
from app.paths import get_icon_ico, get_icon_png
from app.sheets_api import SheetsClient
from app.ui_scale import apply_ui_scale, build_app_stylesheet
from app.version import APP_NAME


def load_app_icon() -> QIcon:
    ico = get_icon_ico()
    if ico.exists():
        ic = QIcon(str(ico))
        if not ic.isNull():
            return ic
    png = get_icon_png()
    if png.exists():
        return QIcon(str(png))
    return QIcon()


def build_stylesheet(ui_scale_pct: int = 100) -> str:
    return build_app_stylesheet(ui_scale_pct)


def set_windows_app_id() -> None:
    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("exelent.pskov.xservice.v1")
        except Exception:
            pass


def main() -> int:
    set_windows_app_id()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName(APP_NAME)

    config = AppConfig()
    apply_ui_scale(app, int(config.get("ui_scale_pct", 100) or 100))

    app_icon = load_app_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    cache_db = CacheDB()
    sheets = SheetsClient(config)

    window = MainWindow(config, cache_db, sheets)
    if not app_icon.isNull():
        window.setWindowIcon(app_icon)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
