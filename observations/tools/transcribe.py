import sys
import av, numpy as np
from faster_whisper import WhisperModel
def load(p):
    c = av.open(p); r = av.AudioResampler(format="flt", layout="mono", rate=16000); out = []
    for fr in c.decode(audio=0):
        for o in r.resample(fr): out.append(o.to_ndarray().reshape(-1))
    for o in r.resample(None): out.append(o.to_ndarray().reshape(-1))
    return np.concatenate(out).astype(np.float32)
m = WhisperModel("small", device="cpu", compute_type="int8")
for p in sys.argv[1:]:
    segs, info = m.transcribe(load(p), language="pt", beam_size=5, vad_filter=True)
    print("==", p.split("/")[-1])
    for s in segs:
        print("[%05.1f-%05.1f] %s" % (s.start, s.end, s.text.strip()))
