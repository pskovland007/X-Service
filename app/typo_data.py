import json
import os
import re
from typing import Any, Dict, List, Tuple

# Strictly 3 statuses (NO "Выдано"!)
TYPO_STATUSES: List[Tuple[str, str]] = [
    ("new", "Новый"),
    ("in_progress", "В работе"),
    ("done", "Готов"),
]

TYPO_STATUS_LABELS: Dict[str, str] = dict(TYPO_STATUSES)
TYPO_STATUS_BY_LABEL: Dict[str, str] = {lbl.lower(): code for code, lbl in TYPO_STATUSES}

TYPO_STATUS_STYLE: Dict[str, Dict[str, str]] = {
    "new": {
        "bg": "#FEF5E7",
        "border": "#F5B041",
        "text": "#B9770E",
        "dot": "#E67E22",
    },
    "in_progress": {
        "bg": "#EBF5FB",
        "border": "#85C1E9",
        "text": "#1B4F72",
        "dot": "#2E86C1",
    },
    "done": {
        "bg": "#EAFAF1",
        "border": "#82E0AA",
        "text": "#145A32",
        "dot": "#198744",
    },
}

TYPO_CATEGORIES: List[str] = [
    "Фотопечать",
    "Печать документов",
    "Копирование и скан",
    "Постпечатная обработка",
    "Полиграфия и дизайн",
]

# Base catalog of print-shop / copy-center / photo services (editable by staff!)
DEFAULT_TYPO_SERVICES: List[Dict[str, Any]] = [
    # --- Фотопечать ---
    {"category": "Фотопечать", "name": "Фото 10×15 глянцевая", "unit": "шт", "price": 25},
    {"category": "Фотопечать", "name": "Фото 10×15 матовая", "unit": "шт", "price": 25},
    {"category": "Фотопечать", "name": "Фото 15×20 глянцевая", "unit": "шт", "price": 55},
    {"category": "Фотопечать", "name": "Фото 15×20 матовая", "unit": "шт", "price": 55},
    {"category": "Фотопечать", "name": "Фото 20×30 (А4) глянцевая", "unit": "шт", "price": 110},
    {"category": "Фотопечать", "name": "Фото 20×30 (А4) матовая", "unit": "шт", "price": 110},
    {"category": "Фотопечать", "name": "Фото 30×40 (А3)", "unit": "шт", "price": 250},
    {"category": "Фотопечать", "name": "Фото на документы (комплект 4–6 шт)", "unit": "компл.", "price": 350},
    {"category": "Фотопечать", "name": "Печать Polaroid / мини-фото", "unit": "шт", "price": 30},
    # --- Печать документов ---
    {"category": "Печать документов", "name": "Печать А4 ч/б (80 г/м²)", "unit": "стр.", "price": 10},
    {"category": "Печать документов", "name": "Печать А4 ч/б двусторонняя", "unit": "лист", "price": 18},
    {"category": "Печать документов", "name": "Печать А4 цветная (текст / графика)", "unit": "стр.", "price": 30},
    {"category": "Печать документов", "name": "Печать А4 цветная (полная заливка)", "unit": "стр.", "price": 55},
    {"category": "Печать документов", "name": "Печать А3 ч/б (80 г/м²)", "unit": "стр.", "price": 25},
    {"category": "Печать документов", "name": "Печать А3 ч/б двусторонняя", "unit": "лист", "price": 45},
    {"category": "Печать документов", "name": "Печать А3 цветная", "unit": "стр.", "price": 75},
    {"category": "Печать документов", "name": "Печать А4 на плотной бумаге (160–300 г/м²)", "unit": "лист", "price": 60},
    {"category": "Печать документов", "name": "Печать А3 на плотной бумаге (160–300 г/м²)", "unit": "лист", "price": 120},
    # --- Копирование и скан ---
    {"category": "Копирование и скан", "name": "Ксерокопия А4 ч/б", "unit": "стр.", "price": 10},
    {"category": "Копирование и скан", "name": "Ксерокопия А4 цветная", "unit": "стр.", "price": 35},
    {"category": "Копирование и скан", "name": "Ксерокопия А3 ч/б", "unit": "стр.", "price": 25},
    {"category": "Копирование и скан", "name": "Сканирование А4", "unit": "стр.", "price": 15},
    {"category": "Копирование и скан", "name": "Сканирование А3", "unit": "стр.", "price": 35},
    {"category": "Копирование и скан", "name": "Отправка скана на почту / мессенджер", "unit": "усл.", "price": 30},
    # --- Постпечатная обработка ---
    {"category": "Постпечатная обработка", "name": "Ламинирование А4", "unit": "лист", "price": 60},
    {"category": "Постпечатная обработка", "name": "Ламинирование А3", "unit": "лист", "price": 120},
    {"category": "Постпечатная обработка", "name": "Ламинирование А5 / А6", "unit": "шт", "price": 40},
    {"category": "Постпечатная обработка", "name": "Брошюровка на пружину (до 50 л.)", "unit": "шт", "price": 150},
    {"category": "Постпечатная обработка", "name": "Брошюровка на пружину (50–150 л.)", "unit": "шт", "price": 250},
    {"category": "Постпечатная обработка", "name": "Резка по формату", "unit": "усл.", "price": 50},
    {"category": "Постпечатная обработка", "name": "Скругление углов / биговка", "unit": "усл.", "price": 50},
    # --- Полиграфия и дизайн ---
    {"category": "Полиграфия и дизайн", "name": "Визитки односторонние (100 шт)", "unit": "компл.", "price": 500},
    {"category": "Полиграфия и дизайн", "name": "Визитки двусторонние (100 шт)", "unit": "компл.", "price": 700},
    {"category": "Полиграфия и дизайн", "name": "Листовки А5 / Еврофлаер", "unit": "шт", "price": 25},
    {"category": "Полиграфия и дизайн", "name": "Грамота / сертификат / бейдж", "unit": "шт", "price": 70},
    {"category": "Полиграфия и дизайн", "name": "Правка макета / простая вёрстка", "unit": "усл.", "price": 200},
]


