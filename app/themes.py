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
