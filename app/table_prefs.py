from copy import deepcopy
from typing import Any, Dict, List

AVAILABLE_FONTS: List[str] = [
    "Segoe UI",
    "Calibri",
    "Arial",
    "Verdana",
    "Tahoma",
]

DENSITY_ROW_HEIGHT = {
    "compact": 24,
    "normal": 29,
    "comfortable": 35,
}

# Client separation visual styles (matching the 3 approved mockups)
CLIENT_SEP_STYLES = [
    ("line", "Вариант 1: Тонкая линия между клиентами"),
    ("blocks", "Вариант 2: Мягкий фон по блокам клиентов"),
    ("rail", "Вариант 3: Тонкая боковая скобка слева"),
    ("none", "Без разделения клиентов"),
]

GRID_STYLES = [
    ("both", "Полная сетка"),
    ("horizontal", "Только горизонтальные линии"),
    ("none", "Без линий сетки"),
]

EMPLOYEE_DEFAULT_ALIGNMENTS = {
    "0": "left",    # Клиент
    "1": "left",    # Картридж
    "2": "center",  # №
    "3": "left",    # Вып. работа
    "4": "center",  # Сотрудник
    "5": "center",  # Дата
    "6": "center",  # Износ
}

SEARCH_DEFAULT_ALIGNMENTS = {
    "0": "center",  # Файл
    "1": "center",  # Лист
    "2": "left",    # Клиент
    "3": "left",    # Картридж
    "4": "center",  # №
    "5": "left",    # Вып. работа
    "6": "center",  # Мастер
    "7": "center",  # Дата
    "8": "center",  # Износ
}


def default_table_prefs(is_search: bool = False) -> Dict[str, Any]:
    return {
        "scale_pct": 100,
        "font_family": "Segoe UI",
        "mono_number": False,
        "density": "normal",
        "grid_style": "horizontal",
        "word_wrap": False,
        "day_gap": True,
        "client_sep": "line",  # "line" | "blocks" | "rail" | "none"
        "alignments": deepcopy(SEARCH_DEFAULT_ALIGNMENTS if is_search else EMPLOYEE_DEFAULT_ALIGNMENTS),
        "hidden_columns": [],
    }


def merge_table_prefs(saved: Any, is_search: bool = False) -> Dict[str, Any]:
    base = default_table_prefs(is_search=is_search)
    if not isinstance(saved, dict):
        return base
    for k in ("scale_pct", "font_family", "mono_number", "density", "grid_style", "word_wrap", "day_gap", "client_sep"):
        if k in saved:
            base[k] = saved[k]
    if isinstance(saved.get("alignments"), dict):
        base["alignments"].update(saved["alignments"])
    if isinstance(saved.get("hidden_columns"), list):
        base["hidden_columns"] = [int(c) for c in saved["hidden_columns"] if isinstance(c, (int, float))]
    return base
