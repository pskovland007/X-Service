import ctypes
import hashlib
import os
import socket
import sys
import threading
from typing import Optional

def _demote_pyi_splash_topmost() -> None:
    """
    Removes WS_EX_TOPMOST from PyInstaller's splash window on Windows so the loading screen
    never blocks other applications while X-Service starts up.
    Only touches Tk / PyInstaller splash windows owned by this process or its bootloader parent.
    """
    if os.name != "nt":
        return
    if not (getattr(sys, "frozen", False) or os.environ.get("_PYI_SPLASH_IPC")):
        return
    try:
        user32 = ctypes.windll.user32
        target_pids = {os.getpid()}
        try:
            ppid = os.getppid()
            if ppid and ppid > 4:
                target_pids.add(ppid)
        except Exception:
            pass

        GWL_EXSTYLE = -20
        WS_EX_TOPMOST = 0x00000008
        HWND_NOTOPMOST = -2
        SWP_NOSIZE = 0x0001
        SWP_NOMOVE = 0x0002
        SWP_NOACTIVATE = 0x0010

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        cls_buf = ctypes.create_unicode_buffer(128)
        pid_out = ctypes.c_ulong(0)

        def _cb(hwnd, _lp):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_out))
                if int(pid_out.value) not in target_pids:
                    return True
                ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                if not (ex & WS_EX_TOPMOST):
                    return True
                user32.GetClassNameW(hwnd, cls_buf, 127)
                cls_low = str(cls_buf.value or "").lower()
                if cls_low.startswith("tk") or "pyinstaller" in cls_low or "splash" in cls_low:
                    user32.SetWindowPos(
                        hwnd,
                        HWND_NOTOPMOST,
                        0,
                        0,
                        0,
                        0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                    )
            except Exception:
                pass
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass


# Immediately remove "always on top" from the splash screen before heavy Qt imports!
if any(str(a or "").strip().lower() in ("--minimized", "-m") for a in sys.argv[1:]):
    try:
        import pyi_splash as _ps_early

        _ps_early.close()
    except Exception:
        pass
else:
    _demote_pyi_splash_topmost()


# Configure native Qt scaling BEFORE creating QApplication (instant, zero runtime stylesheet lag!)
from app.ui_scale import apply_ui_scale, build_app_stylesheet, configure_qt_scale_env

_STARTUP_SCALE_PCT = configure_qt_scale_env()

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPalette, QPixmap
from PySide6.QtWidgets import QApplication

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
    _demote_pyi_splash_topmost()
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

    cache_db = CacheDB()
    sheets = SheetsClient(config)

    start_minimized = any(str(arg or "").strip().lower() in ("--minimized", "-m") for arg in sys.argv[1:])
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

    _close_pyi_splash()
    app.processEvents()
    try:
        return app.exec()
    finally:
        instance_guard.release()


if __name__ == "__main__":
    sys.exit(main())
