from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QThread, Signal

from app.cache_db import CacheDB
from app.config import AppConfig
from app.paths import get_backups_dir, get_config_path, get_db_path


def _safe_sheet_title(raw: str, used: set) -> str:
    clean = re.sub(r"[\\/*?:\[\]]+", "_", str(raw or "Лист")).strip() or "Лист"
    base = clean[:28]
    cand = base
    idx = 2
    while cand.lower() in used:
        cand = f"{base[:24]}_{idx}"
        idx += 1
    used.add(cand.lower())
    return cand


def create_daily_backup_xlsx(
    cache_db: CacheDB,
    active_year: str = "2027",
    force: bool = False,
    printers_active_sheet: str = "",
    computers_active_sheet: str = "",
) -> Optional[Path]:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    prn_sheet = str(printers_active_sheet or active_year or "Принтеры").strip()
    comp_sheet = str(computers_active_sheet or "Компьютеры").strip()

    by_file = cache_db.get_active_year_records_by_file(active_year)
    prn_rows = cache_db.get_active_year_printer_records(prn_sheet)
    comp_rows = cache_db.get_active_year_computer_records(comp_sheet)
    typo_rows = cache_db.get_typo_orders(include_deleted=False, limit=1000)

    if not by_file and not prn_rows and not comp_rows and not typo_rows:
        return None

    bkp_dir = get_backups_dir()
    bkp_dir.mkdir(parents=True, exist_ok=True)
    today_tag = datetime.now().strftime("%Y-%m-%d")
    out_path = bkp_dir / f"X-Service_backup_{today_tag}.xlsx"
    if not force and out_path.exists():
        return out_path

    wb = Workbook()
    default_ws = wb.active
    used_titles = set()
    first_sheet_used = False

    hdr_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    hdr_fill = PatternFill(start_color="145A32", end_color="145A32", fill_type="solid")
    hdr_align = Alignment(horizontal="center", vertical="center")

    def _new_sheet(title: str, headers: List[str]):
        nonlocal first_sheet_used
        safe_t = _safe_sheet_title(title, used_titles)
        if not first_sheet_used:
            ws = default_ws
            ws.title = safe_t
            first_sheet_used = True
        else:
            ws = wb.create_sheet(title=safe_t)
        ws.append(headers)
        for col_i in range(1, len(headers) + 1):
            c = ws.cell(row=1, column=col_i)
            c.font = hdr_font
            c.fill = hdr_fill
            c.alignment = hdr_align
        return ws

    for fname, recs in by_file.items():
        ws = _new_sheet(
            f"Картр_{fname}",
            ["Организация", "Картридж", "№", "Вып. работа", "Сотрудник", "Дата", "Счёт", "Комментарий"],
        )
        for r in recs:
            ws.append(
                [
                    str(r.get("org") or ""),
                    str(r.get("cartridge") or ""),
                    str(r.get("number") or ""),
                    str(r.get("work") or ""),
                    str(r.get("master") or ""),
                    str(r.get("date_str") or ""),
                    "Да" if r.get("billed") else "",
                    str(r.get("comment") or ""),
                ]
            )

    if prn_rows:
        ws_p = _new_sheet(
            f"Принтеры_{prn_sheet}",
            ["Клиент", "Квитанция", "Принтер-Копир", "S/n", "Счётчик", "Вып. работа", "Дата", "Мастер", "Стоимость", "Комментарий"],
        )
        for r in prn_rows:
            ws_p.append(
                [
                    str(r.get("client") or ""),
                    str(r.get("receipt") or ""),
                    str(r.get("device") or ""),
                    str(r.get("serial") or ""),
                    str(r.get("counter") or ""),
                    str(r.get("work") or ""),
                    str(r.get("date_str") or ""),
                    str(r.get("master") or ""),
                    str(r.get("cost") or ""),
                    str(r.get("comment") or ""),
                ]
            )

    if comp_rows:
        ws_c = _new_sheet(
            f"Компьютеры_{comp_sheet}",
            [
                "Клиент", "Квитанция", "Тип", "Устройство", "S/n", "Вып. работа",
                "Дата", "Мастер", "2-й мастер", "Отдать 2-му", "Итого", "Наша выручка", "Комментарий",
            ],
        )
        for r in comp_rows:
            ws_c.append(
                [
                    str(r.get("client") or ""),
                    str(r.get("receipt") or ""),
                    str(r.get("dev_type") or ""),
                    str(r.get("device") or ""),
                    str(r.get("serial") or ""),
                    str(r.get("work") or ""),
                    str(r.get("date_str") or ""),
                    str(r.get("master") or ""),
                    str(r.get("ext_master") or ""),
                    int(r.get("ext_payout") or 0) or "",
                    str(r.get("cost") or ""),
                    int(r.get("our_revenue") or 0) or "",
                    str(r.get("comment") or ""),
                ]
            )

    if typo_rows:
        from app.typo_data import TYPO_STATUS_LABELS, calc_order_total, format_order_works_summary, parse_json_list

        ws_t = _new_sheet(
            "Типография",
            ["№", "Клиент", "Телефон", "Срочно", "Статус", "Состав работ", "Сумма", "Принял", "Дата", "Комментарий"],
        )
        for o in typo_rows:
            items = parse_json_list(o.get("items_json"))
            st_lbl = TYPO_STATUS_LABELS.get(str(o.get("status") or "new"), "Новый")
            ws_t.append(
                [
                    int(o.get("order_num") or 0),
                    str(o.get("client") or ""),
                    str(o.get("phone") or ""),
                    "Да" if o.get("urgent") else "",
                    st_lbl,
                    format_order_works_summary(items, max_items=10),
                    calc_order_total(items),
                    str(o.get("created_by_name") or ""),
                    str(o.get("created_at") or ""),
                    str(o.get("comment") or ""),
                ]
            )

    wb.save(str(out_path))
    return out_path


