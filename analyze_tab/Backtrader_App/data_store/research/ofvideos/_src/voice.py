import sys, json, numpy as np, soundfile as sf
sys.path.insert(0, '/home/claude/ofc')
from narration import N
from kokoro_onnx import Kokoro
k = Kokoro("/home/claude/tts/kokoro-v1.0.onnx", "/home/claude/tts/voices-v1.0.bin")
SR = 24000; out = {}
for key, (intro, scenes, outro) in N.items():
    segs = [intro] + scenes + [outro]
    auds = []
    for t in segs:
        a, sr = k.create(t, voice="am_michael", speed=0.96, lang="en-us"); assert sr == SR; auds.append(a)
    L = [len(a) / SR for a in auds]
    D = [max(4.0, L[0] + 1.4)] + [max(9.0, l + 2.2) for l in L[1:-1]] + [max(5.0, L[-1] + 1.8)]
    tot = sum(D); track = np.zeros(int((tot + 0.5) * SR), np.float32); st = 0.0
    for i, a in enumerate(auds):
        off = st + (0.5 if i == 0 else 0.7); j = int(off * SR); track[j:j + len(a)] += a; st += D[i]
    track = track / max(1e-6, np.abs(track).max()) * 0.89
    sf.write(f"/home/claude/ofc/out/{key}.wav", track, SR)
    out[key] = [round(d, 2) for d in D]; print(key, round(tot, 1), out[key], flush=True)
json.dump(out, open("/home/claude/ofc/durs.json", "w"))
