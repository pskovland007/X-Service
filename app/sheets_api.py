import hashlib
import json
import re
import socket
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

# Heavy Google SDK modules (gspread, google-auth, requests, ssl) are lazy-loaded on first API call
# so X-Service opens instantly on Windows 7 without waiting for network libraries!
_GSPREAD_MOD = None
_CREDENTIALS_CLS = None


def _get_gspread():
    global _GSPREAD_MOD
    if _GSPREAD_MOD is None:
        import gspread as _gs

        _GSPREAD_MOD = _gs
    return _GSPREAD_MOD


def _get_credentials_cls():
    global _CREDENTIALS_CLS
    if _CREDENTIALS_CLS is None:
        from google.oauth2.service_account import Credentials as _Creds

        _CREDENTIALS_CLS = _Creds
    return _CREDENTIALS_CLS

from app.cache_db import CacheDB, _resolve_canonical_name, is_individual_client, sanitize_date_str
from app.config import AppConfig
from app.date_utils import detect_slash_date_order, normalize_date_str
from app.logger import get_logger

_LOG = get_logger("sheets_api")

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

ACTIVE_HEADERS = [
    "Организация",
    "Картридж",
    "№",
    "Вып. работа",
    "Сотрудник",
    "Дата",
]

PRINTER_ACTIVE_HEADERS = [
    "Клиент",
    "Квитанция",
    "Принтер-Копир",
    "S/n",
    "Счётчик",
    "Вып.работа",
    "Дата",
    "Мастер",
    "Стоимость",
    "Комментарий",
]

COMPUTER_ACTIVE_HEADERS = [
    "Клиент",
    "Квитанция",
    "Тип",
    "Устройство",
    "S/n",
    "Вып. работа",
    "Дата",
    "Мастер",
    "2-й мастер",
    "Отдать 2-му",
    "Итого",
    "Наша выручка",
    "Комментарий",
]

DETAILS_SHEET_NAME = "Детали"
DETAILS_HEADERS = [
    "Лист",
    "Строка",
    "№",
    "Картридж",
    "Дата",
    "Тип",
    "Материалы",
    "Детали ремонта",
    "Износ",
    "Комментарий",
]

COUNTER_SHEET_NAME = "Счётчик"
PRICE_SHEET_NAME = "Прайс"
PRICE_HEADERS = [
    "Категория",
    "Производитель",
    "Картридж",
    "Модели аппаратов",
    "Конструкция",
    "Ресурс",
    "Объём",
    "Заправка",
    "Заправка (ориг.)",
    "Барабан",
    "Ракель",
    "Ролик заряда",
    "Дозирующее",
    "Магн. вал",
    "Чип",
    "Полный",
    "Примечание",
    "Наш",
    "Себестоимость_JSON",
]
SERVICE_SHEETS = {
    "Настройки", "Справочники", "Прайс", "Отчёты",
    DETAILS_SHEET_NAME, COUNTER_SHEET_NAME,
    "_История", "_Профили", "_Рекорды", "_Загруженность", "_Справочники", "Типография", "Типография_Услуги", "Сводка",
}

WEAR_TEXT_MAP = {
    3: "Отличное",
    2: "Хорошее",
    1: "Удовл.",
    0: "",
}



def _compute_records_digest(records: List[Dict[str, Any]]) -> str:
    """Fast deterministic SHA-256 digest of parsed sheet rows to skip unchanged SQLite rewrites."""
    payload = json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def parse_wear_value(raw: Any) -> int:
    s_full = str(raw or "").strip()
    if not s_full:
        return 0
    s = s_full.split("|", 1)[0].strip().lower()
    if not s:
        return 0
    if s in ("3", "отличное", "отлично", "отл", "отл.") or s.startswith("отл"):
        return 3
    if s in ("2", "хорошее", "хорошо", "хор", "хор.") or s.startswith("хор"):
        return 2
    if s in ("1", "удовлетворительное", "удовл", "удовл.", "плохое") or s.startswith("удовл"):
        return 1
    try:
        v = int(s)
        return v if v in (1, 2, 3) else 0
    except ValueError:
        return 0


def parse_recommended_parts(raw: Any) -> List[str]:
    s = str(raw or "").strip()
    if "|" not in s:
        return []
    tail = s.split("|", 1)[1].strip()
    m = re.match(r"(?i)^рек\.?\s*замена\s*:\s*(.+)$", tail)
    body = m.group(1).strip() if m else tail
    return [p.strip() for p in body.split(",") if p.strip()]


def format_materials_ru(details: Dict[str, Any]) -> str:
    dtype = details.get("type", "laser")
    if dtype == "inkjet":
        ink = details.get("ink_type", "")
        ml = details.get("ink_ml")
        if ink and ml:
            return f"Чернила: {ink}, {ml} мл"
        if ink:
            return f"Чернила: {ink}"
        return ""
    toner = details.get("toner", "")
    return f"Тонер: {toner}" if toner else ""


def parse_materials_ru(mat_str: str, type_str: str, parts_str: str) -> Dict[str, Any]:
    t_low = (type_str or "").strip().lower()
    is_ink = "струйн" in t_low or (mat_str or "").strip().lower().startswith("чернила")
    d: Dict[str, Any] = {"type": "inkjet" if is_ink else "laser"}
    mat = (mat_str or "").strip()
    if is_ink:
        m = re.match(r"(?i)^чернила\s*:\s*([^,]+)(?:,\s*(\d+)\s*мл)?", mat)
        if m:
            d["refill"] = True
            d["ink_type"] = m.group(1).strip()
            if m.group(2):
                d["ink_ml"] = int(m.group(2))
    else:
        m = re.match(r"(?i)^тонер\s*:\s*(.+)$", mat)
        if m:
            d["refill"] = True
            d["toner"] = m.group(1).strip()
    parts = [p.strip() for p in (parts_str or "").split(",") if p.strip()]
    if parts:
        d["parts"] = parts
    return d


def format_work_for_cloud(record: Dict[str, Any]) -> str:
    """
    Appends laser toner separated by a space right after 'Заправка' for Google Sheets
    (e.g. 'Заправка, Чип' + toner 'SC' -> 'Заправка SC, Чип'), while keeping inkjet untouched.
    """
    work = str(record.get("work") or "").strip()
    if not work:
        return work
    details: Dict[str, Any] = {}
    raw_det = record.get("details_json")
    if raw_det:
        try:
            details = json.loads(raw_det) if isinstance(raw_det, str) else dict(raw_det)
        except Exception:
            details = {}

    if details.get("type") == "inkjet" or bool(record.get("is_inkjet")):
        return work

    toner = str(details.get("toner") or "").strip()
    if not toner:
        return work

    # Avoid duplicating toner if it's already right after 'Заправка'
    already_pat = re.compile(rf"(?i)\bзаправка\s+{re.escape(toner)}(?=\s*(?:,|$))")
    if already_pat.search(work):
        return work

    # Replace standalone 'Заправка' (not followed by '(' like inkjet) with 'Заправка <toner>'
    return re.sub(
        r"(?i)\b(заправка)(?=\s*(?:,|$))",
        lambda m: f"{m.group(1)} {toner}",
        work,
        count=1,
    )


def strip_toner_for_app_display(
    work: str,
    details_json: str,
    is_inkjet: bool,
    known_toners: List[str],
) -> Tuple[str, str]:
    """
    Strips toner written after 'Заправка ' in Google Sheets so the in-app table stays clean
    ('Заправка, Чип'), while preserving the toner inside details_json for the Info dialog.
    """
    clean_work = str(work or "").strip()
    if not clean_work or is_inkjet:
        return clean_work, details_json

    details: Dict[str, Any] = {}
    if details_json:
        try:
            parsed = json.loads(details_json)
            if isinstance(parsed, dict):
                details = parsed
        except Exception:
            details = {}

    if details.get("type") == "inkjet":
        return clean_work, details_json

    candidates: List[str] = []
    det_toner = str(details.get("toner") or "").strip()
    if det_toner:
        candidates.append(det_toner)
    for t in known_toners or []:
        ts = str(t or "").strip()
        if ts and ts.lower() not in {c.lower() for c in candidates}:
            candidates.append(ts)

    # Sort longest first so multi-word toners match before shorter prefixes
    candidates.sort(key=len, reverse=True)

    extracted = ""
    for cand in candidates:
        pat = re.compile(rf"(?i)\b(заправка)\s+{re.escape(cand)}(?=\s*(?:,|$))")
        if pat.search(clean_work):
            clean_work = pat.sub(r"\1", clean_work, count=1)
            extracted = cand
            break

    if extracted and not det_toner:
        details.setdefault("type", "laser")
        details["refill"] = True
        details["toner"] = extracted
        details_json = json.dumps(details, ensure_ascii=False)

    return clean_work, details_json


def _clean_num_str(val: Any) -> str:
    s = str(val or "").strip()
    if not s:
        return ""
    if s.endswith(".0") and s[:-2].isdigit():
        return s[:-2]
    return s


def _is_header_row(row: List[str]) -> bool:
    joined = " ".join(c.strip().lower() for c in row[:6])
    return ("организ" in joined or "фирм" in joined or "клиент" in joined) and (
        "картридж" in joined or "работ" in joined
    )


def _is_green_rgb(bg: Dict[str, Any]) -> bool:
    if not isinstance(bg, dict) or not bg:
        return False
    r = float(bg.get("red", 0.0) or 0.0)
    g = float(bg.get("green", 0.0) or 0.0)
    b = float(bg.get("blue", 0.0) or 0.0)
    return g >= 0.35 and (g - r) >= 0.04 and (g - b) >= 0.04


def _cell_has_green_fill(cell_obj: Dict[str, Any]) -> bool:
    if not isinstance(cell_obj, dict):
        return False
    for fmt_key in ("effectiveFormat", "userEnteredFormat"):
        fmt = cell_obj.get(fmt_key) or {}
        if not isinstance(fmt, dict):
            continue
        style = fmt.get("backgroundColorStyle") or {}
        if isinstance(style, dict):
            rgb = style.get("rgbColor") or {}
            if _is_green_rgb(rgb):
                return True
        bg = fmt.get("backgroundColor") or {}
        if _is_green_rgb(bg):
            return True
    return False


def _extract_api_status(exc: Exception) -> int:
    resp = getattr(exc, "response", None)
    if resp is not None and hasattr(resp, "status_code"):
        try:
            return int(resp.status_code)
        except Exception:
            pass
    m = re.search(r"\[(\d{3})\]", str(exc))
    if m:
        return int(m.group(1))
    return 0


def _is_socket_reset_error(exc: Exception) -> bool:
    if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
        return True
    s = str(exc).lower()
    return any(
        tok in s
        for tok in (
            "10054",
            "10053",
            "connection aborted",
            "connection reset",
            "remotedisconnected",
            "remote end closed",
            "eof occurred in violation of protocol",
        )
    )


def _is_transient_net_error(exc: Exception) -> bool:
    if _is_socket_reset_error(exc) or isinstance(exc, TimeoutError):
        return True
    s = str(exc).lower()
    return any(tok in s for tok in ("read timed out", "connect timed out", "temporarily unavailable"))


def _retry_on_quota(
    fn: Callable[[], Any],
    progress_cb: Optional[Callable[[str], None]] = None,
    max_retries: int = 5,
    on_net_reset: Optional[Callable[[], None]] = None,
    retry_on_reset: bool = True,
    retry_on_5xx: bool = True,
) -> Any:
    """
    Automatically retries on Google Sheets API 429 (and optionally 5xx / socket reset).
    For non-idempotent append_row calls, pass retry_on_reset=False, retry_on_5xx=False so a
    dropped response after commit never blindly inserts a duplicate row!
    """
    waits = [15, 25, 45, 62, 65]
    net_retried = False
    for attempt in range(max_retries + 1):
        try:
            return fn()
        except Exception as exc:
            # Never multiply timeout waits; only do 1 quick reconnect on instant socket reset (if allowed)
            if retry_on_reset and _is_socket_reset_error(exc) and not net_retried:
                net_retried = True
                if on_net_reset is not None:
                    try:
                        on_net_reset()
                    except Exception:
                        pass
                if progress_cb:
                    progress_cb("Разрыв связи (10054) — повторное подключение...")
                time.sleep(0.8)
                continue
            status = _extract_api_status(exc)
            is_quota = (
                (status == 429)
                or ("quota exceeded" in str(exc).lower())
                or (retry_on_5xx and status in (500, 502, 503))
            )
            if not is_quota or attempt >= max_retries:
                raise
            wait_sec = waits[min(attempt, len(waits) - 1)]
            for left in range(wait_sec, 0, -1):
                if progress_cb:
                    progress_cb(
                        f"Лимит запросов Google API (429) — автоматическая пауза {left} сек., загрузка продолжится..."
                    )
                time.sleep(1)


