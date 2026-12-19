#!/usr/bin/env python3
"""Reproducible synthetic FFmpeg baseline vs one-pass pipeline; no external traffic."""
import argparse
import json
import statistics
import subprocess
import tempfile
import time
from pathlib import Path


def command(args):
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-y', *args], check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', default='docs/benchmark.json')
    parser.add_argument('--runs', type=int, default=3)
    parser.add_argument('--seconds', type=int, default=20)
    args = parser.parse_args()
    from studio.resources import profile
    budget = profile()
    with tempfile.TemporaryDirectory(prefix='fv-bench-') as temp:
        path = Path(temp)
        source = path / 'source.mp4'
        command(['-f','lavfi','-i',f'testsrc2=size=1280x720:rate=30:duration={args.seconds}',
                 '-f','lavfi','-i',f'sine=frequency=440:duration={args.seconds}',
                 '-c:v','libx264','-preset','ultrafast','-threads','2','-c:a','aac',str(source)])
        caption = path / 'captions.srt'
        caption.write_text(f'1\n00:00:00,000 --> 00:00:{args.seconds:02d},000\nFastVideos benchmark caption\n')
        results = {}
        for resolution in (720, 1080):
            vf = f'scale={resolution}:{resolution*16//9}:force_original_aspect_ratio=increase,crop={resolution}:{resolution*16//9}'
            measurements = {mode: [] for mode in ('baseline_two_pass', 'optimized_one_pass')}
            threads = str(budget['threads'])
            def encode(source, filters, target):
                command(['-threads', threads, '-i', str(source), '-vf', filters,
                         '-filter_threads', threads, '-c:v', 'libx264', '-preset', 'veryfast',
                         '-crf', '20', '-threads', threads, '-c:a', 'copy', str(target)])
            for iteration in range(args.runs):
                modes = list(measurements)
                if iteration % 2:
                    modes.reverse()
                for mode in modes:
                    start = time.monotonic()
                    if mode == 'baseline_two_pass':
                        intermediate = path / 'framed.mp4'
                        encode(source, vf, intermediate)
                        encode(intermediate, f'subtitles={caption}', path / 'before.mp4')
                    else:
                        encode(source, vf + f',subtitles={caption}', path / 'after.mp4')
                    measurements[mode].append(round(time.monotonic() - start, 3))
            for mode, times in measurements.items():
                results[f'{resolution}_{mode}'] = {'seconds': times, 'median': statistics.median(times)}
        report=dict(resources=budget, source_seconds=args.seconds, runs=args.runs, results=results,
                    equal_thread_budgets=True, alternating_order=True,
                    scope='Synthetic reference two-pass versus existing one-pass pipeline, equal CPU thread budgets and same CRF/preset; baseline has two lossy passes. This is not a previous-versus-new-release measurement. Not a VPS, network download, speech recognition, tracking or visual-quality benchmark.')
        Path(args.output).write_text(json.dumps(report,indent=2)+'\n')
        print(json.dumps(report,indent=2))

if __name__ == '__main__':
    main()
