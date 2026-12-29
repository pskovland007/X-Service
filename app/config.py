import hashlib
import json
import os
import re
import socket
import sys
import threading
import time
import uuid
from datetime import date
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.paths import get_app_dir, get_config_path
from app.table_prefs import merge_table_prefs
from app.themes import default_theme_for_index

DEFAULT_CONFIG: Dict[str, Any] = {
    "credentials_path": "credentials.json",
    "current_master": "Костя",
    "masters": ["Костя", "Дэн"],
    "toners": ["ХБ", "Handan", "SC", "3190", "Cactus"],
    "part_brands": ["Ориг.", "CET", "Hi-Black"],
    "repair_parts": [
        "Барабан",
        "Ролик заряда",
        "Ракель",
        "Дозирующее",
        "Магнитный вал",
        "Чистка",
        "Бункер",
        "Флажок",
    ],
    "inkjet_parts": ["Промывка", "Прокачка", "Чип"],
    "external_masters": ["Гена"],
    "computer_works": [
        "Диагностика",
        "ТО (чистка + термопаста)",
        "ТО с заменой термопрокладок",
        "Установка Windows + драйверы",
        "Настройка ПО / Office",
        "Установка ЭЦП / КриптоПро / 1С",
        "Перенос / восстановление данных",
        "Замена / установка SSD / HDD",
        "Установка / замена ОЗУ",
        "Замена кулера / вентилятора",
        "Замена / ремонт блока питания",
        "Замена матрицы / ремонт подсветки",
        "Замена клавиатуры",
        "Замена АКБ (ноутбук / ИБП)",
        "Ремонт петель / корпуса",
        "Ремонт материнской платы / цепи питания",
        "Прошивка BIOS",
        "Замена лампы проектора",
        "Сборка / апгрейд ПК",
        "Выезд инженера / удалёнка",
    ],
    "computer_work_prices": {},
    "printer_works": [
        "ТО",
        "Диагностика",
        "Ремонт термоузла",
        "Термоплёнка (сет)",
        "Бушинги",
        "Комплект роликов забора бумаги",
        "Ролик захвата бумаги",
        "Ремонт узла подачи бумаги",
        "Чистка блока проявки",
        "Ремонт драм-юнита",
        "Сброс и замена абсорбера",
        "Прокачка ПГ и СНПЧ",
        "Прочистка ПГ",
        "Прошивка",
        "Настройка ПО",
        "Выезд инженера",
        "Ремонт блока питания",
        "Заправка",
    ],
    "price_password": "1234",
    "reports_password": "",
    "master_admin_password": "55555",
    "counter_start": 38082,
    "counter_block_size": 5,
    "counter_block_size_v82_migrated": False,
    "reserved_numbers": [],
    "sync_mode": "lazy",
    "sync_interval_sec": 120,
    "ui_scale_pct": 100,
    "tab_colors": {},
    "part_prices": {},
    "model_part_prices": {},
    "printer_work_prices": {},
    "active_year": "2027",
    "printers_active_sheet": "Принтеры",
    "computers_active_sheet": "Компьютеры",
    "auto_rollover_2027": True,
    "rollover_2027_done": False,
    "tables_registry_ts": 0.0,
    "system_table": {},
    "tables": [],
    "printers_table": {},
    "computers_table": {},
    "local_files": [],
    "hidden_tabs": [],
    "column_widths": {},
    "table_prefs": {},
    "window_geometry": {},
    "last_active_tab": "",
    "price_last_category": "laser_mono",
    "price_last_brand": "",
    "machine_id": "",
    "user_id": "",
    "user_name": "",
    "user_avatar": "cap_master",
    "profile_configured": False,
    "chat_sound_enabled": True,
    "autostart_windows": False,
    "minimize_to_tray": True,
    "last_backup_date": "",
    # Branded A4 Price List Print defaults (all editable in Print dialog!)
    "price_print_org": "ЭКСЕЛЕНТ-ПСКОВ",
    "price_print_title": "ПРАЙС-ЛИСТ НА ЗАПРАВКУ И РЕМОНТ КАРТРИДЖЕЙ",
    "price_print_address": "Псков, ул. Гагарина, д. 9",
    "price_print_phones": "+7 (8112) 72-24-76, +7 (911) 6-911-911",
    "price_print_email": "exelent-pskov@mail.ru",
    "price_print_web": "exelent-pskov.ru • vk.com/exelentpskov",
    "price_print_footer": "Цены указаны в рублях. Работаем с физическими и юридическими лицами. Гарантия на все выполненные работы.",
    "price_print_white_bg": False,
}


def extract_spreadsheet_id(url_or_id: str) -> str:
    text = (url_or_id or "").strip()
    if not text:
        return ""
    match = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", text)
    if match:
        return match.group(1)
    match_short = re.search(r"/d/([a-zA-Z0-9-_]+)", text)
    if match_short:
        return match_short.group(1)
    if "/" not in text and len(text) >= 15:
        return text
    return ""


