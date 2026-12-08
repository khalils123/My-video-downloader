"""Local speech recognition and transparent, deterministic highlight ranking."""
import collections
import re
import tempfile
from pathlib import Path
from functools import lru_cache


@lru_cache(maxsize=1)
def _model(name, device, compute_type, threads):
    from faster_whisper import WhisperModel
    return WhisperModel(name, device=device, compute_type=compute_type, cpu_threads=threads,
                        num_workers=1)


def transcribe(source, budget):
    args = (budget['model'], budget['device'], budget['compute_type'], budget['threads'])
    try:
        model = _model(*args)
    except RuntimeError:
        if budget['device'] != 'cuda':
            raise
        model = _model(budget['model'], 'cpu', 'int8', budget['threads'])
    # Decode explicitly to 16kHz mono. This bounds channels/sample rate, restricts
    # container protocols, and avoids incompatible PyAV decoder APIs.
    import numpy as np
    from .media import run, PROTOCOLS, FORMATS
    with tempfile.TemporaryDirectory(prefix='audio-', dir=Path(source).parent) as temp:
        audio_path = Path(temp) / 'audio.f32'
        run(['ffmpeg', '-y', '-v', 'error', '-nostdin', '-protocol_whitelist', PROTOCOLS,
             '-format_whitelist', FORMATS, '-threads', str(budget['threads']), '-i', str(source),
             '-vn', '-ac', '1', '-ar', '16000', '-f', 'f32le', str(audio_path)], timeout=1800)
        audio = np.memmap(audio_path, dtype='float32', mode='r')
        segments, info = model.transcribe(audio, beam_size=1, vad_filter=True,
                                         word_timestamps=True, condition_on_previous_text=False)
        result = []
        for s in segments:
            result.append(dict(start=s.start, end=s.end, text=s.text.strip(),
                               words=[dict(start=w.start, end=w.end, text=w.word.strip()) for w in (s.words or [])]))
        del audio
    return dict(language=info.language, segments=result, engine='faster-whisper', model=budget['model'], settings_version=1)


STOP = set('the a an and or to of in for is it that this with i you we they as be are was on at but so have my your our from not can will just its'.split())


def metadata(text):
    words = re.findall(r"[\w’']+", text, re.UNICODE)
    ranked = collections.Counter(w.lower() for w in words if len(w) > 3 and w.lower() not in STOP)
    return dict(title=' '.join(words[:12])[:100] or 'Podcast highlight',
                description=text[:400], hashtags=['#' + w for w, _ in ranked.most_common(5)],
                metadata_method='extractive (from transcript)')


def highlights(transcript, duration, count=6):
    segments = transcript['segments']
    candidates = []
    corpus = collections.Counter(w.lower() for s in segments for w in re.findall(r'\w+', s['text']) if w.lower() not in STOP)
    for i, segment in enumerate(segments):
        start = max(0, segment['start'] - .15)
        texts = []
        end = start
        for s in segments[i:]:
            if s['end'] - start > 90:
                break
            texts.append(s['text'])
            end = min(duration, s['end'] + .2)
            if end - start >= 40:
                break
        if end - start < 15 or end - start > 90:
            continue
        text = ' '.join(texts)
        words = re.findall(r'\w+', text.lower())
        density = len(words) / max(1, end - start)
        hooks = sum(text.lower().count(x) for x in ('why', 'how', 'secret', 'mistake', 'learn', 'because', '?', '!'))
        topical = sum(min(corpus[w], 5) for w in set(words) if w not in STOP) / max(1, len(words))
        score = density + hooks * .7 + topical
        candidates.append(dict(start=round(start, 2), end=round(end, 2), score=round(score, 2), **metadata(text)))
    selected = []
    for c in sorted(candidates, key=lambda x: x['score'], reverse=True):
        if any(min(c['end'], p['end']) - max(c['start'], p['start']) > 0 for p in selected):
            continue
        selected.append(dict(c, id=str(len(selected) + 1), resolution=720, captions=True,
                             silence=True, tracking=True, crop=0.5, brand='', revision=1))
        if len(selected) >= count:
            break
    return sorted(selected, key=lambda x: x['start'])
