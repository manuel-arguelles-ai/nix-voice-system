#!/usr/bin/env python3
"""Pausa REAL por turno a partir de la grabacion dual (canal 0 = persona, canal 1 = Nix) cruzada con los spans.
Uso: analizar_grabacion.py <CallSid> <mp3> <t_grabacion_desde_inicio_stream_s>"""
import array, json, math, subprocess, sys, os
sid, mp3, off = sys.argv[1], sys.argv[2], float(sys.argv[3])
def canal(c):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', mp3, '-af', 'pan=mono|c0=c%d' % c, '-ar', '8000', '-f', 's16le', '-'],
                         capture_output=True).stdout
    a = array.array('h'); a.frombytes(raw); return a
def segs(a, thr=400, gap=0.35, minlen=0.12):
    out = []; cur = None; last = None
    for i in range(0, len(a) - 80, 80):
        r = math.sqrt(sum(x * x for x in a[i:i + 80]) / 80); t = i / 8000.0
        if r > thr:
            if cur is None: cur = t
            last = t
        elif cur is not None and t - last > gap:
            if last - cur >= minlen: out.append((round(cur, 2), round(last, 2)))
            cur = None
    if cur is not None and last - cur >= minlen: out.append((round(cur, 2), round(last, 2)))
    return out
per, nix = segs(canal(0)), segs(canal(1))
rows = [json.loads(l) for l in open(os.path.join(os.environ.get('NIX_STREAMS_TRANSCRIPT_DIR') or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'transcripts'), '%s.spans.jsonl' % sid))]
print('turno | fin de voz (grab.) | 1.er sonido Nix | PAUSA REAL | 2.o sonido (respuesta tras relleno) | texto')
tot = []
for r in rows:
    ve = (r['voice_end_s'] or 0) - off
    # fin de voz real en la grabacion: ultimo segmento de la persona que termina antes del stream_final
    sf = r['stt_final_s'] - off
    cand = [e for (s, e) in per if e <= sf + 0.3]
    ve_rec = cand[-1] if cand else ve
    n = [(s, e) for (s, e) in nix if s >= ve_rec - 0.05]
    first = n[0][0] if n else None
    second = n[1][0] if len(n) > 1 else None
    p = None if first is None else round(first - ve_rec, 2)
    if p is not None: tot.append(p)
    print('%d | %.2f (srv %.2f) | %s | %s s | %s | %s' % (r['turn'], ve_rec, ve, first, p, second, r['text'][:45]))
if tot: print('PAUSA REAL media %.2f s  mediana %.2f  max %.2f (n=%d)' % (sum(tot)/len(tot), sorted(tot)[len(tot)//2], max(tot), len(tot)))
print('segmentos Nix:', nix)
