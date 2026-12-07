"""
Global diagnostics logger hook & 1-click diagnostic report exporter for X-Service.
Captures uncaught UI/thread exceptions, Qt warnings, network bypass telemetry,
pending queue state, and recent log lines — strictly excluding private keys,
passwords, and chat messages.
"""

from collections import deque
from datetime import datetime
import logging
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import threading
import traceback
from typing import Any, Deque, Dict, List, Optional

from app.paths import get_app_dir, is_frozen
from app.version import APP_NAME, APP_VERSION

try:
    from app.logger import get_logger

    _LOG = get_logger("diag")
except Exception:
    _LOG = logging.getLogger("xservice.diag")


_RING_LINES: Deque[str] = deque(maxlen=450)
_RING_LOCK = threading.Lock()
_HOOKS_INSTALLED = False


class _MemoryRingHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            with _RING_LOCK:
                _RING_LINES.append(msg)
        except Exception:
            pass


_SENSITIVE_PATTERNS = (
    re.compile(r'("private_key"\s*:\s*")([^"]+)(")', re.IGNORECASE),
    re.compile(r'("private_key_id"\s*:\s*")([^"]+)(")', re.IGNORECASE),
    re.compile(r"(-----BEGIN [A-Z ]+PRIVATE KEY-----).*?(-----END [A-Z ]+PRIVATE KEY-----)", re.DOTALL),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE),
)


def _sanitize_text(text: str) -> str:
    out = str(text or "")
    out = _SENSITIVE_PATTERNS[0].sub(r"\1***REDACTED***\3", out)
    out = _SENSITIVE_PATTERNS[1].sub(r"\1***REDACTED***\3", out)
    out = _SENSITIVE_PATTERNS[2].sub(r"\1***REDACTED***\2", out)
    out = _SENSITIVE_PATTERNS[3].sub(r"\1***REDACTED***", out)
    return out


def install_global_diag_hooks() -> None:
    """Installs memory log ring + sys.excepthook + threading.excepthook (safe & idempotent)."""
    global _HOOKS_INSTALLED
    if _HOOKS_INSTALLED:
        return
    _HOOKS_INSTALLED = True

    try:
        ring_handler = _MemoryRingHandler()
        ring_handler.setLevel(logging.INFO)
        ring_handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
        )
        xsvc_logger = logging.getLogger("xservice")
        if xsvc_logger.level == logging.NOTSET or xsvc_logger.level > logging.INFO:
            xsvc_logger.setLevel(logging.INFO)
        xsvc_logger.addHandler(ring_handler)

        # Also attach to root logger for loggers outside the 'xservice.*' hierarchy (avoiding duplicates)
        class _NonXsvcFilter(logging.Filter):
            def filter(self, record: logging.LogRecord) -> bool:
                return not str(getattr(record, "name", "") or "").startswith("xservice")

        root_ring = _MemoryRingHandler()
        root_ring.setLevel(logging.INFO)
        root_ring.addFilter(_NonXsvcFilter())
        root_ring.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
        )
        root_logger = logging.getLogger()
        root_logger.addHandler(root_ring)
    except Exception:
        pass

    orig_excepthook = sys.excepthook

    def _xsvc_excepthook(exc_type, exc_value, exc_tb) -> None:
        try:
            tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
            _LOG.error("НЕПЕРЕХВАЧЕННАЯ ОШИБКА UI:\n%s", tb_text.strip())
        except Exception:
            pass
        try:
            orig_excepthook(exc_type, exc_value, exc_tb)
        except Exception:
            pass

    sys.excepthook = _xsvc_excepthook

    if hasattr(threading, "excepthook"):
        orig_th_hook = threading.excepthook

        def _xsvc_thread_excepthook(args) -> None:
            try:
                tb_text = "".join(
                    traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)
                )
                th_name = getattr(args.thread, "name", "Thread")
                _LOG.error("НЕПЕРЕХВАЧЕННАЯ ОШИБКА ПОТОКА (%s):\n%s", th_name, tb_text.strip())
            except Exception:
                pass
            try:
                orig_th_hook(args)
            except Exception:
                pass

        threading.excepthook = _xsvc_thread_excepthook

    # Capture internal Qt warnings/criticals (works on both PySide6 and Win7 PySide2)
    try:
        try:
            from PySide6.QtCore import QtMsgType, qInstallMessageHandler
        except Exception:
            from PySide2.QtCore import QtMsgType, qInstallMessageHandler

        def _qt_msg_handler(msg_type, _context, message) -> None:
            try:
                txt = str(message or "").strip()
                if not txt:
                    return
                if msg_type in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
                    _LOG.error("Qt: %s", txt)
                elif msg_type == QtMsgType.QtWarningMsg:
                    _LOG.warning("Qt: %s", txt)
            except Exception:
                pass

        qInstallMessageHandler(_qt_msg_handler)
    except Exception:
        pass


