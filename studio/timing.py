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


def srt_segments(value, duration):
    """Import reviewed, non-overlapping SRT cues with optional speaker labels."""
    if not isinstance(value, str) or not value.strip() or len(value) > 250_000:
        raise ValueError("Paste an SRT transcript up to 250,000 characters.")
    value = value.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    segments = []
    end = 0.0
    stamp = r"[0-9]{2,6}:[0-9]{2}:[0-9]{2},[0-9]{3}"
    for cue in re.split(r"\n[ \t]*\n+", value.strip()):
        lines = cue.splitlines()
        if lines[0].strip().isascii() and lines[0].strip().isdecimal():
            lines.pop(0)
        if len(lines) < 2:
            raise ValueError("Each cue needs a time range and caption text.")
        pair = re.fullmatch(rf"({stamp})[ \t]+-->[ \t]+({stamp})", lines[0].strip())
        if not pair:
            raise ValueError("Use SRT ranges such as 00:00:01,000 --> 00:00:04,000.")
        start, stop = (seconds(item.replace(",", ".")) for item in pair.groups())
        text = "\n".join(line.strip() for line in lines[1:]).strip()
        if not end <= start < stop <= duration or not text or len(text) > 2000:
            raise ValueError("Use ordered cues within the video. Put simultaneous speakers in one cue.")
        segments.append(dict(start=start, end=stop, text=text, words=[]))
        end = stop
    return segments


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
