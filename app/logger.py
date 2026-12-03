import logging
from logging.handlers import RotatingFileHandler
import sys
import threading
import traceback
from typing import Optional

from app.paths import get_logs_dir

_CONFIGURED = False
_LOCK = threading.Lock()


def setup_logging() -> logging.Logger:
    """Initializes rotating file logging to logs/xservice.log (1.5 MB x 2 backups, Win7/Win11 safe)."""
    global _CONFIGURED
    root_log = logging.getLogger("xservice")
    with _LOCK:
        if _CONFIGURED:
            return root_log
        root_log.setLevel(logging.INFO)
        root_log.propagate = False
        try:
            log_file = get_logs_dir() / "xservice.log"
            handler = RotatingFileHandler(
                str(log_file),
                maxBytes=1500 * 1024,
                backupCount=2,
                encoding="utf-8",
                delay=True,
            )
            fmt = logging.Formatter(
                "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
            handler.setFormatter(fmt)
            root_log.addHandler(handler)
        except Exception:
            root_log.addHandler(logging.NullHandler())
        _CONFIGURED = True
    return root_log


def get_logger(name: str = "app") -> logging.Logger:
    setup_logging()
    clean = str(name or "app").strip()
    return logging.getLogger(f"xservice.{clean}")


def install_global_excepthook(app_version: str = "") -> None:
    """Captures all uncaught main-thread & worker-thread exceptions into logs/xservice.log."""
    log = setup_logging()
    log.info("=== Запуск Х-Сервис %s (Python %s, %s) ===", app_version, sys.version.split()[0], sys.platform)

    orig_sys_hook = sys.excepthook

    def _sys_hook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            orig_sys_hook(exc_type, exc_value, exc_tb)
            return
        tb_txt = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        try:
            log.critical("Необработанное исключение (main thread):\n%s", tb_txt)
        except Exception:
            pass
        try:
            orig_sys_hook(exc_type, exc_value, exc_tb)
        except Exception:
            pass

    sys.excepthook = _sys_hook

    if hasattr(threading, "excepthook"):
        orig_th_hook = threading.excepthook

        def _th_hook(args) -> None:
            try:
                tb_txt = "".join(
                    traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)
                )
                t_name = getattr(getattr(args, "thread", None), "name", "thread")
                log.error("Необработанное исключение в потоке %s:\n%s", t_name, tb_txt)
            except Exception:
                pass
            try:
                orig_th_hook(args)
            except Exception:
                pass

        threading.excepthook = _th_hook