def _read_windows_proxy_info() -> str:
    if os.name != "nt":
        return "N/A (non-Windows)"
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            try:
                en, _ = winreg.QueryValueEx(key, "ProxyEnable")
            except Exception:
                en = 0
            try:
                srv, _ = winreg.QueryValueEx(key, "ProxyServer")
            except Exception:
                srv = ""
            return f"ProxyEnable={en}, ProxyServer='{srv}'"
    except Exception as exc:
        return f"не удалось прочитать ({exc})"


def _collect_disk_log_tail(max_lines: int = 350) -> List[str]:
    candidates: List[Path] = []
    # 1. Check active FileHandlers on loggers
    for lname in ("", "xservice", "main_window", "sheets_api", "updater", "net_bypass"):
        try:
            lg = logging.getLogger(lname)
            for h in getattr(lg, "handlers", []):
                bf = getattr(h, "baseFilename", None)
                if bf:
                    p = Path(bf)
                    if p.exists() and p not in candidates:
                        candidates.append(p)
        except Exception:
            pass
    # 2. Check logs/ directory next to X-Service.exe
    logs_dir = get_app_dir() / "logs"
    if logs_dir.exists() and logs_dir.is_dir():
        try:
            log_files = sorted(
                [p for p in logs_dir.glob("*.log") if p.is_file()],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for p in log_files[:2]:
                if p not in candidates:
                    candidates.append(p)
        except Exception:
            pass

    collected: List[str] = []
    for p in candidates[:2]:
        try:
            raw_lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            tail = raw_lines[-max_lines:]
            collected.append(f"--- Файл лога: {p.name} (последние {len(tail)} из {len(raw_lines)} строк) ---")
            collected.extend(tail)
        except Exception as exc:
            collected.append(f"--- Не удалось прочитать {p.name}: {exc} ---")
    return collected


def export_diagnostic_report(
    config: Any,
    cache_db: Optional[Any] = None,
    extra_notes: str = "",
) -> Path:
    """
    Writes a clean, sanitized diagnostic report file into `<app_dir>/logs/X-Service-Log-YYYYMMDD-HHMMSS.txt`
    and returns its Path.
    """
    logs_dir = get_app_dir() / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_path = logs_dir / f"X-Service-Log-{stamp}.txt"

    lines: List[str] = []
    lines.append("=" * 68)
    lines.append(f"  ДИАГНОСТИЧЕСКИЙ ОТЧЁТ {APP_NAME} v{APP_VERSION}")
    lines.append(f"  Дата/время: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append("=" * 68)
    lines.append("")

    # 1. Environment
    lines.append("[1. ОКРУЖЕНИЕ]")
    lines.append(f"  Версия X-Service : v{APP_VERSION} (frozen={is_frozen()})")
    lines.append(f"  ОС               : {platform.platform()} ({platform.architecture()[0]})")
    lines.append(f"  Python           : {sys.version.splitlines()[0]}")
    lines.append(f"  Папка программы  : {get_app_dir()}")
    lines.append(f"  Прокси Windows   : {_read_windows_proxy_info()}")
    lines.append("")

    # 2. Safe config summary (NO passwords, NO private keys!)
    lines.append("[2. НАСТРОЙКИ ПОДКЛЮЧЕНИЯ (без ключей и паролей)]")
    try:
        cred_path = config.resolve_credentials_path()
        cred_ok = cred_path.exists()
        robot_email = ""
        try:
            robot_email = str(config.read_service_account_email() or "")
        except Exception:
            pass
        lines.append(f"  credentials.json : {'НАЙДЕН' if cred_ok else 'НЕ НАЙДЕН'} ({cred_path.name})")
        lines.append(f"  Email робота     : {robot_email or 'не указан'}")
        lines.append(f"  Обход TLS/DPI    : {bool(config.get('google_dpi_bypass', True))}")
        lines.append(f"  Внешний прокси   : {str(config.get('google_proxy', '') or '(не задан)')}")
        lines.append(f"  Режим синхр.     : {config.get('sync_mode', 'lazy')} (интервал {config.get('sync_interval_sec', 60)} сек)")
        lines.append(
            f"  Активные листы   : Картриджи='{config.get('active_year', '')}', "
            f"Принтеры='{config.get('printers_active_sheet', '')}', "
            f"Компьютеры='{config.get('computers_active_sheet', '')}'"
        )

        def _short_id(tbl: Optional[Dict[str, Any]]) -> str:
            if not isinstance(tbl, dict) or not tbl.get("spreadsheet_id"):
                return "не подключена"
            sid = str(tbl.get("spreadsheet_id") or "")
            nm = str(tbl.get("name") or "")
            return f"«{nm}» (ID: {sid[:12]}...)"

        sys_t = config.get_system_table() if hasattr(config, "get_system_table") else None
        prn_t = config.get_printers_table() if hasattr(config, "get_printers_table") else None
        comp_t = config.get_computers_table() if hasattr(config, "get_computers_table") else None
        cart_ts = config.get_tables() if hasattr(config, "get_tables") else []
        lines.append(f"  База X-Сервис    : {_short_id(sys_t)}")
        lines.append(f"  Картриджи ({len(cart_ts)})    : " + (", ".join(_short_id(t) for t in cart_ts) if cart_ts else "нет"))
        lines.append(f"  Принтеры         : {_short_id(prn_t)}")
        lines.append(f"  Компьютеры       : {_short_id(comp_t)}")
    except Exception as exc:
        lines.append(f"  Ошибка чтения сводки конфига: {exc}")
    lines.append("")

    # 3. Local TLS/DPI bypass proxy telemetry
    lines.append("[3. ВСТРОЕННЫЙ ШЛЮЗ ОБХОДА TLS / DPI]")
    try:
        from app.net_bypass import get_bypass_diagnostics

        bd = get_bypass_diagnostics()
        lines.append(f"  Статус           : {'ЗАПУЩЕН (' + bd['proxy_url'] + ')' if bd.get('running') else 'не запущен'}")
        routes = bd.get("cached_routes") or {}
        if routes:
            for h, ip in sorted(routes.items()):
                lines.append(f"  Рабочий маршрут  : {h} -> {ip}")
        else:
            lines.append("  Рабочие маршруты : (пока нет кэшированных маршрутов)")
        evs = bd.get("recent_events") or []
        if evs:
            lines.append(f"  Последние подключения ({len(evs)}):")
            for ev in evs[-25:]:
                st = "OK" if ev.get("ok") else "FAIL"
                det = f" | {ev.get('detail')}" if ev.get("detail") else ""
                lines.append(
                    f"    {ev.get('ts')} [{st}] {ev.get('host')} -> {ev.get('ip')} "
                    f"({ev.get('mode')}, {ev.get('ms')} мс){det}"
                )
    except Exception as exc:
        lines.append(f"  Ошибка чтения телеметрии шлюза: {exc}")
    lines.append("")

    # 4. Pending queue summary
    lines.append("[4. ОЧЕРЕДЬ ОТПРАВКИ В GOOGLE (pending_ops)]")
    if cache_db is not None:
        try:
            ops = cache_db.get_pending_ops()
            lines.append(f"  Всего в очереди  : {len(ops)}")
            for op in ops[:25]:
                lines.append(
                    f"    #{op.get('id')} | {op.get('op_type')} | лист='{op.get('sheet_name')}' | "
                    f"попыток={op.get('attempts', 0)} | файл={str(op.get('file_id') or '')[:10]}..."
                )
        except Exception as exc:
            lines.append(f"  Ошибка чтения очереди: {exc}")
    else:
        lines.append("  (cache_db не передан)")
    lines.append("")

    if extra_notes:
        lines.append("[5. РЕЗУЛЬТАТ ПОСЛЕДНЕЙ ПРОВЕРКИ]")
        lines.extend(str(extra_notes).splitlines())
        lines.append("")

    # 6. Memory ring log
    lines.append("[6. ЖУРНАЛ СОБЫТИЙ ТЕКУЩЕЙ СЕССИИ (память)]")
    with _RING_LOCK:
        ring_copy = list(_RING_LINES)
    if ring_copy:
        lines.extend(ring_copy[-300:])
    else:
        lines.append("  (в памяти пока нет записей)")
    lines.append("")

    # 7. Disk log tail
    disk_tail = _collect_disk_log_tail(max_lines=300)
    if disk_tail:
        lines.append("[7. ЖУРНАЛ НА ДИСКЕ]")
        lines.extend(disk_tail)
        lines.append("")

    full_text = _sanitize_text("\n".join(lines))
    out_path.write_text(full_text, encoding="utf-8")
    return out_path


def reveal_file_in_explorer(file_path: Path) -> None:
    """Opens Windows Explorer with `file_path` highlighted (safe no-op on non-Windows)."""
    try:
        p = Path(file_path).resolve()
        if os.name == "nt":
            subprocess.Popen(["explorer.exe", "/select,", str(p)])
    except Exception:
        pass
