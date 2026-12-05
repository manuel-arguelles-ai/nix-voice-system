#!/usr/bin/env python3
"""Simulador de Twilio Media Streams para probar src/nix_streams.py sin llamada real.

1) Servidor (puerto 8081, no el 8080):
   cd tests/stt-benchmark
   NIX_STREAMS_ALLOW_ALL=1 NIX_STREAMS_TRANSCRIPT_DIR=$PWD/results_streams/transcripts \
     [NIX_STREAMS_PIPELINE=1] /usr/bin/python3 -m uvicorn app_8081:app --port 8081 \
     > results_streams/server.log 2>&1
2) Simulador (una llamada con varios clips seguidos):
   /usr/bin/python3 simulate_twilio.py 78ea5b_t2 78ea5b_t5 63a555_t2 [--barge CLIP] [--tag sin_pipeline]

Mide por clip: fin de la voz -> primer byte de audio recibido. Guarda wav de respuestas.
"""
import asyncio
import audioop
import base64
import json
import os
import sys
import time
import wave

import websockets

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'results_streams')
URL = os.environ.get('SIM_URL', 'ws://127.0.0.1:8081/voice/streams/ws')
SILENCE = b'\xff' * 160  # mulaw silencio


def load_clip(cid):
    meta = next(c for c in json.load(open(os.path.join(HERE, 'stt', 'clips.json')))
                if '%s_t%s' % (c['call'], c['turn']) == cid)
    pcm = open(meta['file'], 'rb').read()
    mu = audioop.lin2ulaw(pcm, 2)
    return mu, meta['speech_s']


