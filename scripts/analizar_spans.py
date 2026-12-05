#!/usr/bin/env python3
"""Resume los tramos por turno. Uso: analizar_spans.py [CallSid | ruta .spans.jsonl]  (sin args: la ultima llamada)"""
import glob, json, os, sys
d = os.environ.get('NIX_STREAMS_TRANSCRIPT_DIR') or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'transcripts')
a = sys.argv[1] if len(sys.argv) > 1 else ''
f = a if a.endswith('.jsonl') else (os.path.join(d, a + '.spans.jsonl') if a else
    max(glob.glob(d + '/*.spans.jsonl'), key=os.path.getmtime))
rows = [json.loads(l) for l in open(f)]
print(f)
cols = [('turn', 'T'), ('ms_endpoint_stt', 'endpoint STT'), ('ms_llm', 'LLM'), ('ms_tts_first_byte', 'TTS 1er byte'),
        ('ms_stt_final_a_audio', 'final STT->audio'), ('ms_desde_fin_de_voz', 'FIN DE VOZ->audio')]
print(' | '.join('%-17s' % c[1] for c in cols))
for r in rows:
    print(' | '.join('%-17s' % r.get(c[0]) for c in cols), ' ', r['text'][:40])
for k, n in cols[1:]:
    v = [r[k] for r in rows if r.get(k) is not None]
    if v:
        print('%-18s media %5d  mediana %5d  max %5d  (n=%d)' % (n, sum(v) / len(v), sorted(v)[len(v) // 2], max(v), len(v)))
