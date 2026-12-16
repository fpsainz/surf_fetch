"""Transcreve a fala dos vídeos (whisper "small", pt): transcribe.py VIDEO [VIDEO ...]"""
import sys

import av
import numpy as np
from faster_whisper import WhisperModel


def load(p):
    """Áudio mono 16 kHz em float32, ou None se o vídeo não tiver áudio."""
    out = []
    with av.open(p) as c:
        if not c.streams.audio:
            return None
        r = av.AudioResampler(format="flt", layout="mono", rate=16000)
        for fr in c.decode(audio=0):
            for o in r.resample(fr):
                out.append(o.to_ndarray().reshape(-1))
        for o in r.resample(None):
            out.append(o.to_ndarray().reshape(-1))
    return np.concatenate(out).astype(np.float32) if out else None


if len(sys.argv) < 2:
    sys.exit("uso: transcribe.py VIDEO [VIDEO ...]")
m = WhisperModel("small", device="cpu", compute_type="int8")
for p in sys.argv[1:]:
    print("==", p.split("/")[-1])
    audio = load(p)
    if audio is None:
        print("   (sem áudio)")
        continue
    segs, info = m.transcribe(audio, language="pt", beam_size=5, vad_filter=True)
    for s in segs:
        print("[%05.1f-%05.1f] %s" % (s.start, s.end, s.text.strip()))