def normalize_typo_status(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if s in TYPO_STATUS_LABELS:
        return s
    if s in TYPO_STATUS_BY_LABEL:
        return TYPO_STATUS_BY_LABEL[s]
    if "работ" in s or "prog" in s:
        return "in_progress"
    if "готов" in s or "выполн" in s or "done" in s:
        return "done"
    return "new"


def parse_json_list(raw: Any) -> List[Dict[str, Any]]:
    if isinstance(raw, list):
        return [dict(x) for x in raw if isinstance(x, dict)]
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [dict(x) for x in parsed if isinstance(x, dict)]
        except Exception:
            pass
    return []


def calc_order_total(items: List[Dict[str, Any]]) -> int:
    total = 0
    for it in items or []:
        qty = max(0, int(it.get("qty") or 0))
        price = max(0, int(it.get("price") or 0))
        total += qty * price
    return total


def format_rub(val: int) -> str:
    n = int(val or 0)
    return f"{n:,} ₽".replace(",", " ")


def format_file_size(num_bytes: int) -> str:
    n = max(0, int(num_bytes or 0))
    if n < 1024:
        return f"{n} Б"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} КБ"
    return f"{n / (1024 * 1024):.1f} МБ"


def sanitize_typo_filename(name: str) -> str:
    base = os.path.basename((name or "").strip())
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", base).strip(" .")
    if not base:
        base = "file.bin"
    return base[:140]


def format_order_works_summary(items: List[Dict[str, Any]], max_items: int = 2) -> str:
    if not items:
        return "Работы не указаны"
    parts = []
    for it in items[:max_items]:
        nm = str(it.get("name") or "").strip()
        qty = int(it.get("qty") or 1)
        unit = str(it.get("unit") or "шт").strip()
        if nm:
            parts.append(f"{nm} ({qty} {unit})")
    if len(items) > max_items:
        parts.append(f"+{len(items) - max_items}")
    return ", ".join(parts)
