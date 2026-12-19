"""Local speech recognition and transparent, deterministic highlight ranking."""

import collections
import re
import tempfile
from pathlib import Path
from functools import lru_cache
from .cancellation import check


@lru_cache(maxsize=1)
def _model(name, device, compute_type, threads):
    from faster_whisper import WhisperModel

    return WhisperModel(
        name, device=device, compute_type=compute_type, cpu_threads=threads, num_workers=1
    )


def transcribe(source, budget):
    check()
    args = (budget["model"], budget["device"], budget["compute_type"], budget["threads"])
    try:
        model = _model(*args)
    except RuntimeError:
        if budget["device"] != "cuda":
            raise
        model = _model(budget["model"], "cpu", "int8", budget["threads"])
    # Decode explicitly to 16kHz mono. This bounds channels/sample rate, restricts
    # container protocols, and avoids incompatible PyAV decoder APIs.
    import numpy as np
    from .media import run, PROTOCOLS, FORMATS

    with tempfile.TemporaryDirectory(prefix="audio-", dir=Path(source).parent) as temp:
        audio_path = Path(temp) / "audio.f32"
        run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-nostdin",
                "-protocol_whitelist",
                PROTOCOLS,
                "-format_whitelist",
                FORMATS,
                "-threads",
                str(budget["threads"]),
                "-i",
                str(source),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "f32le",
                str(audio_path),
            ],
            timeout=1800,
        )
        audio = np.memmap(audio_path, dtype="float32", mode="r")
        segments, info = model.transcribe(
            audio,
            beam_size=1,
            vad_filter=True,
            word_timestamps=True,
            condition_on_previous_text=False,
        )
        result = []
        for s in segments:
            check()
            result.append(
                dict(
                    start=s.start,
                    end=s.end,
                    text=s.text.strip(),
                    words=[
                        dict(start=w.start, end=w.end, text=w.word.strip()) for w in (s.words or [])
                    ],
                )
            )
        del audio
    return dict(
        language=info.language,
        segments=result,
        engine="faster-whisper",
        model=budget["model"],
        settings_version=1,
    )


STOP = set(
    "the a an and or to of in for is it that this with i you we they as be are was on at but so have my your our from not can will just its".split()
)


def metadata(text):
    words = re.findall(r"[\w’']+", text, re.UNICODE)
    ranked = collections.Counter(w.lower() for w in words if len(w) > 3 and w.lower() not in STOP)
    return dict(
        title=(
            re.split(r"(?<=[.!?])\s+", text.strip())[0][:100].rsplit(" ", 1)[0]
            if len(text.strip()) > 100
            else text.strip()
        )
        or "Podcast highlight",
        hook=next(
            (s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip().endswith("?")),
            text[:140],
        ),
        description=text[:400],
        hashtags=["#" + w for w, _ in ranked.most_common(5)],
        metadata_method="extractive (from transcript)",
    )


def sentences(transcript):
    """Prefer punctuation and word timestamps over arbitrary Whisper segments."""
    result, pending = [], []
    for segment in transcript["segments"]:
        for word in segment.get("words") or [segment]:
            pending.append(word)
            if re.search(r"[.!?。！？۔؟][\"’”\']?$", word["text"].strip()):
                result.append(
                    dict(
                        start=pending[0]["start"],
                        end=pending[-1]["end"],
                        text=" ".join(w["text"].strip() for w in pending),
                        complete=True,
                    )
                )
                pending = []
    if pending:
        result.append(
            dict(
                start=pending[0]["start"],
                end=pending[-1]["end"],
                text=" ".join(w["text"].strip() for w in pending),
                complete=False,
            )
        )
    return result


def highlights(transcript, duration, count=6, min_seconds=15, max_seconds=90, topic=""):
    segments = sentences(transcript)
    candidates = []
    wanted = set(re.findall(r"\w+", topic.lower())) - STOP
    target = (min_seconds + max_seconds) / 2
    for i, segment in enumerate(segments):
        start = max(0, segment["start"] - 0.12)
        texts = []
        for s in segments[i:]:
            end = min(duration, s["end"] + 0.15)
            if end - start > max_seconds:
                break
            texts.append(s["text"])
            if end - start < min_seconds or not s["complete"]:
                continue
            text = " ".join(texts)
            words = re.findall(r"\w+", text.lower())
            tokens = set(words) - STOP
            relevance = len(tokens & wanted) / max(1, len(wanted))
            if wanted and not relevance:
                continue
            hook = sum(
                text.lower().count(x) for x in ("why", "how", "because", "learn", "mistake", "?")
            )
            # Balanced speech, explicit topic relevance, sentence completeness and target length.
            score = (
                min(len(words) / (end - start), 3)
                + relevance * 5
                + min(hook, 5) * 0.3
                - abs(end - start - target) / max_seconds
            )
            if re.match(r"^(and|but|so|because|they|it|that)\b", text.lower()):
                score -= 0.6  # Context-dependent opening.
            candidates.append(
                dict(
                    start=round(start, 3),
                    end=round(end, 3),
                    score=round(score, 3),
                    **metadata(text)
                )
            )
    selected = []
    for c in sorted(candidates, key=lambda x: x["score"], reverse=True):
        if any(min(c["end"], p["end"]) > max(c["start"], p["start"]) for p in selected):
            continue
        selected.append(
            dict(
                c,
                id=str(len(selected) + 1),
                resolution=720,
                captions=True,
                silence=True,
                tracking=True,
                crop=0.5,
                brand="",
                revision=1,
                aspect="9:16",
                quality="compressed",
                mode="precise",
            )
        )
        if len(selected) >= count:
            break
    return sorted(selected, key=lambda x: x["start"])
