"""Latencia de Groq con el prompt real: TTFT (streaming) y total. Uso: bench_llm.py [n]"""
import asyncio, json, sys, time, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'src'))
import httpx
import nix_streams as N
keys = N.load_keys()
PREGUNTAS = ['Hola, ¿cómo estás?', '¿Me puedes decir en qué proyecto estoy trabajando?',
             '¿Dónde naciste y dónde vives?', 'Cuéntame qué puedes hacer por un cliente que llama.']
CASOS = [('openai/gpt-oss-120b', 'low'), ('openai/gpt-oss-20b', 'low'), ('llama-3.3-70b-versatile', None),
         ('llama-3.1-8b-instant', None), ('meta-llama/llama-4-scout-17b-16e-instruct', None)]
async def uno(c, model, eff, q):
    p = {'model': model, 'max_tokens': 120, 'stream': True,
         'messages': [{'role': 'system', 'content': N.SYSTEM_PROMPT}, {'role': 'user', 'content': q}]}
    if eff: p['reasoning_effort'] = eff
    t0 = time.monotonic(); ttft = None; txt = ''
    async with c.stream('POST', N.GROQ_URL, headers={'Authorization': 'Bearer ' + keys['groq']}, json=p, timeout=30) as r:
        if r.status_code != 200:
            return None, None, 'HTTP %s %s' % (r.status_code, (await r.aread())[:120])
        async for line in r.aiter_lines():
            if not line.startswith('data:') or '[DONE]' in line: continue
            try: d = json.loads(line[5:])['choices'][0]['delta'].get('content') or ''
            except Exception: continue
            if d and ttft is None: ttft = int((time.monotonic() - t0) * 1000)
            txt += d
    return ttft, int((time.monotonic() - t0) * 1000), txt.strip()
async def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    async with httpx.AsyncClient() as c:
        for model, eff in CASOS:
            ts, tt, ex = [], [], ''
            for i in range(n):
                for q in PREGUNTAS:
                    a, b, t = await uno(c, model, eff, q)
                    if a is None: ex = t; break
                    ts.append(a); tt.append(b); ex = ex or t
                if ex.startswith('HTTP'): break
            if ts:
                ts.sort(); tt.sort()
                print('%-46s TTFT med %4d  max %4d | total med %4d  max %4d | n=%d | "%s"' % (
                    model + (' ' + eff if eff else ''), ts[len(ts)//2], ts[-1], tt[len(tt)//2], tt[-1], len(ts), ex[:90]))
            else:
                print(model, ex)
asyncio.run(main())
