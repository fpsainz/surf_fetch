"""Quadros de um vídeo, um a cada STEP segundos: frames.py VIDEO PASTA_SAIDA STEP"""
import sys
from pathlib import Path

import av

if len(sys.argv) != 4:
    sys.exit("uso: frames.py VIDEO PASTA_SAIDA STEP_SEGUNDOS")
src, out, step = sys.argv[1], Path(sys.argv[2]), float(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
nxt, n = 0.0, 0
with av.open(src) as c:  # fecha o arquivo mesmo se a decodificação falhar
    for f in c.decode(video=0):
        if f.pts is None or f.time_base is None:  # quadro sem marca de tempo: pula
            continue
        t = float(f.pts * f.time_base)
        if t >= nxt:
            f.to_image().resize((360, 640)).save(out / f"t{int(t):03d}.jpg", quality=80)
            n += 1
            nxt += step
print(out, n)
