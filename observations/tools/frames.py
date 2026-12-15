import sys, av
from pathlib import Path
src, out, step = sys.argv[1], Path(sys.argv[2]), float(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
c = av.open(src); nxt = 0.0; n = 0
for f in c.decode(video=0):
    t = float(f.pts * f.time_base)
    if t >= nxt:
        f.to_image().resize((360, 640)).save(out / f"t{int(t):03d}.jpg", quality=80); n += 1; nxt += step
print(out, n)
