from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QMarginsF, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QPageLayout,
    QPageSize,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtPrintSupport import QPrintDialog, QPrinter, QPrintPreviewWidget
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
    QVBoxLayout,
    QWidget,
)

from app.config import AppConfig
from app.paths import get_icon_png
from app.price_data import (
    CATEGORY_LABELS,
    PRICE_CATEGORIES,
    REPAIR_FIELDS,
    format_service_price,
    is_service_category,
    parse_repairs_json,
)
from app.widgets import FlowLayout


# Exact A4 aspect ratio (210 x 297 mm) in logical vector coordinates.
# Because QPainter.setWindow(0, 0, PAGE_W, PAGE_H) maps identically onto screen preview,
# physical printer, and PDF export, what you see in preview is 100% identical to PDF/paper!
PAGE_W = 1000.0
PAGE_H = 1414.0
MARGIN_X = 42.0
CONTENT_W = PAGE_W - 2.0 * MARGIN_X
FOOTER_Y = PAGE_H - 44.0
BOTTOM_LIMIT = FOOTER_Y - 12.0

# Brand Palette — Экселент-Псков
COL_PAGE_TINT = QColor("#F3F7F4")
COL_WHITE = QColor("#FFFFFF")
COL_GREEN_DARK = QColor("#145A32")
COL_GREEN_PILL = QColor("#198744")
COL_GOLD = QColor("#F5B20C")
COL_CARD_BORDER = QColor("#CEDCD3")
COL_CARD_BORDER_PRINT = QColor("#BACCC1")
COL_SHADOW = QColor("#DFE9E2")
COL_FOOTER_BG = QColor("#E8F0EB")
COL_FOOTER_BG_WHITE = QColor("#F2F6F3")
COL_FOOTER_SEP = QColor("#D5E2DA")
COL_TEXT_DARK = QColor("#141E19")
COL_TEXT_MID = QColor("#34495E")
COL_TEXT_MUTED = QColor("#67796E")
COL_DOT_SEP = QColor("#83958A")


def _fmt_rub(val: int) -> str:
    if not val or val <= 0:
        return "—"
    return f"{int(val):,} ₽".replace(",", " ")


def _make_font(px_size: float, bold: bool = False) -> QFont:
    f = QFont("Segoe UI")
    f.setPixelSize(max(7, int(round(px_size))))
    f.setBold(bold)
    return f


def _wrap_text_lines(text: str, font: QFont, max_width: float, max_lines: int = 3) -> List[str]:
    clean = " ".join(str(text or "").split())
    if not clean:
        return []
    fm = QFontMetricsF(font)
    if fm.horizontalAdvance(clean) <= max_width:
        return [clean]

    words = clean.split(" ")
    lines: List[str] = []
    cur = ""
    for word in words:
        cand = f"{cur} {word}".strip() if cur else word
        if fm.horizontalAdvance(cand) <= max_width:
            cur = cand
        else:
            if cur:
                lines.append(cur)
                if len(lines) >= max_lines:
                    # Ellipsize last line cleanly if still more words
                    last = lines[-1]
                    while last and fm.horizontalAdvance(last + "…") > max_width:
                        last = last[:-1].rstrip()
                    lines[-1] = (last + "…") if last else "…"
                    return lines
            # Handle single very long token
            if fm.horizontalAdvance(word) > max_width:
                part = word
                while len(part) > 3 and fm.horizontalAdvance(part + "…") > max_width:
                    part = part[:-1]
                cur = part + "…"
            else:
                cur = word
    if cur:
        lines.append(cur)
    return lines[:max_lines]


def _group_price_items(items: List[Dict[str, Any]]) -> List[Tuple[str, str, List[Dict[str, Any]]]]:
    cat_order = {c: i for i, (c, _) in enumerate(PRICE_CATEGORIES)}
    sorted_items = sorted(
        items,
        key=lambda x: (
            cat_order.get(str(x.get("category") or "laser_mono"), 99),
            int(x.get("sort_order") or 0),
            int(x.get("id") or 0),
        ),
    )
    grouped: List[Tuple[str, str, List[Dict[str, Any]]]] = []
    for it in sorted_items:
        cat = str(it.get("category") or "laser_mono")
        br = str(it.get("brand") or "Прочие")
        if not grouped or grouped[-1][0] != cat or grouped[-1][1] != br:
            grouped.append((cat, br, [it]))
        else:
            grouped[-1][2].append(it)
    return grouped


def _extract_repair_pairs(item: Dict[str, Any], cat_code: str, detailed: bool) -> List[Tuple[str, str]]:
    if not detailed:
        return []
    if is_service_category(cat_code):
        note = str(item.get("note") or "").strip()
        return [("Примечание:", note)] if note else []
    if cat_code == "inkjet":
        orig_p = int(item.get("refill_orig_price") or 0)
        note = str(item.get("note") or "").strip()
        pairs: List[Tuple[str, str]] = []
        if orig_p > 0:
            pairs.append(("Оригинальные чернила", _fmt_rub(orig_p)))
        if note:
            pairs.append((note, ""))
        return pairs

    repairs = parse_repairs_json(item.get("repairs_json") or item.get("repairs"))
    pairs = []
    for rkey, rshort, _rlong in REPAIR_FIELDS:
        ent = repairs.get(rkey) or {}
        if ent.get("enabled") and int(ent.get("price") or 0) > 0:
            pairs.append((rshort, _fmt_rub(int(ent["price"]))))
    return pairs


