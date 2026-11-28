from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QThread, Signal

from app.cache_db import CacheDB
from app.config import AppConfig
from app.paths import get_backups_dir
from app.sheets_api import WEAR_TEXT_MAP


def create_daily_backup_xlsx(
    cache_db: CacheDB,
    active_year: str = "2027",
    force: bool = False,
    keep_days: int = 60,
) -> Optional[Path]:
    """
    Creates a standalone .xlsx backup of ONLY active_year (e.g. 2027) records once per day.
    Returns Path if created, None if already exists today or no records yet.
    """
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    today_str = datetime.now().strftime("%Y-%m-%d")
    backup_dir = get_backups_dir()
    backup_dir.mkdir(parents=True, exist_ok=True)
    out_path = backup_dir / f"X-Service_{active_year}_{today_str}.xlsx"

    if out_path.exists() and not force:
        return None

    grouped = cache_db.get_active_year_records_by_file(active_year)
    if not grouped:
        return None

    wb = openpyxl.Workbook()
    default_ws = wb.active
    wb.remove(default_ws)

    hdr_fill = PatternFill(start_color="145A32", end_color="145A32", fill_type="solid")
    hdr_font = Font(name="Segoe UI", size=10, bold=True, color="FFFFFF")
    cell_font = Font(name="Segoe UI", size=10)
    green_fill = PatternFill(start_color="92D050", end_color="92D050", fill_type="solid")
    thin_side = Side(border_style="thin", color="D5DBDB")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    headers = ["Организация", "Картридж", "№", "Вып. работа", "Сотрудник", "Дата", "Износ", "Комментарий", "Счёт"]
    col_widths = [30, 22, 12, 34, 14, 13, 12, 28, 10]

    for fname, rows in grouped.items():
        safe_title = "".join(ch for ch in fname if ch not in r'[]:*?/\\')[:31] or "Журнал"
        ws = wb.create_sheet(title=safe_title)
        ws.append(headers)
        ws.freeze_panes = "A2"

        for col_idx, width in enumerate(col_widths, start=1):
            c = ws.cell(row=1, column=col_idx)
            c.fill = hdr_fill
            c.font = hdr_font
            c.alignment = Alignment(horizontal="center", vertical="center")
            ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = width

        last_date = ""
        for r_idx, rec in enumerate(rows, start=2):
            d_str = str(rec.get("date_str") or "")
            disp_date = "" if (d_str and d_str == last_date) else d_str
            if d_str:
                last_date = d_str

            wear_txt = WEAR_TEXT_MAP.get(int(rec.get("wear") or 0), "")
            billed_txt = "Да" if rec.get("billed") else ""

            row_vals = [
                rec.get("org", ""),
                rec.get("cartridge", ""),
                rec.get("number", ""),
                rec.get("work", ""),
                rec.get("master", ""),
                disp_date,
                wear_txt,
                rec.get("comment", ""),
                billed_txt,
            ]
            ws.append(row_vals)
            for c_idx in range(1, len(headers) + 1):
                cell = ws.cell(row=r_idx, column=c_idx)
                cell.font = cell_font
                cell.border = cell_border
                if c_idx == 1 and rec.get("billed"):
                    cell.fill = green_fill

    wb.save(str(out_path))

    # Clean up old backups beyond keep_days
    cutoff = datetime.now() - timedelta(days=keep_days)
    for old_f in backup_dir.glob(f"X-Service_{active_year}_*.xlsx"):
        try:
            mtime = datetime.fromtimestamp(old_f.stat().st_mtime)
            if mtime < cutoff and old_f != out_path:
                old_f.unlink(missing_ok=True)
        except Exception:
            pass

    return out_path


class DailyBackupThread(QThread):
    backup_created = Signal(str)

    def __init__(self, cache_db: CacheDB, config: AppConfig, force: bool = False):
        super().__init__()
        self.cache_db = cache_db
        self.config = config
        self.force = force

    def run(self) -> None:
        try:
            active_year = str(self.config.get("active_year", "2027"))
            path = create_daily_backup_xlsx(self.cache_db, active_year=active_year, force=self.force)
            if path:
                self.config.set("last_backup_date", datetime.now().strftime("%d.%m.%Y"))
                self.backup_created.emit(str(path))
        except Exception:
            return
