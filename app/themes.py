import zlib
from typing import Dict, List, Tuple

PASTEL_PRESETS: List[Dict[str, str]] = [
    {
        "id": "mint",
        "name": "Мятно-зелёный",
        "bg": "#EEF8F1",
        "card": "#F5FCF7",
        "border": "#A9DFBF",
        "header": "#1E6F43",
        "header_sep": "#2A8A55",
        "accent": "#198744",
        "accent_hover": "#1E9E51",
        "selection": "#D4EFDF",
        "selection_text": "#145A32",
        "dot": "#2ECC71",
    },
    {
        "id": "sky",
        "name": "Небесно-голубой",
        "bg": "#EEF5FC",
        "card": "#F5FAFF",
        "border": "#AED6F1",
        "header": "#21618C",
        "header_sep": "#2E86C1",
        "accent": "#2471A3",
        "accent_hover": "#2E86C1",
        "selection": "#D6EAF8",
        "selection_text": "#1B4F72",
        "dot": "#3498DB",
    },
    {
        "id": "peach",
        "name": "Персиковый",
        "bg": "#FDF3EC",
        "card": "#FFF9F4",
        "border": "#F5CBA7",
        "header": "#A04000",
        "header_sep": "#BA4A00",
        "accent": "#CA6F1E",
        "accent_hover": "#DC7633",
        "selection": "#FAE5D3",
        "selection_text": "#784212",
        "dot": "#E67E22",
    },
    {
        "id": "lavender",
        "name": "Лавандовый",
        "bg": "#F5F0FA",
        "card": "#FAF7FD",
        "border": "#D2B4DE",
        "header": "#5B2C6F",
        "header_sep": "#7D3C98",
        "accent": "#7D3C98",
        "accent_hover": "#8E44AD",
        "selection": "#E8DAEF",
        "selection_text": "#4A235A",
        "dot": "#9B59B6",
    },
    {
        "id": "sand",
        "name": "Песочно-жёлтый",
        "bg": "#FCF8EA",
        "card": "#FFFCF2",
        "border": "#F7DC6F",
        "header": "#7D6608",
        "header_sep": "#9A7D0A",
        "accent": "#B7950B",
        "accent_hover": "#D4AC0D",
        "selection": "#FCF3CF",
        "selection_text": "#7D6608",
        "dot": "#F1C40F",
    },
    {
        "id": "rose",
        "name": "Нежно-розовый",
        "bg": "#FDF0F4",
        "card": "#FFF7FA",
        "border": "#F5B7B1",
        "header": "#922B21",
        "header_sep": "#B03A2E",
        "accent": "#C0392B",
        "accent_hover": "#D94B3D",
        "selection": "#FADBD8",
        "selection_text": "#78281F",
        "dot": "#EC7063",
    },
]

PRESET_BY_ID: Dict[str, Dict[str, str]] = {p["id"]: p for p in PASTEL_PRESETS}


def _hex_to_rgb(hex_str: str) -> Tuple[int, int, int]:
    s = (hex_str or "").strip().lstrip("#")
    if len(s) != 6:
        return (25, 135, 68)
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        return (25, 135, 68)


def _rgb_to_hex(rgb: Tuple[int, int, int]) -> str:
    r, g, b = [max(0, min(255, int(c))) for c in rgb]
    return f"#{r:02X}{g:02X}{b:02X}"


def _mix(c1: Tuple[int, int, int], c2: Tuple[int, int, int], ratio: float) -> str:
    return _rgb_to_hex(
        (
            int(c1[0] * (1 - ratio) + c2[0] * ratio),
            int(c1[1] * (1 - ratio) + c2[1] * ratio),
            int(c1[2] * (1 - ratio) + c2[2] * ratio),
        )
    )


def get_theme_palette(theme_id: str = "mint", custom_hex: str = "") -> Dict[str, str]:
    if theme_id == "custom" and custom_hex and custom_hex.startswith("#") and len(custom_hex.strip()) == 7:
        base = _hex_to_rgb(custom_hex)
        white = (255, 255, 255)
        dark = (24, 32, 36)
        return {
            "id": "custom",
            "name": f"Свой ({custom_hex.upper()})",
            "bg": _mix(base, white, 0.88),
            "card": _mix(base, white, 0.93),
            "border": _mix(base, white, 0.55),
            "header": _mix(base, dark, 0.35),
            "header_sep": _mix(base, dark, 0.20),
            "accent": _mix(base, dark, 0.12),
            "accent_hover": _rgb_to_hex(base),
            "selection": _mix(base, white, 0.72),
            "selection_text": _mix(base, dark, 0.45),
            "dot": _rgb_to_hex(base),
        }
    return PRESET_BY_ID.get(theme_id, PASTEL_PRESETS[0])


