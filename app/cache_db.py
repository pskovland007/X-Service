import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.paths import get_db_path


class CacheDB:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or get_db_path()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=20.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_id TEXT NOT NULL,
                    file_name TEXT NOT NULL,
                    sheet_name TEXT NOT NULL,
                    row_num INTEGER NOT NULL,
                    is_archive INTEGER NOT NULL DEFAULT 0,
                    org TEXT NOT NULL DEFAULT '',
                    org_lower TEXT NOT NULL DEFAULT '',
                    cartridge TEXT NOT NULL DEFAULT '',
                    cartridge_lower TEXT NOT NULL DEFAULT '',
                    number TEXT NOT NULL DEFAULT '',
                    work TEXT NOT NULL DEFAULT '',
                    work_lower TEXT NOT NULL DEFAULT '',
                    master TEXT NOT NULL DEFAULT '',
                    date_str TEXT NOT NULL DEFAULT '',
                    wear INTEGER NOT NULL DEFAULT 0,
                    comment TEXT NOT NULL DEFAULT '',
                    comment_lower TEXT NOT NULL DEFAULT '',
                    billed INTEGER NOT NULL DEFAULT 0,
                    details_json TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_records_number ON records(number);
                CREATE INDEX IF NOT EXISTS idx_records_org ON records(org_lower);
                CREATE INDEX IF NOT EXISTS idx_records_cartridge ON records(cartridge_lower);
                CREATE INDEX IF NOT EXISTS idx_records_file_sheet ON records(file_id, sheet_name);

                CREATE TABLE IF NOT EXISTS sync_meta (
                    file_id TEXT NOT NULL,
                    sheet_name TEXT NOT NULL,
                    is_archive INTEGER NOT NULL DEFAULT 0,
                    row_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (file_id, sheet_name)
                );

                CREATE TABLE IF NOT EXISTS catalog_orgs (
                    org TEXT PRIMARY KEY,
                    org_lower TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS catalog_models (
                    model TEXT PRIMARY KEY,
                    model_lower TEXT NOT NULL,
                    is_inkjet INTEGER NOT NULL DEFAULT 0
                );
                """
            )

    def replace_sheet_records(
        self,
        file_id: str,
        file_name: str,
        sheet_name: str,
        is_archive: bool,
        records: List[Dict[str, Any]],
    ) -> int:
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        rows_to_insert = []
        orgs_set = set()
        models_map: Dict[str, int] = {}

        for r in records:
            org = str(r.get("org", "")).strip()
            cart = str(r.get("cartridge", "")).strip()
            num = str(r.get("number", "")).strip()
            work = str(r.get("work", "")).strip()
            master = str(r.get("master", "")).strip()
            date_str = str(r.get("date_str", "")).strip()
            wear = int(r.get("wear") or 0)
            comment = str(r.get("comment", "")).strip()
            billed = 1 if r.get("billed") else 0
            details_json = str(r.get("details_json", "")).strip()
            row_num = int(r.get("row_num") or 0)

            rows_to_insert.append(
                (
                    file_id,
                    file_name,
                    sheet_name,
                    row_num,
                    1 if is_archive else 0,
                    org,
                    org.lower(),
                    cart,
                    cart.lower(),
                    num,
                    work,
                    work.lower(),
                    master,
                    date_str,
                    wear,
                    comment,
                    comment.lower(),
                    billed,
                    details_json,
                )
            )
            if org:
                orgs_set.add(org)
            if cart:
                is_ink = 1 if r.get("is_inkjet") else 0
                if cart not in models_map or is_ink == 1:
                    models_map[cart] = is_ink

        with self._connect() as conn:
            conn.execute(
                "DELETE FROM records WHERE file_id = ? AND sheet_name = ?",
                (file_id, sheet_name),
            )
            if rows_to_insert:
                conn.executemany(
                    """
                    INSERT INTO records (
                        file_id, file_name, sheet_name, row_num, is_archive,
                        org, org_lower, cartridge, cartridge_lower, number,
                        work, work_lower, master, date_str, wear,
                        comment, comment_lower, billed, details_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows_to_insert,
                )

            conn.execute(
                """
                INSERT INTO sync_meta (file_id, sheet_name, is_archive, row_count, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(file_id, sheet_name) DO UPDATE SET
                    is_archive = excluded.is_archive,
                    row_count = excluded.row_count,
                    updated_at = excluded.updated_at
                """,
                (file_id, sheet_name, 1 if is_archive else 0, len(rows_to_insert), now_str),
            )

            if orgs_set:
                conn.executemany(
                    "INSERT OR IGNORE INTO catalog_orgs (org, org_lower) VALUES (?, ?)",
                    [(o, o.lower()) for o in orgs_set],
                )
            if models_map:
                conn.executemany(
                    """
                    INSERT INTO catalog_models (model, model_lower, is_inkjet)
                    VALUES (?, ?, ?)
                    ON CONFLICT(model) DO UPDATE SET
                        is_inkjet = CASE WHEN excluded.is_inkjet = 1 THEN 1 ELSE catalog_models.is_inkjet END
                    """,
                    [(m, m.lower(), ink) for m, ink in models_map.items()],
                )

        return len(rows_to_insert)

    def append_single_record(self, rec: Dict[str, Any]) -> None:
        org = str(rec.get("org", "")).strip()
        cart = str(rec.get("cartridge", "")).strip()
        num = str(rec.get("number", "")).strip()
        work = str(rec.get("work", "")).strip()
        master = str(rec.get("master", "")).strip()
        date_str = str(rec.get("date_str", "")).strip()
        wear = int(rec.get("wear") or 0)
        comment = str(rec.get("comment", "")).strip()
        billed = 1 if rec.get("billed") else 0
        details_json = str(rec.get("details_json", "")).strip()
        is_inkjet = 1 if rec.get("is_inkjet") else 0

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO records (
                    file_id, file_name, sheet_name, row_num, is_archive,
                    org, org_lower, cartridge, cartridge_lower, number,
                    work, work_lower, master, date_str, wear,
                    comment, comment_lower, billed, details_json
                ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec["file_id"],
                    rec["file_name"],
                    rec["sheet_name"],
                    int(rec.get("row_num") or 0),
                    org,
                    org.lower(),
                    cart,
                    cart.lower(),
                    num,
                    work,
                    work.lower(),
                    master,
                    date_str,
                    wear,
                    comment,
                    comment.lower(),
                    billed,
                    details_json,
                ),
            )
            if org:
                conn.execute(
                    "INSERT OR IGNORE INTO catalog_orgs (org, org_lower) VALUES (?, ?)",
                    (org, org.lower()),
                )
            if cart:
                conn.execute(
                    """
                    INSERT INTO catalog_models (model, model_lower, is_inkjet)
                    VALUES (?, ?, ?)
                    ON CONFLICT(model) DO UPDATE SET
                        is_inkjet = CASE WHEN excluded.is_inkjet = 1 THEN 1 ELSE catalog_models.is_inkjet END
                    """,
                    (cart, cart.lower(), is_inkjet),
                )

    def is_archive_synced(self, file_id: str, sheet_name: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT row_count FROM sync_meta WHERE file_id = ? AND sheet_name = ? AND is_archive = 1",
                (file_id, sheet_name),
            ).fetchone()
            return row is not None

    def get_distinct_sheets(self) -> List[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT sheet_name FROM records ORDER BY sheet_name DESC"
            ).fetchall()
            return [r["sheet_name"] for r in rows]

    def get_sheet_records(
        self, file_id: str, sheet_name: str, query: str = "", limit: int = 3000
    ) -> List[Dict[str, Any]]:
        q = (query or "").strip().lower()
        params: List[Any] = [file_id, sheet_name]
        where = "file_id = ? AND sheet_name = ?"
        if q:
            like = f"%{q}%"
            where += (
                " AND (number LIKE ? OR org_lower LIKE ? OR cartridge_lower LIKE ?"
                " OR work_lower LIKE ? OR comment_lower LIKE ?)"
            )
            params.extend([like, like, like, like, like])
        params.append(limit)
        sql = f"SELECT * FROM records WHERE {where} ORDER BY row_num DESC, id DESC LIMIT ?"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def search_records(
        self,
        query: str = "",
        file_id: str = "",
        sheet_name: str = "",
        only_comments: bool = False,
        limit: int = 1000,
    ) -> Tuple[List[Dict[str, Any]], int]:
        q = (query or "").strip()
        q_lower = q.lower()
        clauses = []
        params: List[Any] = []

        if file_id:
            clauses.append("file_id = ?")
            params.append(file_id)
        if sheet_name:
            clauses.append("sheet_name = ?")
            params.append(sheet_name)
        if only_comments:
            clauses.append("comment != ''")

        order_prefix = ""
        order_params: List[Any] = []
        if q_lower:
            like = f"%{q_lower}%"
            clauses.append(
                "(number = ? OR number LIKE ? OR org_lower LIKE ? OR cartridge_lower LIKE ? "
                "OR work_lower LIKE ? OR comment_lower LIKE ?)"
            )
            params.extend([q, like, like, like, like, like])
            if q.isdigit():
                order_prefix = "CASE WHEN number = ? THEN 0 WHEN number LIKE ? THEN 1 ELSE 2 END, "
                order_params = [q, f"{q}%"]

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._connect() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM records {where_sql}", params
            ).fetchone()["cnt"]

            sql = (
                f"SELECT * FROM records {where_sql} "
                f"ORDER BY {order_prefix}is_archive ASC, sheet_name DESC, row_num DESC, id DESC "
                f"LIMIT ?"
            )
            rows = conn.execute(sql, params + order_params + [limit]).fetchall()
            return [dict(r) for r in rows], int(total)

    def find_history_by_number(self, number: str, limit: int = 30) -> List[Dict[str, Any]]:
        num = (number or "").strip()
        if not num:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM records
                WHERE number = ?
                ORDER BY is_archive ASC, sheet_name DESC, row_num DESC, id DESC
                LIMIT ?
                """,
                (num, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_all_orgs(self) -> List[str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT org FROM catalog_orgs ORDER BY org_lower ASC").fetchall()
            return [r["org"] for r in rows]

    def get_all_models(self) -> List[Tuple[str, int]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT model, is_inkjet FROM catalog_models ORDER BY model_lower ASC"
            ).fetchall()
            return [(r["model"], int(r["is_inkjet"])) for r in rows]

    def get_stats(self) -> Dict[str, Any]:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
            active = conn.execute("SELECT COUNT(*) FROM records WHERE is_archive = 0").fetchone()[0]
            archive = conn.execute("SELECT COUNT(*) FROM records WHERE is_archive = 1").fetchone()[0]
            last_row = conn.execute(
                "SELECT updated_at FROM sync_meta ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            last_sync = last_row["updated_at"] if last_row else "ещё не синхронизировано"
            return {
                "total": int(total),
                "active": int(active),
                "archive": int(archive),
                "last_sync": last_sync,
            }
