import ctypes
import os
import sys

# Configure native Qt scaling BEFORE creating QApplication (instant, zero runtime stylesheet lag!)
from app.ui_scale import apply_ui_scale, build_app_stylesheet, configure_qt_scale_env

_STARTUP_SCALE_PCT = configure_qt_scale_env()

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QApplication

from app.cache_db import CacheDB
from app.config import AppConfig, sync_autostart_command_if_enabled
from app.main_window import MainWindow
from app.paths import get_icon_ico, get_icon_png
from app.sheets_api import SheetsClient
from app.version import APP_NAME


def load_app_icon() -> QIcon:
    """Builds a crisp multi-size QIcon so Windows 11 & Windows 7 taskbars never show a blank placeholder."""
    ic = QIcon()
    png = get_icon_png()
    if png.exists():
        pix = QPixmap(str(png))
        if not pix.isNull():
            for sz in (16, 24, 32, 48, 64, 128, 256):
                ic.addPixmap(
                    pix.scaled(
                        sz,
                        sz,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
            if not ic.isNull():
                return ic

    ico = get_icon_ico()
    if ico.exists():
        ic_ico = QIcon(str(ico))
        if not ic_ico.isNull():
            return ic_ico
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
    # Apply saved UI scale once BEFORE creating MainWindow (instant, zero freeze, Win7 & Win11 safe!)
    apply_ui_scale(app, int(config.get("ui_scale_pct", 100) or 100))

    app_icon = load_app_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    cache_db = CacheDB()
    sheets = SheetsClient(config)

    start_minimized = any(str(arg or "").strip().lower() in ("--minimized", "-m") for arg in sys.argv[1:])
    sync_autostart_command_if_enabled()

    window = MainWindow(config, cache_db, sheets)
    if not app_icon.isNull():
        window.setWindowIcon(app_icon)
    if start_minimized:
        window.showMinimized()
    else:
        window.show()
    try:
        import pyi_splash

        pyi_splash.close()
    except Exception:
        pass
    app.processEvents()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
