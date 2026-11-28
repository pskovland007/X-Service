import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

import gspread
from google.oauth2.service_account import Credentials

from app.cache_db import CacheDB
from app.config import AppConfig

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

ACTIVE_HEADERS = [
    "Организация",
    "Картридж",
    "№",
    "Вып. работа",
    "Сотрудник",
    "Дата",
    "Износ",
    "Комментарий",
    "Счёт",
    "Детали",
]

SERVICE_SHEETS = {"Настройки", "Справочники", "Прайс"}


def _clean_num_str(val: Any) -> str:
    s = str(val or "").strip()
    if not s:
        return ""
    if s.endswith(".0") and s[:-2].isdigit():
        return s[:-2]
    return s


def _is_header_row(row: List[str]) -> bool:
    joined = " ".join(c.strip().lower() for c in row[:6])
    return ("организ" in joined or "фирм" in joined) and ("картридж" in joined or "работ" in joined)


class SheetsClient:
    def __init__(self, config: AppConfig):
        self.config = config
        self._gc: Optional[gspread.Client] = None
        self._cred_path_used: Optional[str] = None

    def _get_client(self) -> gspread.Client:
        cred_path = self.config.resolve_credentials_path()
        if not cred_path.exists():
            raise FileNotFoundError(
                f"Файл ключа не найден:\n{cred_path}\n\n"
                "Положите credentials.json рядом с X-Service.exe или укажите путь в Настройках."
            )
        if self._gc is None or self._cred_path_used != str(cred_path):
            creds = Credentials.from_service_account_file(str(cred_path), scopes=SCOPES)
            self._gc = gspread.authorize(creds)
            self._cred_path_used = str(cred_path)
        return self._gc

    def reset_client(self) -> None:
        self._gc = None
        self._cred_path_used = None

    def open_spreadsheet(self, spreadsheet_id: str) -> gspread.Spreadsheet:
        gc = self._get_client()
        try:
            return gc.open_by_key(spreadsheet_id)
        except gspread.exceptions.APIError as exc:
            email = self.config.read_service_account_email()
            if exc.response is not None and exc.response.status_code in (403, 404):
                raise PermissionError(
                    f"Нет доступа к таблице ({spreadsheet_id}).\n"
                    f"Откройте таблицу на Google Диске → Настройки доступа → добавьте Редактором:\n{email}"
                ) from exc
            raise

    def test_connection(self, table_cfg: Dict[str, Any]) -> Tuple[bool, str]:
        try:
            sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
            ws_names = [ws.title for ws in sh.worksheets()]
            return True, f"ОК: «{sh.title}» (листы: {', '.join(ws_names)})"
        except Exception as exc:
            return False, str(exc)

    def ensure_active_sheet(self, sh: gspread.Spreadsheet, active_year: str) -> gspread.Worksheet:
        try:
            ws = sh.worksheet(active_year)
        except gspread.WorksheetNotFound:
            ws = sh.add_worksheet(title=active_year, rows=1000, cols=len(ACTIVE_HEADERS))
            ws.update(range_name="A1:J1", values=[ACTIVE_HEADERS], value_input_option="USER_ENTERED")
            return ws

        first_row = ws.row_values(1)
        if not first_row or all(not c.strip() for c in first_row):
            ws.update(range_name="A1:J1", values=[ACTIVE_HEADERS], value_input_option="USER_ENTERED")
        return ws

    def sync_active_sheet(
        self,
        table_cfg: Dict[str, Any],
        cache_db: CacheDB,
        active_year: str = "2027",
    ) -> int:
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = self.ensure_active_sheet(sh, active_year)
        values = ws.get("A2:J", value_render_option="FORMATTED_VALUE") or []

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
            date_raw = padded[5].strip()
            wear_raw = padded[6].strip()
            comment = padded[7].strip()
            billed_raw = padded[8].strip().lower()
            details_json = padded[9].strip()

            if org_raw:
                last_org = org_raw
            if date_raw:
                last_date = date_raw

            if not (org_raw or cart or num or work):
                continue

            try:
                wear = int(wear_raw) if wear_raw else 0
            except ValueError:
                wear = 0

            is_inkjet = False
            if details_json:
                try:
                    d = json.loads(details_json)
                    is_inkjet = d.get("type") == "inkjet"
                except Exception:
                    pass

            records.append(
                {
                    "row_num": idx,
                    "org": org_raw or last_org,
                    "cartridge": cart,
                    "number": num,
                    "work": work,
                    "master": master,
                    "date_str": date_raw or last_date,
                    "wear": wear,
                    "comment": comment,
                    "billed": billed_raw in ("да", "1", "true", "yes", "+"),
                    "details_json": details_json,
                    "is_inkjet": is_inkjet,
                }
            )

        return cache_db.replace_sheet_records(
            file_id=table_cfg["spreadsheet_id"],
            file_name=table_cfg["name"],
            sheet_name=active_year,
            is_archive=False,
            records=records,
        )

    def sync_archives(
        self,
        table_cfg: Dict[str, Any],
        cache_db: CacheDB,
        active_year: str = "2027",
        force: bool = False,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> int:
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        total_loaded = 0
        chunk_size = 20000

        for ws in sh.worksheets():
            title = ws.title.strip()
            if title == active_year or title in SERVICE_SHEETS:
                continue
            if not force and cache_db.is_archive_synced(table_cfg["spreadsheet_id"], title):
                if progress_cb:
                    progress_cb(f"{table_cfg['name']} / {title}: уже в кэше, пропуск")
                continue

            max_rows = max(ws.row_count, 1)
            all_records: List[Dict[str, Any]] = []
            last_org = ""
            last_date = ""
            start_row = 1

            while start_row <= max_rows:
                end_row = min(start_row + chunk_size - 1, max_rows)
                if progress_cb:
                    progress_cb(
                        f"Загрузка архива «{table_cfg['name']}» → лист {title} (строки {start_row}–{end_row})..."
                    )
                chunk = ws.get(f"A{start_row}:F{end_row}", value_render_option="FORMATTED_VALUE") or []
                if not chunk:
                    break

                for offset, row in enumerate(chunk):
                    row_num = start_row + offset
                    padded = list(row) + [""] * max(0, 6 - len(row))
                    if row_num == 1 and _is_header_row(padded):
                        continue

                    org_raw = padded[0].strip()
                    cart = _clean_num_str(padded[1])
                    num = _clean_num_str(padded[2])
                    work = padded[3].strip()
                    master = padded[4].strip()
                    date_raw = padded[5].strip()

                    if org_raw:
                        last_org = org_raw
                    if date_raw:
                        last_date = date_raw

                    if not (cart or num or work):
                        continue

                    all_records.append(
                        {
                            "row_num": row_num,
                            "org": org_raw or last_org,
                            "cartridge": cart,
                            "number": num,
                            "work": work,
                            "master": master,
                            "date_str": date_raw or last_date,
                            "wear": 0,
                            "comment": "",
                            "billed": False,
                            "details_json": "",
                            "is_inkjet": False,
                        }
                    )

                if end_row >= max_rows:
                    break
                start_row = end_row + 1

            loaded = cache_db.replace_sheet_records(
                file_id=table_cfg["spreadsheet_id"],
                file_name=table_cfg["name"],
                sheet_name=title,
                is_archive=True,
                records=all_records,
            )
            total_loaded += loaded

        return total_loaded

    def _ensure_settings_sheet(self, sh: gspread.Spreadsheet) -> gspread.Worksheet:
        try:
            ws = sh.worksheet("Настройки")
        except gspread.WorksheetNotFound:
            ws = sh.add_worksheet(title="Настройки", rows=50, cols=4)
            default_rows = [
                ["Ключ", "Значение"],
                ["next_number", str(self.config.get("counter_start", 38082))],
                ["toners", json.dumps(self.config.get("toners", []), ensure_ascii=False)],
                ["repair_parts", json.dumps(self.config.get("repair_parts", []), ensure_ascii=False)],
                ["inkjet_parts", json.dumps(self.config.get("inkjet_parts", []), ensure_ascii=False)],
                ["masters", json.dumps(self.config.get("masters", []), ensure_ascii=False)],
            ]
            ws.update(range_name="A1:B6", values=default_rows, value_input_option="USER_ENTERED")
        return ws

    def _read_settings_map(self, ws: gspread.Worksheet) -> Dict[str, Tuple[int, str]]:
        values = ws.get("A1:B50", value_render_option="FORMATTED_VALUE") or []
        result: Dict[str, Tuple[int, str]] = {}
        for idx, row in enumerate(values, start=1):
            if len(row) >= 1 and row[0].strip():
                key = row[0].strip()
                val = row[1].strip() if len(row) >= 2 else ""
                result[key] = (idx, val)
        return result

    def get_and_increment_counter(self, main_table: Dict[str, Any]) -> str:
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        ws = self._ensure_settings_sheet(sh)
        smap = self._read_settings_map(ws)
        default_start = int(self.config.get("counter_start", 38082))

        if "next_number" in smap:
            row_idx, raw_val = smap["next_number"]
            try:
                current_num = int(re.sub(r"\D", "", raw_val) or default_start)
            except ValueError:
                current_num = default_start
            ws.update_cell(row_idx, 2, str(current_num + 1))
        else:
            current_num = default_start
            ws.append_row(["next_number", str(current_num + 1)], value_input_option="USER_ENTERED")

        self.config.set("counter_start", current_num + 1)
        return str(current_num)

    def set_counter_value(self, main_table: Dict[str, Any], new_value: int) -> None:
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        ws = self._ensure_settings_sheet(sh)
        smap = self._read_settings_map(ws)
        if "next_number" in smap:
            row_idx, _ = smap["next_number"]
            ws.update_cell(row_idx, 2, str(new_value))
        else:
            ws.append_row(["next_number", str(new_value)], value_input_option="USER_ENTERED")
        self.config.set("counter_start", int(new_value))

    def sync_shared_lists(self, main_table: Dict[str, Any], push_local: bool = False) -> None:
        sh = self.open_spreadsheet(main_table["spreadsheet_id"])
        ws = self._ensure_settings_sheet(sh)
        smap = self._read_settings_map(ws)

        for key in ("toners", "repair_parts", "inkjet_parts", "masters"):
            local_list: List[str] = list(self.config.get(key) or [])
            remote_list: List[str] = []
            if key in smap:
                try:
                    parsed = json.loads(smap[key][1])
                    if isinstance(parsed, list):
                        remote_list = [str(x).strip() for x in parsed if str(x).strip()]
                except Exception:
                    remote_list = []

            merged: List[str] = []
            seen = set()
            source_order = (local_list + remote_list) if push_local else (remote_list + local_list)
            for item in source_order:
                if item.lower() not in seen:
                    seen.add(item.lower())
                    merged.append(item)

            if merged != local_list:
                self.config.set(key, merged)

            if merged != remote_list or key not in smap:
                payload = json.dumps(merged, ensure_ascii=False)
                if key in smap:
                    ws.update_cell(smap[key][0], 2, payload)
                else:
                    ws.append_row([key, payload], value_input_option="USER_ENTERED")

        if "next_number" in smap:
            try:
                num = int(re.sub(r"\D", "", smap["next_number"][1]))
                self.config.set("counter_start", num)
            except Exception:
                pass

    def append_work_record(
        self,
        table_cfg: Dict[str, Any],
        record: Dict[str, Any],
        active_year: str = "2027",
    ) -> int:
        sh = self.open_spreadsheet(table_cfg["spreadsheet_id"])
        ws = self.ensure_active_sheet(sh, active_year)

        row_values = [
            record.get("org", ""),
            record.get("cartridge", ""),
            record.get("number", ""),
            record.get("work", ""),
            record.get("master", ""),
            record.get("date_str", ""),
            str(record.get("wear") or "") if record.get("wear") else "",
            record.get("comment", ""),
            "Да" if record.get("billed") else "",
            record.get("details_json", ""),
        ]

        resp = ws.append_row(row_values, value_input_option="USER_ENTERED", table_range="A1:J1")
        row_num = 0
        try:
            updated_range = resp.get("updates", {}).get("updatedRange", "")
            m = re.search(r"![A-Z]+(\d+)", updated_range)
            if m:
                row_num = int(m.group(1))
        except Exception:
            row_num = 0
        return row_num