def make_portable_path(raw_path: str) -> str:
    text = (raw_path or "").strip()
    if not text:
        return "credentials.json"
    p = Path(text)
    if not p.is_absolute():
        return text
    try:
        rel = p.resolve().relative_to(get_app_dir().resolve())
        return rel.as_posix()
    except Exception:
        return text




AUTOSTART_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE_NAME = "X-Service"


def get_autostart_command(minimized: bool = True) -> str:
    """Returns the command line registered in HKCU\\...\\Run for Windows autostart (minimized by default)."""
    flag = " --minimized" if minimized else ""
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"{flag}'
    try:
        script_path = Path(sys.argv[0]).resolve()
        return f'"{Path(sys.executable).resolve()}" "{script_path}"{flag}'
    except Exception:
        return f'"{sys.executable}"{flag}'


def sync_autostart_command_if_enabled() -> None:
    """Automatically refreshes an existing Windows autostart entry (e.g. adding --minimized or after moving .exe)."""
    if os.name != "nt":
        return
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_KEY, 0, winreg.KEY_READ) as key:
            cur_val, _ = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
        cur_str = str(cur_val or "").strip()
        desired = get_autostart_command(minimized=True)
        if cur_str and cur_str != desired:
            set_windows_autostart(True)
    except Exception:
        pass

def is_windows_autostart_enabled() -> bool:
    """Checks whether X-Service is currently enabled in HKCU Windows Run registry (no admin required)."""
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_KEY, 0, winreg.KEY_READ) as key:
            val, _reg_type = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            return bool(str(val or "").strip())
    except FileNotFoundError:
        return False
    except Exception:
        return False


def set_windows_autostart(enabled: bool) -> Tuple[bool, str]:
    """Enables or disables X-Service autostart in HKCU\...\Run (works on Win 7 & Win 11 without UAC)."""
    if os.name != "nt":
        return False, "Автозапуск поддерживается только в Windows."
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, get_autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, AUTOSTART_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True, ""
    except Exception as exc:
        return False, str(exc)


def _get_windows_machine_guid() -> str:
    """Reads the immutable Windows MachineGuid from HKLM (works on Win7/10/11 without admin rights)."""
    if os.name != "nt":
        return ""
    try:
        import winreg

        flags = winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)
        try:
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, flags)
        except OSError:
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, winreg.KEY_READ)
        with key:
            val, _ = winreg.QueryValueEx(key, "MachineGuid")
            return str(val or "").strip().lower()
    except Exception:
        return ""


def get_local_machine_id() -> str:
    """
    Returns a stable fingerprint of the current PC (hostname + Windows MachineGuid)
    to detect copied config.json without false resets caused by changing MAC addresses on Win11.
    """
    parts = []
    try:
        host = socket.gethostname().strip().lower()
        if host:
            parts.append(host)
    except Exception:
        pass
    mguid = _get_windows_machine_guid()
    if mguid:
        parts.append(mguid)
    else:
        for env_k in ("COMPUTERNAME", "USERNAME", "PROCESSOR_IDENTIFIER"):
            ev = str(os.environ.get(env_k) or "").strip().lower()
            if ev:
                parts.append(ev)
    raw = "|".join(parts) or "unknown-pc"
    return "v2:" + hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]


