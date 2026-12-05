"""ElevenLabs: REST (nueva peticion por turno) vs WebSocket multi-context persistente. Uso: bench_tts.py [turnos] [pausa_s]"""
import asyncio, base64, json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'src'))
import httpx, websockets
import nix_streams as N
keys = N.load_keys()
FRASES = ['Hola, bien, gracias. ¿Y tú qué tal?', 'Mira, no tengo acceso a eso ahora.', 'Claro, dime y lo vemos.',
          'Oye, con gusto te ayudo con eso.', 'Bueno, vamos paso a paso.', 'Perfecto, quedó anotado.']
WS = ('wss://api.elevenlabs.io/v1/text-to-speech/%s/multi-stream-input?model_id=%s&output_format=ulaw_8000'
      '&language_code=es&inactivity_timeout=180&sync_alignment=false' % (N.EL_VOICE, N.EL_MODEL))
async def rest(c, txt):
    t0 = time.monotonic()
    async with c.stream('POST', N.EL_URL, headers={'xi-api-key': keys['el']},
                        json={'text': txt, 'model_id': N.EL_MODEL, 'language_code': 'es'}, timeout=30) as r:
        async for ch in r.aiter_bytes():
            if ch: return int((time.monotonic() - t0) * 1000)
async def ws_turn(ws, ctx, txt):
    t0 = time.monotonic()
    await ws.send(json.dumps({'text': txt + ' ', 'context_id': ctx, 'flush': True}))
    while True:
        m = json.loads(await ws.recv())
        if m.get('audio') and m.get('contextId') == ctx:
            ms = int((time.monotonic() - t0) * 1000)
            break
    await ws.send(json.dumps({'context_id': ctx, 'close_context': True}))
    return ms
async def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    gap = float(sys.argv[2]) if len(sys.argv) > 2 else 8
    r_ms, w_ms = [], []
    async with httpx.AsyncClient() as c:
        t0 = time.monotonic()
        ws = await websockets.connect(WS, extra_headers={'xi-api-key': keys['el']}, max_size=None)
        await ws.send(json.dumps({'text': ' ', 'context_id': 'init'}))
        print('conexion WS: %d ms' % int((time.monotonic() - t0) * 1000))
        for i in range(n):
            f = FRASES[i % len(FRASES)]
            r_ms.append(await rest(c, f)); await asyncio.sleep(1)
            try: w_ms.append(await asyncio.wait_for(ws_turn(ws, 'c%d' % i, f), 15))
            except Exception as e: print('WS fallo', repr(e)[:150]); break
            print('turno %d  REST %d ms | WS %s ms' % (i + 1, r_ms[-1], w_ms[-1] if len(w_ms) == len(r_ms) else '-'))
            await asyncio.sleep(gap)
        await ws.close()
    for nm, v in (('REST', r_ms), ('WS', w_ms)):
        if v: print('%s  media %d  mediana %d  max %d' % (nm, sum(v)/len(v), sorted(v)[len(v)//2], max(v)))
asyncio.run(main())
