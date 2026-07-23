from __future__ import annotations

import re
from typing import Any

RGBA = re.compile(r"rgba?\((\d+)[,\s]+(\d+)[,\s]+(\d+)(?:[,\s/]+([\d.]+))?\)")


def parse_rgb(value: str) -> tuple[int, int, int] | None:
    value = value.strip()
    if value.startswith("#"):
        raw = value[1:]
        if len(raw) == 3:
            raw = "".join(character * 2 for character in raw)
        if len(raw) >= 6:
            try:
                return tuple(int(raw[index : index + 2], 16) for index in (0, 2, 4))
            except ValueError:
                return None
    match = RGBA.fullmatch(value)
    if match:
        return tuple(int(match.group(index)) for index in (1, 2, 3))
    return None


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    channels = []
    for value in rgb:
        channel = value / 255
        channels.append(channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(foreground: str, background: str) -> float | None:
    foreground_rgb = parse_rgb(foreground)
    background_rgb = parse_rgb(background)
    if not foreground_rgb or not background_rgb:
        return None
    light, dark = sorted(
        (relative_luminance(foreground_rgb), relative_luminance(background_rgb)),
        reverse=True,
    )
    return round((light + 0.05) / (dark + 0.05), 2)


def audit_text_contrast(text_styles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []
    for item in text_styles:
        ratio = contrast_ratio(item["color"], item["background"])
        if ratio is None:
            continue
        large = item["font_size"] >= 24 or (item["font_size"] >= 18.66 and item["bold"])
        minimum = 3.0 if large else 4.5
        if ratio < minimum:
            failures.append({**item, "ratio": ratio, "minimum": minimum})
    return failures