def create_full_snapshot_zip(
    cache_db: CacheDB,
    config: AppConfig,
    force: bool = False,
    keep_days: int = 14,
) -> Optional[Path]:
    bkp_dir = get_backups_dir()
    bkp_dir.mkdir(parents=True, exist_ok=True)
    today_tag = datetime.now().strftime("%Y-%m-%d")
    zip_path = bkp_dir / f"X-Service_snapshot_{today_tag}.zip"
    if not force and zip_path.exists():
        return zip_path

    tmp_db = bkp_dir / f".snapshot_tmp_{os.getpid()}.db"
    tmp_zip = bkp_dir / f".snapshot_tmp_{os.getpid()}.zip"
    try:
        src_conn = sqlite3.connect(str(cache_db.db_path), timeout=20.0)
        dst_conn = sqlite3.connect(str(tmp_db))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        cfg_path = get_config_path()
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(tmp_db, "cache.db")
            if cfg_path.is_file():
                zf.write(cfg_path, "config.json")
            meta = {
                "created_at": datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
                "active_year": str(config.get("active_year", "2027")),
            }
            zf.writestr("snapshot_meta.json", json.dumps(meta, ensure_ascii=False, indent=2))

        os.replace(str(tmp_zip), str(zip_path))

        snaps = sorted(bkp_dir.glob("X-Service_snapshot_*.zip"), reverse=True)
        for old_s in snaps[max(3, int(keep_days)):]:
            try:
                old_s.unlink()
            except Exception:
                pass
        return zip_path
    finally:
        for p in (tmp_db, tmp_zip):
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass


def restore_from_snapshot_zip(zip_path: Path) -> Tuple[bool, str]:
    zp = Path(zip_path)
    if not zp.is_file():
        return False, "Выбранный файл бэкапа не найден."
    try:
        with zipfile.ZipFile(zp, "r") as zf:
            names = set(zf.namelist())
            if "cache.db" not in names:
                return False, "В этом архиве нет файла базы данных cache.db."
            db_bytes = zf.read("cache.db")
            cfg_bytes = zf.read("config.json") if "config.json" in names else None
    except Exception as exc:
        return False, f"Не удалось прочитать архив бэкапа: {exc}"

    if not db_bytes.startswith(b"SQLite format 3"):
        return False, "Файл cache.db внутри архива повреждён."

    db_target = get_db_path()
    cfg_target = get_config_path()
    try:
        if db_target.is_file():
            shutil.copy2(db_target, db_target.with_suffix(".db.pre_restore"))
        if cfg_bytes is not None and cfg_target.is_file():
            shutil.copy2(cfg_target, cfg_target.with_suffix(".json.pre_restore"))

        for suffix in ("-wal", "-shm"):
            side = Path(str(db_target) + suffix)
            if side.exists():
                try:
                    side.unlink()
                except Exception:
                    pass

        tmp_db = db_target.with_suffix(".db.restoring")
        tmp_db.write_bytes(db_bytes)
        os.replace(str(tmp_db), str(db_target))

        if cfg_bytes is not None:
            tmp_cfg = cfg_target.with_suffix(".json.restoring")
            tmp_cfg.write_bytes(cfg_bytes)
            os.replace(str(tmp_cfg), str(cfg_target))
        return True, "Данные успешно восстановлены из резервной копии."
    except Exception as exc:
        return False, f"Ошибка восстановления файлов: {exc}"


class DailyBackupThread(QThread):
    backup_created = Signal(str)

    def __init__(self, cache_db: CacheDB, config: AppConfig, force: bool = False):
        super().__init__()
        self.cache_db = cache_db
        self.config = config
        self.force = force

    def run(self) -> None:
        try:
            today = datetime.now().strftime("%Y-%m-%d")
            last_date = str(self.config.get("last_backup_date") or "")
            if not self.force and last_date == today:
                return
            active_year = str(self.config.get("active_year", "2027"))
            prn_sh = self.config.get_printers_active_sheet()
            comp_sh = self.config.get_computers_active_sheet()
            xlsx_path = create_daily_backup_xlsx(
                self.cache_db,
                active_year=active_year,
                force=self.force,
                printers_active_sheet=prn_sh,
                computers_active_sheet=comp_sh,
            )
            snap_path = create_full_snapshot_zip(self.cache_db, self.config, force=self.force)
            if xlsx_path or snap_path:
                self.config.set("last_backup_date", today)
                shown = str(xlsx_path or snap_path)
                self.backup_created.emit(shown)
        except Exception:
            pass