def _fit_single_line_repairs(
    pairs: List[Tuple[str, str]],
    max_width: float,
) -> Tuple[QFont, QFont, str]:
    """
    Guarantees the bottom repairs bar ('Барабан 400 ₽ · Ракель 250 ₽ · ...') ALWAYS fits
    on ONE crisp horizontal line without ever wrapping — scaling font & separator automatically!
    """
    candidates = [
        (12.2, "  ·  "),
        (11.4, "  ·  "),
        (10.6, " · "),
        (9.8, " · "),
        (9.1, " · "),
        (8.4, " · "),
        (7.8, "·"),
        (7.2, "·"),
    ]
    for sz, sep in candidates:
        f_reg = _make_font(sz, False)
        f_bold = _make_font(sz, True)
        fm_r = QFontMetricsF(f_reg)
        fm_b = QFontMetricsF(f_bold)
        total_w = 0.0
        for idx, (lbl, pr) in enumerate(pairs):
            if idx > 0:
                total_w += fm_r.horizontalAdvance(sep)
            if pr:
                total_w += fm_r.horizontalAdvance(lbl + " ") + fm_b.horizontalAdvance(pr)
            else:
                total_w += fm_r.horizontalAdvance(lbl)
        if total_w <= max_width:
            return f_reg, f_bold, sep
    return _make_font(7.0, False), _make_font(7.0, True), "·"


