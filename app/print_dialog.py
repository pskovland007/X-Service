from datetime import datetime
from html import escape
from typing import Any, Dict, List

from PySide6.QtGui import QTextDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
)

from app.cache_db import is_individual_client
from app.widgets import FL_DISPLAY


def build_print_html(
    rows: List[Dict[str, Any]],
    title: str,
    client_name: str = "",
    show_comments: bool = False,
    show_prices: bool = False,
    show_totals: bool = True,
) -> str:
    now_str = datetime.now().strftime("%d.%m.%Y")
    # Client column removed — client name is shown right under the document title!
    headers = ["№ п/п", "Картридж", "№", "Выполненная работа", "Дата"]
    if show_comments:
        headers.append("Примечание")
    if show_prices:
        headers.append("Сумма (₽)")

    th_style = (
        "background-color:#E9F7EF; color:#145A32; border:1px solid #555555; "
        "padding:5px 7px; text-align:left; font-weight:bold;"
    )
    td_base = "border:1px solid #666666; padding:4px 7px; vertical-align:top;"

    th_html = "".join(f'<th style="{th_style}">{escape(h)}</th>' for h in headers)
    body_rows = []
    total_sum = 0.0

    for idx, rec in enumerate(rows, start=1):
        bg = "background-color:#FAFAFA;" if idx % 2 == 0 else "background-color:#FFFFFF;"
        cells = [
            f'<td style="{td_base}{bg}text-align:center;">{idx}</td>',
            f'<td style="{td_base}{bg}">{escape(str(rec.get("cartridge") or ""))}</td>',
            f'<td style="{td_base}{bg}text-align:center;">{escape(str(rec.get("number") or "—"))}</td>',
            f'<td style="{td_base}{bg}">{escape(str(rec.get("work") or ""))}</td>',
            f'<td style="{td_base}{bg}text-align:center;">{escape(str(rec.get("date_str") or ""))}</td>',
        ]
        if show_comments:
            cells.append(f'<td style="{td_base}{bg}">{escape(str(rec.get("comment") or ""))}</td>')
        if show_prices:
            price_val = rec.get("sale_price")
            if isinstance(price_val, (int, float)) and price_val > 0:
                total_sum += float(price_val)
                cells.append(f'<td style="{td_base}{bg}text-align:right;">{price_val:,.0f}</td>'.replace(",", " "))
            else:
                cells.append(f'<td style="{td_base}{bg}text-align:right;">—</td>')
        body_rows.append("<tr>" + "".join(cells) + "</tr>")

    client_html = ""
    if (client_name or "").strip():
        client_html = (
            f'<div style="margin:2px 0 6px 0; font-size:11.5pt; color:#1C2833;">'
            f'<b>Клиент:</b> {escape(client_name.strip())}</div>'
        )

    totals_html = ""
    if show_totals:
        sum_part = ""
        if show_prices and total_sum > 0:
            sum_part = f" &nbsp;|&nbsp; <b>Итого к оплате: {total_sum:,.0f} ₽</b>".replace(",", " ")
        totals_html = (
            f'<div style="margin-top:12px; font-size:10.5pt; text-align:right;">'
            f'Всего позиций (картриджей): <b>{len(rows)}</b>{sum_part}</div>'
        )

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  body {{ font-family: "Segoe UI", Arial, sans-serif; font-size: 10pt; color: #111111; }}
  h2 {{ margin: 0 0 4px 0; font-size: 14pt; color: #145A32; }}
  .sub {{ margin: 0 0 10px 0; font-size: 9pt; color: #555555; }}
</style>
</head>
<body>
  <h2>{escape(title)}</h2>
  {client_html}
  <div class="sub">ООО «Экселент-Псков» • Сформировано: {now_str}</div>
  <table width="100%" border="1" cellspacing="0" cellpadding="5" style="border-collapse:collapse; border:1px solid #555555;">
    <thead><tr>{th_html}</tr></thead>
    <tbody>{"".join(body_rows)}</tbody>
  </table>
  {totals_html}
</body>
</html>"""


class PrintPreviewDialog(QDialog):
    def __init__(
        self,
        rows: List[Dict[str, Any]],
        default_title: str = "",
        price_items: List[Dict[str, Any]] = None,
        parent=None,
    ):
        super().__init__(parent)
        if price_items:
            from app.price_data import estimate_record_sale_price

            enriched = []
            for r in rows:
                copy_r = dict(r)
                if not copy_r.get("sale_price"):
                    est = estimate_record_sale_price(copy_r, price_items)
                    if est > 0:
                        copy_r["sale_price"] = est
                enriched.append(copy_r)
            self.rows = enriched
        else:
            self.rows = rows
        self.setWindowTitle(f"Печать / PDF ({len(rows)} строк)")
        self.resize(860, 620)

        if not default_title:
            default_title = "Ведомость выполненных работ по картриджам"

        # Auto-extract unique client name(s) from selected rows
        unique_clients: List[str] = []
        seen_c = set()
        for r in rows:
            raw = str(r.get("org") or "").strip()
            if not raw:
                continue
            disp = FL_DISPLAY if is_individual_client(raw) else raw
            if disp.lower() not in seen_c:
                seen_c.add(disp.lower())
                unique_clients.append(disp)
        default_client = ", ".join(unique_clients)

        root = QVBoxLayout(self)
        root.setSpacing(8)

        ctrl_row = QHBoxLayout()
        ctrl_row.addWidget(QLabel("Заголовок:"))
        self.title_edit = QLineEdit(default_title)
        self.title_edit.textChanged.connect(self._refresh_preview)
        ctrl_row.addWidget(self.title_edit, 2)

        ctrl_row.addSpacing(8)
        ctrl_row.addWidget(QLabel("Клиент:"))
        self.client_edit = QLineEdit(default_client)
        self.client_edit.setPlaceholderText("Название организации (под заголовком)")
        self.client_edit.textChanged.connect(self._refresh_preview)
        ctrl_row.addWidget(self.client_edit, 1)
        root.addLayout(ctrl_row)

        opts_row = QHBoxLayout()
        self.chk_comments = QCheckBox("Показать комментарии (!)")
        self.chk_comments.toggled.connect(self._refresh_preview)

        self.chk_prices = QCheckBox("Показать продажную стоимость")
        self.chk_prices.setToolTip("Автоматический расчёт стоимости по актуальной вкладке «Прайс»")
        self.chk_prices.toggled.connect(self._refresh_preview)

        self.chk_totals = QCheckBox("Строка «Итого»")
        self.chk_totals.setChecked(True)
        self.chk_totals.toggled.connect(self._refresh_preview)

        opts_row.addWidget(self.chk_comments)
        opts_row.addWidget(self.chk_prices)
        opts_row.addWidget(self.chk_totals)
        opts_row.addStretch()
        root.addLayout(opts_row)

        self.preview = QTextBrowser()
        self.preview.setStyleSheet("background: #FFFFFF; border: 1px solid #BDC3C7; border-radius: 6px;")
        root.addWidget(self.preview, 1)

        btn_row = QHBoxLayout()
        btn_pdf = QPushButton("Сохранить в PDF...")
        btn_pdf.clicked.connect(self._export_pdf)
        btn_print = QPushButton("Печать...")
        btn_print.setObjectName("PrimaryBtn")
        btn_print.clicked.connect(self._print_now)
        btn_close = QPushButton("Закрыть")
        btn_close.clicked.connect(self.reject)

        btn_row.addWidget(btn_pdf)
        btn_row.addWidget(btn_print)
        btn_row.addStretch()
        btn_row.addWidget(btn_close)
        root.addLayout(btn_row)

        self._refresh_preview()

    def _current_html(self) -> str:
        return build_print_html(
            self.rows,
            title=self.title_edit.text().strip() or "Ведомость выполненных работ по картриджам",
            client_name=self.client_edit.text().strip(),
            show_comments=self.chk_comments.isChecked(),
            show_prices=self.chk_prices.isChecked(),
            show_totals=self.chk_totals.isChecked(),
        )

    def _refresh_preview(self) -> None:
        self.preview.setHtml(self._current_html())

    def _print_now(self) -> None:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        dlg = QPrintDialog(printer, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            doc = QTextDocument()
            doc.setHtml(self._current_html())
            doc.print_(printer)
            self.accept()

    def _export_pdf(self) -> None:
        default_name = f"X-Service_{datetime.now().strftime('%Y-%m-%d')}.pdf"
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить PDF", default_name, "PDF (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(path)
        doc = QTextDocument()
        doc.setHtml(self._current_html())
        doc.print_(printer)
        QMessageBox.information(self, "PDF сохранён", f"Файл успешно сохранён:\n{path}")
