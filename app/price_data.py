PRICE_DATA_VERSION = "2026-02-13-v2"

import json
import re
from typing import Any, Dict, List, Optional, Tuple

PRICE_CATEGORIES: List[Tuple[str, str]] = [
    ("laser_mono", "Лазерные Ч/Б"),
    ("laser_color", "Лазерные Цветные"),
    ("inkjet", "Струйные"),
    ("repair_office", "Ремонт оргтехники"),
    ("repair_pc", "Ремонт ПК и ноутбуков"),
]

SERVICE_PRICE_CATEGORIES = {"repair_office", "repair_pc"}


def is_service_category(cat: str) -> bool:
    return str(cat or "").strip() in SERVICE_PRICE_CATEGORIES


CATEGORY_LABELS: Dict[str, str] = dict(PRICE_CATEGORIES)
CATEGORY_BY_LABEL: Dict[str, str] = {v.lower(): k for k, v in PRICE_CATEGORIES}
CATEGORY_BY_LABEL.update(
    {
        "лазерные монохромные": "laser_mono",
        "лазерные ч/б": "laser_mono",
        "монохромные": "laser_mono",
        "лазерные цветные": "laser_color",
        "цветные": "laser_color",
        "струйные": "inkjet",
        "струйные (и снпч)": "inkjet",
        "ремонт оргтехники": "repair_office",
        "оргтехника": "repair_office",
        "ремонт пк и ноутбуков": "repair_pc",
        "ремонт пк": "repair_pc",
        "пк и ноутбуки": "repair_pc",
    }
)

REPAIR_FIELDS: List[Tuple[str, str, str]] = [
    ("drum", "Барабан", "Замена фотобарабана"),
    ("blade", "Ракель", "Замена ракеля"),
    ("pcr", "Ролик заряда", "Замена ролика заряда (PCR)"),
    ("doctor", "Дозирующее", "Замена дозирующего лезвия"),
    ("mag_roller", "Магн. вал", "Замена магнитного вала"),
    ("chip", "Чип", "Замена чипа"),
    ("full", "Восстановление", "Восстановление (барабан + ролик заряда + ракель, без заправки)"),
]

REPAIR_LABEL_BY_KEY: Dict[str, str] = {k: short for k, short, _ in REPAIR_FIELDS}

CONSTRUCT_TYPES_LASER: List[str] = [
    "Всё-в-одном",
    "Тонер-картридж",
    "Туба",
]

CONSTRUCT_TYPES_INKJET: List[str] = [
    "Чёрный (с головкой)",
    "Цветной 3-в-1 (с головкой)",
    "Чернильница (1 цвет)",
    "Пигментный (1 цвет)",
    "Плоттерный (1 цвет)",
    "Донорная ёмкость (СНПЧ)",
    "Комплект CMYK (4 цвета)",
]

CONSTRUCT_TYPES_SERVICE: List[str] = [
    "Фиксированная",
    "От цены",
    "От цены + компл.",
    "За час",
]

CONSTRUCT_REPAIR_PRESETS: Dict[str, List[str]] = {
    "Всё-в-одном": ["drum", "full", "chip"],
    "Тонер-картридж": ["drum", "chip"],
    "Туба": ["chip"],
}

DEFAULT_BRANDS_BY_CATEGORY: Dict[str, List[str]] = {
    "laser_mono": ["HP", "Canon", "Kyocera", "Samsung", "Xerox", "Brother", "Pantum", "Ricoh", "Прочие"],
    "laser_color": ["HP", "Canon", "Kyocera", "Samsung", "Xerox", "Прочие"],
    "inkjet": ["Canon", "HP", "Epson / СНПЧ"],
    "repair_office": ["ТО и профилактика", "Диагностика"],
    "repair_pc": ["Диагностика и обслуживание", "Ремонт и настройка", "Выезд и удалённо"],
}


def format_service_price(price: int, construct_type: str = "") -> str:
    val = int(price or 0)
    if val <= 0:
        return "—"
    num_s = f"{val:,}".replace(",", " ")
    ct = (construct_type or "").strip().lower()
    if "компл" in ct:
        return f"от {num_s} ₽ + компл."
    if "от" in ct:
        return f"от {num_s} ₽"
    if "час" in ct:
        return f"{num_s} ₽/час"
    return f"{num_s} ₽"


def parse_repairs_json(raw: Any) -> Dict[str, Dict[str, Any]]:
    if isinstance(raw, dict):
        d = raw
    else:
        try:
            d = json.loads(str(raw or "{}"))
            if not isinstance(d, dict):
                d = {}
        except Exception:
            d = {}
    out: Dict[str, Dict[str, Any]] = {}
    for key, _short, _long in REPAIR_FIELDS:
        entry = d.get(key)
        if isinstance(entry, dict):
            out[key] = {
                "enabled": bool(entry.get("enabled", False)),
                "price": int(entry.get("price") or 0),
                "cogs": int(entry.get("cogs") or 0),
            }
        else:
            out[key] = {"enabled": False, "price": 0, "cogs": 0}
    return out


def _model_tokens(text: str) -> List[str]:
    s = (text or "").strip().lower()
    if not s:
        return []
    return [t for t in re.findall(r"[a-zа-я0-9-]+", s) if len(t) >= 2]


