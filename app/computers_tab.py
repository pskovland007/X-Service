import re
from datetime import datetime
from html import escape
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import (
    QAbstractTableModel,
    QDate,
    QEvent,
    QMarginsF,
    QModelIndex,
    QPoint,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QAction, QBrush, QColor, QFont, QPageLayout, QTextDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTableView,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import OFFLINE_ROW_BASE, CacheDB, is_individual_client, make_tech_mark_key
from app.config import AppConfig
from app.date_utils import date_sort_key, normalize_date_str
from app.employee_tab import _norm_org_key, resolve_ctrl_shortcut_key
from app.printers_tab import (
    ROLE_UNFINISHED,
    WorkCellAccentDelegate,
    compute_printer_row_total,
    evaluate_cost_sum,
    extract_prices_from_work_text,
    format_rub_int,
)
from app.table_prefs import DENSITY_ROW_HEIGHT
from app.table_settings_dialog import TableSettingsDialog
from app.themes import get_theme_palette
from app.widgets import (
    FL_DISPLAY,
    ROLE_CLIENT_GROUP_PARITY,
    ROLE_COMMENT,
    ROLE_DAY_HEADER,
    ROLE_DAY_HEADER_COUNT,
    ROLE_IS_BILLED,
    ROLE_IS_END_CLIENT,
    ROLE_IS_NEW_CLIENT,
    ROLE_IS_NEW_DAY,
    ROLE_PENDING,
    ArrowTabNavigator,
    CalendarJumpButton,
    LiveSearchBox,
    PrinterWorksPopupButton,
    StyledTableDelegate,
    UnifiedDatePicker,
    UnifiedSelectBox,
    format_russian_day_banner,
    make_toolbar_gear_button,
    parse_flexible_date,
    setup_persistent_header,
)

COMPUTER_DEVICE_TYPES = [
    "Ноутбук",
    "Системный блок",
    "Моноблок",
    "Монитор",
    "ИБП",
    "Проектор",
    "Сетевое оборудование",
    "Прочая электроника",
]


def _fmt_rub_short(val: int) -> str:
    n = int(val or 0)
    if n <= 0:
        return ""
    return f"{n:,} ₽".replace(",", " ")


def build_computers_print_html(rows: List[Dict[str, Any]], title: str = "Журнал ремонта ПК и электроники") -> str:
    today_str = datetime.now().strftime("%d.%m.%Y %H:%M")
    body_rows = []
    sum_total = 0
    sum_payout = 0
    sum_our = 0
    for idx, r in enumerate(rows, start=1):
        cl = escape(FL_DISPLAY if is_individual_client(str(r.get("client") or "")) else str(r.get("client") or ""))
        rc = escape(str(r.get("receipt") or ""))
        dt = escape(str(r.get("dev_type") or ""))
        dv = escape(str(r.get("device") or ""))
        sn = escape(str(r.get("serial") or ""))
        wk = escape(str(r.get("work") or ""))
        ds = escape(str(r.get("date_str") or ""))
        ms = escape(str(r.get("master") or ""))
        em = escape(str(r.get("ext_master") or ""))
        ep = max(0, int(r.get("ext_payout") or 0))
        tot = int(r.get("total_rub") or 0) or compute_printer_row_total(str(r.get("work") or ""), str(r.get("cost") or ""))[0]
        our = int(r.get("our_revenue") or 0) if int(r.get("our_revenue") or 0) > 0 else (max(0, tot - ep) if tot > 0 else 0)
        cm = escape(str(r.get("comment") or ""))
        sum_total += tot
        sum_payout += ep
        sum_our += our
        ext_col = f"{em} ({_fmt_rub_short(ep)})" if (em and ep > 0) else (em or "—")
        tot_s = _fmt_rub_short(tot) or escape(str(r.get("cost") or ""))
        our_s = _fmt_rub_short(our)
        bg = "#FBF7F0" if idx % 2 == 0 else "#FFFFFF"
        if r.get("billed"):
            bg = "#E8F8E8"
        body_rows.append(
            f"<tr style='background:{bg};'>"
            f"<td style='text-align:center;'>{idx}</td>"
            f"<td><b>{cl}</b></td>"
            f"<td style='text-align:center;'>{rc}</td>"
            f"<td>{dt}</td>"
            f"<td>{dv}</td>"
            f"<td style='font-family:Consolas,monospace;'>{sn}</td>"
            f"<td>{wk}</td>"
            f"<td style='text-align:center;'>{ds}</td>"
            f"<td>{ms}</td>"
            f"<td>{ext_col}</td>"
            f"<td style='text-align:right;'><b>{tot_s}</b></td>"
            f"<td style='text-align:right;color:#145A32;'><b>{our_s}</b></td>"
            f"<td>{cm}</td>"
            f"</tr>"
        )
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
body {{ font-family: 'Segoe UI', Arial, sans-serif; font-size: 8.5pt; color: #1C2833; margin: 0; }}
h2 {{ margin: 0 0 4px 0; color: #7E5109; font-size: 13pt; }}
.sub {{ color: #566573; font-size: 8.5pt; margin-bottom: 10px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 8pt; }}
th {{ background: #935116; color: #FFFFFF; padding: 5px 4px; border: 1px solid #B9770E; text-align: left; }}
td {{ padding: 4px; border: 1px solid #E5D4C0; vertical-align: top; }}
.summary {{ margin-top: 10px; font-weight: 700; color: #1C2833; font-size: 9pt; }}
</style></head><body>
<h2>{escape(title)}</h2>
<div class="sub">Сформировано: {today_str}  •  Записей: {len(rows)}</div>
<table>
<thead><tr>
<th style='width:24px;'>№</th><th>Клиент</th><th>Квит.</th><th>Тип</th><th>Устройство</th>
<th>S/n</th><th>Выполненные работы</th><th>Дата</th><th>Мастер</th>
<th>2-й мастер / отдать</th><th style='text-align:right;'>Итого</th><th style='text-align:right;'>Наша выручка</th><th>Комментарий</th>
</tr></thead>
<tbody>{''.join(body_rows)}</tbody>
</table>
<div class="summary">
Итого по выборке: {_fmt_rub_short(sum_total) or '0 ₽'}  |  Выплаты 2-му мастеру: {_fmt_rub_short(sum_payout) or '0 ₽'}  |  Наша выручка: {_fmt_rub_short(sum_our) or '0 ₽'}
</div>
</body></html>"""


class ComputerPrintPreviewDialog(QDialog):
    def __init__(self, rows: List[Dict[str, Any]], title: str = "Ремонт ПК и электроники", parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Печать / PDF — {title}")
        self.resize(1020, 700)
        self._html = build_computers_print_html(rows, title=title)
        self._default_name = f"Компьютеры_{datetime.now().strftime('%Y-%m-%d')}.pdf"

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        bar = QHBoxLayout()
        btn_print = QPushButton("Печать...")
        btn_print.setObjectName("PrimaryBtn")
        btn_print.clicked.connect(self._print_now)
        btn_pdf = QPushButton("Сохранить PDF...")
        btn_pdf.clicked.connect(self._save_pdf)
        btn_close = QPushButton("Закрыть")
        btn_close.clicked.connect(self.reject)
        bar.addWidget(btn_print)
        bar.addWidget(btn_pdf)
        bar.addStretch(1)
        bar.addWidget(btn_close)
        lay.addLayout(bar)

        self.viewer = QTextBrowser()
        self.viewer.setHtml(self._html)
        lay.addWidget(self.viewer, 1)

    @staticmethod
    def _configure_printer(printer: QPrinter) -> None:
        try:
            printer.setPageOrientation(QPageLayout.Orientation.Landscape)
            printer.setPageMargins(QMarginsF(8, 8, 8, 8), QPageLayout.Unit.Millimeter)
        except Exception:
            pass

    def _print_now(self) -> None:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        self._configure_printer(printer)
        dlg = QPrintDialog(printer, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            doc = QTextDocument()
            doc.setHtml(self._html)
            doc.print_(printer)

    def _save_pdf(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить PDF", self._default_name, "PDF (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(path)
        self._configure_printer(printer)
        doc = QTextDocument()
        doc.setHtml(self._html)
        doc.print_(printer)
        QMessageBox.information(self, "PDF сохранён", f"Файл сохранён:\n{path}")


def _make_computer_fingerprint(rec: Dict[str, Any]) -> Dict[str, str]:
    return {
        "client": str(rec.get("client") or "").strip(),
        "device": str(rec.get("device") or "").strip(),
        "serial": str(rec.get("serial") or "").strip(),
        "work": str(rec.get("work") or "").strip(),
        "date_str": normalize_date_str(str(rec.get("date_str") or "")),
    }


class ComputerInfoDialog(QDialog):
    record_edited = Signal(dict)
    delete_requested = Signal(dict)
    show_serial_history_requested = Signal(str)

    def __init__(
        self,
        record: Dict[str, Any],
        config: AppConfig,
        cache_db: CacheDB,
        can_edit: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self.record = dict(record)
        self.config = config
        self.cache_db = cache_db
        self.can_edit = bool(can_edit) and not bool(record.get("is_archive"))

        self.setWindowTitle("Карточка ремонта ПК и электроники")
        self.resize(620, 560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_view_page())
        if self.can_edit:
            self.stack.addWidget(self._build_edit_page())
        lay.addWidget(self.stack, 1)

    @staticmethod
    def _val_lbl(html: str, wrap: bool = False) -> QLabel:
        lb = QLabel(html)
        lb.setWordWrap(wrap)
        lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return lb

    def _build_view_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        rec = self.record
        cl_raw = str(rec.get("client") or "")
        cl_disp = FL_DISPLAY if is_individual_client(cl_raw) else (cl_raw or "—")
        sn = str(rec.get("serial") or "").strip()
        ep = max(0, int(rec.get("ext_payout") or 0))
        tot = int(rec.get("total_rub") or 0) or compute_printer_row_total(str(rec.get("work") or ""), str(rec.get("cost") or ""))[0]
        our = max(0, tot - ep) if tot > 0 else 0

        form = QFormLayout()
        form.setSpacing(7)
        form.addRow("Лист:", self._val_lbl(f"<b>{escape(str(rec.get('sheet_name') or '—'))}</b>"))
        form.addRow("Клиент:", self._val_lbl(f"<b>{escape(cl_disp)}</b>"))
        form.addRow("Квитанция:", self._val_lbl(escape(str(rec.get("receipt") or "—"))))
        form.addRow("Тип:", self._val_lbl(escape(str(rec.get("dev_type") or "—"))))
        form.addRow("Устройство:", self._val_lbl(f"<b>{escape(str(rec.get('device') or '—'))}</b>", wrap=True))
        form.addRow("S/n:", self._val_lbl(f"<code>{escape(sn or '—')}</code>"))
        form.addRow("Вып. работа:", self._val_lbl(escape(str(rec.get("work") or "—")), wrap=True))
        form.addRow("Дата:", self._val_lbl(escape(str(rec.get("date_str") or "—"))))
        form.addRow("Мастер:", self._val_lbl(escape(str(rec.get("master") or "—"))))
        ext_m = str(rec.get("ext_master") or "").strip()
        if ext_m or ep > 0:
            form.addRow(
                "2-й мастер:",
                self._val_lbl(
                    f"<b>{escape(ext_m or '—')}</b>  •  Отдать: <b style='color:#C0392B;'>{_fmt_rub_short(ep) or '0 ₽'}</b>"
                ),
            )
        form.addRow("Итого (клиенту):", self._val_lbl(f"<b>{_fmt_rub_short(tot) or escape(str(rec.get('cost') or '—'))}</b>"))
        form.addRow("Наша выручка:", self._val_lbl(f"<b style='color:#145A32;'>{_fmt_rub_short(our) or '—'}</b>"))
        form.addRow("Счёт:", self._val_lbl("<b style='color:#1E8449;'>Выставлен (зелёный)</b>" if rec.get("billed") else "—"))
        form.addRow("Комментарий:", self._val_lbl(escape(str(rec.get("comment") or "—")), wrap=True))
        lay.addLayout(form)

        if sn:
            hist = self.cache_db.find_computer_history_by_serial(sn, limit=8)
            if len(hist) > 1:
                h_lbl = QLabel(f"История по S/n {sn}: найдено обращений — {len(hist)}")
                h_lbl.setStyleSheet("color: #7E5109; font-weight: 600;")
                lay.addWidget(h_lbl)

        lay.addStretch(1)
        btns = QHBoxLayout()
        if sn:
            btn_hist = QPushButton("История по S/n")
            btn_hist.clicked.connect(self._jump_serial_history)
            btns.addWidget(btn_hist)
        if self.can_edit:
            btn_edit = QPushButton("Редактировать")
            btn_edit.setObjectName("PrimaryBtn")
            btn_edit.clicked.connect(lambda: self.stack.setCurrentIndex(1))
            btn_del = QPushButton("Удалить")
            btn_del.setObjectName("DangerBtn")
            btn_del.clicked.connect(self._request_delete)
            btns.addWidget(btn_edit)
            btns.addWidget(btn_del)
        btns.addStretch(1)
        btn_close = QPushButton("Закрыть")
        btn_close.clicked.connect(self.reject)
        btns.addWidget(btn_close)
        lay.addLayout(btns)
        return page

    def _build_edit_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        rec = self.record
        form = QFormLayout()
        form.setSpacing(6)

        self.ed_client = LiveSearchBox(placeholder="Клиент / Физ. лицо")
        self.ed_client.set_items(self.cache_db.get_all_orgs(by_frequency=True), keep_text=False)
        cl_raw = str(rec.get("client") or "")
        self.ed_client.setText(FL_DISPLAY if is_individual_client(cl_raw) else cl_raw)

        self.ed_receipt = QLineEdit(str(rec.get("receipt") or ""))

        self.ed_dev_type = UnifiedSelectBox(min_width=160, accent_hex="#B9770E")
        for t in COMPUTER_DEVICE_TYPES:
            self.ed_dev_type.addItem(t, t)
        cur_t = str(rec.get("dev_type") or "").strip()
        if cur_t:
            idx_t = self.ed_dev_type.findText(cur_t)
            if idx_t < 0:
                self.ed_dev_type.addItem(cur_t, cur_t)
                idx_t = self.ed_dev_type.count() - 1
            self.ed_dev_type.setCurrentIndex(idx_t)

        self.ed_device = LiveSearchBox(placeholder="Модель устройства")
        self.ed_device.set_items(self.cache_db.get_all_devices(by_frequency=True), keep_text=False)
        self.ed_device.setText(str(rec.get("device") or ""))

        self.ed_serial = QLineEdit(str(rec.get("serial") or ""))
        self.ed_work = QLineEdit(str(rec.get("work") or ""))
        self.ed_work.textEdited.connect(self._on_edit_work_changed)
        self.ed_date = UnifiedDatePicker(accent_hex="#B9770E")
        qd = parse_flexible_date(str(rec.get("date_str") or ""))
        self.ed_date.setDate(qd if qd else QDate.currentDate())

        self.ed_master = UnifiedSelectBox(min_width=140, accent_hex="#B9770E")
        masters = list(self.config.get("masters") or ["Костя", "Дэн"])
        for m in masters:
            self.ed_master.addItem(m, m)
        cur_m = str(rec.get("master") or "").strip()
        if cur_m:
            idx_m = self.ed_master.findText(cur_m)
            if idx_m < 0:
                self.ed_master.addItem(cur_m, cur_m)
                idx_m = self.ed_master.count() - 1
            self.ed_master.setCurrentIndex(idx_m)

        self.ed_ext_master = UnifiedSelectBox(min_width=140, accent_hex="#C0392B")
        self.ed_ext_master.addItem("—", "")
        ext_masters = list(self.config.get("external_masters") or ["Гена"])
        for em in ext_masters:
            self.ed_ext_master.addItem(em, em)
        cur_em = str(rec.get("ext_master") or "").strip()
        if cur_em:
            idx_em = self.ed_ext_master.findText(cur_em)
            if idx_em < 0:
                self.ed_ext_master.addItem(cur_em, cur_em)
                idx_em = self.ed_ext_master.count() - 1
            self.ed_ext_master.setCurrentIndex(idx_em)

        self.ed_ext_payout = QSpinBox()
        self.ed_ext_payout.setRange(0, 9999999)
        self.ed_ext_payout.setSingleStep(500)
        self.ed_ext_payout.setSuffix(" ₽")
        self.ed_ext_payout.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.ed_ext_payout.setValue(min(9_999_999, max(0, int(rec.get("ext_payout") or 0))))

        self.ed_cost = QLineEdit(str(rec.get("cost") or (rec.get("total_rub") or "")))
        self.ed_our_lbl = QLabel("")
        self.ed_our_lbl.setStyleSheet("font-weight: 700; color: #145A32;")
        self.ed_comment = QLineEdit(str(rec.get("comment") or ""))

        self.ed_ext_master.currentIndexChanged.connect(self._sync_edit_payout_state)
        self.ed_ext_payout.valueChanged.connect(self._sync_edit_payout_state)
        self.ed_cost.textChanged.connect(self._sync_edit_payout_state)
        self._sync_edit_payout_state()

        form.addRow("Клиент:", self.ed_client)
        form.addRow("Квитанция:", self.ed_receipt)
        form.addRow("Тип:", self.ed_dev_type)
        form.addRow("Устройство:", self.ed_device)
        form.addRow("S/n:", self.ed_serial)
        form.addRow("Вып. работа:", self.ed_work)
        form.addRow("Дата:", self.ed_date)
        form.addRow("Мастер:", self.ed_master)
        form.addRow("2-й мастер (сторонний):", self.ed_ext_master)
        form.addRow("Отдать 2-му:", self.ed_ext_payout)
        form.addRow("Итого (клиенту):", self.ed_cost)
        form.addRow("Наша выручка:", self.ed_our_lbl)
        form.addRow("Комментарий:", self.ed_comment)
        lay.addLayout(form)

        lay.addStretch(1)
        btns = QHBoxLayout()
        btn_back = QPushButton("Назад")
        btn_back.clicked.connect(lambda: self.stack.setCurrentIndex(0))
        btn_save = QPushButton("Сохранить")
        btn_save.setObjectName("PrimaryBtn")
        btn_save.clicked.connect(self._save_edits)
        btns.addWidget(btn_back)
        btns.addStretch(1)
        btns.addWidget(btn_save)
        lay.addLayout(btns)
        return page

    def _on_edit_work_changed(self, text: str) -> None:
        w_tot, w_unk, w_cnt = extract_prices_from_work_text(text)
        if w_cnt > 0 and (w_tot > 0 or w_unk):
            val_str = (str(w_tot) if w_tot > 0 else "") + ("+?" if w_unk else "")
            if val_str == "+?" or not val_str:
                val_str = "?"
            self.ed_cost.setText(val_str)

    def _sync_edit_payout_state(self) -> None:
        has_ext = bool(str(self.ed_ext_master.currentData() or "").strip())
        self.ed_ext_payout.setEnabled(has_ext)
        if not has_ext and self.ed_ext_payout.value() != 0:
            self.ed_ext_payout.blockSignals(True)
            self.ed_ext_payout.setValue(0)
            self.ed_ext_payout.blockSignals(False)
        tot = evaluate_cost_sum(self.ed_cost.text())
        pay = int(self.ed_ext_payout.value()) if has_ext else 0
        our = max(0, tot - pay) if tot > 0 else 0
        self.ed_our_lbl.setText(f"{our:,} ₽".replace(",", " ") if tot > 0 else "—")

    def _jump_serial_history(self) -> None:
        sn = str(self.record.get("serial") or "").strip()
        if sn:
            self.show_serial_history_requested.emit(sn)
            self.accept()

    def _request_delete(self) -> None:
        ans = QMessageBox.question(
            self,
            "Удаление записи",
            "Удалить эту запись из журнала компьютеров и Google Таблицы?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.delete_requested.emit(dict(self.record))
            self.accept()

    def _save_edits(self) -> None:
        ext_m = str(self.ed_ext_master.currentData() or "").strip()
        ext_pay = int(self.ed_ext_payout.value()) if ext_m else 0
        cost_txt = self.ed_cost.text().strip()
        tot_rub = evaluate_cost_sum(cost_txt)
        our_rev = max(0, tot_rub - ext_pay) if tot_rub > 0 else 0
        upd = dict(self.record)
        upd.update(
            {
                "client": self.ed_client.text().strip(),
                "receipt": self.ed_receipt.text().strip(),
                "dev_type": self.ed_dev_type.currentText().strip(),
                "device": self.ed_device.text().strip(),
                "serial": self.ed_serial.text().strip(),
                "work": self.ed_work.text().strip(),
                "date_str": self.ed_date.date().toString("dd.MM.yyyy"),
                "master": self.ed_master.currentText().strip(),
                "ext_master": ext_m,
                "ext_payout": ext_pay,
                "cost": cost_txt,
                "total_rub": tot_rub,
                "our_revenue": our_rev,
                "comment": self.ed_comment.text().strip(),
            }
        )
        self.record_edited.emit(upd)
        self.accept()


class ComputersTableModel(QAbstractTableModel):
    BASE_HEADERS = [
        "Клиент",
        "Квитанция",
        "Тип",
        "Устройство",
        "S/n",
        "Вып. работа",
        "Мастер",
        "2-й мастер",
        "Итого",
        "Наша выручка",
    ]

    def __init__(self, prefs: Dict[str, Any], parent=None):
        super().__init__(parent)
        self._prefs: Dict[str, Any] = dict(prefs)
        self.HEADERS = list(self.BASE_HEADERS)
        self._raw_rows: List[Dict[str, Any]] = []
        self._display_items: List[Dict[str, Any]] = []
        self._unfinished_marks: set = set()

    def set_unfinished_marks(self, marks: set) -> None:
        self._unfinished_marks = set(marks or ())
        if self._display_items:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._display_items) - 1, len(self.HEADERS) - 1))

    @staticmethod
    def _record_mark_key(rec: Dict[str, Any]) -> str:
        return make_tech_mark_key(
            "computers",
            str(rec.get("file_id") or ""),
            str(rec.get("sheet_name") or ""),
            int(rec.get("row_num") or 0),
        )

    def set_prefs(self, prefs: Dict[str, Any]) -> None:
        self._prefs = dict(prefs)
        self.layoutChanged.emit()

    def set_rows(self, rows: List[Dict[str, Any]]) -> None:
        self.beginResetModel()
        self._raw_rows = list(rows)
        self._build_display_rows()
        self.endResetModel()

    def _build_display_rows(self) -> None:
        self._display_items = []
        if not self._raw_rows:
            return

        day_counts: Dict[str, int] = {}
        for r in self._raw_rows:
            dk = normalize_date_str(str(r.get("date_str") or ""))
            if dk:
                day_counts[dk] = day_counts.get(dk, 0) + 1

        prev_day: Optional[str] = None
        prev_client_key: Optional[str] = None
        client_parity = 0

        for idx, rec in enumerate(self._raw_rows):
            cur_day = normalize_date_str(str(rec.get("date_str") or ""))
            is_new_day = bool(cur_day and cur_day != prev_day)
            if is_new_day:
                self._display_items.append(
                    {
                        "_is_day_header": True,
                        "_day_text": format_russian_day_banner(cur_day),
                        "_day_key": cur_day,
                        "_day_count": day_counts.get(cur_day, 0),
                    }
                )
                prev_client_key = None
                client_parity = 0

            raw_cl = str(rec.get("client") or "").strip()
            cl_key = "__FL__" if is_individual_client(raw_cl) else _norm_org_key(raw_cl)
            is_new_client = (prev_client_key is None) or (cl_key != prev_client_key)
            if is_new_client and prev_client_key is not None:
                client_parity = 1 - client_parity

            is_end_client = True
            if idx + 1 < len(self._raw_rows):
                nxt = self._raw_rows[idx + 1]
                nxt_day = normalize_date_str(str(nxt.get("date_str") or ""))
                nxt_raw_cl = str(nxt.get("client") or "").strip()
                nxt_cl_key = "__FL__" if is_individual_client(nxt_raw_cl) else _norm_org_key(nxt_raw_cl)
                if nxt_day == cur_day and nxt_cl_key == cl_key:
                    is_end_client = False

            self._display_items.append(
                {
                    "_is_day_header": False,
                    "_rec": rec,
                    "_is_new_day": is_new_day,
                    "_is_new_client": is_new_client,
                    "_is_end_client": is_end_client,
                    "_client_parity": client_parity,
                    "_client_key": cl_key,
                    "_day_key": cur_day,
                }
            )
            prev_day = cur_day or prev_day
            prev_client_key = cl_key

    def is_day_header_row(self, row: int) -> bool:
        if 0 <= row < len(self._display_items):
            return bool(self._display_items[row].get("_is_day_header"))
        return False

    def client_batch_row_indices(self, row: int) -> List[int]:
        if not (0 <= row < len(self._display_items)):
            return []
        it = self._display_items[row]
        if it.get("_is_day_header"):
            return []
        dk = it.get("_day_key")
        ck = it.get("_client_key")
        res = []
        r = row
        while r >= 0 and not self._display_items[r].get("_is_day_header"):
            cur = self._display_items[r]
            if cur.get("_day_key") != dk or cur.get("_client_key") != ck:
                break
            res.append(r)
            r -= 1
        res.reverse()
        r = row + 1
        while r < len(self._display_items) and not self._display_items[r].get("_is_day_header"):
            cur = self._display_items[r]
            if cur.get("_day_key") != dk or cur.get("_client_key") != ck:
                break
            res.append(r)
            r += 1
        return res

    def all_rows(self) -> List[Dict[str, Any]]:
        return list(self._raw_rows)

    def row_at(self, row: int) -> Optional[Dict[str, Any]]:
        if 0 <= row < len(self._display_items):
            it = self._display_items[row]
            if not it.get("_is_day_header"):
                return it.get("_rec")
        return None

    def find_first_row_for_qdate(self, target: QDate) -> int:
        if not target or not target.isValid():
            return -1
        t_key = (target.year(), target.month(), target.day())
        best = -1
        for i, it in enumerate(self._display_items):
            if it.get("_is_day_header"):
                continue
            dk = date_sort_key(str(it.get("_day_key") or ""))
            if dk == t_key:
                return i
            if dk >= t_key and best < 0:
                best = i
        return best

    def flags(self, index: QModelIndex):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        if self.is_day_header_row(index.row()):
            return Qt.ItemFlag.ItemIsEnabled
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._display_items)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            if 0 <= section < len(self.HEADERS):
                return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        r_idx = index.row()
        c_idx = index.column()
        if not (0 <= r_idx < len(self._display_items)):
            return None
        item = self._display_items[r_idx]

        if item.get("_is_day_header"):
            if role == ROLE_DAY_HEADER:
                return True
            if role == ROLE_DAY_HEADER_COUNT:
                return int(item.get("_day_count") or 0)
            if role == Qt.ItemDataRole.DisplayRole and c_idx == 0:
                return str(item.get("_day_text") or "")
            return None

        rec = item["_rec"]
        if role == ROLE_DAY_HEADER:
            return False
        if role == ROLE_IS_NEW_DAY:
            return bool(item.get("_is_new_day"))
        if role == ROLE_IS_NEW_CLIENT:
            return bool(item.get("_is_new_client"))
        if role == ROLE_IS_END_CLIENT:
            return bool(item.get("_is_end_client"))
        if role == ROLE_CLIENT_GROUP_PARITY:
            return int(item.get("_client_parity") or 0)
        if role == ROLE_IS_BILLED:
            return bool(rec.get("billed"))
        if role == ROLE_PENDING:
            return bool(rec.get("pending"))
        if role == ROLE_UNFINISHED:
            mk = self._record_mark_key(rec)
            return bool(mk and mk in self._unfinished_marks)
        if role == ROLE_COMMENT:
            return str(rec.get("comment") or "")

        if role == Qt.ItemDataRole.DisplayRole:
            if c_idx == 0:
                raw_cl = str(rec.get("client") or "").strip()
                return FL_DISPLAY if is_individual_client(raw_cl) else raw_cl
            if c_idx == 1:
                return str(rec.get("receipt") or "")
            if c_idx == 2:
                return str(rec.get("dev_type") or "")
            if c_idx == 3:
                return str(rec.get("device") or "")
            if c_idx == 4:
                return str(rec.get("serial") or "")
            if c_idx == 5:
                return str(rec.get("work") or "")
            if c_idx == 6:
                return str(rec.get("master") or "")
            if c_idx == 7:
                em = str(rec.get("ext_master") or "").strip()
                ep = max(0, int(rec.get("ext_payout") or 0))
                if em and ep > 0:
                    return f"{em} (−{ep:,} ₽)".replace(",", " ")
                if em:
                    return em
                return ""
            if c_idx == 8:
                tot = int(rec.get("total_rub") or 0)
                if tot > 0:
                    return _fmt_rub_short(tot)
                return str(rec.get("cost") or "").strip()
            if c_idx == 9:
                tot = int(rec.get("total_rub") or 0)
                ep = max(0, int(rec.get("ext_payout") or 0))
                our = int(rec.get("our_revenue") or 0) if int(rec.get("our_revenue") or 0) > 0 else (max(0, tot - ep) if tot > 0 else 0)
                return _fmt_rub_short(our)

        if role == Qt.ItemDataRole.ForegroundRole:
            if c_idx == 7 and str(rec.get("ext_master") or "").strip():
                return QBrush(QColor("#B03A2E"))
            if c_idx == 9 and (int(rec.get("our_revenue") or 0) > 0 or int(rec.get("total_rub") or 0) > 0):
                return QBrush(QColor("#145A32"))

        if role == Qt.ItemDataRole.FontRole:
            if c_idx in (0, 8, 9):
                f = QFont()
                f.setBold(True)
                return f

        if role == Qt.ItemDataRole.TextAlignmentRole:
            aln_map = self._prefs.get("alignments") or {}
            a = str(aln_map.get(str(c_idx)) or "")
            if not a:
                if c_idx in (1, 4):
                    a = "center"
                elif c_idx in (8, 9):
                    a = "right"
                else:
                    a = "left"
            if a == "center":
                return int(Qt.AlignmentFlag.AlignCenter)
            if a == "right":
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        if role == Qt.ItemDataRole.ToolTipRole:
            cm = str(rec.get("comment") or "").strip()
            if c_idx == 5:
                mk_u = self._record_mark_key(rec)
                if mk_u and mk_u in self._unfinished_marks:
                    w_str = str(rec.get("work") or "").strip()
                    parts_tt = ["<div style='color:#C85A00;font-weight:700;margin-bottom:3px;'>● Вопрос не закрыт</div>"]
                    if w_str:
                        parts_tt.append(f"<div style='color:#1C2833;'>{escape(w_str)}</div>")
                    if cm:
                        parts_tt.append("<div style='color:#B9770E;font-weight:700;margin-top:4px;'>Комментарий:</div>")
                        parts_tt.append(f"<div style='color:#1C2833;'>{escape(cm)}</div>")
                    return "".join(parts_tt)
            if cm:
                return f"Комментарий: {cm}"
        return None


class ComputersTab(QWidget):
    request_flush_queue = Signal()
    request_sync_computers = Signal()
    request_push_lists = Signal()
    request_serial_history = Signal(str)
    status_message = Signal(str)
    unfinished_marks_changed = Signal(dict)
    data_changed = Signal()
    selection_summary_changed = Signal(int, int)

    def __init__(self, table_cfg: Dict[str, Any], config: AppConfig, cache_db: CacheDB, parent=None):
        super().__init__(parent)
        self.table_cfg = dict(table_cfg)
        self.config = config
        self.cache_db = cache_db
        self.active_sheet = config.get_computers_active_sheet()
        self.palette_cfg = get_theme_palette(table_cfg.get("theme", "peach"), table_cfg.get("custom_color", ""))
        self._prefs: Dict[str, Any] = config.get_table_prefs("computers", is_search=False)
        for col_k in ("8", "9"):
            if col_k not in (self._prefs.get("alignments") or {}):
                aln = dict(self._prefs.get("alignments") or {})
                aln[col_k] = "right"
                self._prefs["alignments"] = aln

        self._custom_gap_rows = set()
        self._undo_stack: List[Dict[str, Any]] = []
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(180)
        self._debounce.timeout.connect(lambda: self.reload_table(scroll_to_bottom=False))

        self._build_ui()
        self._apply_pastel_theme()
        self.apply_table_prefs(self._prefs)
        self.reload_autocomplete()
        self.refresh_sheet_combo()
        self.reload_table(scroll_to_bottom=True)

    def _is_local_test(self) -> bool:
        return str(self.table_cfg.get("spreadsheet_id") or "") == "LOCAL_COMPUTERS_TEST"

    def _current_sheet_name(self) -> str:
        return self.sheet_combo.currentText().strip() or self.active_sheet

    def _is_active_sheet_selected(self) -> bool:
        if self._is_local_test():
            return self.sheet_combo.currentIndex() <= 0
        return self._current_sheet_name() == self.active_sheet

    def _build_ui(self) -> None:
        self.setObjectName("ComputersPage")
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(8)

        self.form_card = QFrame()
        self.form_card.setObjectName("ComputersFormCard")
        fc_lay = QVBoxLayout(self.form_card)
        fc_lay.setContentsMargins(10, 8, 10, 8)
        fc_lay.setSpacing(6)

        # Row 1: Client | Receipt | Type | Device | Serial
        r1 = QHBoxLayout()
        r1.setSpacing(6)

        self.client_box = LiveSearchBox(placeholder="Клиент (или Физ. лицо)")
        self.client_box.setMinimumWidth(105)

        self.receipt_edit = QLineEdit()
        self.receipt_edit.setFixedHeight(28)
        self.receipt_edit.setFixedWidth(74)
        self.receipt_edit.setPlaceholderText("а00...")

        self.dev_type_box = UnifiedSelectBox(min_width=78, accent_hex=self.palette_cfg["accent"])
        for t in COMPUTER_DEVICE_TYPES:
            self.dev_type_box.addItem(t, t)

        self.device_box = LiveSearchBox(placeholder="Устройство (Asus VivoBook, ПК, ИБП APC...)")
        self.device_box.setMinimumWidth(115)

        self.serial_edit = QLineEdit()
        self.serial_edit.setFixedHeight(28)
        self.serial_edit.setFixedWidth(96)
        self.serial_edit.setPlaceholderText("S/n")
        self.serial_edit.editingFinished.connect(self._lookup_serial)

        r1.addWidget(QLabel("Клиент:"))
        r1.addWidget(self.client_box, 2)
        r1.addWidget(QLabel("Квит.:"))
        r1.addWidget(self.receipt_edit)
        r1.addWidget(QLabel("Тип:"))
        r1.addWidget(self.dev_type_box)
        r1.addWidget(QLabel("Устройство:"))
        r1.addWidget(self.device_box, 2)
        r1.addWidget(QLabel("S/n:"))
        r1.addWidget(self.serial_edit)
        fc_lay.addLayout(r1)

        # Row 2: Works popup | + Work | Extra work text
        r2 = QHBoxLayout()
        r2.setSpacing(6)

        self.works_btn = PrinterWorksPopupButton("Типовые работы ПК", accent_hex=self.palette_cfg["accent"], parent=self)
        self.works_btn.setMinimumWidth(155)
        self.works_btn.add_work_requested.connect(self._add_computer_work_inline)
        self.works_btn.selection_changed.connect(self._sync_cost_from_works)

        btn_add_work = QPushButton("+")
        btn_add_work.setFixedSize(26, 28)
        btn_add_work.setToolTip("Добавить новую типовую работу ПК в справочник")
        btn_add_work.clicked.connect(self._add_computer_work_inline)

        self.work_extra_edit = QLineEdit()
        self.work_extra_edit.setFixedHeight(28)
        self.work_extra_edit.setPlaceholderText("Доп. работы / детали (можно с ценой, напр.: замена SSD 2500)")
        self.work_extra_edit.textChanged.connect(self._sync_cost_from_works)

        r2.addWidget(QLabel("Работы ПК:"))
        r2.addWidget(self.works_btn, 2)
        r2.addWidget(btn_add_work)
        r2.addWidget(QLabel("Дополнительно:"))
        r2.addWidget(self.work_extra_edit, 3)
        fc_lay.addLayout(r2)

        # Row 3: Date | Master | 2nd External Master | [Отдать 2-му ₽] | Total | Our net | Comment | Submit
        r3 = QHBoxLayout()
        r3.setSpacing(6)

        self.date_edit = UnifiedDatePicker(accent_hex=self.palette_cfg["accent"])
        self.date_edit.setDate(QDate.currentDate())
        self.date_edit.setFixedWidth(98)

        self.master1_box = UnifiedSelectBox(min_width=98, accent_hex=self.palette_cfg["accent"])

        self.master2_box = UnifiedSelectBox(min_width=76, accent_hex="#C0392B")
        self.master2_box.setToolTip("Сторонний (2-й) мастер — при выборе открывается поле выплаты «Отдать 2-му»")
        self.master2_box.currentIndexChanged.connect(self._on_ext_master_changed)

        self.ext_payout_lbl = QLabel("Отдать 2-му:")
        self.ext_payout_lbl.setStyleSheet("color: #922B21; font-weight: 600;")
        self.ext_payout_spin = QSpinBox()
        self.ext_payout_spin.setRange(0, 9999999)
        self.ext_payout_spin.setSingleStep(500)
        self.ext_payout_spin.setSuffix(" ₽")
        self.ext_payout_spin.setFixedHeight(28)
        self.ext_payout_spin.setFixedWidth(82)
        self.ext_payout_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.ext_payout_spin.valueChanged.connect(self._update_financial_hints)
        self.ext_payout_lbl.setVisible(False)
        self.ext_payout_spin.setVisible(False)

        self.cost_edit = QLineEdit()
        self.cost_edit.setFixedHeight(28)
        self.cost_edit.setFixedWidth(82)
        self.cost_edit.setPlaceholderText("Итого ₽")
        self.cost_edit.textChanged.connect(self._update_financial_hints)

        self.our_rev_lbl = QLabel("")
        self.our_rev_lbl.setStyleSheet("color: #145A32; font-weight: 700; font-size: 8.8pt;")
        self.our_rev_lbl.setVisible(False)

        self.comment_edit = QLineEdit()
        self.comment_edit.setFixedHeight(28)
        self.comment_edit.setPlaceholderText("Комментарий...")
        self.comment_edit.returnPressed.connect(self._submit_record)

        self.btn_submit = QPushButton("Добавить")
        self.btn_submit.setObjectName("PrimaryBtn")
        self.btn_submit.setFixedHeight(28)
        self.btn_submit.clicked.connect(self._submit_record)

        r3.addWidget(QLabel("Дата:"))
        r3.addWidget(self.date_edit)
        r3.addWidget(QLabel("Мастер:"))
        r3.addWidget(self.master1_box)
        r3.addWidget(QLabel("2-й мастер:"))
        r3.addWidget(self.master2_box)
        r3.addWidget(self.ext_payout_lbl)
        r3.addWidget(self.ext_payout_spin)
        r3.addWidget(QLabel("Итого:"))
        r3.addWidget(self.cost_edit)
        r3.addWidget(self.our_rev_lbl)
        r3.addWidget(self.comment_edit, 1)
        r3.addWidget(self.btn_submit)
        fc_lay.addLayout(r3)

        root.addWidget(self.form_card)

        self.readonly_badge = QLabel("Архивный лист (только просмотр и поиск)")
        self.readonly_badge.setStyleSheet(
            "background: #FEF9E7; color: #7D6608; border: 1px solid #F9E79F; border-radius: 5px; padding: 4px 10px; font-weight: 600;"
        )
        self.readonly_badge.setVisible(False)
        root.addWidget(self.readonly_badge)

        # Toolbar
        tb = QHBoxLayout()
        tb.setSpacing(6)

        self.sheet_combo = UnifiedSelectBox(min_width=92, accent_hex=self.palette_cfg["accent"])
        self.sheet_combo.currentTextChanged.connect(self._on_sheet_changed)

        self.search_edit = QLineEdit()
        self.search_edit.setFixedHeight(28)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setPlaceholderText("Фильтр по листу: клиент, S/n, устройство, работа, 2-й мастер...")
        self.search_edit.textChanged.connect(lambda _: self._debounce.start())

        self.cal_jump_btn = CalendarJumpButton(accent_hex=self.palette_cfg["accent"], parent=self)
        self.cal_jump_btn.date_selected.connect(self._on_calendar_date_selected)

        self.btn_bill = QPushButton("Счёт")
        self.btn_bill.setFixedHeight(28)
        self.btn_bill.setToolTip("Отметить клиента зелёной заливкой (#92D050) — Счёт выставлен")
        self.btn_bill.clicked.connect(lambda: self._mark_selected_billed(True))

        self.btn_unbill = QPushButton("Снять счёт")
        self.btn_unbill.setFixedHeight(28)
        self.btn_unbill.clicked.connect(lambda: self._mark_selected_billed(False))

        btn_info = QPushButton("ℹ Инфо")
        btn_info.setFixedHeight(28)
        btn_info.clicked.connect(self._open_selected_info)

        btn_print = QPushButton("Печать / PDF")
        btn_print.setFixedHeight(28)
        btn_print.clicked.connect(self._open_print_dialog)

        btn_sync = QPushButton("Обновить")
        btn_sync.setFixedHeight(28)
        btn_sync.clicked.connect(self.request_sync_computers.emit)

        self.btn_table_settings = make_toolbar_gear_button(self)
        self.btn_table_settings.clicked.connect(self._open_table_settings)

        tb.addWidget(QLabel("Лист:"))
        tb.addWidget(self.sheet_combo)
        tb.addWidget(self.search_edit, 1)
        tb.addWidget(self.cal_jump_btn)
        tb.addWidget(self.btn_bill)
        tb.addWidget(self.btn_unbill)
        tb.addWidget(btn_info)
        tb.addWidget(btn_print)
        tb.addWidget(btn_sync)
        tb.addWidget(self.btn_table_settings)
        root.addLayout(tb)

        self.model = ComputersTableModel(self._prefs, parent=self)
        self.table = QTableView()
        self.table.setObjectName("ComputersTable")
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        self.table.verticalHeader().setVisible(False)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.doubleClicked.connect(self._on_row_double_click)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._emit_selection_summary())
        self.table.installEventFilter(self)

        self.delegate = WorkCellAccentDelegate(
            client_col=0,
            cart_col=3,
            wear_col=-1,
            palette_cfg=self.palette_cfg,
            prefs=self._prefs,
            parent=self.table,
            vertical_lines=True,
            work_price_col=5,
            unfinished_work_col=5,
        )
        self.table.setItemDelegate(self.delegate)

        setup_persistent_header(
            self.table.horizontalHeader(),
            self.config,
            table_key="computers_table_v1",
            default_widths=[160, 82, 118, 165, 110, 270, 88, 130, 88, 96],
        )
        root.addWidget(self.table, 1)
        self._setup_keyboard_navigation()

    def _apply_pastel_theme(self) -> None:
        p = self.palette_cfg
        self.setStyleSheet(
            f"""
            QWidget#ComputersPage {{ background-color: {p['bg']}; }}
            QFrame#ComputersFormCard {{
                background-color: {p['card']};
                border: 1px solid {p['border']};
                border-radius: 7px;
            }}
            QTableView#ComputersTable {{
                background-color: {p['bg']};
                border: none;
                selection-background-color: {p['selection']};
                selection-color: {p['selection_text']};
            }}
            QTableView#ComputersTable QHeaderView {{ background-color: transparent; border: none; }}
            QTableView#ComputersTable QHeaderView::section {{
                background-color: {p['header']};
                color: #FFFFFF;
                font-weight: 600;
                padding: 6px 8px;
                border: none;
                border-right: 1px solid {p['header_sep']};
            }}
            QTableView#ComputersTable QHeaderView::section:first {{ border-top-left-radius: 5px; }}
            QTableView#ComputersTable QHeaderView::section:last {{ border-top-right-radius: 5px; border-right: none; }}
            """
        )

    def _setup_keyboard_navigation(self) -> None:
        nav = [
            self.client_box,
            self.receipt_edit,
            self.dev_type_box,
            self.device_box,
            self.serial_edit,
            self.work_extra_edit,
            self.master1_box,
            self.master2_box,
            self.ext_payout_spin,
            self.cost_edit,
            self.comment_edit,
            self.btn_submit,
        ]
        for a, b in zip(nav, nav[1:]):
            self.setTabOrder(ArrowTabNavigator._inner_target(a), ArrowTabNavigator._inner_target(b))
        self._arrow_nav = ArrowTabNavigator(nav, parent=self)

    def _on_ext_master_changed(self) -> None:
        has_ext = bool(str(self.master2_box.currentData() or "").strip())
        self.ext_payout_lbl.setVisible(has_ext)
        self.ext_payout_spin.setVisible(has_ext)
        if not has_ext and self.ext_payout_spin.value() != 0:
            self.ext_payout_spin.blockSignals(True)
            self.ext_payout_spin.setValue(0)
            self.ext_payout_spin.blockSignals(False)
        self._update_financial_hints()

    def _update_financial_hints(self) -> None:
        tot = evaluate_cost_sum(self.cost_edit.text())
        has_ext = bool(str(self.master2_box.currentData() or "").strip())
        pay = int(self.ext_payout_spin.value()) if has_ext else 0
        if tot > 0 and (has_ext or "+" in self.cost_edit.text()):
            our = max(0, tot - pay)
            self.our_rev_lbl.setText(f"Наша: {format_rub_int(our)}")
            self.our_rev_lbl.setVisible(True)
        else:
            self.our_rev_lbl.setVisible(False)

    def _populate_master_combos(self) -> None:
        masters = list(self.config.get("masters") or ["Костя", "Дэн"])
        ext_masters = list(self.config.get("external_masters") or ["Гена"])
        cur_m1 = self.master1_box.currentText() or str(self.config.get("current_master", "Костя"))
        cur_m2 = self.master2_box.currentText() or "—"

        self.master1_box.blockSignals(True)
        self.master1_box.clear()
        self.master1_box.addItems(masters)
        idx1 = self.master1_box.findText(cur_m1)
        self.master1_box.setCurrentIndex(idx1 if idx1 >= 0 else 0)
        self.master1_box.blockSignals(False)

        self.master2_box.blockSignals(True)
        self.master2_box.clear()
        self.master2_box.addItem("—", "")
        for em in ext_masters:
            self.master2_box.addItem(em, em)
        idx2 = self.master2_box.findText(cur_m2)
        self.master2_box.setCurrentIndex(idx2 if idx2 >= 0 else 0)
        self.master2_box.blockSignals(False)
        self._on_ext_master_changed()

    def _rebuild_computer_works(self) -> None:
        works = list(self.config.get("computer_works") or ["Диагностика", "ТО (чистка + термопаста)", "Установка Windows + драйверы"])
        brands = list(self.config.get("part_brands") or ["Ориг.", "CET", "Hi-Black"])
        raw_prices = self.config.get("computer_work_prices") or {}
        def_prices = {k: int((v or {}).get("price") or 0) for k, v in raw_prices.items() if isinstance(v, dict)}
        self.works_btn.set_works(works, default_prices=def_prices, brands=brands, keep_checked=True)

    def _sync_cost_from_works(self) -> None:
        _expr, p_sum, p_unk = self.works_btn.selected_cost_expression_and_sum()
        e_sum, e_unk, _e_cnt = extract_prices_from_work_text(self.work_extra_edit.text())
        grand = p_sum + e_sum
        has_unk = p_unk or e_unk
        if grand > 0 or has_unk:
            val_str = str(grand) + ("+?" if has_unk else "")
            self.cost_edit.blockSignals(True)
            self.cost_edit.setText(val_str)
            self.cost_edit.blockSignals(False)
            self._update_financial_hints()

    def _add_computer_work_inline(self) -> None:
        name, ok = QInputDialog.getText(self, "Новая типовая работа ПК", "Название работы по ПК / электронике:")
        if ok and name.strip():
            clean = name.strip()
            self.config.add_unique_list_item("computer_works", clean)
            self._rebuild_computer_works()
            self.works_btn.check_by_name(clean)
            self.request_push_lists.emit()

    def reload_autocomplete(self) -> None:
        self.client_box.set_items(self.cache_db.get_all_orgs(by_frequency=True), keep_text=True)
        self.device_box.set_items(self.cache_db.get_all_devices(by_frequency=True), keep_text=True)
        self._populate_master_combos()
        self._rebuild_computer_works()

    def refresh_sheet_combo(self) -> None:
        self.active_sheet = self.config.get_computers_active_sheet()
        cur = self.sheet_combo.currentText()
        sheets = self.cache_db.get_computer_distinct_sheets(self.table_cfg["spreadsheet_id"])
        if self._is_local_test():
            if not sheets:
                sheets = [self.active_sheet]
        else:
            if self.active_sheet not in sheets:
                sheets = [self.active_sheet] + sheets
        self.sheet_combo.blockSignals(True)
        self.sheet_combo.clear()
        self.sheet_combo.addItems(sheets)
        target = cur if cur else (sheets[0] if self._is_local_test() else self.active_sheet)
        idx = self.sheet_combo.findText(target)
        self.sheet_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.sheet_combo.blockSignals(False)
        self._update_editable_state()

    def _on_sheet_changed(self, _sheet: str) -> None:
        self.cal_jump_btn.reset_label()
        self._update_editable_state()
        self.reload_table(scroll_to_bottom=True)

    def _update_editable_state(self) -> None:
        is_active = self._is_active_sheet_selected()
        self.form_card.setVisible(is_active)
        self.readonly_badge.setVisible(not is_active)
        self.btn_bill.setEnabled(is_active)
        self.btn_unbill.setEnabled(is_active)

    def _lookup_serial(self) -> None:
        sn = self.serial_edit.text().strip()
        if not sn:
            return
        hist = self.cache_db.find_computer_history_by_serial(sn, limit=15)
        if not hist:
            return
        last = hist[0]
        if last.get("client") and not self.client_box.text().strip():
            cl = str(last["client"])
            self.client_box.setText(FL_DISPLAY if is_individual_client(cl) else cl)
        if last.get("device") and not self.device_box.text().strip():
            self.device_box.setText(str(last["device"]))
        if last.get("dev_type"):
            idx = self.dev_type_box.findText(str(last["dev_type"]))
            if idx >= 0:
                self.dev_type_box.setCurrentIndex(idx)
        self.status_message.emit(
            f"S/n {sn}: обращений ПК {len(hist)}, посл. {last.get('date_str') or '—'} — "
            f"{last.get('device') or ''} — {last.get('work') or '—'}"
        )

    def _submit_record(self) -> None:
        if not self._is_active_sheet_selected():
            return
        client = self.client_box.text().strip()
        receipt = self.receipt_edit.text().strip()
        dev_type = self.dev_type_box.currentText().strip()
        device = self.device_box.text().strip()
        serial = self.serial_edit.text().strip()

        parts_work = list(self.works_btn.formatted_work_parts())
        w_extra = self.work_extra_edit.text().strip()
        if w_extra:
            parts_work.append(w_extra)
        work = ", ".join(p for p in parts_work if str(p or "").strip())

        if not (client or device or work):
            QMessageBox.warning(self, "Пустая запись", "Укажите хотя бы клиента, устройство или выполненную работу.")
            return

        date_str = self.date_edit.date().toString("dd.MM.yyyy")
        master = self.master1_box.currentText().strip()
        ext_master = str(self.master2_box.currentData() or "").strip()
        ext_payout = int(self.ext_payout_spin.value()) if ext_master else 0
        cost_txt = self.cost_edit.text().strip()
        tot_rub = evaluate_cost_sum(cost_txt)
        if tot_rub <= 0:
            tot_rub = compute_printer_row_total(work, cost_txt)[0]
        our_rev = max(0, tot_rub - ext_payout) if tot_rub > 0 else 0
        comment = self.comment_edit.text().strip()
        sheet_name = self._current_sheet_name()

        rec_data = {
            "file_id": self.table_cfg["spreadsheet_id"],
            "file_name": self.table_cfg["name"],
            "sheet_name": sheet_name,
            "client": client,
            "receipt": receipt,
            "dev_type": dev_type,
            "device": device,
            "serial": serial,
            "work": work,
            "date_str": date_str,
            "master": master,
            "ext_master": ext_master,
            "ext_payout": ext_payout,
            "cost": cost_txt or (str(tot_rub) if tot_rub > 0 else ""),
            "total_rub": tot_rub,
            "our_revenue": our_rev,
            "comment": comment,
        }

        local_id = self.cache_db.insert_local_computer_record(rec_data, pending=not self._is_local_test())
        self.cache_db.append_recovery_journal("computer", rec_data, action="add")
        if not self._is_local_test():
            self.cache_db.enqueue_op(
                op_type="add_computer_record",
                file_id=self.table_cfg["spreadsheet_id"],
                file_name=self.table_cfg["name"],
                sheet_name=sheet_name,
                local_record_id=local_id,
                payload=rec_data,
            )
            self.request_flush_queue.emit()

        self._push_undo({"action": "add", "record_id": local_id})
        self._reset_after_add()
        self.reload_autocomplete()
        self.reload_table(scroll_to_bottom=True)
        self.data_changed.emit()
        ext_note = f" (2-й мастер: {ext_master}, отдать {ext_payout} ₽, наша: {our_rev} ₽)" if ext_master else ""
        self.status_message.emit(f"Добавлена запись ПК: {device or dev_type}{ext_note}")

    def _reset_after_add(self) -> None:
        self.receipt_edit.clear()
        self.device_box.clear()
        self.serial_edit.clear()
        self.works_btn.clear_selection()
        self.work_extra_edit.clear()
        self.master2_box.setCurrentIndex(0)
        self.ext_payout_spin.setValue(0)
        self.cost_edit.clear()
        self.comment_edit.clear()
        self._update_financial_hints()

    def reload_table(self, scroll_to_bottom: bool = False) -> None:
        sheet = self._current_sheet_name()
        vsb = self.table.verticalScrollBar()
        prev_scroll = vsb.value()
        prev_max = vsb.maximum()
        prev_raw_count = len(self.model.all_rows())
        near_tol = 45 if self.table.verticalScrollMode() == QAbstractItemView.ScrollMode.ScrollPerPixel else 3
        was_at_bottom = (prev_max <= 0) or (prev_scroll >= prev_max - near_tol)

        rows = self.cache_db.get_computer_sheet_records(
            file_id=self.table_cfg["spreadsheet_id"],
            sheet_name=sheet,
            query=self.search_edit.text(),
            chronological=True,
        )
        self._custom_gap_rows.clear()
        self.model.set_unfinished_marks(self.cache_db.get_unfinished_tech_marks())
        self.model.set_rows(rows)
        self._apply_row_heights()
        self.cal_jump_btn.set_available_dates([str(r.get("date_str") or "") for r in rows])
        auto_follow = was_at_bottom and (len(rows) > prev_raw_count or prev_raw_count > 0)
        if (scroll_to_bottom or auto_follow) and rows:
            QTimer.singleShot(25, self.table.scrollToBottom)
        elif not scroll_to_bottom:
            self.table.verticalScrollBar().setValue(prev_scroll)

    def _on_calendar_date_selected(self, qdate: QDate) -> None:
        row_idx = self.model.find_first_row_for_qdate(qdate)
        if row_idx >= 0:
            self.table.scrollTo(self.model.index(row_idx, 0), QTableView.ScrollHint.PositionAtTop)
            self.table.selectRow(row_idx)
        else:
            self.status_message.emit(f"На дату {qdate.toString('dd.MM.yyyy')} записей ПК не найдено.")

    def _selected_records(self) -> List[Dict[str, Any]]:
        sel = self.table.selectionModel()
        if not sel:
            return []
        idxs = sorted({i.row() for i in sel.selectedRows()})
        return [r for r in (self.model.row_at(i) for i in idxs) if r]

    def _emit_selection_summary(self) -> None:
        recs = self._selected_records()
        cnt = len(recs)
        total = sum(int(r.get("our_revenue") or 0) or int(r.get("total_rub") or 0) for r in recs)
        self.selection_summary_changed.emit(int(cnt), min(2_000_000_000, max(0, int(total))))

    def _on_row_double_click(self, index: QModelIndex) -> None:
        rec = self.model.row_at(index.row())
        if rec:
            self._open_info_for(rec)

    def _open_selected_info(self) -> None:
        recs = self._selected_records()
        if not recs:
            QMessageBox.information(self, "Инфо", "Выберите запись в таблице компьютеров.")
            return
        self._open_info_for(recs[0])

    def _open_info_for(self, rec: Dict[str, Any]) -> None:
        fresh = self.cache_db.resolve_computer_record(
            record_id=int(rec.get("id") or 0),
            file_id=str(rec.get("file_id") or self.table_cfg["spreadsheet_id"]),
            sheet_name=str(rec.get("sheet_name") or self._current_sheet_name()),
            row_num=int(rec.get("row_num") or 0),
        )
        target = fresh or dict(rec)
        can_edit = self._is_active_sheet_selected() and (self._is_local_test() or not bool(target.get("is_archive")))
        dlg = ComputerInfoDialog(
            target,
            self.config,
            self.cache_db,
            can_edit=can_edit,
            parent=self,
        )
        dlg.show_serial_history_requested.connect(self.request_serial_history.emit)
        dlg.record_edited.connect(lambda upd, orig=dict(target): self._apply_record_edit(orig, upd))
        dlg.delete_requested.connect(lambda t: self._delete_records([t]))
        dlg.exec()

    def _apply_record_edit(self, original: Dict[str, Any], updated: Dict[str, Any], push_undo: bool = True) -> None:
        rec_id = int(updated.get("id") or original.get("id") or 0)
        file_id = str(updated.get("file_id") or original.get("file_id") or self.table_cfg["spreadsheet_id"])
        sheet_name = str(updated.get("sheet_name") or original.get("sheet_name") or self._current_sheet_name())
        row_num = int(updated.get("row_num") or original.get("row_num") or 0)
        if rec_id <= 0 and row_num < 2:
            return
        updated["file_id"] = file_id
        updated["sheet_name"] = sheet_name
        updated["row_num"] = row_num
        was_pending = bool(original.get("pending"))
        updated["pending"] = not self._is_local_test()
        actual_id = self.cache_db.update_computer_record_local(rec_id, updated)
        if actual_id > 0:
            rec_id = actual_id
            updated["id"] = actual_id
        if not self._is_local_test():
            if not (was_pending and self.cache_db.update_pending_add_computer_payload(rec_id, updated)):
                edit_pl = dict(updated)
                edit_pl["expected"] = _make_computer_fingerprint(original)
                self.cache_db.enqueue_op(
                    op_type="edit_computer_record",
                    file_id=file_id,
                    file_name=str(updated.get("file_name") or self.table_cfg["name"]),
                    sheet_name=sheet_name,
                    local_record_id=rec_id,
                    payload=edit_pl,
                )
            self.request_flush_queue.emit()
        if push_undo:
            self._push_undo({"action": "edit", "original": dict(original), "updated": dict(updated)})
        self.reload_table(scroll_to_bottom=False)
        self.data_changed.emit()

    def _delete_records(self, recs: List[Dict[str, Any]], skip_trash: bool = False) -> None:
        if not recs:
            return
        deleted_snaps = []
        # STRICTLY delete bottom-to-top (descending row_num) so deleting upper rows NEVER shifts lower rows!
        for r in sorted(recs, key=lambda x: int(x.get("row_num") or 0), reverse=True):
            rid = int(r.get("id") or 0)
            if rid <= 0:
                continue
            snap = self.cache_db.delete_local_computer_record(rid, skip_trash=skip_trash)
            if not snap:
                continue
            deleted_snaps.append(snap)
            self.cache_db.remove_pending_ops_for_record(rid)
            if (not self._is_local_test()) and (not snap.get("_was_offline_only")):
                rn = int(snap.get("row_num") or 0)
                if 2 <= rn < OFFLINE_ROW_BASE:
                    self.cache_db.enqueue_op(
                        op_type="delete_computer_record",
                        file_id=str(snap.get("file_id") or self.table_cfg["spreadsheet_id"]),
                        file_name=str(snap.get("file_name") or self.table_cfg["name"]),
                        sheet_name=str(snap.get("sheet_name") or self._current_sheet_name()),
                        local_record_id=rid,
                        payload={"row_num": rn, "expected": snap.get("_cloud_expected") or _make_computer_fingerprint(snap)},
                    )
        if deleted_snaps:
            if not skip_trash:
                self._push_undo({"action": "delete", "records": list(reversed(deleted_snaps))})
            if not self._is_local_test():
                self.request_flush_queue.emit()
            self.reload_table(scroll_to_bottom=False)
            self.data_changed.emit()
            if not skip_trash:
                self.status_message.emit("Запись удалена (отмена — Ctrl+Z, или в Корзине 30 дн.)")

    def _push_undo(self, entry: Dict[str, Any]) -> None:
        self._undo_stack.append(entry)
        if len(self._undo_stack) > 30:
            self._undo_stack.pop(0)

    def _undo_last_action(self) -> None:
        if not self._undo_stack or not self._is_active_sheet_selected():
            return
        entry = self._undo_stack.pop()
        act = entry.get("action")
        if act == "add":
            rec = self.cache_db.resolve_computer_record(record_id=int(entry.get("record_id") or 0))
            if rec:
                self._delete_records([rec], skip_trash=True)
        elif act == "edit":
            orig_prev = dict(entry.get("original") or {})
            upd_old = dict(entry.get("updated") or {})
            rid = int(upd_old.get("id") or orig_prev.get("id") or 0)
            cur_live = self.cache_db.resolve_computer_record(record_id=rid) or upd_old
            orig_prev["id"] = int(cur_live.get("id") or rid)
            orig_prev["row_num"] = int(cur_live.get("row_num") or orig_prev.get("row_num") or 0)
            self._apply_record_edit(cur_live, orig_prev, push_undo=False)
        elif act == "delete":
            for snap in entry.get("records") or []:
                s2 = {k: v for k, v in snap.items() if not str(k).startswith("_")}
                s2.pop("id", None)
                s2["row_num"] = 0
                lid = self.cache_db.insert_local_computer_record(s2, pending=not self._is_local_test())
                if not self._is_local_test():
                    self.cache_db.enqueue_op(
                        op_type="add_computer_record",
                        file_id=str(s2.get("file_id") or self.table_cfg["spreadsheet_id"]),
                        file_name=str(s2.get("file_name") or self.table_cfg["name"]),
                        sheet_name=str(s2.get("sheet_name") or self._current_sheet_name()),
                        local_record_id=lid,
                        payload=s2,
                    )
            if not self._is_local_test():
                self.request_flush_queue.emit()
            self.reload_table(scroll_to_bottom=False)
            self.data_changed.emit()

    def _duplicate_to_form(self) -> None:
        recs = self._selected_records()
        if not recs:
            return
        r = recs[0]
        cl = str(r.get("client") or "")
        self.client_box.setText(FL_DISPLAY if is_individual_client(cl) else cl)
        self.receipt_edit.setText(str(r.get("receipt") or ""))
        idx_t = self.dev_type_box.findText(str(r.get("dev_type") or ""))
        if idx_t >= 0:
            self.dev_type_box.setCurrentIndex(idx_t)
        self.device_box.setText(str(r.get("device") or ""))
        self.serial_edit.setText(str(r.get("serial") or ""))
        self.work_extra_edit.setText(str(r.get("work") or ""))
        self.cost_edit.setText(str(r.get("cost") or (r.get("total_rub") or "")))
        em = str(r.get("ext_master") or "").strip()
        idx_em = self.master2_box.findText(em) if em else 0
        self.master2_box.setCurrentIndex(idx_em if idx_em >= 0 else 0)
        self.ext_payout_spin.setValue(min(9_999_999, max(0, int(r.get("ext_payout") or 0))) if em else 0)
        self.comment_edit.setText(str(r.get("comment") or ""))
        self.status_message.emit("Данные скопированы в форму ввода.")

    def _show_context_menu(self, pos: QPoint) -> None:
        idx = self.table.indexAt(pos)
        if not idx.isValid() or self.model.is_day_header_row(idx.row()):
            return
        recs = self._selected_records()
        if not recs:
            self.table.selectRow(idx.row())
            recs = self._selected_records()
        if not recs:
            return

        menu = QMenu(self)
        act_info = QAction("ℹ Инфо / Редактировать", self)
        act_info.triggered.connect(lambda: self._open_info_for(recs[0]))
        menu.addAction(act_info)

        sn = str(recs[0].get("serial") or "").strip()
        if sn:
            act_hist = QAction(f"История по S/n ({sn})", self)
            act_hist.triggered.connect(lambda: self.request_serial_history.emit(sn))
            menu.addAction(act_hist)

        if self._is_active_sheet_selected():
            menu.addSeparator()
            act_to_form = QAction("Скопировать в форму ввода", self)
            act_to_form.triggered.connect(self._duplicate_to_form)
            menu.addAction(act_to_form)

            act_bill = QAction("Счёт выставлен (зелёный)", self)
            act_bill.triggered.connect(lambda: self._mark_selected_billed(True))
            menu.addAction(act_bill)

            act_unbill = QAction("Снять отметку счёта", self)
            act_unbill.triggered.connect(lambda: self._mark_selected_billed(False))
            menu.addAction(act_unbill)

            menu.addSeparator()
            act_del = QAction(f"Удалить ({len(recs)})", self)
            act_del.triggered.connect(self._confirm_delete_selected)
            menu.addAction(act_del)

        sel_keys = [
            make_tech_mark_key(
                "computers",
                str(r.get("file_id") or self.table_cfg["spreadsheet_id"]),
                str(r.get("sheet_name") or self._current_sheet_name()),
                int(r.get("row_num") or 0),
            )
            for r in recs
        ]
        sel_keys = [k for k in sel_keys if k]
        if sel_keys:
            menu.addSeparator()
            cur_marks = self.cache_db.get_unfinished_tech_marks()
            all_marked = all(k in cur_marks for k in sel_keys)
            any_marked = any(k in cur_marks for k in sel_keys)
            if not all_marked:
                act_unfin = QAction("● Отметить: вопрос не закрыт", self)
                act_unfin.triggered.connect(lambda _chk=False, ks=sel_keys: self._set_unfinished_marks(ks, True))
                menu.addAction(act_unfin)
            if any_marked:
                act_close = QAction("✓ Закрыть вопрос (снять отметку)", self)
                act_close.triggered.connect(lambda _chk=False, ks=sel_keys: self._set_unfinished_marks(ks, False))
                menu.addAction(act_close)

        menu.exec(self.table.viewport().mapToGlobal(pos))

    def refresh_unfinished_marks(self) -> None:
        self.model.set_unfinished_marks(self.cache_db.get_unfinished_tech_marks())

    def _set_unfinished_marks(self, keys: List[str], marked: bool) -> None:
        if not keys:
            return
        payload = self.cache_db.set_unfinished_tech_marks(keys, marked)
        self.model.set_unfinished_marks(self.cache_db.get_unfinished_tech_marks())
        self.unfinished_marks_changed.emit(payload)
        self.status_message.emit(
            "Отмечено как незакрытый вопрос" if marked else "Отметка незакрытого вопроса снята"
        )

    def _confirm_delete_selected(self) -> None:
        recs = self._selected_records()
        if not recs:
            return
        ans = QMessageBox.question(
            self,
            "Удаление",
            f"Удалить выбранные записи ({len(recs)})?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self._delete_records(recs)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.table and event.type() == QEvent.Type.KeyPress:
            mods = event.modifiers()
            if (mods & Qt.KeyboardModifier.ControlModifier) and not (mods & Qt.KeyboardModifier.AltModifier):
                act = resolve_ctrl_shortcut_key(
                    event.nativeVirtualKey(), event.nativeScanCode(), event.key(), event.text()
                )
                if act == "z":
                    self._undo_last_action()
                    return True
            if event.key() == Qt.Key.Key_Delete and self._is_active_sheet_selected():
                self._confirm_delete_selected()
                return True
        return super().eventFilter(obj, event)

    def _mark_selected_billed(self, billed: bool) -> None:
        if not self._is_active_sheet_selected():
            return
        sel = self.table.selectionModel()
        if not sel:
            return
        rows_idx = sorted({i.row() for i in sel.selectedRows()})
        all_rows = set()
        for r in rows_idx:
            for br in self.model.client_batch_row_indices(r):
                all_rows.add(br)
        recs = [r for r in (self.model.row_at(i) for i in sorted(all_rows)) if r]
        if not recs:
            QMessageBox.information(self, "Счёт", "Выберите строку клиента в таблице.")
            return
        rec_ids = [int(r["id"]) for r in recs if int(r.get("id") or 0) > 0]
        row_nums = [int(r["row_num"]) for r in recs if 2 <= int(r.get("row_num") or 0) < OFFLINE_ROW_BASE and not r.get("pending")]
        row_fps = {
            str(int(r["row_num"])): _make_computer_fingerprint(r)
            for r in recs
            if 2 <= int(r.get("row_num") or 0) < OFFLINE_ROW_BASE and not r.get("pending")
        }
        self.cache_db.set_computer_records_billed_local(rec_ids, billed)
        if not self._is_local_test():
            self.cache_db.enqueue_op(
                op_type="set_computer_billed",
                file_id=self.table_cfg["spreadsheet_id"],
                file_name=self.table_cfg["name"],
                sheet_name=self._current_sheet_name(),
                local_record_id=0,
                payload={"billed": bool(billed), "record_ids": rec_ids, "row_nums": row_nums, "row_fingerprints": row_fps},
            )
            self.request_flush_queue.emit()
        self.reload_table(scroll_to_bottom=False)
        self.data_changed.emit()

    def _open_print_dialog(self) -> None:
        rows = self._selected_records()
        if not rows:
            rows = self.model.all_rows()
        if not rows:
            QMessageBox.information(self, "Печать", "Нет строк для печати.")
            return
        dlg = ComputerPrintPreviewDialog(
            rows,
            title=f"{self.table_cfg.get('name', 'Компьютеры')} — лист {self._current_sheet_name()}",
            parent=self,
        )
        dlg.exec()

    def _open_table_settings(self) -> None:
        dlg = TableSettingsDialog(
            headers=self.model.HEADERS,
            current_prefs=self._prefs,
            is_search=False,
            parent=self,
        )
        dlg.prefs_changed.connect(self._on_prefs_live)
        dlg.exec()

    def _on_prefs_live(self, prefs: Dict[str, Any]) -> None:
        self.config.set_table_prefs("computers", prefs)
        self.apply_table_prefs(prefs)

    def apply_table_prefs(self, prefs: Dict[str, Any]) -> None:
        self._prefs = dict(prefs)
        col_count = len(self.model.HEADERS)
        self.model.set_prefs(self._prefs)
        self.delegate.set_prefs(self._prefs, total_cols=col_count)
        self.table.setWordWrap(bool(prefs.get("word_wrap", False)))

        hdr = self.table.horizontalHeader()
        hdr.setProperty("_restoring_widths", True)
        try:
            stretch_on = bool(prefs.get("stretch_to_window", False))
            for c in range(col_count):
                if stretch_on and c == 5:
                    hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch)
                else:
                    hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.Interactive)
            if not stretch_on:
                saved = self.config.get_column_widths("computers_table_v1")
                if len(saved) == col_count:
                    for c, w in enumerate(saved):
                        hdr.resizeSection(c, max(30, int(w)))
            hidden = set(int(c) for c in (prefs.get("hidden_columns") or []))
            for c in range(col_count):
                self.table.setColumnHidden(c, c in hidden)
        finally:
            hdr.setProperty("_restoring_widths", False)

        self._apply_row_heights()
        self.table.viewport().update()

    def _apply_row_heights(self) -> None:
        base = DENSITY_ROW_HEIGHT.get(str(self._prefs.get("density", "normal")), 29)
        scale = max(0.85, min(1.4, float(self._prefs.get("scale_pct", 100)) / 100.0))
        row_h = max(22, int(round(base * scale)))
        if self._prefs.get("word_wrap", False):
            row_h = max(row_h, int(round(row_h * 1.25)))
        hdr_h = max(25, int(round(27 * scale)))

        self.table.verticalHeader().setDefaultSectionSize(row_h)
        self.table.clearSpans()
        col_cnt = self.model.columnCount()
        hidden = set(int(c) for c in (self._prefs.get("hidden_columns") or []))
        vis_cols = [c for c in range(col_cnt) if c not in hidden]
        first_vis = vis_cols[0] if vis_cols else 0
        span_len = max(1, col_cnt - first_vis)

        row_cnt = self.model.rowCount()
        new_hdr_rows = {r for r in range(row_cnt) if self.model.is_day_header_row(r)}
        for r in self._custom_gap_rows - new_hdr_rows:
            if r < row_cnt:
                self.table.setRowHeight(r, row_h)
        for r in new_hdr_rows:
            self.table.setSpan(r, first_vis, 1, span_len)
            self.table.setRowHeight(r, hdr_h)
        self._custom_gap_rows = new_hdr_rows

    def flush_ui_state(self) -> None:
        fn = getattr(self.table.horizontalHeader(), "_flush_column_widths", None)
        if callable(fn):
            fn()