class SheetsClient:
    def __init__(self, config: AppConfig):
        self.config = config
        self._lock = threading.RLock()
        self._client_lock = threading.RLock()
        self.last_changed_file_ids = set()
        self.last_flushed_file_ids = set()
        self.last_price_changed: bool = False
        self._gc: Optional[Any] = None
        self._cred_path_used: Optional[str] = None
        self._sh_cache: Dict[str, Tuple[Any, float]] = {}
        self._ws_cache: Dict[Tuple[str, str], Tuple[Any, float]] = {}
        self._verified_headers: set = set()
        self._prn_has_receipt_cache: Dict[Tuple[str, str], bool] = {}
        self._ghost_checked_ts: Dict[str, float] = {}
        self._shared_task_ts: Dict[str, float] = {}

    def _resolve_active_proxy_url(self) -> Tuple[str, str]:
        """
        Returns (proxy_url, mode_label):
        1. Explicit external proxy from config (`google_proxy`), if non-empty.
        2. Built-in local TLS/DPI bypass proxy (`net_bypass`), if `google_dpi_bypass` is enabled (default True).
        3. Direct connection ("").
        """
        custom_proxy = str(self.config.get("google_proxy", "") or "").strip()
        if custom_proxy:
            if "://" not in custom_proxy:
                custom_proxy = "http://" + custom_proxy
            return custom_proxy, "custom_proxy"
        if bool(self.config.get("google_dpi_bypass", True)):
            try:
                from app.net_bypass import ensure_local_bypass_proxy

                url = ensure_local_bypass_proxy()
                if url:
                    return url, "local_dpi_bypass"
            except Exception as exc:
                _LOG.warning("Не удалось запустить встроенный TLS/DPI-шлюз: %s", exc)
        return "", "direct"

    @staticmethod
    def _apply_proxy_to_session(sess: Any, proxy_url: str) -> None:
        if sess is None:
            return
        try:
            if proxy_url:
                sess.proxies = {"http": proxy_url, "https": proxy_url}
                sess.trust_env = False
            else:
                sess.proxies = {}
                sess.trust_env = True
        except Exception:
            pass

    @staticmethod
    def _patch_gspread_session(
        gc: Any,
        timeout_sec: float = 60.0,
        max_reset_retries: int = 2,
        proxy_url: str = "",
    ) -> None:
        """
        Hardens gspread's underlying AuthorizedSession & OAuth refresh session:
        - Uses a SCALAR timeout (never a short connect tuple like (10, 25) that causes
          google-auth / urllib3 TLS handshakes to abort at 10.0s!).
        - Routes both Sheets API and OAuth2 token refresh through the active bypass/custom proxy.
        - Retries instant socket resets (10054/10053) cleanly without multiplying timeouts.
        """
        eff_timeout = float(timeout_sec or 60.0)
        http_cli = getattr(gc, "http_client", None)
        if http_cli is not None and hasattr(http_cli, "set_timeout"):
            try:
                http_cli.set_timeout(eff_timeout)
            except Exception:
                pass
        elif hasattr(gc, "set_timeout"):
            try:
                gc.set_timeout(eff_timeout)
            except Exception:
                pass

        sess = getattr(http_cli, "session", None) if http_cli is not None else getattr(gc, "session", None)
        if sess is None:
            return

        # Apply proxy to both main AuthorizedSession and its internal OAuth refresh session
        SheetsClient._apply_proxy_to_session(sess, proxy_url)
        auth_req = getattr(sess, "_auth_request", None)
        auth_sess = getattr(auth_req, "session", None) if auth_req is not None else None
        if auth_sess is not None and auth_sess is not sess:
            SheetsClient._apply_proxy_to_session(auth_sess, proxy_url)

        if getattr(sess, "_xsvc_patched", False):
            return
        orig_request = sess.request
        waits = (0.5, 1.2)[: max(0, int(max_reset_retries))]

        def _resilient_request(method, url, *args, **kwargs):
            # Always use scalar timeout >= eff_timeout so google-auth never clamps to 10s
            cur_to = kwargs.get("timeout")
            if cur_to is None:
                kwargs["timeout"] = eff_timeout
            elif isinstance(cur_to, (int, float)):
                kwargs["timeout"] = max(float(cur_to), eff_timeout)
            elif isinstance(cur_to, tuple) and len(cur_to) == 2:
                vals = [float(x) for x in cur_to if x is not None]
                kwargs["timeout"] = max(vals + [eff_timeout])

            is_safe_read = str(method or "").strip().upper() in ("GET", "HEAD", "OPTIONS")
            for attempt in range(len(waits) + 1):
                try:
                    return orig_request(method, url, *args, **kwargs)
                except Exception as exc:
                    if (not is_safe_read) or (not _is_socket_reset_error(exc)) or attempt >= len(waits):
                        raise
                    _LOG.warning("Разрыв соединения (%s) при %s — повтор %d/%d", exc, method, attempt + 1, len(waits))
                    try:
                        sess.close()
                    except Exception:
                        pass
                    hdrs = dict(kwargs.get("headers") or {})
                    hdrs["Connection"] = "close"
                    kwargs["headers"] = hdrs
                    time.sleep(waits[attempt])

        sess.request = _resilient_request
        sess._xsvc_patched = True

    def _build_fresh_gspread_client(
        self,
        timeout_sec: float = 60.0,
        max_reset_retries: int = 2,
    ) -> Tuple[Any, str]:
        cred_path = self.config.resolve_credentials_path()
        if not cred_path.exists():
            raise FileNotFoundError(
                f"Файл ключа не найден:\n{cred_path}\n\n"
                "Положите credentials.json рядом с X-Service.exe или укажите путь в Настройках."
            )
        proxy_url, proxy_mode = self._resolve_active_proxy_url()
        creds = _get_credentials_cls().from_service_account_file(str(cred_path), scopes=SCOPES)
        gc = _get_gspread().authorize(creds)
        self._patch_gspread_session(
            gc,
            timeout_sec=timeout_sec,
            max_reset_retries=max_reset_retries,
            proxy_url=proxy_url,
        )
        _LOG.info("Создан Google Sheets клиент (режим сети: %s, таймаут: %.0f сек)", proxy_mode, float(timeout_sec))
        return gc, f"{cred_path}|{proxy_mode}|{proxy_url}"

    def _get_client(self) -> Any:
        with self._client_lock:
            cred_path = self.config.resolve_credentials_path()
            if not cred_path.exists():
                raise FileNotFoundError(
                    f"Файл ключа не найден:\n{cred_path}\n\n"
                    "Положите credentials.json рядом с X-Service.exe или укажите путь в Настройках."
                )
            proxy_url, proxy_mode = self._resolve_active_proxy_url()
            want_sig = f"{cred_path}|{proxy_mode}|{proxy_url}"
            if self._gc is None or self._cred_path_used != want_sig:
                gc, sig_used = self._build_fresh_gspread_client(
                    timeout_sec=60.0,
                    max_reset_retries=2,
                )
                self._gc = gc
                self._cred_path_used = sig_used
            return self._gc

    def reset_client(self) -> None:
        # Uses _client_lock (never blocked by background flush_pending_ops!) so UI thread never freezes.
        with self._client_lock:
            old_gc = self._gc
            self._gc = None
            self._cred_path_used = None
            self._sh_cache.clear()
            self._ws_cache.clear()
            self._verified_headers.clear()
            self._prn_has_receipt_cache.clear()
            self._ghost_checked_ts.clear()
        if old_gc is not None:
            try:
                hc = getattr(old_gc, "http_client", None)
                sess = getattr(hc, "session", None) if hc is not None else getattr(old_gc, "session", None)
                if sess is not None:
                    sess.close()
            except Exception:
                pass

    def should_run_shared_task(self, task_key: str, cooldown_sec: float, force: bool = False) -> bool:
        now = time.monotonic()
        with self._client_lock:
            if not force:
                last_ts = self._shared_task_ts.get(task_key, 0.0)
                if last_ts > 0.0 and (now - last_ts) < cooldown_sec:
                    return False
            self._shared_task_ts[task_key] = now
            return True

    def _get_cached_worksheet(self, sh: Any, title: str) -> Any:
        sh_id = str(getattr(sh, "id", "") or "")
        key = (sh_id, title)
        now = time.monotonic()
        if sh_id:
            with self._client_lock:
                entry = self._ws_cache.get(key)
                if entry is not None and (now - entry[1]) < 600.0:
                    return entry[0]
        ws = _retry_on_quota(lambda: sh.worksheet(title))
        if sh_id:
            with self._client_lock:
                self._ws_cache[key] = (ws, now)
        return ws

    def _cache_worksheet(self, sh: Any, title: str, ws: Any, verified_header: bool = False) -> None:
        sh_id = str(getattr(sh, "id", "") or "")
        if not sh_id:
            return
        with self._client_lock:
            self._ws_cache[(sh_id, title)] = (ws, time.monotonic())
            if verified_header:
                self._verified_headers.add((sh_id, title))

    def _is_header_verified(self, sh: Any, title: str) -> bool:
        sh_id = str(getattr(sh, "id", "") or "")
        if not sh_id:
            return False
        with self._client_lock:
            return (sh_id, title) in self._verified_headers

    def _safe_add_worksheet(self, sh: Any, title: str, rows: int, cols: int) -> Tuple[Any, bool]:
        """
        Race-safe worksheet creation: if two office PCs try to create e.g. '2027' simultaneously,
        catches Google API 400 ('already exists') and seamlessly opens the already-created sheet.
        Returns (worksheet, created_by_us).
        """
        try:
            ws = _retry_on_quota(lambda: sh.add_worksheet(title=title, rows=rows, cols=cols))
            return ws, True
        except Exception as exc:
            status = _extract_api_status(exc)
            low = str(exc).lower()
            is_exists = (
                "already exists" in low
                or "уже существует" in low
                or "duplicate" in low
                or (status == 400 and ("sheet" in low or "лист" in low or "name" in low or "title" in low))
            )
            if not is_exists:
                raise
            _LOG.info("Лист «%s» уже создан другим ПК — открываем существующий", title)
            sh_id = str(getattr(sh, "id", "") or "")
            if sh_id:
                with self._client_lock:
                    self._ws_cache.pop((sh_id, title), None)
                    self._verified_headers.discard((sh_id, title))
            ws = _retry_on_quota(lambda: sh.worksheet(title))
            return ws, False

    def _ensure_header_if_empty(
        self,
        ws: Any,
        header_range: str,
        header_rows: List[List[Any]],
        value_input_option: str = "USER_ENTERED",
        created_by_us: bool = True,
    ) -> None:
        if created_by_us:
            _retry_on_quota(
                lambda: ws.update(range_name=header_range, values=header_rows, value_input_option=value_input_option)
            )
            return
        first_row = _retry_on_quota(lambda: ws.row_values(1)) or []
        if not first_row or all(not str(c or "").strip() for c in first_row):
            _retry_on_quota(
                lambda: ws.update(range_name=header_range, values=header_rows, value_input_option=value_input_option)
            )

    def _invalidate_spreadsheet_cache(self, spreadsheet_id: str) -> None:
        sid = str(spreadsheet_id or "").strip()
        if not sid:
            return
        with self._client_lock:
            self._sh_cache.pop(sid, None)
            for k in [k for k in self._ws_cache.keys() if k[0] == sid]:
                self._ws_cache.pop(k, None)
            for k in [k for k in self._verified_headers if k[0] == sid]:
                self._verified_headers.discard(k)

    @staticmethod
    def _resize_worksheet_and_sync_props(ws: Any, rows: int, cols: int) -> None:
        new_r = max(1, int(rows))
        new_c = max(1, int(cols))
        _retry_on_quota(lambda: ws.resize(rows=new_r, cols=new_c))
        try:
            props = getattr(ws, "_properties", None)
            if isinstance(props, dict):
                gp = props.setdefault("gridProperties", {})
                if isinstance(gp, dict):
                    gp["rowCount"] = new_r
                    gp["columnCount"] = new_c
        except Exception:
            pass

    def open_spreadsheet(self, spreadsheet_id: str, force_refresh: bool = False) -> Any:
        sid = str(spreadsheet_id or "").strip()
        now = time.monotonic()
        if sid and not force_refresh:
            with self._client_lock:
                cached = self._sh_cache.get(sid)
                if cached is not None and (now - cached[1]) < 600.0:
                    return cached[0]
        try:
            sh = _retry_on_quota(
                lambda: self._get_client().open_by_key(sid),
                on_net_reset=self.reset_client,
            )
            if sid:
                with self._client_lock:
                    self._sh_cache[sid] = (sh, time.monotonic())
            return sh
        except _get_gspread().exceptions.APIError as exc:
            if sid:
                with self._client_lock:
                    self._sh_cache.pop(sid, None)
            email = self.config.read_service_account_email()
            if exc.response is not None and exc.response.status_code in (403, 404):
                raise PermissionError(
                    f"Нет доступа к таблице ({sid}).\n"
                    f"Откройте таблицу на Google Диске → Настройки доступа → добавьте Редактором:\n{email}"
                ) from exc
            raise

    @staticmethod
    def _extract_session_from_gc(gc: Any) -> Any:
        hc = getattr(gc, "http_client", None)
        if hc is not None and getattr(hc, "session", None) is not None:
            return hc.session
        return getattr(gc, "session", None)

    def _fetch_lightweight_meta(self, gc: Any, spreadsheet_id: str, timeout_sec: float = 25.0) -> Tuple[str, List[str]]:
        """
        Fetches ONLY spreadsheet title & worksheet titles via Google Sheets REST v4 `fields` mask
        (< 1 KB payload even for a 200,000-row workbook!). Falls back to gspread open_by_key if needed.
        """
        sess = self._extract_session_from_gc(gc)
        if sess is not None and hasattr(sess, "get"):
            url = f"https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}"
            resp = sess.get(
                url,
                params={"fields": "properties.title,sheets.properties.title"},
                timeout=float(timeout_sec),
            )
            code = int(getattr(resp, "status_code", 0) or 0)
            if code == 200:
                data = resp.json() or {}
                title = str((data.get("properties") or {}).get("title") or spreadsheet_id)
                ws_names = [
                    str((sh.get("properties") or {}).get("title") or "")
                    for sh in (data.get("sheets") or [])
                    if str((sh.get("properties") or {}).get("title") or "")
                ]
                return title, ws_names
            if code in (403, 404):
                email = self.config.read_service_account_email()
                raise PermissionError(
                    f"Нет доступа к таблице ({spreadsheet_id}).\n"
                    f"Откройте таблицу на Google Диске → Настройки доступа → добавьте Редактором: {email}"
                )
            if code == 400:
                body_txt = str(getattr(resp, "text", "") or "")
                if "not supported for this document" in body_txt.lower():
                    raise ValueError(
                        "Файл загружен как обычный .xlsx (Excel), а не Google Таблица! "
                        "Откройте его на Google Диске → Файл → Сохранить как таблицу Google и вставьте новую ссылку."
                    )
            body_snip = str(getattr(resp, "text", "") or "")[:240]
            raise RuntimeError(f"HTTP {code}: {body_snip}")

        sh = gc.open_by_key(spreadsheet_id)
        ws_names = [ws.title for ws in sh.worksheets()]
        return str(sh.title), ws_names

    def test_all_connections(
        self,
        items: List[Dict[str, Any]],
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Tests all configured tables in ONE fast pass using a single shared OAuth token &
        lightweight <1 KB metadata requests, verifying expected active sheets as well.
        Each item in `items` has: {label, spreadsheet_id, expected_sheet (optional), is_local (optional)}.
        """
        results: List[Dict[str, Any]] = []
        total = len(items)
        if total == 0:
            return results

        gc = None
        init_err = ""
        try:
            if any(not it.get("is_local") for it in items):
                gc, _ = self._build_fresh_gspread_client(timeout_sec=25.0, max_reset_retries=1)
        except Exception as exc:
            init_err = str(exc)
            _LOG.warning("Ошибка инициализации Google клиента для проверки связи: %s", init_err)

        try:
            for idx, it in enumerate(items, start=1):
                if cancel_check is not None and cancel_check():
                    break
                label = str(it.get("label") or it.get("name") or "Таблица")
                sid = str(it.get("spreadsheet_id") or "").strip()
                expected = str(it.get("expected_sheet") or "").strip()
                if progress_cb is not None:
                    progress_cb(idx, total, f"Проверка ({idx}/{total}): «{label}»...")

                if it.get("is_local"):
                    results.append(
                        {
                            "label": label,
                            "status": "local",
                            "ms": 0,
                            "title": label,
                            "sheets": [],
                            "expected_sheet": expected,
                            "message": "Локальный тестовый режим (Excel без Google Диска)",
                        }
                    )
                    continue

                if init_err:
                    results.append(
                        {
                            "label": label,
                            "status": "error",
                            "ms": 0,
                            "title": "",
                            "sheets": [],
                            "expected_sheet": expected,
                            "message": init_err,
                        }
                    )
                    continue

                t0 = time.monotonic()
                try:
                    title, ws_names = self._fetch_lightweight_meta(gc, sid, timeout_sec=25.0)
                    ms = int((time.monotonic() - t0) * 1000)
                    _LOG.info("Тест связи ОК: %s -> «%s» (%d мс, листов: %d)", label, title, ms, len(ws_names))
                    if expected and expected not in ws_names:
                        results.append(
                            {
                                "label": label,
                                "status": "warn",
                                "ms": ms,
                                "title": title,
                                "sheets": ws_names,
                                "expected_sheet": expected,
                                "message": (
                                    f"«{title}» доступна ({ms} мс), но нет активного листа «{expected}»! "
                                    f"Есть листы: {', '.join(ws_names[:10])}"
                                ),
                            }
                        )
                    else:
                        sheets_preview = ", ".join(ws_names[:8]) + ("..." if len(ws_names) > 8 else "")
                        extra_ok = f", лист «{expected}» найден" if expected else ""
                        results.append(
                            {
                                "label": label,
                                "status": "ok",
                                "ms": ms,
                                "title": title,
                                "sheets": ws_names,
                                "expected_sheet": expected,
                                "message": f"«{title}» ({ms} мс{extra_ok}; листы: {sheets_preview})",
                            }
                        )
                except Exception as exc:
                    ms = int((time.monotonic() - t0) * 1000)
                    msg = str(exc)
                    _LOG.warning("Тест связи ОШИБКА: %s (%d мс): %s", label, ms, msg)
                    results.append(
                        {
                            "label": label,
                            "status": "error",
                            "ms": ms,
                            "title": "",
                            "sheets": [],
                            "expected_sheet": expected,
                            "message": msg,
                        }
                    )
        finally:
            if gc is not None:
                try:
                    sess = self._extract_session_from_gc(gc)
                    if sess is not None:
                        sess.close()
                except Exception:
                    pass
        return results

    def test_connection(self, table_cfg: Dict[str, Any]) -> Tuple[bool, str]:
        """Backward-compatible single-table connection test using lightweight metadata request."""
        res = self.test_all_connections(
            [
                {
                    "label": str(table_cfg.get("name") or "Таблица"),
                    "spreadsheet_id": str(table_cfg.get("spreadsheet_id") or ""),
                    "expected_sheet": "",
                    "is_local": False,
                }
            ]
        )
        if not res:
            return False, "Проверка отменена."
        r0 = res[0]
        ok = r0["status"] in ("ok", "warn", "local")
        return ok, str(r0.get("message") or "")

    def ensure_active_sheet(self, sh: Any, active_year: str) -> Any:
        try:
            ws = self._get_cached_worksheet(sh, active_year)
        except _get_gspread().WorksheetNotFound:
            ws, created = self._safe_add_worksheet(sh, active_year, rows=1000, cols=6)
            self._ensure_header_if_empty(ws, "A1:F1", [ACTIVE_HEADERS], "USER_ENTERED", created_by_us=created)
            self._cache_worksheet(sh, active_year, ws, verified_header=True)
            return ws

        if not self._is_header_verified(sh, active_year):
            first_row = _retry_on_quota(lambda: ws.row_values(1)) or []
            if not first_row or all(not c.strip() for c in first_row):
                _retry_on_quota(lambda: ws.update(range_name="A1:F1", values=[ACTIVE_HEADERS], value_input_option="USER_ENTERED"))
            self._cache_worksheet(sh, active_year, ws, verified_header=True)
        return ws

    def ensure_details_sheet(self, sh: Any) -> Any:
        try:
            ws = self._get_cached_worksheet(sh, DETAILS_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            ws, created = self._safe_add_worksheet(sh, DETAILS_SHEET_NAME, rows=1000, cols=len(DETAILS_HEADERS))
            self._ensure_header_if_empty(ws, "A1:J1", [DETAILS_HEADERS], "USER_ENTERED", created_by_us=created)
            self._cache_worksheet(sh, DETAILS_SHEET_NAME, ws, verified_header=True)
        return ws

    def _read_details_map(
        self, sh: Any, sheet_name: str
    ) -> Tuple[Dict[int, Dict[str, Any]], Dict[Tuple[str, str, str], Dict[str, Any]]]:
        by_row: Dict[int, Dict[str, Any]] = {}
        by_key: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        try:
            ws = self._get_cached_worksheet(sh, DETAILS_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            return by_row, by_key

        values = _retry_on_quota(lambda: ws.get("A2:J", value_render_option="FORMATTED_VALUE")) or []
        for idx, row in enumerate(values, start=2):
            padded = list(row) + [""] * max(0, 10 - len(row))
            if padded[0].strip() != sheet_name:
                continue
            try:
                target_row = int(padded[1].strip())
            except ValueError:
                target_row = 0
            num = _clean_num_str(padded[2])
            cart = _clean_num_str(padded[3])
            date_str = normalize_date_str(padded[4])
            type_str = padded[5].strip()
            mat_str = padded[6].strip()
            parts_str = padded[7].strip()
            wear = parse_wear_value(padded[8])
            rec_parts = parse_recommended_parts(padded[8])
            comment = padded[9].strip()
            details_dict = parse_materials_ru(mat_str, type_str, parts_str)
            if rec_parts:
                details_dict["recommended_parts"] = rec_parts
            entry = {
                "details_row": idx,
                "wear": wear,
                "comment": comment,
                "is_inkjet": details_dict.get("type") == "inkjet",
                "details_json": json.dumps(details_dict, ensure_ascii=False),
            }
            if target_row > 0:
                by_row[target_row] = entry
            if num or cart:
                by_key[(num, cart.lower(), date_str)] = entry
        return by_row, by_key

    def _read_column_a_green_rows_checked(
        self,
        sh: Any,
        sheet_name: str,
        start_row: int,
        end_row: int,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> Tuple[set, bool]:
        """
        Reads green fills on column A in 10,000-row batches with automatic 429 quota recovery.
        Returns (green_rows_set, all_chunks_succeeded). Never silently wipes green fills on network failure!
        """
        green_rows = set()
        if end_row < start_row:
            return green_rows, True
        safe_title = sheet_name.replace("'", "''")
        sub_step = 10000
        fields = (
            "sheets.data.rowData.values("
            "effectiveFormat(backgroundColor,backgroundColorStyle.rgbColor)"
            ")"
        )
        all_ok = True
        cur = start_row
        while cur <= end_row:
            sub_end = min(cur + sub_step - 1, end_row)
            rng = f"'{safe_title}'!A{cur}:A{sub_end}"
            try:
                meta = _retry_on_quota(
                    lambda r=rng: sh.fetch_sheet_metadata(params={"ranges": [r], "fields": fields}),
                    progress_cb=progress_cb,
                )
                sheets_data = meta.get("sheets") or []
                if sheets_data:
                    data_blocks = sheets_data[0].get("data") or []
                    if data_blocks:
                        row_data = data_blocks[0].get("rowData") or []
                        for offset, r_obj in enumerate(row_data):
                            vals = r_obj.get("values") or []
                            if vals and _cell_has_green_fill(vals[0]):
                                green_rows.add(cur + offset)
            except Exception as exc:
                all_ok = False
                _LOG.warning(
                    "Не удалось прочитать зелёные отметки %s (%s) — сохраняем кэш счетов без сброса: %s",
                    rng,
                    sheet_name,
                    exc,
                )
            cur = sub_end + 1
            if cur <= end_row:
                time.sleep(0.35)
        return green_rows, all_ok

    def _read_column_a_green_rows_range(
        self,
        sh: Any,
        sheet_name: str,
        start_row: int,
        end_row: int,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> set:
        greens, _ok = self._read_column_a_green_rows_checked(
            sh, sheet_name, start_row, end_row, progress_cb=progress_cb
        )
        return greens

    def _read_column_a_green_rows(self, sh: Any, sheet_name: str, row_count: int) -> set:
        if row_count <= 0:
            return set()
        return self._read_column_a_green_rows_range(sh, sheet_name, 2, row_count + 1)

    def sync_active_sheet(
        self,
        table_cfg: Dict[str, Any],
        cache_db: CacheDB,
        active_year: str = "2027",
        full_color_scan: bool = False,
    ) -> int:
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        _g_sid = str(table_cfg["spreadsheet_id"])
        _now_g = time.monotonic()
        if (_now_g - self._ghost_checked_ts.get(_g_sid, 0.0)) >= 1800.0:
            self._ghost_checked_ts[_g_sid] = _now_g
            try:
                existing_titles = [w.title.strip() for w in sh.worksheets()]
                if existing_titles:
                    removed_ghosts = cache_db.purge_missing_sheets(_g_sid, existing_titles)
                    if removed_ghosts > 0:
                        _LOG.info("Удалены устаревшие локальные листы (%d строк) для «%s»", removed_ghosts, table_cfg.get("name"))
                        self.last_changed_file_ids.add(_g_sid)
            except Exception:
                pass
        ws = self.ensure_active_sheet(sh, active_year)
        values = _retry_on_quota(lambda: ws.get("A2:J", value_render_option="FORMATTED_VALUE")) or []
        if not values:
            existing_cnt = cache_db.count_sheet_records(_g_sid, active_year)
            if existing_cnt >= 10:
                _LOG.warning(
                    "Защита от пустого ответа Google (картриджи «%s» / %s): получено 0 строк при %d в кэше — очистка кэша отменена",
                    table_cfg.get("name"),
                    active_year,
                    existing_cnt,
                )
                return existing_cnt
        cached_greens = cache_db.get_billed_row_nums("records", _g_sid, active_year)
        if values and not full_color_scan and len(values) > 10000 and cache_db.count_sheet_records(_g_sid, active_year) > 0:
            tail_start = max(2, len(values) + 1 - 10000)
            tail_greens, ok_g = self._read_column_a_green_rows_checked(sh, active_year, tail_start, len(values) + 1)
            if ok_g:
                green_rows = {rn for rn in cached_greens if rn < tail_start} | tail_greens
            else:
                green_rows = cached_greens | tail_greens
        elif values:
            all_greens, ok_g = self._read_column_a_green_rows_checked(sh, active_year, 2, len(values) + 1)
            green_rows = all_greens if ok_g else (cached_greens | all_greens)
        else:
            green_rows = set()
        details_by_row, details_by_key = self._read_details_map(sh, active_year)

        slash_ord = detect_slash_date_order(r[5] for r in values if len(r) > 5 and r[5])
        records: List[Dict[str, Any]] = []
        last_org = ""
        last_date = ""

        for idx, row in enumerate(values, start=2):
            padded = list(row) + [""] * max(0, 10 - len(row))
            org_raw = padded[0].strip()
            cart = _clean_num_str(padded[1])
            num = _clean_num_str(padded[2])
            work = padded[3].strip()
            master = padded[4].strip()
            date_raw = sanitize_date_str(padded[5], slash_order=slash_ord)

            if org_raw:
                last_org = org_raw
            if date_raw:
                last_date = date_raw

            if not (org_raw or cart or num or work):
                continue

            eff_org = org_raw or last_org
            eff_date = date_raw or last_date

            det_entry = details_by_row.get(idx) or details_by_key.get((num, cart.lower(), eff_date))
            if det_entry:
                wear = det_entry["wear"]
                comment = det_entry["comment"]
                details_json = det_entry["details_json"]
                is_inkjet = det_entry["is_inkjet"]
            else:
                wear = parse_wear_value(padded[6])
                comment = padded[7].strip()
                details_json = padded[9].strip()
                is_inkjet = False
                if details_json:
                    try:
                        d = json.loads(details_json)
                        is_inkjet = d.get("type") == "inkjet"
                    except Exception:
                        pass

            known_toners = list(self.config.get("toners") or [])
            work, details_json = strip_toner_for_app_display(work, details_json, is_inkjet, known_toners)

            legacy_billed = padded[8].strip().lower() in ("да", "1", "true", "yes", "+")
            is_billed = (idx in green_rows) or legacy_billed

            records.append(
                {
                    "row_num": idx,
                    "org": eff_org,
                    "org_explicit": 1 if org_raw else 0,
                    "cartridge": cart,
                    "number": num,
                    "work": work,
                    "master": master,
                    "date_str": eff_date,
                    "wear": wear,
                    "comment": comment,
                    "billed": is_billed,
                    "details_json": details_json,
                    "is_inkjet": is_inkjet,
                }
            )

        file_id = table_cfg["spreadsheet_id"]
        hash_key = f"sheet_hash:{file_id}:{active_year}"
        new_digest = _compute_records_digest(records)
        old_digest = cache_db.get_meta(hash_key, "")
        if old_digest and old_digest == new_digest and not cache_db.has_pending_ops_for_file(file_id):
            existing_rows = cache_db.count_sheet_records(file_id, active_year)
            if existing_rows == len(records):
                return len(records)

        written = cache_db.replace_sheet_records(
            file_id=file_id,
            file_name=table_cfg["name"],
            sheet_name=active_year,
            is_archive=False,
            records=records,
        )
        cache_db.set_meta(hash_key, new_digest)
        self.last_changed_file_ids.add(file_id)
        return written

    def sync_archives(
        self,
        table_cfg: Dict[str, Any],
        cache_db: CacheDB,
        active_year: str = "2027",
        force: bool = False,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> Tuple[int, List[str]]:
        """
        Quota-safe archive loader:
        - Uses 25,000-row value chunks & 10,000-row color metadata chunks (~3.5x fewer API requests)
        - Automatically waits & resumes on HTTP 429 Quota Exceeded
        - Preserves 1-to-1 org_explicit flags and normalizes all dates to dd.MM.yyyy
        """
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        total_loaded = 0
        summary_lines: List[str] = []
        chunk_size = 25000

        for ws in sh.worksheets():
            title = ws.title.strip()
            if title == active_year or title in SERVICE_SHEETS:
                continue
            if not force and cache_db.is_archive_synced(table_cfg["spreadsheet_id"], title):
                msg = f"{table_cfg['name']} / {title}: уже в кэше (пропуск)"
                summary_lines.append(msg)
                if progress_cb:
                    progress_cb(msg)
                continue

            max_rows = max(ws.row_count, 1)
            all_records: List[Dict[str, Any]] = []
            last_org = ""
            last_date = ""
            last_batch_billed = False
            start_row = 1
            empty_chunks_in_a_row = 0

            while start_row <= max_rows:
                end_row = min(start_row + chunk_size - 1, max_rows)
                if progress_cb:
                    progress_cb(
                        f"Загрузка архива «{table_cfg['name']}» → лист «{title}» (строки {start_row:,}–{end_row:,})...".replace(
                            ",", " "
                        )
                    )
                rng_vals = f"A{start_row}:F{end_row}"
                chunk = (
                    _retry_on_quota(
                        lambda r=rng_vals: ws.get(r, value_render_option="FORMATTED_VALUE"),
                        progress_cb=progress_cb,
                    )
                    or []
                )
                if not chunk:
                    empty_chunks_in_a_row += 1
                    if empty_chunks_in_a_row >= 2:
                        break
                    start_row = end_row + 1
                    continue

                actual_end = start_row + len(chunk) - 1
                if progress_cb:
                    progress_cb(
                        f"Чтение зелёных счетов «{table_cfg['name']}» → «{title}» (строки {start_row:,}–{actual_end:,})...".replace(
                            ",", " "
                        )
                    )
                green_rows = self._read_column_a_green_rows_range(
                    sh, title, start_row, actual_end, progress_cb=progress_cb
                )

                empty_chunks_in_a_row = 0
                chunk_slash_ord = detect_slash_date_order(r[5] for r in chunk if len(r) > 5 and r[5])
                for offset, row in enumerate(chunk):
                    row_num = start_row + offset
                    padded = list(row) + [""] * max(0, 6 - len(row))
                    if row_num <= 2 and _is_header_row(padded):
                        continue

                    org_raw = padded[0].strip()
                    cart = _clean_num_str(padded[1])
                    num = _clean_num_str(padded[2])
                    work = padded[3].strip()
                    master = padded[4].strip()
                    date_raw = sanitize_date_str(padded[5], slash_order=chunk_slash_ord)

                    row_is_green = row_num in green_rows
                    if org_raw:
                        last_org = org_raw
                        last_batch_billed = row_is_green
                    if date_raw:
                        last_date = date_raw

                    if not (cart or num or work):
                        continue

                    eff_billed = row_is_green or (not org_raw and last_batch_billed)

                    all_records.append(
                        {
                            "row_num": row_num,
                            "org": org_raw or last_org,
                            "org_explicit": 1 if org_raw else 0,
                            "cartridge": cart,
                            "number": num,
                            "work": work,
                            "master": master,
                            "date_str": date_raw or last_date,
                            "wear": 0,
                            "comment": "",
                            "billed": eff_billed,
                            "details_json": "",
                            "is_inkjet": False,
                        }
                    )

                if end_row >= max_rows:
                    break
                start_row = end_row + 1
                time.sleep(0.35)

            loaded = cache_db.replace_sheet_records(
                file_id=table_cfg["spreadsheet_id"],
                file_name=table_cfg["name"],
                sheet_name=title,
                is_archive=True,
                records=all_records,
            )
            total_loaded += loaded
            billed_cnt = sum(1 for r in all_records if r.get("billed"))
            line = f"{table_cfg['name']} / {title}: загружено {loaded:,} строк (счетов: {billed_cnt:,})".replace(
                ",", " "
            )
            summary_lines.append(line)
            if progress_cb:
                progress_cb(line)

        return total_loaded, summary_lines

    def _ensure_settings_sheet(self, sh: Any) -> Any:
        try:
            ws = sh.worksheet("Настройки")
        except _get_gspread().WorksheetNotFound:
            ws, created = self._safe_add_worksheet(sh, "Настройки", rows=50, cols=4)
            default_rows = [
                ["Ключ", "Значение"],
                ["counter_base", str(self.config.get("counter_start", 38082))],
                ["toners", json.dumps(self.config.get("toners", []), ensure_ascii=False)],
                ["repair_parts", json.dumps(self.config.get("repair_parts", []), ensure_ascii=False)],
                ["inkjet_parts", json.dumps(self.config.get("inkjet_parts", []), ensure_ascii=False)],
                ["masters", json.dumps(self.config.get("masters", []), ensure_ascii=False)],
            ]
            self._ensure_header_if_empty(ws, "A1:B6", default_rows, "USER_ENTERED", created_by_us=created)
        return ws

    def _ensure_counter_sheet(self, sh: Any) -> Any:
        try:
            ws = sh.worksheet(COUNTER_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            ws, created = self._safe_add_worksheet(sh, COUNTER_SHEET_NAME, rows=500, cols=5)
            self._ensure_header_if_empty(
                ws,
                "A1:E1",
                [["Дата/Время", "Сотрудник / ПК", "Размер блока", "С номера", "По номер"]],
                "USER_ENTERED",
                created_by_us=created,
            )
        return ws

    def _read_settings_map(self, ws: Any) -> Dict[str, Tuple[int, str]]:
        values = _retry_on_quota(lambda: ws.get("A1:B50", value_render_option="FORMATTED_VALUE")) or []
        result: Dict[str, Tuple[int, str]] = {}
        for idx, row in enumerate(values, start=1):
            if len(row) >= 1 and row[0].strip():
                key = row[0].strip()
                val = row[1].strip() if len(row) >= 2 else ""
                result[key] = (idx, val)
        return result

    def reserve_number_block(
        self, main_table: Dict[str, Any], master: str = "", block_size: int = 5
    ) -> Tuple[int, int]:
        eff_bs = max(1, int(block_size or 5))
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        ws_set = self._ensure_settings_sheet(sh)
        smap = self._read_settings_map(ws_set)

        default_start = int(self.config.get("counter_start", 38082))
        if "counter_base" in smap:
            base = int(re.sub(r"[^0-9-]", "", smap["counter_base"][1]) or default_start)
        elif "next_number" in smap:
            base = int(re.sub(r"\D", "", smap["next_number"][1]) or default_start)
            ws_set.append_row(["counter_base", str(base)], value_input_option="USER_ENTERED")
        else:
            base = default_start
            ws_set.append_row(["counter_base", str(base)], value_input_option="USER_ENTERED")

        anchor_row = 0
        anchor_val = 0
        if "counter_anchor_row" in smap and "counter_anchor_value" in smap:
            try:
                anchor_row = int(re.sub(r"[^0-9]", "", smap["counter_anchor_row"][1]) or "0")
                anchor_val = int(re.sub(r"[^0-9]", "", smap["counter_anchor_value"][1]) or "0")
            except ValueError:
                anchor_row, anchor_val = 0, 0

        ws_cnt = self._ensure_counter_sheet(sh)
        host = socket.gethostname()
        ts = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        resp = _retry_on_quota(
            lambda: ws_cnt.append_row(
                [ts, f"{master or 'ПК'} ({host})", str(eff_bs)],
                value_input_option="USER_ENTERED",
                table_range="A1:C1",
            ),
            retry_on_reset=False,
            retry_on_5xx=False,
        )
        updated_range = resp.get("updates", {}).get("updatedRange", "")
        m = re.search(r"![A-Z]+(\d+)", updated_range)
        if not m:
            raise RuntimeError("Не удалось получить номер строки от Google при бронировании номеров.")

        row_idx = int(m.group(1))

        # Exact variable-block-size calculation: sum actual sizes in Col C (and respect Col E high-water mark)
        # so switching block_size (15 -> 5 -> any) can NEVER roll numbers backwards!
        prev_rows = []
        if row_idx > 2:
            try:
                prev_rows = _retry_on_quota(
                    lambda: ws_cnt.get(f"A2:E{row_idx - 1}", value_render_option="FORMATTED_VALUE")
                ) or []
            except Exception:
                prev_rows = []

        use_anchor = bool(anchor_row >= 2 and anchor_val > 0 and row_idx >= anchor_row)
        start_from_row = anchor_row if use_anchor else 2
        running_sum = anchor_val if use_anchor else base
        max_e_seen = 0

        for offset, r_prev in enumerate(prev_rows):
            r_num_sheet = 2 + offset
            if r_num_sheet < start_from_row:
                continue
            pad = list(r_prev) + [""] * max(0, 5 - len(r_prev))
            sz_digits = re.sub(r"[^0-9]", "", str(pad[2] or ""))
            sz_i = int(sz_digits) if sz_digits else eff_bs
            running_sum += max(1, sz_i)
            e_digits = re.sub(r"[^0-9]", "", str(pad[4] or ""))
            if e_digits:
                try:
                    max_e_seen = max(max_e_seen, int(e_digits))
                except ValueError:
                    pass

        block_start = max(running_sum, (max_e_seen + 1) if max_e_seen > 0 else running_sum)
        block_end = block_start + eff_bs - 1

        try:
            _retry_on_quota(
                lambda: ws_cnt.update(
                    range_name=f"D{row_idx}:E{row_idx}",
                    values=[[str(block_start), str(block_end)]],
                    value_input_option="USER_ENTERED",
                )
            )
        except Exception:
            pass

        _LOG.info(
            "Забронирован блок номеров: %d–%d (строка %d в Счётчике, размер %d, мастер=%s)",
            block_start,
            block_end,
            row_idx,
            eff_bs,
            master or "ПК",
        )
        self.config.set("counter_start", block_end + 1)
        return block_start, block_end

    def set_next_counter_value(self, main_table: Dict[str, Any], desired_next: int, block_size: int = 5) -> None:
        eff_bs = max(1, int(block_size or 5))
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        ws_cnt = self._ensure_counter_sheet(sh)
        existing_rows = _retry_on_quota(lambda: ws_cnt.get("A2:A", value_render_option="FORMATTED_VALUE")) or []
        next_block_index = len(existing_rows)
        next_row_idx = next_block_index + 2
        new_base = int(desired_next) - next_block_index * eff_bs

        ws_set = self._ensure_settings_sheet(sh)
        smap = self._read_settings_map(ws_set)
        for k_name, k_val in (
            ("counter_base", str(new_base)),
            ("counter_anchor_row", str(next_row_idx)),
            ("counter_anchor_value", str(int(desired_next))),
        ):
            if k_name in smap:
                _retry_on_quota(lambda r_i=smap[k_name][0], v=k_val: ws_set.update_cell(r_i, 2, v))
            else:
                _retry_on_quota(lambda kn=k_name, v=k_val: ws_set.append_row([kn, v], value_input_option="USER_ENTERED"))

        _LOG.info("Установлен стартовый № счётчика: %d (якорь со строки %d, пачка=%d)", int(desired_next), next_row_idx, eff_bs)
        self.config.set("counter_start", int(desired_next))
        self.config.clear_reserved_numbers()

    def sync_shared_lists(self, main_table: Dict[str, Any], push_local: bool = False) -> None:
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        ws = self._ensure_settings_sheet(sh)
        smap = self._read_settings_map(ws)

        for key in ("toners", "repair_parts", "inkjet_parts", "printer_works", "computer_works", "part_brands", "masters", "external_masters"):
            local_list: List[str] = list(self.config.get(key) or [])
            remote_list: List[str] = []
            if key in smap:
                try:
                    parsed = json.loads(smap[key][1])
                    if isinstance(parsed, list):
                        remote_list = [str(x).strip() for x in parsed if str(x).strip()]
                except Exception:
                    remote_list = []

            if push_local:
                merged = local_list
            elif key in smap and remote_list:
                # Cloud list is the single source of truth: deletions/renames on one PC propagate to all PCs!
                merged = []
                seen = set()
                for item in remote_list:
                    if key == "repair_parts" and item.lower() == "чип":
                        continue
                    if item.lower() not in seen:
                        seen.add(item.lower())
                        merged.append(item)
            else:
                merged = []
                seen = set()
                for item in remote_list + local_list:
                    if key == "repair_parts" and item.lower() == "чип":
                        continue
                    if item.lower() not in seen:
                        seen.add(item.lower())
                        merged.append(item)

            if key == "repair_parts":
                merged = [x for x in merged if x.lower() != "чип"]

            if merged != local_list:
                self.config.set(key, merged)

            if merged != remote_list or key not in smap:
                payload = json.dumps(merged, ensure_ascii=False)
                if key in smap:
                    _retry_on_quota(lambda r_i=smap[key][0], pl=payload: ws.update_cell(r_i, 2, pl))
                else:
                    _retry_on_quota(lambda k=key, pl=payload: ws.append_row([k, pl], value_input_option="USER_ENTERED"))

    def push_tables_registry(self, main_table: Dict[str, Any], registry_payload: Dict[str, Any]) -> None:
        """Stores shared Google tables registry (STRICTLY without credentials.json) in Settings sheet for offline PCs."""
        if not main_table or not isinstance(registry_payload, dict):
            return
        safe_payload = {
            k: v
            for k, v in registry_payload.items()
            if k not in ("credentials_json_text", "credentials_filename")
        }
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        ws = self._ensure_settings_sheet(sh)
        smap = self._read_settings_map(ws)
        encoded = json.dumps(safe_payload, ensure_ascii=False)
        if "tables_registry" in smap:
            _retry_on_quota(lambda r_i=smap["tables_registry"][0], pl=encoded: ws.update_cell(r_i, 2, pl))
        else:
            _retry_on_quota(lambda pl=encoded: ws.append_row(["tables_registry", pl], value_input_option="RAW"))

    def sync_tables_registry(self, main_table: Dict[str, Any]) -> bool:
        """Pulls newer shared tables registry from cloud Settings sheet (returns True if local tables config changed)."""
        if not main_table:
            return False
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        try:
            ws = _retry_on_quota(lambda: sh.worksheet("Настройки"))
        except _get_gspread().WorksheetNotFound:
            return False
        smap = self._read_settings_map(ws)
        if "tables_registry" not in smap or not smap["tables_registry"][1]:
            return False
        try:
            parsed = json.loads(smap["tables_registry"][1])
            if isinstance(parsed, dict):
                parsed.pop("credentials_json_text", None)
                return self.config.apply_tables_registry(parsed, force=False)
        except Exception:
            pass
        return False

    def push_unfinished_marks(self, main_table: Dict[str, Any], cache_db: CacheDB) -> None:
        """Persists unfinished printer/computer row marks in System Table 'Настройки' (never touches data sheets)."""
        if not main_table:
            return
        payload = cache_db.get_unfinished_tech_marks_payload()
        encoded = json.dumps(payload, ensure_ascii=False)
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        ws = self._ensure_settings_sheet(sh)
        smap = self._read_settings_map(ws)
        if "unfinished_tech_marks" in smap:
            _retry_on_quota(lambda r_i=smap["unfinished_tech_marks"][0], pl=encoded: ws.update_cell(r_i, 2, pl))
        else:
            _retry_on_quota(lambda pl=encoded: ws.append_row(["unfinished_tech_marks", pl], value_input_option="RAW"))

    def sync_unfinished_marks(self, main_table: Dict[str, Any], cache_db: CacheDB) -> bool:
        """Pulls newer unfinished tech marks from System Table 'Настройки' into local SQLite cache."""
        if not main_table:
            return False
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        try:
            ws = _retry_on_quota(lambda: sh.worksheet("Настройки"))
        except _get_gspread().WorksheetNotFound:
            return False
        smap = self._read_settings_map(ws)
        if "unfinished_tech_marks" not in smap or not smap["unfinished_tech_marks"][1]:
            return False
        try:
            parsed = json.loads(smap["unfinished_tech_marks"][1])
            if isinstance(parsed, dict):
                return cache_db.merge_remote_unfinished_tech_marks(parsed, force=False)
        except Exception:
            pass
        return False

    @staticmethod
    def _norm_client_cmp(name: str) -> str:
        s = str(name or "").strip()
        if not s:
            return ""
        return "__fl__" if is_individual_client(s) else s.lower()

    def _inspect_cartridge_sheet_tail(
        self, ws: Any, tail_limit: int = 30, hint_last_row: int = 0
    ) -> Tuple[int, str, str, List[Dict[str, Any]]]:
        def _parse_slice(vals_slice: List[List[str]], start_r: int) -> Tuple[int, str, str, List[Dict[str, Any]]]:
            slash_ord = detect_slash_date_order(r[5] for r in vals_slice if len(r) > 5 and r[5])
            l_row = start_r - 1
            l_org = ""
            l_date = ""
            rec_list: List[Dict[str, Any]] = []
            for idx_r, row_r in enumerate(vals_slice, start=start_r):
                if any(str(c or "").strip() for c in row_r[:6]):
                    l_row = idx_r
                padded = list(row_r) + [""] * max(0, 6 - len(row_r))
                org_raw = padded[0].strip()
                cart = _clean_num_str(padded[1])
                num = _clean_num_str(padded[2])
                work = padded[3].strip()
                master = padded[4].strip()
                date_raw = sanitize_date_str(padded[5], slash_order=slash_ord)
                if org_raw:
                    l_org = org_raw
                if date_raw:
                    l_date = date_raw
                if not (org_raw or cart or num or work):
                    continue
                rec_list.append(
                    {
                        "row_num": idx_r,
                        "org": org_raw or l_org,
                        "cartridge": cart,
                        "number": num,
                        "work": work,
                        "master": master,
                        "date_str": date_raw or l_date,
                    }
                )
                if len(rec_list) > tail_limit:
                    rec_list.pop(0)
            return l_row, l_org, l_date, rec_list

        max_grid = int(getattr(ws, "row_count", 0) or 0)
        clean_hint = int(hint_last_row or 0)
        if 150 < clean_hint < 1_000_000 and (max_grid == 0 or clean_hint - 120 <= max(2, max_grid - 1)):
            tail_start = max(2, clean_hint - 120)
            try:
                tail_vals = _retry_on_quota(
                    lambda s_r=tail_start: ws.get(f"A{s_r}:F", value_render_option="FORMATTED_VALUE")
                ) or []
                if tail_vals:
                    lr, lo, ld, rr = _parse_slice(tail_vals, tail_start)
                    if lr >= tail_start and lo and ld:
                        return lr, lo, ld, rr
            except Exception:
                pass

        values = _retry_on_quota(lambda: ws.get("A2:F", value_render_option="FORMATTED_VALUE")) or []
        return _parse_slice(values, 2)

    def _find_last_effective_org_and_date(self, ws: Any) -> Tuple[str, str]:
        _lr, last_org, last_date, _recent = self._inspect_cartridge_sheet_tail(ws, tail_limit=1)
        return last_org, last_date

    def append_work_record(
        self,
        table_cfg: Dict[str, Any],
        record: Dict[str, Any],
        active_year: str = "2027",
        is_retry: bool = False,
        hint_last_row: int = 0,
        synced_row_nums: Optional[set] = None,
    ) -> int:
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = self.ensure_active_sheet(sh, active_year)

        last_row, last_org, last_date, recent_rows = self._inspect_cartridge_sheet_tail(
            ws, tail_limit=30, hint_last_row=hint_last_row
        )
        rec_org = str(record.get("org", "")).strip()
        rec_cart = _clean_num_str(str(record.get("cartridge", "")))
        rec_num = _clean_num_str(str(record.get("number", "")))
        rec_work_cloud = format_work_for_cloud(record).strip()
        rec_work_raw = str(record.get("work", "")).strip()
        rec_master = str(record.get("master", "")).strip()
        rec_date = normalize_date_str(str(record.get("date_str", "")))

        # Smart idempotent duplicate protection:
        # Excludes row_nums already linked to confirmed local records (synced_row_nums),
        # so 2+ intentional identical unnumbered inkjet cartridges (440/440, 441/441)
        # NEVER collapse into one row even after a transient network retry!
        synced_set = set(synced_row_nums or ())
        if is_retry or rec_num:
            want_org = self._norm_client_cmp(rec_org)
            want_cart = rec_cart.lower()
            want_num = rec_num.lower()
            want_works = {w.lower() for w in (rec_work_cloud, rec_work_raw) if w}
            want_master = rec_master.lower()
            matched_rows: List[int] = []
            for r_tail in recent_rows:
                if rec_date and r_tail["date_str"] != rec_date:
                    continue
                if self._norm_client_cmp(r_tail["org"]) != want_org:
                    continue
                if r_tail["cartridge"].lower() != want_cart:
                    continue
                if r_tail["number"].lower() != want_num:
                    continue
                if want_master and r_tail["master"].lower() != want_master:
                    continue
                tail_w = r_tail["work"].lower()
                if want_works and tail_w not in want_works and not any(tail_w.startswith(w) for w in want_works):
                    continue
                matched_rows.append(int(r_tail["row_num"]))

            unmatched = [rn for rn in matched_rows if rn not in synced_set]
            if unmatched:
                existing_rn = unmatched[-1]
                _LOG.warning(
                    "Защита от дубля (картриджи): запись «%s / %s №%s» уже есть в строке %d — повторная запись пропущена (is_retry=%s)",
                    rec_org,
                    rec_cart,
                    rec_num or "—",
                    existing_rn,
                    is_retry,
                )
                try:
                    self._upsert_details_row(sh, active_year, existing_rn, record)
                except Exception as det_exc:
                    _LOG.warning("Не удалось обновить _Детали для строки %d: %s", existing_rn, det_exc)
                return existing_rn

        same_day = bool(last_date and rec_date and last_date == rec_date)
        same_org_batch = bool(
            same_day
            and last_org
            and rec_org
            and self._norm_client_cmp(last_org) == self._norm_client_cmp(rec_org)
        )
        org_explicit_flag = record.get("org_explicit", -1)

        # Strict Column A guard:
        # - NEVER leave Column A blank if the row directly above belongs to another client or another day.
        # - Honor org_explicit == 1 for BOTH organizations and Физ. лицо so separate parties of the same
        #   client on the same day stay cleanly separated in Google Sheets without dummy '1/2/3' suffixes!
        if not same_org_batch:
            sheet_org = rec_org
        elif org_explicit_flag == 1:
            sheet_org = rec_org
        elif org_explicit_flag == 0:
            prev_sig = record.get("batch_prev_sig")
            if isinstance(prev_sig, dict) and recent_rows:
                top_r = recent_rows[-1]
                sig_ok = (
                    top_r["cartridge"].lower() == _clean_num_str(prev_sig.get("cartridge") or "").lower()
                    and top_r["number"].lower() == _clean_num_str(prev_sig.get("number") or "").lower()
                )
                sheet_org = "" if sig_ok else rec_org
            else:
                sheet_org = ""
        else:
            sheet_org = rec_org if is_individual_client(rec_org) else ""

        sheet_date = "" if same_day else rec_date

        row_values = [
            sheet_org,
            record.get("cartridge", ""),
            record.get("number", ""),
            rec_work_cloud,
            record.get("master", ""),
            sheet_date,
        ]

        # Explicit target row after the TRUE last non-empty row across ALL columns A:F!
        # Completely replaces ws.append_row so Google Sheets can NEVER insert a row in the middle of a client batch!
        target_row = max(int(last_row or 1) + 1, 2)
        if ws.row_count <= target_row + 5:
            self._resize_worksheet_and_sync_props(ws, rows=max(ws.row_count, target_row + 250), cols=max(ws.col_count, 6))

        _retry_on_quota(
            lambda: ws.update(
                range_name=f"A{target_row}:F{target_row}",
                values=[row_values],
                value_input_option="USER_ENTERED",
            ),
            retry_on_reset=False,
            retry_on_5xx=False,
        )
        row_num = target_row

        # Explicitly clear inherited green fill in Column A on newly appended unbilled rows
        if row_num >= 2 and not record.get("billed"):
            try:
                self._reset_row_col_a_white(sh, ws, row_num)
            except Exception as bg_exc:
                _LOG.warning("Не удалось сбросить цвет ячейки A%d: %s", row_num, bg_exc)

        # Auxiliary _Детали write MUST NEVER roll back or re-trigger the already-committed main row!
        try:
            self._upsert_details_row(sh, active_year, row_num, record, is_new_row=True)
        except Exception as det_exc:
            _LOG.warning("Основная строка %d записана, но не удалось дописать _Детали: %s", row_num, det_exc)
        return row_num

    def insert_work_record_at(
        self,
        table_cfg: Dict[str, Any],
        sheet_name: str,
        insert_row_num: int,
        record: Dict[str, Any],
    ) -> int:
        target_rn = max(2, int(insert_row_num or 2))
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = self.ensure_active_sheet(sh, sheet_name)

        prev_org, prev_date = "", ""
        if target_rn > 2:
            for win_span in (40, 250, target_rn):
                w_start = max(2, target_rn - win_span)
                above = _retry_on_quota(
                    lambda s_r=w_start, e_r=target_rn - 1: ws.get(
                        f"A{s_r}:F{e_r}", value_render_option="FORMATTED_VALUE"
                    )
                ) or []
                slash_ord_i = detect_slash_date_order(r[5] for r in above if len(r) > 5 and r[5])
                p_org, p_date = "", ""
                for r in above:
                    pad = list(r) + [""] * max(0, 6 - len(r))
                    if pad[0].strip():
                        p_org = pad[0].strip()
                    d_c = sanitize_date_str(pad[5], slash_order=slash_ord_i)
                    if d_c:
                        p_date = d_c
                if p_org and not prev_org:
                    prev_org = p_org
                if p_date and not prev_date:
                    prev_date = p_date
                if (prev_org and prev_date) or w_start <= 2:
                    break

        rec_org = str(record.get("org", "")).strip()
        rec_date = normalize_date_str(str(record.get("date_str", "")))
        same_day = bool(prev_date and rec_date and prev_date == rec_date)
        same_org = bool(
            same_day and prev_org and rec_org and self._norm_client_cmp(prev_org) == self._norm_client_cmp(rec_org)
        )
        sheet_org = "" if same_org else rec_org
        sheet_date = "" if same_day else rec_date

        cart_val = str(record.get("cartridge") or "").strip() or "…"
        row_values = [
            sheet_org,
            cart_val,
            str(record.get("number") or ""),
            format_work_for_cloud(record),
            str(record.get("master") or ""),
            sheet_date,
        ]

        if ws.row_count <= target_rn + 5:
            self._resize_worksheet_and_sync_props(ws, rows=max(ws.row_count, target_rn + 250), cols=max(ws.col_count, 6))

        _retry_on_quota(
            lambda: ws.insert_row(row_values, index=target_rn, value_input_option="USER_ENTERED"),
            retry_on_reset=False,
            retry_on_5xx=False,
        )

        if not record.get("billed"):
            try:
                self._reset_row_col_a_white(sh, ws, target_rn)
            except Exception as bg_exc:
                _LOG.warning("Не удалось сбросить цвет ячейки A%d: %s", target_rn, bg_exc)

        try:
            ws_det = sh.worksheet(DETAILS_SHEET_NAME)
            vals = ws_det.get("A2:B", value_render_option="FORMATTED_VALUE") or []
            updates = []
            for idx, r in enumerate(vals, start=2):
                if len(r) >= 2 and r[0].strip() == sheet_name:
                    try:
                        r_target = int(r[1].strip())
                    except ValueError:
                        continue
                    if r_target >= target_rn:
                        updates.append({"range": f"B{idx}", "values": [[str(r_target + 1)]]})
            if updates:
                _retry_on_quota(lambda: ws_det.batch_update(updates, value_input_option="USER_ENTERED"))
        except Exception:
            pass

        try:
            self._upsert_details_row(sh, sheet_name, target_rn, record, is_new_row=True)
        except Exception as det_exc:
            _LOG.warning("Вставленная строка %d записана, но не удалось дописать _Детали: %s", target_rn, det_exc)
        return target_rn

    def _upsert_details_row(
        self,
        sh: Any,
        sheet_name: str,
        row_num: int,
        record: Dict[str, Any],
        is_new_row: bool = False,
    ) -> None:
        details = {}
        if record.get("details_json"):
            try:
                details = json.loads(record["details_json"])
            except Exception:
                details = {}

        wear = int(record.get("wear") or 0)
        rec_parts = [str(x).strip() for x in (details.get("recommended_parts") or []) if str(x).strip()]
        comment = str(record.get("comment", "")).strip()
        mat_ru = format_materials_ru(details)
        parts_ru = ", ".join(details.get("parts") or [])
        type_ru = "Струйный" if (details.get("type") == "inkjet" or record.get("is_inkjet")) else "Лазерный"

        wear_cell = WEAR_TEXT_MAP.get(wear, "")
        if wear in (1, 2) and rec_parts:
            wear_cell = f"{wear_cell} | Рек. замена: {', '.join(rec_parts)}"

        toner_val = str(details.get("toner") or "").strip()
        known_toners_low = {str(t or "").strip().lower() for t in (self.config.get("toners") or []) if str(t or "").strip()}
        cloud_work = format_work_for_cloud(record).strip()
        toner_stored_in_main_row = bool(
            type_ru == "Лазерный"
            and toner_val
            and toner_val.lower() in known_toners_low
            and re.search(rf"(?i)\bзаправка\s+{re.escape(toner_val)}(?=\s*(?:,|$))", cloud_work)
        )
        has_extra_details = bool(parts_ru or wear or rec_parts or comment or type_ru == "Струйный")
        has_any_details = bool(has_extra_details or (mat_ru and not toner_stored_in_main_row))
        if is_new_row and not has_any_details:
            return

        ws_det = self.ensure_details_sheet(sh)
        det_values = [
            sheet_name,
            str(row_num) if row_num > 0 else "",
            str(record.get("number", "")),
            str(record.get("cartridge", "")),
            normalize_date_str(str(record.get("date_str", ""))),
            type_ru,
            mat_ru,
            parts_ru,
            wear_cell,
            comment,
        ]

        if row_num > 0 and not is_new_row:
            existing = _retry_on_quota(lambda: ws_det.get("A2:B", value_render_option="FORMATTED_VALUE")) or []
            for idx, r in enumerate(existing, start=2):
                if len(r) >= 2 and r[0].strip() == sheet_name and r[1].strip() == str(row_num):
                    _retry_on_quota(
                        lambda r_i=idx: ws_det.update(
                            range_name=f"A{r_i}:J{r_i}",
                            values=[det_values],
                            value_input_option="USER_ENTERED",
                        )
                    )
                    return

        if not has_any_details:
            return

        _retry_on_quota(lambda: ws_det.append_row(det_values, value_input_option="USER_ENTERED", table_range="A1:J1"), retry_on_reset=False, retry_on_5xx=False)

    def _row_matches_expected_fingerprint(
        self,
        row_info: Dict[str, Any],
        expected: Dict[str, Any],
        catalog_rules: Optional[Dict[str, Any]] = None,
        is_exact_row: bool = False,
    ) -> bool:
        if not row_info or not isinstance(expected, dict):
            return False
        rules = catalog_rules if isinstance(catalog_rules, dict) else {}
        org_ren = rules.get("org_renames") or {}
        mod_ren = rules.get("model_renames") or {}

        exp_cart_raw = _clean_num_str(expected.get("cartridge") or "")
        row_cart_raw = str(row_info.get("cartridge") or "")
        exp_cart = _resolve_canonical_name(exp_cart_raw, mod_ren).lower() if mod_ren else exp_cart_raw.lower()
        row_cart = _resolve_canonical_name(row_cart_raw, mod_ren).lower() if mod_ren else row_cart_raw.lower()
        if exp_cart_raw == "…":
            if row_cart_raw not in ("…", ""):
                return False
        elif exp_cart and row_cart != exp_cart and row_cart_raw.lower() != exp_cart_raw.lower():
            return False

        exp_num = _clean_num_str(expected.get("number") or "").lower()
        row_num_s = str(row_info.get("number") or "").lower()
        if exp_num != row_num_s:
            return False

        exp_date = normalize_date_str(str(expected.get("date_str") or ""))
        row_date = str(row_info.get("eff_date") or "")
        if exp_date and row_date and exp_date != row_date:
            return False

        exp_org_raw = str(expected.get("org") or "").strip()
        row_org_raw = str(row_info.get("eff_org") or "").strip()
        exp_org_canon = exp_org_raw if is_individual_client(exp_org_raw) else (_resolve_canonical_name(exp_org_raw, org_ren) if org_ren else exp_org_raw)
        row_org_canon = row_org_raw if is_individual_client(row_org_raw) else (_resolve_canonical_name(row_org_raw, org_ren) if org_ren else row_org_raw)
        exp_org = self._norm_client_cmp(exp_org_canon)
        row_org = self._norm_client_cmp(row_org_canon)
        if exp_org and row_org and exp_org != row_org:
            # Unique serial № + matching cartridge + matching date on the exact expected row
            # uniquely identifies the cartridge even if client spelling/alias differs in raw sheet!
            if not (exp_num and is_exact_row):
                return False

        # For unnumbered cartridges:
        # - On the EXACT expected row_num (is_exact_row=True), matching org + cartridge + date + empty №
        #   already confirms the row even if toner or extra work wording differs in raw Google text!
        # - When scanning shifted rows (is_exact_row=False), compare toner-normalized work so
        #   'Заправка SC, Чип' (Google) always matches 'Заправка, Чип' (local cache)!
        if not exp_num and not is_exact_row:
            known_toners = list(self.config.get("toners") or [])
            exp_work_raw = str(expected.get("work") or "").strip()
            row_work_raw = str(row_info.get("work") or "").strip()
            if exp_work_raw and row_work_raw:
                exp_w_clean, _ = strip_toner_for_app_display(exp_work_raw, "", False, known_toners)
                row_w_clean, _ = strip_toner_for_app_display(row_work_raw, "", False, known_toners)
                # Also strip any custom/unlisted single-word toner after 'Заправка ' (e.g. 'Заправка Tomoe, Чип')
                _norm_w = lambda s: re.sub(
                    r"\s+", " ", re.sub(r"(?i)\b(заправка)\s+[^\s,(]+(?=(?:\s*,|$))", r"\1", s)
                ).strip().lower()
                ew_set = {exp_work_raw.lower(), exp_w_clean.lower(), _norm_w(exp_w_clean)}
                rw_set = {row_work_raw.lower(), row_w_clean.lower(), _norm_w(row_w_clean)}
                work_ok = bool(ew_set & rw_set) or any(
                    (rw.startswith(ew) or ew.startswith(rw)) for ew in ew_set for rw in rw_set if ew and rw
                )
                if not work_ok:
                    return False
        return True

    def _inspect_cartridge_window_and_locate(
        self,
        ws: Any,
        target_row: int,
        expected: Optional[Dict[str, Any]] = None,
        search_radius: int = 30,
        catalog_rules: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, Dict[int, Dict[str, Any]]]:
        """
        Reads a single window around `target_row` (expanding upward only if needed to resolve inherited org/date),
        verifies the row fingerprint against `expected` (honoring _Справочники rename rules!),
        and searches ±search_radius rows if the sheet shifted.
        Returns (resolved_row_num_or_0, rows_map).
        """
        rn_in = int(target_row or 0)
        if rn_in < 2:
            return 0, {}
        max_grid = int(getattr(ws, "row_count", 0) or 0)
        w_end = rn_in + max(search_radius, 5)
        if max_grid >= 2:
            w_end = min(w_end, max_grid)

        rows_map: Dict[int, Dict[str, Any]] = {}
        for up_span in (45, 250, 1500, rn_in):
            w_start = max(2, rn_in - up_span)
            raw_vals = _retry_on_quota(
                lambda s_r=w_start, e_r=w_end: ws.get(f"A{s_r}:F{e_r}", value_render_option="FORMATTED_VALUE")
            ) or []
            slash_ord = detect_slash_date_order(r[5] for r in raw_vals if len(r) > 5 and r[5])
            cur_org = ""
            cur_date = ""
            rows_map = {}
            for offset, r in enumerate(raw_vals):
                r_idx = w_start + offset
                pad = list(r) + [""] * max(0, 6 - len(r))
                raw_o = pad[0].strip()
                cart = _clean_num_str(pad[1])
                num = _clean_num_str(pad[2])
                work = pad[3].strip()
                master = pad[4].strip()
                raw_d = sanitize_date_str(pad[5], slash_order=slash_ord)
                if raw_o:
                    cur_org = raw_o
                if raw_d:
                    cur_date = raw_d
                rows_map[r_idx] = {
                    "row_num": r_idx,
                    "raw_org": raw_o,
                    "eff_org": raw_o or cur_org,
                    "cartridge": cart,
                    "number": num,
                    "work": work,
                    "master": master,
                    "raw_date": raw_d,
                    "eff_date": raw_d or cur_date,
                    "is_empty": not bool(raw_o or cart or num or work),
                }
            # Ensure we resolved effective org & date at or before target_row (or reached top of sheet)
            target_info = rows_map.get(rn_in)
            has_context = bool(target_info and target_info["eff_org"] and target_info["eff_date"])
            if has_context or w_start <= 2:
                break

        if not isinstance(expected, dict) or not expected:
            return rn_in, rows_map

        cand_exact = rows_map.get(rn_in)
        if (
            cand_exact is not None
            and not cand_exact["is_empty"]
            and self._row_matches_expected_fingerprint(cand_exact, expected, catalog_rules=catalog_rules, is_exact_row=True)
        ):
            return rn_in, rows_map

        # Sheet shifted (e.g. concurrent delete/insert on another PC) — search outward within ±search_radius
        best_match = 0
        best_dist = search_radius + 1
        for r_idx, r_info in rows_map.items():
            if r_info["is_empty"]:
                continue
            dist = abs(r_idx - rn_in)
            if dist > search_radius or dist >= best_dist:
                continue
            if self._row_matches_expected_fingerprint(r_info, expected, catalog_rules=catalog_rules, is_exact_row=False):
                best_dist = dist
                best_match = r_idx
        if best_match >= 2:
            _LOG.warning(
                "Сдвиг строки обнаружен по отпечатку: ожидалась строка %d, найдена в %d (%s / %s №%s)",
                rn_in,
                best_match,
                expected.get("org") or "—",
                expected.get("cartridge") or "—",
                expected.get("number") or "—",
            )
            return best_match, rows_map

        actual_at_rn = rows_map.get(rn_in) or {}
        _LOG.warning(
            "Защита от промаха: строка %d не совпала с отпечатком в окне ±%d — операция безопасно пропущена | "
            "ожидалось: (%s / %s №%s / %s / %s) | в Google[%d]: (%s / %s №%s / %s / %s)",
            rn_in,
            search_radius,
            expected.get("org") or "—",
            expected.get("cartridge") or "—",
            expected.get("number") or "—",
            expected.get("work") or "—",
            expected.get("date_str") or "—",
            rn_in,
            actual_at_rn.get("eff_org") or "—",
            actual_at_rn.get("cartridge") or "—",
            actual_at_rn.get("number") or "—",
            actual_at_rn.get("work") or "—",
            actual_at_rn.get("eff_date") or "—",
        )
        return 0, rows_map

    def update_work_record(
        self,
        table_cfg: Dict[str, Any],
        sheet_name: str,
        row_num: int,
        record: Dict[str, Any],
        expected: Optional[Dict[str, Any]] = None,
        catalog_rules: Optional[Dict[str, Any]] = None,
    ) -> int:
        if row_num < 2:
            return 0
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = sh.worksheet(sheet_name)

        eff_exp = expected if isinstance(expected, dict) else (record.get("expected") if isinstance(record.get("expected"), dict) else None)
        resolved_row, rows_map = self._inspect_cartridge_window_and_locate(
            ws, row_num, expected=eff_exp, catalog_rules=catalog_rules
        )
        if resolved_row < 2:
            return 0

        prev_org, prev_date = "", ""
        for r_idx in sorted(k for k in rows_map.keys() if k < resolved_row):
            ri = rows_map[r_idx]
            if ri["raw_org"]:
                prev_org = ri["raw_org"]
            if ri["raw_date"]:
                prev_date = ri["raw_date"]

        rec_org = str(record.get("org", "")).strip()
        rec_date = normalize_date_str(str(record.get("date_str", "")))
        same_day = bool(prev_date and rec_date and prev_date == rec_date)
        org_ren = (catalog_rules or {}).get("org_renames") or {}
        prev_org_c = prev_org if is_individual_client(prev_org) else (_resolve_canonical_name(prev_org, org_ren) if org_ren else prev_org)
        rec_org_c = rec_org if is_individual_client(rec_org) else (_resolve_canonical_name(rec_org, org_ren) if org_ren else rec_org)
        same_org = bool(
            same_day and prev_org and rec_org and self._norm_client_cmp(prev_org_c) == self._norm_client_cmp(rec_org_c)
        )
        org_explicit_flag = record.get("org_explicit", -1)

        if not same_org:
            sheet_org = rec_org
        elif org_explicit_flag == 1:
            sheet_org = rec_org
        else:
            sheet_org = ""

        row_values = [
            sheet_org,
            record.get("cartridge", ""),
            record.get("number", ""),
            format_work_for_cloud(record),
            record.get("master", ""),
            "" if same_day else rec_date,
        ]

        # Protect the row immediately BELOW so changing client or date on resolved_row NEVER pulls row+1 with it!
        batch_updates: List[Dict[str, Any]] = [
            {"range": f"A{resolved_row}:F{resolved_row}", "values": [row_values]}
        ]
        old_info = rows_map.get(resolved_row) or {}
        below_info = rows_map.get(resolved_row + 1)
        if below_info and not below_info["is_empty"]:
            old_eff_org = str(old_info.get("eff_org") or "")
            old_eff_date = str(old_info.get("eff_date") or "")
            if (
                not below_info["raw_org"]
                and old_eff_org
                and self._norm_client_cmp(old_eff_org) != self._norm_client_cmp(rec_org)
            ):
                batch_updates.append({"range": f"A{resolved_row + 1}", "values": [[old_eff_org]]})
            if (
                not below_info["raw_date"]
                and old_eff_date
                and rec_date
                and old_eff_date != rec_date
            ):
                batch_updates.append({"range": f"F{resolved_row + 1}", "values": [[old_eff_date]]})

        if len(batch_updates) == 1:
            _retry_on_quota(
                lambda: ws.update(
                    range_name=f"A{resolved_row}:F{resolved_row}",
                    values=[row_values],
                    value_input_option="USER_ENTERED",
                )
            )
        else:
            _retry_on_quota(lambda: ws.batch_update(batch_updates, value_input_option="USER_ENTERED"))

        self._upsert_details_row(sh, sheet_name, resolved_row, record)
        return resolved_row

    def delete_work_record(
        self,
        table_cfg: Dict[str, Any],
        sheet_name: str,
        row_num: int,
        expected: Optional[Dict[str, Any]] = None,
        catalog_rules: Optional[Dict[str, Any]] = None,
    ) -> bool:
        if row_num < 2:
            return False
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = sh.worksheet(sheet_name)

        resolved_row, rows_map = self._inspect_cartridge_window_and_locate(
            ws, row_num, expected=expected, catalog_rules=catalog_rules
        )
        if resolved_row < 2:
            return False

        # Protect the row immediately BELOW BEFORE deleting resolved_row:
        # if resolved_row held the client name in Col A or date in Col F and row+1 had them blank,
        # carry them down into row+1 first so row+1 never merges into the wrong client/date above!
        cur_info = rows_map.get(resolved_row)
        below_info = rows_map.get(resolved_row + 1)
        if cur_info and below_info and not below_info["is_empty"]:
            carry_updates: List[Dict[str, Any]] = []
            if cur_info["raw_org"] and not below_info["raw_org"]:
                carry_updates.append({"range": f"A{resolved_row + 1}", "values": [[cur_info["raw_org"]]]})
            if cur_info["raw_date"] and not below_info["raw_date"]:
                carry_updates.append({"range": f"F{resolved_row + 1}", "values": [[cur_info["raw_date"]]]})
            if carry_updates:
                _retry_on_quota(lambda: ws.batch_update(carry_updates, value_input_option="USER_ENTERED"))

        _retry_on_quota(lambda: ws.delete_rows(resolved_row))

        try:
            ws_det = sh.worksheet(DETAILS_SHEET_NAME)
            vals = ws_det.get("A2:B", value_render_option="FORMATTED_VALUE") or []
            del_det_rows = []
            updates = []
            for idx, r in enumerate(vals, start=2):
                if len(r) >= 2 and r[0].strip() == sheet_name:
                    try:
                        r_target = int(r[1].strip())
                    except ValueError:
                        continue
                    if r_target == resolved_row:
                        del_det_rows.append(idx)
                    elif r_target > resolved_row:
                        updates.append({"range": f"B{idx}", "values": [[str(r_target - 1)]]})
            if updates:
                ws_det.batch_update(updates, value_input_option="USER_ENTERED")
            for det_idx in reversed(del_det_rows):
                ws_det.delete_rows(det_idx)
        except Exception:
            pass
        return True

    @staticmethod
    def _find_empty_row_runs(values: List[List[Any]], start_row: int = 2) -> Tuple[List[Tuple[int, int, int]], int, int]:
        """
        Scans A{start_row}:J values and finds contiguous runs of completely empty rows
        strictly between non-empty data rows.
        Returns (empty_runs[(start_r, end_r, count)], non_empty_count, last_non_empty_row).
        """
        empty_runs: List[Tuple[int, int, int]] = []
        non_empty_count = 0
        last_non_empty = 0
        in_empty = False
        run_start = 0

        for offset, row in enumerate(values or []):
            r_idx = start_row + offset
            has_data = any(str(c or "").strip() != "" for c in row[:10])
            if has_data:
                non_empty_count += 1
                if in_empty:
                    empty_runs.append((run_start, r_idx - 1, r_idx - run_start))
                    in_empty = False
                last_non_empty = r_idx
            else:
                if not in_empty and last_non_empty > 0:
                    in_empty = True
                    run_start = r_idx

        return empty_runs, non_empty_count, last_non_empty

    def inspect_cartridge_sheet_gaps(
        self,
        table_cfg: Dict[str, Any],
        active_year: str = "2027",
    ) -> Dict[str, Any]:
        """Read-only inspection of empty-row gaps in an active cartridge sheet and linked 'Детали' rows."""
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"], force_refresh=True)
        ws = self.ensure_active_sheet(sh, active_year)
        values = _retry_on_quota(lambda: ws.get("A2:J", value_render_option="FORMATTED_VALUE")) or []
        empty_runs, non_empty_count, last_non_empty = self._find_empty_row_runs(values, start_row=2)
        total_empty = sum(cnt for _s, _e, cnt in empty_runs)
        first_gap_row = empty_runs[0][0] if empty_runs else 0

        details_to_update = 0
        if empty_runs:
            try:
                ws_det = sh.worksheet(DETAILS_SHEET_NAME)
                det_vals = _retry_on_quota(lambda: ws_det.get("A2:B", value_render_option="FORMATTED_VALUE")) or []
                for r in det_vals:
                    if len(r) >= 2 and str(r[0] or "").strip() == str(active_year):
                        try:
                            rn = int(float(str(r[1] or "").strip()))
                        except ValueError:
                            continue
                        if any(e_r < rn for _s_r, e_r, _cnt in empty_runs):
                            details_to_update += 1
            except Exception:
                pass

        return {
            "table_name": str(table_cfg.get("name") or ""),
            "sheet_name": str(active_year),
            "total_gaps": len(empty_runs),
            "total_empty_rows": total_empty,
            "non_empty_rows": non_empty_count,
            "last_non_empty_row": last_non_empty,
            "first_gap_row": first_gap_row,
            "details_to_update": details_to_update,
            "empty_runs": empty_runs,
        }

    def compact_cartridge_sheet_gaps(
        self,
        table_cfg: Dict[str, Any],
        cache_db: CacheDB,
        active_year: str = "2027",
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        """
        Safely removes ONLY completely empty rows strictly between data rows in an active cartridge sheet
        using atomic bottom-to-top deleteDimension requests (preserving all values, dates & green fills),
        automatically updates all shifted row references in 'Детали', and re-syncs the local cache.
        """
        sid = str(table_cfg["spreadsheet_id"])
        with self._lock:
            if cache_db.has_pending_ops_for_file(sid):
                if progress_cb:
                    progress_cb("Отправка несинхронизированных записей перед сжатием...")
                _fl, rem, err = self._flush_pending_ops_locked(cache_db)
                if rem > 0 and cache_db.has_pending_ops_for_file(sid):
                    raise RuntimeError(
                        f"Есть неотправленные локальные изменения ({rem} шт.) — дождитесь синхронизации: {err}"
                    )

            if progress_cb:
                progress_cb(f"Чтение листа «{active_year}» таблицы «{table_cfg.get('name')}»...")
            sh = self.open_spreadsheet(sid, force_refresh=True)
            ws = self.ensure_active_sheet(sh, active_year)
            values = _retry_on_quota(lambda: ws.get("A2:J", value_render_option="FORMATTED_VALUE")) or []
            empty_runs, non_empty_count, last_non_empty = self._find_empty_row_runs(values, start_row=2)

            if not empty_runs:
                return {
                    "removed_rows": 0,
                    "removed_gaps": 0,
                    "updated_details": 0,
                    "non_empty_rows": non_empty_count,
                    "new_last_row": last_non_empty,
                }

            # Safety assertion: verify every single row inside every empty run is 100% blank across A:J!
            for s_r, e_r, _cnt in empty_runs:
                for check_r in range(s_r, e_r + 1):
                    idx0 = check_r - 2
                    if 0 <= idx0 < len(values):
                        if any(str(c or "").strip() != "" for c in values[idx0][:10]):
                            raise RuntimeError(f"Защита данных: строка {check_r} не пустая — сжатие отменено.")

            total_empty = sum(cnt for _s, _e, cnt in empty_runs)
            sheet_id = getattr(ws, "id", None)
            if sheet_id is None:
                raise RuntimeError("Не удалось определить sheetId листа для удаления пустых строк.")

            # Order strictly BOTTOM-TO-TOP so deleting lower empty ranges NEVER shifts upper coordinates!
            runs_desc = sorted(empty_runs, key=lambda x: x[0], reverse=True)
            reqs = [
                {
                    "deleteDimension": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": s_r - 1,
                            "endIndex": e_r,
                        }
                    }
                }
                for s_r, e_r, _cnt in runs_desc
            ]

            if progress_cb:
                progress_cb(f"Удаление {total_empty:,} пустых строк ({len(empty_runs)} разрывов)...".replace(",", " "))
            chunk_sz = 80
            for i in range(0, len(reqs), chunk_sz):
                batch_part = reqs[i : i + chunk_sz]
                _retry_on_quota(
                    lambda bp=batch_part: sh.batch_update({"requests": bp}),
                    retry_on_reset=False,
                    retry_on_5xx=False,
                )

            # Update every shifted row reference in sheet 'Детали' in one batch_update
            updated_details = 0
            try:
                ws_det = sh.worksheet(DETAILS_SHEET_NAME)
                det_vals = _retry_on_quota(lambda: ws_det.get("A2:B", value_render_option="FORMATTED_VALUE")) or []
                det_updates: List[Dict[str, Any]] = []
                for det_row_idx, r in enumerate(det_vals, start=2):
                    if len(r) >= 2 and str(r[0] or "").strip() == str(active_year):
                        try:
                            old_rn = int(float(str(r[1] or "").strip()))
                        except ValueError:
                            continue
                        shift = sum(cnt for _s_r, e_r, cnt in empty_runs if e_r < old_rn)
                        if shift > 0:
                            det_updates.append({"range": f"B{det_row_idx}", "values": [[str(old_rn - shift)]]})
                if det_updates:
                    if progress_cb:
                        progress_cb(f"Обновление ссылок в листе «Детали» ({len(det_updates)} шт.)...")
                    _retry_on_quota(lambda: ws_det.batch_update(det_updates, value_input_option="USER_ENTERED"))
                    updated_details = len(det_updates)
            except Exception as det_exc:
                _LOG.warning("Сжатие выполнено, но не удалось обновить лист Детали: %s", det_exc)

            self._invalidate_spreadsheet_cache(sid)
            if progress_cb:
                progress_cb("Обновление локального кэша и зелёных счетов...")
            cache_db.set_meta(f"sheet_hash:{sid}:{active_year}", "")
            self.sync_active_sheet(table_cfg, cache_db, active_year=active_year, full_color_scan=True)

            new_last_row = max(1, last_non_empty - total_empty)
            _LOG.info(
                "Сжатие пустых строк «%s» (%s): удалено %d пустых строк (%d разрывов), обновлено Детали=%d, новая посл. строка=%d",
                table_cfg.get("name"),
                active_year,
                total_empty,
                len(empty_runs),
                updated_details,
                new_last_row,
            )
            return {
                "removed_rows": total_empty,
                "removed_gaps": len(empty_runs),
                "updated_details": updated_details,
                "non_empty_rows": non_empty_count,
                "new_last_row": new_last_row,
            }

    def _reset_row_col_a_white(self, sh: Any, ws: Any, row_num: int) -> None:
        """
        Explicitly sets Column A background to pure white on newly appended unbilled rows
        so Google Sheets NEVER inherits green 'Счёт выставлен' fill from the row above.
        """
        rn = int(row_num or 0)
        if rn < 2:
            return
        sheet_id = getattr(ws, "id", None)
        if sheet_id is None:
            return
        white = {"red": 1.0, "green": 1.0, "blue": 1.0}
        req = {
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": rn - 1,
                    "endRowIndex": rn,
                    "startColumnIndex": 0,
                    "endColumnIndex": 1,
                },
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": white,
                        "backgroundColorStyle": {"rgbColor": white},
                    }
                },
                "fields": "userEnteredFormat(backgroundColor,backgroundColorStyle)",
            }
        }
        _retry_on_quota(lambda: sh.batch_update({"requests": [req]}))

    def _resolve_cartridge_billed_rows(
        self,
        table_cfg: Dict[str, Any],
        sheet_name: str,
        row_nums: List[int],
        row_fingerprints: Optional[Dict[str, Any]] = None,
        catalog_rules: Optional[Dict[str, Any]] = None,
        search_radius: int = 30,
    ) -> Tuple[List[int], bool]:
        """Verifies target cartridge rows before painting green/white; tracks ±30 row shifts in 1 API call."""
        valid = sorted({int(r) for r in (row_nums or []) if 2 <= int(r) < 1_000_000})
        if not valid or not isinstance(row_fingerprints, dict) or not row_fingerprints:
            return valid, False

        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = self._get_cached_worksheet(sh, sheet_name)
        min_rn, max_rn = valid[0], valid[-1]
        if (max_rn - min_rn) > 400:
            resolved_all: List[int] = []
            any_shifted = False
            for rn in valid:
                exp = row_fingerprints.get(str(rn))
                if not isinstance(exp, dict) or not exp:
                    resolved_all.append(rn)
                    continue
                res_rn, _rmap = self._inspect_cartridge_window_and_locate(
                    ws, rn, expected=exp, search_radius=search_radius, catalog_rules=catalog_rules
                )
                if res_rn >= 2:
                    if res_rn != rn:
                        any_shifted = True
                    resolved_all.append(res_rn)
                else:
                    any_shifted = True
            return sorted(set(resolved_all)), any_shifted

        max_grid = int(getattr(ws, "row_count", 0) or 0)
        w_end = max_rn + max(search_radius, 5)
        if max_grid >= 2:
            w_end = min(w_end, max_grid)
        rows_map: Dict[int, Dict[str, Any]] = {}
        for up_span in (45, 250, 1500, min_rn):
            w_start = max(2, min_rn - up_span)
            raw_vals = _retry_on_quota(
                lambda s_r=w_start, e_r=w_end: ws.get(f"A{s_r}:F{e_r}", value_render_option="FORMATTED_VALUE")
            ) or []
            slash_ord = detect_slash_date_order(r[5] for r in raw_vals if len(r) > 5 and r[5])
            cur_org, cur_date = "", ""
            rows_map = {}
            for offset, r in enumerate(raw_vals):
                r_idx = w_start + offset
                pad = list(r) + [""] * max(0, 6 - len(r))
                raw_o = pad[0].strip()
                cart = _clean_num_str(pad[1])
                num = _clean_num_str(pad[2])
                work = pad[3].strip()
                master = pad[4].strip()
                raw_d = sanitize_date_str(pad[5], slash_order=slash_ord)
                if raw_o:
                    cur_org = raw_o
                if raw_d:
                    cur_date = raw_d
                rows_map[r_idx] = {
                    "row_num": r_idx,
                    "raw_org": raw_o,
                    "eff_org": raw_o or cur_org,
                    "cartridge": cart,
                    "number": num,
                    "work": work,
                    "master": master,
                    "raw_date": raw_d,
                    "eff_date": raw_d or cur_date,
                    "is_empty": not bool(raw_o or cart or num or work),
                }
            first_info = rows_map.get(min_rn)
            if (first_info and first_info["eff_org"] and first_info["eff_date"]) or w_start <= 2:
                break

        resolved: List[int] = []
        used: set = set()
        any_shifted = False
        for rn in valid:
            exp = row_fingerprints.get(str(rn))
            if not isinstance(exp, dict) or not exp:
                resolved.append(rn)
                used.add(rn)
                continue
            cand = rows_map.get(rn)
            if (
                cand is not None
                and not cand["is_empty"]
                and rn not in used
                and self._row_matches_expected_fingerprint(cand, exp, catalog_rules=catalog_rules, is_exact_row=True)
            ):
                resolved.append(rn)
                used.add(rn)
                continue
            best_m, best_d = 0, search_radius + 1
            for r_idx, r_info in rows_map.items():
                if r_info["is_empty"] or r_idx in used:
                    continue
                dist = abs(r_idx - rn)
                if dist > search_radius or dist >= best_d:
                    continue
                if self._row_matches_expected_fingerprint(r_info, exp, catalog_rules=catalog_rules, is_exact_row=False):
                    best_d, best_m = dist, r_idx
            if best_m >= 2:
                any_shifted = True
                _LOG.warning(
                    "Сдвиг строки при выставлении счёта (картриджи): ожидалась %d -> найдена в %d (%s / %s №%s)",
                    rn,
                    best_m,
                    exp.get("org") or "—",
                    exp.get("cartridge") or "—",
                    exp.get("number") or "—",
                )
                resolved.append(best_m)
                used.add(best_m)
            else:
                any_shifted = True
                _LOG.warning(
                    "Защита счёта (картриджи): строка %d не совпала с отпечатком (%s / %s №%s) в окне ±%d — пропущена",
                    rn,
                    exp.get("org") or "—",
                    exp.get("cartridge") or "—",
                    exp.get("number") or "—",
                    search_radius,
                )
        return sorted(set(resolved)), any_shifted

    def _resolve_printer_billed_rows(
        self,
        table_cfg: Dict[str, Any],
        sheet_name: str,
        row_nums: List[int],
        row_fingerprints: Optional[Dict[str, Any]] = None,
        catalog_rules: Optional[Dict[str, Any]] = None,
        search_radius: int = 30,
    ) -> Tuple[List[int], bool]:
        """Verifies target printer rows before painting green/white; tracks ±30 row shifts in 1 API call."""
        valid = sorted({int(r) for r in (row_nums or []) if 2 <= int(r) < 1_000_000})
        if not valid or not isinstance(row_fingerprints, dict) or not row_fingerprints:
            return valid, False

        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = self._get_cached_worksheet(sh, sheet_name)
        has_receipt = self._get_printer_has_receipt(sh, ws, sheet_name)
        org_ren = (catalog_rules or {}).get("org_renames") or {}

        def _norm_prn_cl(s: str) -> str:
            st = str(s or "").strip()
            if not st:
                return ""
            if is_individual_client(st):
                return "__fl__"
            canon = _resolve_canonical_name(st, org_ren) if org_ren else st
            return self._norm_client_cmp(canon)

        def _match_prn(r_info: Dict[str, Any], exp: Dict[str, Any], is_exact: bool) -> bool:
            exp_dev = str(exp.get("device") or "").strip().lower()
            row_dev = str(r_info.get("device") or "").strip().lower()
            if exp_dev and row_dev and exp_dev != row_dev:
                return False
            exp_sn = _clean_num_str(exp.get("serial") or "").lower()
            row_sn = str(r_info.get("serial") or "").lower()
            if exp_sn != row_sn:
                return False
            exp_dt = normalize_date_str(str(exp.get("date_str") or ""))
            row_dt = str(r_info.get("eff_date") or "")
            if exp_dt and row_dt and exp_dt != row_dt:
                return False
            exp_cl = _norm_prn_cl(str(exp.get("client") or ""))
            row_cl = _norm_prn_cl(str(r_info.get("client") or ""))
            if exp_cl and row_cl and exp_cl != row_cl:
                if not (exp_sn and is_exact):
                    return False
            return True

        clusters: List[List[int]] = []
        for rn in valid:
            if not clusters or (rn - clusters[-1][-1]) > 400:
                clusters.append([rn])
            else:
                clusters[-1].append(rn)

        resolved: List[int] = []
        used: set = set()
        any_shifted = False
        max_grid = int(getattr(ws, "row_count", 0) or 0)

        for cl_rows in clusters:
            c_min, c_max = cl_rows[0], cl_rows[-1]
            w_end = c_max + max(search_radius, 5)
            if max_grid >= 2:
                w_end = min(w_end, max_grid)
            rows_map: Dict[int, Dict[str, Any]] = {}
            for up_span in (45, 250, c_min):
                w_start = max(2, c_min - up_span)
                raw_vals = _retry_on_quota(
                    lambda s_r=w_start, e_r=w_end: ws.get(f"A{s_r}:K{e_r}", value_render_option="FORMATTED_VALUE")
                ) or []
                d_col = 6 if has_receipt else 5
                slash_ord = detect_slash_date_order(r[d_col] for r in raw_vals if len(r) > d_col and r[d_col])
                cur_date = ""
                rows_map = {}
                for offset, r in enumerate(raw_vals):
                    r_idx = w_start + offset
                    pad = list(r) + [""] * max(0, 11 - len(r))
                    client = pad[0].strip()
                    device = pad[2].strip() if has_receipt else pad[1].strip()
                    serial = _clean_num_str(pad[3] if has_receipt else pad[2])
                    raw_d = sanitize_date_str(pad[d_col], slash_order=slash_ord)
                    if raw_d:
                        cur_date = raw_d
                    rows_map[r_idx] = {
                        "row_num": r_idx,
                        "client": client,
                        "device": device,
                        "serial": serial,
                        "eff_date": raw_d or cur_date,
                        "is_empty": not bool(client or device or serial),
                    }
                first_info = rows_map.get(c_min)
                if (first_info and first_info["eff_date"]) or w_start <= 2:
                    break

            for rn in cl_rows:
                exp = row_fingerprints.get(str(rn))
                if not isinstance(exp, dict) or not exp:
                    resolved.append(rn)
                    used.add(rn)
                    continue
                cand = rows_map.get(rn)
                if cand is not None and not cand["is_empty"] and rn not in used and _match_prn(cand, exp, True):
                    resolved.append(rn)
                    used.add(rn)
                    continue
                best_m, best_d = 0, search_radius + 1
                for r_idx, r_info in rows_map.items():
                    if r_info["is_empty"] or r_idx in used:
                        continue
                    dist = abs(r_idx - rn)
                    if dist > search_radius or dist >= best_d:
                        continue
                    if _match_prn(r_info, exp, False):
                        best_d, best_m = dist, r_idx
                if best_m >= 2:
                    any_shifted = True
                    _LOG.warning(
                        "Сдвиг строки при выставлении счёта (принтеры): ожидалась %d -> найдена в %d (%s / %s S/n:%s)",
                        rn,
                        best_m,
                        exp.get("client") or "—",
                        exp.get("device") or "—",
                        exp.get("serial") or "—",
                    )
                    resolved.append(best_m)
                    used.add(best_m)
                else:
                    any_shifted = True
                    _LOG.warning(
                        "Защита счёта (принтеры): строка %d не совпала с отпечатком (%s / %s S/n:%s) в окне ±%d — пропущена",
                        rn,
                        exp.get("client") or "—",
                        exp.get("device") or "—",
                        exp.get("serial") or "—",
                        search_radius,
                    )
        return sorted(set(resolved)), any_shifted

    def set_rows_billed(
        self,
        table_cfg: Dict[str, Any],
        sheet_name: str,
        row_nums: List[int],
        billed: bool = True,
    ) -> None:
        valid_rows = sorted({int(r) for r in row_nums if 2 <= int(r) < 1_000_000})
        if not valid_rows:
            return
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = self._get_cached_worksheet(sh, sheet_name)
        sheet_id = ws.id

        if billed:
            color = {"red": 146 / 255.0, "green": 208 / 255.0, "blue": 80 / 255.0}
        else:
            color = {"red": 1.0, "green": 1.0, "blue": 1.0}

        requests_body = []
        for r in valid_rows:
            requests_body.append(
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": r - 1,
                            "endRowIndex": r,
                            "startColumnIndex": 0,
                            "endColumnIndex": 1,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": color,
                                "backgroundColorStyle": {"rgbColor": color},
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,backgroundColorStyle)",
                    }
                }
            )
        _retry_on_quota(lambda: sh.batch_update({"requests": requests_body}))

    # ---- Price Sheet Sync (`Прайс` in Main Spreadsheet) ----
    def ensure_price_sheet(self, sh: Any) -> Any:
        try:
            ws = sh.worksheet(PRICE_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            ws, created = self._safe_add_worksheet(sh, PRICE_SHEET_NAME, rows=300, cols=len(PRICE_HEADERS))
            self._ensure_header_if_empty(ws, "A1:S1", [PRICE_HEADERS], "USER_ENTERED", created_by_us=created)
        return ws

    def push_price_sheet(self, main_table: Dict[str, Any], cache_db: CacheDB) -> int:
        from app.price_data import CATEGORY_LABELS, parse_repairs_json

        items = cache_db.get_price_items()
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        ws = self.ensure_price_sheet(sh)

        rows_out: List[List[Any]] = [PRICE_HEADERS]
        for it in items:
            cat_code = str(it.get("category") or "laser_mono")
            cat_label = CATEGORY_LABELS.get(cat_code, "Лазерные Ч/Б")
            repairs = parse_repairs_json(it.get("repairs_json") or it.get("repairs"))

            def _rep_cell(rkey: str) -> Any:
                if cat_code in ("inkjet", "repair_office", "repair_pc"):
                    return ""
                entry = repairs.get(rkey) or {}
                if entry.get("enabled") and int(entry.get("price") or 0) > 0:
                    return int(entry["price"])
                return ""

            cogs_obj = {
                "refill_cogs": int(it.get("refill_cogs") or 0),
                "repairs_cogs": {k: int((repairs.get(k) or {}).get("cogs") or 0) for k in repairs},
            }
            has_cogs = cogs_obj["refill_cogs"] > 0 or any(v > 0 for v in cogs_obj["repairs_cogs"].values())
            cogs_str = json.dumps(cogs_obj, ensure_ascii=False) if has_cogs else ""

            rows_out.append(
                [
                    cat_label,
                    str(it.get("brand") or ""),
                    str(it.get("cartridge") or ""),
                    str(it.get("printers") or ""),
                    str(it.get("construct_type") or ""),
                    int(it.get("yield_pages") or 0) or "",
                    str(it.get("volume_ml") or ""),
                    int(it.get("refill_price") or 0) or "",
                    int(it.get("refill_orig_price") or 0) or "",
                    _rep_cell("drum"),
                    _rep_cell("blade"),
                    _rep_cell("pcr"),
                    _rep_cell("doctor"),
                    _rep_cell("mag_roller"),
                    _rep_cell("chip"),
                    "",  # Восстановление убрано — все детали считаются по отдельности
                    str(it.get("note") or ""),
                    "Да" if it.get("is_ours") else "",
                    cogs_str,
                ]
            )

        needed_rows = max(len(rows_out) + 20, 150)
        if ws.row_count < needed_rows:
            _retry_on_quota(lambda: ws.resize(rows=needed_rows, cols=len(PRICE_HEADERS)))
        elif ws.col_count < len(PRICE_HEADERS):
            _retry_on_quota(lambda: ws.resize(rows=ws.row_count, cols=len(PRICE_HEADERS)))

        self._safe_overwrite_sheet_table(ws, "S", rows_out, value_input_option="USER_ENTERED")
        return len(items)

    def sync_price_sheet(self, main_table: Dict[str, Any], cache_db: CacheDB) -> int:
        from app.price_data import CATEGORY_BY_LABEL

        self.last_price_changed = False
        # If local edits are waiting to be pushed, do not overwrite them!
        if cache_db.has_pending_price_sync():
            return cache_db.count_price_items()

        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        ws = self.ensure_price_sheet(sh)
        values = _retry_on_quota(lambda: ws.get("A2:S", value_render_option="FORMATTED_VALUE")) or []

        # If Google Sheet `Прайс` is brand new / empty, seed local defaults and upload them once!
        if not values or all(not any(str(c).strip() for c in r) for r in values):
            cache_db.ensure_default_price_seeded()
            return self.push_price_sheet(main_table, cache_db)

        def _parse_int(raw: Any) -> int:
            s = re.sub(r"[^0-9]", "", str(raw or ""))
            return int(s) if s else 0

        parsed_items: List[Dict[str, Any]] = []
        repair_keys_order = ("drum", "blade", "pcr", "doctor", "mag_roller", "chip")

        for idx, row in enumerate(values, start=1):
            padded = list(row) + [""] * max(0, 19 - len(row))
            cart = padded[2].strip()
            if not cart:
                continue
            cat_raw = padded[0].strip().lower()
            cat_code = CATEGORY_BY_LABEL.get(cat_raw, "laser_mono")
            if cat_raw in ("laser_mono", "laser_color", "inkjet", "repair_office", "repair_pc"):
                cat_code = cat_raw

            cogs_raw = padded[18].strip()
            cogs_data: Dict[str, Any] = {}
            if cogs_raw:
                try:
                    cogs_data = json.loads(cogs_raw)
                except Exception:
                    cogs_data = {}
            repairs_cogs = cogs_data.get("repairs_cogs") or {}

            repairs: Dict[str, Dict[str, Any]] = {}
            if cat_code not in ("inkjet", "repair_office", "repair_pc"):
                for offset, rkey in enumerate(repair_keys_order):
                    pv = _parse_int(padded[9 + offset])
                    repairs[rkey] = {
                        "enabled": pv > 0,
                        "price": pv,
                        "cogs": int(repairs_cogs.get(rkey) or 0),
                    }

            parsed_items.append(
                {
                    "category": cat_code,
                    "brand": padded[1].strip() or "Прочие",
                    "cartridge": cart,
                    "printers": padded[3].strip(),
                    "construct_type": padded[4].strip() or ("Фиксированная" if cat_code in ("repair_office", "repair_pc") else ("Струйный" if cat_code == "inkjet" else "Всё-в-одном")),
                    "yield_pages": _parse_int(padded[5]),
                    "volume_ml": padded[6].strip(),
                    "refill_price": _parse_int(padded[7]),
                    "refill_orig_price": _parse_int(padded[8]),
                    "refill_cogs": int(cogs_data.get("refill_cogs") or 0),
                    "repairs_json": json.dumps(repairs, ensure_ascii=False),
                    "is_ours": padded[17].strip().lower() in ("да", "1", "true", "yes", "+", "★"),
                    "note": padded[16].strip(),
                    "sort_order": idx * 10,
                }
            )

        if parsed_items:
            p_hash_key = f"price_sheet_hash:{main_table['spreadsheet_id']}"
            new_p_digest = hashlib.sha256(
                json.dumps(parsed_items, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
            old_p_digest = cache_db.get_meta(p_hash_key, "")
            if old_p_digest and old_p_digest == new_p_digest and cache_db.count_price_items() == len(parsed_items):
                self.last_price_changed = False
                return len(parsed_items)
            applied, cnt = cache_db.replace_all_price_items_if_clean(parsed_items)
            if applied:
                cache_db.set_meta(p_hash_key, new_p_digest)
                self.last_price_changed = True
            return cnt
        return cache_db.count_price_items()


    CATALOGS_SHEET_NAME = "_Справочники"
    CATALOGS_HEADERS = ["Тип", "Значение", "Доп"]

    def ensure_catalogs_sheet(self, sh: Any) -> Any:
        try:
            return self._get_cached_worksheet(sh, self.CATALOGS_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            ws, created = self._safe_add_worksheet(sh, self.CATALOGS_SHEET_NAME, rows=500, cols=3)
            self._ensure_header_if_empty(ws, "A1:C1", [self.CATALOGS_HEADERS], "RAW", created_by_us=created)
            self._cache_worksheet(sh, self.CATALOGS_SHEET_NAME, ws, verified_header=True)
            return ws

    def push_catalogs_sheet(self, main_table: Dict[str, Any], cache_db: CacheDB) -> int:
        if not main_table:
            return 0
        with self._lock:
            sh = self.open_spreadsheet(main_table["spreadsheet_id"])
            ws = self.ensure_catalogs_sheet(sh)

            try:
                rem_vals = _retry_on_quota(lambda: ws.get("A2:C", value_render_option="FORMATTED_VALUE")) or []
                if rem_vals:
                    rem_snap = self._parse_catalogs_rows(rem_vals)
                    if rem_snap:
                        cache_db.apply_remote_catalog_snapshot(rem_snap, prefer_local=True)
            except Exception as exc:
                _LOG.warning("Не удалось слить _Справочники перед выгрузкой: %s", exc)

            snap = cache_db.get_catalog_snapshot()
            rows_out: List[List[Any]] = [self.CATALOGS_HEADERS]

            rules_json = json.dumps(snap.get("rules") or {}, ensure_ascii=False)
            for idx in range(0, max(1, len(rules_json)), 35000):
                rows_out.append(["rules_chunk", str(idx // 35000), rules_json[idx:idx + 35000]])

            orgs = list(snap.get("orgs") or [])
            for i in range(0, len(orgs), 400):
                rows_out.append(["orgs_batch", str(i // 400), json.dumps(orgs[i:i + 400], ensure_ascii=False)])

            models = list(snap.get("models") or [])
            for i in range(0, len(models), 400):
                rows_out.append(["models_batch", str(i // 400), json.dumps(models[i:i + 400], ensure_ascii=False)])

            devices = list(snap.get("devices") or [])
            for i in range(0, len(devices), 400):
                rows_out.append(["devices_batch", str(i // 400), json.dumps(devices[i:i + 400], ensure_ascii=False)])

            needed = max(len(rows_out) + 20, 100)
            if ws.row_count < needed:
                _retry_on_quota(lambda: ws.resize(rows=needed, cols=3))
            self._safe_overwrite_sheet_table(ws, "C", rows_out, value_input_option="RAW")
            return len(orgs) + len(models) + len(devices)

    @staticmethod
    def _parse_catalogs_rows(values: List[List[str]]) -> Dict[str, Any]:
        rules_parts: Dict[int, str] = {}
        orgs: List[str] = []
        models: List[Any] = []
        devices: List[str] = []
        for row in values:
            padded = list(row) + [""] * max(0, 3 - len(row))
            kind = padded[0].strip()
            idx_s = padded[1].strip()
            payload = padded[2]
            if kind == "rules_chunk":
                try:
                    rules_parts[int(idx_s or "0")] = payload
                except ValueError:
                    pass
            elif kind == "orgs_batch" and payload:
                try:
                    arr = json.loads(payload)
                    if isinstance(arr, list):
                        orgs.extend(arr)
                except Exception:
                    pass
            elif kind == "models_batch" and payload:
                try:
                    arr = json.loads(payload)
                    if isinstance(arr, list):
                        models.extend(arr)
                except Exception:
                    pass
            elif kind == "devices_batch" and payload:
                try:
                    arr = json.loads(payload)
                    if isinstance(arr, list):
                        devices.extend(arr)
                except Exception:
                    pass

        rules: Dict[str, Any] = {}
        if rules_parts:
            full_rules = "".join(rules_parts[k] for k in sorted(rules_parts.keys()))
            try:
                parsed = json.loads(full_rules)
                if isinstance(parsed, dict):
                    rules = parsed
            except Exception:
                rules = {}
        return {"orgs": orgs, "models": models, "devices": devices, "rules": rules}

    def sync_catalogs_sheet(self, main_table: Dict[str, Any], cache_db: CacheDB) -> bool:
        if not main_table:
            return False
        if cache_db.has_pending_catalog_sync():
            return False
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        try:
            ws = self._get_cached_worksheet(sh, self.CATALOGS_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            return False
        values = _retry_on_quota(lambda: ws.get("A2:C", value_render_option="FORMATTED_VALUE")) or []
        if not values:
            return False
        cat_hash_key = f"catalogs_sheet_hash_v2:{main_table['spreadsheet_id']}"
        new_cat_hash = hashlib.sha256(json.dumps(values, ensure_ascii=False).encode("utf-8")).hexdigest()
        if cache_db.get_meta(cat_hash_key, "") == new_cat_hash:
            return False
        snap = self._parse_catalogs_rows(values)
        cache_db.apply_remote_catalog_snapshot(snap)
        cache_db.set_meta(cat_hash_key, new_cat_hash)
        _LOG.info(
            "Синхронизированы единые _Справочники (организаций: %d, моделей: %d, правил склейки: %d)",
            len(snap.get("orgs") or []),
            len(snap.get("models") or []),
            len((snap.get("rules") or {}).get("org_renames") or {}) + len((snap.get("rules") or {}).get("model_renames") or {}),
        )
        return True

    PROFILES_SHEET_NAME = "_Профили"
    PROFILES_HEADERS = ["user_id", "user_name", "user_avatar", "updated_at"]

    def ensure_profiles_sheet(self, sh):
        try:
            return self._get_cached_worksheet(sh, self.PROFILES_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            ws, created = self._safe_add_worksheet(sh, self.PROFILES_SHEET_NAME, rows=100, cols=len(self.PROFILES_HEADERS))
            self._ensure_header_if_empty(ws, "A1:D1", [self.PROFILES_HEADERS], "RAW", created_by_us=created)
            self._cache_worksheet(sh, self.PROFILES_SHEET_NAME, ws, verified_header=True)
            return ws

    def upsert_remote_profile(self, main_table: Dict[str, Any], profile: Dict[str, Any]) -> None:
        if not main_table or not profile:
            return
        uid = str(profile.get("user_id") or "").strip()
        if not uid:
            return
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        ws = self.ensure_profiles_sheet(sh)
        values = _retry_on_quota(lambda: ws.get("A2:D", value_render_option="FORMATTED_VALUE")) or []
        row_vals = [
            uid,
            str(profile.get("user_name") or "").strip(),
            str(profile.get("user_avatar") or "cap_master").strip() or "cap_master",
            str(profile.get("updated_at") or datetime.now().strftime("%d.%m.%Y %H:%M:%S")),
        ]
        target_row = 0
        for idx, row in enumerate(values, start=2):
            if row and str(row[0]).strip() == uid:
                target_row = idx
                break
        if target_row >= 2:
            _retry_on_quota(
                lambda: ws.update(
                    range_name=f"A{target_row}:D{target_row}",
                    values=[row_vals],
                    value_input_option="RAW",
                )
            )
        else:
            _retry_on_quota(
                lambda: ws.append_rows([row_vals], value_input_option="RAW", insert_data_option="INSERT_ROWS")
            )

    def sync_profiles_sheet(self, main_table: Dict[str, Any], cache_db: CacheDB) -> int:
        if not main_table:
            return 0
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        try:
            ws = self._get_cached_worksheet(sh, self.PROFILES_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            return 0
        values = _retry_on_quota(lambda: ws.get("A2:D", value_render_option="FORMATTED_VALUE")) or []
        parsed: List[Dict[str, Any]] = []
        for row in values:
            padded = list(row) + [""] * max(0, 4 - len(row))
            uid = padded[0].strip()
            if not uid:
                continue
            parsed.append(
                {
                    "user_id": uid,
                    "user_name": padded[1].strip(),
                    "user_avatar": padded[2].strip() or "cap_master",
                    "updated_at": padded[3].strip(),
                }
            )
        my_uid = str(self.config.get_user_id() or "").strip()
        return cache_db.replace_remote_profiles(parsed, keep_user_id=my_uid)

    def delete_remote_profile(self, main_table: Dict[str, Any], user_id: str) -> bool:
        uid = str(user_id or "").strip()
        if not main_table or not uid:
            return False
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        try:
            ws = self._get_cached_worksheet(sh, self.PROFILES_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            return False
        values = _retry_on_quota(lambda: ws.get("A2:A", value_render_option="FORMATTED_VALUE")) or []
        to_delete = []
        for idx, row in enumerate(values, start=2):
            if row and str(row[0]).strip() == uid:
                to_delete.append(idx)
        for row_idx in sorted(to_delete, reverse=True):
            _retry_on_quota(lambda ri=row_idx: ws.delete_rows(ri))
        return bool(to_delete)

    ARCADE_SHEET_NAME = "_Рекорды"
    ARCADE_HEADERS = ["game_id", "user_id", "user_name", "user_avatar", "best_score", "achieved_at"]

    def ensure_arcade_sheet(self, sh: Any) -> Any:
        try:
            return self._get_cached_worksheet(sh, self.ARCADE_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            ws, created = self._safe_add_worksheet(sh, self.ARCADE_SHEET_NAME, rows=200, cols=len(self.ARCADE_HEADERS))
            self._ensure_header_if_empty(ws, "A1:F1", [self.ARCADE_HEADERS], "RAW", created_by_us=created)
            self._cache_worksheet(sh, self.ARCADE_SHEET_NAME, ws, verified_header=True)
            return ws

    def upsert_remote_arcade_score(self, main_table: Dict[str, Any], payload: Dict[str, Any]) -> None:
        if not main_table or not payload:
            return
        gid = str(payload.get("game_id") or "").strip().lower()
        uid = str(payload.get("user_id") or "").strip()
        sc = max(0, int(payload.get("best_score") or 0))
        if not gid or not uid or sc <= 0:
            return
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        ws = self.ensure_arcade_sheet(sh)
        values = _retry_on_quota(lambda: ws.get("A2:F", value_render_option="FORMATTED_VALUE")) or []
        row_vals = [
            gid,
            uid,
            str(payload.get("user_name") or "").strip(),
            str(payload.get("user_avatar") or "cap_master").strip() or "cap_master",
            str(sc),
            str(payload.get("achieved_at") or datetime.now().strftime("%d.%m.%Y")),
        ]
        target_row = 0
        existing_score = 0
        for idx, row in enumerate(values, start=2):
            if len(row) >= 2 and str(row[0]).strip().lower() == gid and str(row[1]).strip() == uid:
                target_row = idx
                try:
                    existing_score = int(re.sub(r"[^0-9]", "", str(row[4] if len(row) > 4 else "0")) or "0")
                except Exception:
                    existing_score = 0
                break
        if target_row >= 2:
            if sc < existing_score:
                return
            _retry_on_quota(
                lambda: ws.update(
                    range_name=f"A{target_row}:F{target_row}",
                    values=[row_vals],
                    value_input_option="RAW",
                )
            )
        else:
            _retry_on_quota(
                lambda: ws.append_rows([row_vals], value_input_option="RAW", insert_data_option="INSERT_ROWS")
            )

    def sync_arcade_sheet(self, main_table: Dict[str, Any], cache_db: CacheDB) -> int:
        if not main_table:
            return 0
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        try:
            ws = self._get_cached_worksheet(sh, self.ARCADE_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            return 0
        values = _retry_on_quota(lambda: ws.get("A2:F", value_render_option="FORMATTED_VALUE")) or []
        parsed: List[Dict[str, Any]] = []
        for row in values:
            padded = list(row) + [""] * max(0, 6 - len(row))
            gid = padded[0].strip().lower()
            uid = padded[1].strip()
            sc_digits = re.sub(r"[^0-9]", "", padded[4])
            sc = int(sc_digits) if sc_digits else 0
            if not gid or not uid or sc <= 0:
                continue
            parsed.append(
                {
                    "game_id": gid,
                    "user_id": uid,
                    "user_name": padded[2].strip() or "Сотрудник",
                    "user_avatar": padded[3].strip() or "cap_master",
                    "best_score": sc,
                    "achieved_at": padded[5].strip(),
                }
            )
        return cache_db.merge_remote_arcade_scores(parsed)

    WORKLOAD_SHEET_NAME = "_Загруженность"
    WORKLOAD_HEADERS = [
        "entry_uid",
        "work_date",
        "start_min",
        "client",
        "qty",
        "comment",
        "created_at",
        "updated_at",
        "updated_ts",
        "deleted",
    ]

    def ensure_workload_sheet(self, sh: Any) -> Any:
        try:
            return self._get_cached_worksheet(sh, self.WORKLOAD_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            ws, created = self._safe_add_worksheet(sh, self.WORKLOAD_SHEET_NAME, rows=400, cols=len(self.WORKLOAD_HEADERS))
            self._ensure_header_if_empty(ws, "A1:J1", [self.WORKLOAD_HEADERS], "RAW", created_by_us=created)
            self._cache_worksheet(sh, self.WORKLOAD_SHEET_NAME, ws, verified_header=True)
            return ws

    @staticmethod
    def _parse_workload_rows(values: List[List[str]]) -> List[Dict[str, Any]]:
        parsed: List[Dict[str, Any]] = []
        for row in values:
            padded = list(row) + [""] * max(0, 10 - len(row))
            uid = padded[0].strip()
            wdate = padded[1].strip()
            if not uid or not wdate:
                continue
            try:
                smin = int(re.sub(r"[^0-9]", "", padded[2]) or "540")
            except ValueError:
                smin = 540
            try:
                qty = max(1, int(re.sub(r"[^0-9]", "", padded[4]) or "1"))
            except ValueError:
                qty = 1
            try:
                uts = float(padded[8].strip() or "0")
            except ValueError:
                uts = 0.0
            parsed.append(
                {
                    "entry_uid": uid,
                    "work_date": wdate,
                    "start_min": smin,
                    "client": padded[3].strip() or "Физ. лицо",
                    "qty": qty,
                    "comment": padded[5].strip(),
                    "created_at": padded[6].strip(),
                    "updated_at": padded[7].strip(),
                    "updated_ts": uts,
                    "deleted": 1 if padded[9].strip().lower() in ("1", "да", "true", "yes") else 0,
                }
            )
        return parsed

    def push_workload_sheet(self, main_table: Dict[str, Any], cache_db: CacheDB) -> int:
        from app.workload_engine import WorkloadStore

        if not main_table:
            return 0
        with self._lock:
            store = WorkloadStore(cache_db)
            sh = self.open_spreadsheet(main_table["spreadsheet_id"])
            ws = self.ensure_workload_sheet(sh)

            # Pre-merge remote changes BEFORE overwriting — if remote read fails, ABORT so we NEVER wipe a colleague's slot!
            rem_vals = _retry_on_quota(lambda: ws.get("A2:J", value_render_option="FORMATTED_VALUE")) or []
            if rem_vals:
                rem_parsed = self._parse_workload_rows(rem_vals)
                if rem_parsed:
                    store.merge_remote_entries(rem_parsed)

            entries = store.list_all_for_sync(limit=0)
            rows_out: List[List[Any]] = [self.WORKLOAD_HEADERS]
            for e in entries:
                rows_out.append(
                    [
                        str(e.get("entry_uid") or ""),
                        str(e.get("work_date") or ""),
                        str(int(e.get("start_min") or 540)),
                        str(e.get("client") or "Физ. лицо"),
                        str(max(1, int(e.get("qty") or 1))),
                        str(e.get("comment") or ""),
                        str(e.get("created_at") or ""),
                        str(e.get("updated_at") or ""),
                        str(float(e.get("updated_ts") or 0.0)),
                        "1" if e.get("deleted") else "",
                    ]
                )
            needed = max(len(rows_out) + 40, 150)
            if ws.row_count < needed:
                self._resize_worksheet_and_sync_props(ws, rows=needed, cols=len(self.WORKLOAD_HEADERS))
            self._safe_overwrite_sheet_table(ws, "J", rows_out, value_input_option="RAW")
            return len(entries)

    def sync_workload_sheet(self, main_table: Dict[str, Any], cache_db: CacheDB) -> int:
        from app.workload_engine import WorkloadStore

        if not main_table:
            return 0
        store = WorkloadStore(cache_db)
        if store.has_pending_workload_sync():
            return 0
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        try:
            ws = self._get_cached_worksheet(sh, self.WORKLOAD_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            return 0
        values = _retry_on_quota(lambda: ws.get("A2:J", value_render_option="FORMATTED_VALUE")) or []
        if not values:
            return 0
        parsed = self._parse_workload_rows(values)
        return store.merge_remote_entries(parsed)

    AUDIT_SHEET_NAME = "_История"
    AUDIT_HEADERS = [
        "event_uid",
        "file_id",
        "sheet_name",
        "row_num",
        "record_key",
        "action",
        "user_name",
        "user_avatar",
        "timestamp_str",
        "details",
    ]

    def ensure_audit_sheet(self, sh):
        try:
            ws = self._get_cached_worksheet(sh, self.AUDIT_SHEET_NAME)
            return ws
        except _get_gspread().WorksheetNotFound:
            ws, created = self._safe_add_worksheet(sh, self.AUDIT_SHEET_NAME, rows=1000, cols=len(self.AUDIT_HEADERS))
            self._ensure_header_if_empty(ws, "A1:J1", [self.AUDIT_HEADERS], "RAW", created_by_us=created)
            self._cache_worksheet(sh, self.AUDIT_SHEET_NAME, ws, verified_header=True)
            return ws

    def append_audit_events(self, main_table: Dict[str, Any], events: List[Dict[str, Any]]) -> None:
        if not main_table or not events:
            return
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        ws = self.ensure_audit_sheet(sh)
        rows_out = []
        for ev in events:
            rows_out.append(
                [
                    str(ev.get("event_uid") or ""),
                    str(ev.get("file_id") or ""),
                    str(ev.get("sheet_name") or ""),
                    str(int(ev.get("row_num") or 0)),
                    str(ev.get("record_key") or ""),
                    str(ev.get("action") or ""),
                    str(ev.get("user_name") or ""),
                    str(ev.get("user_avatar") or "cap_master"),
                    str(ev.get("timestamp_str") or ""),
                    str(ev.get("details") or ""),
                ]
            )
        if rows_out:
            _retry_on_quota(
                lambda: ws.append_rows(rows_out, value_input_option="RAW", insert_data_option="INSERT_ROWS")
            )

    def sync_audit_sheet(self, main_table: Dict[str, Any], cache_db: CacheDB, max_tail: int = 600) -> int:
        if not main_table:
            return 0
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        try:
            ws = self._get_cached_worksheet(sh, self.AUDIT_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            return 0
        values = _retry_on_quota(lambda: ws.get("A2:J", value_render_option="FORMATTED_VALUE")) or []
        if not values:
            return 0
        if len(values) > max_tail:
            values = values[-max_tail:]
        parsed: List[Dict[str, Any]] = []
        for row in values:
            padded = list(row) + [""] * max(0, 10 - len(row))
            uid = padded[0].strip()
            if not uid:
                continue
            try:
                rnum = int(padded[3].strip() or "0")
            except ValueError:
                rnum = 0
            parsed.append(
                {
                    "event_uid": uid,
                    "file_id": padded[1].strip(),
                    "sheet_name": padded[2].strip(),
                    "row_num": rnum,
                    "record_key": padded[4].strip(),
                    "action": padded[5].strip(),
                    "user_name": padded[6].strip(),
                    "user_avatar": padded[7].strip() or "cap_master",
                    "timestamp_str": padded[8].strip(),
                    "details": padded[9].strip(),
                }
            )
        return cache_db.merge_remote_audit_events(parsed)

    # ==================== TYPOGRAPHY SHEETS SYNC (Типография + Типография_Услуги) ====================
    TYPO_SERVICES_SHEET_NAME = "Типография_Услуги"
    TYPO_SERVICES_HEADERS = ["Категория", "Услуга", "Ед.", "Цена"]

    TYPO_ORDERS_SHEET_NAME = "Типография"
    TYPO_ORDERS_HEADERS = [
        "order_uid",
        "№",
        "Клиент",
        "Телефон",
        "Срочно",
        "Статус",
        "Работы_JSON",
        "Файлы_JSON",
        "Комментарий",
        "Создал_UID",
        "Создал",
        "Аватар",
        "Создан",
        "Обновил",
        "Обновлён",
        "updated_ts",
        "История_JSON",
        "Удалён",
        "Срок_Запрос",
        "Срок_Итог",
        "Срок_Статус",
        "Срок_Кем",
    ]

    def ensure_typo_services_sheet(self, sh: Any) -> Any:
        try:
            return self._get_cached_worksheet(sh, self.TYPO_SERVICES_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            ws, created = self._safe_add_worksheet(sh, self.TYPO_SERVICES_SHEET_NAME, rows=200, cols=len(self.TYPO_SERVICES_HEADERS))
            self._ensure_header_if_empty(ws, "A1:D1", [self.TYPO_SERVICES_HEADERS], "RAW", created_by_us=created)
            self._cache_worksheet(sh, self.TYPO_SERVICES_SHEET_NAME, ws, verified_header=True)
            return ws

    def _safe_overwrite_sheet_table(self, ws: Any, last_col: str, rows_out: List[List[Any]], value_input_option: str = "RAW") -> None:
        """
        Zero-data-loss table rewrite: writes new rows directly over existing cells first,
        then clears ONLY trailing leftover rows below len(rows_out) — NEVER leaves a blank sheet!
        """
        existing_col_a = _retry_on_quota(lambda: ws.get("A1:A", value_render_option="FORMATTED_VALUE")) or []
        prev_len = len(existing_col_a)
        new_len = len(rows_out)
        _retry_on_quota(
            lambda: ws.update(
                range_name=f"A1:{last_col}{new_len}",
                values=rows_out,
                value_input_option=value_input_option,
            )
        )
        if prev_len > new_len:
            _retry_on_quota(lambda: ws.batch_clear([f"A{new_len + 1}:{last_col}{prev_len}"]))

    def push_typo_services_sheet(self, main_table: Dict[str, Any], cache_db: CacheDB) -> int:
        if not main_table:
            return 0
        with self._lock:
            items = cache_db.get_typo_services()
            sh = self.open_spreadsheet(main_table["spreadsheet_id"])
            ws = self.ensure_typo_services_sheet(sh)
            rows_out: List[List[Any]] = [self.TYPO_SERVICES_HEADERS]
            for it in items:
                rows_out.append(
                    [
                        str(it.get("category") or ""),
                        str(it.get("name") or ""),
                        str(it.get("unit") or "шт"),
                        str(int(it.get("price") or 0)),
                    ]
                )
            needed = max(len(rows_out) + 20, 100)
            if ws.row_count < needed:
                _retry_on_quota(lambda: ws.resize(rows=needed, cols=len(self.TYPO_SERVICES_HEADERS)))
            self._safe_overwrite_sheet_table(ws, "D", rows_out, value_input_option="USER_ENTERED")
            return len(items)

    def sync_typo_services_sheet(self, main_table: Dict[str, Any], cache_db: CacheDB) -> int:
        if not main_table:
            return 0
        if cache_db.has_pending_typo_services_sync():
            return cache_db.count_typo_services()
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        ws = self.ensure_typo_services_sheet(sh)
        values = _retry_on_quota(lambda: ws.get("A2:D", value_render_option="FORMATTED_VALUE")) or []
        if not values or all(not any(str(c).strip() for c in r) for r in values):
            cache_db.ensure_default_typo_services_seeded()
            return self.push_typo_services_sheet(main_table, cache_db)
        parsed = []
        for idx, row in enumerate(values, start=1):
            padded = list(row) + [""] * max(0, 4 - len(row))
            name = padded[1].strip()
            if not name:
                continue
            price_digits = re.sub(r"[^0-9]", "", padded[3])
            parsed.append(
                {
                    "category": padded[0].strip() or "Печать документов",
                    "name": name,
                    "unit": padded[2].strip() or "шт",
                    "price": int(price_digits) if price_digits else 0,
                    "sort_order": idx * 10,
                }
            )
        if parsed:
            _ok, cnt = cache_db.replace_all_typo_services_if_clean(parsed)
            return cnt
        return cache_db.count_typo_services()

    def ensure_typo_orders_sheet(self, sh: Any) -> Any:
        try:
            return self._get_cached_worksheet(sh, self.TYPO_ORDERS_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            ws, created = self._safe_add_worksheet(sh, self.TYPO_ORDERS_SHEET_NAME, rows=500, cols=len(self.TYPO_ORDERS_HEADERS))
            self._ensure_header_if_empty(ws, "A1:V1", [self.TYPO_ORDERS_HEADERS], "RAW", created_by_us=created)
            self._cache_worksheet(sh, self.TYPO_ORDERS_SHEET_NAME, ws, verified_header=True)
            return ws

    @staticmethod
    def _parse_typo_order_rows(values: List[List[str]]) -> List[Dict[str, Any]]:
        from app.typo_data import normalize_typo_status

        parsed: List[Dict[str, Any]] = []
        for row in values:
            padded = list(row) + [""] * max(0, 22 - len(row))
            uid = padded[0].strip()
            if not uid:
                continue
            try:
                onum = int(re.sub(r"[^0-9]", "", padded[1]) or "0")
            except ValueError:
                onum = 0
            try:
                uts = float(padded[15].strip() or "0")
            except ValueError:
                uts = 0.0
            parsed.append(
                {
                    "order_uid": uid,
                    "order_num": onum,
                    "client": padded[2].strip(),
                    "phone": padded[3].strip(),
                    "urgent": padded[4].strip().lower() in ("да", "1", "true", "yes", "+"),
                    "status": normalize_typo_status(padded[5]),
                    "items_json": padded[6].strip() or "[]",
                    "files_json": padded[7].strip() or "[]",
                    "comment": padded[8].strip(),
                    "created_by_uid": padded[9].strip(),
                    "created_by_name": padded[10].strip(),
                    "created_by_avatar": padded[11].strip() or "cap_master",
                    "created_at": padded[12].strip(),
                    "updated_by_name": padded[13].strip(),
                    "updated_at": padded[14].strip(),
                    "updated_ts": uts,
                    "history_json": padded[16].strip() or "[]",
                    "deleted": padded[17].strip().lower() in ("1", "да", "true", "yes"),
                    "deadline_requested": padded[18].strip(),
                    "deadline_agreed": padded[19].strip(),
                    "deadline_status": padded[20].strip(),
                    "deadline_by": padded[21].strip(),
                }
            )
        return parsed

    def push_typo_orders_sheet(self, main_table: Dict[str, Any], cache_db: CacheDB) -> int:
        from app.typo_data import TYPO_STATUS_LABELS, parse_json_list

        if not main_table:
            return 0
        with self._lock:
            sh = self.open_spreadsheet(main_table["spreadsheet_id"])
            ws = self.ensure_typo_orders_sheet(sh)

            # Merge any newer remote orders BEFORE overwriting — if remote read fails, ABORT so we NEVER wipe a colleague's order!
            remote_vals = _retry_on_quota(lambda: ws.get("A2:V", value_render_option="FORMATTED_VALUE")) or []
            if remote_vals:
                remote_parsed = self._parse_typo_order_rows(remote_vals)
                if remote_parsed:
                    cache_db.merge_remote_typo_orders(remote_parsed)

            orders = cache_db.get_typo_orders(include_deleted=True, limit=0)
            rows_out: List[List[Any]] = [self.TYPO_ORDERS_HEADERS]
            for o in sorted(orders, key=lambda x: int(x.get("order_num") or 0)):
                files_clean = []
                for f in parse_json_list(o.get("files_json")):
                    fc = dict(f)
                    fc.pop("local_path", None)
                    files_clean.append(fc)

                st_code = str(o.get("status") or "new")
                rows_out.append(
                    [
                        str(o.get("order_uid") or ""),
                        str(int(o.get("order_num") or 0)),
                        str(o.get("client") or ""),
                        str(o.get("phone") or ""),
                        "Да" if o.get("urgent") else "",
                        TYPO_STATUS_LABELS.get(st_code, "Новый"),
                        str(o.get("items_json") or "[]"),
                        json.dumps(files_clean, ensure_ascii=False),
                        str(o.get("comment") or ""),
                        str(o.get("created_by_uid") or ""),
                        str(o.get("created_by_name") or ""),
                        str(o.get("created_by_avatar") or "cap_master"),
                        str(o.get("created_at") or ""),
                        str(o.get("updated_by_name") or ""),
                        str(o.get("updated_at") or ""),
                        str(float(o.get("updated_ts") or 0.0)),
                        str(o.get("history_json") or "[]"),
                        "1" if o.get("deleted") else "",
                        str(o.get("deadline_requested") or ""),
                        str(o.get("deadline_agreed") or ""),
                        str(o.get("deadline_status") or ""),
                        str(o.get("deadline_by") or ""),
                    ]
                )

            needed = max(len(rows_out) + 50, 200)
            if ws.row_count < needed:
                self._resize_worksheet_and_sync_props(ws, rows=needed, cols=len(self.TYPO_ORDERS_HEADERS))
            elif ws.col_count < len(self.TYPO_ORDERS_HEADERS):
                self._resize_worksheet_and_sync_props(ws, rows=ws.row_count, cols=len(self.TYPO_ORDERS_HEADERS))

            self._safe_overwrite_sheet_table(ws, "V", rows_out, value_input_option="RAW")
            return len(orders)

    def sync_typo_orders_sheet(self, main_table: Dict[str, Any], cache_db: CacheDB) -> int:
        from app.typo_data import normalize_typo_status

        if not main_table:
            return 0
        if cache_db.has_pending_typo_orders_sync():
            return len(cache_db.get_typo_orders(include_deleted=False))
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        try:
            ws = self._get_cached_worksheet(sh, self.TYPO_ORDERS_SHEET_NAME)
        except _get_gspread().WorksheetNotFound:
            return 0
        values = _retry_on_quota(lambda: ws.get("A2:V", value_render_option="FORMATTED_VALUE")) or []
        if not values:
            return 0
        parsed = self._parse_typo_order_rows(values)
        return cache_db.merge_remote_typo_orders(parsed)

    # ==================== PRINTERS / EQUIPMENT SHEETS SYNC ====================
    @staticmethod
    def _is_printer_header_or_title_row(row: List[str]) -> bool:
        joined = " ".join(str(c or "").strip().lower() for c in row[:9])
        if not joined:
            return True
        if ("клиент" in joined and ("принтер" in joined or "работ" in joined)) or "принтеры-учёт" in joined:
            return True
        if "записывать технику очень просто" in joined:
            return True
        return False

    def _get_printer_has_receipt(self, sh: Any, ws: Any, sheet_name: str) -> bool:
        sh_id = str(getattr(sh, "id", "") or "")
        if sh_id:
            with self._client_lock:
                if (sh_id, sheet_name) in self._prn_has_receipt_cache:
                    return self._prn_has_receipt_cache[(sh_id, sheet_name)]
        first_row = _retry_on_quota(lambda: ws.row_values(1)) or []
        has_r = self._sheet_has_receipt_col(first_row)
        if sh_id:
            with self._client_lock:
                self._prn_has_receipt_cache[(sh_id, sheet_name)] = has_r
        return has_r

    def ensure_printer_active_sheet(self, sh: Any, active_year: str = "2027") -> Any:
        try:
            ws = self._get_cached_worksheet(sh, active_year)
        except _get_gspread().WorksheetNotFound:
            ws, created = self._safe_add_worksheet(sh, active_year, rows=1000, cols=len(PRINTER_ACTIVE_HEADERS))
            self._ensure_header_if_empty(ws, "A1:J1", [PRINTER_ACTIVE_HEADERS], "USER_ENTERED", created_by_us=created)
            self._cache_worksheet(sh, active_year, ws, verified_header=True)
            sh_id = str(getattr(sh, "id", "") or "")
            if sh_id:
                with self._client_lock:
                    self._prn_has_receipt_cache[(sh_id, active_year)] = True
            return ws

        if self._is_header_verified(sh, active_year):
            return ws

        first_row = _retry_on_quota(lambda: ws.row_values(1)) or []
        sh_id = str(getattr(sh, "id", "") or "")
        if not first_row or all(not c.strip() for c in first_row):
            if ws.col_count < len(PRINTER_ACTIVE_HEADERS):
                _retry_on_quota(lambda: ws.resize(rows=ws.row_count, cols=len(PRINTER_ACTIVE_HEADERS)))
            _retry_on_quota(
                lambda: ws.update(
                    range_name="A1:J1",
                    values=[PRINTER_ACTIVE_HEADERS],
                    value_input_option="USER_ENTERED",
                )
            )
            has_b_receipt = True
        else:
            has_b_receipt = self._sheet_has_receipt_col(first_row)
            min_cols = 10 if has_b_receipt else 11
            if ws.col_count < min_cols:
                _retry_on_quota(lambda: ws.resize(rows=ws.row_count, cols=min_cols))
            # For legacy layout (A:J without B=Квитанция), store Receipt in Column K (index 10)
            if not has_b_receipt:
                try:
                    r1_k = str(first_row[10] or "").strip() if len(first_row) > 10 else ""
                    if not r1_k:
                        row2 = _retry_on_quota(lambda: ws.row_values(2)) or []
                        r2_k = str(row2[10] or "").strip() if len(row2) > 10 else ""
                        r2_j = str(row2[9] or "").strip().lower() if len(row2) > 9 else ""
                        if not r2_k:
                            if "коммен" in r2_j:
                                _retry_on_quota(lambda: ws.update_cell(2, 11, "Квитанция"))
                            elif len(first_row) >= 10 and "коммен" in str(first_row[9] or "").strip().lower():
                                _retry_on_quota(lambda: ws.update_cell(1, 11, "Квитанция"))
                except Exception:
                    pass
        if sh_id:
            with self._client_lock:
                self._prn_has_receipt_cache[(sh_id, active_year)] = has_b_receipt
        self._cache_worksheet(sh, active_year, ws, verified_header=True)
        return ws

    @staticmethod
    def _sheet_has_receipt_col(first_row: List[str]) -> bool:
        if len(first_row) >= 2 and "квитанц" in str(first_row[1] or "").strip().lower():
            return True
        return False

    def _inspect_printer_sheet_tail(
        self, ws: Any, has_receipt: bool, tail_limit: int = 30, hint_last_row: int = 0
    ) -> Tuple[int, str, List[Dict[str, Any]]]:
        """Reads tail of A:H (last ~100 rows via cache hint, falling back to A2:H) to locate last row, date, and dedup tail."""
        date_col_idx = 6 if has_receipt else 5

        def _parse_prn_slice(vals_slice: List[List[str]], start_r: int) -> Tuple[int, str, List[Dict[str, Any]]]:
            slash_ord = detect_slash_date_order(
                r[date_col_idx] for r in vals_slice if len(r) > date_col_idx and r[date_col_idx]
            )
            l_row = start_r - 1
            l_d = ""
            rec_list: List[Dict[str, Any]] = []
            for idx_r, r in enumerate(vals_slice, start=start_r):
                if any(str(c or "").strip() for c in r):
                    l_row = idx_r
                padded = list(r) + [""] * max(0, 8 - len(r))
                if has_receipt:
                    cl = padded[0].strip()
                    dev = padded[2].strip()
                    sn = _clean_num_str(padded[3])
                    wk = padded[5].strip()
                    d_raw = sanitize_date_str(padded[6], slash_order=slash_ord)
                    ms = padded[7].strip()
                else:
                    cl = padded[0].strip()
                    dev = padded[1].strip()
                    sn = _clean_num_str(padded[2])
                    wk = padded[4].strip()
                    d_raw = sanitize_date_str(padded[5], slash_order=slash_ord)
                    ms = padded[6].strip()
                if d_raw:
                    l_d = d_raw
                if not (cl or dev or sn or wk):
                    continue
                rec_list.append(
                    {
                        "row_num": idx_r,
                        "client": cl,
                        "device": dev,
                        "serial": sn,
                        "work": wk,
                        "master": ms,
                        "date_str": d_raw or l_d,
                    }
                )
                if len(rec_list) > tail_limit:
                    rec_list.pop(0)
            return l_row, l_d, rec_list

        max_grid = int(getattr(ws, "row_count", 0) or 0)
        if hint_last_row > 150 and (max_grid == 0 or hint_last_row - 100 <= max(2, max_grid - 1)):
            tail_start = max(2, hint_last_row - 100)
            try:
                tail_vals = _retry_on_quota(
                    lambda s_r=tail_start: ws.get(f"A{s_r}:H", value_render_option="FORMATTED_VALUE")
                ) or []
                if tail_vals:
                    lr, ld, rr = _parse_prn_slice(tail_vals, tail_start)
                    if lr >= tail_start and ld:
                        return lr, ld, rr
            except Exception:
                pass

        vals = _retry_on_quota(lambda: ws.get("A2:H", value_render_option="FORMATTED_VALUE")) or []
        return _parse_prn_slice(vals, 2)

    def _find_last_printer_row_and_date(self, ws: Any, date_col_idx: int) -> Tuple[int, str]:
        last_row, last_d, _recent = self._inspect_printer_sheet_tail(ws, has_receipt=(date_col_idx == 6), tail_limit=1)
        return last_row, last_d

    def _find_last_printer_date(self, ws: Any, date_col_idx: int) -> str:
        _last_row, last_d = self._find_last_printer_row_and_date(ws, date_col_idx)
        return last_d

    def sync_printer_active_sheet(
        self,
        table_cfg: Dict[str, Any],
        cache_db: CacheDB,
        active_year: str = "2027",
        full_color_scan: bool = False,
    ) -> int:
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = self.ensure_printer_active_sheet(sh, active_year)
        has_receipt = self._get_printer_has_receipt(sh, ws, active_year)
        values = _retry_on_quota(lambda: ws.get("A2:K", value_render_option="FORMATTED_VALUE")) or []
        if not values:
            p_sid_chk = str(table_cfg["spreadsheet_id"])
            existing_p = cache_db.count_printer_sheet_records(p_sid_chk, active_year)
            if existing_p >= 10:
                _LOG.warning(
                    "Защита от пустого ответа Google (принтеры «%s» / %s): получено 0 строк при %d в кэше — очистка кэша отменена",
                    table_cfg.get("name"),
                    active_year,
                    existing_p,
                )
                return existing_p
        green_rows: set = set()
        if values:
            p_sid = str(table_cfg["spreadsheet_id"])
            cached_greens = cache_db.get_billed_row_nums("printer_records", p_sid, active_year)
            try:
                if not full_color_scan and len(values) > 10000 and cache_db.count_printer_sheet_records(p_sid, active_year) > 0:
                    tail_start = max(2, len(values) + 1 - 10000)
                    tail_greens, ok_g = self._read_column_a_green_rows_checked(sh, active_year, tail_start, len(values) + 1)
                    green_rows = ({rn for rn in cached_greens if rn < tail_start} | tail_greens) if ok_g else (cached_greens | tail_greens)
                else:
                    all_greens, ok_g = self._read_column_a_green_rows_checked(sh, active_year, 2, len(values) + 1)
                    green_rows = all_greens if ok_g else (cached_greens | all_greens)
            except Exception as g_exc:
                _LOG.warning("Ошибка чтения цветов (принтеры «%s») — сохраняем кэш: %s", active_year, g_exc)
                green_rows = set(cached_greens)

        prn_date_samples = []
        for _r in values:
            if len(_r) > 6 and _r[6]:
                prn_date_samples.append(_r[6])
            if len(_r) > 5 and _r[5]:
                prn_date_samples.append(_r[5])
        prn_slash_ord = detect_slash_date_order(prn_date_samples)
        records: List[Dict[str, Any]] = []
        last_date = ""
        for idx, row in enumerate(values, start=2):
            padded = list(row) + [""] * max(0, 11 - len(row))
            if idx <= 5 and self._is_printer_header_or_title_row(padded):
                if self._sheet_has_receipt_col(padded):
                    has_receipt = True
                continue
            if has_receipt:
                client = padded[0].strip()
                receipt = _clean_num_str(padded[1])
                device = padded[2].strip()
                serial = _clean_num_str(padded[3])
                counter = _clean_num_str(padded[4])
                work = padded[5].strip()
                raw_date = sanitize_date_str(padded[6], slash_order=prn_slash_ord)
                master = padded[7].strip()
                work_time = ""
                cost = _clean_num_str(padded[8])
                comment = padded[9].strip()
            else:
                client = padded[0].strip()
                receipt = _clean_num_str(padded[10])
                device = padded[1].strip()
                serial = _clean_num_str(padded[2])
                counter = _clean_num_str(padded[3])
                work = padded[4].strip()
                raw_date = sanitize_date_str(padded[5], slash_order=prn_slash_ord)
                master = padded[6].strip()
                work_time = padded[7].strip()
                cost = _clean_num_str(padded[8])
                comment = padded[9].strip()

            if raw_date:
                last_date = raw_date
            if not (client or receipt or device or serial or work):
                continue
            records.append(
                {
                    "row_num": idx,
                    "client": client,
                    "receipt": receipt,
                    "device": device,
                    "serial": serial,
                    "counter": counter,
                    "work": work,
                    "date_str": raw_date or last_date,
                    "master": master,
                    "work_time": work_time,
                    "cost": cost,
                    "comment": comment,
                    "billed": idx in green_rows,
                }
            )

        file_id = table_cfg["spreadsheet_id"]
        hash_key = f"printer_sheet_hash:{file_id}:{active_year}"
        new_digest = _compute_records_digest(records)
        old_digest = cache_db.get_meta(hash_key, "")
        if old_digest and old_digest == new_digest and not cache_db.has_pending_ops_for_file(file_id):
            existing_rows = cache_db.count_printer_sheet_records(file_id, active_year)
            if existing_rows == len(records):
                return len(records)

        written = cache_db.replace_printer_sheet_records(
            file_id=file_id,
            file_name=table_cfg["name"],
            sheet_name=active_year,
            is_archive=False,
            records=records,
        )
        cache_db.set_meta(hash_key, new_digest)
        self.last_changed_file_ids.add(file_id)
        return written

    def sync_printer_archives(
        self,
        table_cfg: Dict[str, Any],
        cache_db: CacheDB,
        active_year: str = "2027",
        force: bool = False,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> Tuple[int, List[str]]:
        """
        Loads all non-active sheets of the Printers spreadsheet (e.g. historical 'Принтеры' 2009-2026)
        as strictly read-only archive rows in 25,000-row quota-safe chunks.
        """
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        total_loaded = 0
        summary_lines: List[str] = []
        chunk_size = 25000

        for ws in sh.worksheets():
            title = ws.title.strip()
            if title == active_year or title in SERVICE_SHEETS:
                continue
            # Skip empty scratch sheets like Лист3 / Лист4
            if not force and cache_db.is_archive_synced(table_cfg["spreadsheet_id"], title):
                msg = f"{table_cfg['name']} / {title}: уже в кэше (пропуск)"
                summary_lines.append(msg)
                if progress_cb:
                    progress_cb(msg)
                continue

            max_rows = max(ws.row_count, 1)
            all_records: List[Dict[str, Any]] = []
            last_arch_date = ""
            start_row = 1
            empty_chunks = 0

            while start_row <= max_rows:
                end_row = min(start_row + chunk_size - 1, max_rows)
                if progress_cb:
                    progress_cb(
                        f"Загрузка архива техники «{table_cfg['name']}» → лист «{title}» (строки {start_row:,}–{end_row:,})...".replace(
                            ",", " "
                        )
                    )
                rng = f"A{start_row}:J{end_row}"
                chunk = (
                    _retry_on_quota(
                        lambda r=rng: ws.get(r, value_render_option="FORMATTED_VALUE"),
                        progress_cb=progress_cb,
                    )
                    or []
                )
                if not chunk:
                    empty_chunks += 1
                    if empty_chunks >= 2:
                        break
                    start_row = end_row + 1
                    continue

                empty_chunks = 0
                for offset, row in enumerate(chunk):
                    row_num = start_row + offset
                    padded = list(row) + [""] * max(0, 10 - len(row))
                    if row_num <= 6 and self._is_printer_header_or_title_row(padded):
                        continue
                    client = padded[0].strip()
                    device = padded[1].strip()
                    serial = _clean_num_str(padded[2])
                    counter = _clean_num_str(padded[3])
                    work = padded[4].strip()
                    date_str = sanitize_date_str(padded[5])
                    master = padded[6].strip()
                    work_time = padded[7].strip()
                    cost = _clean_num_str(padded[8])
                    if not (client or device or serial or work):
                        continue
                    # Legacy mini-sheets (e.g. Лист1) sometimes had only 6 columns without S/n & Counter
                    if not date_str and padded[3].strip() and re.match(r"^\d{2,4}[-./]\d{1,2}[-./]\d{2,4}", padded[3].strip()):
                        date_str = sanitize_date_str(padded[3])
                        work = padded[2].strip()
                        cost = _clean_num_str(padded[4])
                        master = padded[5].strip()
                        serial = ""
                        counter = ""

                    if date_str:
                        last_arch_date = date_str
                    all_records.append(
                        {
                            "row_num": row_num,
                            "client": client,
                            "receipt": "",
                            "device": device,
                            "serial": serial,
                            "counter": counter,
                            "work": work,
                            "date_str": date_str or last_arch_date,
                            "master": master,
                            "work_time": work_time,
                            "cost": cost,
                            "comment": padded[9].strip(),
                        }
                    )

                if end_row >= max_rows:
                    break
                start_row = end_row + 1
                time.sleep(0.35)

            if not all_records:
                continue

            loaded = cache_db.replace_printer_sheet_records(
                file_id=table_cfg["spreadsheet_id"],
                file_name=table_cfg["name"],
                sheet_name=title,
                is_archive=True,
                records=all_records,
            )
            total_loaded += loaded
            line = f"{table_cfg['name']} / {title}: загружено {loaded:,} строк техники (только чтение)".replace(",", " ")
            summary_lines.append(line)
            if progress_cb:
                progress_cb(line)

        return total_loaded, summary_lines

    def append_printer_record(
        self,
        table_cfg: Dict[str, Any],
        record: Dict[str, Any],
        active_year: str = "2027",
        is_retry: bool = False,
        hint_last_row: int = 0,
    ) -> int:
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = self.ensure_printer_active_sheet(sh, active_year)
        has_receipt = self._get_printer_has_receipt(sh, ws, active_year)

        rec_client = str(record.get("client") or "").strip()
        rec_device = str(record.get("device") or "").strip()
        rec_serial = _clean_num_str(str(record.get("serial") or ""))
        rec_work = str(record.get("work") or "").strip()
        rec_master = str(record.get("master") or "").strip()
        rec_date = normalize_date_str(str(record.get("date_str") or ""))

        last_row, last_date, recent_rows = self._inspect_printer_sheet_tail(ws, has_receipt=has_receipt, tail_limit=30, hint_last_row=hint_last_row)
        if is_retry or rec_serial:
            want_cl = self._norm_client_cmp(rec_client)
            want_dev = rec_device.lower()
            want_sn = rec_serial.lower()
            want_wk = rec_work.lower()
            want_ms = rec_master.lower()
            for r_tail in reversed(recent_rows):
                if rec_date and r_tail["date_str"] != rec_date:
                    continue
                if self._norm_client_cmp(r_tail["client"]) != want_cl:
                    continue
                if r_tail["device"].lower() != want_dev:
                    continue
                if r_tail["serial"].lower() != want_sn:
                    continue
                if r_tail["work"].lower() != want_wk:
                    continue
                if want_ms and r_tail["master"].lower() != want_ms:
                    continue
                existing_rn = int(r_tail["row_num"])
                _LOG.warning(
                    "Защита от дубля (принтеры): запись «%s / %s S/n:%s» уже есть в строке %d — повторная запись пропущена (is_retry=%s)",
                    rec_client,
                    rec_device,
                    rec_serial or "—",
                    existing_rn,
                    is_retry,
                )
                return existing_rn

        sheet_date = "" if (last_date and rec_date and last_date == rec_date) else rec_date

        cost_val = str(record.get("cost") or "").strip()
        if cost_val.startswith("="):
            cost_val = "'" + cost_val

        comment_val = str(record.get("comment") or "").strip()
        receipt_val = str(record.get("receipt") or "").strip()
        anchor_row = max(last_row, 1)
        target_row = max(last_row + 1, 2)
        need_cols = 10 if has_receipt else 11
        if ws.row_count <= target_row + 5 or ws.col_count < need_cols:
            self._resize_worksheet_and_sync_props(
                ws,
                rows=max(ws.row_count, target_row + 200),
                cols=max(ws.col_count, need_cols),
            )
        if has_receipt:
            row_values = [
                str(record.get("client") or "").strip(),
                receipt_val,
                str(record.get("device") or "").strip(),
                str(record.get("serial") or "").strip(),
                str(record.get("counter") or "").strip(),
                str(record.get("work") or "").strip(),
                sheet_date,
                str(record.get("master") or "").strip(),
                cost_val,
                comment_val,
            ]
            end_col = "J"
        else:
            row_values = [
                str(record.get("client") or "").strip(),
                str(record.get("device") or "").strip(),
                str(record.get("serial") or "").strip(),
                str(record.get("counter") or "").strip(),
                str(record.get("work") or "").strip(),
                sheet_date,
                str(record.get("master") or "").strip(),
                str(record.get("work_time") or "").strip(),
                cost_val,
                comment_val,
                receipt_val,
            ]
            end_col = "K"

        # Atomic server-side append anchored strictly at the real tail `anchor_row`:
        # two PCs clicking "Добавить" in the same millisecond get serialized by Google into N+1 and N+2 (zero overwrite!),
        # while anchoring at `anchor_row` avoids landing after empty grid rows!
        actual_row = target_row
        resp = _retry_on_quota(
            lambda: ws.append_row(
                row_values,
                value_input_option="USER_ENTERED",
                insert_data_option="OVERWRITE",
                table_range=f"A{anchor_row}:{end_col}{anchor_row}",
            ),
            retry_on_reset=False,
            retry_on_5xx=False,
        )
        try:
            updated_range = (resp or {}).get("updates", {}).get("updatedRange", "")
            m = re.search(r"![A-Z]+(\d+)", updated_range)
            if m:
                actual_row = int(m.group(1))
        except Exception:
            actual_row = target_row

        if actual_row >= 2 and not record.get("billed"):
            try:
                self._reset_row_col_a_white(sh, ws, actual_row)
            except Exception as bg_exc:
                _LOG.warning("Не удалось сбросить цвет ячейки A%d (принтеры): %s", actual_row, bg_exc)
        return actual_row

    def _printer_row_matches_fingerprint(
        self,
        row_info: Dict[str, Any],
        expected: Dict[str, Any],
        catalog_rules: Optional[Dict[str, Any]] = None,
        is_exact_row: bool = False,
    ) -> bool:
        if not row_info or not isinstance(expected, dict):
            return False
        org_ren = (catalog_rules or {}).get("org_renames") or {}
        exp_dev = str(expected.get("device") or "").strip().lower()
        row_dev = str(row_info.get("device") or "").strip().lower()
        if exp_dev and row_dev and exp_dev != row_dev:
            return False

        exp_sn = _clean_num_str(expected.get("serial") or "").lower()
        row_sn = str(row_info.get("serial") or "").lower()
        if exp_sn != row_sn:
            return False

        exp_dt = normalize_date_str(str(expected.get("date_str") or ""))
        row_dt = str(row_info.get("eff_date") or "")
        if exp_dt and row_dt and exp_dt != row_dt:
            return False

        exp_cl_raw = str(expected.get("client") or "").strip()
        row_cl_raw = str(row_info.get("client") or "").strip()
        exp_cl_c = exp_cl_raw if is_individual_client(exp_cl_raw) else (_resolve_canonical_name(exp_cl_raw, org_ren) if org_ren else exp_cl_raw)
        row_cl_c = row_cl_raw if is_individual_client(row_cl_raw) else (_resolve_canonical_name(row_cl_raw, org_ren) if org_ren else row_cl_raw)
        exp_cl = self._norm_client_cmp(exp_cl_c)
        row_cl = self._norm_client_cmp(row_cl_c)
        if exp_cl and row_cl and exp_cl != row_cl:
            if not (exp_sn and is_exact_row):
                return False

        # When scanning shifted rows without S/n, also check work prefix to distinguish multiple repairs on same day
        if not exp_sn and not is_exact_row:
            exp_wk = str(expected.get("work") or "").strip().lower()
            row_wk = str(row_info.get("work") or "").strip().lower()
            if exp_wk and row_wk and row_wk != exp_wk and not row_wk.startswith(exp_wk) and not exp_wk.startswith(row_wk):
                return False
        return True

    def _inspect_printer_window_and_locate(
        self,
        ws: Any,
        has_receipt: bool,
        target_row: int,
        expected: Optional[Dict[str, Any]] = None,
        search_radius: int = 30,
        catalog_rules: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, Dict[int, Dict[str, Any]]]:
        rn_in = int(target_row or 0)
        if rn_in < 2:
            return 0, {}
        max_grid = int(getattr(ws, "row_count", 0) or 0)
        w_end = rn_in + max(search_radius, 5)
        if max_grid >= 2:
            w_end = min(w_end, max_grid)

        d_col = 6 if has_receipt else 5
        rows_map: Dict[int, Dict[str, Any]] = {}
        for up_span in (45, 250, 1500, rn_in):
            w_start = max(2, rn_in - up_span)
            raw_vals = _retry_on_quota(
                lambda s_r=w_start, e_r=w_end: ws.get(f"A{s_r}:K{e_r}", value_render_option="FORMATTED_VALUE")
            ) or []
            slash_ord = detect_slash_date_order(r[d_col] for r in raw_vals if len(r) > d_col and r[d_col])
            cur_date = ""
            rows_map = {}
            for offset, r in enumerate(raw_vals):
                r_idx = w_start + offset
                pad = list(r) + [""] * max(0, 11 - len(r))
                client = pad[0].strip()
                receipt = _clean_num_str(pad[1] if has_receipt else pad[10])
                device = pad[2].strip() if has_receipt else pad[1].strip()
                serial = _clean_num_str(pad[3] if has_receipt else pad[2])
                work = pad[5].strip() if has_receipt else pad[4].strip()
                raw_d = sanitize_date_str(pad[d_col], slash_order=slash_ord)
                if raw_d:
                    cur_date = raw_d
                rows_map[r_idx] = {
                    "row_num": r_idx,
                    "client": client,
                    "receipt": receipt,
                    "device": device,
                    "serial": serial,
                    "work": work,
                    "raw_date": raw_d,
                    "eff_date": raw_d or cur_date,
                    "is_empty": not bool(client or receipt or device or serial or work),
                }
            target_info = rows_map.get(rn_in)
            if (target_info and target_info["eff_date"]) or w_start <= 2:
                break

        if not isinstance(expected, dict) or not expected:
            return rn_in, rows_map

        cand_exact = rows_map.get(rn_in)
        if (
            cand_exact is not None
            and not cand_exact["is_empty"]
            and self._printer_row_matches_fingerprint(cand_exact, expected, catalog_rules=catalog_rules, is_exact_row=True)
        ):
            return rn_in, rows_map

        best_match, best_dist = 0, search_radius + 1
        for r_idx, r_info in rows_map.items():
            if r_info["is_empty"]:
                continue
            dist = abs(r_idx - rn_in)
            if dist > search_radius or dist >= best_dist:
                continue
            if self._printer_row_matches_fingerprint(r_info, expected, catalog_rules=catalog_rules, is_exact_row=False):
                best_dist = dist
                best_match = r_idx
        if best_match >= 2:
            _LOG.warning(
                "Сдвиг строки (принтеры) обнаружен по отпечатку: ожидалась %d -> найдена в %d (%s / %s S/n:%s)",
                rn_in,
                best_match,
                expected.get("client") or "—",
                expected.get("device") or "—",
                expected.get("serial") or "—",
            )
            return best_match, rows_map

        actual_at_rn = rows_map.get(rn_in) or {}
        _LOG.warning(
            "Защита от промаха (принтеры): строка %d не совпала с отпечатком в окне ±%d — операция пропущена | "
            "ожидалось: (%s / %s S/n:%s / %s) | в Google[%d]: (%s / %s S/n:%s / %s)",
            rn_in,
            search_radius,
            expected.get("client") or "—",
            expected.get("device") or "—",
            expected.get("serial") or "—",
            expected.get("date_str") or "—",
            rn_in,
            actual_at_rn.get("client") or "—",
            actual_at_rn.get("device") or "—",
            actual_at_rn.get("serial") or "—",
            actual_at_rn.get("eff_date") or "—",
        )
        return 0, rows_map

    def update_printer_record(
        self,
        table_cfg: Dict[str, Any],
        sheet_name: str,
        row_num: int,
        record: Dict[str, Any],
        expected: Optional[Dict[str, Any]] = None,
        catalog_rules: Optional[Dict[str, Any]] = None,
    ) -> int:
        if row_num < 2:
            return 0
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = self._get_cached_worksheet(sh, sheet_name)
        has_receipt = self._get_printer_has_receipt(sh, ws, sheet_name)

        eff_exp = expected if isinstance(expected, dict) else (record.get("expected") if isinstance(record.get("expected"), dict) else None)
        resolved_row, rows_map = self._inspect_printer_window_and_locate(
            ws, has_receipt, row_num, expected=eff_exp, catalog_rules=catalog_rules
        )
        if resolved_row < 2:
            return 0

        rec_date = normalize_date_str(str(record.get("date_str") or ""))
        prev_date = ""
        for r_idx in sorted(k for k in rows_map.keys() if k < resolved_row):
            if rows_map[r_idx]["raw_date"]:
                prev_date = rows_map[r_idx]["raw_date"]
        sheet_date = "" if (prev_date and rec_date and prev_date == rec_date) else rec_date

        cost_val = str(record.get("cost") or "").strip()
        if cost_val.startswith("="):
            cost_val = "'" + cost_val

        comment_val = str(record.get("comment") or "").strip()
        receipt_val = str(record.get("receipt") or "").strip()
        need_cols = 10 if has_receipt else 11
        if ws.col_count < need_cols:
            self._resize_worksheet_and_sync_props(ws, rows=ws.row_count, cols=need_cols)
        if has_receipt:
            row_values = [
                str(record.get("client") or "").strip(),
                receipt_val,
                str(record.get("device") or "").strip(),
                str(record.get("serial") or "").strip(),
                str(record.get("counter") or "").strip(),
                str(record.get("work") or "").strip(),
                sheet_date,
                str(record.get("master") or "").strip(),
                cost_val,
                comment_val,
            ]
            end_col = "J"
            date_col_l = "G"
        else:
            row_values = [
                str(record.get("client") or "").strip(),
                str(record.get("device") or "").strip(),
                str(record.get("serial") or "").strip(),
                str(record.get("counter") or "").strip(),
                str(record.get("work") or "").strip(),
                sheet_date,
                str(record.get("master") or "").strip(),
                str(record.get("work_time") or "").strip(),
                cost_val,
                comment_val,
                receipt_val,
            ]
            end_col = "K"
            date_col_l = "F"

        batch_updates: List[Dict[str, Any]] = [
            {"range": f"A{resolved_row}:{end_col}{resolved_row}", "values": [row_values]}
        ]
        old_info = rows_map.get(resolved_row) or {}
        below_info = rows_map.get(resolved_row + 1)
        if below_info and not below_info["is_empty"] and not below_info["raw_date"]:
            old_eff_date = str(old_info.get("eff_date") or "")
            if old_eff_date and rec_date and old_eff_date != rec_date:
                batch_updates.append({"range": f"{date_col_l}{resolved_row + 1}", "values": [[old_eff_date]]})

        if len(batch_updates) == 1:
            _retry_on_quota(
                lambda: ws.update(
                    range_name=f"A{resolved_row}:{end_col}{resolved_row}",
                    values=[row_values],
                    value_input_option="USER_ENTERED",
                )
            )
        else:
            _retry_on_quota(lambda: ws.batch_update(batch_updates, value_input_option="USER_ENTERED"))
        return resolved_row

    def delete_printer_record(
        self,
        table_cfg: Dict[str, Any],
        sheet_name: str,
        row_num: int,
        expected: Optional[Dict[str, Any]] = None,
        catalog_rules: Optional[Dict[str, Any]] = None,
    ) -> bool:
        if row_num < 2:
            return False
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = sh.worksheet(sheet_name)
        has_receipt = self._get_printer_has_receipt(sh, ws, sheet_name)

        resolved_row, rows_map = self._inspect_printer_window_and_locate(
            ws, has_receipt, row_num, expected=expected, catalog_rules=catalog_rules
        )
        if resolved_row < 2:
            return False

        # Preserve inherited date on row below if the deleted row held the day's only date cell
        del_info = rows_map.get(resolved_row) or {}
        below_info = rows_map.get(resolved_row + 1)
        if below_info and not below_info["is_empty"] and not below_info["raw_date"] and del_info.get("raw_date"):
            date_col_l = "G" if has_receipt else "F"
            try:
                _retry_on_quota(
                    lambda: ws.update(
                        range_name=f"{date_col_l}{resolved_row + 1}",
                        values=[[del_info["raw_date"]]],
                        value_input_option="USER_ENTERED",
                    )
                )
            except Exception as d_exc:
                _LOG.warning("Не удалось сохранить дату строки ниже при удалении (принтеры): %s", d_exc)

        _retry_on_quota(lambda: ws.delete_rows(resolved_row))
        return True

    # ==================== COMPUTERS / ELECTRONICS SHEETS SYNC ====================
    @staticmethod
    def _is_computer_header_row(row: List[str]) -> bool:
        joined = " ".join(str(c or "").strip().lower() for c in row[:10])
        if not joined:
            return True
        return ("клиент" in joined) and ("устройств" in joined or "вып." in joined or "тип" in joined)

    @staticmethod
    def _parse_money_cell(raw: Any) -> int:
        s = str(raw or "").strip()
        if not s:
            return 0
        tot = 0
        for part in s.replace(",", ".").split("+"):
            m = re.search(r"\d+(?:\.\d+)?", part)
            if m:
                try:
                    tot += int(round(float(m.group(0))))
                except ValueError:
                    pass
        return max(0, tot)

    def ensure_computer_active_sheet(self, sh: Any, active_sheet: str = "Компьютеры") -> Any:
        try:
            ws = self._get_cached_worksheet(sh, active_sheet)
        except _get_gspread().WorksheetNotFound:
            ws, created = self._safe_add_worksheet(sh, active_sheet, rows=1000, cols=len(COMPUTER_ACTIVE_HEADERS))
            self._ensure_header_if_empty(ws, "A1:M1", [COMPUTER_ACTIVE_HEADERS], "USER_ENTERED", created_by_us=created)
            self._cache_worksheet(sh, active_sheet, ws, verified_header=True)
            return ws

        if self._is_header_verified(sh, active_sheet):
            return ws

        first_row = _retry_on_quota(lambda: ws.row_values(1)) or []
        if not first_row or all(not c.strip() for c in first_row):
            if ws.col_count < len(COMPUTER_ACTIVE_HEADERS):
                _retry_on_quota(lambda: ws.resize(rows=ws.row_count, cols=len(COMPUTER_ACTIVE_HEADERS)))
            _retry_on_quota(
                lambda: ws.update(
                    range_name="A1:M1",
                    values=[COMPUTER_ACTIVE_HEADERS],
                    value_input_option="USER_ENTERED",
                )
            )
        elif ws.col_count < len(COMPUTER_ACTIVE_HEADERS):
            _retry_on_quota(lambda: ws.resize(rows=ws.row_count, cols=len(COMPUTER_ACTIVE_HEADERS)))
        self._cache_worksheet(sh, active_sheet, ws, verified_header=True)
        return ws

    def _parse_computer_rows(
        self, values: List[List[str]], start_row: int = 2, green_rows: Optional[set] = None
    ) -> List[Dict[str, Any]]:
        gset = green_rows or set()
        comp_slash_ord = detect_slash_date_order(r[6] for r in values if len(r) > 6 and r[6])
        records: List[Dict[str, Any]] = []
        last_date = ""
        for offset, row in enumerate(values):
            r_num = start_row + offset
            padded = list(row) + [""] * max(0, 13 - len(row))
            if r_num <= 4 and self._is_computer_header_row(padded):
                continue
            client = padded[0].strip()
            receipt = _clean_num_str(padded[1])
            dev_type = padded[2].strip()
            device = padded[3].strip()
            serial = _clean_num_str(padded[4])
            work = padded[5].strip()
            raw_date = sanitize_date_str(padded[6], slash_order=comp_slash_ord)
            master = padded[7].strip()
            ext_master = padded[8].strip()
            ext_payout = self._parse_money_cell(padded[9])
            cost_raw = _clean_num_str(padded[10])
            total_rub = self._parse_money_cell(cost_raw)
            our_rev_cell = self._parse_money_cell(padded[11])
            our_rev = our_rev_cell if our_rev_cell > 0 else (max(0, total_rub - ext_payout) if total_rub > 0 else 0)
            comment = padded[12].strip()

            if raw_date:
                last_date = raw_date
            if not (client or receipt or device or serial or work):
                continue
            records.append(
                {
                    "row_num": r_num,
                    "client": client,
                    "receipt": receipt,
                    "dev_type": dev_type,
                    "device": device,
                    "serial": serial,
                    "work": work,
                    "date_str": raw_date or last_date,
                    "master": master,
                    "ext_master": ext_master,
                    "ext_payout": ext_payout,
                    "cost": cost_raw,
                    "total_rub": total_rub,
                    "our_revenue": our_rev,
                    "comment": comment,
                    "billed": r_num in gset,
                }
            )
        return records

    def sync_computer_active_sheet(
        self,
        table_cfg: Dict[str, Any],
        cache_db: CacheDB,
        active_sheet: str = "Компьютеры",
        full_color_scan: bool = False,
    ) -> int:
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = self.ensure_computer_active_sheet(sh, active_sheet)
        values = _retry_on_quota(lambda: ws.get("A2:M", value_render_option="FORMATTED_VALUE")) or []
        if not values:
            c_sid_chk = str(table_cfg["spreadsheet_id"])
            existing_c = cache_db.count_computer_sheet_records(c_sid_chk, active_sheet)
            if existing_c >= 10:
                _LOG.warning(
                    "Защита от пустого ответа Google (компьютеры «%s» / %s): получено 0 строк при %d в кэше — очистка кэша отменена",
                    table_cfg.get("name"),
                    active_sheet,
                    existing_c,
                )
                return existing_c
        green_rows: set = set()
        if values:
            c_sid = str(table_cfg["spreadsheet_id"])
            cached_greens = cache_db.get_billed_row_nums("computer_records", c_sid, active_sheet)
            try:
                if not full_color_scan and len(values) > 10000 and cache_db.count_computer_sheet_records(c_sid, active_sheet) > 0:
                    tail_start = max(2, len(values) + 1 - 10000)
                    tail_greens, ok_g = self._read_column_a_green_rows_checked(sh, active_sheet, tail_start, len(values) + 1)
                    green_rows = ({rn for rn in cached_greens if rn < tail_start} | tail_greens) if ok_g else (cached_greens | tail_greens)
                else:
                    all_greens, ok_g = self._read_column_a_green_rows_checked(sh, active_sheet, 2, len(values) + 1)
                    green_rows = all_greens if ok_g else (cached_greens | all_greens)
            except Exception as g_exc:
                _LOG.warning("Ошибка чтения цветов (компьютеры «%s») — сохраняем кэш: %s", active_sheet, g_exc)
                green_rows = set(cached_greens)

        records = self._parse_computer_rows(values, start_row=2, green_rows=green_rows)
        file_id = table_cfg["spreadsheet_id"]
        hash_key = f"computer_sheet_hash:{file_id}:{active_sheet}"
        new_digest = _compute_records_digest(records)
        old_digest = cache_db.get_meta(hash_key, "")
        if old_digest and old_digest == new_digest and not cache_db.has_pending_ops_for_file(file_id):
            existing_rows = cache_db.count_computer_sheet_records(file_id, active_sheet)
            if existing_rows == len(records):
                return len(records)

        written = cache_db.replace_computer_sheet_records(
            file_id=file_id,
            file_name=table_cfg["name"],
            sheet_name=active_sheet,
            is_archive=False,
            records=records,
        )
        cache_db.set_meta(hash_key, new_digest)
        self.last_changed_file_ids.add(file_id)
        return written

    def sync_computer_archives(
        self,
        table_cfg: Dict[str, Any],
        cache_db: CacheDB,
        active_sheet: str = "Компьютеры",
        force: bool = False,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> Tuple[int, List[str]]:
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        total_loaded = 0
        summary_lines: List[str] = []
        chunk_size = 25000

        for ws in sh.worksheets():
            title = ws.title.strip()
            if title == active_sheet or title in SERVICE_SHEETS:
                continue
            if not force and cache_db.is_archive_synced(table_cfg["spreadsheet_id"], title):
                msg = f"{table_cfg['name']} / {title}: уже в кэше (пропуск)"
                summary_lines.append(msg)
                if progress_cb:
                    progress_cb(msg)
                continue

            max_rows = max(ws.row_count, 1)
            all_records: List[Dict[str, Any]] = []
            start_row = 1
            empty_chunks = 0
            while start_row <= max_rows:
                end_row = min(start_row + chunk_size - 1, max_rows)
                if progress_cb:
                    progress_cb(
                        f"Загрузка архива «{table_cfg['name']}» → лист «{title}» (строки {start_row:,}–{end_row:,})...".replace(",", " ")
                    )
                rng = f"A{start_row}:M{end_row}"
                chunk = (
                    _retry_on_quota(
                        lambda r=rng: ws.get(r, value_render_option="FORMATTED_VALUE"),
                        progress_cb=progress_cb,
                    )
                    or []
                )
                if not chunk:
                    empty_chunks += 1
                    if empty_chunks >= 2:
                        break
                    start_row = end_row + 1
                    continue
                empty_chunks = 0
                actual_end = start_row + len(chunk) - 1
                g_rows = self._read_column_a_green_rows_range(sh, title, start_row, actual_end, progress_cb=progress_cb)
                all_records.extend(self._parse_computer_rows(chunk, start_row=start_row, green_rows=g_rows))
                if end_row >= max_rows:
                    break
                start_row = end_row + 1
                time.sleep(0.35)

            if not all_records:
                continue
            loaded = cache_db.replace_computer_sheet_records(
                file_id=table_cfg["spreadsheet_id"],
                file_name=table_cfg["name"],
                sheet_name=title,
                is_archive=True,
                records=all_records,
            )
            total_loaded += loaded
            line = f"{table_cfg['name']} / {title}: загружено {loaded:,} строк ПК (только чтение)".replace(",", " ")
            summary_lines.append(line)
            if progress_cb:
                progress_cb(line)

        return total_loaded, summary_lines

    def _build_computer_row_values(self, record: Dict[str, Any]) -> List[Any]:
        cost_str = str(record.get("cost") or "").strip()
        if cost_str.startswith("="):
            cost_str = "'" + cost_str
        ext_master = str(record.get("ext_master") or "").strip()
        ext_payout = max(0, int(record.get("ext_payout") or 0)) if ext_master else 0
        total_rub = int(record.get("total_rub") or 0) or self._parse_money_cell(cost_str)
        our_rev = max(0, total_rub - ext_payout) if total_rub > 0 else 0
        return [
            str(record.get("client") or "").strip(),
            str(record.get("receipt") or "").strip(),
            str(record.get("dev_type") or "").strip(),
            str(record.get("device") or "").strip(),
            str(record.get("serial") or "").strip(),
            str(record.get("work") or "").strip(),
            normalize_date_str(str(record.get("date_str") or "")),
            str(record.get("master") or "").strip(),
            ext_master,
            ext_payout if ext_payout > 0 else "",
            cost_str if cost_str else (total_rub if total_rub > 0 else ""),
            our_rev if total_rub > 0 else "",
            str(record.get("comment") or "").strip(),
        ]

    def append_computer_record(
        self,
        table_cfg: Dict[str, Any],
        record: Dict[str, Any],
        active_sheet: str = "Компьютеры",
        is_retry: bool = False,
        hint_last_row: int = 0,
    ) -> int:
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = self.ensure_computer_active_sheet(sh, active_sheet)
        rec_serial = _clean_num_str(str(record.get("serial") or ""))
        if is_retry or rec_serial:
            base_start = 2
            vals = []
            max_grid = int(getattr(ws, "row_count", 0) or 0)
            if hint_last_row > 150 and (max_grid == 0 or hint_last_row - 100 <= max(2, max_grid - 1)):
                t_start = max(2, hint_last_row - 100)
                try:
                    vals = _retry_on_quota(
                        lambda s_r=t_start: ws.get(f"A{s_r}:H", value_render_option="FORMATTED_VALUE")
                    ) or []
                    if vals:
                        base_start = t_start
                except Exception:
                    vals = []
            if not vals:
                vals = _retry_on_quota(lambda: ws.get("A2:H", value_render_option="FORMATTED_VALUE")) or []
                base_start = 2
            slash_ord = detect_slash_date_order(r[6] for r in vals if len(r) > 6 and r[6])
            want_cl = self._norm_client_cmp(str(record.get("client") or ""))
            want_dev = str(record.get("device") or "").strip().lower()
            want_sn = rec_serial.lower()
            want_wk = str(record.get("work") or "").strip().lower()
            want_dt = normalize_date_str(str(record.get("date_str") or ""))
            want_ms = str(record.get("master") or "").strip().lower()
            start_i = max(0, len(vals) - 30)
            for offset in range(len(vals) - 1, start_i - 1, -1):
                row = vals[offset]
                padded = list(row) + [""] * max(0, 8 - len(row))
                r_dt = sanitize_date_str(padded[6], slash_order=slash_ord)
                if want_dt and r_dt != want_dt:
                    continue
                if self._norm_client_cmp(padded[0]) != want_cl:
                    continue
                if padded[3].strip().lower() != want_dev:
                    continue
                if _clean_num_str(padded[4]).lower() != want_sn:
                    continue
                if padded[5].strip().lower() != want_wk:
                    continue
                if want_ms and padded[7].strip().lower() != want_ms:
                    continue
                existing_rn = offset + base_start
                _LOG.warning(
                    "Защита от дубля (компьютеры): запись «%s / %s S/n:%s» уже есть в строке %d — повторная запись пропущена (is_retry=%s)",
                    record.get("client") or "",
                    record.get("device") or "",
                    rec_serial or "—",
                    existing_rn,
                    is_retry,
                )
                return existing_rn

        # Find true last non-empty row so append anchors strictly at tail (never after blank resize rows!)
        last_comp_row = 1
        max_grid_c = int(getattr(ws, "row_count", 0) or 0)
        if hint_last_row > 150 and (max_grid_c == 0 or hint_last_row - 80 <= max(2, max_grid_c - 1)):
            c_start = max(2, hint_last_row - 80)
            tail_c = _retry_on_quota(lambda s_r=c_start: ws.get(f"A{s_r}:H", value_render_option="FORMATTED_VALUE")) or []
            for off_c in range(len(tail_c) - 1, -1, -1):
                if any(str(x or "").strip() for x in tail_c[off_c]):
                    last_comp_row = c_start + off_c
                    break
        if last_comp_row <= 1:
            all_c = _retry_on_quota(lambda: ws.get("A2:H", value_render_option="FORMATTED_VALUE")) or []
            for off_c in range(len(all_c) - 1, -1, -1):
                if any(str(x or "").strip() for x in all_c[off_c]):
                    last_comp_row = 2 + off_c
                    break

        anchor_row = max(last_comp_row, 1)
        target_row = max(last_comp_row + 1, 2)
        row_values = self._build_computer_row_values(record)
        if ws.row_count <= target_row + 5 or ws.col_count < len(COMPUTER_ACTIVE_HEADERS):
            self._resize_worksheet_and_sync_props(
                ws,
                rows=max(ws.row_count, target_row + 250),
                cols=max(ws.col_count, len(COMPUTER_ACTIVE_HEADERS)),
            )
        resp = _retry_on_quota(
            lambda: ws.append_row(
                row_values,
                value_input_option="USER_ENTERED",
                insert_data_option="OVERWRITE",
                table_range=f"A{anchor_row}:M{anchor_row}",
            ),
            retry_on_reset=False,
            retry_on_5xx=False,
        )
        row_num = target_row
        try:
            updated_range = (resp or {}).get("updates", {}).get("updatedRange", "")
            m = re.search(r"![A-Z]+(\d+)", updated_range)
            if m:
                row_num = int(m.group(1))
        except Exception:
            row_num = target_row
        if row_num >= 2 and not record.get("billed"):
            try:
                self._reset_row_col_a_white(sh, ws, row_num)
            except Exception as bg_exc:
                _LOG.warning("Не удалось сбросить цвет ячейки A%d (компьютеры): %s", row_num, bg_exc)
        return row_num

    def _computer_row_matches_fingerprint(
        self,
        row_info: Dict[str, Any],
        expected: Dict[str, Any],
        catalog_rules: Optional[Dict[str, Any]] = None,
        is_exact_row: bool = False,
    ) -> bool:
        if not row_info or not isinstance(expected, dict):
            return False
        org_ren = (catalog_rules or {}).get("org_renames") or {}
        exp_dev = str(expected.get("device") or "").strip().lower()
        row_dev = str(row_info.get("device") or "").strip().lower()
        if exp_dev and row_dev and exp_dev != row_dev:
            return False

        exp_sn = _clean_num_str(expected.get("serial") or "").lower()
        row_sn = str(row_info.get("serial") or "").lower()
        if exp_sn != row_sn:
            return False

        exp_dt = normalize_date_str(str(expected.get("date_str") or ""))
        row_dt = str(row_info.get("eff_date") or "")
        if exp_dt and row_dt and exp_dt != row_dt:
            return False

        exp_cl_raw = str(expected.get("client") or "").strip()
        row_cl_raw = str(row_info.get("client") or "").strip()
        exp_cl_c = exp_cl_raw if is_individual_client(exp_cl_raw) else (_resolve_canonical_name(exp_cl_raw, org_ren) if org_ren else exp_cl_raw)
        row_cl_c = row_cl_raw if is_individual_client(row_cl_raw) else (_resolve_canonical_name(row_cl_raw, org_ren) if org_ren else row_cl_raw)
        exp_cl = self._norm_client_cmp(exp_cl_c)
        row_cl = self._norm_client_cmp(row_cl_c)
        if exp_cl and row_cl and exp_cl != row_cl:
            if not (exp_sn and is_exact_row):
                return False

        if not exp_sn and not is_exact_row:
            exp_wk = str(expected.get("work") or "").strip().lower()
            row_wk = str(row_info.get("work") or "").strip().lower()
            if exp_wk and row_wk and row_wk != exp_wk and not row_wk.startswith(exp_wk) and not exp_wk.startswith(row_wk):
                return False
        return True

    def _inspect_computer_window_and_locate(
        self,
        ws: Any,
        target_row: int,
        expected: Optional[Dict[str, Any]] = None,
        search_radius: int = 30,
        catalog_rules: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, Dict[int, Dict[str, Any]]]:
        rn_in = int(target_row or 0)
        if rn_in < 2:
            return 0, {}
        max_grid = int(getattr(ws, "row_count", 0) or 0)
        w_end = rn_in + max(search_radius, 5)
        if max_grid >= 2:
            w_end = min(w_end, max_grid)

        rows_map: Dict[int, Dict[str, Any]] = {}
        for up_span in (45, 250, rn_in):
            w_start = max(2, rn_in - up_span)
            raw_vals = _retry_on_quota(
                lambda s_r=w_start, e_r=w_end: ws.get(f"A{s_r}:H{e_r}", value_render_option="FORMATTED_VALUE")
            ) or []
            slash_ord = detect_slash_date_order(r[6] for r in raw_vals if len(r) > 6 and r[6])
            cur_date = ""
            rows_map = {}
            for offset, r in enumerate(raw_vals):
                r_idx = w_start + offset
                pad = list(r) + [""] * max(0, 8 - len(r))
                client = pad[0].strip()
                receipt = _clean_num_str(pad[1])
                device = pad[3].strip()
                serial = _clean_num_str(pad[4])
                work = pad[5].strip()
                raw_d = sanitize_date_str(pad[6], slash_order=slash_ord)
                if raw_d:
                    cur_date = raw_d
                rows_map[r_idx] = {
                    "row_num": r_idx,
                    "client": client,
                    "receipt": receipt,
                    "device": device,
                    "serial": serial,
                    "work": work,
                    "raw_date": raw_d,
                    "eff_date": raw_d or cur_date,
                    "is_empty": not bool(client or receipt or device or serial or work),
                }
            target_info = rows_map.get(rn_in)
            if (target_info and target_info["eff_date"]) or w_start <= 2:
                break

        if not isinstance(expected, dict) or not expected:
            return rn_in, rows_map

        cand_exact = rows_map.get(rn_in)
        if (
            cand_exact is not None
            and not cand_exact["is_empty"]
            and self._computer_row_matches_fingerprint(cand_exact, expected, catalog_rules=catalog_rules, is_exact_row=True)
        ):
            return rn_in, rows_map

        best_match, best_dist = 0, search_radius + 1
        for r_idx, r_info in rows_map.items():
            if r_info["is_empty"]:
                continue
            dist = abs(r_idx - rn_in)
            if dist > search_radius or dist >= best_dist:
                continue
            if self._computer_row_matches_fingerprint(r_info, expected, catalog_rules=catalog_rules, is_exact_row=False):
                best_dist = dist
                best_match = r_idx
        if best_match >= 2:
            _LOG.warning(
                "Сдвиг строки (компьютеры) обнаружен по отпечатку: ожидалась %d -> найдена в %d (%s / %s S/n:%s)",
                rn_in,
                best_match,
                expected.get("client") or "—",
                expected.get("device") or "—",
                expected.get("serial") or "—",
            )
            return best_match, rows_map

        actual_at_rn = rows_map.get(rn_in) or {}
        _LOG.warning(
            "Защита от промаха (компьютеры): строка %d не совпала с отпечатком в окне ±%d — операция пропущена | "
            "ожидалось: (%s / %s S/n:%s / %s) | в Google[%d]: (%s / %s S/n:%s / %s)",
            rn_in,
            search_radius,
            expected.get("client") or "—",
            expected.get("device") or "—",
            expected.get("serial") or "—",
            expected.get("date_str") or "—",
            rn_in,
            actual_at_rn.get("client") or "—",
            actual_at_rn.get("device") or "—",
            actual_at_rn.get("serial") or "—",
            actual_at_rn.get("eff_date") or "—",
        )
        return 0, rows_map

    def _resolve_computer_billed_rows(
        self,
        table_cfg: Dict[str, Any],
        sheet_name: str,
        row_nums: List[int],
        row_fingerprints: Optional[Dict[str, Any]] = None,
        catalog_rules: Optional[Dict[str, Any]] = None,
        search_radius: int = 30,
    ) -> Tuple[List[int], bool]:
        valid = sorted({int(r) for r in (row_nums or []) if 2 <= int(r) < 1_000_000})
        if not valid or not isinstance(row_fingerprints, dict) or not row_fingerprints:
            return valid, False
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = self._get_cached_worksheet(sh, sheet_name)
        resolved: List[int] = []
        any_shifted = False
        for rn in valid:
            exp = row_fingerprints.get(str(rn))
            if not isinstance(exp, dict) or not exp:
                resolved.append(rn)
                continue
            res_rn, _rmap = self._inspect_computer_window_and_locate(
                ws, rn, expected=exp, search_radius=search_radius, catalog_rules=catalog_rules
            )
            if res_rn >= 2:
                if res_rn != rn:
                    any_shifted = True
                resolved.append(res_rn)
            else:
                any_shifted = True
        return sorted(set(resolved)), any_shifted

    def update_computer_record(
        self,
        table_cfg: Dict[str, Any],
        sheet_name: str,
        row_num: int,
        record: Dict[str, Any],
        expected: Optional[Dict[str, Any]] = None,
        catalog_rules: Optional[Dict[str, Any]] = None,
    ) -> int:
        if row_num < 2:
            return 0
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = sh.worksheet(sheet_name)
        eff_exp = expected if isinstance(expected, dict) else (record.get("expected") if isinstance(record.get("expected"), dict) else None)
        resolved_row, _rows_map = self._inspect_computer_window_and_locate(
            ws, row_num, expected=eff_exp, catalog_rules=catalog_rules
        )
        if resolved_row < 2:
            return 0
        if ws.col_count < len(COMPUTER_ACTIVE_HEADERS):
            self._resize_worksheet_and_sync_props(ws, rows=ws.row_count, cols=len(COMPUTER_ACTIVE_HEADERS))
        row_values = self._build_computer_row_values(record)
        _retry_on_quota(
            lambda: ws.update(
                range_name=f"A{resolved_row}:M{resolved_row}",
                values=[row_values],
                value_input_option="USER_ENTERED",
            )
        )
        return resolved_row

    def delete_computer_record(
        self,
        table_cfg: Dict[str, Any],
        sheet_name: str,
        row_num: int,
        expected: Optional[Dict[str, Any]] = None,
        catalog_rules: Optional[Dict[str, Any]] = None,
    ) -> bool:
        if row_num < 2:
            return False
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = sh.worksheet(sheet_name)
        resolved_row, _rows_map = self._inspect_computer_window_and_locate(
            ws, row_num, expected=expected, catalog_rules=catalog_rules
        )
        if resolved_row < 2:
            return False
        _retry_on_quota(lambda: ws.delete_rows(resolved_row))
        return True

    def flush_pending_ops(self, cache_db: CacheDB) -> Tuple[int, int, str]:
        with self._lock:
            return self._flush_pending_ops_locked(cache_db)

    def _flush_pending_ops_locked(self, cache_db: CacheDB) -> Tuple[int, int, str]:
        self.last_flushed_file_ids = set()
        ops = cache_db.get_pending_ops()
        if not ops:
            return 0, 0, ""

        tables_by_id = {t["spreadsheet_id"]: t for t in self.config.get_tables()}
        sys_tbl = self.config.get_system_table()
        if sys_tbl:
            tables_by_id.setdefault(sys_tbl["spreadsheet_id"], sys_tbl)
        prn_tbl = self.config.get_printers_table()
        if prn_tbl:
            tables_by_id.setdefault(prn_tbl["spreadsheet_id"], prn_tbl)
        comp_tbl = self.config.get_computers_table()
        if comp_tbl:
            tables_by_id.setdefault(comp_tbl["spreadsheet_id"], comp_tbl)
        flushed = 0
        deleted_sheets = set()
        deleted_printer_sheets = set()
        deleted_computer_sheets = set()

        for op in ops:
            tbl = tables_by_id.get(op["file_id"])
            if not tbl:
                cache_db.delete_pending_op(op["id"])
                continue

            op_type = op["op_type"]
            payload = op.get("payload") or {}
            sheet_name = op.get("sheet_name") or str(self.config.get("active_year", "2027"))
            local_id = int(op.get("local_record_id") or 0)

            t_op0 = time.monotonic()
            try:
                is_retry_op = int(op.get("attempts") or 0) > 0
                if op_type == "add_record":
                    hint_r = cache_db.get_max_row_num("records", tbl["spreadsheet_id"], sheet_name)
                    synced_rns = cache_db.get_synced_matching_row_nums(
                        tbl["spreadsheet_id"],
                        sheet_name,
                        str(payload.get("date_str") or ""),
                        str(payload.get("org") or ""),
                        str(payload.get("cartridge") or ""),
                        str(payload.get("number") or ""),
                        str(payload.get("master") or ""),
                    )
                    cache_db.mark_add_in_flight(local_id)
                    try:
                        row_num = self.append_work_record(
                            tbl,
                            payload,
                            active_year=sheet_name,
                            is_retry=is_retry_op,
                            hint_last_row=hint_r,
                            synced_row_nums=synced_rns,
                        )
                    finally:
                        cache_db.clear_add_in_flight(local_id)
                    if local_id > 0:
                        cache_db.mark_record_synced(
                            local_id, row_num, file_id=tbl["spreadsheet_id"], sheet_name=sheet_name
                        )
                        cache_db.update_audit_row_num(local_id, row_num)
                elif op_type == "insert_record_at":
                    target_ins_row = int(payload.get("insert_row_num") or payload.get("row_num") or 0)
                    if 2 <= target_ins_row < 1_000_000:
                        row_num = self.insert_work_record_at(tbl, sheet_name, target_ins_row, payload)
                    else:
                        # Anchor was an unsynced offline row (>= 1_000_000): safely append at true bottom!
                        hint_ins = cache_db.get_max_row_num("records", tbl["spreadsheet_id"], sheet_name)
                        row_num = self.append_work_record(
                            tbl, payload, active_year=sheet_name, is_retry=is_retry_op, hint_last_row=hint_ins
                        )
                    if local_id > 0 and 2 <= row_num < 1_000_000:
                        cache_db.mark_record_synced(
                            local_id, row_num, file_id=tbl["spreadsheet_id"], sheet_name=sheet_name
                        )
                        cache_db.update_audit_row_num(local_id, row_num)
                    deleted_sheets.add((tbl["spreadsheet_id"], sheet_name))
                elif op_type == "edit_record":
                    rec = cache_db.resolve_record(
                        record_id=local_id,
                        file_id=tbl["spreadsheet_id"],
                        sheet_name=sheet_name,
                        row_num=int(payload.get("row_num") or 0),
                    )
                    target_row = int((rec or {}).get("row_num") or payload.get("row_num") or 0)
                    actual_id = int((rec or {}).get("id") or local_id or 0)
                    if 2 <= target_row < 1_000_000:
                        resolved_rn = self.update_work_record(
                            tbl,
                            sheet_name,
                            target_row,
                            payload,
                            expected=payload.get("expected"),
                            catalog_rules=cache_db.get_catalog_rules(),
                        )
                        if resolved_rn >= 2:
                            cache_db.mark_record_synced(
                                actual_id, resolved_rn, file_id=tbl["spreadsheet_id"], sheet_name=sheet_name
                            )
                        else:
                            # Fingerprint did not match — clear stuck pending=1 & force clean resync from Google!
                            cache_db.clear_record_pending(
                                local_id=actual_id,
                                file_id=tbl["spreadsheet_id"],
                                sheet_name=sheet_name,
                                row_num=target_row,
                            )
                            deleted_sheets.add((tbl["spreadsheet_id"], sheet_name))
                    else:
                        # Record never reached Google (stale offline ID) — clear pending so cache doesn't hang
                        cache_db.clear_record_pending(local_id=actual_id)
                elif op_type == "delete_record":
                    target_row = int(payload.get("row_num") or 0)
                    if 2 <= target_row < 1_000_000:
                        self.delete_work_record(
                            tbl,
                            sheet_name,
                            target_row,
                            expected=payload.get("expected"),
                            catalog_rules=cache_db.get_catalog_rules(),
                        )
                        deleted_sheets.add((tbl["spreadsheet_id"], sheet_name))
                elif op_type == "sync_price":
                    main_tbl = self.config.get_main_table() or tbl
                    self.push_price_sheet(main_tbl, cache_db)
                elif op_type == "sync_catalogs":
                    main_tbl = self.config.get_main_table() or tbl
                    self.push_catalogs_sheet(main_tbl, cache_db)
                elif op_type == "set_billed":
                    billed = bool(payload.get("billed", True))
                    rec_ids = payload.get("record_ids") or []
                    row_nums = [int(x) for x in (payload.get("row_nums") or []) if 2 <= int(x) < 1_000_000]
                    for rid in rec_ids:
                        r_obj = cache_db.get_record_by_id(int(rid))
                        if r_obj and 2 <= int(r_obj.get("row_num") or 0) < 1_000_000:
                            row_nums.append(int(r_obj["row_num"]))
                    if row_nums:
                        final_rows, shifted_b = self._resolve_cartridge_billed_rows(
                            tbl,
                            sheet_name,
                            row_nums,
                            row_fingerprints=payload.get("row_fingerprints"),
                            catalog_rules=cache_db.get_catalog_rules(),
                        )
                        if final_rows:
                            self.set_rows_billed(tbl, sheet_name, final_rows, billed=billed)
                            _LOG.info(
                                "Счёт (картриджи «%s» / %s): %s для строк %s",
                                tbl.get("name"),
                                sheet_name,
                                "выставлен" if billed else "снят",
                                final_rows[:12],
                            )
                        if shifted_b:
                            deleted_sheets.add((tbl["spreadsheet_id"], sheet_name))
                elif op_type == "add_audit":
                    events = payload.get("events") or []
                    if events:
                        resolved_events = []
                        for ev in events:
                            ev_copy = dict(ev)
                            lrid = int(ev_copy.get("local_record_id") or 0)
                            cur_ern = int(ev_copy.get("row_num") or 0)
                            if lrid > 0 and (cur_ern < 2 or cur_ern >= 1_000_000):
                                r_obj = cache_db.get_record_by_id(lrid)
                                r_rn = int(r_obj.get("row_num") or 0) if r_obj else 0
                                ev_copy["row_num"] = r_rn if (2 <= r_rn < 1_000_000) else 0
                            elif cur_ern >= 1_000_000:
                                ev_copy["row_num"] = 0
                            resolved_events.append(ev_copy)
                        main_tbl = self.config.get_main_table() or tbl
                        self.append_audit_events(main_tbl, resolved_events)
                elif op_type == "upsert_profile":
                    main_tbl = self.config.get_main_table() or tbl
                    self.upsert_remote_profile(main_tbl, payload)
                elif op_type == "delete_profile":
                    main_tbl = self.config.get_main_table() or tbl
                    self.delete_remote_profile(main_tbl, str(payload.get("user_id") or ""))
                elif op_type == "upsert_arcade_score":
                    main_tbl = self.config.get_main_table() or tbl
                    self.upsert_remote_arcade_score(main_tbl, payload)
                elif op_type == "sync_workload":
                    main_tbl = self.config.get_main_table() or tbl
                    self.push_workload_sheet(main_tbl, cache_db)
                elif op_type == "sync_tables_registry":
                    main_tbl = self.config.get_main_table() or tbl
                    self.push_tables_registry(main_tbl, payload)
                elif op_type == "sync_typo_orders":
                    main_tbl = self.config.get_main_table() or tbl
                    self.push_typo_orders_sheet(main_tbl, cache_db)
                elif op_type == "sync_typo_services":
                    main_tbl = self.config.get_main_table() or tbl
                    self.push_typo_services_sheet(main_tbl, cache_db)
                elif op_type == "sync_unfinished_marks":
                    main_tbl = self.config.get_main_table() or tbl
                    self.push_unfinished_marks(main_tbl, cache_db)
                elif op_type == "add_printer_record":
                    hint_p = cache_db.get_max_row_num("printer_records", tbl["spreadsheet_id"], sheet_name)
                    row_num = self.append_printer_record(
                        tbl, payload, active_year=sheet_name, is_retry=is_retry_op, hint_last_row=hint_p
                    )
                    if local_id > 0:
                        cache_db.mark_printer_record_synced(
                            local_id, row_num, file_id=tbl["spreadsheet_id"], sheet_name=sheet_name
                        )
                elif op_type == "edit_printer_record":
                    rec = cache_db.resolve_printer_record(
                        record_id=local_id,
                        file_id=tbl["spreadsheet_id"],
                        sheet_name=sheet_name,
                        row_num=int(payload.get("row_num") or 0),
                    )
                    target_row = int((rec or {}).get("row_num") or payload.get("row_num") or 0)
                    actual_id = int((rec or {}).get("id") or local_id or 0)
                    if 2 <= target_row < 1_000_000:
                        resolved_rn = self.update_printer_record(
                            tbl,
                            sheet_name,
                            target_row,
                            payload,
                            expected=payload.get("expected"),
                            catalog_rules=cache_db.get_catalog_rules(),
                        )
                        if resolved_rn >= 2:
                            cache_db.mark_printer_record_synced(
                                actual_id, resolved_rn, file_id=tbl["spreadsheet_id"], sheet_name=sheet_name
                            )
                        else:
                            cache_db.clear_printer_record_pending(
                                local_id=actual_id,
                                file_id=tbl["spreadsheet_id"],
                                sheet_name=sheet_name,
                                row_num=target_row,
                            )
                            deleted_printer_sheets.add((tbl["spreadsheet_id"], sheet_name))
                    else:
                        cache_db.clear_printer_record_pending(local_id=actual_id)
                elif op_type == "delete_printer_record":
                    target_row = int(payload.get("row_num") or 0)
                    if 2 <= target_row < 1_000_000:
                        self.delete_printer_record(
                            tbl,
                            sheet_name,
                            target_row,
                            expected=payload.get("expected"),
                            catalog_rules=cache_db.get_catalog_rules(),
                        )
                        deleted_printer_sheets.add((tbl["spreadsheet_id"], sheet_name))
                elif op_type == "set_printer_billed":
                    billed = bool(payload.get("billed"))
                    rec_ids = payload.get("record_ids") or []
                    row_nums = [int(x) for x in (payload.get("row_nums") or []) if 2 <= int(x) < 1_000_000]
                    for rid in rec_ids:
                        r_obj = cache_db.get_printer_record_by_id(int(rid))
                        if r_obj and 2 <= int(r_obj.get("row_num") or 0) < 1_000_000:
                            row_nums.append(int(r_obj["row_num"]))
                    if row_nums:
                        final_rows, shifted_p = self._resolve_printer_billed_rows(
                            tbl,
                            sheet_name,
                            row_nums,
                            row_fingerprints=payload.get("row_fingerprints"),
                            catalog_rules=cache_db.get_catalog_rules(),
                        )
                        if final_rows:
                            self.set_rows_billed(tbl, sheet_name, final_rows, billed=billed)
                            _LOG.info(
                                "Счёт (принтеры «%s» / %s): %s для строк %s",
                                tbl.get("name"),
                                sheet_name,
                                "выставлен" if billed else "снят",
                                final_rows[:12],
                            )
                        if shifted_p:
                            deleted_printer_sheets.add((tbl["spreadsheet_id"], sheet_name))
                elif op_type == "add_computer_record":
                    hint_c = cache_db.get_max_row_num("computer_records", tbl["spreadsheet_id"], sheet_name)
                    row_num = self.append_computer_record(
                        tbl, payload, active_sheet=sheet_name, is_retry=is_retry_op, hint_last_row=hint_c
                    )
                    if local_id > 0:
                        cache_db.mark_computer_record_synced(
                            local_id, row_num, file_id=tbl["spreadsheet_id"], sheet_name=sheet_name
                        )
                elif op_type == "edit_computer_record":
                    rec = cache_db.resolve_computer_record(
                        record_id=local_id,
                        file_id=tbl["spreadsheet_id"],
                        sheet_name=sheet_name,
                        row_num=int(payload.get("row_num") or 0),
                    )
                    target_row = int((rec or {}).get("row_num") or payload.get("row_num") or 0)
                    actual_id = int((rec or {}).get("id") or local_id or 0)
                    if 2 <= target_row < 1_000_000:
                        resolved_rn = self.update_computer_record(
                            tbl,
                            sheet_name,
                            target_row,
                            payload,
                            expected=payload.get("expected"),
                            catalog_rules=cache_db.get_catalog_rules(),
                        )
                        if resolved_rn >= 2:
                            cache_db.mark_computer_record_synced(
                                actual_id, resolved_rn, file_id=tbl["spreadsheet_id"], sheet_name=sheet_name
                            )
                        else:
                            cache_db.clear_computer_record_pending(
                                local_id=actual_id,
                                file_id=tbl["spreadsheet_id"],
                                sheet_name=sheet_name,
                                row_num=target_row,
                            )
                            deleted_computer_sheets.add((tbl["spreadsheet_id"], sheet_name))
                    else:
                        cache_db.clear_computer_record_pending(local_id=actual_id)
                elif op_type == "delete_computer_record":
                    target_row = int(payload.get("row_num") or 0)
                    if 2 <= target_row < 1_000_000:
                        self.delete_computer_record(
                            tbl,
                            sheet_name,
                            target_row,
                            expected=payload.get("expected"),
                            catalog_rules=cache_db.get_catalog_rules(),
                        )
                        deleted_computer_sheets.add((tbl["spreadsheet_id"], sheet_name))
                elif op_type == "set_computer_billed":
                    billed = bool(payload.get("billed"))
                    rec_ids = payload.get("record_ids") or []
                    row_nums = [int(x) for x in (payload.get("row_nums") or []) if 2 <= int(x) < 1_000_000]
                    for rid in rec_ids:
                        r_obj = cache_db.get_computer_record_by_id(int(rid))
                        if r_obj and 2 <= int(r_obj.get("row_num") or 0) < 1_000_000:
                            row_nums.append(int(r_obj["row_num"]))
                    if row_nums:
                        final_rows, shifted_c = self._resolve_computer_billed_rows(
                            tbl,
                            sheet_name,
                            row_nums,
                            row_fingerprints=payload.get("row_fingerprints"),
                            catalog_rules=cache_db.get_catalog_rules(),
                        )
                        if final_rows:
                            self.set_rows_billed(tbl, sheet_name, final_rows, billed=billed)
                            _LOG.info(
                                "Счёт (компьютеры «%s» / %s): %s для строк %s",
                                tbl.get("name"),
                                sheet_name,
                                "выставлен" if billed else "снят",
                                final_rows[:12],
                            )
                        if shifted_c:
                            deleted_computer_sheets.add((tbl["spreadsheet_id"], sheet_name))

                if op.get("file_id") and op_type not in ("add_audit", "upsert_arcade_score"):
                    self.last_flushed_file_ids.add(str(op["file_id"]))
                cache_db.delete_pending_op(op["id"])
                flushed += 1
                _LOG.info("Отправлено pending_op #%s (%s) за %d мс", op["id"], op_type, int((time.monotonic() - t_op0) * 1000))
            except Exception as exc:
                err_txt = str(exc)
                status = _extract_api_status(exc)
                low_err = err_txt.lower()
                is_transient = (
                    status in (0, 429, 500, 502, 503, 504)
                    and not isinstance(exc, (ValueError, KeyError, TypeError))
                    and ("worksheetnotfound" not in low_err)
                    and ("exceeds grid limits" not in low_err)
                )
                _LOG.warning("Ошибка отправки pending_op #%s (%s): %s", op["id"], op_type, err_txt)
                if is_transient:
                    # Mark attempt >= 1 so next retry activates full tail duplicate protection (without ever deleting the op!)
                    try:
                        cache_db.record_pending_op_failure(op["id"], err_txt)
                    except Exception:
                        pass
                    remaining = cache_db.count_pending_ops()
                    return flushed, remaining, err_txt
                attempts = cache_db.record_pending_op_failure(op["id"], err_txt)
                never_drop_ops = (
                    "add_record", "insert_record_at", "add_printer_record", "add_computer_record",
                    "set_billed", "set_printer_billed", "set_computer_billed",
                    "sync_typo_orders", "sync_workload",
                )
                if attempts >= 5 and op_type not in never_drop_ops:
                    _LOG.error("Удаляем заблокированную операцию #%s (%s) после %d неудачных попыток: %s", op["id"], op_type, attempts, err_txt)
                    cache_db.delete_pending_op(op["id"])
                    continue
                remaining = cache_db.count_pending_ops()
                return flushed, remaining, err_txt

        for sid, sname in deleted_sheets:
            tbl = tables_by_id.get(sid)
            if tbl:
                try:
                    cache_db.set_meta(f"sheet_hash:{sid}:{sname}", "")
                    self.sync_active_sheet(tbl, cache_db, active_year=sname)
                except Exception as rs_exc:
                    _LOG.warning("Ошибка пересинхронизации листа картриджей «%s»: %s", sname, rs_exc)

        for sid, sname in deleted_printer_sheets:
            tbl = tables_by_id.get(sid)
            if tbl:
                try:
                    cache_db.set_meta(f"printer_sheet_hash:{sid}:{sname}", "")
                    self.sync_printer_active_sheet(tbl, cache_db, active_year=sname)
                except Exception as rs_exc:
                    _LOG.warning("Ошибка пересинхронизации листа принтеров «%s»: %s", sname, rs_exc)

        for sid, sname in deleted_computer_sheets:
            tbl = tables_by_id.get(sid)
            if tbl:
                try:
                    cache_db.set_meta(f"computer_sheet_hash:{sid}:{sname}", "")
                    self.sync_computer_active_sheet(tbl, cache_db, active_sheet=sname)
                except Exception as rs_exc:
                    _LOG.warning("Ошибка пересинхронизации листа компьютеров «%s»: %s", sname, rs_exc)

        return flushed, 0, ""
