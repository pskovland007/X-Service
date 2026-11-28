import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.paths import get_app_dir, get_config_path

DEFAULT_CONFIG: Dict[str, Any] = {
    "credentials_path": "credentials.json",
    "current_master": "Костя",
    "masters": ["Костя", "Дэн"],
    "toners": ["ХБ", "Handan", "SC", "3190", "Cactus"],
    "repair_parts": [
        "Барабан",
        "Ролик заряда",
        "Ракель",
        "Дозирующее",
        "Магнитный вал",
        "Чип",
        "Чистка",
        "Бункер",
        "Флажок",
    ],
    "inkjet_parts": ["Промывка", "Прокачка", "Чип"],
    "price_password": "1234",
    "counter_start": 38082,
    "sync_interval_sec": 45,
    "active_year": "2027",
    "tables": [],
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


class AppConfig:
    def __init__(self):
        self.path: Path = get_config_path()
        self.data: Dict[str, Any] = deepcopy(DEFAULT_CONFIG)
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

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any, autosave: bool = True) -> None:
        self.data[key] = value
        if autosave:
            self.save()

    def resolve_credentials_path(self) -> Path:
        raw = (self.data.get("credentials_path") or "credentials.json").strip()
        p = Path(raw)
        if not p.is_absolute():
            p = get_app_dir() / p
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
        for item in tables:
            sid = item.get("spreadsheet_id") or extract_spreadsheet_id(item.get("url", ""))
            if sid:
                result.append(
                    {
                        "name": str(item.get("name") or "Таблица").strip(),
                        "url": str(item.get("url") or sid).strip(),
                        "spreadsheet_id": sid,
                        "is_main": bool(item.get("is_main", False)),
                    }
                )
        return result

    def get_main_table(self) -> Optional[Dict[str, Any]]:
        tables = self.get_tables()
        if not tables:
            return None
        for t in tables:
            if t.get("is_main"):
                return t
        return tables[0]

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
