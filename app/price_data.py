import json
import re
from typing import Any, Dict, List, Optional, Tuple

PRICE_CATEGORIES: List[Tuple[str, str]] = [
    ("laser_mono", "Лазерные Ч/Б"),
    ("laser_color", "Лазерные Цветные"),
    ("inkjet", "Струйные"),
]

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
    }
)

REPAIR_FIELDS: List[Tuple[str, str, str]] = [
    ("drum", "Барабан", "Замена фотобарабана"),
    ("blade", "Ракель", "Замена ракеля"),
    ("pcr", "Ролик заряда", "Замена ролика заряда (PCR)"),
    ("doctor", "Дозирующее", "Замена дозирующего лезвия"),
    ("mag_roller", "Магн. вал", "Замена магнитного вала"),
    ("chip", "Чип", "Замена чипа"),
    ("full", "Полный", "Полное восстановление"),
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
    "Донорная ёмкость (СНПЧ)",
    "Комплект CMYK (4 цвета)",
]

# Preset active repairs by laser construction type
CONSTRUCT_REPAIR_PRESETS: Dict[str, List[str]] = {
    "Всё-в-одном": ["drum", "blade", "pcr", "doctor", "mag_roller", "chip"],
    "Тонер-картридж": ["doctor", "mag_roller", "chip"],
    "Туба": ["chip"],
}

DEFAULT_BRANDS_BY_CATEGORY: Dict[str, List[str]] = {
    "laser_mono": ["HP", "Canon", "Pantum", "Kyocera", "Samsung", "Brother", "Xerox"],
    "laser_color": ["HP", "Canon", "Samsung / Xerox", "Kyocera"],
    "inkjet": ["Canon", "HP", "Epson / СНПЧ (фабрики печати)"],
}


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
    # Extract alphanumeric model codes (e.g. "CE285A (85A)" -> ["ce285a", "85a"], "pantum 211" -> ["pantum", "211"])
    return [t for t in re.findall(r"[a-zа-я0-9-]+", s) if len(t) >= 2]