def default_theme_for_index(idx: int) -> str:
    return PASTEL_PRESETS[idx % len(PASTEL_PRESETS)]["id"]


# ==================== PRICE TAB BRAND PALETTES ====================
# Each palette provides calm, harmonious pastel tones for brand pills,
# section banners, expanded repair cards, and repair badges.
BRAND_PALETTE_ALL: Dict[str, str] = {
    "accent": "#145A32",
    "accent_hover": "#1E6F43",
    "pill_bg": "#F2FAF5",
    "pill_hover": "#E2F3E8",
    "pill_border": "#B7DEC5",
    "pill_text": "#1D4D33",
    "banner_bg": "#EDF7F1",
    "banner_text": "#145A32",
    "card_bg": "#EEF8F1",
    "card_border": "#A9D4B8",
    "row_hover": "#F5FBF7",
    "row_expanded": "#EDF7F1",
    "badge_border": "#A9D4B8",
    "price_text": "#145A32",
}

NAMED_BRAND_PALETTES: Dict[str, Dict[str, str]] = {
    "hp": {
        "accent": "#21618C",
        "accent_hover": "#2874A6",
        "pill_bg": "#F0F7FC",
        "pill_hover": "#DFEEF9",
        "pill_border": "#AED6F1",
        "pill_text": "#1B4F72",
        "banner_bg": "#EBF5FB",
        "banner_text": "#1B4F72",
        "card_bg": "#EEF6FC",
        "card_border": "#9CC8E8",
        "row_hover": "#F5FAFE",
        "row_expanded": "#EAF4FB",
        "badge_border": "#A9D2EE",
        "price_text": "#1B4F72",
    },
    "canon": {
        "accent": "#943126",
        "accent_hover": "#B03A2E",
        "pill_bg": "#FDF3F2",
        "pill_hover": "#F9E2DF",
        "pill_border": "#E6B0AA",
        "pill_text": "#78281F",
        "banner_bg": "#FDEDEC",
        "banner_text": "#78281F",
        "card_bg": "#FDF1F0",
        "card_border": "#DFAAA4",
        "row_hover": "#FEF7F6",
        "row_expanded": "#FCECEB",
        "badge_border": "#E4B5AF",
        "price_text": "#943126",
    },
    "pantum": {
        "accent": "#9A6304",
        "accent_hover": "#B9770E",
        "pill_bg": "#FEF9EB",
        "pill_hover": "#FCF0D0",
        "pill_border": "#F0C97E",
        "pill_text": "#7D5206",
        "banner_bg": "#FDF5DE",
        "banner_text": "#7D5206",
        "card_bg": "#FEF8E8",
        "card_border": "#E9BF70",
        "row_hover": "#FFFBF2",
        "row_expanded": "#FDF4DC",
        "badge_border": "#ECC882",
        "price_text": "#8C5904",
    },
    "kyocera": {
        "accent": "#633974",
        "accent_hover": "#7D3C98",
        "pill_bg": "#F8F2FB",
        "pill_hover": "#EDE0F4",
        "pill_border": "#D2B4DE",
        "pill_text": "#4A235A",
        "banner_bg": "#F4EAF8",
        "banner_text": "#512E5F",
        "card_bg": "#F6EEF9",
        "card_border": "#C7A3D6",
        "row_hover": "#FAF6FC",
        "row_expanded": "#F3E8F7",
        "badge_border": "#CEB0DB",
        "price_text": "#633974",
    },
    "samsung": {
        "accent": "#2E4053",
        "accent_hover": "#3D566E",
        "pill_bg": "#F2F5F8",
        "pill_hover": "#E2E9F0",
        "pill_border": "#B4C6DC",
        "pill_text": "#283747",
        "banner_bg": "#EBF0F6",
        "banner_text": "#283747",
        "card_bg": "#EEF3F8",
        "card_border": "#A9BDD4",
        "row_hover": "#F6F8FB",
        "row_expanded": "#EBF0F6",
        "badge_border": "#B4C6DC",
        "price_text": "#2E4053",
    },
    "brother": {
        "accent": "#117864",
        "accent_hover": "#148F77",
        "pill_bg": "#EEF9F6",
        "pill_hover": "#DAF2EC",
        "pill_border": "#9CD9CC",
        "pill_text": "#0E6251",
        "banner_bg": "#E8F7F3",
        "banner_text": "#0E6251",
        "card_bg": "#ECF9F6",
        "card_border": "#92D4C6",
        "row_hover": "#F4FCFA",
        "row_expanded": "#E6F6F2",
        "badge_border": "#9FD9CC",
        "price_text": "#117864",
    },
    "xerox": {
        "accent": "#A0335A",
        "accent_hover": "#BC3F6C",
        "pill_bg": "#FDF1F5",
        "pill_hover": "#F8DFE8",
        "pill_border": "#E5B2C4",
        "pill_text": "#7D2444",
        "banner_bg": "#FCEBF1",
        "banner_text": "#7D2444",
        "card_bg": "#FCEFF3",
        "card_border": "#DF9FB5",
        "row_hover": "#FEF6F9",
        "row_expanded": "#FAEAEF",
        "badge_border": "#E4B0C2",
        "price_text": "#982F55",
    },
    "epson": {
        "accent": "#1F5A8A",
        "accent_hover": "#2972AB",
        "pill_bg": "#EFF5FA",
        "pill_hover": "#DCEAF5",
        "pill_border": "#A4C7E3",
        "pill_text": "#17466B",
        "banner_bg": "#E9F2F9",
        "banner_text": "#17466B",
        "card_bg": "#EDF5FB",
        "card_border": "#9BBFE0",
        "row_hover": "#F5F9FD",
        "row_expanded": "#E8F1F8",
        "badge_border": "#A5C7E4",
        "price_text": "#1F5A8A",
    },
}

