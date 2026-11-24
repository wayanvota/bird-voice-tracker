"""Local BirdNET species inference and experimental acoustic matching.
Species embeddings are not validated individual voiceprints.
"""
import hashlib
import json
import threading
from pathlib import Path
import numpy as np
import soundfile as sf
from scipy.signal import stft
from scipy.special import expit

VERSION = 'birdnet24-fp32+spectrum-v1'
SR = 48000
WINDOW = 3
MODEL_LOCK = threading.Lock()
_model = None


def unit(x):
    x = np.asarray(x, dtype=np.float32)
    return x / max(float(np.linalg.norm(x)), 1e-9)


def load_model():
    global _model
    if _model is None:
        import birdnet
        from birdnet.acoustic.models.v2_4.tf import AcousticTFBackendFP32V2_4
        model = birdnet.load('acoustic', '2.4', 'tf', library='litert')
        backend = AcousticTFBackendFP32V2_4(model.model_path, 'CPU', False, inference_library='litert')
        backend.load()
        labels = list(model.species_list)
        digest = hashlib.sha256(Path(model.model_path).read_bytes()).hexdigest()
        _model = backend, labels, digest
    return _model


def fine_features(audio):
    # Normalized spectral shape plus modulation, deliberately separate from species features.
    f, _, z = stft(audio, SR, nperseg=1024, noverlap=768)
    power = np.abs(z) ** 2
    keep = (f >= 700) & (f <= 12000)
    p = power[keep]
    spectrum = np.log1p(p.mean(axis=1) / max(float(p.mean()), 1e-12))
    bins = np.array_split(spectrum, 64)
    spec = np.array([v.mean() for v in bins])
    spec -= spec.mean()
    env = np.sqrt(p.sum(axis=0))
    mod = np.abs(np.fft.rfft(env - env.mean(), n=256))[1:33]
    return np.concatenate([unit(spec) * .85, unit(mod) * .15]).tolist()


def infer_window(audio, manual=False):
    if len(audio) < SR * .35:
        return None
    rms = float(np.sqrt(np.mean(audio ** 2)))
    if rms < 0.00008 or float(np.std(audio)) < 1e-6:
        return None
    clipped = float(np.mean(np.abs(audio) >= .995))
    a = np.pad(audio[:SR * WINDOW], (0, max(0, SR * WINDOW - len(audio))))
    a = (a - a.mean()) / max(float(np.max(np.abs(a))), 1e-6)
    with MODEL_LOCK:
        backend, labels, digest = load_model()
        batch = np.ascontiguousarray(a[None, :], dtype=np.float32)
        scores = expit(backend.predict(batch)[0])
        emb = backend.encode(batch)[0]
    top = np.argsort(scores)[-5:][::-1]
    alternatives = [{'species': labels[i].split('_', 1)[-1], 'label': labels[i], 'score': round(float(scores[i]), 4)} for i in top]
    best = alternatives[0]
    nonbird = best['species'].lower() in {'human', 'human vocal', 'human non-vocal', 'noise', 'engine', 'environmental'}
    # Weak model evidence does not manufacture an unknown bird from every sound.
    if not manual and (best['score'] < .15 or nonbird):
        return None
    overlap = alternatives[1]['score'] >= .35
    species = best['species'] if best['score'] >= .45 and not nonbird else 'Unknown species'
    flags = []
    if clipped > .02:
        flags.append('Clipping; identity comparison withheld')
    if overlap:
        flags.append('Multiple strong species predictions; possible overlap')
    if species == 'Unknown species':
        flags.append('Species uncertain')
    return dict(species=species, score=best['score'], alternatives=alternatives,
                embedding=unit(emb).tolist(), fine=fine_features(audio), flags=flags,
                eligible=clipped <= .02 and not overlap, version=VERSION, model_hash=digest)


def analyze(path, progress=lambda n: None, canceled=lambda: False, start=None, end=None):
    items = []
    with sf.SoundFile(path) as f:
        duration = len(f) / f.samplerate
        lo, hi = (0., duration) if start is None else (start, min(end, duration))
        for offset in np.arange(lo, hi, WINDOW):
            if canceled():
                raise InterruptedError('Analysis canceled')
            stop = min(float(offset) + WINDOW, hi)
            f.seek(round(float(offset) * SR))
            audio = f.read(round((stop - offset) * SR), dtype='float32')
            result = infer_window(audio, manual=start is not None)
            if result:
                items.append(dict(start=float(offset), end=stop, **result))
            progress(min(99, round(100 * (stop - lo) / max(hi - lo, .01))))
    return items


def similarity(a, b):
    if a['version'] != b['version']:
        return -1.
    emb = float(np.dot(unit(a['embedding']), unit(b['embedding'])))
    fine = float(np.dot(unit(a['fine']), unit(b['fine'])))
    return .65 * emb + .35 * fine


def choose(event, gallery, threshold=.91, margin=.04):
    ranked = []
    for bird, exemplars in gallery.items():
        scores = sorted((similarity(event, e) for e in exemplars if e['species'] == event['species']), reverse=True)
        if scores:
            # Several exemplars can support a match; no averaging of unrelated call types.
            ranked.append((bird, scores[0]))
    ranked.sort(key=lambda x: x[1], reverse=True)
    candidates = [{'bird_id': p, 'similarity': round(s, 4)} for p, s in ranked[:3]]
    if not event['eligible']:
        return None, 'uncertain', candidates
    if ranked and ranked[0][1] >= threshold:
        if len(ranked) > 1 and ranked[0][1] - ranked[1][1] < margin:
            return None, 'uncertain', candidates
        return ranked[0][0], 'possible_repeat', candidates
    if ranked and ranked[0][1] > threshold - .08:
        return None, 'uncertain', candidates
    return None, 'new_candidate', candidates