class AppConfig:
    def __init__(self):
        self._lock = threading.RLock()
        self.path: Path = get_config_path()
        self.data: Dict[str, Any] = deepcopy(DEFAULT_CONFIG)
        self.cloned_machine_reset: bool = False
        self.load()

    def load(self) -> None:
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    merged = deepcopy(DEFAULT_CONFIG)
                    merged.update(loaded)
                    self.data = merged
            except Exception:
                self.data = deepcopy(DEFAULT_CONFIG)
        else:
            self.save()

        rparts = list(self.data.get("repair_parts") or [])
        cleaned_rparts = [p for p in rparts if str(p).strip().lower() != "чип"]
        changed = False
        if cleaned_rparts != rparts:
            self.data["repair_parts"] = cleaned_rparts
            changed = True

        if not self.data.get("part_brands"):
            self.data["part_brands"] = ["Ориг.", "CET", "Hi-Black"]
            changed = True

        if not bool(self.data.get("counter_block_size_v82_migrated", False)):
            if int(self.data.get("counter_block_size", 15) or 15) >= 15:
                self.data["counter_block_size"] = 5
            self.data["counter_block_size_v82_migrated"] = True
            changed = True

        cur_cred = str(self.data.get("credentials_path", "credentials.json"))
        portable = make_portable_path(cur_cred)
        if portable != cur_cred:
            self.data["credentials_path"] = portable
            changed = True

        cur_mid = get_local_machine_id()
        saved_mid = str(self.data.get("machine_id") or "").strip()
        if not saved_mid:
            self.data["machine_id"] = cur_mid
            changed = True
        elif saved_mid != cur_mid:
            if not saved_mid.startswith("v2:"):
                # One-time silent migration from unstable MAC-based legacy machine_id to stable v2 MachineGuid ID
                self.data["machine_id"] = cur_mid
                changed = True
            else:
                # Folder was genuinely copied from another PC: keep Google tables/settings, reset PC identity & number reserve!
                self.reset_workstation_identity(autosave=False)
                self.cloned_machine_reset = True
                changed = True

        if changed:
            self.save()

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            snapshot = deepcopy(self.data)
            payload = json.dumps(snapshot, ensure_ascii=False, indent=2)
            tid = threading.get_ident()
            tmp_path = self.path.with_name(f"{self.path.stem}.{os.getpid()}.{tid}.tmp")
            try:
                tmp_path.write_text(payload, encoding="utf-8")
                os.replace(tmp_path, self.path)
            except Exception:
                try:
                    if tmp_path.exists():
                        tmp_path.unlink()
                except Exception:
                    pass
                self.path.write_text(payload, encoding="utf-8")

    def get_master_admin_password(self) -> str:
        val = str(self.get("master_admin_password", "55555") or "").strip()
        return val or "55555"

    def set_master_admin_password(self, new_password: str, autosave: bool = True) -> None:
        clean = str(new_password or "").strip()
        if clean:
            self.set("master_admin_password", clean, autosave=autosave)

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            val = self.data.get(key, default)
            if isinstance(val, (list, dict)):
                return deepcopy(val)
            return val

    def set(self, key: str, value: Any, autosave: bool = True) -> None:
        with self._lock:
            if key == "credentials_path":
                value = make_portable_path(str(value or ""))
            self.data[key] = deepcopy(value) if isinstance(value, (list, dict)) else value
            if autosave:
                self.save()

    def resolve_credentials_path(self) -> Path:
        raw = (self.data.get("credentials_path") or "credentials.json").strip()
        p = Path(raw)
        if not p.is_absolute():
            p = get_app_dir() / p
        if p.exists():
            return p

        app_dir = get_app_dir()
        for candidate in sorted(app_dir.glob("*.json")):
            if candidate.name.lower() == "config.json":
                continue
            try:
                parsed = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(parsed, dict) and parsed.get("type") == "service_account" and parsed.get("client_email"):
                    self.set("credentials_path", candidate.name)
                    return candidate
            except Exception:
                continue
        return p

    def read_service_account_email(self) -> str:
        cred_path = self.resolve_credentials_path()
        if not cred_path.exists():
            return ""
        try:
            info = json.loads(cred_path.read_text(encoding="utf-8"))
            return str(info.get("client_email", "")).strip()
        except Exception:
            return ""

    def get_tables(self) -> List[Dict[str, Any]]:
        tables = self.data.get("tables") or []
        result = []
        for idx, item in enumerate(tables):
            sid = item.get("spreadsheet_id") or extract_spreadsheet_id(item.get("url", ""))
            if sid:
                result.append(
                    {
                        "name": str(item.get("name") or "Таблица").strip(),
                        "url": str(item.get("url") or sid).strip(),
                        "spreadsheet_id": sid,
                        "is_main": bool(item.get("is_main", False)),
                        "theme": str(item.get("theme") or default_theme_for_index(idx)),
                        "custom_color": str(item.get("custom_color") or ""),
                    }
                )
        return result

    def reorder_tables_by_ids(self, ordered_ids: List[str]) -> None:
        tables = self.get_tables()
        by_id = {t["spreadsheet_id"]: t for t in tables}
        reordered = [by_id[sid] for sid in ordered_ids if sid in by_id]
        for t in tables:
            if t["spreadsheet_id"] not in set(ordered_ids):
                reordered.append(t)
        self.set("tables", reordered)

    def get_system_table(self) -> Optional[Dict[str, Any]]:
        raw = self.data.get("system_table")
        if not isinstance(raw, dict):
            return None
        sid = str(raw.get("spreadsheet_id") or extract_spreadsheet_id(str(raw.get("url") or ""))).strip()
        if not sid:
            return None
        return {
            "name": str(raw.get("name") or "База X-Сервис").strip() or "База X-Сервис",
            "url": str(raw.get("url") or sid).strip(),
            "spreadsheet_id": sid,
        }

    def set_system_table(self, tbl: Optional[Dict[str, Any]], autosave: bool = True) -> None:
        if not tbl or not str(tbl.get("spreadsheet_id") or "").strip():
            self.data["system_table"] = {}
        else:
            self.data["system_table"] = {
                "name": str(tbl.get("name") or "База X-Сервис").strip() or "База X-Сервис",
                "url": str(tbl.get("url") or tbl["spreadsheet_id"]).strip(),
                "spreadsheet_id": str(tbl["spreadsheet_id"]).strip(),
            }
        if autosave:
            self.save()

    def get_main_table(self) -> Optional[Dict[str, Any]]:
        """Returns dedicated System Table (База X-Сервис) if configured, otherwise falls back to main cartridge table."""
        sys_tbl = self.get_system_table()
        if sys_tbl is not None:
            return sys_tbl
        tables = self.get_tables()
        if not tables:
            return None
        for t in tables:
            if t.get("is_main"):
                return t
        return tables[0]

    def get_printers_active_sheet(self) -> str:
        val = str(self.data.get("printers_active_sheet") or "").strip()
        return val or "Принтеры"

    def get_computers_active_sheet(self) -> str:
        val = str(self.data.get("computers_active_sheet") or "").strip()
        return val or "Компьютеры"

    def apply_auto_rollover_2027(self, today_dt: Optional[date] = None) -> bool:
        """
        Automatically switches Cartridges and Printers active sheets to '2027' starting 2027-01-01
        (leaving previous sheets like '2023' and 'Принтеры' as read-only archives).
        Computers intentionally stays on its single working sheet ('Компьютеры').
        """
        with self._lock:
            if not bool(self.data.get("auto_rollover_2027", True)):
                return False
            if bool(self.data.get("rollover_2027_done", False)):
                return False
            cur_d = today_dt or date.today()
            if cur_d < date(2027, 1, 1):
                return False
            changed = False
            if str(self.data.get("active_year") or "").strip() != "2027":
                self.data["active_year"] = "2027"
                changed = True
            if str(self.data.get("printers_active_sheet") or "").strip() != "2027":
                self.data["printers_active_sheet"] = "2027"
                changed = True
            self.data["rollover_2027_done"] = True
            # Bump local registry timestamp so stale Dec-2026 cloud registries cannot overwrite 2027 rollover!
            self.data["tables_registry_ts"] = max(float(self.data.get("tables_registry_ts") or 0.0), time.time())
            self.save()
            return changed

    def export_tables_registry(self, include_credentials: bool = False) -> Dict[str, Any]:
        """
        Exports ONLY shared table connections & active sheet settings (never personal profile,
        chats, reserved numbers, UI scale, or hidden tabs) for LAN/cloud propagation across office PCs.
        """
        with self._lock:
            ts_val = time.time()
            self.data["tables_registry_ts"] = ts_val
            self.save()
            prn = self.get_printers_table()
            if prn and str(prn.get("spreadsheet_id") or "") == "LOCAL_PRINTERS_TEST":
                prn = None
            comp = self.get_computers_table()
            if comp and str(comp.get("spreadsheet_id") or "") == "LOCAL_COMPUTERS_TEST":
                comp = None
            payload: Dict[str, Any] = {
                "tables_registry_ts": ts_val,
                "system_table": self.get_system_table() or {},
                "tables": self.get_tables(),
                "printers_table": prn or {},
                "computers_table": comp or {},
                "active_year": str(self.data.get("active_year") or "2027").strip() or "2027",
                "printers_active_sheet": self.get_printers_active_sheet(),
                "computers_active_sheet": self.get_computers_active_sheet(),
                "auto_rollover_2027": bool(self.data.get("auto_rollover_2027", True)),
                "rollover_2027_done": bool(self.data.get("rollover_2027_done", False)),
            }
            if include_credentials:
                cred_p = self.resolve_credentials_path()
                if cred_p.exists() and cred_p.is_file():
                    try:
                        raw_txt = cred_p.read_text(encoding="utf-8")
                        parsed = json.loads(raw_txt)
                        if isinstance(parsed, dict) and parsed.get("type") == "service_account":
                            payload["credentials_filename"] = cred_p.name
                            payload["credentials_json_text"] = raw_txt
                    except Exception:
                        pass
            return payload

    def apply_tables_registry(
        self,
        payload: Dict[str, Any],
        force: bool = False,
        today_dt: Optional[date] = None,
    ) -> bool:
        """
        Applies received shared tables config without touching user_id, user_name, avatar,
        chats, reserved_numbers, hidden_tabs, or UI scale!
        Protects 2027 active sheets from being rolled back by stale pre-2027 cloud/LAN snapshots.
        """
        if not isinstance(payload, dict):
            return False
        with self._lock:
            remote_ts = float(payload.get("tables_registry_ts") or 0.0)
            local_ts = float(self.data.get("tables_registry_ts") or 0.0)
            if not force and remote_ts > 0.0 and remote_ts <= local_ts + 1e-6:
                return False

            cur_d = today_dt or date.today()
            eff_auto_2027 = bool(
                payload["auto_rollover_2027"]
                if "auto_rollover_2027" in payload
                else self.data.get("auto_rollover_2027", True)
            )
            remote_rollover_done = bool(payload.get("rollover_2027_done", False))
            # A snapshot created before 2027 rollover (rollover_2027_done=False) must NEVER roll back 2027 sheets!
            protect_2027_sheets = (cur_d >= date(2027, 1, 1)) and eff_auto_2027 and (not remote_rollover_done)

            changed = False
            if "system_table" in payload:
                st = payload.get("system_table")
                self.set_system_table(st if isinstance(st, dict) else None, autosave=False)
                changed = True
            if "tables" in payload and isinstance(payload.get("tables"), list):
                clean_tbls = []
                for idx, item in enumerate(payload["tables"]):
                    if not isinstance(item, dict):
                        continue
                    sid = str(item.get("spreadsheet_id") or extract_spreadsheet_id(str(item.get("url") or ""))).strip()
                    if sid:
                        clean_tbls.append(
                            {
                                "name": str(item.get("name") or "Таблица").strip(),
                                "url": str(item.get("url") or sid).strip(),
                                "spreadsheet_id": sid,
                                "is_main": bool(item.get("is_main", False)),
                                "theme": str(item.get("theme") or default_theme_for_index(idx)),
                                "custom_color": str(item.get("custom_color") or ""),
                            }
                        )
                self.data["tables"] = clean_tbls
                changed = True
            if "printers_table" in payload:
                pt = payload.get("printers_table")
                self.set_printers_table(pt if isinstance(pt, dict) else None, autosave=False)
                changed = True
            if "computers_table" in payload:
                ct = payload.get("computers_table")
                self.set_computers_table(ct if isinstance(ct, dict) else None, autosave=False)
                changed = True
            if payload.get("active_year") and not protect_2027_sheets:
                self.data["active_year"] = str(payload["active_year"]).strip()
                changed = True
            if payload.get("printers_active_sheet") and not protect_2027_sheets:
                self.data["printers_active_sheet"] = str(payload["printers_active_sheet"]).strip()
                changed = True
            if payload.get("computers_active_sheet"):
                self.data["computers_active_sheet"] = str(payload["computers_active_sheet"]).strip()
                changed = True
            if "auto_rollover_2027" in payload:
                self.data["auto_rollover_2027"] = bool(payload["auto_rollover_2027"])
                changed = True
            if "rollover_2027_done" in payload and not protect_2027_sheets:
                self.data["rollover_2027_done"] = bool(payload["rollover_2027_done"])
                changed = True
            if protect_2027_sheets:
                if str(self.data.get("active_year") or "").strip() != "2027":
                    self.data["active_year"] = "2027"
                    changed = True
                if str(self.data.get("printers_active_sheet") or "").strip() != "2027":
                    self.data["printers_active_sheet"] = "2027"
                    changed = True
                if not bool(self.data.get("rollover_2027_done", False)):
                    self.data["rollover_2027_done"] = True
                    changed = True

            cred_txt = str(payload.get("credentials_json_text") or "").strip()
            if cred_txt:
                try:
                    parsed_c = json.loads(cred_txt)
                    if isinstance(parsed_c, dict) and parsed_c.get("type") == "service_account":
                        fname = os.path.basename(str(payload.get("credentials_filename") or "credentials.json")).strip()
                        if not fname.lower().endswith(".json") or fname.lower() == "config.json":
                            fname = "credentials.json"
                        dest = get_app_dir() / fname
                        dest.write_text(cred_txt, encoding="utf-8")
                        self.data["credentials_path"] = fname
                        changed = True
                except Exception:
                    pass

            if remote_ts > 0.0:
                self.data["tables_registry_ts"] = max(local_ts, remote_ts)
            if changed:
                self.save()
            return changed

    def add_unique_list_item(self, key: str, value: str) -> bool:
        val = (value or "").strip()
        if not val:
            return False
        items: List[str] = list(self.data.get(key) or [])
        lower_set = {x.lower() for x in items}
        if val.lower() in lower_set:
            return False
        items.append(val)
        self.data[key] = items
        self.save()
        return True

    def rename_list_item(self, key: str, old_val: str, new_val: str) -> bool:
        clean_new = (new_val or "").strip()
        if not clean_new:
            return False
        items: List[str] = list(self.data.get(key) or [])
        updated = []
        seen = set()
        for it in items:
            v = clean_new if it == old_val else it
            if v.lower() not in seen:
                seen.add(v.lower())
                updated.append(v)
        self.data[key] = updated
        self.save()
        return True

    def delete_list_item(self, key: str, value: str) -> bool:
        items: List[str] = list(self.data.get(key) or [])
        filtered = [x for x in items if x != value]
        if len(filtered) == len(items):
            return False
        self.data[key] = filtered
        self.save()
        return True

    def get_reserved_numbers(self) -> List[int]:
        raw = self.data.get("reserved_numbers") or []
        nums = []
        for x in raw:
            try:
                nums.append(int(x))
            except Exception:
                pass
        return sorted(set(nums))

    def add_reserved_block(self, start_num: int, end_num: int) -> List[int]:
        cur = set(self.get_reserved_numbers())
        for n in range(int(start_num), int(end_num) + 1):
            cur.add(n)
        merged = sorted(cur)
        self.data["reserved_numbers"] = merged
        self.save()
        return merged

    def pop_reserved_number(self) -> Optional[int]:
        with self._lock:
            nums = self.get_reserved_numbers()
            if not nums:
                return None
            first = nums.pop(0)
            self.data["reserved_numbers"] = nums
            self.save()
            return first

    def clear_reserved_numbers(self) -> None:
        with self._lock:
            self.data["reserved_numbers"] = []
            self.save()

    def get_column_widths(self, table_key: str, fallback_key: str = "") -> List[int]:
        cw = self.data.get("column_widths") or {}
        vals = cw.get(table_key)
        if not vals and fallback_key:
            vals = cw.get(fallback_key)
        vals = vals or []
        return [int(v) for v in vals if isinstance(v, (int, float)) and int(v) >= 24]

    def set_column_widths(self, table_key: str, widths: List[int]) -> None:
        with self._lock:
            cw = dict(self.data.get("column_widths") or {})
            cw[table_key] = [max(24, int(w)) for w in widths]
            self.data["column_widths"] = cw
            self.save()

    def get_table_prefs(self, pref_key: str, is_search: bool = False) -> Dict[str, Any]:
        all_p = self.data.get("table_prefs") or {}
        return merge_table_prefs(all_p.get(pref_key), is_search=is_search)

    def set_table_prefs(self, pref_key: str, prefs: Dict[str, Any]) -> None:
        with self._lock:
            all_p = dict(self.data.get("table_prefs") or {})
            all_p[pref_key] = prefs
            self.data["table_prefs"] = all_p
            self.save()

    def get_user_id(self) -> str:
        with self._lock:
            uid = str(self.data.get("user_id") or "").strip()
            if not uid:
                uid = uuid.uuid4().hex[:12]
                self.data["user_id"] = uid
                self.save()
            return uid

    def get_user_profile(self) -> Dict[str, Any]:
        uid = self.get_user_id()
        name = str(self.data.get("user_name") or "").strip() or str(self.data.get("current_master") or "Сотрудник")
        avatar = str(self.data.get("user_avatar") or "cap_master").strip() or "cap_master"
        return {
            "user_id": uid,
            "user_name": name,
            "user_avatar": avatar,
            "configured": bool(self.data.get("profile_configured", False)),
        }

    def set_user_profile(self, name: str, avatar_id: str) -> None:
        with self._lock:
            self.get_user_id()
            self.data["machine_id"] = get_local_machine_id()
            self.data["user_name"] = (name or "").strip() or "Сотрудник"
            self.data["user_avatar"] = (avatar_id or "").strip() or "cap_master"
            self.data["profile_configured"] = True
            self.save()

    def reset_workstation_identity(self, autosave: bool = True) -> str:
        """
        Generates a fresh unique user_id for this PC, clears copied reserved_numbers,
        and marks profile as unconfigured so the new-profile wizard runs cleanly.
        Preserves all Google Sheets links, credentials, tab colors, and catalogs.
        """
        new_uid = uuid.uuid4().hex[:12]
        self.data["machine_id"] = get_local_machine_id()
        self.data["user_id"] = new_uid
        self.data["user_name"] = ""
        self.data["profile_configured"] = False
        self.data["reserved_numbers"] = []
        if autosave:
            self.save()
        return new_uid

    def get_printers_table(self) -> Optional[Dict[str, Any]]:
        raw = self.data.get("printers_table")
        if not isinstance(raw, dict):
            return None
        sid = str(raw.get("spreadsheet_id") or extract_spreadsheet_id(str(raw.get("url") or ""))).strip()
        if not sid:
            return None
        return {
            "name": str(raw.get("name") or "Принтеры").strip() or "Принтеры",
            "url": str(raw.get("url") or sid).strip(),
            "spreadsheet_id": sid,
            "theme": str(raw.get("theme") or "sky").strip() or "sky",
            "custom_color": str(raw.get("custom_color") or "").strip(),
        }

    def get_local_files(self) -> List[Dict[str, Any]]:
        raw = self.data.get("local_files") or []
        out: List[Dict[str, Any]] = []
        seen = set()
        for idx, item in enumerate(raw):
            if not isinstance(item, dict):
                continue
            fpath = make_portable_path(str(item.get("file_path") or "").strip())
            if not fpath:
                continue
            uid = str(item.get("uid") or "").strip() or f"loc_{idx + 1}"
            if uid in seen:
                uid = f"loc_{uuid.uuid4().hex[:8]}"
            seen.add(uid)
            tpl = str(item.get("template") or "custom").strip().lower()
            if tpl not in ("custom", "cartridges", "printers", "price"):
                tpl = "custom"
            out.append(
                {
                    "uid": uid,
                    "name": str(item.get("name") or Path(fpath).stem or "Локальный файл").strip(),
                    "file_path": fpath,
                    "template": tpl,
                    "theme": str(item.get("theme") or default_theme_for_index(idx + 2)),
                    "custom_color": str(item.get("custom_color") or "").strip(),
                }
            )
        return out

    def set_local_files(self, files: List[Dict[str, Any]], autosave: bool = True) -> None:
        cleaned: List[Dict[str, Any]] = []
        seen = set()
        for idx, item in enumerate(files or []):
            if not isinstance(item, dict):
                continue
            fpath = make_portable_path(str(item.get("file_path") or "").strip())
            if not fpath:
                continue
            uid = str(item.get("uid") or "").strip() or f"loc_{uuid.uuid4().hex[:8]}"
            if uid in seen:
                uid = f"loc_{uuid.uuid4().hex[:8]}"
            seen.add(uid)
            tpl = str(item.get("template") or "custom").strip().lower()
            if tpl not in ("custom", "cartridges", "printers", "price"):
                tpl = "custom"
            cleaned.append(
                {
                    "uid": uid,
                    "name": str(item.get("name") or Path(fpath).stem or "Локальный файл").strip(),
                    "file_path": fpath,
                    "template": tpl,
                    "theme": str(item.get("theme") or default_theme_for_index(idx + 2)),
                    "custom_color": str(item.get("custom_color") or "").strip(),
                }
            )
        self.data["local_files"] = cleaned
        if autosave:
            self.save()

    def set_printers_table(self, tbl: Optional[Dict[str, Any]], autosave: bool = True) -> None:
        if not tbl or not str(tbl.get("spreadsheet_id") or "").strip():
            self.data["printers_table"] = {}
        else:
            self.data["printers_table"] = {
                "name": str(tbl.get("name") or "Принтеры").strip() or "Принтеры",
                "url": str(tbl.get("url") or tbl["spreadsheet_id"]).strip(),
                "spreadsheet_id": str(tbl["spreadsheet_id"]).strip(),
                "theme": str(tbl.get("theme") or "sky").strip() or "sky",
                "custom_color": str(tbl.get("custom_color") or "").strip(),
            }
        if autosave:
            self.save()

    def get_computers_table(self) -> Optional[Dict[str, Any]]:
        raw = self.data.get("computers_table")
        if not isinstance(raw, dict):
            return None
        sid = str(raw.get("spreadsheet_id") or extract_spreadsheet_id(str(raw.get("url") or ""))).strip()
        if not sid:
            return None
        return {
            "name": str(raw.get("name") or "Компьютеры").strip() or "Компьютеры",
            "url": str(raw.get("url") or sid).strip(),
            "spreadsheet_id": sid,
            "theme": str(raw.get("theme") or "peach").strip() or "peach",
            "custom_color": str(raw.get("custom_color") or "").strip(),
        }

    def set_computers_table(self, tbl: Optional[Dict[str, Any]], autosave: bool = True) -> None:
        if not tbl or not str(tbl.get("spreadsheet_id") or "").strip():
            self.data["computers_table"] = {}
        else:
            self.data["computers_table"] = {
                "name": str(tbl.get("name") or "Компьютеры").strip() or "Компьютеры",
                "url": str(tbl.get("url") or tbl["spreadsheet_id"]).strip(),
                "spreadsheet_id": str(tbl["spreadsheet_id"]).strip(),
                "theme": str(tbl.get("theme") or "peach").strip() or "peach",
                "custom_color": str(tbl.get("custom_color") or "").strip(),
            }
        if autosave:
            self.save()

    def get_hidden_tabs(self) -> List[str]:
        raw = self.data.get("hidden_tabs") or []
        out = []
        seen = set()
        for k in raw:
            ks = str(k or "").strip()
            if ks == "search":
                ks = "search_cartridges"
            if ks and ks not in seen:
                seen.add(ks)
                out.append(ks)
        return out

    def set_hidden_tabs(self, hidden: List[str], autosave: bool = True) -> None:
        cleaned = []
        seen = set()
        for k in hidden or []:
            ks = str(k or "").strip()
            if ks and ks not in seen:
                seen.add(ks)
                cleaned.append(ks)
        self.data["hidden_tabs"] = cleaned
        if autosave:
            self.save()

    def is_tab_visible(self, tab_key: str) -> bool:
        return str(tab_key or "").strip() not in set(self.get_hidden_tabs())

    def get_tab_theme(self, tab_key: str, default_theme: str = "mint") -> Dict[str, str]:
        key = str(tab_key or "").strip()
        for tbl in self.get_tables():
            if tbl["spreadsheet_id"] == key:
                return {
                    "theme": str(tbl.get("theme") or default_theme),
                    "custom_color": str(tbl.get("custom_color") or ""),
                }
        if key == "printers":
            pt = self.get_printers_table()
            if pt:
                return {
                    "theme": str(pt.get("theme") or default_theme),
                    "custom_color": str(pt.get("custom_color") or ""),
                }
        if key == "computers":
            ct = self.get_computers_table()
            if ct:
                return {
                    "theme": str(ct.get("theme") or default_theme),
                    "custom_color": str(ct.get("custom_color") or ""),
                }
        if key.startswith("local:"):
            luid = key.split(":", 1)[1]
            for lf in self.get_local_files():
                if lf["uid"] == luid:
                    return {
                        "theme": str(lf.get("theme") or default_theme),
                        "custom_color": str(lf.get("custom_color") or ""),
                    }
        tc = self.data.get("tab_colors") or {}
        entry = tc.get(key)
        if isinstance(entry, dict):
            return {
                "theme": str(entry.get("theme") or default_theme),
                "custom_color": str(entry.get("custom_color") or ""),
            }
        return {"theme": default_theme, "custom_color": ""}

    def set_tab_theme(self, tab_key: str, theme: str, custom_color: str = "", autosave: bool = True) -> None:
        key = str(tab_key or "").strip()
        if not key:
            return
        tc = dict(self.data.get("tab_colors") or {})
        tc[key] = {"theme": str(theme or "mint"), "custom_color": str(custom_color or "")}
        self.data["tab_colors"] = tc
        if autosave:
            self.save()

    def get_item_pricing(self, bucket: str, name: str) -> Dict[str, int]:
        raw = self.data.get(bucket) or {}
        if not isinstance(raw, dict):
            return {"price": 0, "cogs": 0}
        val = raw.get(str(name or "").strip())
        if isinstance(val, dict):
            return {"price": int(val.get("price") or 0), "cogs": int(val.get("cogs") or 0)}
        return {"price": 0, "cogs": 0}

    def set_item_pricing(
        self, bucket: str, name: str, price: int = 0, cogs: int = 0, autosave: bool = True
    ) -> None:
        clean = str(name or "").strip()
        if not clean:
            return
        raw = dict(self.data.get(bucket) or {})
        raw[clean] = {"price": max(0, int(price or 0)), "cogs": max(0, int(cogs or 0))}
        self.data[bucket] = raw
        if autosave:
            self.save()

    def delete_item_pricing(self, bucket: str, name: str, autosave: bool = True) -> None:
        clean = str(name or "").strip()
        raw = dict(self.data.get(bucket) or {})
        if clean in raw:
            raw.pop(clean, None)
            self.data[bucket] = raw
            if autosave:
                self.save()

    def get_model_part_prices(self, model_name: str) -> Dict[str, Dict[str, int]]:
        key = str(model_name or "").strip().lower()
        if not key:
            return {}
        all_m = self.data.get("model_part_prices") or {}
        if not isinstance(all_m, dict):
            return {}
        entry = all_m.get(key)
        if not isinstance(entry, dict):
            return {}
        out: Dict[str, Dict[str, int]] = {}
        for part_nm, vals in entry.items():
            if isinstance(vals, dict):
                p = max(0, int(vals.get("price") or 0))
                c = max(0, int(vals.get("cogs") or 0))
                if p > 0 or c > 0:
                    out[str(part_nm)] = {"price": p, "cogs": c}
        return out

    def set_model_part_price(
        self, model_name: str, part_name: str, price: int = 0, cogs: int = 0, autosave: bool = True
    ) -> None:
        mkey = str(model_name or "").strip().lower()
        pkey = str(part_name or "").strip()
        if not mkey or not pkey:
            return
        all_m = dict(self.data.get("model_part_prices") or {})
        entry = dict(all_m.get(mkey) or {})
        p = max(0, int(price or 0))
        c = max(0, int(cogs or 0))
        if p == 0 and c == 0:
            entry.pop(pkey, None)
        else:
            entry[pkey] = {"price": p, "cogs": c}
        if entry:
            all_m[mkey] = entry
        else:
            all_m.pop(mkey, None)
        self.data["model_part_prices"] = all_m
        if autosave:
            self.save()

    def rename_model_part_prices(self, old_model: str, new_model: str, autosave: bool = True) -> None:
        ok = str(old_model or "").strip().lower()
        nk = str(new_model or "").strip().lower()
        if not ok or not nk or ok == nk:
            return
        all_m = dict(self.data.get("model_part_prices") or {})
        if ok in all_m:
            data = all_m.pop(ok)
            merged = dict(all_m.get(nk) or {})
            merged.update(data)
            all_m[nk] = merged
            self.data["model_part_prices"] = all_m
            if autosave:
                self.save()

    def delete_model_part_prices(self, model_name: str, autosave: bool = True) -> None:
        mkey = str(model_name or "").strip().lower()
        all_m = dict(self.data.get("model_part_prices") or {})
        if mkey in all_m:
            all_m.pop(mkey, None)
            self.data["model_part_prices"] = all_m
            if autosave:
                self.save()