def find_matching_price_item(cartridge_name: str, price_items: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Smart matcher linking workshop cartridge names (e.g. '85A', 'pantum 211', 'TK-1200') to price catalog."""
    q = (cartridge_name or "").strip().lower()
    if not q or not price_items:
        return None

    cart_items = [it for it in price_items if not is_service_category(str(it.get("category") or ""))]
    if not cart_items:
        return None

    for it in cart_items:
        if str(it.get("cartridge") or "").strip().lower() == q:
            return it

    q_tokens = _model_tokens(q)
    q_compact = re.sub(r"[^a-zа-я0-9]", "", q)

    best_item = None
    best_score = 0
    for it in cart_items:
        c_name = str(it.get("cartridge") or "").lower()
        c_tokens = _model_tokens(c_name)
        c_compact = re.sub(r"[^a-zа-я0-9]", "", c_name)
        score = 0

        if q_compact and q_compact in c_compact:
            score += 60
        for tok in q_tokens:
            if tok in c_tokens:
                score += 45 if any(ch.isdigit() for ch in tok) else 15
            elif len(tok) >= 3 and any(tok in ct for ct in c_tokens):
                score += 25 if any(ch.isdigit() for ch in tok) else 5

        brand_low = str(it.get("brand") or "").lower()
        if brand_low and brand_low != "прочие" and brand_low in q:
            score += 20

        if score > best_score:
            best_score = score
            best_item = it

    return best_item if best_score >= 45 else None


def estimate_record_sale_price(record: Dict[str, Any], price_items: List[Dict[str, Any]]) -> int:
    """
    Estimates total client sale price (₽) for a journal record based on the Price catalog.
    Used automatically in Print / PDF when 'Показать продажную стоимость' is enabled.
    """
    cart = str(record.get("cartridge") or "").strip()
    item = find_matching_price_item(cart, price_items)
    if not item:
        return 0

    work_low = str(record.get("work") or "").lower()
    repairs = parse_repairs_json(item.get("repairs_json") or item.get("repairs"))
    total = 0

    is_inkjet = item.get("category") == "inkjet"
    if "заправк" in work_low or "запарвк" in work_low:
        if is_inkjet and "оригинал" in work_low and int(item.get("refill_orig_price") or 0) > 0:
            total += int(item["refill_orig_price"])
        else:
            total += int(item.get("refill_price") or 0)

    if not is_inkjet:
        keyword_map = [
            ("full", ("полный", "восстановлен")),
            ("drum", ("барабан", "фотобарабан")),
            ("blade", ("ракел",)),
            ("pcr", ("ролик заряда", "pcr")),
            ("doctor", ("дозирующ",)),
            ("mag_roller", ("магн",)),
            ("chip", ("чип",)),
        ]
        full_entry = repairs.get("full") or {}
        if any(k in work_low for k in ("полный", "восстановлен")) and full_entry.get("enabled") and full_entry.get("price", 0) > 0:
            total += int(full_entry["price"])
        else:
            for rkey, kws in keyword_map:
                if rkey == "full":
                    continue
                if any(k in work_low for k in kws):
                    entry = repairs.get(rkey) or {}
                    if entry.get("enabled") and int(entry.get("price") or 0) > 0:
                        total += int(entry["price"])

    return total


DEFAULT_PRICE_ITEMS: List[Dict[str, Any]] = json.loads(r"""
[
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CE285A (85A)",
    "printers": "HP LJ Pro P1102 / P1102w / M1132 / M1212nf / M1214 / M1217",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1600,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "Аналог Canon 725"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "Q2612A (12A)",
    "printers": "HP LJ M1005 / 1010 / 1012 / 1015 / 1018 / 1020 / 1022 / 3015 / 3020 / 3030 / 3050 / 3052 / 3055",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "Без чипа; аналог Canon 703 / FX-10"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CE278A (78A)",
    "printers": "HP LJ Pro P1566 / P1606 / M1536",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2100,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "Аналог Canon 728"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CB435A (35A)",
    "printers": "HP LJ P1005 / P1006",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "Аналог Canon 712"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CB436A (36A)",
    "printers": "HP LJ M1120 / M1522 / P1505",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог Canon 713"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF283A / CF283X (83A)",
    "printers": "HP LJ Pro M125 / M126 / M127 / M128 / M201 / M225",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог Canon 737"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CE505A (05A)",
    "printers": "HP LJ P2035 / P2055",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог Canon 719"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CE505X (05X)",
    "printers": "HP LJ P2055d / P2055dn",
    "construct_type": "Всё-в-одном",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 550,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог Canon 719H"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF280A (80A)",
    "printers": "HP LJ Pro 400 M401 / M425dn / M425dw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF280X (80X)",
    "printers": "HP LJ Pro 400 M401 / M425dn / M425dw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Повышенный ресурс"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF226A (26A)",
    "printers": "HP LJ Pro M402 / M426",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3100,
    "volume_ml": "",
    "refill_price": 550,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог Canon 052"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF226X (26X)",
    "printers": "HP LJ Pro M402 / M426",
    "construct_type": "Всё-в-одном",
    "yield_pages": 9000,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог Canon 052H"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF259A / W1510A (59A / 151A)",
    "printers": "HP LJ Pro M304a / M404dn / M404dw / M404n / M428dw / M428fdn / M428fdw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог Canon 057; 151A — 500 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF259X / W1510X (59X / 151X)",
    "printers": "HP LJ Pro M404 / M428 / 4003",
    "construct_type": "Всё-в-одном",
    "yield_pages": 10000,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог Canon 057H"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF218A (18A)",
    "printers": "HP LJ Pro M104 / M132",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1400,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Барабан отдельно (CF219A)"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF218X (18X)",
    "printers": "HP LJ Pro M104 / M132",
    "construct_type": "Тонер-картридж",
    "yield_pages": 2300,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Повышенный ресурс"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF218AL (18AL)",
    "printers": "HP LJ Pro M104 / M132",
    "construct_type": "Тонер-картридж",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Увеличенный ресурс"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF244A (44A)",
    "printers": "HP LJ Pro M15a / M15w / M28a / M28w",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1000,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "CF244AL — 500 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF230A (30A)",
    "printers": "HP LJ Pro M203 / M227",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1600,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Барабан отдельно (CF232A)"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF230X (30X)",
    "printers": "HP LJ Pro M203 / M227",
    "construct_type": "Тонер-картридж",
    "yield_pages": 3500,
    "volume_ml": "",
    "refill_price": 550,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Повышенный ресурс"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF233A (33A)",
    "printers": "HP LJ Pro M106 / M134",
    "construct_type": "Тонер-картридж",
    "yield_pages": 2300,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "W1106A (106A)",
    "printers": "HP Laser 107a / 107w / MFP 135a / 135w / 137fnw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1000,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 600,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Без чипа 400 ₽ (после прошивки), чип +200 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "W1500A (150A)",
    "printers": "HP LJ M111a / M111w / M141a / M141w",
    "construct_type": "Всё-в-одном",
    "yield_pages": 975,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "W1360A (136A)",
    "printers": "HP LJ M211 / M236",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1150,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "W1360X — 500 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "W1360X (136X)",
    "printers": "HP LJ M211 / M236",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2600,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Повышенный ресурс"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "C7115A (15A)",
    "printers": "HP LJ 1000 / 1005 / 1200 / 1220 / 3300 / 3320 / 3330 / 3380",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "C7115X (15X)",
    "printers": "HP LJ 1200 / 1220 / 3300 / 3330 / 3380",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3500,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "Q2613A / Q2613X (13A)",
    "printers": "HP LaserJet 1300",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Q2613X — 3500 стр."
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "C4092A (92A)",
    "printers": "HP LaserJet 1100 / 1100A / 3200",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "Q5949A (49A)",
    "printers": "HP LJ 1160 / 1320 / 3390 / 3392",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "Q5949X (49X)",
    "printers": "HP LJ 1320 / 3390 / 3392",
    "construct_type": "Всё-в-одном",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "Q7553A (53A)",
    "printers": "HP LJ P2014 / P2015 / M2727",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "Q7553X (53X)",
    "printers": "HP LJ P2015 / M2727",
    "construct_type": "Всё-в-одном",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "Q6511A / Q6511X (11A)",
    "printers": "HP LJ 2410 / 2420 / 2430",
    "construct_type": "Всё-в-одном",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 950,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "Q7551A (51A)",
    "printers": "HP LJ P3005 / M3027 / M3035",
    "construct_type": "Всё-в-одном",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 900,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1430,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "Q7551X (51X)",
    "printers": "HP LJ P3005 / M3027 / M3035",
    "construct_type": "Всё-в-одном",
    "yield_pages": 12000,
    "volume_ml": "",
    "refill_price": 1500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 900,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1430,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CE255A (55A)",
    "printers": "HP LJ P3015 / M521 / M525",
    "construct_type": "Всё-в-одном",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 900,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1430,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CE255X (55X)",
    "printers": "HP LJ P3015 / M521 / M525",
    "construct_type": "Всё-в-одном",
    "yield_pages": 12000,
    "volume_ml": "",
    "refill_price": 1500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 900,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1430,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "C4127A (27A)",
    "printers": "HP LJ 4000 / 4050",
    "construct_type": "Всё-в-одном",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 900,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1430,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "C4127X (27X)",
    "printers": "HP LJ 4000 / 4050",
    "construct_type": "Всё-в-одном",
    "yield_pages": 10000,
    "volume_ml": "",
    "refill_price": 1500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 900,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1430,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "C4129X / CZ192A (29X / 93A)",
    "printers": "HP LJ 5000 / 5100 / M435 / M701 / M706",
    "construct_type": "Всё-в-одном",
    "yield_pages": 10000,
    "volume_ml": "",
    "refill_price": 950,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 900,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1430,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "Q7516A (16A)",
    "printers": "HP LJ 5200",
    "construct_type": "Всё-в-одном",
    "yield_pages": 12000,
    "volume_ml": "",
    "refill_price": 950,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 900,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1430,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF287A (87A)",
    "printers": "HP LJ Enterprise M506 / M527",
    "construct_type": "Всё-в-одном",
    "yield_pages": 9000,
    "volume_ml": "",
    "refill_price": 900,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF287X (87X)",
    "printers": "HP LJ Enterprise M506 / M527",
    "construct_type": "Всё-в-одном",
    "yield_pages": 18000,
    "volume_ml": "",
    "refill_price": 1300,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF256A (56A)",
    "printers": "HP LaserJet MFP M436",
    "construct_type": "Тонер-картридж",
    "yield_pages": 7400,
    "volume_ml": "",
    "refill_price": 1000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка 1000 ₽, чип +500 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF256X (56X)",
    "printers": "HP LaserJet MFP M436",
    "construct_type": "Тонер-картридж",
    "yield_pages": 13700,
    "volume_ml": "",
    "refill_price": 1600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка 1600 ₽, чип +500 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "W1335A (335A)",
    "printers": "HP LaserJet MFP M438n / M442dn / M443nda",
    "construct_type": "Тонер-картридж",
    "yield_pages": 7400,
    "volume_ml": "",
    "refill_price": 900,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка 900 ₽, чип +200 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "W1335X (335X)",
    "printers": "HP LaserJet MFP M438n / M442dn / M443nda",
    "construct_type": "Тонер-картридж",
    "yield_pages": 13700,
    "volume_ml": "",
    "refill_price": 1300,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Повышенный ресурс, чип +200 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF237A (37A)",
    "printers": "HP LJ M607n / M608n / M608dn",
    "construct_type": "Всё-в-одном",
    "yield_pages": 11000,
    "volume_ml": "",
    "refill_price": 1200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 600,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 150,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1130,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип +150 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CC364A (64A)",
    "printers": "HP LaserJet P4014 / P4015 / P4515",
    "construct_type": "Всё-в-одном",
    "yield_pages": 12000,
    "volume_ml": "",
    "refill_price": 950,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 900,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1430,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CC364X (64X)",
    "printers": "HP LaserJet P4015 / P4515",
    "construct_type": "Всё-в-одном",
    "yield_pages": 24000,
    "volume_ml": "",
    "refill_price": 1700,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 900,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1430,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CE390A (90A)",
    "printers": "HP LJ Enterprise 600 M601 / M602 / M603 / M4555",
    "construct_type": "Всё-в-одном",
    "yield_pages": 12000,
    "volume_ml": "",
    "refill_price": 1200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 600,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1430,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CE390X (90X)",
    "printers": "HP LJ Enterprise 600 M602 / M603 / M4555",
    "construct_type": "Всё-в-одном",
    "yield_pages": 24000,
    "volume_ml": "",
    "refill_price": 1800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 600,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1430,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "Q5942A (42A)",
    "printers": "HP LaserJet 4250 / 4350",
    "construct_type": "Всё-в-одном",
    "yield_pages": 10000,
    "volume_ml": "",
    "refill_price": 1500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 900,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1430,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "Q5942X (42X)",
    "printers": "HP LaserJet 4250 / 4350",
    "construct_type": "Всё-в-одном",
    "yield_pages": 20000,
    "volume_ml": "",
    "refill_price": 2200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 900,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1430,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "Q1339A (39A)",
    "printers": "HP LaserJet 4300",
    "construct_type": "Всё-в-одном",
    "yield_pages": 18000,
    "volume_ml": "",
    "refill_price": 2200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 900,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1430,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "FX-10",
    "printers": "Canon FAX-L100 / L120 / L140 / L160 / MF4018 / MF4120 / MF4140 / MF4150 / MF4270 / MF4660 / MF4690",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "Без чипа; аналог HP 12A"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 703",
    "printers": "Canon LBP-2900 / LBP-3000",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "Без чипа; аналог HP 12A"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 725",
    "printers": "Canon LBP-6000 / LBP-6020 / LBP-6030 / MF3010",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1600,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог HP 85A"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 728",
    "printers": "Canon MF4410 / MF4430 / MF4450 / MF4550 / MF4730 / MF4870",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2100,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "Аналог HP 78A"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 712",
    "printers": "Canon i-SENSYS LBP3010 / LBP3100",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог HP 35A"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 713",
    "printers": "Canon i-SENSYS LBP3250",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог HP 36A"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 737",
    "printers": "Canon i-SENSYS MF211 / MF212w / MF216n / MF217w / MF226dn / MF229dw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2400,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог HP 83A"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 719",
    "printers": "Canon LBP6300 / 6300dn / 6650dn / MF5840dn / MF5880dn",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2100,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог HP 05A"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 719H",
    "printers": "Canon LBP6300 / 6650dn / MF5840dn / MF5880dn",
    "construct_type": "Всё-в-одном",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог HP 05X"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "EP-22",
    "printers": "Canon LBP-800 / LBP-810 / LBP-1120",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "EP-25",
    "printers": "Canon LBP-1210",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "EP-27",
    "printers": "Canon LBP-3200 / MF3110 / MF3228 / MF3240 / MF5630 / MF5650 / MF5730 / MF5750 / MF5770",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "E-16 / E-30",
    "printers": "Canon FC-108 / FC-128 / FC-200 / FC-208 / FC-220 / FC-228 / FC-336 / PC-860 / PC-880 / PC-890",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 930,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "E-30 — 4000 стр."
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 047",
    "printers": "Canon LBP112 / LBP113w / MF112 / MF113w",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1600,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Барабан отдельно (049)"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 051",
    "printers": "Canon LBP162dw / MF264dw / MF267dw / MF269dw",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1700,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Барабан отдельно (051 Drum)"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 052",
    "printers": "Canon MF421dw / LBP212 / LBP214 / LBP215",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3100,
    "volume_ml": "",
    "refill_price": 550,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог HP 26A"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 052H",
    "printers": "Canon MF421dw / LBP212 / LBP214 / LBP215",
    "construct_type": "Всё-в-одном",
    "yield_pages": 9200,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог HP 26X"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 057",
    "printers": "Canon LBP228x / LBP226dw / LBP223dw / MF443dw / MF445dw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3100,
    "volume_ml": "",
    "refill_price": 550,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог HP 59A"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 057H",
    "printers": "Canon LBP228x / LBP226dw / LBP223dw / MF443dw / MF445dw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 10000,
    "volume_ml": "",
    "refill_price": 700,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Аналог HP 59X"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 041",
    "printers": "Canon i-SENSYS LBP312x",
    "construct_type": "Всё-в-одном",
    "yield_pages": 10000,
    "volume_ml": "",
    "refill_price": 1400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1230,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 041H",
    "printers": "Canon i-SENSYS LBP312x",
    "construct_type": "Всё-в-одном",
    "yield_pages": 20000,
    "volume_ml": "",
    "refill_price": 2800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": true,
        "price": 1230,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "C-EXV18",
    "printers": "Canon iR-1018 / 1019 / 1020 / 1022 / 1024",
    "construct_type": "Туба",
    "yield_pages": 8400,
    "volume_ml": "",
    "refill_price": 900,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба копира"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "C-EXV33",
    "printers": "Canon iR-2520 / 2525 / 2530 / 2535 / 2545",
    "construct_type": "Туба",
    "yield_pages": 14600,
    "volume_ml": "",
    "refill_price": 900,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба копира А3"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "C-EXV50",
    "printers": "Canon iR-1435 / 1435i / 1435iF",
    "construct_type": "Туба",
    "yield_pages": 17000,
    "volume_ml": "",
    "refill_price": 1900,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба копира"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-1110",
    "printers": "Kyocera FS-1040 / 1020MFP / 1120MFP",
    "construct_type": "Туба",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-1120",
    "printers": "Kyocera FS-1060dn / 1025MFP / 1125MFP",
    "construct_type": "Туба",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-1248",
    "printers": "Kyocera ECOSYS MA2000 / PA2000",
    "construct_type": "Туба",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-110",
    "printers": "Kyocera KM-1016 / 1116 / FS-720 / 820 / 920",
    "construct_type": "Туба",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 890,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-130",
    "printers": "Kyocera FS-1300D / 1300DN / FS-1018 / 1118 / 1028 / 1128",
    "construct_type": "Туба",
    "yield_pages": 7200,
    "volume_ml": "",
    "refill_price": 890,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-160",
    "printers": "Kyocera FS-1120D",
    "construct_type": "Туба",
    "yield_pages": 7000,
    "volume_ml": "",
    "refill_price": 890,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-170",
    "printers": "Kyocera FS-1320d / 1320dn / 1370dn / ECOSYS P2135d / P2135dn",
    "construct_type": "Туба",
    "yield_pages": 7200,
    "volume_ml": "",
    "refill_price": 890,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-1100",
    "printers": "Kyocera FS-1110 / FS-1024MFP / FS-1124MFP",
    "construct_type": "Туба",
    "yield_pages": 7000,
    "volume_ml": "",
    "refill_price": 890,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-1200",
    "printers": "Kyocera ECOSYS P2335d / P2335dw / M2235dn / M2735dn / M2835dw",
    "construct_type": "Туба",
    "yield_pages": 7000,
    "volume_ml": "",
    "refill_price": 890,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-1130",
    "printers": "Kyocera FS-1030MFP / FS-1130MFP / ECOSYS M2030dn / M2530dn",
    "construct_type": "Туба",
    "yield_pages": 7200,
    "volume_ml": "",
    "refill_price": 890,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-1140",
    "printers": "Kyocera FS-1035MFP / FS-1135MFP / ECOSYS M2035dn / M2535dn",
    "construct_type": "Туба",
    "yield_pages": 7200,
    "volume_ml": "",
    "refill_price": 890,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-1150",
    "printers": "Kyocera ECOSYS P2235dn / P2235dw / M2135dn / M2635dn / M2735dw",
    "construct_type": "Туба",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 890,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-1160",
    "printers": "Kyocera ECOSYS P2040dn / P2040dw",
    "construct_type": "Туба",
    "yield_pages": 7200,
    "volume_ml": "",
    "refill_price": 890,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-1170",
    "printers": "Kyocera ECOSYS M2040dn / M2540dn / M2640idw",
    "construct_type": "Туба",
    "yield_pages": 7200,
    "volume_ml": "",
    "refill_price": 890,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-340",
    "printers": "Kyocera FS-2020",
    "construct_type": "Туба",
    "yield_pages": 12000,
    "volume_ml": "",
    "refill_price": 1280,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-350",
    "printers": "Kyocera FS-3920 / 3040 / 3140",
    "construct_type": "Туба",
    "yield_pages": 15000,
    "volume_ml": "",
    "refill_price": 1280,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-360 / TK-65",
    "printers": "Kyocera FS-4020",
    "construct_type": "Туба",
    "yield_pages": 20000,
    "volume_ml": "",
    "refill_price": 1680,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-410",
    "printers": "Kyocera KM-1620 / 1635 / 2020 / 2035 / 2050",
    "construct_type": "Туба",
    "yield_pages": 15000,
    "volume_ml": "",
    "refill_price": 1400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-435",
    "printers": "Kyocera TASKalfa 180 / 181",
    "construct_type": "Туба",
    "yield_pages": 15000,
    "volume_ml": "",
    "refill_price": 1400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-450",
    "printers": "Kyocera FS-6970DN",
    "construct_type": "Туба",
    "yield_pages": 15000,
    "volume_ml": "",
    "refill_price": 1680,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-475 / TK-6115 / TK-6110",
    "printers": "Kyocera FS-6025MFP / FS-6030MFP / FS-6525MFP / FS-6530MFP",
    "construct_type": "Туба",
    "yield_pages": 15000,
    "volume_ml": "",
    "refill_price": 1400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "TK-6115 / TK-6110 — 1600 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-4105 / TK-7300",
    "printers": "Kyocera TASKalfa 1800 / 1801 / 2200 / 2201",
    "construct_type": "Туба",
    "yield_pages": 15000,
    "volume_ml": "",
    "refill_price": 1350,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-3100",
    "printers": "Kyocera FS-2100D / 2100DN",
    "construct_type": "Туба",
    "yield_pages": 12500,
    "volume_ml": "",
    "refill_price": 1280,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-3110",
    "printers": "Kyocera FS-4100D / 4100DN",
    "construct_type": "Туба",
    "yield_pages": 15500,
    "volume_ml": "",
    "refill_price": 1280,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-3130 / TK-4145",
    "printers": "Kyocera FS-4200DN / 4300DN",
    "construct_type": "Туба",
    "yield_pages": 25000,
    "volume_ml": "",
    "refill_price": 1780,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-3160 / TK-3150",
    "printers": "Kyocera ECOSYS P3045dn / P3055dn / P3060dn / M3145dn",
    "construct_type": "Туба",
    "yield_pages": 12500,
    "volume_ml": "",
    "refill_price": 1280,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "TK-3150 — 14500 стр."
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-3170 / TK-3060",
    "printers": "Kyocera ECOSYS P3050dn / P3055dn / P3060dn",
    "construct_type": "Туба",
    "yield_pages": 15500,
    "volume_ml": "",
    "refill_price": 1280,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-3190 / TK-3430",
    "printers": "Kyocera ECOSYS P3055dn / P3060dn / P3155dn / M3655idn",
    "construct_type": "Туба",
    "yield_pages": 25000,
    "volume_ml": "",
    "refill_price": 1780,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-3400",
    "printers": "Kyocera ECOSYS PA4500x / MA4500x",
    "construct_type": "Туба",
    "yield_pages": 12500,
    "volume_ml": "",
    "refill_price": 1280,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба, чип +200 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-3200",
    "printers": "Kyocera ECOSYS P3060dn / P3155dn (40K)",
    "construct_type": "Туба",
    "yield_pages": 40000,
    "volume_ml": "",
    "refill_price": 3480,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба повышенного ресурса"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-7235",
    "printers": "Kyocera TASKalfa MZ3200i / MZ4000i",
    "construct_type": "Туба",
    "yield_pages": 20000,
    "volume_ml": "",
    "refill_price": 2100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Без чипа 2100 ₽, с чипом 2400 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-6305",
    "printers": "Kyocera TASKalfa 3500i / 4500i / 5500i",
    "construct_type": "Туба",
    "yield_pages": 35000,
    "volume_ml": "",
    "refill_price": 4300,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба А3"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D119S",
    "printers": "Samsung ML-1610 / 1615 / 1620 / 1625 / 2010 / 2015 / 2020 / 2510 / 2570 / 2571 / SCX-4321 / 4521",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Без чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "ML-1210D3",
    "printers": "Samsung ML-1010 / 1020 / 1210 / 1220 / 1250",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Без чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "ML-1520D3",
    "printers": "Samsung ML-1520P",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Без чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "ML-1610D2",
    "printers": "Samsung ML-1610 / 1615 / 1650",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Без чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "ML-1710D3",
    "printers": "Samsung ML-1510 / 1710 / 1720",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Без чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "ML-2010D3",
    "printers": "Samsung ML-2010 / 2015 / 2510 / 2570 / 2571",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Без чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "SCX-4100D3",
    "printers": "Samsung SCX-4100",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Без чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "SCX-4521D3",
    "printers": "Samsung SCX-4321 / SCX-4521",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Без чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "SCX-D4200A (SCX-4200)",
    "printers": "Samsung SCX-4200 / SCX-4220",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "Цена заправки с заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "ML-D1630A",
    "printers": "Samsung SCX-4500 / ML-1630",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Цена заправки с заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "SCX-D4725A",
    "printers": "Samsung SCX-4725",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Цена заправки с заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "ML-D2850A",
    "printers": "Samsung ML-2850 / 2851",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "ML-D2850B",
    "printers": "Samsung ML-2850 / 2851",
    "construct_type": "Всё-в-одном",
    "yield_pages": 5000,
    "volume_ml": "",
    "refill_price": 600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "ML-D3050A",
    "printers": "Samsung ML-3050 / 3051",
    "construct_type": "Всё-в-одном",
    "yield_pages": 4000,
    "volume_ml": "",
    "refill_price": 950,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "ML-D3050B",
    "printers": "Samsung ML-3050 / 3051",
    "construct_type": "Всё-в-одном",
    "yield_pages": 8000,
    "volume_ml": "",
    "refill_price": 1350,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D101S / D101L",
    "printers": "Samsung ML-2160 / 2165 / 2165W / SCX-3400 / 3405 / 3450",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Без чипа 450 ₽ (прошит), с чипом 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D103S / D103L",
    "printers": "Samsung ML-2950 / 2955 / SCX-4727 / 4729",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D104S / D104X",
    "printers": "Samsung ML-1660 / 1665 / 1667 / 1860 / 1865 / 1867 / SCX-3200 / 3205 / 3207",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D105S / D105L",
    "printers": "Samsung ML-1910 / 1915 / 2525 / 2580N / SCX-4600 / 4623 / SF-650",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D106S",
    "printers": "Samsung ML-2245",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D108S",
    "printers": "Samsung ML-1640 / 1641 / 1645 / 2240 / 2241",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D109S",
    "printers": "Samsung SCX-4300",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D111S",
    "printers": "Samsung Xpress M2020 / M2022 / M2070",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D115S / D115L",
    "printers": "Samsung SL-M2620 / M2670 / M2820 / M2870",
    "construct_type": "Тонер-картридж",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 750 ₽; драм отдельно"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D117S",
    "printers": "Samsung SCX-4650N / SCX-4655FN",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 750 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D209S",
    "printers": "Samsung SCX-4824FN / 4828FN / ML-2855",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "С чипом 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D209L",
    "printers": "Samsung SCX-4824FN / 4828FN / ML-2855",
    "construct_type": "Всё-в-одном",
    "yield_pages": 5000,
    "volume_ml": "",
    "refill_price": 600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "С чипом 800 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D205S",
    "printers": "Samsung ML-3310 / 3710 / SCX-4833 / 5637",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D205L",
    "printers": "Samsung ML-3310 / 3710 / SCX-4833 / 5637",
    "construct_type": "Всё-в-одном",
    "yield_pages": 5000,
    "volume_ml": "",
    "refill_price": 650,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 850 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D205E",
    "printers": "Samsung ML-3710 / SCX-5637",
    "construct_type": "Всё-в-одном",
    "yield_pages": 10000,
    "volume_ml": "",
    "refill_price": 950,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 1150 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D203S",
    "printers": "Samsung SL-M3320 / M3820 / M4020 / M3370 / M3870 / M4070",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D203L",
    "printers": "Samsung SL-M3320 / M3820 / M4020 / M3370 / M3870 / M4070",
    "construct_type": "Всё-в-одном",
    "yield_pages": 5000,
    "volume_ml": "",
    "refill_price": 650,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 850 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D203E",
    "printers": "Samsung SL-M3820 / M4020 / M3870 / M4070",
    "construct_type": "Всё-в-одном",
    "yield_pages": 10000,
    "volume_ml": "",
    "refill_price": 950,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 1150 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D203U",
    "printers": "Samsung SL-M4020 / M4070",
    "construct_type": "Всё-в-одном",
    "yield_pages": 15000,
    "volume_ml": "",
    "refill_price": 1200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 1400 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R01159",
    "printers": "Xerox Phaser 3117 / 3121 / 3122 / 3124 / 3125",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Без чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "013R00625",
    "printers": "Xerox WorkCentre 3119",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 550,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка с заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R01411",
    "printers": "Xerox Phaser 3300",
    "construct_type": "Всё-в-одном",
    "yield_pages": 4000,
    "volume_ml": "",
    "refill_price": 750,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка с заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R01412",
    "printers": "Xerox Phaser 3300",
    "construct_type": "Всё-в-одном",
    "yield_pages": 8000,
    "volume_ml": "",
    "refill_price": 950,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка с заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R01378 / 106R01379",
    "printers": "Xerox Phaser 3100",
    "construct_type": "Тонер-картридж",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Смарт-карта / чип +300 ₽ (900 ₽ с картой)"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R02181 / 106R02183",
    "printers": "Xerox Phaser 3010 / 3040 / WC 3045",
    "construct_type": "Туба",
    "yield_pages": 2300,
    "volume_ml": "",
    "refill_price": 350,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба, цена заправки с чипом"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "006R01278",
    "printers": "Xerox WorkCentre M4118",
    "construct_type": "Туба",
    "yield_pages": 8000,
    "volume_ml": "",
    "refill_price": 1350,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка с заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "108R00908",
    "printers": "Xerox Phaser 3140 / 3155 / 3160",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "450 ₽ после прошивки, с чипом 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R01485 / 106R01487",
    "printers": "Xerox WorkCentre 3210 / 3220",
    "construct_type": "Всё-в-одном",
    "yield_pages": 4000,
    "volume_ml": "",
    "refill_price": 600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "600 ₽ после прошивки, с чипом 800 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R01373",
    "printers": "Xerox WorkCentre 3250",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3500,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "500 ₽ после прошивки, с чипом 750 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R01374",
    "printers": "Xerox WorkCentre 3250",
    "construct_type": "Всё-в-одном",
    "yield_pages": 5000,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "800 ₽ после прошивки, с чипом 1050 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R02308",
    "printers": "Xerox WorkCentre 3315 / 3325",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2300,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "500 ₽ после прошивки, с чипом 750 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R02310",
    "printers": "Xerox WorkCentre 3315 / 3325",
    "construct_type": "Всё-в-одном",
    "yield_pages": 5000,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "800 ₽ после прошивки, с чипом 1050 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R02312",
    "printers": "Xerox WorkCentre 3315 / 3325",
    "construct_type": "Всё-в-одном",
    "yield_pages": 10000,
    "volume_ml": "",
    "refill_price": 1000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "1000 ₽ после прошивки, с чипом 1250 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R02304",
    "printers": "Xerox WorkCentre 3320",
    "construct_type": "Всё-в-одном",
    "yield_pages": 5000,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "800 ₽ после прошивки, с чипом 1050 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R02306",
    "printers": "Xerox WorkCentre 3320",
    "construct_type": "Всё-в-одном",
    "yield_pages": 11000,
    "volume_ml": "",
    "refill_price": 1000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "1000 ₽ после прошивки, с чипом 1250 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R02773 / 650N5407 (3020)",
    "printers": "Xerox Phaser 3020 / WorkCentre 3025",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "450 ₽ после прошивки, с чипом 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R02778 / 650N05408 (3215)",
    "printers": "Xerox Phaser 3052 / 3260 / WorkCentre 3215 / 3225",
    "construct_type": "Тонер-картридж",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "500 ₽ после прошивки, с чипом 700 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R03623 (8.5K)",
    "printers": "Xerox Phaser 3330 / WC 3335 / 3345",
    "construct_type": "Тонер-картридж",
    "yield_pages": 8500,
    "volume_ml": "",
    "refill_price": 900,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка 900 ₽ + чип 400 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R03624 (15K)",
    "printers": "Xerox Phaser 3330 / WC 3335 / 3345",
    "construct_type": "Тонер-картридж",
    "yield_pages": 15000,
    "volume_ml": "",
    "refill_price": 1600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка 1600 ₽ + чип 400 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R04348 (B205)",
    "printers": "Xerox B205 / B210 / B215",
    "construct_type": "Тонер-картридж",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "500 ₽ после прошивки, чип +350 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "Xerox B1025",
    "printers": "Xerox B1022 / B1025",
    "construct_type": "Туба",
    "yield_pages": 13700,
    "volume_ml": "",
    "refill_price": 1000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 1900,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка 1000 ₽, чип 1900 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "Xerox 3420",
    "printers": "Xerox Phaser 3420 / 3425",
    "construct_type": "Всё-в-одном",
    "yield_pages": 10000,
    "volume_ml": "",
    "refill_price": 1250,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "Brother",
    "cartridge": "TN-1075 / TN-1095 (DR-1075)",
    "printers": "Brother DCP-1512R / HL-1110 / 1112 / HL-1202R / DCP-1602R",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1000,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 650,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "TN-1095 — 1500 стр.; замена барабана в драм-юните DR-1075 — 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Brother",
    "cartridge": "TN-2075 (DR-2075)",
    "printers": "Brother HL-2030R / 2040R / 2070NR / DCP-7010R / 7025R / FAX-2920R / MFC-7420R / 7820NR",
    "construct_type": "Тонер-картридж",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 550,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 650,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Драм-юнит DR-2075 (12000 стр.) — замена барабана 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Brother",
    "cartridge": "TN-2080 (DR-2080)",
    "printers": "Brother HL-2130 / DCP-7055",
    "construct_type": "Тонер-картридж",
    "yield_pages": 700,
    "volume_ml": "",
    "refill_price": 550,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 650,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Драм-юнит DR-2080 — замена барабана 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Brother",
    "cartridge": "TN-2085 (DR-2085)",
    "printers": "Brother HL-2035 / HL-2035R",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 550,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 650,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Драм-юнит DR-2085 — замена барабана 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Brother",
    "cartridge": "TN-2090",
    "printers": "Brother HL-2132 / DCP-7057",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1000,
    "volume_ml": "",
    "refill_price": 550,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 650,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Драм-юнит отдельно — барабан 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Brother",
    "cartridge": "TN-2135 / TN-2175 (DR-2175)",
    "printers": "Brother HL-2140 / 2142 / 2150 / 2170 / DCP-7030 / 7032 / 7040 / 7045 / MFC-7320 / 7440 / 7840",
    "construct_type": "Тонер-картридж",
    "yield_pages": 2600,
    "volume_ml": "",
    "refill_price": 550,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 650,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "TN-2135 (1500) / TN-2175 (2600); драм DR-2175 — барабан 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Brother",
    "cartridge": "TN-2235 / TN-2275 (DR-2275)",
    "printers": "Brother HL-2240 / 2250 / DCP-7060 / 7065 / 7070 / MFC-7360 / 7860 / FAX-2845R / 2940",
    "construct_type": "Тонер-картридж",
    "yield_pages": 2600,
    "volume_ml": "",
    "refill_price": 550,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 650,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Драм DR-2275 — барабан 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Brother",
    "cartridge": "TN-2375 / TN-2335 (DR-2335)",
    "printers": "Brother HL-L2300 / L2340 / L2360 / L2365 / DCP-L2500 / L2520 / L2540 / L2560 / MFC-L2700 / L2720 / L2740",
    "construct_type": "Тонер-картридж",
    "yield_pages": 2600,
    "volume_ml": "",
    "refill_price": 550,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 650,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "Драм DR-2335 — барабан 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Brother",
    "cartridge": "TN-3480 (DR-3400)",
    "printers": "Brother HL-L5100 / L5200 / L6250 / L6300 / L6400 / DCP-L6600 / MFC-L6800 / L6900",
    "construct_type": "Тонер-картридж",
    "yield_pages": 8000,
    "volume_ml": "",
    "refill_price": 1200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 650,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Драм DR-3400 (50000 стр.) — барабан 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Pantum",
    "cartridge": "PC-211 / PC-211EV",
    "printers": "Pantum P2200 / P2207 / P2500 / P2500W / M6500 / M6500W / M6550",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1600,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 100,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "Без чипа 450 ₽, с чипом 550 ₽, барабан 300 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Pantum",
    "cartridge": "PC-212",
    "printers": "Pantum P2502 / P2502W / M6502 / M6502W / M6552NW",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1600,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 100,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип +100 ₽, барабан 300 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Pantum",
    "cartridge": "TL-420H / TL-420X",
    "printers": "Pantum P3010 / P3300 / M6700 / M6800 / M7100 / M7200 / M7300",
    "construct_type": "Туба",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "TL-420H/X 500–600 ₽, чип +300 ₽; драм DL-420 с чипом — 500 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Pantum",
    "cartridge": "TL-420U (25K)",
    "printers": "Pantum P3010 / P3300 / M6700 / M6800 / M7100 / M7200 / M7300",
    "construct_type": "Туба",
    "yield_pages": 25000,
    "volume_ml": "",
    "refill_price": 900,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Повышенный ресурс; драм DL-420 с чипом — 500 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Pantum",
    "cartridge": "TL-5120X (прошивка)",
    "printers": "Pantum BP5100DN / BP5100DW / BM5100",
    "construct_type": "Туба",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 150,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Без чипа 600 ₽ (прошит), с чипом 750 ₽; барабан с чипом 500 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Pantum",
    "cartridge": "TL-5220 (прошивка)",
    "printers": "Pantum BP5200 / BM5200",
    "construct_type": "Туба",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Если прошит — 600 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Pantum",
    "cartridge": "TL-425H / TL-425X",
    "printers": "Pantum P3305DN / M7105DN",
    "construct_type": "Туба",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Тонер-туба"
  },
  {
    "category": "laser_mono",
    "brand": "Ricoh",
    "cartridge": "Type SP 150HE",
    "printers": "Ricoh Aficio SP150 / 150w / 150SU / 150SUw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 100,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 600 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Ricoh",
    "cartridge": "Type SP 101E",
    "printers": "Ricoh Aficio SP100 / SP100SF / SP100SU / SP111 / SP111SF / SP111SU",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 100,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 600 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Ricoh",
    "cartridge": "Type SP 200 / SP 230",
    "printers": "Ricoh Aficio SP200N / SP200NW / SP202SN / SP203SFN / SP210 / SP212w / SP212SUw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2600,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 100,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "SP200 — 500 ₽ (с чипом 600 ₽); SP230 — 800 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Ricoh",
    "cartridge": "Type SP 311HE",
    "printers": "Ricoh Aficio SP311 / SP325SFNw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3500,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 600,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Цена заправки с заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Ricoh",
    "cartridge": "Type SP 330HE",
    "printers": "Ricoh Aficio SP330DN / SP230DNw / SP230SFNw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 7000,
    "volume_ml": "",
    "refill_price": 1000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 600,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 100,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "С чипом 1100 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Ricoh",
    "cartridge": "Ricoh MP 2001SP",
    "printers": "Ricoh Aficio MP 2001SP / MP 2501SP",
    "construct_type": "Туба",
    "yield_pages": 9000,
    "volume_ml": "",
    "refill_price": 1000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба копира"
  },
  {
    "category": "laser_mono",
    "brand": "Прочие",
    "cartridge": "Sharp AR-016T / AR-015T (+ чип)",
    "printers": "Sharp AR-5316 / AR-5320 / AR-5015 / AR-5120 / AR-5316ERU / AR-5320E",
    "construct_type": "Туба",
    "yield_pages": 16000,
    "volume_ml": "",
    "refill_price": 1400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Цена заправки с заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Прочие",
    "cartridge": "Sharp AR-120 / 150 / 155 (+ чип)",
    "printers": "Sharp AR-150 / 168TD / 208",
    "construct_type": "Туба",
    "yield_pages": 8000,
    "volume_ml": "",
    "refill_price": 950,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Цена заправки с заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Прочие",
    "cartridge": "Sharp AR-202T (+ чип)",
    "printers": "Sharp AR-163 / M160",
    "construct_type": "Туба",
    "yield_pages": 16000,
    "volume_ml": "",
    "refill_price": 1400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Цена заправки с заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Прочие",
    "cartridge": "Sharp AR-020T (+ чип)",
    "printers": "Sharp AR-5516 / 5520",
    "construct_type": "Туба",
    "yield_pages": 16000,
    "volume_ml": "",
    "refill_price": 1400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Цена заправки с заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Прочие",
    "cartridge": "Sharp MX-235GT (+ чип)",
    "printers": "Sharp AR-5618 / 5620",
    "construct_type": "Туба",
    "yield_pages": 16000,
    "volume_ml": "",
    "refill_price": 1500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Цена заправки с заменой чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Прочие",
    "cartridge": "Lexmark E310 / E410 (5K)",
    "printers": "Lexmark E310 / E410",
    "construct_type": "Всё-в-одном",
    "yield_pages": 5000,
    "volume_ml": "",
    "refill_price": 1100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "Прочие",
    "cartridge": "Lexmark E310 / E410 (10K)",
    "printers": "Lexmark E310 / E410",
    "construct_type": "Всё-в-одном",
    "yield_pages": 10000,
    "volume_ml": "",
    "refill_price": 1500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "Прочие",
    "cartridge": "Lexmark E460",
    "printers": "Lexmark E460",
    "construct_type": "Всё-в-одном",
    "yield_pages": 9000,
    "volume_ml": "",
    "refill_price": 1300,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "Прочие",
    "cartridge": "Lexmark MS317dn (51B5000)",
    "printers": "Lexmark MS317dn / MX317dn",
    "construct_type": "Тонер-картридж",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 900,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "Прочие",
    "cartridge": "Катюша M133",
    "printers": "Катюша M133",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 700,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "Прочие",
    "cartridge": "Катюша M240 / M140 / P140",
    "printers": "Катюша M240 / M140 / P140",
    "construct_type": "Тонер-картридж",
    "yield_pages": 9000,
    "volume_ml": "",
    "refill_price": 900,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "Прочие",
    "cartridge": "Катюша M247",
    "printers": "Катюша M247",
    "construct_type": "Тонер-картридж",
    "yield_pages": 13000,
    "volume_ml": "",
    "refill_price": 1900,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "Прочие",
    "cartridge": "Panasonic KX-FAT411",
    "printers": "Panasonic KX-MB2000 / MB2020 / MB2030 / MB2061",
    "construct_type": "Тонер-картридж",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Драм-юнит KX-FAD412 — 300 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Прочие",
    "cartridge": "Konica Minolta (чёрный)",
    "printers": "Konica Minolta bizhub (монохромные)",
    "construct_type": "Туба",
    "yield_pages": 0,
    "volume_ml": "",
    "refill_price": 2300,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_mono",
    "brand": "Прочие",
    "cartridge": "Huawei PixLab (лазерный)",
    "printers": "Huawei PixLab X1 / B5",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CB540A–CB543A (125A)",
    "printers": "HP Color LJ CP1215 / CP1515 / CP1518 (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2200,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 700,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка + чип; цветные 1400 стр."
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CE320A–CE323A (128A)",
    "printers": "HP Color LJ Pro CM1415fn / CM1415fnw / CP1525n / CP1525nw (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 700,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка + чип; цветные 1300 стр."
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CE310A–CE313A (126A / драм CE314A)",
    "printers": "HP Color LJ Pro CP1025 / CP1025nw / M175nw / M275 (Bk / C / M / Y)",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1200,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 800,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка + чип; драм CE314A — 800 ₽"
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CF350A–CF353A (130A)",
    "printers": "HP Color LJ Pro M176n / M177fw (Bk / C / M / Y)",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1300,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "Заправка + чип; цветные 1000 стр."
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CF210A–CF213A (131A)",
    "printers": "HP Color LJ Pro 200 M251 / MFP M276 (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1600,
    "volume_ml": "",
    "refill_price": 700,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка + чип; цветные 1800 стр."
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "W2070A–W2073A (117A)",
    "printers": "HP Color Laser 150a / 150nw / MFP 178nw / 179fnw (Bk / C / M / Y)",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1000,
    "volume_ml": "",
    "refill_price": 700,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "700 ₽ без чипа, 900–1000 ₽ с чипом"
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CC530A–CC533A (304A)",
    "printers": "HP Color LJ CP2025 / CM2320 (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3500,
    "volume_ml": "",
    "refill_price": 1100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 700,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка + чип; цветные 2800 стр."
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CE410A–CE413A (305A)",
    "printers": "HP Color LJ Pro 300 / 400 M351 / M375 / M451 / M475 (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2200,
    "volume_ml": "",
    "refill_price": 1100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 700,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка + чип; цветные 2600 стр."
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CF400A–CF403A (201A)",
    "printers": "HP Color LJ Pro M252n / M252dw / M274n / M277n / M277dw (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 1200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 700,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Цветные 1400 стр."
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CF410A–CF413A (410A / 410X)",
    "printers": "HP Color LJ Pro M452 / M477 (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2300,
    "volume_ml": "",
    "refill_price": 1100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 700,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка + чип; 410X (5000 стр.) — 1600 ₽"
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CF540A–CF543A (203A)",
    "printers": "HP Color LJ Pro M254 / M280 / M281 (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1400,
    "volume_ml": "",
    "refill_price": 1100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка 1100 ₽ + чип 200 ₽"
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "W2210A–W2213A (207A)",
    "printers": "HP Color LJ Pro M255 / M282 / M283 (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1350,
    "volume_ml": "",
    "refill_price": 1100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "800 ₽ без чипа (1100 ₽ с чипом)"
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "W2410A–W2413A (216A)",
    "printers": "HP Color LJ Pro M155 / M182 / M183 (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1050,
    "volume_ml": "",
    "refill_price": 1100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Без чипа"
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "W2030A–W2033A (415A)",
    "printers": "HP Color LJ Pro M454dn / M479fdn / M479fnw / M479fdw (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2400,
    "volume_ml": "",
    "refill_price": 1100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Без чипа; цветные 2100 стр."
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "Q6000A–Q6003A (124A)",
    "printers": "HP Color LJ 1600 / 2600 / 2605 / CM1015 / CM1017 (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 1200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "Q5950A–Q5953A (643A)",
    "printers": "HP Color LJ 4700 (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 11000,
    "volume_ml": "",
    "refill_price": 1500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CE400A–CE403A (507A)",
    "printers": "HP Color LJ Enterprise 500 M551 / M575 (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 5500,
    "volume_ml": "",
    "refill_price": 1500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CF360A–CF363A (508A)",
    "printers": "HP Color LJ Enterprise M552 / M553 / M577 (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 1800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "508A — 1700–1800 ₽"
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CE740A–CE743A (307A)",
    "printers": "HP Color LJ CP5225 (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 7000,
    "volume_ml": "",
    "refill_price": 1800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CE270A–CE273A (650A)",
    "printers": "HP Color LJ Enterprise CP5525 / M750 (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 13500,
    "volume_ml": "",
    "refill_price": 2100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CE340A–CE343A (651A)",
    "printers": "HP Color LJ Enterprise 700 M775 (Bk / C / M / Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 13500,
    "volume_ml": "",
    "refill_price": 2100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "Cartridge 716 (Bk/C/M/Y)",
    "printers": "Canon LBP-5050 / MF8030 / MF8050",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2300,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка + чип; цветные 1500 стр."
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "Cartridge 718 (Bk/C/M/Y)",
    "printers": "Canon LBP-7200Cdn / 7660Cdn / 7680Cx / MF8330 / 8340 / 8350 / 8360 / 8380 / MF724 / 728 / 729",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3400,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка + чип; цветные 2900 стр."
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "Cartridge 729 (Bk/C/M/Y)",
    "printers": "Canon LBP-7010C / 7018C",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1200,
    "volume_ml": "",
    "refill_price": 700,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 700,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка + чип; цветные 1000 стр."
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "Cartridge 731 (Bk/C/M/Y)",
    "printers": "Canon LBP-7100Cn / 7110Cw / MF8230Cn / MF8280Cw / MF623Cn / MF628Cw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1400,
    "volume_ml": "",
    "refill_price": 700,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка + чип; цветные 1500 стр."
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "Cartridge 045 (Bk/Color)",
    "printers": "Canon i-SENSYS LBP611Cn / LBP613Cdw / MF631Cn / MF633Cdw / MF635Cx",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2800,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "800 ₽ + чип"
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "Cartridge 054 (Bk/Color)",
    "printers": "Canon MF641Cw / MF643Cdw / MF645Cx / LBP621Cw / LBP623Cdw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 1200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Заправка с чипом; цветные 1200 стр."
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "Cartridge 055 (Bk/Color)",
    "printers": "Canon LBP663Cdw / LBP664Cx / MF746Cx / 8580cdn",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2300,
    "volume_ml": "",
    "refill_price": 1200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Без чипа; цветные 2100 стр."
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "Cartridge 069 (Bk/Color)",
    "printers": "Canon LBP673Cdw / MF752Cdw / MF754Cdw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2100,
    "volume_ml": "",
    "refill_price": 1100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 1000,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "1100 ₽ без чипа, чип — 1000 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "Cartridge 040 (Bk/Color)",
    "printers": "Canon LBP-710 / LBP-712",
    "construct_type": "Всё-в-одном",
    "yield_pages": 6300,
    "volume_ml": "",
    "refill_price": 1800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "C-EXV49 Black",
    "printers": "Canon imageRUNNER ADVANCE C3320 / C3325 / C3330 / C3520 / C3525 / C3530",
    "construct_type": "Туба",
    "yield_pages": 36000,
    "volume_ml": "",
    "refill_price": 4400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чёрная туба А3"
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "C-EXV49 Color (C/M/Y)",
    "printers": "Canon imageRUNNER ADVANCE C3320 / C3325 / C3330 / C3520 / C3525 / C3530",
    "construct_type": "Туба",
    "yield_pages": 19000,
    "volume_ml": "",
    "refill_price": 3700,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Цветная туба А3 (цена за 1 цвет)"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-5220 (Bk/C/M/Y)",
    "printers": "Kyocera ECOSYS M5521cdn / M5521cdw / P5021cdn / P5021cdw",
    "construct_type": "Туба",
    "yield_pages": 1200,
    "volume_ml": "",
    "refill_price": 750,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 100,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба, чип +100 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-5230 (Bk/C/M/Y)",
    "printers": "Kyocera ECOSYS M5521cdn / M5521cdw / P5021cdn / P5021cdw",
    "construct_type": "Туба",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 850,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 100,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба, чип +100 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-5240 (Bk/C/M/Y)",
    "printers": "Kyocera ECOSYS M5526cdn / M5526cdw / P5026cdn / P5026cdw",
    "construct_type": "Туба",
    "yield_pages": 4000,
    "volume_ml": "",
    "refill_price": 950,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 100,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба, чип +100 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-580 (Bk/C/M/Y)",
    "printers": "Kyocera FS-C5150DN",
    "construct_type": "Туба",
    "yield_pages": 3500,
    "volume_ml": "",
    "refill_price": 850,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 100,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Цветные 2800 стр.; чип +100 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-540K (Black)",
    "printers": "Kyocera FS-C5100DN",
    "construct_type": "Туба",
    "yield_pages": 5000,
    "volume_ml": "",
    "refill_price": 1600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 100,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип +100 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-540 (C/M/Y)",
    "printers": "Kyocera FS-C5100DN",
    "construct_type": "Туба",
    "yield_pages": 4000,
    "volume_ml": "",
    "refill_price": 1700,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 100,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип +100 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-590K (Black)",
    "printers": "Kyocera FS-C2026MFP / C5250DN",
    "construct_type": "Туба",
    "yield_pages": 7000,
    "volume_ml": "",
    "refill_price": 1100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 100,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип +100 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-590 (C/M/Y)",
    "printers": "Kyocera FS-C2026MFP / C5250DN",
    "construct_type": "Туба",
    "yield_pages": 5000,
    "volume_ml": "",
    "refill_price": 1050,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 100,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип +100 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-5440K (Black)",
    "printers": "Kyocera ECOSYS PA2100 / MA2100",
    "construct_type": "Туба",
    "yield_pages": 2800,
    "volume_ml": "",
    "refill_price": 950,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-5410K (Black)",
    "printers": "Kyocera ECOSYS P5026 / MA2600",
    "construct_type": "Туба",
    "yield_pages": 0,
    "volume_ml": "",
    "refill_price": 1600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-5410 (Color)",
    "printers": "Kyocera ECOSYS P5026 / MA2600",
    "construct_type": "Туба",
    "yield_pages": 0,
    "volume_ml": "",
    "refill_price": 1250,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-5270K (Black)",
    "printers": "Kyocera ECOSYS M6230cidn / M6630cidn / P6230cdn",
    "construct_type": "Туба",
    "yield_pages": 8000,
    "volume_ml": "",
    "refill_price": 1600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 150,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип +150 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-5270 (Color)",
    "printers": "Kyocera ECOSYS M6230cidn / M6630cidn / P6230cdn",
    "construct_type": "Туба",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 1350,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 150,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип +150 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-5150K (Black)",
    "printers": "Kyocera ECOSYS P6035cdn / M6035cidn / M6535cidn",
    "construct_type": "Туба",
    "yield_pages": 12000,
    "volume_ml": "",
    "refill_price": 1800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 150,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип +150 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-5150 (Color)",
    "printers": "Kyocera ECOSYS P6035cdn / M6035cidn / M6535cidn",
    "construct_type": "Туба",
    "yield_pages": 11000,
    "volume_ml": "",
    "refill_price": 1600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 150,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип +150 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-5280K (Black)",
    "printers": "Kyocera ECOSYS P6235cdn / M6235cidn / M6635cidn",
    "construct_type": "Туба",
    "yield_pages": 13000,
    "volume_ml": "",
    "refill_price": 2600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-5280 (Color)",
    "printers": "Kyocera ECOSYS P6235cdn / M6235cidn / M6635cidn",
    "construct_type": "Туба",
    "yield_pages": 11000,
    "volume_ml": "",
    "refill_price": 2000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-895K (Black)",
    "printers": "Kyocera FS-C8020MFP / FS-C8025MFP",
    "construct_type": "Туба",
    "yield_pages": 12000,
    "volume_ml": "",
    "refill_price": 1600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 100,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип +100 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-895 (C/M/Y)",
    "printers": "Kyocera FS-C8020MFP / FS-C8025MFP",
    "construct_type": "Туба",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 1300,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип +200 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-8115K (Black)",
    "printers": "Kyocera ECOSYS M8124cidn / M8130cidn",
    "construct_type": "Туба",
    "yield_pages": 12000,
    "volume_ml": "",
    "refill_price": 1900,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Цена заправки с чипом"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-8115 (C/M/Y)",
    "printers": "Kyocera ECOSYS M8124cidn / M8130cidn",
    "construct_type": "Туба",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 1600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-8118K (Black)",
    "printers": "Kyocera ECOSYS M8124 / M8130",
    "construct_type": "Туба",
    "yield_pages": 12000,
    "volume_ml": "",
    "refill_price": 1800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип +200 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-8118 (Color)",
    "printers": "Kyocera ECOSYS M8124 / M8130",
    "construct_type": "Туба",
    "yield_pages": 6000,
    "volume_ml": "",
    "refill_price": 1200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип +200 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-8305K (Black)",
    "printers": "Kyocera TASKalfa 3050ci / 3051ci / 3550ci / 3551ci",
    "construct_type": "Туба",
    "yield_pages": 25000,
    "volume_ml": "",
    "refill_price": 4000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип +200 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-8305 (Color)",
    "printers": "Kyocera TASKalfa 3050ci / 3051ci / 3550ci / 3551ci",
    "construct_type": "Туба",
    "yield_pages": 15000,
    "volume_ml": "",
    "refill_price": 3300,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 200,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип +200 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-8515K (Black)",
    "printers": "Kyocera TASKalfa 5052ci / 6052ci",
    "construct_type": "Туба",
    "yield_pages": 30000,
    "volume_ml": "",
    "refill_price": 5500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба А3"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-8515 (Color)",
    "printers": "Kyocera TASKalfa 5052ci / 6052ci",
    "construct_type": "Туба",
    "yield_pages": 20000,
    "volume_ml": "",
    "refill_price": 5400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба А3"
  },
  {
    "category": "laser_color",
    "brand": "Samsung",
    "cartridge": "CLT-K406S / C406S / M406S / Y406S",
    "printers": "Samsung CLP-360 / 365 / 365W / 366 / CLX-3300 / 3305 / 3306",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 700,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "700 ₽ после прошивки, с чипом 950 ₽; цветные 1000 стр."
  },
  {
    "category": "laser_color",
    "brand": "Samsung",
    "cartridge": "CLT-K404S / C404S / M404S / Y404S",
    "printers": "Samsung SL-C430 / C430W / C480 / C480W / C480FW",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 700,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "700 ₽ после прошивки, с чипом 1100 ₽; цветные 1000 стр."
  },
  {
    "category": "laser_color",
    "brand": "Samsung",
    "cartridge": "CLT-K407S / C407S / M407S / Y407S",
    "printers": "Samsung CLP-320 / 325 / CLX-3185",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 700,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 550,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "700 ₽ после прошивки, с чипом 1250 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Samsung",
    "cartridge": "CLT-K409S / C409S / M409S / Y409S",
    "printers": "Samsung CLP-310 / 315 / CLX-3170 / 3175",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 700,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 550,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "700 ₽ после прошивки, с чипом 1250 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Xerox",
    "cartridge": "106R01631–106R01634",
    "printers": "Xerox Phaser 6000 / 6010 / WC 6015 / 6515",
    "construct_type": "Туба",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "6000/6010 — 450 ₽ (с чипом); 6515 — цв. 800 ₽, ч/б 950 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Xerox",
    "cartridge": "106R02760–106R02763",
    "printers": "Xerox Phaser 6020 / 6022 / WC 6025 / 6027",
    "construct_type": "Туба",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 800,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Туба"
  },
  {
    "category": "laser_color",
    "brand": "Xerox",
    "cartridge": "Xerox C2020 (Color)",
    "printers": "Xerox DocuCentre SC2020 (C / M / Y)",
    "construct_type": "Туба",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 1100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Цветная туба А3"
  },
  {
    "category": "laser_color",
    "brand": "Xerox",
    "cartridge": "Xerox C2020 (Black)",
    "printers": "Xerox DocuCentre SC2020 (Bk)",
    "construct_type": "Туба",
    "yield_pages": 9000,
    "volume_ml": "",
    "refill_price": 1500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чёрная туба А3"
  },
  {
    "category": "laser_color",
    "brand": "Прочие",
    "cartridge": "Pantum CTL-110K / C / M / Y",
    "printers": "Pantum CP1100 / CM1100",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1000,
    "volume_ml": "",
    "refill_price": 1100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_color",
    "brand": "Прочие",
    "cartridge": "Pantum TL-C2310E",
    "printers": "Pantum CP2200 / CM2200",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1600,
    "volume_ml": "",
    "refill_price": 1300,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_color",
    "brand": "Прочие",
    "cartridge": "Ricoh SP C260",
    "printers": "Ricoh SP C260 / C261 / C262",
    "construct_type": "Тонер-картридж",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 900,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_color",
    "brand": "Прочие",
    "cartridge": "Ricoh SP C220 / C250",
    "printers": "Ricoh Aficio SP C220 / C221 / C222 / C250",
    "construct_type": "Тонер-картридж",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 1200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_color",
    "brand": "Прочие",
    "cartridge": "Konica Minolta bizhub 224 / 321 / 322",
    "printers": "Konica Minolta bizhub C224 / C284 / C364 / 321 / 322",
    "construct_type": "Туба",
    "yield_pages": 0,
    "volume_ml": "",
    "refill_price": 2500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": ""
  },
  {
    "category": "laser_color",
    "brand": "Прочие",
    "cartridge": "OKI C822 (Color)",
    "printers": "OKI C822 / C831 / C841",
    "construct_type": "Туба",
    "yield_pages": 7000,
    "volume_ml": "",
    "refill_price": 3200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 1500,
        "cogs": 0
      },
      "blade": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "pcr": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "doctor": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "chip": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Драм-юнит — 1500 ₽"
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PG-445 / PG-445XL (Black)",
    "printers": "Canon PIXMA MG2440 / MG2540 / MG2940 / TS3140 / TS3340",
    "construct_type": "Чёрный (с головкой)",
    "yield_pages": 180,
    "volume_ml": "",
    "refill_price": 200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": true,
    "note": "PG-445XL — 400 стр."
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "CL-446 / CL-446XL (Color)",
    "printers": "Canon PIXMA MG2440 / MG2540 / MG2940 / TS3140 / TS3340",
    "construct_type": "Цветной 3-в-1 (с головкой)",
    "yield_pages": 180,
    "volume_ml": "",
    "refill_price": 250,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "CL-446XL — 400 стр."
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PG-440 / PG-440XL (Black)",
    "printers": "Canon PIXMA MG2140 / MG2240 / MG3140 / MG3240 / MG3540 / MG4140 / MG4240 / MX374 / MX394 / MX434 / MX454 / MX474 / MX514 / MX524 / MX534",
    "construct_type": "Чёрный (с головкой)",
    "yield_pages": 180,
    "volume_ml": "",
    "refill_price": 200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "PG-440XL — 600 стр."
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "CL-441 / CL-441XL (Color)",
    "printers": "Canon PIXMA MG2140 / MG2240 / MG3140 / MG3240 / MG3540 / MG4140 / MG4240 / MX374 / MX394 / MX434 / MX454 / MX474 / MX514 / MX524 / MX534",
    "construct_type": "Цветной 3-в-1 (с головкой)",
    "yield_pages": 180,
    "volume_ml": "",
    "refill_price": 250,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "CL-441XL — 400 стр."
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PG-510 / PG-512 (Black)",
    "printers": "Canon PIXMA MP230 / MP240 / MP250 / MP252 / MP260 / MP270 / MP272 / MP280 / MP282 / MP480 / MP490 / MP495 / MX320 / MX330 / MX360 / MX410 / MX420",
    "construct_type": "Чёрный (с головкой)",
    "yield_pages": 220,
    "volume_ml": "",
    "refill_price": 200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "PG-512 — 400 стр."
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "CL-511 / CL-513 (Color)",
    "printers": "Canon PIXMA MP230 / MP240 / MP250 / MP252 / MP260 / MP270 / MP272 / MP280 / MP282 / MP480 / MP490 / MP495 / MX320 / MX330 / MX360 / MX410 / MX420",
    "construct_type": "Цветной 3-в-1 (с головкой)",
    "yield_pages": 250,
    "volume_ml": "",
    "refill_price": 250,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "CL-513 — 350 стр."
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PG-37 / PG-40 (Black)",
    "printers": "Canon PIXMA iP1800 / iP1900 / iP2500 / iP2600 / MP140 / MP190 / MP210 / MP220 / MX300 / MX310",
    "construct_type": "Чёрный (с головкой)",
    "yield_pages": 220,
    "volume_ml": "",
    "refill_price": 200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "PG-40 — 400 стр."
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "CL-38 / CL-41 (Color)",
    "printers": "Canon PIXMA iP1800 / iP1900 / iP2500 / iP2600 / MP140 / MP190 / MP210 / MP220 / MX300 / MX310",
    "construct_type": "Цветной 3-в-1 (с головкой)",
    "yield_pages": 200,
    "volume_ml": "",
    "refill_price": 250,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "CL-41 — 320 стр."
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PGI-520Bk / CLI-521 (Bk/C/M/Y)",
    "printers": "Canon PIXMA iP3600 / iP4600 / iP4700 / MP540 / MP550 / MP560 / MP620 / MP630 / MP640 / MP980 / MX860",
    "construct_type": "Чернильница (1 цвет)",
    "yield_pages": 530,
    "volume_ml": "",
    "refill_price": 100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Цена за 1 цвет; PGI-520Bk — 330 стр."
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PGI-425Bk / CLI-426 (Bk/C/M/Y)",
    "printers": "Canon PIXMA iP4840 / iP4940 / MG5140 / MG5240 / MG5340 / MG6140 / MG6240 / MG8140 / MG8240 / MX884",
    "construct_type": "Чернильница (1 цвет)",
    "yield_pages": 450,
    "volume_ml": "",
    "refill_price": 100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Цена за 1 цвет"
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PGI-525Bk / CLI-526 (Bk/C/M/Y)",
    "printers": "Canon PIXMA iP1850 / MG5150 / MG5250 / MG6150 / MG8150",
    "construct_type": "Чернильница (1 цвет)",
    "yield_pages": 500,
    "volume_ml": "",
    "refill_price": 100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Цена за 1 цвет"
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PGI-450 / CLI-451 (и XL)",
    "printers": "Canon PIXMA iP7240 / MG5440 / MG5540 / MG5640 / MG6340 / MG6440",
    "construct_type": "Чернильница (1 цвет)",
    "yield_pages": 330,
    "volume_ml": "",
    "refill_price": 100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Цена за 1 цвет (включая XL)"
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PGI-470 / CLI-471 (Bk/C/M/Y/GY)",
    "printers": "Canon PIXMA MG5740 / MG6840 / MG7740 / TS5040 / TS6040 / TS8040 / TS9040",
    "construct_type": "Чернильница (1 цвет)",
    "yield_pages": 300,
    "volume_ml": "",
    "refill_price": 100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Цена за 1 цвет"
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PGI-1400XL / PGI-2400XL",
    "printers": "Canon MAXIFY MB2040 / MB2140 / MB2740 / MB5040 / iB4040",
    "construct_type": "Пигментный (1 цвет)",
    "yield_pages": 1200,
    "volume_ml": "12–35 мл",
    "refill_price": 500,
    "refill_orig_price": 750,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Офисные струйные MAXIFY"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 121 (CC640HE) Black",
    "printers": "HP DeskJet D1660 / D1663 / D2530 / D2560 / D2563 / D2660 / D2663 / D5560 / F4210 / F4224 / F4235 / F4240 / F4250 / F4272",
    "construct_type": "Чёрный (с головкой)",
    "yield_pages": 200,
    "volume_ml": "",
    "refill_price": 200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 121 (CC643HE) Color",
    "printers": "HP DeskJet D1660 / D1663 / D2530 / D2560 / D2563 / D2660 / D2663 / D5560 / F4210 / F4224 / F4235 / F4240 / F4250 / F4272",
    "construct_type": "Цветной 3-в-1 (с головкой)",
    "yield_pages": 160,
    "volume_ml": "",
    "refill_price": 250,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 122 (CH561HE) Black",
    "printers": "HP DeskJet 1000 / 1050 / 2000 / 2050 / 3000 / 3050",
    "construct_type": "Чёрный (с головкой)",
    "yield_pages": 120,
    "volume_ml": "",
    "refill_price": 200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 122 (CH562HE) Color",
    "printers": "HP DeskJet 1000 / 1050 / 2000 / 2050 / 3000 / 3050",
    "construct_type": "Цветной 3-в-1 (с головкой)",
    "yield_pages": 100,
    "volume_ml": "",
    "refill_price": 250,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 123 / 123XL (Black)",
    "printers": "HP DeskJet 1115 / 2130 / 2620 / 2630 / 3630 / 3775 / 3835",
    "construct_type": "Чёрный (с головкой)",
    "yield_pages": 120,
    "volume_ml": "",
    "refill_price": 250,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 123 / 123XL (Color)",
    "printers": "HP DeskJet 1115 / 2130 / 2620 / 2630 / 3630 / 3775 / 3835",
    "construct_type": "Цветной 3-в-1 (с головкой)",
    "yield_pages": 100,
    "volume_ml": "",
    "refill_price": 300,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 650 / 652 (CZ101AE) Black",
    "printers": "HP DeskJet Ink Advantage 1015 / 1515 / 2515 / 2545 / 2645 / 3515 / 3545 / 4515 / 4645",
    "construct_type": "Чёрный (с головкой)",
    "yield_pages": 360,
    "volume_ml": "",
    "refill_price": 250,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 650 / 652 (CZ102AE) Color",
    "printers": "HP DeskJet Ink Advantage 1015 / 1515 / 2515 / 2545 / 2645 / 3515 / 3545 / 4515 / 4645",
    "construct_type": "Цветной 3-в-1 (с головкой)",
    "yield_pages": 200,
    "volume_ml": "",
    "refill_price": 300,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 46 (CZ637AE) Black",
    "printers": "HP DeskJet Ink Advantage 2020hc / 2520hc / 2029 / 2529 / 4729",
    "construct_type": "Чёрный (с головкой)",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Повышенный ресурс"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 46 (CZ638AE) Color",
    "printers": "HP DeskJet Ink Advantage 2020hc / 2520hc / 2029 / 2529 / 4729",
    "construct_type": "Цветной 3-в-1 (с головкой)",
    "yield_pages": 750,
    "volume_ml": "",
    "refill_price": 350,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 178 / 178XL (Bk/C/M/Y)",
    "printers": "HP Photosmart C5383 / C6383 / D5463 / Plus / Premium C309 / Pro B8553",
    "construct_type": "Чернильница (1 цвет)",
    "yield_pages": 300,
    "volume_ml": "",
    "refill_price": 150,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Цена за 1 цвет (включая 178XL)"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 655 (CZ109–CZ112AE) Bk/C/M/Y",
    "printers": "HP DeskJet Ink Advantage 3525 / 4615 / 4625 / 5525 / 6525",
    "construct_type": "Чернильница (1 цвет)",
    "yield_pages": 600,
    "volume_ml": "",
    "refill_price": 150,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Цена за 1 цвет"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 920 / 920XL (564) Bk/C/M/Y",
    "printers": "HP OfficeJet 6000 / 6500 / 6500A / 7000 / 7500A",
    "construct_type": "Чернильница (1 цвет)",
    "yield_pages": 420,
    "volume_ml": "",
    "refill_price": 150,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Цена за 1 цвет (включая 920XL)"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 912 (Color)",
    "printers": "HP OfficeJet Pro 8013 / 8023 (C / M / Y)",
    "construct_type": "Чернильница (1 цвет)",
    "yield_pages": 315,
    "volume_ml": "",
    "refill_price": 150,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Цена за 1 цвет"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 912 / 912XL (Black)",
    "printers": "HP OfficeJet Pro 8013 / 8023",
    "construct_type": "Пигментный (1 цвет)",
    "yield_pages": 300,
    "volume_ml": "",
    "refill_price": 200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "912XL Black — 350 ₽"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 940 (C4902–C4905A) Bk/C/M/Y",
    "printers": "HP OfficeJet Pro 8000 / 8500",
    "construct_type": "Пигментный (1 цвет)",
    "yield_pages": 1000,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "940XL Bk (2200 стр.) — 450 ₽"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 950 / 951 (Bk/C/M/Y)",
    "printers": "HP OfficeJet Pro 8100 / 8600 / 8600 Plus",
    "construct_type": "Пигментный (1 цвет)",
    "yield_pages": 1000,
    "volume_ml": "",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Цена за 1 цвет"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 950XL (CN045AE) Black",
    "printers": "HP OfficeJet Pro 8100 / 8600 / 8600 Plus",
    "construct_type": "Пигментный (1 цвет)",
    "yield_pages": 2300,
    "volume_ml": "",
    "refill_price": 600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Повышенный ресурс"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 951XL (CN046–CN048AE) C/M/Y",
    "printers": "HP OfficeJet Pro 8100 / 8600 / 8600 Plus",
    "construct_type": "Пигментный (1 цвет)",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 450,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Цена за 1 цвет"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 953 Black",
    "printers": "HP OfficeJet Pro 8210 / 8218 / 8710 / 8720",
    "construct_type": "Пигментный (1 цвет)",
    "yield_pages": 1000,
    "volume_ml": "38 мл",
    "refill_price": 600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 953XL Black",
    "printers": "HP OfficeJet Pro 8210 / 8218 / 8710 / 8720",
    "construct_type": "Пигментный (1 цвет)",
    "yield_pages": 2000,
    "volume_ml": "80 мл",
    "refill_price": 1000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 82 (C4910–C4913A) Bk/C/M/Y",
    "printers": "HP DesignJet 500 / 510 / 800 / 815 / 820",
    "construct_type": "Плоттерный (1 цвет)",
    "yield_pages": 1400,
    "volume_ml": "69 мл",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "69 мл — 1000 ₽; стандарт — 400 ₽"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 711 Black (38 / 80 мл)",
    "printers": "HP DesignJet T120 / T520",
    "construct_type": "Плоттерный (1 цвет)",
    "yield_pages": 0,
    "volume_ml": "38 / 80 мл",
    "refill_price": 600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "38 мл — 600 ₽, 80 мл — 1000 ₽"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 711 Color (12 / 28 мл)",
    "printers": "HP DesignJet T120 / T520",
    "construct_type": "Плоттерный (1 цвет)",
    "yield_pages": 0,
    "volume_ml": "12 / 28 мл",
    "refill_price": 400,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "12 мл — 400 ₽, 28 мл — 750 ₽"
  },
  {
    "category": "inkjet",
    "brand": "Epson / СНПЧ",
    "cartridge": "СНПЧ — 1 цвет (дозаправка)",
    "printers": "Epson L110 / L120 / L3100 / L3150 / L3250 / Canon G-серия / HP Ink Tank",
    "construct_type": "Донорная ёмкость (СНПЧ)",
    "yield_pages": 4500,
    "volume_ml": "70–100 мл",
    "refill_price": 350,
    "refill_orig_price": 650,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Работа + чернила за 1 цвет"
  },
  {
    "category": "inkjet",
    "brand": "Epson / СНПЧ",
    "cartridge": "СНПЧ — комплект 4 цвета",
    "printers": "Epson L-серия / Canon PIXMA G1411–G3420 / HP Smart Tank",
    "construct_type": "Комплект CMYK (4 цвета)",
    "yield_pages": 4500,
    "volume_ml": "4 × 70 мл",
    "refill_price": 1200,
    "refill_orig_price": 2200,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Полная заправка 4 цветов"
  },
  {
    "category": "inkjet",
    "brand": "Epson / СНПЧ",
    "cartridge": "Brother LC-970 / LC-980 / LC-525",
    "printers": "Brother DCP-135 / 145 / 195 / DCP-J100 / J105",
    "construct_type": "Чернильница (1 цвет)",
    "yield_pages": 400,
    "volume_ml": "10–25 мл",
    "refill_price": 300,
    "refill_orig_price": 450,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Цена за 1 цвет"
  },
  {
    "category": "repair_office",
    "brand": "ТО и профилактика",
    "cartridge": "Регламентное ТО и профилактика (А4)",
    "printers": "Принтеры лазерные, копиры, МФУ формата А4",
    "construct_type": "Фиксированная",
    "yield_pages": 0,
    "volume_ml": "",
    "refill_price": 1200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "repair_office",
    "brand": "ТО и профилактика",
    "cartridge": "Регламентное ТО и профилактика (А3)",
    "printers": "Принтеры лазерные, копиры, МФУ формата А3",
    "construct_type": "Фиксированная",
    "yield_pages": 0,
    "volume_ml": "",
    "refill_price": 1500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "repair_office",
    "brand": "ТО и профилактика",
    "cartridge": "Регламентное ТО и профилактика (цветные А3)",
    "printers": "Полноцветные лазерные принтеры, копиры, МФУ формата А3",
    "construct_type": "Фиксированная",
    "yield_pages": 0,
    "volume_ml": "",
    "refill_price": 2500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "repair_office",
    "brand": "Диагностика",
    "cartridge": "Диагностика в сервисном центре (А4)",
    "printers": "Монохромные лазерные, струйные принтеры, копиры, МФУ А4",
    "construct_type": "Фиксированная",
    "yield_pages": 0,
    "volume_ml": "При отказе",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Применяется в случае отказа от ремонта"
  },
  {
    "category": "repair_office",
    "brand": "Диагностика",
    "cartridge": "Диагностика в сервисном центре (А3)",
    "printers": "Монохромные лазерные, струйные принтеры, копиры, МФУ А3",
    "construct_type": "Фиксированная",
    "yield_pages": 0,
    "volume_ml": "При отказе",
    "refill_price": 1000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Применяется в случае отказа от ремонта"
  },
  {
    "category": "repair_office",
    "brand": "Диагностика",
    "cartridge": "Диагностика в сервисном центре (плоттеры)",
    "printers": "Широкоформатные плоттеры",
    "construct_type": "Фиксированная",
    "yield_pages": 0,
    "volume_ml": "При отказе",
    "refill_price": 2000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Применяется в случае отказа от ремонта"
  },
  {
    "category": "repair_office",
    "brand": "Диагностика",
    "cartridge": "Диагностика с выездом инженера (А4)",
    "printers": "Монохромные лазерные, струйные принтеры, копиры, МФУ А4",
    "construct_type": "Фиксированная",
    "yield_pages": 0,
    "volume_ml": "Выезд",
    "refill_price": 1200,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Применяется в случае отказа от ремонта"
  },
  {
    "category": "repair_office",
    "brand": "Диагностика",
    "cartridge": "Диагностика с выездом инженера (А3)",
    "printers": "Монохромные лазерные, струйные принтеры, копиры, МФУ А3",
    "construct_type": "Фиксированная",
    "yield_pages": 0,
    "volume_ml": "Выезд",
    "refill_price": 2000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Применяется в случае отказа от ремонта"
  },
  {
    "category": "repair_office",
    "brand": "Диагностика",
    "cartridge": "Диагностика с выездом инженера (плоттеры)",
    "printers": "Широкоформатные плоттеры",
    "construct_type": "Фиксированная",
    "yield_pages": 0,
    "volume_ml": "Выезд",
    "refill_price": 3500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Применяется в случае отказа от ремонта"
  },
  {
    "category": "repair_pc",
    "brand": "Диагностика и обслуживание",
    "cartridge": "Диагностика системного блока в СЦ",
    "printers": "Стационарный ПК (в случае отказа от ремонта)",
    "construct_type": "Фиксированная",
    "yield_pages": 0,
    "volume_ml": "При отказе",
    "refill_price": 1000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Применяется в случае отказа от ремонта"
  },
  {
    "category": "repair_pc",
    "brand": "Диагностика и обслуживание",
    "cartridge": "Диагностика ноутбука в СЦ",
    "printers": "Ноутбук (в случае отказа от ремонта)",
    "construct_type": "Фиксированная",
    "yield_pages": 0,
    "volume_ml": "При отказе",
    "refill_price": 2000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Применяется в случае отказа от ремонта"
  },
  {
    "category": "repair_pc",
    "brand": "Диагностика и обслуживание",
    "cartridge": "Чистка ПК от пыли с заменой термопасты",
    "printers": "Стационарный системный блок",
    "construct_type": "От цены",
    "yield_pages": 0,
    "volume_ml": "от цены",
    "refill_price": 1500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "repair_pc",
    "brand": "Диагностика и обслуживание",
    "cartridge": "Чистка ноутбука от пыли с заменой термопасты",
    "printers": "Ноутбук (с полной разборкой и сборкой)",
    "construct_type": "От цены",
    "yield_pages": 0,
    "volume_ml": "от цены",
    "refill_price": 2000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "repair_pc",
    "brand": "Ремонт и настройка",
    "cartridge": "Замена комплектующей",
    "printers": "Системный блок / ноутбук",
    "construct_type": "От цены",
    "yield_pages": 0,
    "volume_ml": "от цены",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "repair_pc",
    "brand": "Ремонт и настройка",
    "cartridge": "Настройка ПО",
    "printers": "Установка / настройка программ (лицензионное или свободное ПО)",
    "construct_type": "От цены",
    "yield_pages": 0,
    "volume_ml": "от цены",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Гарантия на ПО — после установки антивируса"
  },
  {
    "category": "repair_pc",
    "brand": "Ремонт и настройка",
    "cartridge": "Ремонт материнской платы системного блока",
    "printers": "Стационарный ПК",
    "construct_type": "От цены",
    "yield_pages": 0,
    "volume_ml": "от цены",
    "refill_price": 2000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "repair_pc",
    "brand": "Ремонт и настройка",
    "cartridge": "Ремонт материнской платы ноутбука",
    "printers": "Ноутбук",
    "construct_type": "От цены",
    "yield_pages": 0,
    "volume_ml": "от цены",
    "refill_price": 3000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "repair_pc",
    "brand": "Ремонт и настройка",
    "cartridge": "Сборка нового ПК",
    "printers": "Подбор и сборка системного блока (+ комплектующие)",
    "construct_type": "От цены + компл.",
    "yield_pages": 0,
    "volume_ml": "+ компл.",
    "refill_price": 2500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "от 2 500 ₽ + стоимость комплектующих"
  },
  {
    "category": "repair_pc",
    "brand": "Ремонт и настройка",
    "cartridge": "Замена матрицы ноутбука",
    "printers": "Замена экрана ноутбука (+ стоимость матрицы)",
    "construct_type": "От цены + компл.",
    "yield_pages": 0,
    "volume_ml": "+ компл.",
    "refill_price": 2000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "от 2 000 ₽ + стоимость комплектующих"
  },
  {
    "category": "repair_pc",
    "brand": "Выезд и удалённо",
    "cartridge": "Час работы инженера на выезде",
    "printers": "Выездные работы, не указанные в прайсе",
    "construct_type": "За час",
    "yield_pages": 0,
    "volume_ml": "за час",
    "refill_price": 1500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": ""
  },
  {
    "category": "repair_pc",
    "brand": "Выезд и удалённо",
    "cartridge": "Настройка ПК удалённо",
    "printers": "Удалённая поддержка и настройка",
    "construct_type": "За час",
    "yield_pages": 0,
    "volume_ml": "за час",
    "refill_price": 1000,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "1 000 ₽ в час"
  }
]
""")
