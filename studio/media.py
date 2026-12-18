"""Bounded local media processing. No shell commands or remote media protocols."""

import json
import math
import re
import subprocess
import os
import signal
import sys
import tempfile
import time
from .cancellation import check
from fractions import Fraction
from pathlib import Path

FFMPEG = "ffmpeg"
PROTOCOLS = "file,pipe"
FORMATS = "mov,matroska,webm,avi,mpegts,flv,ogg"


def run(args, timeout=1800, cwd=None):
    check()
    # Disk-backed diagnostics prevent large stderr streams exhausting worker RAM.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).resolve().parent.parent / "process_exec.py"),
                *args,
            ],
            stdout=out,
            stderr=err,
            cwd=cwd,
            start_new_session=True,
        )
        try:
            deadline = time.monotonic() + timeout
            while True:
                check()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(args, timeout)
                try:
                    proc.wait(timeout=min(1, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
            check()
        except BaseException:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            raise
        out.seek(0)
        err.seek(0)
        result = subprocess.CompletedProcess(
            args,
            proc.returncode,
            out.read(8 * 1024**2).decode(errors="replace"),
            err.read(8 * 1024**2).decode(errors="replace"),
        )
    if result.returncode:
        # Log diagnostic locally; never return command paths or raw stderr to browsers.
        import logging

        logging.getLogger(__name__).error("Media command failed: %s", result.stderr[-3000:])
        raise ValueError("Media processing failed. Check the worker log.")
    return result


def probe(source):
    result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            PROTOCOLS,
            "-format_whitelist",
            FORMATS,
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(source),
        ],
        timeout=30,
    )
    info = json.loads(result.stdout)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    audio = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    duration = float(info.get("format", {}).get("duration", 0))
    if not video or not math.isfinite(duration) or duration < 0.1:
        raise ValueError("Upload a valid video with a readable duration.")
    if video["width"] > 7680 or video["height"] > 7680:
        raise ValueError("Source dimensions exceed the 8K limit.")
    rotation = next(
        (x.get("rotation", 0) for x in video.get("side_data_list", []) if "rotation" in x),
        video.get("tags", {}).get("rotate", 0),
    )
    if abs(float(rotation)) % 180 == 90:
        video["width"], video["height"] = video["height"], video["width"]
    fps = (
        float(Fraction(video.get("avg_frame_rate", "0/1")))
        if video.get("avg_frame_rate") not in (None, "0/0")
        else 0
    )
    return dict(
        duration=duration,
        width=video["width"],
        height=video["height"],
        fps=fps,
        audio=bool(audio),
        codec=video.get("codec_name"),
        has_b_frames=video.get("has_b_frames", 0),
        audio_codec=audio.get("codec_name") if audio else None,
        container=info.get("format", {}).get("format_name", ""),
    )


def speech_intervals(source, start, end, enabled):
    """Remove >0.6s pauses, keeping 120ms handles; reject over-aggressive cuts."""
    duration = end - start
    if not enabled:
        return [(0.0, duration)]
    result = run(
        [
            FFMPEG,
            "-hide_banner",
            "-nostdin",
            "-protocol_whitelist",
            PROTOCOLS,
            "-format_whitelist",
            FORMATS,
            "-ss",
            str(start),
            "-t",
            str(duration),
            "-i",
            str(source),
            "-vn",
            "-af",
            "silencedetect=noise=-35dB:d=0.8",
            "-f",
            "null",
            "-",
        ],
        timeout=300,
    )
    intervals, cursor, silence_start = [], 0.0, None
    for kind, value in re.findall(r"silence_(start|end):\s*([\d.]+)", result.stderr):
        t = min(duration, max(0.0, float(value)))
        if kind == "start":
            silence_start = t
        elif silence_start is not None:
            left, right = min(duration, silence_start + 0.25), max(0.0, t - 0.25)
            if left > cursor:
                intervals.append((cursor, left))
            cursor = max(cursor, right)
            silence_start = None
    if silence_start is not None:
        if silence_start + 0.25 > cursor:
            intervals.append((cursor, min(duration, silence_start + 0.25)))
    elif cursor < duration:
        intervals.append((cursor, duration))
    intervals = [(a, b) for a, b in intervals if b - a >= 0.05]
    if sum(b - a for a, b in intervals) < 15 or len(intervals) > 64:
        return [(0.0, duration)]
    return intervals or [(0.0, duration)]


