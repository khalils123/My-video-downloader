#!/usr/bin/env python3
"""Best-effort watermark cleanup for videos you own or may edit."""
import argparse
import os
import subprocess
import tempfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import cv2
import numpy as np

from studio.media import FORMATS, probe, run

INPUT_OPTIONS = ['-protocol_whitelist', 'file,pipe', '-format_whitelist', FORMATS, '-enable_drefs', '0']

EXTS = {'.mp4', '.mov', '.mkv', '.avi', '.webm', '.m4v'}

def detect_box(cap):
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)); h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if w < 8 or h < 8: raise ValueError('Invalid video dimensions')
    bw, bh = min(w - 8, max(24, min(w // 4, 240))), min(h - 8, max(18, min(h // 6, 110)))
    if bw < 3 or bh < 3:
        raise ValueError('Video is too small to detect a watermark')
    candidates = [(4, 4), (w-bw-4, 4), (4, h-bh-4), (w-bw-4, h-bh-4)]
    samples = [[] for _ in candidates]
    for i in range(8):
        if n > 0:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int((n - 1) * i / 7))
        ok, frame = cap.read()
        if ok:
            for (x, y), corner in zip(candidates, samples):
                corner.append(cv2.cvtColor(frame[y:y+bh, x:x+bw], cv2.COLOR_BGR2GRAY))
    if not samples[0]:
        raise ValueError('Cannot decode video')
    # Only the corner regions contribute to the confidence score.
    ranked = []
    for (x, y), corner in zip(candidates, samples):
        stack = np.stack(corner).astype(np.float32)
        stable = np.std(stack, axis=0) < 12
        edges = cv2.Canny(np.median(stack, axis=0).astype(np.uint8), 70, 160) > 0
        ranked.append((float((stable & edges).mean()), (x, y, bw, bh)))
    confidence, box = max(ranked)
    if confidence < 0.012: raise ValueError('No reliable watermark region found; use --box X Y W H')
    print(f'Candidate region {box}, heuristic score={confidence:.3f} (verify output)')
    return box

def track_boxes(cap, initial, step=10):
    x,y,w,h = initial
    cap.set(cv2.CAP_PROP_POS_FRAMES,0)
    ok, prev = cap.read()
    if not ok: raise ValueError('Cannot read first frame')
    gray = cv2.cvtColor(prev,cv2.COLOR_BGR2GRAY)
    template = gray[y:y+h,x:x+w].copy()
    if template.size == 0: raise ValueError('Region is outside video')
    boxes=[(0,initial)]
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    for idx in range(step, max(step+1,total), step):
        for _ in range(step):
            if not cap.grab():
                return boxes
        ok, frame = cap.retrieve()
        if not ok:
            break
        g=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
        radius=max(w,h)//2
        sx=max(0,x-radius); sy=max(0,y-radius)
        ex=min(g.shape[1],x+w+radius); ey=min(g.shape[0],y+h+radius)
        search=g[sy:ey,sx:ex]
        if search.shape[0]<h or search.shape[1]<w: continue
        result=cv2.matchTemplate(search,template,cv2.TM_CCOEFF_NORMED)
        _,confidence,_,loc=cv2.minMaxLoc(result)
        if confidence >= 0.72:
            x,y=sx+loc[0],sy+loc[1]
            boxes.append((idx,(x,y,w,h)))
    return boxes

def clean_video(src, outdir, box, auto, moving, crf):
    probe(src)
    cap = cv2.VideoCapture(str(src), cv2.CAP_FFMPEG)
    try:
        if not cap.isOpened():
            raise ValueError(f'Cannot open {src}')
        return _clean_video(cap, src, outdir, box, auto, moving, crf)
    finally:
        cap.release()


def _clean_video(cap, src, outdir, box, auto, moving, crf):
    threads = str(max(1, min(4, int(os.getenv('FFMPEG_THREADS', '2')))))
    fps=cap.get(cv2.CAP_PROP_FPS) or 25
    width=int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)); height=int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    selected=detect_box(cap) if auto else box
    x,y,w,h=selected
    if x<0 or y<0 or w<=0 or h<=0 or x+w>width or y+h>height: raise ValueError('Invalid --box dimensions')
    outdir.mkdir(parents=True,exist_ok=True)
    dst=outdir/(src.stem+'_clean.mp4')
    if dst.exists(): raise FileExistsError(f'Output already exists: {dst}')
    if moving:
        # Approximate moving overlay positions using template matching, then inpaint each frame.
        positions=track_boxes(cap,selected)
        cap.set(cv2.CAP_PROP_POS_FRAMES,0)
        cmd=['ffmpeg','-hide_banner','-loglevel','error','-y','-f','rawvideo','-pix_fmt','bgr24',
             '-s',f'{width}x{height}','-r',str(fps),'-i','pipe:0',*INPUT_OPTIONS,'-threads',threads,'-i',str(src),
             '-map','0:v:0','-map','1:a?','-c:v','libx264','-preset','fast','-crf',str(crf),'-threads',threads,
             '-c:a','aac','-b:a','160k','-map_metadata','-1','-map_chapters','-1',
             '-metadata','title=','-metadata','comment=','-movflags','+faststart',str(dst)]
        with tempfile.TemporaryFile() as diagnostics:
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=diagnostics)
            index = 0
            next_position = 0
            mask = np.zeros((height, width), dtype=np.uint8)
            try:
                with p.stdin:
                    while True:
                        ok, frame = cap.read()
                        if not ok:
                            break
                        if next_position < len(positions) and positions[next_position][0] == index:
                            bx, by, bw, bh = positions[next_position][1]
                            mask.fill(0)
                            mask[by:by+bh, bx:bx+bw] = 255
                            next_position += 1
                        cleaned = cv2.inpaint(frame, mask, 3, cv2.INPAINT_TELEA)
                        p.stdin.write(cleaned.tobytes())
                        index += 1
                if p.wait(timeout=60) != 0:
                    diagnostics.seek(max(0, diagnostics.tell() - 1000))
                    raise RuntimeError(diagnostics.read(1000).decode(errors='replace'))
            except BaseException:
                p.kill()
                p.wait()
                dst.unlink(missing_ok=True)
                raise
    else:
        filt=f'delogo=x={x}:y={y}:w={w}:h={h}'
        cmd=['ffmpeg','-hide_banner','-loglevel','error','-nostdin','-y',*INPUT_OPTIONS,'-threads',threads,'-i',str(src),'-vf',filt,
             '-map','0:v:0','-map','0:a?','-c:v','libx264','-preset','fast','-crf',str(crf),'-threads',threads,
             '-c:a','aac','-b:a','160k','-map_metadata','-1','-map_chapters','-1',
             '-metadata','title=','-metadata','comment=','-movflags','+faststart',str(dst)]
        try: run(cmd, timeout=600)
        except Exception: dst.unlink(missing_ok=True); raise
    return str(dst)