class PriceDocumentRenderer:
    """
    Single-source vector A4 layout & painting engine for the Branded Price List.
    Identical output in QPrintPreviewWidget, physical Printer, and PDF export.
    """

    def __init__(
        self,
        items: List[Dict[str, Any]],
        org_name: str,
        title: str,
        address: str,
        phones: str,
        email: str,
        web: str,
        footer_note: str,
        detailed: bool = True,
        white_bg: bool = False,
    ):
        self.items = list(items or [])
        self.org_name = org_name.strip() or "ЭКСЕЛЕНТ-ПСКОВ"
        self.title = title.strip() or "ПРАЙС-ЛИСТ НА ЗАПРАВКУ И РЕМОНТ КАРТРИДЖЕЙ"
        self.address = address.strip()
        self.phones = phones.strip()
        self.email = email.strip()
        self.web = web.strip()
        self.footer_note = footer_note.strip()
        self.detailed = bool(detailed)
        self.white_bg = bool(white_bg)
        self._logo_pix: Optional[QPixmap] = self._load_logo_pixmap()
        self._pages: List[List[Dict[str, Any]]] = self._paginate()

    @staticmethod
    def _load_logo_pixmap() -> Optional[QPixmap]:
        p = get_icon_png()
        if p.exists():
            pm = QPixmap(str(p))
            if not pm.isNull():
                return pm
        return None

    @property
    def page_count(self) -> int:
        return max(1, len(self._pages))

    def _measure_card(self, item: Dict[str, Any], cat_code: str) -> Dict[str, Any]:
        is_svc = is_service_category(cat_code)
        cart_name = str(item.get("cartridge") or "").strip()
        ctype = str(item.get("construct_type") or "").strip()
        if (not is_svc) and cat_code != "inkjet" and ctype.lower() in ("туба", "тонер-картридж"):
            model_display = f"{cart_name} ({ctype.lower()})"
        else:
            model_display = cart_name

        printers_str = str(item.get("printers") or "").strip()

        if is_svc:
            yield_txt = str(item.get("volume_ml") or "").strip()
            price_txt = format_service_price(int(item.get("refill_price") or 0), ctype)
        elif cat_code == "inkjet":
            yld = int(item.get("yield_pages") or 0)
            yield_txt = f"{yld:,} стр.".replace(",", " ") if yld > 0 else "—"
            price_txt = _fmt_rub(int(item.get("refill_price") or 0))
        else:
            yld = int(item.get("yield_pages") or 0)
            yield_txt = f"{yld:,}".replace(",", " ") if yld > 0 else "—"
            price_txt = _fmt_rub(int(item.get("refill_price") or 0))

        # Dynamic pill width for longer service prices like 'от 2 500 ₽ + компл.'
        f_price = _make_font(16.5 if len(price_txt) <= 10 else 13.5, True)
        fm_price = QFontMetricsF(f_price)
        pill_w = max(112.0, min(200.0, fm_price.horizontalAdvance(price_txt) + 32.0))

        # Column widths inside CONTENT_W (916 px)
        col0_w = 278.0 if is_svc else 240.0
        col2_w = 96.0
        col3_w = pill_w + 18.0
        col1_w = max(180.0, CONTENT_W - 36.0 - col0_w - col2_w - col3_w - 28.0)

        f_model = _make_font(15.2 if is_svc else 16.5, True)
        f_prn = _make_font(12.8, False)

        model_lines = _wrap_text_lines(model_display, f_model, col0_w, max_lines=2)
        prn_lines = _wrap_text_lines(printers_str, f_prn, col1_w, max_lines=2)

        max_ln = max(1, len(model_lines), len(prn_lines))
        top_h = 56.0 if max_ln == 1 else 68.0

        repair_pairs = _extract_repair_pairs(item, cat_code, self.detailed)
        bot_h = 30.0 if repair_pairs else 0.0
        total_h = top_h + bot_h

        return {
            "kind": "card",
            "cat_code": cat_code,
            "is_svc": is_svc,
            "model_lines": model_lines,
            "prn_lines": prn_lines,
            "yield_txt": yield_txt,
            "price_txt": price_txt,
            "f_model": f_model,
            "f_prn": f_prn,
            "f_price": f_price,
            "pill_w": pill_w,
            "col0_w": col0_w,
            "col1_w": col1_w,
            "col2_w": col2_w,
            "top_h": top_h,
            "bot_h": bot_h,
            "total_h": total_h,
            "repair_pairs": repair_pairs,
        }

    def _paginate(self) -> List[List[Dict[str, Any]]]:
        sections = _group_price_items(self.items)
        pages: List[List[Dict[str, Any]]] = [[]]
        y = 136.0  # Page 1 starts below branded header

        if not sections:
            return pages

        for sec_idx, (cat_code, brand, grp_items) in enumerate(sections):
            cat_label = CATEGORY_LABELS.get(cat_code, "")
            is_svc = is_service_category(cat_code)
            all_tubes = (not is_svc) and all(
                str(x.get("construct_type") or "").strip().lower() == "туба" for x in grp_items
            )
            if is_svc:
                banner_title = f"{cat_label} — {brand}"
                col_titles = ("Услуга", "Техника / описание", "Условия", "Цена")
            elif cat_code == "inkjet":
                banner_title = f"{brand} — Струйные"
                col_titles = ("Картридж", "Принтеры и МФУ", "Ресурс", "Заправка")
            elif all_tubes:
                banner_title = f"{brand} (тубы) — {cat_label}"
                col_titles = ("Картридж", "Принтеры и МФУ", "Ресурс", "Заправка")
            else:
                banner_title = f"{brand} — {cat_label}"
                col_titles = ("Картридж", "Принтеры и МФУ", "Ресурс", "Заправка")

            measured_cards = [self._measure_card(it, cat_code) for it in grp_items]
            sec_header_h = 58.0
            first_card_h = measured_cards[0]["total_h"] if measured_cards else 60.0
            sec_top_gap = 18.0 if (sec_idx > 0 and len(pages[-1]) > 0) else 0.0

            # Keep section header glued to at least its first card (no orphaned headings!)
            if y + sec_top_gap + sec_header_h + first_card_h > BOTTOM_LIMIT and len(pages[-1]) > 0:
                pages.append([])
                y = 48.0
                sec_top_gap = 0.0

            y += sec_top_gap
            pages[-1].append(
                {
                    "kind": "section_header",
                    "y": y,
                    "title": banner_title,
                    "col_titles": col_titles,
                    "is_svc": is_svc,
                    "show_cols": True,
                }
            )
            y += sec_header_h

            for card in measured_cards:
                ch = card["total_h"]
                if y + ch > BOTTOM_LIMIT and len(pages[-1]) > 0:
                    pages.append([])
                    y = 48.0
                    # Compact continuation header on new page
                    pages[-1].append(
                        {
                            "kind": "section_header",
                            "y": y,
                            "title": f"{banner_title} (продолжение)",
                            "col_titles": col_titles,
                            "is_svc": is_svc,
                            "show_cols": True,
                        }
                    )
                    y += sec_header_h

                card_copy = dict(card)
                card_copy["y"] = y
                pages[-1].append(card_copy)
                y += ch + 10.0

        return pages

    def render_to_printer(self, printer: QPrinter) -> None:
        painter = QPainter()
        if not painter.begin(printer):
            return
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

            vp = printer.pageRect(QPrinter.Unit.DevicePixel)
            # Fit logical A4 (1000x1414) proportionally inside physical page viewport
            scale = min(vp.width() / PAGE_W, vp.height() / PAGE_H)
            draw_w = PAGE_W * scale
            draw_h = PAGE_H * scale
            off_x = (vp.width() - draw_w) * 0.5
            off_y = (vp.height() - draw_h) * 0.5

            painter.setViewport(int(round(off_x)), int(round(off_y)), int(round(draw_w)), int(round(draw_h)))
            painter.setWindow(0, 0, int(PAGE_W), int(PAGE_H))

            total_pages = self.page_count
            for p_idx, blocks in enumerate(self._pages):
                if p_idx > 0:
                    printer.newPage()
                self._paint_page(painter, p_idx, total_pages, blocks)
        finally:
            painter.end()

    def _paint_page(
        self,
        p: QPainter,
        page_idx: int,
        total_pages: int,
        blocks: List[Dict[str, Any]],
    ) -> None:
        # 1. Page Background
        bg_col = COL_WHITE if self.white_bg else COL_PAGE_TINT
        p.fillRect(QRectF(0, 0, PAGE_W, PAGE_H), bg_col)

        # 2. Top firm green+gold accent bar
        stripe_y = 22.0
        stripe_h = 6.5 if page_idx == 0 else 4.0
        split_w = CONTENT_W * 0.72
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(COL_GREEN_DARK)
        p.drawRect(QRectF(MARGIN_X, stripe_y, split_w, stripe_h))
        p.setBrush(COL_GOLD)
        p.drawRect(QRectF(MARGIN_X + split_w, stripe_y, CONTENT_W - split_w, stripe_h))

        # 3. Full Branded Header on Page 1
        if page_idx == 0:
            self._paint_main_header(p)

        # 4. Content blocks (section headers + rounded cards)
        if not blocks and page_idx == 0:
            p.setFont(_make_font(15, False))
            p.setPen(COL_TEXT_MUTED)
            p.drawText(
                QRectF(MARGIN_X, 220, CONTENT_W, 80),
                Qt.AlignmentFlag.AlignCenter,
                "Выберите хотя бы одну категорию или фирму для отображения прайс-листа.",
            )
        else:
            for blk in blocks:
                if blk["kind"] == "section_header":
                    self._paint_section_header(p, blk)
                elif blk["kind"] == "card":
                    self._paint_card(p, blk)

        # 5. Page Footer (every page)
        self._paint_footer(p, page_idx + 1, total_pages)

    def _paint_main_header(self, p: QPainter) -> None:
        hy = 40.0
        badge_sz = 64.0
        badge_rect = QRectF(MARGIN_X, hy, badge_sz, badge_sz)

        if self._logo_pix is not None:
            path = QPainterPath()
            path.addRoundedRect(badge_rect, 11.0, 11.0)
            p.save()
            p.setClipPath(path)
            p.drawPixmap(badge_rect.toRect(), self._logo_pix)
            p.restore()
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(COL_GREEN_DARK)
            p.drawRoundedRect(badge_rect, 11.0, 11.0)
            p.setFont(_make_font(26, True))
            p.setPen(COL_GOLD)
            p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, "EX")

        tx = MARGIN_X + badge_sz + 16.0
        tw = CONTENT_W - badge_sz - 16.0

        p.setFont(_make_font(12.5, True))
        p.setPen(COL_GREEN_PILL)
        p.drawText(QRectF(tx, hy, tw, 17), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.org_name)

        # Fit title comfortably in 1 line
        title_sz = 19.5 if len(self.title) <= 44 else 16.5
        p.setFont(_make_font(title_sz, True))
        p.setPen(COL_GREEN_DARK)
        p.drawText(QRectF(tx, hy + 19, tw, 25), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.title)

        contact_parts = [x for x in (self.web, self.phones, self.address, self.email) if x]
        contact_line = "  •  ".join(contact_parts)
        c_font = _make_font(11.0, False)
        if QFontMetricsF(c_font).horizontalAdvance(contact_line) > tw:
            c_font = _make_font(9.8, False)
        p.setFont(c_font)
        p.setPen(COL_TEXT_MUTED)
        p.drawText(
            QRectF(tx, hy + 46, tw, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            contact_line,
        )

    def _paint_section_header(self, p: QPainter, blk: Dict[str, Any]) -> None:
        y = blk["y"]
        bar_h = 30.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(COL_GREEN_PILL)
        p.drawRoundedRect(QRectF(MARGIN_X, y, 8.0, bar_h), 3.0, 3.0)
        p.setBrush(COL_GOLD)
        p.drawRoundedRect(QRectF(MARGIN_X, y, 8.0, 9.0), 2.5, 2.5)

        p.setFont(_make_font(22.0, True))
        p.setPen(COL_TEXT_DARK)
        p.drawText(
            QRectF(MARGIN_X + 18.0, y - 2.0, CONTENT_W - 20.0, bar_h + 4.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            blk["title"],
        )

        if blk.get("show_cols"):
            cy = y + 36.0
            c0, c1, c2, c3 = blk["col_titles"]
            col0_x = MARGIN_X + 18.0
            col1_x = MARGIN_X + (304.0 if blk.get("is_svc") else 266.0)
            col2_r = PAGE_W - MARGIN_X - 152.0
            col3_r = PAGE_W - MARGIN_X - 18.0

            p.setFont(_make_font(12.2, False))
            p.setPen(COL_TEXT_MUTED)
            p.drawText(QRectF(col0_x, cy, 220, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, c0)
            p.drawText(QRectF(col1_x, cy, 340, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, c1)
            p.drawText(QRectF(col2_r - 110, cy, 110, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, c2)
            p.drawText(QRectF(col3_r - 120, cy, 120, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, c3)

    def _paint_card(self, p: QPainter, card: Dict[str, Any]) -> None:
        y = card["y"]
        top_h = card["top_h"]
        bot_h = card["bot_h"]
        total_h = card["total_h"]
        radius = 12.0
        card_rect = QRectF(MARGIN_X, y, CONTENT_W, total_h)

        # 1. Soft drop shadow (skipped on pure white print mode for crispness)
        if not self.white_bg:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(COL_SHADOW)
            p.drawRoundedRect(QRectF(MARGIN_X + 1.5, y + 3.0, CONTENT_W, total_h), radius, radius)

        # 2. Clipped card body (white top + soft mint-grey repairs footer strip)
        clip_path = QPainterPath()
        clip_path.addRoundedRect(card_rect, radius, radius)
        p.save()
        p.setClipPath(clip_path)
        p.fillRect(card_rect, COL_WHITE)

        if bot_h > 0:
            fy = y + top_h
            foot_bg = COL_FOOTER_BG_WHITE if self.white_bg else COL_FOOTER_BG
            p.fillRect(QRectF(MARGIN_X, fy, CONTENT_W, bot_h), foot_bg)
            p.setPen(QPen(COL_FOOTER_SEP, 1.0))
            p.drawLine(QPointF(MARGIN_X, fy), QPointF(MARGIN_X + CONTENT_W, fy))
        p.restore()

        # 3. Crisp outer card border
        border_col = COL_CARD_BORDER_PRINT if self.white_bg else COL_CARD_BORDER
        p.setPen(QPen(border_col, 1.3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(card_rect, radius, radius)

        # 4. Top content row (Model | Printers | Yield | Green Price Pill)
        pad_l = MARGIN_X + 18.0
        col0_w = card["col0_w"]
        col1_x = pad_l + col0_w + 10.0
        col1_w = card["col1_w"]
        pill_w = card["pill_w"]
        pill_h = 34.0
        pill_x = MARGIN_X + CONTENT_W - 14.0 - pill_w
        pill_y = y + (top_h - pill_h) * 0.5
        col2_r = pill_x - 16.0

        # Col 0: Model lines
        self._draw_centered_lines(p, card["model_lines"], card["f_model"], COL_TEXT_DARK, pad_l, y, col0_w, top_h)

        # Col 1: Printers lines
        self._draw_centered_lines(p, card["prn_lines"], card["f_prn"], COL_TEXT_MID, col1_x, y, col1_w, top_h)

        # Col 2: Yield / Volume / Condition
        y_txt = card["yield_txt"]
        if y_txt:
            f_yld = _make_font(12.2 if card["is_svc"] else 16.2, not card["is_svc"])
            p.setFont(f_yld)
            p.setPen(COL_TEXT_MUTED if card["is_svc"] else COL_TEXT_DARK)
            p.drawText(
                QRectF(col2_r - card["col2_w"], y, card["col2_w"], top_h),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                y_txt,
            )

        # Col 3: Firm Emerald Green Price Pill
        pill_rect = QRectF(pill_x, pill_y, pill_w, pill_h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(COL_GREEN_PILL)
        p.drawRoundedRect(pill_rect, pill_h * 0.5, pill_h * 0.5)
        p.setFont(card["f_price"])
        p.setPen(COL_WHITE)
        p.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, card["price_txt"])

        # 5. Bottom SINGLE-LINE Repairs Bar (auto-scaled so it NEVER wraps!)
        pairs = card["repair_pairs"]
        if bot_h > 0 and pairs:
            fy = y + top_h
            avail_w = CONTENT_W - 36.0
            f_reg, f_bold, sep = _fit_single_line_repairs(pairs, avail_w)
            fm_r = QFontMetricsF(f_reg)
            fm_b = QFontMetricsF(f_bold)

            rx = MARGIN_X + 18.0
            for idx, (r_lbl, r_pr) in enumerate(pairs):
                if idx > 0:
                    p.setFont(f_reg)
                    p.setPen(COL_DOT_SEP)
                    sw = fm_r.horizontalAdvance(sep)
                    p.drawText(QRectF(rx, fy, sw + 4, bot_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sep)
                    rx += sw
                if r_pr:
                    lbl_txt = r_lbl + " "
                    lw = fm_r.horizontalAdvance(lbl_txt)
                    p.setFont(f_reg)
                    p.setPen(COL_TEXT_MID)
                    p.drawText(QRectF(rx, fy, lw + 4, bot_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lbl_txt)
                    rx += lw

                    pw = fm_b.horizontalAdvance(r_pr)
                    p.setFont(f_bold)
                    p.setPen(COL_GREEN_DARK)
                    p.drawText(QRectF(rx, fy, pw + 4, bot_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, r_pr)
                    rx += pw
                else:
                    lw = fm_r.horizontalAdvance(r_lbl)
                    p.setFont(f_reg)
                    p.setPen(COL_TEXT_MID)
                    p.drawText(QRectF(rx, fy, lw + 4, bot_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, r_lbl)
                    rx += lw

    @staticmethod
    def _draw_centered_lines(
        p: QPainter,
        lines: List[str],
        font: QFont,
        color: QColor,
        x: float,
        y: float,
        w: float,
        h: float,
    ) -> None:
        if not lines:
            return
        p.setFont(font)
        p.setPen(color)
        fm = QFontMetricsF(font)
        line_h = fm.height() * 1.12
        block_h = line_h * len(lines)
        start_y = y + (h - block_h) * 0.5
        for i, ln in enumerate(lines):
            p.drawText(
                QRectF(x, start_y + i * line_h, w, line_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                ln,
            )

    def _paint_footer(self, p: QPainter, page_num: int, total_pages: int) -> None:
        p.setPen(QPen(COL_CARD_BORDER, 1.0))
        p.drawLine(QPointF(MARGIN_X, FOOTER_Y), QPointF(PAGE_W - MARGIN_X, FOOTER_Y))

        p.setFont(_make_font(10.5, False))
        p.setPen(COL_TEXT_MUTED)
        p.drawText(
            QRectF(MARGIN_X, FOOTER_Y + 6, CONTENT_W - 110, 22),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self.footer_note,
        )

        p.setFont(_make_font(10.5, True))
        p.setPen(COL_GREEN_DARK)
        p.drawText(
            QRectF(PAGE_W - MARGIN_X - 110, FOOTER_Y + 6, 110, 22),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"Стр. {page_num} из {total_pages}",
        )


def _configure_a4_printer(printer: QPrinter) -> None:
    printer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    printer.setPageOrientation(QPageLayout.Orientation.Portrait)
    printer.setFullPage(True)
    try:
        printer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
    except Exception:
        pass


class PricePrintDialog(QDialog):
    """
    100% WYSIWYG Branded A4 Price List Print / PDF Dialog:
    - Live page-by-page QPrintPreviewWidget rendered by PriceDocumentRenderer
    - Exact 1-to-1 match between Preview, Paper Print, and Saved PDF
    - Firm green/gold card design + 'Белый фон (для печати)' toggle
    """

    def __init__(
        self,
        all_items: List[Dict[str, Any]],
        config: AppConfig,
        initial_category: str = "all",
        parent=None,
    ):
        super().__init__(parent)
        self.all_items = all_items
        self.config = config
        self._brand_checks: Dict[str, QCheckBox] = {}
        self._renderer: Optional[PriceDocumentRenderer] = None

        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(120)
        self._preview_timer.timeout.connect(self._refresh_preview_now)

        self.setWindowTitle("Печать фирменного прайс-листа / PDF")
        self.resize(1060, 790)

        root = QVBoxLayout(self)
        root.setSpacing(8)
        root.setContentsMargins(12, 10, 12, 10)

        # ---- Top Settings Card ----
        ctrl_card = QFrame()
        ctrl_card.setObjectName("FormCard")
        c_lay = QVBoxLayout(ctrl_card)
        c_lay.setSpacing(7)
        c_lay.setContentsMargins(12, 9, 12, 9)

        # Row 1: Category scope
        r1 = QHBoxLayout()
        r1.setSpacing(10)
        r1.addWidget(QLabel("<b>Раздел:</b>"))
        self.scope_group = QButtonGroup(self)
        self._scope_radios: Dict[str, QRadioButton] = {}
        for code, lbl in (
            ("all", "Весь прайс"),
            ("laser_mono", "Лаз. Ч/Б"),
            ("laser_color", "Лаз. Цвет"),
            ("inkjet", "Струйные"),
            ("repair_office", "Оргтехника"),
            ("repair_pc", "ПК / Ноут."),
        ):
            rb = QRadioButton(lbl)
            self.scope_group.addButton(rb)
            self._scope_radios[code] = rb
            r1.addWidget(rb)
            rb.toggled.connect(self._on_scope_changed)
        r1.addStretch(1)

        self.chk_contacts = QCheckBox("Реквизиты и контакты")
        self.chk_contacts.toggled.connect(self._toggle_contacts_box)
        r1.addWidget(self.chk_contacts)
        c_lay.addLayout(r1)

        # Row 2: Brand checkboxes
        r2 = QHBoxLayout()
        r2.setSpacing(8)
        r2.addWidget(QLabel("<b>Фирмы:</b>"))
        self.brands_host = QWidget()
        self.brands_flow = FlowLayout(self.brands_host, margin=0, h_spacing=10, v_spacing=4)
        r2.addWidget(self.brands_host, 1)
        c_lay.addLayout(r2)

        # Row 3: Detail format + White Background toggle
        r3 = QHBoxLayout()
        r3.setSpacing(12)
        r3.addWidget(QLabel("<b>Вид карточек:</b>"))
        self.rb_detailed = QRadioButton("Подробный (с полосой ремонтов в 1 строку)")
        self.rb_compact = QRadioButton("Компактный (только заправка / цена)")
        self.rb_detailed.setChecked(True)
        self.fmt_group = QButtonGroup(self)
        self.fmt_group.addButton(self.rb_detailed)
        self.fmt_group.addButton(self.rb_compact)
        self.rb_detailed.toggled.connect(self._schedule_refresh)
        r3.addWidget(self.rb_detailed)
        r3.addWidget(self.rb_compact)
        r3.addSpacing(12)

        self.chk_white_bg = QCheckBox("Белый фон (для печати)")
        self.chk_white_bg.setChecked(bool(config.get("price_print_white_bg", False)))
        self.chk_white_bg.setToolTip("Убирает цветной фон листа для экономной печати на бумаге")
        self.chk_white_bg.toggled.connect(self._on_white_bg_toggled)
        r3.addWidget(self.chk_white_bg)
        r3.addStretch(1)
        c_lay.addLayout(r3)

        # Collapsible Contacts Editor
        self.contacts_box = QFrame()
        self.contacts_box.setVisible(False)
        self.contacts_box.setStyleSheet(
            "QFrame { background: #F8F9F9; border: 1px solid #D5DBDB; border-radius: 6px; }"
        )
        cform = QFormLayout(self.contacts_box)
        cform.setSpacing(6)
        cform.setContentsMargins(10, 8, 10, 8)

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
            ed.setFixedHeight(26)
            ed.editingFinished.connect(self._on_contacts_edited)

        cform.addRow("Компания:", self.ed_org)
        cform.addRow("Заголовок:", self.ed_title)
        cform.addRow("Адрес:", self.ed_address)
        cform.addRow("Телефоны:", self.ed_phones)
        cform.addRow("Email:", self.ed_email)
        cform.addRow("Сайт / VK:", self.ed_web)
        cform.addRow("Подпись внизу:", self.ed_footer)
        c_lay.addWidget(self.contacts_box)

        root.addWidget(ctrl_card)

        # ---- Preview Zoom / Pages Strip ----
        pbar = QHBoxLayout()
        pbar.setSpacing(6)
        self.pages_info_lbl = QLabel("Страниц A4: 1  •  Точный предпросмотр (1-в-1 с PDF и печатью)")
        self.pages_info_lbl.setStyleSheet("color: #145A32; font-weight: 600; font-size: 9.2pt;")

        self.btn_prev_page = QPushButton("◀")
        self.btn_prev_page.setFixedSize(28, 26)
        self.btn_prev_page.setToolTip("Предыдущая страница")
        self.cur_page_lbl = QLabel("1 / 1")
        self.cur_page_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cur_page_lbl.setMinimumWidth(46)
        self.cur_page_lbl.setStyleSheet("font-weight: 700; color: #1C2833; font-size: 9pt;")
        self.btn_next_page = QPushButton("▶")
        self.btn_next_page.setFixedSize(28, 26)
        self.btn_next_page.setToolTip("Следующая страница")

        self._zoom_mode: str = "width"
        self.btn_fit_w = QPushButton("По ширине")
        self.btn_fit_w.setCheckable(True)
        self.btn_fit_w.setFixedHeight(26)
        self.btn_fit_p = QPushButton("Вся страница")
        self.btn_fit_p.setCheckable(True)
        self.btn_fit_p.setFixedHeight(26)
        self.btn_grid = QPushButton("Сетка")
        self.btn_grid.setCheckable(True)
        self.btn_grid.setFixedHeight(26)
        self.btn_grid.setToolTip("Показать все страницы миниатюрами")

        self._view_mode_group = QButtonGroup(self)
        self._view_mode_group.setExclusive(True)
        for bm in (self.btn_fit_w, self.btn_fit_p, self.btn_grid):
            self._view_mode_group.addButton(bm)
        self.btn_fit_w.setChecked(True)

        btn_z_out = QPushButton("−")
        btn_z_out.setFixedSize(28, 26)
        btn_z_in = QPushButton("+")
        btn_z_in.setFixedSize(28, 26)

        pbar.addWidget(self.pages_info_lbl, 1)
        pbar.addWidget(self.btn_prev_page)
        pbar.addWidget(self.cur_page_lbl)
        pbar.addWidget(self.btn_next_page)
        pbar.addSpacing(6)
        pbar.addWidget(self.btn_fit_w)
        pbar.addWidget(self.btn_fit_p)
        pbar.addWidget(self.btn_grid)
        pbar.addWidget(btn_z_out)
        pbar.addWidget(btn_z_in)
        root.addLayout(pbar)

        # ---- True WYSIWYG A4 QPrintPreviewWidget ----
        self._preview_printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        _configure_a4_printer(self._preview_printer)

        self.preview_widget = QPrintPreviewWidget(self._preview_printer, self)
        self.preview_widget.setViewMode(QPrintPreviewWidget.ViewMode.SinglePageView)
        self.preview_widget.paintRequested.connect(self._on_paint_requested)
        self.preview_widget.previewChanged.connect(self._update_page_nav_state)
        self.preview_widget.setStyleSheet("QPrintPreviewWidget { border: 1px solid #BDC3C7; border-radius: 6px; }")
        root.addWidget(self.preview_widget, 1)

        self.btn_prev_page.clicked.connect(lambda: self._step_page(-1))
        self.btn_next_page.clicked.connect(lambda: self._step_page(1))
        self.btn_fit_w.clicked.connect(self._set_mode_fit_width)
        self.btn_fit_p.clicked.connect(self._set_mode_fit_page)
        self.btn_grid.clicked.connect(self._set_mode_grid)
        btn_z_out.clicked.connect(lambda: self.preview_widget.zoomOut(1.15))
        btn_z_in.clicked.connect(lambda: self.preview_widget.zoomIn(1.15))

        # ---- Bottom Action Bar ----
        btns = QHBoxLayout()
        btn_pdf = QPushButton("Сохранить в PDF...")
        btn_pdf.setFixedHeight(30)
        btn_pdf.clicked.connect(self._export_pdf)

        btn_print = QPushButton("Печать...")
        btn_print.setObjectName("PrimaryBtn")
        btn_print.setFixedHeight(30)
        btn_print.clicked.connect(self._print_now)

        btn_close = QPushButton("Закрыть")
        btn_close.setFixedHeight(30)
        btn_close.clicked.connect(self.reject)

        btns.addWidget(btn_pdf)
        btns.addWidget(btn_print)
        btns.addStretch(1)
        btns.addWidget(btn_close)
        root.addLayout(btns)

        init_code = initial_category if initial_category in self._scope_radios else "all"
        self._scope_radios[init_code].setChecked(True)
        self._rebuild_brand_checks()
        self._refresh_preview_now()
        QTimer.singleShot(80, self._set_mode_fit_width)

    def _set_mode_fit_width(self) -> None:
        self._zoom_mode = "width"
        self.btn_fit_w.setChecked(True)
        self.preview_widget.setViewMode(QPrintPreviewWidget.ViewMode.SinglePageView)
        self.preview_widget.fitToWidth()
        self._update_page_nav_state()

    def _set_mode_fit_page(self) -> None:
        self._zoom_mode = "page"
        self.btn_fit_p.setChecked(True)
        self.preview_widget.setViewMode(QPrintPreviewWidget.ViewMode.SinglePageView)
        self.preview_widget.fitInView()
        self._update_page_nav_state()

    def _set_mode_grid(self) -> None:
        self._zoom_mode = "grid"
        self.btn_grid.setChecked(True)
        self.preview_widget.setViewMode(QPrintPreviewWidget.ViewMode.AllPagesView)
        self.preview_widget.fitInView()
        self._update_page_nav_state()

    def _reapply_zoom_mode(self) -> None:
        if self._zoom_mode == "page":
            self.preview_widget.setViewMode(QPrintPreviewWidget.ViewMode.SinglePageView)
            self.preview_widget.fitInView()
        elif self._zoom_mode == "grid":
            self.preview_widget.setViewMode(QPrintPreviewWidget.ViewMode.AllPagesView)
            self.preview_widget.fitInView()
        else:
            self.preview_widget.setViewMode(QPrintPreviewWidget.ViewMode.SinglePageView)
            self.preview_widget.fitToWidth()
        self._update_page_nav_state()

    def _step_page(self, delta: int) -> None:
        total = max(1, int(self.preview_widget.pageCount() or 1))
        cur = max(1, int(self.preview_widget.currentPage() or 1))
        nxt = max(1, min(total, cur + delta))
        self.preview_widget.setCurrentPage(nxt)
        self._update_page_nav_state()

    def _update_page_nav_state(self) -> None:
        total = max(1, int(self.preview_widget.pageCount() or (self._renderer.page_count if self._renderer else 1)))
        cur = max(1, min(total, int(self.preview_widget.currentPage() or 1)))
        self.cur_page_lbl.setText(f"{cur} / {total}")
        self.btn_prev_page.setEnabled(cur > 1)
        self.btn_next_page.setEnabled(cur < total)

    def _toggle_contacts_box(self, checked: bool) -> None:
        self.contacts_box.setVisible(checked)

    def _on_white_bg_toggled(self, checked: bool) -> None:
        self.config.set("price_print_white_bg", bool(checked))
        self._schedule_refresh()

    def _active_scope(self) -> str:
        for code, rb in self._scope_radios.items():
            if rb.isChecked():
                return code
        return "all"

    def _on_scope_changed(self, checked: bool) -> None:
        if not checked:
            return
        self._rebuild_brand_checks()
        self._schedule_refresh()

    def _rebuild_brand_checks(self) -> None:
        while self.brands_flow.count():
            it = self.brands_flow.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self._brand_checks.clear()

        scope = self._active_scope()
        brands: List[str] = []
        seen = set()
        for it in self.all_items:
            if scope != "all" and str(it.get("category") or "") != scope:
                continue
            br = str(it.get("brand") or "Прочие")
            if br not in seen:
                seen.add(br)
                brands.append(br)

        for br in brands:
            cb = QCheckBox(br)
            cb.setChecked(True)
            cb.toggled.connect(self._schedule_refresh)
            self._brand_checks[br] = cb
            self.brands_flow.addWidget(cb)

    def _on_contacts_edited(self) -> None:
        self.config.set("price_print_org", self.ed_org.text().strip(), autosave=False)
        self.config.set("price_print_title", self.ed_title.text().strip(), autosave=False)
        self.config.set("price_print_address", self.ed_address.text().strip(), autosave=False)
        self.config.set("price_print_phones", self.ed_phones.text().strip(), autosave=False)
        self.config.set("price_print_email", self.ed_email.text().strip(), autosave=False)
        self.config.set("price_print_web", self.ed_web.text().strip(), autosave=False)
        self.config.set("price_print_footer", self.ed_footer.text().strip(), autosave=True)
        self._schedule_refresh()

    def _filtered_items(self) -> List[Dict[str, Any]]:
        scope = self._active_scope()
        selected_brands = {b for b, cb in self._brand_checks.items() if cb.isChecked()}
        out = []
        for it in self.all_items:
            if scope != "all" and str(it.get("category") or "") != scope:
                continue
            if str(it.get("brand") or "Прочие") not in selected_brands:
                continue
            out.append(it)
        return out

    def _build_renderer(self) -> PriceDocumentRenderer:
        return PriceDocumentRenderer(
            items=self._filtered_items(),
            org_name=self.ed_org.text().strip(),
            title=self.ed_title.text().strip(),
            address=self.ed_address.text().strip(),
            phones=self.ed_phones.text().strip(),
            email=self.ed_email.text().strip(),
            web=self.ed_web.text().strip(),
            footer_note=self.ed_footer.text().strip(),
            detailed=self.rb_detailed.isChecked(),
            white_bg=self.chk_white_bg.isChecked(),
        )

    def _schedule_refresh(self) -> None:
        self._preview_timer.start()

    def _refresh_preview_now(self) -> None:
        self._renderer = self._build_renderer()
        n_pages = self._renderer.page_count
        n_items = len(self._renderer.items)
        self.pages_info_lbl.setText(
            f"Страниц A4: {n_pages}  •  Позиций: {n_items}  •  Точный предпросмотр (1-в-1 с PDF и печатью)"
        )
        self.preview_widget.updatePreview()
        QTimer.singleShot(40, self._reapply_zoom_mode)

    def _on_paint_requested(self, printer: QPrinter) -> None:
        if self._renderer is None:
            self._renderer = self._build_renderer()
        self._renderer.render_to_printer(printer)

    def _print_now(self) -> None:
        self._on_contacts_edited()
        renderer = self._build_renderer()
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        _configure_a4_printer(printer)
        dlg = QPrintDialog(printer, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            _configure_a4_printer(printer)
            renderer.render_to_printer(printer)
            self.accept()

    def _export_pdf(self) -> None:
        self._on_contacts_edited()
        default_name = f"Прайс_Экселент-Псков_{datetime.now().strftime('%Y-%m-%d')}.pdf"
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить прайс в PDF", default_name, "PDF (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        renderer = self._build_renderer()
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(path)
        _configure_a4_printer(printer)
        renderer.render_to_printer(printer)
        QMessageBox.information(
            self,
            "PDF сохранён",
            f"Фирменный прайс-лист ({renderer.page_count} стр.) сохранён:\n{path}",
        )
