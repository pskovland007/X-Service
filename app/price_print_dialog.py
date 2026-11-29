import base64
from datetime import datetime
from html import escape
from typing import Any, Dict, List, Set

from PySide6.QtCore import QMarginsF, Qt
from PySide6.QtGui import QPageLayout, QTextDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from app.config import AppConfig
from app.paths import get_icon_png
from app.price_data import CATEGORY_LABELS, PRICE_CATEGORIES, REPAIR_FIELDS, parse_repairs_json
from app.widgets import FlowLayout


def _load_logo_data_uri() -> str:
    icon_p = get_icon_png()
    if not icon_p.exists():
        return ""
    try:
        b64 = base64.b64encode(icon_p.read_bytes()).decode("ascii")
        return f"data:image/png;base64,{b64}"
    except Exception:
        return ""


def _fmt_rub(val: int) -> str:
    if not val or val <= 0:
        return "—"
    return f"{int(val):,} ₽".replace(",", " ")


def _format_printers_single_line(raw_printers: str) -> tuple:
    """
    Returns (html_text, font_pt, nowrap_css) tuned so even dense model lists
    like 'Canon MF4018 / MF4120 / ... / FAX-L100' stay on a single crisp line.
    """
    txt = str(raw_printers or "").strip()
    n = len(txt)
    if n <= 48:
        pt = 7.6
    elif n <= 60:
        pt = 7.1
    elif n <= 74:
        pt = 6.5
    elif n <= 90:
        pt = 6.0
    else:
        pt = 5.6
    # Use non-breaking hyphen inside model codes (e.g. FAX-L100) so Qt never splits a model name
    safe = escape(txt).replace("-", "&#8209;")
    nowrap = "white-space:nowrap;" if n <= 105 else ""
    return safe, pt, nowrap