class Sim(object):
    def __init__(self, tag):
        self.tag = tag
        self.stream_sid = 'MZsim%d' % int(time.time())
        self.call_sid = 'CAsim%s' % ('%x' % int(time.time() * 1000))[-12:]
        self.frames = []          # mulaw a enviar; si vacio, silencio
        self.play_end = 0.0       # reloj de reproduccion simulado
        self.marks = {}           # name -> tarea de eco
        self.rx = []              # (t, bytes)
        self.clears = 0
        self.mark_echoed = {}
        self.ws = None

    async def pump(self):
        t0 = time.monotonic()
        i = 0
        while True:
            fr = self.frames.pop(0) if self.frames else SILENCE
            i += 1
            await self.ws.send(json.dumps({'event': 'media', 'streamSid': self.stream_sid, 'media': {
                'track': 'inbound', 'chunk': str(i), 'timestamp': str(i * 20),
                'payload': base64.b64encode(fr).decode()}}))
            await asyncio.sleep(max(0, t0 + i * 0.02 - time.monotonic()))

    async def echo_mark(self, name, at):
        await asyncio.sleep(max(0, at - time.monotonic()))
        self.mark_echoed[name] = time.monotonic()
        self.marks.pop(name, None)
        await self.ws.send(json.dumps({'event': 'mark', 'streamSid': self.stream_sid, 'mark': {'name': name}}))

    async def receiver(self):
        async for raw in self.ws:
            m = json.loads(raw)
            ev = m.get('event')
            now = time.monotonic()
            if ev == 'media':
                data = base64.b64decode(m['media']['payload'])
                self.rx.append((now, data))
                start = max(now, self.play_end)
                self.play_end = start + len(data) / 8000.0
            elif ev == 'mark':
                name = m['mark']['name']
                self.marks[name] = asyncio.ensure_future(self.echo_mark(name, max(now, self.play_end)))
            elif ev == 'clear':
                self.clears += 1
                self.play_end = now
                for t in self.marks.values():
                    t.cancel()
                self.marks.clear()
                self.rx.append((now, b'CLEAR'))

    def audio_since(self, t):
        return b''.join(d for tt, d in self.rx if tt >= t and d != b'CLEAR')

    def first_audio_after(self, t):
        for tt, d in self.rx:
            if tt >= t and d != b'CLEAR':
                return tt
        return None

    async def wait_playback_end(self, t_from, timeout=40):
        """Espera a que llegue audio nuevo y termine de sonar (marca eco)."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            await asyncio.sleep(0.1)
            if self.first_audio_after(t_from) is not None and self.marks == {} and \
                    time.monotonic() > self.play_end + 0.3:
                return True
        return False


def save_wav(path, mu):
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(audioop.ulaw2lin(mu, 2))


async def main():
    args = sys.argv[1:]
    tag = 'run'
    barge = None
    if '--tag' in args:
        i = args.index('--tag')
        tag = args[i + 1]
        del args[i:i + 2]
    if '--barge' in args:
        i = args.index('--barge')
        barge = args[i + 1]
        del args[i:i + 2]
    clips = args
    os.makedirs(OUT, exist_ok=True)
    sim = Sim(tag)
    results = []
    async with websockets.connect(URL, max_size=None) as ws:
        sim.ws = ws
        await ws.send(json.dumps({'event': 'connected', 'protocol': 'Call', 'version': '1.0.0'}))
        await ws.send(json.dumps({'event': 'start', 'sequenceNumber': '1', 'streamSid': sim.stream_sid, 'start': {
            'accountSid': 'ACsim', 'streamSid': sim.stream_sid, 'callSid': sim.call_sid, 'tracks': ['inbound'],
            'mediaFormat': {'encoding': 'audio/x-mulaw', 'sampleRate': 8000, 'channels': 1},
            'customParameters': {'caller': '+51000000000'}}}))
        pump = asyncio.ensure_future(sim.pump())
        recv = asyncio.ensure_future(sim.receiver())
        t_call = time.monotonic()
        # saludo: esperar a que llegue y termine de sonar
        ok = await sim.wait_playback_end(t_call, timeout=45)
        greet = sim.audio_since(t_call)
        save_wav(os.path.join(OUT, '%s_saludo.wav' % tag), greet)
        print('saludo: %.1f s de audio, ok=%s' % (len(greet) / 8000.0, ok), flush=True)
        # darle tiempo a AssemblyAI para abrir (y reintentos 1008)
        await asyncio.sleep(2)
        for cid in clips + ([barge] if barge else []):
            is_barge = (cid == barge and barge is not None)
            mu, speech_s = load_clip(cid)
            if is_barge:
                # esperar a que la respuesta anterior ya este sonando y hablar encima
                pass
            t0 = time.monotonic()
            n_before = len(sim.rx)
            clears_before = sim.clears
            for i in range(0, len(mu), 160):
                sim.frames.append(mu[i:i + 160].ljust(160, b'\xff'))
            t_voice_end = t0 + speech_s
            wall_end = time.time() + speech_s
            # esperar a que se vacie la cola de envio y llegue la respuesta
            t_first = None
            deadline = time.monotonic() + speech_s + 3.0 + 30
            while time.monotonic() < deadline:
                await asyncio.sleep(0.02)
                if t_first is None:
                    t_first = sim.first_audio_after(t0)
                    if t_first is not None and t_first < t_voice_end - 0.2 and False:
                        pass
                if t_first is not None and not sim.frames:
                    break
            r = {'clip': cid, 'voz_fin_hora': time.strftime('%H:%M:%S', time.localtime(wall_end)) + '.%03d' % int((wall_end % 1) * 1000), 'ms_fin_voz_a_primer_byte': None if t_first is None else int((t_first - t_voice_end) * 1000)}
            if barge is not None and cid == barge:
                pass
            if barge is not None and cid == clips[-1] and t_first is not None:
                await asyncio.sleep(0.4)  # Nix ya esta hablando: el siguiente clip entra encima (barge-in)
                r['nix_hablando_al_interrumpir'] = sim.play_end > time.monotonic()
            elif t_first is not None:
                await sim.wait_playback_end(t0, timeout=40)
            mu_resp = sim.audio_since(t0)
            r['audio_resp_s'] = round(len(mu_resp) / 8000.0, 2)
            save_wav(os.path.join(OUT, '%s_%s_resp.wav' % (tag, cid)), mu_resp)
            results.append(r)
            print(json.dumps(r), flush=True)
            await asyncio.sleep(1.0)
        print('clears recibidos: %d' % sim.clears, flush=True)
        await ws.send(json.dumps({'event': 'stop', 'streamSid': sim.stream_sid}))
        pump.cancel()
        recv.cancel()
    json.dump({'tag': tag, 'call_sid': sim.call_sid, 'results': results, 'clears': sim.clears},
              open(os.path.join(OUT, '%s_resultado.json' % tag), 'w'), indent=1)


asyncio.get_event_loop().run_until_complete(main())