def find_matching_price_item(cartridge_name: str, price_items: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Smart matcher linking workshop cartridge names (e.g. '85A', 'pantum 211', 'TK-1200') to price catalog."""
    q = (cartridge_name or "").strip().lower()
    if not q or not price_items:
        return None

    # 1. Exact cartridge name match
    for it in price_items:
        if str(it.get("cartridge") or "").strip().lower() == q:
            return it

    # 2. Parenthetical / slash token exact match (e.g., "85a" matches "CE285A (85A)", "703" matches "Cartridge 703")
    q_tokens = _model_tokens(q)
    q_compact = re.sub(r"[^a-zа-я0-9]", "", q)

    best_item = None
    best_score = 0
    for it in price_items:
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

        # Boost if brand name also matches query (e.g. "pantum 211")
        brand_low = str(it.get("brand") or "").lower()
        if brand_low and brand_low in q:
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
        # If "Полный" is checked and has a configured price, count full recovery price instead of double-counting individual parts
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
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "is_ours": true,
    "note": "Аналог Canon 725; самый массовый"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "Q2612A (12A)",
    "printers": "HP LJ 1010 / 1012 / 1015 / 1018 / 1020 / 1022 / 3050 / M1005",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Без чипа; аналог Canon 703 / FX-10"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CE278A (78A)",
    "printers": "HP LJ Pro P1566 / P1606dn / M1536dnf",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2100,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "is_ours": true,
    "note": "Аналог Canon 712"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CB436A (36A)",
    "printers": "HP LJ P1505 / M1120 / M1522",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Аналог Canon 713"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF283A (83A)",
    "printers": "HP LJ Pro M125 / M127 / M201 / M225",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Аналог Canon 737"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF283X (83X)",
    "printers": "HP LJ Pro M201 / M225",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2200,
    "volume_ml": "",
    "refill_price": 550,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Повышенная ёмкость"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CE505A (05A)",
    "printers": "HP LJ P2035 / P2055",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2300,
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
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Аналог Canon 719"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CE505X (05X)",
    "printers": "HP LJ P2055d / P2055dn",
    "construct_type": "Всё-в-одном",
    "yield_pages": 6500,
    "volume_ml": "",
    "refill_price": 750,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 550,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Аналог Canon 719H"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF280A (80A)",
    "printers": "HP LJ Pro 400 M401 / M425",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2700,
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
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Частая офисная серия"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF280X (80X)",
    "printers": "HP LJ Pro 400 M401 / M425",
    "construct_type": "Всё-в-одном",
    "yield_pages": 6900,
    "volume_ml": "",
    "refill_price": 750,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 550,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Повышенная ёмкость"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF226A (26A)",
    "printers": "HP LJ Pro M402 / M426",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3100,
    "volume_ml": "",
    "refill_price": 650,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 550,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "refill_price": 900,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 600,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 500,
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
    "note": "Аналог Canon 052H"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF259A (59A)",
    "printers": "HP LJ Pro M404 / M428 / M304",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 650,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 550,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "Чип с перестановкой или заменой; аналог Canon 057"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF259X (59X)",
    "printers": "HP LJ Pro M404 / M428",
    "construct_type": "Всё-в-одном",
    "yield_pages": 10000,
    "volume_ml": "",
    "refill_price": 950,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 600,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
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
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Барабан отдельно (CF219A)"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF230A (30A)",
    "printers": "HP LJ Pro M203 / M227",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1600,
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
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Барабан отдельно (CF232A)"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "CF244A (44A)",
    "printers": "HP LJ Pro M15 / M16 / M28 / M29",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Компактный домашний/офисный"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "W1106A (106A)",
    "printers": "HP Laser 107a / 107w / MFP 135a / 135r / 137fnw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1000,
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
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Конструктив Samsung; часто с прошивкой"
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
        "price": 650,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 550,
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
    "note": "Крупный офисный"
  },
  {
    "category": "laser_mono",
    "brand": "HP",
    "cartridge": "Q7553A (53A)",
    "printers": "HP LJ P2014 / P2015 / M2727",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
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
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Классика"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "FX-10",
    "printers": "Canon MF4018 / MF4120 / MF4140 / MF4150 / MF4270 / MF4660 / FAX-L100",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Без чипа; аналог HP 12A"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 728",
    "printers": "Canon MF4410 / MF4430 / MF4450 / MF4550 / MF4730 / MF4870",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2100,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "is_ours": true,
    "note": "Аналог HP 78A"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 725",
    "printers": "Canon LBP-6000 / LBP-6020 / LBP-6030 / MF3010",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1600,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Аналог HP 85A"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 712",
    "printers": "Canon LBP-3010 / LBP-3100",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Аналог HP 35A"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 737",
    "printers": "Canon MF211 / MF212w / MF216n / MF226dn / MF231 / MF232w / MF244dw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2400,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Аналог HP 83A"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 719 / 719H",
    "printers": "Canon LBP-6300 / LBP-6650 / MF5840 / MF5880 / MF5940",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2100,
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
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "719H (6400 стр.) — заправка 750 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "EP-27",
    "printers": "Canon LBP-3200 / MF3110 / MF3228 / MF3240 / MF5630 / MF5730",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 500,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "brand": "Canon",
    "cartridge": "Cartridge 047",
    "printers": "Canon LBP112 / LBP113w / MF112 / MF113w",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1600,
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
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Барабан отдельно (049); аналог HP 18A"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 052",
    "printers": "Canon LBP212 / LBP214 / LBP215 / MF421dw / MF426dw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3100,
    "volume_ml": "",
    "refill_price": 650,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 550,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "052H (9200 стр.) — заправка 900 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "Cartridge 057",
    "printers": "Canon LBP223dw / LBP226dw / LBP228x / MF443dw / MF445dw",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3100,
    "volume_ml": "",
    "refill_price": 650,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 550,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "057H (10000 стр.) — заправка 950 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "C-EXV18",
    "printers": "Canon iR-1018 / iR-1020 / iR-1022 / iR-1024",
    "construct_type": "Туба",
    "yield_pages": 8400,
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
    "note": "Туба копира, без чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Canon",
    "cartridge": "C-EXV33",
    "printers": "Canon iR-2520 / iR-2525 / iR-2530",
    "construct_type": "Туба",
    "yield_pages": 14600,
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
    "note": "Туба копира А3"
  },
  {
    "category": "laser_mono",
    "brand": "Pantum",
    "cartridge": "PC-211 / PC-211EV",
    "printers": "Pantum P2200 / P2207 / P2500 / P2507 / M6500 / M6550 / M6607",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1600,
    "volume_ml": "",
    "refill_price": 600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 550,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "is_ours": true,
    "note": "Хит продаж; с вечным чипом — только заправка"
  },
  {
    "category": "laser_mono",
    "brand": "Pantum",
    "cartridge": "TL-420 / TL-420H / TL-420P",
    "printers": "Pantum P3010 / P3300 / M6700 / M6800 / M7100 / M7200 / M7300",
    "construct_type": "Туба",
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
    "is_ours": true,
    "note": "Тонер-туба; барабан отдельно (DL-420)"
  },
  {
    "category": "laser_mono",
    "brand": "Pantum",
    "cartridge": "TL-420X",
    "printers": "Pantum P3010 / P3300 / M6700 / M7100 / M7200 / M7300",
    "construct_type": "Туба",
    "yield_pages": 6000,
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
    "note": "Повышенный ресурс; барабан отдельно (DL-420)"
  },
  {
    "category": "laser_mono",
    "brand": "Pantum",
    "cartridge": "TL-425H / TL-425X",
    "printers": "Pantum P3305DN / M7105DN",
    "construct_type": "Туба",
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
    "note": "Тонер-туба (TL-425X — 6000 стр., 900 ₽)"
  },
  {
    "category": "laser_mono",
    "brand": "Pantum",
    "cartridge": "TL-5120 / TL-5120H",
    "printers": "Pantum BP5100 / BM5100",
    "construct_type": "Туба",
    "yield_pages": 6000,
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
    "note": "Высокоскоростная серия (DL-5120 отдельно)"
  },
  {
    "category": "laser_mono",
    "brand": "Pantum",
    "cartridge": "PC-110H",
    "printers": "Pantum P1000 / P2000 / P2050 / M5000 / M6000",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2300,
    "volume_ml": "",
    "refill_price": 600,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 550,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Старая линейка"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-1200",
    "printers": "Kyocera ECOSYS P2335d / P2335dn / M2235dn / M2735dn / M2835dw",
    "construct_type": "Туба",
    "yield_pages": 3000,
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
        "price": 350,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "Туба — только заправка и чип"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-1170",
    "printers": "Kyocera ECOSYS M2040dn / M2540dn / M2640idw",
    "construct_type": "Туба",
    "yield_pages": 7200,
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
    "note": "Туба — самый частый офисный Kyocera"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-1160",
    "printers": "Kyocera ECOSYS P2040dn / P2040dw",
    "construct_type": "Туба",
    "yield_pages": 7200,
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
    "note": "Туба — только заправка и чип"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-1150",
    "printers": "Kyocera ECOSYS P2235dn / M2135dn / M2635dn / M2735dw",
    "construct_type": "Туба",
    "yield_pages": 3000,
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
    "note": "Туба — только заправка и чип"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-1110",
    "printers": "Kyocera FS-1040 / FS-1020MFP / FS-1120MFP",
    "construct_type": "Туба",
    "yield_pages": 2500,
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
    "note": "Туба без чипа"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-1140",
    "printers": "Kyocera FS-1035MFP / FS-1135MFP / M2035dn / M2535dn",
    "construct_type": "Туба",
    "yield_pages": 7200,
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
    "note": "Туба — только заправка и чип"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-3160",
    "printers": "Kyocera ECOSYS P3045dn / P3050dn / M3145dn / M3645dn",
    "construct_type": "Туба",
    "yield_pages": 12500,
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
    "note": "Высокий ресурс"
  },
  {
    "category": "laser_mono",
    "brand": "Kyocera",
    "cartridge": "TK-3190",
    "printers": "Kyocera ECOSYS P3055dn / P3060dn / M3655idn / M3660idn",
    "construct_type": "Туба",
    "yield_pages": 25000,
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
    "note": "Крупная туба 25K"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "SCX-4200 (D4200A)",
    "printers": "Samsung SCX-4200 / SCX-4220",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3000,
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
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Встречается регулярно"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D209S / D209L",
    "printers": "Samsung SCX-4824 / SCX-4828 / ML-2855",
    "construct_type": "Всё-в-одном",
    "yield_pages": 5000,
    "volume_ml": "",
    "refill_price": 650,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 550,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Повышенный ресурс (D209L — 5K)"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D111S",
    "printers": "Samsung Xpress M2020 / M2022 / M2070",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1000,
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
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Аналог HP 106A по тонеру"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D101S",
    "printers": "Samsung ML-2160 / ML-2165 / SCX-3400 / SCX-3405",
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
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Популярный домашний/офисный"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D104S",
    "printers": "Samsung ML-1660 / ML-1665 / SCX-3200 / SCX-3205",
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
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Часто на прошивке"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D105S / D105L",
    "printers": "Samsung ML-1910 / ML-2525 / SCX-4600 / SCX-4623",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2500,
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
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Надёжная серия"
  },
  {
    "category": "laser_mono",
    "brand": "Samsung",
    "cartridge": "MLT-D203S / D203L",
    "printers": "Samsung ProXpress M3320 / M3820 / M3870 / M4020 / M4070",
    "construct_type": "Всё-в-одном",
    "yield_pages": 5000,
    "volume_ml": "",
    "refill_price": 700,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 600,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Офисная серия (D203E — 10K, 1000 ₽)"
  },
  {
    "category": "laser_mono",
    "brand": "Brother",
    "cartridge": "TN-2375",
    "printers": "Brother HL-L2300 / L2340 / DCP-L2500 / L2520 / L2540 / MFC-L2700",
    "construct_type": "Тонер-картридж",
    "yield_pages": 2600,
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
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Барабан отдельно (DR-2335); сброс флажком"
  },
  {
    "category": "laser_mono",
    "brand": "Brother",
    "cartridge": "TN-2335",
    "printers": "Brother HL-L2300 / DCP-L2500 / MFC-L2700",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1200,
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
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Младшая версия TN-2375"
  },
  {
    "category": "laser_mono",
    "brand": "Brother",
    "cartridge": "TN-1075 / TN-1095",
    "printers": "Brother HL-1110 / 1210 / DCP-1510 / 1610 / MFC-1810",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1000,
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
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Барабан отдельно (DR-1075)"
  },
  {
    "category": "laser_mono",
    "brand": "Brother",
    "cartridge": "TN-2275",
    "printers": "Brother HL-2240 / 2250 / DCP-7060 / 7065 / 7070 / MFC-7360",
    "construct_type": "Тонер-картридж",
    "yield_pages": 2600,
    "volume_ml": "",
    "refill_price": 550,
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
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Барабан отдельно (DR-2275)"
  },
  {
    "category": "laser_mono",
    "brand": "Brother",
    "cartridge": "TN-2080 / TN-2090",
    "printers": "Brother HL-2130 / 2132 / DCP-7055 / 7057",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1000,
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
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Барабан отдельно (DR-2085)"
  },
  {
    "category": "laser_mono",
    "brand": "Brother",
    "cartridge": "TN-2075",
    "printers": "Brother HL-2030 / 2040 / DCP-7010 / 7025 / MFC-7420",
    "construct_type": "Тонер-картридж",
    "yield_pages": 2500,
    "volume_ml": "",
    "refill_price": 550,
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
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Классика Brother"
  },
  {
    "category": "laser_mono",
    "brand": "Brother",
    "cartridge": "TN-3480",
    "printers": "Brother HL-L5000 / L6300 / DCP-L5500 / L6600 / MFC-L5700",
    "construct_type": "Тонер-картридж",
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
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 550,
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
    "note": "Высокий ресурс (DR-3400 отдельно)"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R02773 (3020)",
    "printers": "Xerox Phaser 3020 / WorkCentre 3025",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1500,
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
        "enabled": true,
        "price": 250,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 400,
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
    "note": "Аналог Samsung D111S по базе"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R01485 (3210)",
    "printers": "Xerox WorkCentre 3210 / 3220",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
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
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "106R01487 (4100 стр.) — 650 ₽"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R02778 (3215)",
    "printers": "Xerox Phaser 3052 / 3260 / WorkCentre 3215 / 3225",
    "construct_type": "Тонер-картридж",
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
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Драм-юнит 101R00474 отдельно"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R02183 (3010)",
    "printers": "Xerox Phaser 3010 / 3040 / WorkCentre 3045",
    "construct_type": "Туба",
    "yield_pages": 2300,
    "volume_ml": "",
    "refill_price": 550,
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
    "note": "Туба — только заправка и чип"
  },
  {
    "category": "laser_mono",
    "brand": "Xerox",
    "cartridge": "106R04348 (B205)",
    "printers": "Xerox B205 / B210 / B215",
    "construct_type": "Тонер-картридж",
    "yield_pages": 3000,
    "volume_ml": "",
    "refill_price": 650,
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
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Драм-юнит 101R00664 отдельно"
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "W2070A–W2073A (117A)",
    "printers": "HP Color Laser 150a / 150nw / MFP 178nw / 179fnw (Bk/C/M/Y)",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1000,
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
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": true,
    "note": "Цена за 1 цвет; конструктив Samsung CLT-404"
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CF350A–CF353A (130A)",
    "printers": "HP Color LJ Pro MFP M176n / M177fw (Bk/C/M/Y)",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1300,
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
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "is_ours": true,
    "note": "Цена за 1 цвет; драм-юнит CF354A отдельно"
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CB540A–CB543A (125A)",
    "printers": "HP Color LJ CP1215 / CP1515n / CM1312 (Bk/C/M/Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2200,
    "volume_ml": "",
    "refill_price": 850,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 550,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Цена за 1 цвет; аналог Canon 716"
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CE310A–CE313A (126A)",
    "printers": "HP Color LJ Pro CP1025 / M175 / M275 (Bk/C/M/Y)",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1200,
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
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Драм-юнит CE314A отдельно"
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CE320A–CE323A (128A)",
    "printers": "HP Color LJ Pro CP1525 / CM1415 (Bk/C/M/Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2000,
    "volume_ml": "",
    "refill_price": 850,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 550,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Цена за 1 цвет"
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "CF540A–CF543A (203A)",
    "printers": "HP Color LJ Pro M254 / M280 / M281 (Bk/C/M/Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1400,
    "volume_ml": "",
    "refill_price": 950,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 600,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Аналог Canon 054; есть X-версия"
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "W2210A–W2213A (207A)",
    "printers": "HP Color LJ Pro M255 / M282 / M283 (Bk/C/M/Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1350,
    "volume_ml": "",
    "refill_price": 950,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 600,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Чип можно переставлять с оригинала"
  },
  {
    "category": "laser_color",
    "brand": "HP",
    "cartridge": "W2030A–W2033A (415A)",
    "printers": "HP Color LJ Pro M454 / M479 (Bk/C/M/Y)",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2400,
    "volume_ml": "",
    "refill_price": 1100,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 650,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 500,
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
    "note": "Офисный цветной (X-версия — 1500 ₽)"
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "Cartridge 716 (Bk/C/M/Y)",
    "printers": "Canon LBP-5050 / MF8030 / MF8050",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2300,
    "volume_ml": "",
    "refill_price": 850,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 550,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Цена за 1 цвет; аналог HP 125A"
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "Cartridge 718 (Bk/C/M/Y)",
    "printers": "Canon LBP-7200 / 7660 / MF8330 / MF8350 / MF724 / MF728",
    "construct_type": "Всё-в-одном",
    "yield_pages": 3400,
    "volume_ml": "",
    "refill_price": 950,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 600,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Цена за 1 цвет"
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "Cartridge 729 (Bk/C/M/Y)",
    "printers": "Canon LBP-7010C / LBP-7018C",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1200,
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
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Аналог HP 126A"
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "Cartridge 731 (Bk/C/M/Y)",
    "printers": "Canon LBP-7100Cn / 7110Cw / MF8230 / MF8280 / MF623 / MF628",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1400,
    "volume_ml": "",
    "refill_price": 850,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 550,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Цена за 1 цвет"
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "Cartridge 045 (Bk/C/M/Y)",
    "printers": "Canon LBP611Cn / LBP613Cdw / MF631Cn / MF633Cdw / MF635Cx",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1400,
    "volume_ml": "",
    "refill_price": 900,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 550,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "045H — заправка 1100 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "Cartridge 054 (Bk/C/M/Y)",
    "printers": "Canon LBP621Cw / LBP623Cdw / MF641Cw / MF643Cdw / MF645Cx",
    "construct_type": "Всё-в-одном",
    "yield_pages": 1500,
    "volume_ml": "",
    "refill_price": 950,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 600,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 300,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "054H — заправка 1200 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Canon",
    "cartridge": "Cartridge 055 (Bk/C/M/Y)",
    "printers": "Canon LBP663Cdw / LBP664Cx / MF742Cdw / MF744Cdw / MF746Cx",
    "construct_type": "Всё-в-одном",
    "yield_pages": 2300,
    "volume_ml": "",
    "refill_price": 1050,
    "refill_orig_price": 0,
    "refill_cogs": 0,
    "repairs": {
      "drum": {
        "enabled": true,
        "price": 650,
        "cogs": 0
      },
      "blade": {
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "pcr": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "doctor": {
        "enabled": true,
        "price": 400,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 500,
        "cogs": 0
      },
      "chip": {
        "enabled": true,
        "price": 450,
        "cogs": 0
      },
      "full": {
        "enabled": false,
        "price": 0,
        "cogs": 0
      }
    },
    "is_ours": false,
    "note": "055H — заправка 1450 ₽"
  },
  {
    "category": "laser_color",
    "brand": "Samsung / Xerox",
    "cartridge": "CLT-K406S / C406S / M406S / Y406S",
    "printers": "Samsung CLP-360 / 365 / CLX-3300 / 3305 / SL-C410 / C460",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1500,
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
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "Драм-юнит CLT-R406 отдельно"
  },
  {
    "category": "laser_color",
    "brand": "Samsung / Xerox",
    "cartridge": "CLT-K404S / C404S / M404S / Y404S",
    "printers": "Samsung Xpress SL-C430 / C480",
    "construct_type": "Тонер-картридж",
    "yield_pages": 1500,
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
        "enabled": true,
        "price": 350,
        "cogs": 0
      },
      "mag_roller": {
        "enabled": true,
        "price": 450,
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
    "note": "База HP 117A"
  },
  {
    "category": "laser_color",
    "brand": "Samsung / Xerox",
    "cartridge": "Xerox 106R01631–1634",
    "printers": "Xerox Phaser 6000 / 6010 / WorkCentre 6015",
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
    "note": "Туба — только заправка и чип"
  },
  {
    "category": "laser_color",
    "brand": "Samsung / Xerox",
    "cartridge": "Xerox 106R02760–2763",
    "printers": "Xerox Phaser 6020 / 6022 / WorkCentre 6025 / 6027",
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
    "note": "Туба — только заправка и чип"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-5220 (K/C/M/Y)",
    "printers": "Kyocera ECOSYS P5021cdn / M5521cdn",
    "construct_type": "Туба",
    "yield_pages": 1200,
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
    "note": "Цветная туба — только заправка и чип"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-5230 (K/C/M/Y)",
    "printers": "Kyocera ECOSYS P5021cdw / M5521cdw",
    "construct_type": "Туба",
    "yield_pages": 2600,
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
    "note": "Цветная туба — только заправка и чип"
  },
  {
    "category": "laser_color",
    "brand": "Kyocera",
    "cartridge": "TK-5240 (K/C/M/Y)",
    "printers": "Kyocera ECOSYS P5026cdn / M5526cdn",
    "construct_type": "Туба",
    "yield_pages": 4000,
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
    "note": "Цветная туба — только заправка и чип"
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PG-445 / PG-445XL",
    "printers": "Canon PIXMA MG2440 / MG2540 / MG2940 / MX494 / TS3140 / TS3340",
    "construct_type": "Чёрный (с головкой)",
    "yield_pages": 180,
    "volume_ml": "8–15 мл",
    "refill_price": 300,
    "refill_orig_price": 450,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": true,
    "note": "Самый частый струйный Canon"
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "CL-446 / CL-446XL",
    "printers": "Canon PIXMA MG2440 / MG2540 / MG2940 / MX494 / TS3140 / TS3340",
    "construct_type": "Цветной 3-в-1 (с головкой)",
    "yield_pages": 180,
    "volume_ml": "9–13 мл",
    "refill_price": 400,
    "refill_orig_price": 550,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "3 цвета в одном корпусе"
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PG-440 / PG-440XL",
    "printers": "Canon PIXMA MG2140 / MG2240 / MG3140 / MG3540 / MG3640 / MX374",
    "construct_type": "Чёрный (с головкой)",
    "yield_pages": 180,
    "volume_ml": "8–21 мл",
    "refill_price": 300,
    "refill_orig_price": 450,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Популярная линейка PIXMA"
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "CL-441 / CL-441XL",
    "printers": "Canon PIXMA MG2140 / MG2240 / MG3140 / MG3540 / MG3640",
    "construct_type": "Цветной 3-в-1 (с головкой)",
    "yield_pages": 180,
    "volume_ml": "8–15 мл",
    "refill_price": 400,
    "refill_orig_price": 550,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "3 цвета в одном корпусе"
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PG-510 / PG-512",
    "printers": "Canon PIXMA MP240 / MP250 / MP270 / MP280 / MP495 / iP2700",
    "construct_type": "Чёрный (с головкой)",
    "yield_pages": 220,
    "volume_ml": "9–15 мл",
    "refill_price": 300,
    "refill_orig_price": 450,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Классика PIXMA"
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "CL-511 / CL-513",
    "printers": "Canon PIXMA MP240 / MP250 / MP270 / MP280 / MP495 / iP2700",
    "construct_type": "Цветной 3-в-1 (с головкой)",
    "yield_pages": 244,
    "volume_ml": "9–13 мл",
    "refill_price": 400,
    "refill_orig_price": 550,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Классика PIXMA"
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PG-40 / CL-41",
    "printers": "Canon PIXMA iP1600 / iP1800 / MP150 / MP160 / MP190 / MP210",
    "construct_type": "Чёрный / Цветной (с головкой)",
    "yield_pages": 200,
    "volume_ml": "12–16 мл",
    "refill_price": 350,
    "refill_orig_price": 500,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Старая серия (ч/б 300 ₽, цв. 350 ₽)"
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PGI-450 / CLI-451",
    "printers": "Canon PIXMA MG5440 / MG5540 / MG5640 / MG6440 / iP7240 / iX6840",
    "construct_type": "Чернильница (1 цвет)",
    "yield_pages": 300,
    "volume_ml": "7–15 мл",
    "refill_price": 250,
    "refill_orig_price": 400,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Раздельные чернильницы, цена за 1 шт."
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PGI-470 / CLI-471 / 480 / 481",
    "printers": "Canon PIXMA MG5740 / MG6840 / TS5040 / TS6140 / TS8140",
    "construct_type": "Чернильница (1 цвет)",
    "yield_pages": 300,
    "volume_ml": "7–15 мл",
    "refill_price": 250,
    "refill_orig_price": 400,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Раздельные чернильницы, цена за 1 шт."
  },
  {
    "category": "inkjet",
    "brand": "Canon",
    "cartridge": "PGI-1400XL / 2400XL",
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
    "cartridge": "HP 123 / 123XL (Black)",
    "printers": "HP DeskJet 1115 / 2130 / 2620 / 2630 / 3630 / 3775 / 3835",
    "construct_type": "Чёрный (с головкой)",
    "yield_pages": 120,
    "volume_ml": "4–10 мл",
    "refill_price": 300,
    "refill_orig_price": 450,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Массовая линейка DeskJet"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 123 / 123XL (Color)",
    "printers": "HP DeskJet 1115 / 2130 / 2620 / 2630 / 3630 / 3775 / 3835",
    "construct_type": "Цветной 3-в-1 (с головкой)",
    "yield_pages": 100,
    "volume_ml": "6–9 мл",
    "refill_price": 350,
    "refill_orig_price": 500,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "3 цвета в одном корпусе"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 652 / 650 (Black)",
    "printers": "HP DeskJet Ink Advantage 1115 / 2135 / 3635 / 3775 / 3835 / 4535",
    "construct_type": "Чёрный (с головкой)",
    "yield_pages": 360,
    "volume_ml": "6–12 мл",
    "refill_price": 300,
    "refill_orig_price": 450,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Ink Advantage"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 652 / 650 (Color)",
    "printers": "HP DeskJet Ink Advantage 1115 / 2135 / 3635 / 3775 / 3835 / 4535",
    "construct_type": "Цветной 3-в-1 (с головкой)",
    "yield_pages": 200,
    "volume_ml": "6–9 мл",
    "refill_price": 350,
    "refill_orig_price": 500,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Ink Advantage"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 121 / 122 (Black / Color)",
    "printers": "HP DeskJet D1663 / F2483 / 1000 / 1050 / 2050 / 3050",
    "construct_type": "Чёрный / Цветной (с головкой)",
    "yield_pages": 120,
    "volume_ml": "4–10 мл",
    "refill_price": 300,
    "refill_orig_price": 450,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Цветной — 350 ₽"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 46 / 46XL (Black / Color)",
    "printers": "HP DeskJet Ink Advantage 2020hc / 2520hc / Ultra 4729",
    "construct_type": "Увеличенный (с головкой)",
    "yield_pages": 1500,
    "volume_ml": "15–20 мл",
    "refill_price": 350,
    "refill_orig_price": 500,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Высокий ресурс"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 178 / 655 (Bk/C/M/Y)",
    "printers": "HP Photosmart B8553 / C5383 / DeskJet 3525 / 5525 / 6525",
    "construct_type": "Чернильница (1 цвет)",
    "yield_pages": 250,
    "volume_ml": "6–12 мл",
    "refill_price": 250,
    "refill_orig_price": 400,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "Цена за 1 картридж"
  },
  {
    "category": "inkjet",
    "brand": "HP",
    "cartridge": "HP 950 / 951 / 953 (Bk/C/M/Y)",
    "printers": "HP OfficeJet Pro 8100 / 8600 / 8210 / 8710 / 8720",
    "construct_type": "Пигментный офисный (1 цвет)",
    "yield_pages": 1000,
    "volume_ml": "15–40 мл",
    "refill_price": 550,
    "refill_orig_price": 800,
    "refill_cogs": 0,
    "repairs": {},
    "is_ours": false,
    "note": "XL чёрный — от 650 ₽"
  },
  {
    "category": "inkjet",
    "brand": "Epson / СНПЧ",
    "cartridge": "СНПЧ — 1 цвет (дозаправка)",
    "printers": "Epson L110 / L120 / L3100 / L3150 / L3250 / Canon G-серия / HP Ink Tank",
    "construct_type": "Донорная ёмкость (1 цвет)",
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
  }
]
""")