def track_faces(source, start, duration, fallback=0.5):
    """Face/mouth-motion heuristic, not identity recognition or diarization.

    Sample at 2fps on a small frame; switch only after sustained evidence.
    Unknown/off-screen speakers retain the previous crop (manual override available).
    """
    import cv2

    cv2.setNumThreads(1)
    # OpenCV reports the container time base as FPS for some WebM inputs.
    # Sample by decoder timestamps with FFmpeg, then read the small frames in order.
    with tempfile.TemporaryDirectory(prefix="tracking-", dir=Path(source).parent) as temp:
        sampled = Path(temp) / "samples.mkv"
        run(
            [
                FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin",
                "-protocol_whitelist", PROTOCOLS, "-format_whitelist", FORMATS,
                "-threads", "1", "-ss", str(start), "-i", str(source),
                "-t", str(duration), "-an", "-sn", "-dn", "-filter_threads", "1",
                "-vf", "fps=2,scale=480:480:force_original_aspect_ratio=decrease,format=gray",
                "-c:v", "ffv1", "-threads", "1", str(sampled),
            ],
            timeout=600,
        )
        return _track_sampled_faces(cv2, sampled, duration, fallback)


def _track_sampled_faces(cv2, sampled, duration, fallback):
    # OpenCV 5 removed Haar CascadeClassifier. YuNet is a small bundled MIT
    # model and works offline on both supported OpenCV major versions.
    if hasattr(cv2, 'FaceDetectorYN_create'):
        import hashlib
        model = Path(__file__).parent / 'models/face_detection_yunet_2023mar.onnx'
        if hashlib.sha256(model.read_bytes()).hexdigest() != '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4':
            raise ValueError('Face detector model integrity check failed.')
        detector = cv2.FaceDetectorYN_create(str(model), '', (480, 480), 0.7, 0.3, 5000)
        cascade = None
    else:
        detector = None
        cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    cap = cv2.VideoCapture(str(sampled), cv2.CAP_FFMPEG)
    points, center, previous, pending, votes = [], fallback, {}, None, 0
    try:
        for step in range(math.ceil(duration * 2)):
            check()
            t = step / 2
            ok, frame = cap.read()
            if not ok:
                break
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            if detector is None:
                faces = cascade.detectMultiScale(gray, scaleFactor=1.12, minNeighbors=5, minSize=(25, 25))
            else:
                detector.setInputSize((frame.shape[1], frame.shape[0]))
                _, detections = detector.detect(frame)
                faces = []
                for face in (() if detections is None else detections):
                    if not all(math.isfinite(float(v)) for v in face[:4]):
                        continue
                    x, y = max(0, int(face[0])), max(0, int(face[1]))
                    right = min(frame.shape[1], int(face[0] + face[2]))
                    bottom = min(frame.shape[0], int(face[1] + face[3]))
                    if right - x >= 25 and bottom - y >= 25:
                        faces.append((x, y, right - x, bottom - y))
            best, target, fresh = 0.0, center, {}
            for x, y, w, h in faces:
                location = (x + w / 2) / gray.shape[1]
                key = round(location * 8)
                mouth = cv2.resize(gray[y + h * 2 // 3 : y + h, x : x + w], (32, 16))
                upper = cv2.resize(gray[y : y + h // 2, x : x + w], (32, 16))
                old = previous.get(key)
                motion = (
                    max(
                        0.0,
                        float(cv2.absdiff(mouth, old[0]).mean())
                        - float(cv2.absdiff(upper, old[1]).mean()),
                    )
                    if old is not None
                    else 0.0
                )
                fresh[key] = (mouth, upper)
                score = min(motion, 20) + w / 80 + (2 if abs(location - center) < 0.15 else 0)
                if score > best:
                    best, target = score, location
            previous = fresh
            key = round(target * 5)
            votes = votes + 1 if key == pending else 1
            pending = key
            if votes >= 3 or len(faces) == 1:
                center = center * 0.65 + target * 0.35
            if step % max(4, math.ceil(duration * 2 / 40)) == 0:
                points.append((t, center))
    finally:
        cap.release()
    return points or [(0.0, fallback)]


def ass_time(seconds):
    centiseconds = max(0, round(seconds * 100))
    return f"{centiseconds // 360000}:{centiseconds // 6000 % 60:02}:{centiseconds // 100 % 60:02}.{centiseconds % 100:02}"


def plain(text):
    return re.sub(r"[\\{}\x00-\x1f]", " ", str(text)).strip()


def captions_ass(transcript, clip, intervals, width, height):
    font = round(width * 0.065)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,DejaVu Sans,{font},&H00FFFFFF,&H0000D7FF,&H00161616,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,45,45,{int(height * .18)},1
Style: Brand,DejaVu Sans,{font // 2},&H00FFFFFF,&H00FFFFFF,&H00161616,&H80000000,0,0,0,0,100,100,0,0,1,2,0,8,40,40,60,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events, elapsed = [], 0.0
    if clip.get("captions"):
        for a, b in intervals:
            if transcript.get("engine") == "reviewed-srt":
                for segment in transcript["segments"]:
                    left = max(a, segment["start"] - clip["start"])
                    right = min(b, segment["end"] - clip["start"])
                    if right > left:
                        text = r"\N".join(plain(line) for line in segment["text"].splitlines())
                        events.append(
                            f"Dialogue: 0,{ass_time(elapsed + left - a)},"
                            f"{ass_time(elapsed + right - a)},Default,,0,0,0,,{text}"
                        )
                elapsed += b - a
                continue
            words = []
            for segment in transcript["segments"]:
                source_words = segment.get("words") or [
                    dict(start=segment["start"], end=segment["end"], text=segment["text"])
                ]
                for word in source_words:
                    left = max(a, word["start"] - clip["start"])
                    right = min(b, word["end"] - clip["start"])
                    if right > left:
                        words.append((elapsed + left - a, elapsed + right - a, plain(word["text"])))
            for i in range(0, len(words), 5):
                group = words[i : i + 5]
                text, previous = "", group[0][0]
                for start, end, word in group:
                    if start > previous + 0.02:
                        text += "{\\k%d} " % round((start - previous) * 100)
                    text += "{\\kf%d}%s " % (max(1, round((end - start) * 100)), word)
                    previous = end
                events.append(
                    f"Dialogue: 0,{ass_time(group[0][0])},{ass_time(group[-1][1])},Default,,0,0,0,,{{\\fad(70,70)}}{text}"
                )
            elapsed += b - a
    total = sum(b - a for a, b in intervals)
    if clip.get("brand"):
        events.append(
            f'Dialogue: 1,0:00:00.00,{ass_time(total)},Brand,,0,0,0,,{plain(clip["brand"])}'
        )
    return header + "\n".join(events) + "\n"


def crop_expression(points):
    expression = str(round(points[-1][1], 4))
    for index in range(len(points) - 2, -1, -1):
        t = points[index + 1][0]
        expression = f"if(lt(t\\,{t})\\,{points[index][1]:.4f}\\,{expression})"
    # Center the tracked face, clamping both image edges.
    return f"max(0\\,min(iw-ow\\,iw*({expression})-ow/2))"


def render(source, transcript, clip, output, budget, preview=False):
    from .timing import dimensions

    info = probe(source)
    width, height = dimensions(info, clip, preview)
    if clip.get("mode") == "lossless" and not preview:
        return lossless(source, clip, output, info)
    intervals = speech_intervals(
        source, clip["start"], clip["end"], clip["silence"] and info["audio"]
    )
    # Do not remove any interval that overlaps recognized speech, even if quiet.
    if len(intervals) > 1 and transcript:
        for left, right in zip(intervals, intervals[1:]):
            if any(
                s["end"] > clip["start"] + left[1] and s["start"] < clip["start"] + right[0]
                for s in transcript.get("segments", [])
            ):
                intervals = [(0.0, clip["end"] - clip["start"])]
                break
    points = (
        track_faces(source, clip["start"], clip["end"] - clip["start"], clip["crop"])
        if clip["tracking"] and clip.get("aspect", "9:16") != "source"
        else [(0.0, clip["crop"])]
    )
    output = Path(output)
    caption_file = output.with_suffix(".ass")
    caption_file.write_text(
        captions_ass(transcript or {"segments": []}, clip, intervals, width, height),
        encoding="utf8",
    )
    base = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}:{crop_expression(points)}:(ih-oh)/2,setsar=1"
    chains = [f"[0:v]{base}[framed]"]
    audio_input = "0:a" if info["audio"] else "1:a"
    if (
        len(intervals) == 1
        and intervals[0][0] == 0
        and abs(intervals[0][1] - (clip["end"] - clip["start"])) < 0.01
    ):
        chains += ["[framed]null[cutv]", f"[{audio_input}]anull[cuta]"]
    else:
        count = len(intervals)
        chains += [
            "[framed]split=" + str(count) + "".join(f"[sv{i}]" for i in range(count)),
            f"[{audio_input}]asplit=" + str(count) + "".join(f"[sa{i}]" for i in range(count)),
        ]
        for i, (start, end) in enumerate(intervals):
            chains += [
                f"[sv{i}]trim=start={start}:end={end},setpts=PTS-STARTPTS[v{i}]",
                f"[sa{i}]atrim=start={start}:end={end},asetpts=PTS-STARTPTS[a{i}]",
            ]
        chains += [
            "".join(f"[v{i}][a{i}]" for i in range(count)) + f"concat=n={count}:v=1:a=1[cutv][cuta]"
        ]
    # Filename is a generated hex digest; cwd avoids FFmpeg filter path escaping.
    chains += [f"[cutv]subtitles={caption_file.name},format=yuv420p[outv]"]
    run(
        [
            FFMPEG,
            "-y",
            "-hide_banner",
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            PROTOCOLS,
            "-format_whitelist",
            FORMATS,
            "-threads",
            str(budget["threads"]),
            "-ss",
            str(clip["start"]),
            "-t",
            str(clip["end"] - clip["start"]),
            "-i",
            str(source),
            *(
                []
                if info["audio"]
                else [
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=r=48000:cl=stereo",
                    "-t",
                    str(clip["end"] - clip["start"]),
                ]
            ),
            "-filter_complex_threads",
            str(budget["threads"]),
            "-filter_complex",
            ";".join(chains),
            "-map",
            "[outv]",
            "-map",
            "[cuta]",
            "-c:v",
            "libx264",
            "-preset",
            budget["preset"],
            "-crf",
            "18" if clip.get("quality") == "original" else "23",
            "-threads",
            str(budget["threads"]),
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-fps_mode",
            "vfr",
            "-movflags",
            "+faststart",
            str(output),
        ],
        timeout=1800,
        cwd=output.parent,
    )
    return dict(
        duration=round(sum(b - a for a, b in intervals), 3),
        width=width,
        height=height,
        mode="precise",
        quality=clip.get("quality", "compressed"),
        tracking=(
            "face and mouth motion"
            if clip["tracking"] and clip.get("aspect", "9:16") != "source"
            else "manual crop"
        ),
    )


def lossless(source, clip, output, info):
    """Packet copy only when both boundaries are video keyframes (or EOF).

    Audio packet boundaries can differ by one packet. No crop/effects are permitted.
    Unsupported edits fail explicitly rather than silently moving the requested cut.
    """
    if clip.get("aspect") != "source" or any(
        clip.get(k) for k in ("captions", "silence", "tracking", "brand")
    ):
        raise ValueError(
            "Lossless requires source aspect and all effects disabled; choose precise mode for edits."
        )
    if info["codec"] != "h264" or info.get("audio_codec") not in (None, "aac"):
        raise ValueError(
            "Lossless MP4 supports H.264/AAC sources. Choose precise encoding for this source."
        )
    if info.get("has_b_frames") and (
        clip["start"] != 0 or abs(clip["end"] - info["duration"]) > 0.001
    ):
        raise ValueError("This source has reordered B-frames. Use precise mode for a partial clip.")
    for t in (clip["start"], clip["end"]):
        if abs(t - info["duration"]) < 0.05:
            continue
        frames = json.loads(
            run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-skip_frame",
                    "nokey",
                    "-read_intervals",
                    f"{max(0,t-2)}%+4",
                    "-show_frames",
                    "-show_entries",
                    "frame=best_effort_timestamp_time",
                    "-of",
                    "json",
                    str(source),
                ],
                timeout=30,
            ).stdout
        )["frames"]
        if not any(abs(float(f["best_effort_timestamp_time"]) - t) < 0.0011 for f in frames):
            raise ValueError(
                "Lossless boundaries must be keyframes. Choose precise encoding for frame-accurate arbitrary cuts."
            )
    run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-nostdin",
            "-ss",
            str(clip["start"]),
            "-i",
            str(source),
            "-t",
            str(clip["end"] - clip["start"]),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-c",
            "copy",
            "-avoid_negative_ts",
            "make_zero",
            "-movflags",
            "+faststart",
            str(output),
        ]
    )
    return dict(
        duration=clip["end"] - clip["start"],
        width=info["width"],
        height=info["height"],
        mode="lossless",
        note="Source packets preserved; audio is packet-accurate, not sample-accurate.",
    )