# 10 Reserve Pastel Palettes for any newly added brand or category (deterministic assignment)
RESERVE_BRAND_HEXES: List[str] = [
    "#5B7B3A",  # 1. Olive
    "#C86D3B",  # 2. Peach / Copper
    "#4A708B",  # 3. Steel Blue
    "#2E8B6E",  # 4. Mint Emerald
    "#A65E74",  # 5. Dusty Rose
    "#9E7B2F",  # 6. Warm Ochre
    "#7A4978",  # 7. Soft Plum
    "#4F7965",  # 8. Calm Sage
    "#5566A6",  # 9. Lavender Blue
    "#8C6D46",  # 10. Warm Sand
]


def _make_brand_palette_from_hex(hex_str: str) -> Dict[str, str]:
    base = _hex_to_rgb(hex_str)
    white = (255, 255, 255)
    dark = (22, 28, 34)
    accent = _mix(base, dark, 0.14)
    return {
        "accent": accent,
        "accent_hover": _rgb_to_hex(base),
        "pill_bg": _mix(base, white, 0.91),
        "pill_hover": _mix(base, white, 0.82),
        "pill_border": _mix(base, white, 0.56),
        "pill_text": _mix(base, dark, 0.30),
        "banner_bg": _mix(base, white, 0.88),
        "banner_text": _mix(base, dark, 0.28),
        "card_bg": _mix(base, white, 0.90),
        "card_border": _mix(base, white, 0.52),
        "row_hover": _mix(base, white, 0.94),
        "row_expanded": _mix(base, white, 0.88),
        "badge_border": _mix(base, white, 0.55),
        "price_text": accent,
    }


def get_brand_palette(brand_name: str) -> Dict[str, str]:
    """
    Returns a calm pastel palette for a brand name.
    Known brands get dedicated signature colors; any new/custom brand gets a
    consistent palette from the 10 reserve pastel schemes.
    """
    clean = (brand_name or "").strip().lower()
    if not clean or clean == "все":
        return BRAND_PALETTE_ALL

    if clean in NAMED_BRAND_PALETTES:
        return NAMED_BRAND_PALETTES[clean]

    # Match combined brand names cleanly (e.g., "Samsung / Xerox", "Epson / СНПЧ...")
    for key in ("hp", "canon", "pantum", "kyocera", "samsung", "brother", "xerox", "epson"):
        if clean.startswith(key) or f" {key}" in clean:
            return NAMED_BRAND_PALETTES[key]

    idx = zlib.crc32(clean.encode("utf-8")) % len(RESERVE_BRAND_HEXES)
    return _make_brand_palette_from_hex(RESERVE_BRAND_HEXES[idx])
