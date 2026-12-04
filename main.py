import ctypes
import hashlib
import os
import socket
import sys
import threading
from typing import Optional

# Configure native Qt scaling BEFORE creating QApplication (instant, zero runtime stylesheet lag!)
from app.ui_scale import apply_ui_scale, build_app_stylesheet, configure_qt_scale_env

_STARTUP_SCALE_PCT = configure_qt_scale_env()

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPalette, QPixmap
from pathlib import Path
from PySide6.QtWidgets import QApplication, QSplashScreen

from app.cache_db import CacheDB
from app.config import AppConfig, sync_autostart_command_if_enabled
from app.logger import get_logger, install_global_excepthook
from app.main_window import MainWindow
from app.paths import get_app_dir, get_icon_ico, get_icon_png
from app.sheets_api import SheetsClient
from app.version import APP_NAME, APP_VERSION


def _close_pyi_splash() -> None:
    try:
        import pyi_splash

        pyi_splash.close()
    except Exception:
        pass


def _find_splash_png() -> Optional[Path]:
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "splash.png")
    candidates.append(Path(__file__).resolve().parent / "assets" / "splash.png")
    candidates.append(get_app_dir() / "assets" / "splash.png")
    for p in candidates:
        try:
            if p.is_file():
                return p
        except Exception:
            pass
    return None


def _create_normal_splash() -> Optional[QSplashScreen]:
    """Creates a regular (NON-topmost!) frameless Qt splash screen so it never blocks other windows."""
    try:
        sp_path = _find_splash_png()
        if sp_path is None:
            return None
        pix = QPixmap(str(sp_path))
        if pix.isNull():
            return None
        splash = QSplashScreen(pix, Qt.WindowType.FramelessWindowHint)
        splash.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)
        return splash
    except Exception:
        return None


class _SingleInstanceGuard(QObject):
    """
    Zero-dependency loopback single-instance lock (per installation folder):
    - Prevents opening a duplicate X-Service.exe when already running in tray/taskbar.
    - Signals the running instance to immediately restore & focus its window.
    - Works identically on Windows 7 (PySide2) and Windows 10/11 (PySide6) with no stale lock files.
    """

    activate_requested = Signal()

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._sock: Optional[socket.socket] = None
        self._running = False
        self._port = self._compute_port()

    @staticmethod
    def _compute_port() -> int:
        try:
            key = str(get_app_dir().resolve()).lower()
        except Exception:
            key = "xservice_default"
        digest = int(hashlib.sha1(key.encode("utf-8", errors="ignore")).hexdigest()[:8], 16)
        return 48850 + (digest % 900)

    def acquire_or_notify_existing(self) -> bool:
        """Returns True if this is the primary instance; False if an existing instance was woken up."""
        for offset in range(3):
            port = self._port + offset
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                srv.bind(("127.0.0.1", port))
                srv.listen(4)
                srv.settimeout(0.8)
                self._sock = srv
                self._running = True
                t = threading.Thread(target=self._listen_loop, name="SingleInstanceGuard", daemon=True)
                t.start()
                return True
            except OSError:
                try:
                    srv.close()
                except Exception:
                    pass
                # Check if our own running X-Service owns this port
                if self._try_wake_existing(port):
                    return False
        # All 3 candidate ports occupied by unrelated apps -> allow startup anyway
        return True

    @staticmethod
    def _try_wake_existing(port: int) -> bool:
        cli = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            cli.settimeout(1.2)
            cli.connect(("127.0.0.1", port))
            cli.sendall(b"XSERVICE_ACTIVATE\n")
            ack = cli.recv(32)
            return b"XSERVICE_OK" in ack
        except Exception:
            return False
        finally:
            try:
                cli.close()
            except Exception:
                pass

    def _listen_loop(self) -> None:
        while self._running and self._sock is not None:
            try:
                conn, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            except Exception:
                continue
            try:
                conn.settimeout(1.0)
                data = conn.recv(64)
                if b"XSERVICE_ACTIVATE" in data:
                    try:
                        conn.sendall(b"XSERVICE_OK\n")
                    except Exception:
                        pass
                    self.activate_requested.emit()
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

    def release(self) -> None:
        self._running = False
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None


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
    install_global_excepthook(f"v{APP_VERSION}")
    log = get_logger("main")
    set_windows_app_id()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName(APP_NAME)

    instance_guard = _SingleInstanceGuard(app)
    if not instance_guard.acquire_or_notify_existing():
        log.info("Обнаружен уже запущенный экземпляр Х-Сервис — окно активировано, повторный запуск завершён.")
        _close_pyi_splash()
        return 0

    config = AppConfig()
    # Apply saved UI scale once BEFORE creating MainWindow (instant, zero freeze, Win7 & Win11 safe!)
    apply_ui_scale(app, int(config.get("ui_scale_pct", 100) or 100))

    # Fix Windows 7 (PySide2) solid-black QToolTip rendering globally
    pal = app.palette()
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor("#FFFDE7"))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor("#1C2833"))
    app.setPalette(pal)
    app.setStyleSheet(
        (app.styleSheet() or "")
        + "\nQToolTip { background-color: #FFFDE7; color: #1C2833; border: 1px solid #BDC3C7; padding: 3px 6px; }"
    )

    app_icon = load_app_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    start_minimized = any(str(arg or "").strip().lower() in ("--minimized", "-m") for arg in sys.argv[1:])
    splash: Optional[QSplashScreen] = None
    if not start_minimized:
        splash = _create_normal_splash()
        if splash is not None:
            splash.show()
            app.processEvents()

    cache_db = CacheDB()
    sheets = SheetsClient(config)
    sync_autostart_command_if_enabled()

    window = MainWindow(config, cache_db, sheets)
    if not app_icon.isNull():
        window.setWindowIcon(app_icon)
    instance_guard.activate_requested.connect(window.restore_from_tray)
    app.aboutToQuit.connect(instance_guard.release)

    if start_minimized:
        if bool(config.get("minimize_to_tray", True)) and window.has_active_tray():
            window.hide()
        else:
            window.showMinimized()
    else:
        window.show()
        if splash is not None:
            splash.finish(window)

    _close_pyi_splash()
    app.processEvents()
    try:
        return app.exec()
    finally:
        instance_guard.release()


if __name__ == "__main__":
    sys.exit(main())