def build_price_list_html(
    items: List[Dict[str, Any]],
    org_name: str,
    title: str,
    address: str,
    phones: str,
    email: str,
    web: str,
    footer_note: str,
    detailed: bool = False,
) -> str:
    logo_uri = _load_logo_data_uri()
    logo_html = (
        f'<img src="{logo_uri}" width="54" height="54" style="display:block;" />'
        if logo_uri
        else '<div style="width:52px;height:52px;background:#145A32;color:#F5B20C;font-weight:bold;font-size:20pt;text-align:center;line-height:52px;">EX</div>'
    )

    contact_parts = []
    if web.strip():
        contact_parts.append(escape(web.strip()))
    if phones.strip():
        contact_parts.append(f"тел. {escape(phones.strip())}")
    if address.strip():
        contact_parts.append(escape(address.strip()))
    if email.strip():
        contact_parts.append(escape(email.strip()))
    contacts_line = " &nbsp;•&nbsp; ".join(contact_parts)

    # Group items by (category, brand) preserving natural order
    grouped_sections: List[tuple] = []  # [(cat_code, brand, [items...])]
    sec_index: Dict[tuple, int] = {}
    cat_order = {c: i for i, (c, _) in enumerate(PRICE_CATEGORIES)}
    sorted_items = sorted(
        items,
        key=lambda x: (cat_order.get(str(x.get("category") or "laser_mono"), 9), int(x.get("sort_order") or 0), int(x.get("id") or 0)),
    )

    for it in sorted_items:
        key = (str(it.get("category") or "laser_mono"), str(it.get("brand") or "Прочие"))
        if key not in sec_index:
            sec_index[key] = len(grouped_sections)
            grouped_sections.append((key[0], key[1], []))
        grouped_sections[sec_index[key]][2].append(it)

    sections_html = []
    for sec_idx, (cat_code, brand, grp_items) in enumerate(grouped_sections):
        cat_label = CATEGORY_LABELS.get(cat_code, "")
        # Friendly section banner title matching approved mockup
        all_tubes = all(str(x.get("construct_type") or "").strip().lower() == "туба" for x in grp_items)
        if cat_code == "inkjet":
            banner_title = f"{brand} — Струйные"
        elif all_tubes:
            banner_title = f"{brand} (тубы) — {cat_label}"
        else:
            banner_title = f"{brand} — {cat_label}"

        if cat_code == "inkjet":
            headers = ["Картридж", "Принтеры и МФУ", "Совм. чернила", "Оригинал"]
            widths = ["20%", "52%", "15%", "13%"]
        elif detailed:
            headers = ["Картридж", "Принтеры и МФУ", "Ресурс", "Заправка"]
            widths = ["17%", "61%", "10%", "12%"]
        else:
            headers = ["Картридж", "Принтеры и МФУ", "Заправка", "Барабан / Чип"]
            widths = ["20%", "52%", "12%", "16%"]

        # All column headers centered and strictly single-line (no 'Ресу / рс' or 'Заправ / ка' wraps!)
        th_cells = []
        for h_txt, w_pct in zip(headers, widths):
            th_cells.append(
                f'<th width="{w_pct}" style="text-align:center;white-space:nowrap;padding:4px 4px;'
                f'font-size:8.2pt;font-weight:bold;color:#145A32;border-bottom:1.5px solid #145A32;'
                f'background:#FFFFFF;">{escape(h_txt)}</th>'
            )

        row_html_list = []
        for r_i, it in enumerate(grp_items):
            bg = "#F8FCF9" if r_i % 2 == 1 else "#FFFFFF"
            td_s = f"padding:4px 5px;border-bottom:1px solid #D3E1D8;vertical-align:middle;background:{bg};font-size:8.5pt;"
            cart_name = escape(str(it.get("cartridge") or ""))
            prn_html, prn_pt, prn_nowrap = _format_printers_single_line(str(it.get("printers") or ""))
            ctype = str(it.get("construct_type") or "").strip()
            if cat_code != "inkjet" and ctype.lower() in ("туба", "тонер-картридж"):
                cart_disp = f'<b>{cart_name}</b> <span style="color:#5D7366;font-size:7.3pt;">({escape(ctype.lower())})</span>'
            else:
                cart_disp = f"<b>{cart_name}</b>"

            if cat_code == "inkjet":
                p_c = _fmt_rub(int(it.get("refill_price") or 0))
                p_o = _fmt_rub(int(it.get("refill_orig_price") or 0))
                td_prn_ink = (
                    f"padding:4px 5px;border-bottom:1px solid #D3E1D8;vertical-align:middle;"
                    f"background:{bg};font-size:{prn_pt:.1f}pt;color:#34495E;{prn_nowrap}"
                )
                row_html_list.append(
                    f"<tr>"
                    f'<td style="{td_s}white-space:nowrap;">{cart_disp}</td>'
                    f'<td style="{td_prn_ink}">{prn_html}</td>'
                    f'<td style="{td_s}text-align:center;font-weight:900;font-size:9.5pt;color:#0E4726;white-space:nowrap;"><b>{p_c}</b></td>'
                    f'<td style="{td_s}text-align:center;font-weight:700;font-size:9.0pt;color:#1C2833;white-space:nowrap;"><b>{p_o}</b></td>'
                    f"</tr>"
                )
            elif detailed:
                yld = int(it.get("yield_pages") or 0)
                yld_s = f"{yld:,}".replace(",", " ") if yld > 0 else "—"
                p_ref = _fmt_rub(int(it.get("refill_price") or 0))
                repairs = parse_repairs_json(it.get("repairs_json") or it.get("repairs"))
                rep_parts = []
                for rkey, rshort, _rlong in REPAIR_FIELDS:
                    ent = repairs.get(rkey) or {}
                    if ent.get("enabled") and int(ent.get("price") or 0) > 0:
                        price_fmt = f"{int(ent['price']):,} ₽".replace(",", " ")
                        rep_parts.append(
                            f'{escape(rshort)}&nbsp;<span style="color:#4F6E5D;font-weight:600;">{price_fmt}</span>'
                        )

                if rep_parts:
                    td_top = f"padding:4px 4px 1px 5px;border-bottom:none;vertical-align:middle;background:{bg};font-size:8.4pt;"
                    td_prn = (
                        f"padding:4px 4px 1px 4px;border-bottom:none;vertical-align:middle;"
                        f"background:{bg};font-size:{prn_pt:.1f}pt;color:#34495E;{prn_nowrap}"
                    )
                    td_sub = (
                        f"padding:0px 5px 4px 8px;border-bottom:1px solid #D5E2DA;"
                        f"background:{bg};font-size:7.1pt;color:#73857B;white-space:nowrap;"
                    )
                    rep_line = " &nbsp;·&nbsp; ".join(rep_parts)
                    row_html_list.append(
                        f"<tr>"
                        f'<td style="{td_top}white-space:nowrap;">{cart_disp}</td>'
                        f'<td style="{td_prn}">{prn_html}</td>'
                        f'<td style="{td_top}text-align:center;font-size:7.9pt;color:#566573;white-space:nowrap;">{yld_s}</td>'
                        f'<td style="{td_top}text-align:right;font-weight:900;font-size:9.6pt;color:#0E4726;white-space:nowrap;"><b>{p_ref}</b></td>'
                        f"</tr>"
                        f"<tr>"
                        f'<td colspan="4" style="{td_sub}">{rep_line}</td>'
                        f"</tr>"
                    )
                else:
                    td_one = f"padding:4px 4px 4px 5px;border-bottom:1px solid #D5E2DA;vertical-align:middle;background:{bg};font-size:8.4pt;"
                    td_prn_one = (
                        f"padding:4px 4px 4px 4px;border-bottom:1px solid #D5E2DA;vertical-align:middle;"
                        f"background:{bg};font-size:{prn_pt:.1f}pt;color:#34495E;{prn_nowrap}"
                    )
                    row_html_list.append(
                        f"<tr>"
                        f'<td style="{td_one}white-space:nowrap;">{cart_disp}</td>'
                        f'<td style="{td_prn_one}">{prn_html}</td>'
                        f'<td style="{td_one}text-align:center;font-size:7.9pt;color:#566573;white-space:nowrap;">{yld_s}</td>'
                        f'<td style="{td_one}text-align:right;font-weight:900;font-size:9.6pt;color:#0E4726;white-space:nowrap;"><b>{p_ref}</b></td>'
                        f"</tr>"
                    )
            else:
                p_ref = _fmt_rub(int(it.get("refill_price") or 0))
                repairs = parse_repairs_json(it.get("repairs_json") or it.get("repairs"))
                d_ent = repairs.get("drum") or {}
                c_ent = repairs.get("chip") or {}
                d_s = _fmt_rub(int(d_ent["price"])) if (d_ent.get("enabled") and int(d_ent.get("price") or 0) > 0) else "—"
                c_s = _fmt_rub(int(c_ent["price"])) if (c_ent.get("enabled") and int(c_ent.get("price") or 0) > 0) else "—"
                td_prn_cmp = (
                    f"padding:4px 5px;border-bottom:1px solid #D3E1D8;vertical-align:middle;"
                    f"background:{bg};font-size:{prn_pt:.1f}pt;color:#34495E;{prn_nowrap}"
                )
                row_html_list.append(
                    f"<tr>"
                    f'<td style="{td_s}white-space:nowrap;">{cart_disp}</td>'
                    f'<td style="{td_prn_cmp}">{prn_html}</td>'
                    f'<td style="{td_s}text-align:right;font-weight:900;font-size:9.5pt;color:#0E4726;white-space:nowrap;"><b>{p_ref}</b></td>'
                    f'<td style="{td_s}text-align:center;font-weight:700;font-size:8.8pt;color:#1C2833;white-space:nowrap;"><b>{d_s} / {c_s}</b></td>'
                    f"</tr>"
                )

        # Explicit non-collapsing spacer table so QTextDocument cleanly separates every new brand/category!
        spacer_html = (
            '<table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;">'
            '<tr><td style="height:14px;font-size:1px;line-height:14px;background:#FFFFFF;">&nbsp;</td></tr>'
            '</table>'
            if sec_idx > 0
            else ""
        )
        sec_html = f"""
        {spacer_html}
        <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;">
          <tr>
            <td style="background:#E3F2E8;color:#145A32;font-weight:bold;font-size:10.3pt;padding:5px 9px;border-left:4px solid #145A32;border-top:1.5px solid #B7DEC5;border-bottom:1px solid #B7DEC5;">
              {escape(banner_title)}
            </td>
          </tr>
        </table>
        <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;">
          <thead><tr>{"".join(th_cells)}</tr></thead>
          <tbody>{"".join(row_html_list)}</tbody>
        </table>
        """
        sections_html.append(sec_html)

    if not sections_html:
        sections_html.append(
            '<p style="color:#7F8C8D;text-align:center;margin:40px 0;">Нет позиций для выбранного фильтра.</p>'
        )

    today_str = datetime.now().strftime("%d.%m.%Y")

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  body {{ font-family: "Segoe UI", Arial, sans-serif; color: #1C2833; margin: 0; padding: 4px 6px; }}
</style>
</head>
<body>
  <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;margin-bottom:8px;">
    <tr>
      <td style="height:5px;background:#145A32;" width="72%"></td>
      <td style="height:5px;background:#F5B20C;" width="28%"></td>
    </tr>
  </table>

  <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;margin-bottom:10px;">
    <tr>
      <td width="64" style="vertical-align:middle;padding-right:10px;">{logo_html}</td>
      <td style="vertical-align:middle;">
        <div style="font-size:9pt;font-weight:bold;color:#1E6F43;letter-spacing:1px;">{escape(org_name)}</div>
        <div style="font-size:13.5pt;font-weight:bold;color:#145A32;margin:2px 0;">{escape(title)}</div>
        <div style="font-size:8.5pt;color:#4D5656;">{contacts_line}</div>
      </td>
    </tr>
  </table>

  {"".join(sections_html)}

  <div style="margin-top:14px;padding-top:8px;border-top:1px solid #BFC9CA;font-size:8.3pt;color:#566573;text-align:center;">
    {escape(footer_note)}<br>
    Актуально на {today_str} • {escape(address)} • {escape(phones)}
  </div>
</body>
</html>"""


class PricePrintDialog(QDialog):
    """Branded A4 Price List Print / PDF Dialog with editable contacts, scope & detail options."""

    def __init__(
        self,
        all_items: List[Dict[str, Any]],
        config: AppConfig,
        initial_category: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self.all_items = all_items
        self.config = config
        self._brand_checks: Dict[str, QCheckBox] = {}

        self.setWindowTitle("Печать фирменного прайс-листа / PDF")
        self.resize(980, 720)

        root = QVBoxLayout(self)
        root.setSpacing(8)
        root.setContentsMargins(12, 10, 12, 10)

        # ---- Top Controls Row: Scope + Detail Mode + Contacts Toggle ----
        top_card = QFrame()
        top_card.setObjectName("FormCard")
        tc_lay = QVBoxLayout(top_card)
        tc_lay.setContentsMargins(12, 8, 12, 8)
        tc_lay.setSpacing(7)

        r1 = QHBoxLayout()
        r1.setSpacing(8)
        r1.addWidget(QLabel("<b>Разделы:</b>"))
        self.scope_group = QButtonGroup(self)
        self._scope_btns: Dict[str, QRadioButton] = {}
        for code, lbl in (
            ("all", "Весь прайс"),
            ("laser_mono", "Лазерные Ч/Б"),
            ("laser_color", "Лазерные Цветные"),
            ("inkjet", "Струйные"),
        ):
            rb = QRadioButton(lbl)
            self.scope_group.addButton(rb)
            self._scope_btns[code] = rb
            rb.toggled.connect(self._on_scope_changed)
            r1.addWidget(rb)

        r1.addSpacing(14)
        r1.addWidget(QLabel("<b>Формат:</b>"))
        self.mode_group = QButtonGroup(self)
        self.rb_compact = QRadioButton("Краткий (для клиента)")
        self.rb_detailed = QRadioButton("Подробный (все ремонты)")
        self.rb_compact.setChecked(True)
        self.mode_group.addButton(self.rb_compact)
        self.mode_group.addButton(self.rb_detailed)
        self.rb_compact.toggled.connect(self._refresh_preview)
        r1.addWidget(self.rb_compact)
        r1.addWidget(self.rb_detailed)

        r1.addStretch()
        self.btn_toggle_contacts = QPushButton("Реквизиты шапки ▾")
        self.btn_toggle_contacts.setCheckable(True)
        self.btn_toggle_contacts.toggled.connect(self._toggle_contacts_box)
        r1.addWidget(self.btn_toggle_contacts)
        tc_lay.addLayout(r1)

        # Brand filter pills
        brand_row = QHBoxLayout()
        brand_row.setSpacing(6)
        brand_row.addWidget(QLabel("<b>Бренды:</b>"))
        self.brands_host = QWidget()
        self.brands_flow = FlowLayout(self.brands_host, margin=0, h_spacing=10, v_spacing=2)
        brand_row.addWidget(self.brands_host, 1)
        tc_lay.addLayout(brand_row)

        # Collapsible editable header/footer contacts
        self.contacts_frame = QFrame()
        self.contacts_frame.setObjectName("SubPanel")
        self.contacts_frame.setVisible(False)
        cf_form = QFormLayout(self.contacts_frame)
        cf_form.setContentsMargins(10, 8, 10, 8)
        cf_form.setSpacing(6)

        self.ed_org = QLineEdit(str(config.get("price_print_org", "ЭКСЕЛЕНТ-ПСКОВ")))
        self.ed_title = QLineEdit(str(config.get("price_print_title", "ПРАЙС-ЛИСТ НА ЗАПРАВКУ И РЕМОНТ КАРТРИДЖЕЙ")))
        self.ed_address = QLineEdit(str(config.get("price_print_address", "Псков, ул. Гагарина, д. 9")))
        self.ed_phones = QLineEdit(str(config.get("price_print_phones", "+7 (8112) 72-24-76, +7 (911) 6-911-911")))
        self.ed_email = QLineEdit(str(config.get("price_print_email", "exelent-pskov@mail.ru")))
        self.ed_web = QLineEdit(str(config.get("price_print_web", "exelent-pskov.ru • vk.com/exelentpskov")))
        self.ed_footer = QLineEdit(
            str(
                config.get(
                    "price_print_footer",
                    "Цены указаны в рублях. Работаем с физическими и юридическими лицами. Гарантия на все выполненные работы.",
                )
            )
        )

        for ed in (
            self.ed_org,
            self.ed_title,
            self.ed_address,
            self.ed_phones,
            self.ed_email,
            self.ed_web,
            self.ed_footer,
        ):
            ed.textChanged.connect(self._on_contacts_edited)

        cf_form.addRow("Компания:", self.ed_org)
        cf_form.addRow("Заголовок:", self.ed_title)
        cf_form.addRow("Адрес:", self.ed_address)
        cf_form.addRow("Телефоны:", self.ed_phones)
        cf_form.addRow("Почта:", self.ed_email)
        cf_form.addRow("Сайт / ВК:", self.ed_web)
        cf_form.addRow("Подвал (сноска):", self.ed_footer)
        tc_lay.addWidget(self.contacts_frame)

        root.addWidget(top_card)

        # ---- Preview Browser ----
        self.preview = QTextBrowser()
        self.preview.setStyleSheet("background: #FFFFFF; border: 1px solid #BDC3C7; border-radius: 6px;")
        root.addWidget(self.preview, 1)

        # ---- Bottom Action Row ----
        btn_row = QHBoxLayout()
        self.count_lbl = QLabel("")
        self.count_lbl.setStyleSheet("color: #566573; font-weight: 600;")
        btn_pdf = QPushButton("Сохранить в PDF...")
        btn_pdf.clicked.connect(self._export_pdf)
        btn_print = QPushButton("Печать...")
        btn_print.setObjectName("PrimaryBtn")
        btn_print.clicked.connect(self._print_now)
        btn_close = QPushButton("Закрыть")
        btn_close.clicked.connect(self.reject)

        btn_row.addWidget(btn_pdf)
        btn_row.addWidget(btn_print)
        btn_row.addSpacing(10)
        btn_row.addWidget(self.count_lbl, 1)
        btn_row.addWidget(btn_close)
        root.addLayout(btn_row)

        # Initialize selection
        init_key = initial_category if initial_category in self._scope_btns else "all"
        self._scope_btns[init_key].setChecked(True)
        self._rebuild_brand_checks()
        self._refresh_preview()

    def _toggle_contacts_box(self, checked: bool) -> None:
        self.contacts_frame.setVisible(checked)
        self.btn_toggle_contacts.setText("Реквизиты шапки ▴" if checked else "Реквизиты шапки ▾")

    def _active_scope(self) -> str:
        for code, rb in self._scope_btns.items():
            if rb.isChecked():
                return code
        return "all"

    def _on_scope_changed(self, checked: bool) -> None:
        if checked:
            self._rebuild_brand_checks()
            self._refresh_preview()

    def _rebuild_brand_checks(self) -> None:
        while self.brands_flow.count():
            item = self.brands_flow.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._brand_checks.clear()

        scope = self._active_scope()
        brands: List[str] = []
        seen: Set[str] = set()
        for it in self.all_items:
            if scope != "all" and it.get("category") != scope:
                continue
            b = str(it.get("brand") or "Прочие").strip()
            if b and b not in seen:
                seen.add(b)
                brands.append(b)

        for b in brands:
            cb = QCheckBox(b)
            cb.setChecked(True)
            cb.toggled.connect(self._refresh_preview)
            self._brand_checks[b] = cb
            self.brands_flow.addWidget(cb)

    def _on_contacts_edited(self) -> None:
        self.config.set("price_print_org", self.ed_org.text().strip(), autosave=False)
        self.config.set("price_print_title", self.ed_title.text().strip(), autosave=False)
        self.config.set("price_print_address", self.ed_address.text().strip(), autosave=False)
        self.config.set("price_print_phones", self.ed_phones.text().strip(), autosave=False)
        self.config.set("price_print_email", self.ed_email.text().strip(), autosave=False)
        self.config.set("price_print_web", self.ed_web.text().strip(), autosave=False)
        self.config.set("price_print_footer", self.ed_footer.text().strip(), autosave=True)
        self._refresh_preview()

    def _filtered_items(self) -> List[Dict[str, Any]]:
        scope = self._active_scope()
        allowed_brands = {b for b, cb in self._brand_checks.items() if cb.isChecked()}
        out = []
        for it in self.all_items:
            if scope != "all" and it.get("category") != scope:
                continue
            b = str(it.get("brand") or "Прочие").strip()
            if allowed_brands and b not in allowed_brands:
                continue
            out.append(it)
        return out

    def _current_html(self) -> str:
        filtered = self._filtered_items()
        self.count_lbl.setText(f"Позиций к печати: {len(filtered)}")
        return build_price_list_html(
            filtered,
            org_name=self.ed_org.text().strip() or "ЭКСЕЛЕНТ-ПСКОВ",
            title=self.ed_title.text().strip() or "ПРАЙС-ЛИСТ",
            address=self.ed_address.text().strip(),
            phones=self.ed_phones.text().strip(),
            email=self.ed_email.text().strip(),
            web=self.ed_web.text().strip(),
            footer_note=self.ed_footer.text().strip(),
            detailed=self.rb_detailed.isChecked(),
        )

    def _refresh_preview(self) -> None:
        self.preview.setHtml(self._current_html())

    def _configure_printer_margins(self, printer: QPrinter) -> None:
        try:
            printer.setPageMargins(QMarginsF(10, 10, 10, 10), QPageLayout.Unit.Millimeter)
        except Exception:
            pass

    def _print_now(self) -> None:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        self._configure_printer_margins(printer)
        dlg = QPrintDialog(printer, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            doc = QTextDocument()
            doc.setHtml(self._current_html())
            doc.print_(printer)
            self.accept()

    def _export_pdf(self) -> None:
        default_name = f"Прайс_Экселент-Псков_{datetime.now().strftime('%Y-%m-%d')}.pdf"
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить прайс в PDF", default_name, "PDF (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(path)
        self._configure_printer_margins(printer)
        doc = QTextDocument()
        doc.setHtml(self._current_html())
        doc.print_(printer)
        QMessageBox.information(self, "PDF сохранён", f"Фирменный прайс-лист сохранён:\n{path}")
