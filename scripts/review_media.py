"""Actual media regression and a816b3d tracking benchmark, using generated media only."""

import importlib.util
import json
import statistics
import subprocess
import tempfile
import time
from pathlib import Path
import cv2
import numpy as np
from studio.media import run, probe, render, track_faces
from studio.timing import dimensions

report = {"fixture": "generated testsrc2 640x360 30fps H264/AAC; no real speakers", "checks": []}
with tempfile.TemporaryDirectory() as temp:
    folder = Path(temp)
    source = folder / "source.mp4"
    run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=30:duration=16",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=16",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-threads",
            "2",
            "-g",
            "30",
            "-keyint_min",
            "30",
            "-sc_threshold",
            "0",
            "-bf",
            "0",
            "-c:a",
            "aac",
            str(source),
        ]
    )
    info = probe(source)
    transcript = {"segments": []}
    budget = {"threads": 2, "preset": "veryfast"}
    clip = dict(
        start=1,
        end=3,
        resolution=720,
        captions=False,
        silence=False,
        tracking=False,
        crop=0.5,
        brand="",
        quality="compressed",
        mode="precise",
    )
    for aspect in ["9:16", "16:9", "1:1", "4:5", "source"]:
        output = folder / ("out-" + aspect.replace(":", "x") + ".mp4")
        render(source, transcript, dict(clip, aspect=aspect), output, budget)
        out = probe(output)
        assert (out["width"], out["height"]) == dimensions(info, dict(clip, aspect=aspect))
        assert abs(out["duration"] - 2) < 0.08
        report["checks"].append("precise " + aspect)
    # Fractional frame cut: exact frame count and nearest visual match to source frame 31.
    output = folder / "frame.mp4"
    render(
        source,
        transcript,
        dict(clip, start=31 / 30, end=61 / 30, aspect="source", quality="original"),
        output,
        budget,
    )
    cap = cv2.VideoCapture(str(output))
    ok, first = cap.read()
    assert ok
    assert int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == 30
    cap.release()
    cap = cv2.VideoCapture(str(source))
    distances = {}
    for frame in (30, 31, 32):
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame)
        ok, image = cap.read()
        assert ok
        distances[frame] = float(np.abs(image.astype(float) - first.astype(float)).mean())
    cap.release()
    assert min(distances, key=distances.get) == 31, distances
    report["checks"].append("fractional cut: 30 frames, first frame matches source frame 31")
    # Lossless keyframe cut: encoded video payload hashes unchanged.
    out = folder / "lossless.mp4"
    copy = dict(clip, aspect="source", quality="original", mode="lossless")
    render(source, transcript, copy, out, budget)

    def hashes(path):
        result = run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_packets",
                "-show_entries",
                "packet=pts_time,data_hash",
                "-show_data_hash",
                "sha256",
                "-of",
                "json",
                str(path),
            ]
        )
        return json.loads(result.stdout)["packets"]

    src = [p["data_hash"] for p in hashes(source) if 1 <= float(p["pts_time"]) < 3]
    dst = [p["data_hash"] for p in hashes(out)]
    assert dst == src, (len(dst), len(src))
    report["checks"].append("lossless: source video packet SHA256 hashes preserved")
    try:
        render(source, transcript, dict(copy, start=1.1), folder / "bad.mp4", budget)
    except ValueError:
        report["checks"].append("non-keyframe lossless rejected")
    else:
        raise AssertionError("invalid lossless accepted")
    # Silent videos and corrupt media.
    silent = folder / "silent.mp4"
    run(["ffmpeg", "-y", "-v", "error", "-i", str(source), "-an", "-c:v", "copy", str(silent)])
    render(silent, transcript, dict(clip, aspect="1:1"), folder / "silent-out.mp4", budget)
    assert probe(folder / "silent-out.mp4")["width"] == 720
    report["checks"].append("video without audio rendered")
    corrupt = folder / "corrupt"
    corrupt.write_bytes(b"invalid media")
    try:
        probe(corrupt)
    except ValueError:
        report["checks"].append("corrupted input rejected")
    else:
        raise AssertionError("corrupted media accepted")
    old = folder / "old_media.py"
    old.write_bytes(subprocess.check_output(["git", "show", "a816b3d:studio/media.py"]))
    spec = importlib.util.spec_from_file_location("old_media", old)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    measurements = {}
    for name, fn in [("baseline_seek", module.track_faces), ("sequential", track_faces)]:
        times = []
        for _ in range(3):
            start = time.monotonic()
            fn(source, 0, 16)
            times.append(time.monotonic() - start)
        measurements[name] = {"seconds": times, "median": statistics.median(times)}
    report["tracking_benchmark"] = measurements
    measurements = {}
    for mode in ["precise", "lossless"]:
        times = []
        for i in range(3):
            start = time.monotonic()
            render(source, transcript, dict(copy, mode=mode), folder / f"{mode}-{i}.mp4", budget)
            times.append(time.monotonic() - start)
        measurements[mode] = {"seconds": times, "median": statistics.median(times)}
    report["copy_benchmark"] = measurements
Path("docs/review-media.json").write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps(report, indent=2))
