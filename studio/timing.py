"""Shared edit decision rules. End points are exclusive; precision is source-frame bounded."""

import math
import re


def seconds(value):
    if isinstance(value, bool):
        raise ValueError("Invalid timestamp")
    if isinstance(value, str) and ":" in value:
        if not re.fullmatch(r"\d{2,}:\d{2}:\d{2}(?:\.\d{1,3})?", value):
            raise ValueError("Use HH:MM:SS.mmm")
        h, m, s = value.split(":")
        if int(m) >= 60 or float(s) >= 60:
            raise ValueError("Minutes and seconds must be below 60")
        value = int(h) * 3600 + int(m) * 60 + float(s)
    value = float(value)
    if not math.isfinite(value) or value < 0:
        raise ValueError("Timestamp must be finite and nonnegative")
    return value


def dimensions(info, clip, preview=False):
    ratio = clip.get("aspect", "9:16")
    if ratio == "source":
        w, h = info["width"], info["height"]
        if preview and max(w, h) > 1280:
            scale = 1280 / max(w, h)
            w, h = w * scale, h * scale
    else:
        a, b = map(int, ratio.split(":"))
        short = 720 if preview else clip.get("resolution", 720)
        if clip.get("quality") == "original" and not preview:
            short = min(info["width"], info["height"])
        w, h = (short, short * b / a) if a <= b else (short * a / b, short)
    return max(2, round(w / 2) * 2), max(2, round(h / 2) * 2)