def main():
    p=argparse.ArgumentParser(description='Best-effort watermark cleanup and metadata stripping')
    p.add_argument('input',help='Video file or directory')
    p.add_argument('-o','--output',help='Output directory')
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--auto',action='store_true',help='Guess watermark region near corners')
    mode.add_argument('--box',type=int,nargs=4,metavar=('X','Y','W','H'),help='Exact watermark region')
    p.add_argument('--moving',action='store_true',help='Track approximate moving region and inpaint')
    p.add_argument('--workers',type=int,default=1)
    p.add_argument('--crf',type=int,default=20)
    a=p.parse_args()
    source=Path(a.input).expanduser().resolve()
    if not source.exists(): p.error('Input does not exist')
    files=[source] if source.is_file() else sorted(f for f in source.rglob('*') if f.is_file() and f.suffix.lower() in EXTS)
    if not files: p.error('No supported videos found')
    outdir=Path(a.output).expanduser().resolve() if a.output else (source.parent if source.is_file() else source/'cleaned')
    cv2.setNumThreads(1)
    failed = False
    with ThreadPoolExecutor(max_workers=max(1, a.workers)) as pool:
        futures={pool.submit(clean_video,f,outdir,tuple(a.box) if a.box else None,a.auto,a.moving,a.crf):f for f in files}
        for future in as_completed(futures):
            try: print('Saved:',future.result())
            except Exception as exc:
                failed = True
                print('Failed:', futures[future], str(exc))
    return int(failed)

if __name__ == '__main__':
    raise SystemExit(main())
