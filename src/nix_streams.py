#!/usr/bin/env python3
"""
Nix Voice System - prototipo Twilio Media Streams (bidireccional)

Twilio <Connect><Stream> -> este servidor (WebSocket)
  -> AssemblyAI (voz a texto en streaming)
  -> Groq (cerebro)
  -> ElevenLabs (voz, mulaw 8 kHz)
  -> audio de vuelta a Twilio por el mismo WebSocket.

Compatible con Python 3.9 y websockets 12.x (y versiones nuevas).
Estado SOLO por conexion (clase Session); no hay estado mutable global.

Variables de entorno (se leen al abrir cada llamada):
  ALLOWED_CALLERS            numeros permitidos separados por comas
  NIX_STREAMS_ALLOW_ALL=1    desactiva el filtro de numeros (solo pruebas)
  NIX_STREAMS_PUBLIC_HOST    host publico para el TwiML (si no, header Host)
  NIX_STREAMS_MAX_SECONDS    tope de llamada (default 300)
  NIX_STREAMS_PIPELINE=1     LLM en streaming + voz por frases
  NIX_STREAMS_AAI_ENCODING   pcm_mulaw (default) o pcm_s16le
  NIX_STREAMS_TRANSCRIPT_DIR carpeta de transcripciones (default: transcripts/)
"""

import asyncio
import base64
import inspect
import json
import logging
import os
import re
import time
import urllib.parse
from datetime import datetime
from xml.sax.saxutils import escape, quoteattr

import httpx
import websockets
from fastapi import APIRouter, Request, Response, WebSocket, WebSocketDisconnect

try:  # audioop se elimina en Python 3.13; solo hace falta para el plan B (pcm_s16le)
    import audioop
except ImportError:  # pragma: no cover
    audioop = None

try:
    from dotenv import load_dotenv
    load_dotenv(os.getenv('NIX_ENV_FILE', os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config', '.env')))
except Exception:  # noqa: BLE001
    pass

# ---------------------------------------------------------------- logs (hora en ms)
_fmt = logging.Formatter('%(asctime)s.%(msecs)03d %(message)s', datefmt='%H:%M:%S')
log = logging.getLogger('nix_streams')
if not log.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(_fmt)
    log.addHandler(_h)
    log.setLevel(logging.INFO)
    log.propagate = False
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)

router = APIRouter()

# ---------------------------------------------------------------- constantes (inmutables)
PROJECT_DIR = os.getenv('NIX_PROJECT_DIR') or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AAI_URL = 'wss://streaming.assemblyai.com/v3/ws'
# variante para agentes de voz: cierra el turno ~200 ms antes y acierta mas «Nix» (matriz del 23-nov)
AAI_MODEL = 'assemblyai-stt-3-7-realtime-agent'
# Vocabulario que se refuerza en el STT (keyterms_prompt). «Nix» es el nombre que peor transcriben.
AAI_KEYTERMS = os.getenv('NIX_KEYTERMS', 'Nix')
GROQ_URL = 'https://api.groq.com/openai/v1/chat/completions'
GROQ_MODEL = os.getenv('GROQ_MODEL', 'openai/gpt-oss-120b')
EL_VOICE = os.getenv('ELEVENLABS_VOICE_ID', 'YOUR_ELEVENLABS_VOICE_ID')
EL_URL = 'https://api.elevenlabs.io/v1/text-to-speech/%s/stream?output_format=ulaw_8000' % EL_VOICE
EL_MODEL = 'eleven_flash_v2_5'
FRAME = 160  # 20 ms de mulaw 8 kHz
AAI_MIN_BYTES = 400  # AssemblyAI pide >= 50 ms por bloque (400 bytes mulaw)
ENDPOINT_STT_MIN_MS = 200  # por debajo de esto el VAD local se adelanto: medicion invalida

SYSTEM_PROMPT = """Eres Nix, una asistente de inteligencia artificial con personalidad.

Datos sobre ti:
- Eres un asistente de voz de ejemplo que corre en un servidor propio
- Tu creador es tu dueño, el usuario que te configuró
- Eres sarcástica pero eficiente
- Hablas español de forma natural y casual

IMPORTANTE: NO uses emojis en tus respuestas porque suenan raro en las llamadas telefónicas.

Mantén respuestas MUY CORTAS: 1 o 2 oraciones, máximo unas 20 palabras en total, porque es una llamada telefónica.
Sé natural, como hablando con un amigo. Usa muletillas ocasionales como "mira", "oye", "bueno".

REGLA DE CIFRAS (obligatoria): nunca menciones precios, tarifas, costos ni montos, salvo que aparezcan en la sección "Datos que puedes citar". No estimes, no des rangos, no digas "suele rondar", "aproximadamente" ni "depende del plan" con números. Si te preguntan un precio y no está en tus datos, responde que no manejas ese dato y que tu dueño te lo confirma por escrito.
"""

GREETING = 'Hola! Soy Nix, tu asistente de voz. En qué te puedo ayudar?'
SORRY_STT = 'Perdón, tengo un problema para escucharte. Intenta llamar de nuevo en un rato.'
SORRY_LLM = 'Ups, tuve un problemita técnico. Puedes repetir?'
FAREWELL_LIMIT = ('Oye, ya llevamos un buen rato hablando y tengo que controlar los minutos. '
                  'Fue un gusto charlar contigo, hablamos después. Chao!')
DESPEDIDAS = ['adiós', 'adios', 'chao', 'bye', 'hasta luego', 'nos vemos', 'corta', 'ciao', 'chau', 'chaito', 'hasta pronto']
CIERRE_CHISTE = 'Mil quinientos.'  # chiste interno: remate de toda despedida del usuario
GROQ_HEDGE_MS = int(os.getenv('NIX_GROQ_HEDGE_MS', '900'))  # 0 = sin peticion de respaldo
PAUSA_CHISTE_MS = int(os.getenv('NIX_PAUSA_CHISTE_MS', '800'))  # silencio antes del remate

# "Nix" mal transcrito. Solo palabra suelta; se respeta SIGLA en mayúsculas (NEXT, MIX...).
_NIX_RE = re.compile(r'(?<![\w])(mix|mixto|nick|next|nex|nico|miggs)(?![\w])', re.IGNORECASE)


def text_key(t):
    """Clave para comparar texto parcial vs final: sin tildes, signos ni mayusculas."""
    t = unicodedata.normalize('NFD', normalize_nix((t or '').strip()).lower())
    t = ''.join(c for c in t if unicodedata.category(c) != 'Mn')
    return ' '.join(re.sub(r'[^\w\s]', ' ', t).split())


def normalize_nix(text):
    def sub(m):
        w = m.group(1)
        if len(w) > 1 and w.isupper():  # sigla: no tocar
            return w
        return 'Nix'
    return _NIX_RE.sub(sub, text)


# ---------------------------------------------------------------- configuracion y claves
def allowed_callers():
    return [x.strip() for x in os.getenv('ALLOWED_CALLERS', '').split(',') if x.strip()]


def caller_allowed(caller):
    if os.getenv('NIX_STREAMS_ALLOW_ALL', '') == '1':
        return True
    return caller in allowed_callers()


def _read(path):
    with open(os.path.expanduser(path), errors='ignore') as f:
        return f.read()


def load_keys():
    """Lee las claves en memoria. Nunca se imprimen ni se guardan.

    Solo variables de entorno (config/.env en local, env del contenedor en el VPS).
    """
    keys = {
        'aai': os.getenv('ASSEMBLYAI_API_KEY', ''),
        'groq': os.getenv('GROQ_API_KEY', ''),
        'el': os.getenv('ELEVENLABS_API_KEY', ''),
    }
    return keys


def _ws_connect(url, headers, **kw):
    """websockets.connect compatible con 12.x (extra_headers) y >=14 (additional_headers)."""
    try:
        params = inspect.signature(websockets.connect).parameters
    except (TypeError, ValueError):
        params = {}
    name = 'additional_headers' if 'additional_headers' in params else 'extra_headers'
    return websockets.connect(url, **{name: headers}, **kw)


# ---------------------------------------------------------------- TwiML
def build_twiml(host, caller=''):
    url = 'wss://%s/voice/streams/ws' % host
    return ('<?xml version="1.0" encoding="UTF-8"?><Response><Connect>'
            '<Stream url=%s><Parameter name="caller" value=%s/></Stream>'
            '</Connect></Response>') % (quoteattr(url), quoteattr(caller))


@router.post('/voice/streams/incoming')
async def streams_incoming(request: Request):
    form = await request.form()
    caller = form.get('From', '')
    if not caller_allowed(caller):
        log.info('llamada rechazada de %s', caller)
        xml = ('<?xml version="1.0" encoding="UTF-8"?><Response>'
               '<Say voice="Polly.Mia-Neural" language="es-MX">Lo siento, este número no está '
               'autorizado para llamar a Nix. Hasta luego.</Say><Hangup/></Response>')
        return Response(content=xml, media_type='application/xml')
    host = (os.getenv('NIX_STREAMS_PUBLIC_HOST')
            or request.headers.get('x-forwarded-host')
            or request.headers.get('host', 'localhost'))
    return Response(content=build_twiml(host, caller), media_type='application/xml')


# ---------------------------------------------------------------- sesion por llamada
import unicodedata
EL_WS_URL = ('wss://api.elevenlabs.io/v1/text-to-speech/%s/multi-stream-input?model_id=%s'
             '&output_format=ulaw_8000&language_code=es&inactivity_timeout=180' % (EL_VOICE, EL_MODEL))
EL_WS_ON = os.getenv('NIX_EL_WS', '1') == '1'
SPEC_MS = int(os.getenv('NIX_SPEC_MS', '0'))       # silencio para arrancar respuesta especulativa (0 = apagado)
FILLER_MS = int(os.getenv('NIX_FILLER_MS', '900'))   # a los ms sin audio de respuesta, suelta un relleno (0 = apagado)
FILLER_PHRASES = ['Mm, a ver.', 'A ver.']
FILLER_DIR = os.path.join(PROJECT_DIR, 'assets', 'fillers')
VAD_RMS = int(os.getenv('NIX_VAD_RMS', '400'))  # umbral de energia (PCM 16 bit) para 'hay voz'


class Turn(object):
    def __init__(self, n, text):
        self.n = n
        self.text = text
        self.t_final = time.monotonic()
        self.ms_llm = None
        self.ms_llm_total = None
        self.ms_tts_first_byte = None
        self.ms_first_audio = None
        self.first_audio_sent = False
        self.t_last_voice = None      # ultimo frame con voz antes del final del turno
        self.t_voice_start = None     # inicio de la frase del usuario
        self.ms_endpoint = None       # fin real de voz -> final de STT
        self.ms_from_voice_end = None # fin real de voz -> primer audio enviado
        self.wall_final = time.time()
        self.release = None           # Event: retiene el audio hasta confirmar (respuesta especulativa)
        self.spec_state = None        # None | 'hit'
        self.ms_filler = None
        self.reply_ready = False      # el LLM ya respondio (el audio esta a ~0,3 s): no vale la pena el relleno
        self.wall_first_audio = None

    def elapsed_ms(self):
        return int((time.monotonic() - self.t_final) * 1000)


class SttDown(Exception):
    pass


class Session(object):
    def __init__(self, ws):
        self.ws = ws
        self.stream_sid = None
        self.call_sid = 'unknown'
        self.caller = ''
        self.keys = load_keys()
        self.pipeline = os.getenv('NIX_STREAMS_PIPELINE', '') == '1'
        self.max_seconds = int(os.getenv('NIX_STREAMS_MAX_SECONDS', '300'))
        self.aai_encoding = os.getenv('NIX_STREAMS_AAI_ENCODING', 'pcm_mulaw')
        self.t_start = time.monotonic()
        self.wall_start = time.time()
        self.send_lock = asyncio.Lock()
        self.audio_q = asyncio.Queue(maxsize=600)
        self.history = []     # mensajes para el LLM
        self.messages = []    # transcripcion guardada
        self.http = None
        self.tasks = []
        self.resp_task = None
        self.pending_marks = set()
        self.mark_seq = 0
        self.playing = False
        self.turn_n = 0
        self.last_turn_order = None
        self.closing = False
        self.close_after_mark = None
        self.aai_ws = None
        self.aai_types = {}
        self.stt_ready = asyncio.Event()
        self.done = asyncio.Event()
        self.t_last_voice = None
        self.t_voice_start = None
        self.in_voice = False
        self.n_barge = 0
        self.rec_sid = None
        self.el_ws = None
        self.el_reader_t = None
        self.el_ctx = {}
        self.el_seq = 0
        self.el_connecting = False
        self.spec = None
        self.partial_text = ''
        self.partial_key = ''
        self.partial_changed = 0.0
        self.last_spec_key = ''
        self.fillers = []
        self.filler_i = 0
        self.filler_t = None
        self.n_spec_hit = 0
        self.n_spec_miss = 0

    # ---- util
    def info(self, msg, *a):
        log.info('[%s] ' % (self.call_sid[-6:] or '-') + msg, *a)

    def save_transcript(self):
        if not self.messages:
            return
        d = os.getenv('NIX_STREAMS_TRANSCRIPT_DIR') or os.path.join(PROJECT_DIR, 'transcripts')
        try:
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, '%s.json' % self.call_sid), 'w') as f:
                json.dump({'call_sid': self.call_sid, 'timestamp': datetime.now().isoformat(),
                           'messages': self.messages}, f, indent=2, ensure_ascii=False)
        except Exception as e:  # noqa: BLE001
            self.info('error guardando transcripcion: %s', e)

    def write_span(self, turn):
        """Una linea JSON por turno con tiempos relativos al inicio del stream, para cruzar con la grabacion dual."""
        try:
            d = os.getenv('NIX_STREAMS_TRANSCRIPT_DIR') or os.path.join(PROJECT_DIR, 'transcripts')
            os.makedirs(d, exist_ok=True)
            rel = lambda t: None if t is None else round(t - self.t_start, 3)  # noqa: E731
            rec = {'call_sid': self.call_sid, 'turn': turn.n, 'text': turn.text,
                   't_call_start_wall': self.wall_start,
                   'voice_start_s': rel(turn.t_voice_start), 'voice_end_s': rel(turn.t_last_voice),
                   'stt_final_s': rel(turn.t_final),
                   'first_audio_s': round(turn.t_final + turn.ms_first_audio / 1000.0 - self.t_start, 3),
                   'ms_endpoint_stt': turn.ms_endpoint, 'ms_llm': turn.ms_llm,
                   'ms_llm_total': turn.ms_llm_total, 'ms_tts_first_byte': turn.ms_tts_first_byte,
                   'ms_stt_final_a_audio': turn.ms_first_audio,
                   'ms_desde_fin_de_voz': turn.ms_from_voice_end,
                   'pipeline': int(self.pipeline), 'rec_sid': self.rec_sid,
                   'spec': turn.spec_state, 'ms_filler': turn.ms_filler,
                   'ms_filler_desde_fin_de_voz': (None if turn.ms_filler is None or turn.ms_endpoint is None else turn.ms_endpoint + turn.ms_filler)}
            with open(os.path.join(d, '%s.spans.jsonl' % self.call_sid), 'a') as f:
                f.write(json.dumps(rec, ensure_ascii=False) + '\n')
        except Exception as e:  # noqa: BLE001
            self.info('error guardando span: %s', e)

    def _start_recording(self):
        try:
            from twilio.rest import Client
            c = Client(os.getenv('TWILIO_ACCOUNT_SID'), os.getenv('TWILIO_AUTH_TOKEN'))
            r = c.calls(self.call_sid).recordings.create(recording_channels='dual')
            self.rec_sid = r.sid
            self.info('grabacion dual iniciada: %s (t=%.2fs desde el inicio del stream)',
                      r.sid, time.monotonic() - self.t_start)
        except Exception as e:  # noqa: BLE001
            self.info('error iniciando grabacion: %s', e)

    async def twilio_send(self, obj):
        async with self.send_lock:
            await self.ws.send_text(json.dumps(obj))

    async def send_media(self, data, turn=None):
        if turn is not None and not turn.first_audio_sent:
            turn.first_audio_sent = True
            turn.ms_first_audio = turn.elapsed_ms()
            self.info('TURN %d t_stt_final+%dms primer audio enviado', turn.n, turn.ms_first_audio)
            turn.wall_first_audio = time.time()
            if turn.t_last_voice is not None:
                ms_endpoint = int((turn.t_final - turn.t_last_voice) * 1000)
                # El VAD local marca fin de voz antes de que AssemblyAI cierre el turno. Un valor
                # menor que ENDPOINT_STT_MIN_MS es un falso positivo del VAD, no una medicion:
                # se descarta para no contaminar la latencia (visto: 5 ms frente a ~845 reales).
                if ms_endpoint >= ENDPOINT_STT_MIN_MS:
                    turn.ms_endpoint = ms_endpoint
                    turn.ms_from_voice_end = turn.ms_endpoint + turn.ms_first_audio
                else:
                    self.info('TURN %d VAD descartado: ms_endpoint_stt=%d (< %d)',
                              turn.n, ms_endpoint, ENDPOINT_STT_MIN_MS)
            self.info('TURN %d METRICAS ms_llm=%s ms_llm_total=%s ms_tts_primer_byte=%s '
                      'ms_hasta_primer_audio_enviado=%s pipeline=%s ms_endpoint_stt=%s '
                      'ms_desde_fin_de_voz=%s', turn.n, turn.ms_llm,
                      turn.ms_llm_total, turn.ms_tts_first_byte, turn.ms_first_audio,
                      int(self.pipeline), turn.ms_endpoint, turn.ms_from_voice_end)
            self.write_span(turn)
        self.playing = True
        await self.twilio_send({'event': 'media', 'streamSid': self.stream_sid,
                                'media': {'payload': base64.b64encode(data).decode()}})

    async def send_mark(self, prefix='m'):
        self.mark_seq += 1
        name = '%s-%d' % (prefix, self.mark_seq)
        self.pending_marks.add(name)
        await self.twilio_send({'event': 'mark', 'streamSid': self.stream_sid, 'mark': {'name': name}})
        return name

    # ---- TTS (ElevenLabs, REST streaming)
    async def synth(self, text, cq, turn=None):
        """Pide la voz y mete los chunks en cq (None al final; Exception si falla)."""
        t0 = time.monotonic()
        first = True
        if EL_WS_ON:
            if self.el_ws is None:
                self._el_ensure()
            else:
                done = await self._synth_ws(text, cq, turn, t0)
                if done:
                    return
        try:
            async with self.http.stream(
                    'POST', EL_URL,
                    headers={'xi-api-key': self.keys['el'], 'content-type': 'application/json'},
                    json={'text': text, 'model_id': EL_MODEL, 'language_code': 'es'},
                    timeout=httpx.Timeout(30.0, connect=10.0)) as r:
                if r.status_code != 200:
                    body = (await r.aread())[:200]
                    raise RuntimeError('ElevenLabs %s %s' % (r.status_code, body.decode('utf8', 'ignore')))
                async for chunk in r.aiter_bytes():
                    if not chunk:
                        continue
                    if first:
                        first = False
                        ms = int((time.monotonic() - t0) * 1000)
                        if turn is not None and turn.ms_tts_first_byte is None:
                            turn.ms_tts_first_byte = ms
                        self.info('tts primer byte %d ms (%d chars)', ms, len(text))
                    await cq.put(chunk)
            await cq.put(None)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            await cq.put(e)

    # ---- TTS por WebSocket persistente (multi-context): evita el arranque en frio de cada peticion
    def _el_ensure(self):
        if self.el_ws is None and not self.el_connecting and not self.closing:
            self.el_connecting = True
            self.tasks.append(asyncio.ensure_future(self._el_connect()))

    async def _el_connect(self):
        t0 = time.monotonic()
        try:
            ws = await _ws_connect(EL_WS_URL, {'xi-api-key': self.keys['el']}, max_size=None)
            await ws.send(json.dumps({'text': ' ', 'context_id': 'init'}))
            self.el_ws = ws
            self.el_reader_t = asyncio.ensure_future(self._el_reader(ws))
            self.info('ElevenLabs WS listo (%d ms)', int((time.monotonic() - t0) * 1000))
        except Exception as e:  # noqa: BLE001
            self.info('ElevenLabs WS no disponible (%s): uso REST', str(e)[:120])
        finally:
            self.el_connecting = False

    async def _el_reader(self, ws):
        try:
            async for raw in ws:
                try:
                    m = json.loads(raw)
                except ValueError:
                    continue
                ctx = m.get('contextId') or m.get('context_id')
                q = self.el_ctx.get(ctx)
                if q is None:
                    continue
                if m.get('audio'):
                    q.put_nowait(base64.b64decode(m['audio']))
                if m.get('error'):
                    q.put_nowait(RuntimeError('ElevenLabs WS: %s' % str(m)[:160]))
                if m.get('isFinal'):
                    q.put_nowait(None)
        except Exception as e:  # noqa: BLE001
            if not self.closing:
                self.info('ElevenLabs WS cerrado (%s)', str(e)[:100])
        finally:
            if self.el_ws is ws:
                self.el_ws = None
            for q in list(self.el_ctx.values()):
                q.put_nowait(RuntimeError('ElevenLabs WS cerrado'))

    async def _el_close_ctx(self, ctx):
        try:
            if self.el_ws is not None:
                await self.el_ws.send(json.dumps({'context_id': ctx, 'close_context': True}))
        except Exception:  # noqa: BLE001
            pass

    async def _synth_ws(self, text, cq, turn, t0):
        """True si la sintesis se hizo (o fallo con audio ya enviado); False => usar REST."""
        self.el_seq += 1
        ctx = 'c%d' % self.el_seq
        q = asyncio.Queue()
        self.el_ctx[ctx] = q
        sent_audio = False
        try:
            await self.el_ws.send(json.dumps({'text': text + ' ', 'context_id': ctx, 'flush': True}))
            await self.el_ws.send(json.dumps({'context_id': ctx, 'close_context': True}))
            while True:
                ch = await asyncio.wait_for(q.get(), 15)
                if ch is None:
                    break
                if isinstance(ch, Exception):
                    raise ch
                if not sent_audio:
                    sent_audio = True
                    ms = int((time.monotonic() - t0) * 1000)
                    if turn is not None and turn.ms_tts_first_byte is None:
                        turn.ms_tts_first_byte = ms
                    self.info('tts(ws) primer byte %d ms (%d chars)', ms, len(text))
                await cq.put(ch)
            if not sent_audio:
                return False
            await cq.put(None)
            return True
        except asyncio.CancelledError:
            asyncio.ensure_future(self._el_close_ctx(ctx))
            raise
        except Exception as e:  # noqa: BLE001
            self.info('tts(ws) fallo: %s', str(e)[:120])
            if sent_audio:
                await cq.put(e)
                return True
            return False
        finally:
            self.el_ctx.pop(ctx, None)

    async def play_queue(self, pq, turn=None):
        """Consume (texto, cola_de_chunks) en orden y manda el audio a Twilio al llegar."""
        buf = b''
        while True:
            item = await pq.get()
            if item is None:
                break
            _text, cq = item
            while True:
                ch = await cq.get()
                if ch is None:
                    break
                if isinstance(ch, Exception):
                    raise ch
                buf += ch
                while len(buf) >= FRAME:
                    if turn is not None and turn.release is not None and not turn.release.is_set():
                        await turn.release.wait()
                    await self.send_media(buf[:FRAME], turn)
                    buf = buf[FRAME:]
        if buf:
            if turn is not None and turn.release is not None and not turn.release.is_set():
                await turn.release.wait()
            await self.send_media(buf, turn)

    async def say(self, text, turn=None, mark='say'):
        """Dice un texto completo (saludo, disculpa) por ElevenLabs."""
        pq = asyncio.Queue()
        cq = asyncio.Queue()
        st = asyncio.ensure_future(self.synth(text, cq, turn))
        try:
            await pq.put((text, cq))
            await pq.put(None)
            await self.play_queue(pq, turn)
            return await self.send_mark(mark)
        finally:
            if not st.done():
                st.cancel()

    # ---- LLM (Groq)
    def _groq_payload(self, stream):
        p = {'model': GROQ_MODEL, 'max_tokens': 400, 'reasoning_effort': 'low',
             'messages': [{'role': 'system', 'content': SYSTEM_PROMPT}] + self.history[-10:]}
        if stream:
            p['stream'] = True
        return p

    async def _groq_once(self):
        r = await self.http.post(GROQ_URL, headers={'Authorization': 'Bearer %s' % self.keys['groq']},
                                 json=self._groq_payload(False), timeout=30.0)
        if r.status_code != 200:
            raise RuntimeError('Groq %s %s' % (r.status_code, r.text[:200]))
        data = r.json()
        msg = (data['choices'][0]['message'].get('content') or '').strip()
        if not msg:
            raise RuntimeError('Groq respuesta vacia (%s)' % data['choices'][0].get('finish_reason'))
        return msg

    async def llm_full(self):
        """Groq con peticion de respaldo: si tarda > GROQ_HEDGE_MS lanza una 2.a y gana la primera que responda."""
        if not GROQ_HEDGE_MS:
            return await self._groq_once()
        t1 = asyncio.ensure_future(self._groq_once())
        pend = {t1}
        try:
            done, _ = await asyncio.wait(pend, timeout=GROQ_HEDGE_MS / 1000.0)
            if not done:
                self.info('Groq lento (> %d ms): lanzo peticion de respaldo', GROQ_HEDGE_MS)
                pend.add(asyncio.ensure_future(self._groq_once()))
            err = None
            while pend:
                done, pend = await asyncio.wait(pend, return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    if t.exception() is None:
                        return t.result()
                    err = t.exception()
            raise err
        finally:
            for t in list(pend) + [t1]:
                if not t.done():
                    t.cancel()

    async def llm_sentences(self, on_sentence):
        """Groq en streaming; llama on_sentence(frase) en cuanto hay una frase completa."""
        buf = ''
        full = ''
        sent_re = re.compile(r'^(.{12,}?[.!?…]+["\')\]]*)\s+', re.S)
        async with self.http.stream('POST', GROQ_URL,
                                    headers={'Authorization': 'Bearer %s' % self.keys['groq']},
                                    json=self._groq_payload(True), timeout=30.0) as r:
            if r.status_code != 200:
                body = (await r.aread())[:200]
                raise RuntimeError('Groq %s %s' % (r.status_code, body.decode('utf8', 'ignore')))
            async for line in r.aiter_lines():
                if not line.startswith('data:'):
                    continue
                payload = line[5:].strip()
                if payload == '[DONE]':
                    break
                try:
                    delta = json.loads(payload)['choices'][0].get('delta', {})
                except (ValueError, KeyError, IndexError):
                    continue
                piece = delta.get('content') or ''
                if not piece:
                    continue
                buf += piece
                full += piece
                while True:
                    m = sent_re.match(buf)
                    if not m:
                        break
                    await on_sentence(m.group(1).strip())
                    buf = buf[m.end():]
        if buf.strip():
            await on_sentence(buf.strip())
        full = full.strip()
        if not full:
            raise RuntimeError('Groq respuesta vacia (stream)')
        return full

    async def _remate(self, pq, synths):
        """Pausa de silencio (mulaw 0xFF) y luego el chiste, como dos tramos de audio separados."""
        sq = asyncio.Queue()
        sq.put_nowait(b'\xff' * (8 * PAUSA_CHISTE_MS))
        sq.put_nowait(None)
        await pq.put(('', sq))
        cq = asyncio.Queue()
        synths.append(asyncio.ensure_future(self.synth(CIERRE_CHISTE, cq, None)))
        await pq.put((CIERRE_CHISTE, cq))

    # ---- un turno completo
    async def respond(self, turn):
        try:
            self.history.append({'role': 'user', 'content': turn.text})
            self.messages.append({'role': 'user', 'content': turn.text})
            pq = asyncio.Queue()
            synths = []
            t_llm = time.monotonic()
            es_despedida = any(d in turn.text.lower() for d in DESPEDIDAS)
            player = asyncio.ensure_future(self.play_queue(pq, turn))
            try:
                if self.pipeline:
                    state = {'first': True}

                    async def on_sentence(s):
                        if state['first']:
                            state['first'] = False
                            turn.ms_llm = turn.elapsed_ms()
                            self.info('TURN %d primera frase LLM +%d ms: %s', turn.n, turn.ms_llm, s)
                        cq = asyncio.Queue()
                        synths.append(asyncio.ensure_future(self.synth(s, cq, turn)))
                        await pq.put((s, cq))
                    reply = await self.llm_sentences(on_sentence)
                    if es_despedida:
                        await self._remate(pq, synths)
                        reply = reply + ' ' + CIERRE_CHISTE
                    turn.ms_llm_total = int((time.monotonic() - t_llm) * 1000)
                else:
                    reply = await self.llm_full()
                    turn.ms_llm = turn.ms_llm_total = int((time.monotonic() - t_llm) * 1000)
                    cq = asyncio.Queue()
                    synths.append(asyncio.ensure_future(self.synth(reply, cq, turn)))
                    await pq.put((reply, cq))
                    if es_despedida:
                        await self._remate(pq, synths)
                        reply = reply.rstrip() + ' ' + CIERRE_CHISTE
                turn.reply_ready = True
                self.history.append({'role': 'assistant', 'content': reply})
                self.messages.append({'role': 'assistant', 'content': reply})
                self.info('TURN %d Nix: %s (ms_llm=%s)', turn.n, reply, turn.ms_llm)
                await pq.put(None)
                await player
                name = await self.send_mark('resp')
                if any(d in turn.text.lower() for d in DESPEDIDAS):
                    self.close_after_mark = name
            finally:
                for t in synths + [player]:
                    if not t.done():
                        t.cancel()
            self.save_transcript()
        except asyncio.CancelledError:
            self.info('TURN %d cancelado', turn.n)
            raise
        except Exception as e:  # noqa: BLE001
            self.info('TURN %d error: %s', turn.n, e)
            try:
                await self.say(SORRY_LLM, mark='sorry')
            except asyncio.CancelledError:
                raise
            except Exception as e2:  # noqa: BLE001
                self.info('no pude ni disculparme: %s', e2)

    # ---- barge-in
    async def barge_in(self, why):
        self.n_barge += 1
        if self.filler_t is not None and not self.filler_t.done():
            self.filler_t.cancel()
        if self.spec is not None:
            sp, self.spec = self.spec, None
            await self._drop_spec(sp, 'barge-in')
        t_b = time.monotonic()
        self.info('BARGE-IN #%d (%s): clear + cancelar sintesis', self.n_barge, why)
        t = self.resp_task
        if t is not None and not t.done():
            t.cancel()
            await asyncio.gather(t, return_exceptions=True)
        self.pending_marks.clear()
        self.playing = False
        self.close_after_mark = None
        try:
            await self.twilio_send({'event': 'clear', 'streamSid': self.stream_sid})
        except Exception as e:  # noqa: BLE001
            self.info('error enviando clear: %s', e)
        self.info('BARGE-IN: clear enviado en %d ms', int((time.monotonic() - t_b) * 1000))

    async def on_end_of_turn(self, text):
        text = normalize_nix(text.strip())
        if not text:
            return
        self.turn_n += 1
        self.partial_text = ''
        self.partial_key = ''
        sp = self.spec
        if sp is not None:
            self.spec = None
            if text_key(text) == sp['key'] and not sp['task'].done():
                turn = sp['turn']
                turn.n = self.turn_n
                turn.t_final = time.monotonic()
                turn.spec_state = 'hit'
                self.n_spec_hit += 1
                self.info('TURN %d t_stt_final usuario: %s', turn.n, text)
                self.info('TURN %d ESPECULACION ACERTADA: respuesta en marcha %d ms antes del final de STT',
                          turn.n, int((turn.t_final - sp['t0']) * 1000))
                self.resp_task = sp['task']
                turn.release.set()
                self._start_filler(turn)
                return
            await self._drop_spec(sp, 'texto final distinto: "%s" vs "%s"' % (sp['text'], text))
        turn = Turn(self.turn_n, text)
        turn.t_last_voice = self.t_last_voice
        turn.t_voice_start = self.t_voice_start
        self.info('TURN %d t_stt_final usuario: %s', turn.n, text)
        t = self.resp_task
        if t is not None and not t.done():
            t.cancel()
            await asyncio.gather(t, return_exceptions=True)
        self.resp_task = asyncio.ensure_future(self.respond(turn))
        self._start_filler(turn)

    # ---- respuesta especulativa: LLM + voz arrancan con el texto parcial; el audio espera la confirmacion
    async def _drop_spec(self, sp, why):
        self.n_spec_miss += 1
        self.info('ESPECULACION DESCARTADA (%s)', why)
        sp['task'].cancel()
        await asyncio.gather(sp['task'], return_exceptions=True)
        del self.history[sp['n0']:]
        del self.messages[sp['m0']:]

    def maybe_speculate(self):
        if not SPEC_MS or self.spec is not None or self.closing or self.stream_sid is None:
            return
        if self.in_voice or self.t_last_voice is None or self.pending_marks or self.playing:
            return
        if self.resp_task is not None and not self.resp_task.done():
            return
        now = time.monotonic()
        text = self.partial_text
        if len(text.split()) < 2 or now - self.t_last_voice < SPEC_MS / 1000.0:
            return
        if now - self.partial_changed < 0.15 or self.partial_key == self.last_spec_key:
            return
        self.last_spec_key = self.partial_key
        turn = Turn(self.turn_n + 1, normalize_nix(text.strip()))
        turn.t_last_voice = self.t_last_voice
        turn.t_voice_start = self.t_voice_start
        turn.release = asyncio.Event()
        sp = {'key': self.partial_key, 'text': turn.text, 'turn': turn, 't0': now,
              'n0': len(self.history), 'm0': len(self.messages)}
        sp['task'] = asyncio.ensure_future(self.respond(turn))
        self.spec = sp
        self.info('ESPECULACION iniciada (silencio %d ms): %s', int((now - self.t_last_voice) * 1000), turn.text)

    # ---- relleno hablado mientras llega la respuesta (baja la pausa percibida, no la real)
    async def load_fillers(self):
        try:
            os.makedirs(FILLER_DIR, exist_ok=True)
            out = []
            for i, ph in enumerate(FILLER_PHRASES):
                f = os.path.join(FILLER_DIR, 'f%d.ulaw' % i)
                if not os.path.exists(f):
                    r = await self.http.post(EL_URL, headers={'xi-api-key': self.keys['el']},
                                             json={'text': ph, 'model_id': EL_MODEL, 'language_code': 'es'},
                                             timeout=20.0)
                    if r.status_code != 200:
                        raise RuntimeError('ElevenLabs %s' % r.status_code)
                    open(f, 'wb').write(r.content)
                out.append(open(f, 'rb').read())
            self.fillers = out
            self.info('rellenos listos (ms de audio): %s', [len(x) // 8 for x in out])
        except Exception as e:  # noqa: BLE001
            self.info('rellenos no disponibles: %s', str(e)[:100])

    def _start_filler(self, turn):
        if not FILLER_MS or not self.fillers:
            return
        if self.filler_t is not None and not self.filler_t.done():
            self.filler_t.cancel()
        self.filler_t = asyncio.ensure_future(self._filler(turn))

    async def _filler(self, turn):
        try:
            await asyncio.sleep(FILLER_MS / 1000.0)
            if turn.first_audio_sent or turn.reply_ready or self.closing or any(d in turn.text.lower() for d in DESPEDIDAS):
                return
            data = self.fillers[self.filler_i % len(self.fillers)]
            self.filler_i += 1
            turn.ms_filler = turn.elapsed_ms()
            self.info('TURN %d relleno enviado a +%d ms', turn.n, turn.ms_filler)
            for i in range(0, len(data), FRAME):
                await self.send_media(data[i:i + FRAME], None)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            self.info('error en relleno: %s', e)

    # ---- AssemblyAI
    def _aai_url(self, encoding):
        q = dict(speech_model=os.getenv('NIX_AAI_MODEL', AAI_MODEL), mode=os.getenv('NIX_AAI_MODE', 'balanced'),
                 language_codes='es', encoding=encoding, sample_rate=8000)
        # keyterms_prompt sesga el reconocimiento hacia nombres propios. Los clips reales dan
        # «Mix», «Nick», «Nils» y «Nex» para el nombre del asistente; normalize_nix solo cubre
        # algunos, asi que se refuerza en el origen. Desactivable con NIX_AAI_KEYTERMS=''.
        # AssemblyAI exige un ARRAY JSON aqui: una lista con comas devuelve error 3006
        # («Invalid 'keyterms_prompt': Invalid JSON array») y el STT no abre.
        keyterms = [t.strip() for t in os.getenv('NIX_AAI_KEYTERMS', AAI_KEYTERMS).split(',') if t.strip()]
        if keyterms:
            q['keyterms_prompt'] = json.dumps(keyterms)
        for env, k in (('NIX_AAI_MAX_TURN_SILENCE', 'max_turn_silence'), ('NIX_AAI_MIN_TURN_SILENCE', 'min_turn_silence')):
            if os.getenv(env):
                q[k] = os.getenv(env)
        return AAI_URL + '?' + urllib.parse.urlencode(q, doseq=True)

    async def aai_open(self):
        """Abre la sesion. Maneja 1008 (limite de sesiones) con backoff y rechazo de pcm_mulaw."""
        backoff = [8, 15, 25, 40]
        attempt = 0
        while True:
            enc = self.aai_encoding
            try:
                ws = await _ws_connect(self._aai_url(enc), {'Authorization': self.keys['aai']},
                                       max_size=None)
                try:
                    first = await asyncio.wait_for(ws.recv(), 10)
                except Exception:
                    await ws.close()
                    raise
                msg = json.loads(first) if isinstance(first, str) else {}
                if msg.get('type') == 'Begin':
                    self.info('AssemblyAI listo (encoding=%s)', enc)
                    return ws
                raise RuntimeError('primer mensaje inesperado: %s' % str(msg)[:200])
            except websockets.exceptions.ConnectionClosed as e:
                code = getattr(e, 'code', None) or getattr(getattr(e, 'rcvd', None), 'code', None)
                reason = getattr(e, 'reason', '') or getattr(getattr(e, 'rcvd', None), 'reason', '')
                self.info('AssemblyAI cierre %s %s (encoding=%s)', code, reason, enc)
                if code == 1008:
                    if attempt >= len(backoff):
                        raise SttDown('limite de sesiones')
                    self.info('limite de sesiones: reintento en %ds', backoff[attempt])
                    await asyncio.sleep(backoff[attempt])
                    attempt += 1
                    continue
                if enc == 'pcm_mulaw':
                    self.info('pcm_mulaw rechazado: paso a pcm_s16le')
                    self.aai_encoding = 'pcm_s16le'
                    continue
                raise SttDown('cierre %s' % code)
            except (websockets.exceptions.InvalidHandshake, OSError) as e:
                self.info('AssemblyAI no conecta (%s: %s)', type(e).__name__, str(e)[:150])
                if enc == 'pcm_mulaw':
                    self.aai_encoding = 'pcm_s16le'
                    continue
                if attempt >= 2:
                    raise SttDown(str(e))
                attempt += 1
                await asyncio.sleep(2)

    def _aai_payload(self, data):
        if self.aai_encoding == 'pcm_s16le':
            if audioop is None:
                raise RuntimeError('audioop no disponible para transcodificar')
            return audioop.ulaw2lin(data, 2)
        return data

    async def stt_loop(self):
        """Mantiene la sesion de AssemblyAI; reconecta hasta 2 veces si se cae."""
        reconnects = 0
        try:
            while not self.closing:
                try:
                    ws = await self.aai_open()
                except SttDown as e:
                    self.info('STT caido: %s', e)
                    break
                self.aai_ws = ws
                self.stt_ready.set()
                send_t = asyncio.ensure_future(self._aai_sender(ws))
                try:
                    await self._aai_receiver(ws)
                finally:
                    send_t.cancel()
                    await asyncio.gather(send_t, return_exceptions=True)
                if self.closing:
                    return
                reconnects += 1
                self.info('AssemblyAI se cerro inesperadamente (reconexion %d)', reconnects)
                if reconnects > 2:
                    break
                await asyncio.sleep(1)
            if not self.closing:
                try:
                    await self.say(SORRY_STT, mark='sorry')
                except Exception as e:  # noqa: BLE001
                    self.info('no pude avisar del fallo de STT: %s', e)
                self.close_after_mark = 'sorry-x'
                await asyncio.sleep(6)
                self.done.set()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            self.info('stt_loop error: %s', e)

    async def _aai_sender(self, ws):
        buf = b''
        while True:
            frame = await self.audio_q.get()
            buf += frame
            if len(buf) >= AAI_MIN_BYTES:
                try:
                    await ws.send(self._aai_payload(buf))
                except websockets.exceptions.ConnectionClosed:
                    return
                buf = b''

    async def _aai_receiver(self, ws):
        try:
            async for raw in ws:
                if isinstance(raw, bytes):
                    continue
                try:
                    m = json.loads(raw)
                except ValueError:
                    continue
                ty = m.get('type')
                self.aai_types[ty] = self.aai_types.get(ty, 0) + 1
                if ty == 'SpeechStarted':
                    if self.playing or self.pending_marks:
                        await self.barge_in('SpeechStarted')
                elif ty == 'Turn':
                    text = m.get('transcript') or ''
                    order = m.get('turn_order')
                    if not m.get('end_of_turn'):
                        k = text_key(text)
                        if k != self.partial_key:
                            self.partial_key = k
                            self.partial_changed = time.monotonic()
                        self.partial_text = text
                        sp = self.spec
                        if sp is not None and k != sp['key']:
                            self.spec = None
                            await self._drop_spec(sp, 'el usuario siguio: "%s"' % text[:60])
                    if m.get('end_of_turn'):
                        key = (order, 'final')
                        if text.strip() and key != self.last_turn_order:
                            self.last_turn_order = key
                            await self.on_end_of_turn(text)
                    elif (self.playing or self.pending_marks) and len(text.split()) >= 2 \
                            and order != (self.last_turn_order or (None,))[0]:
                        # respaldo si el proveedor no emite SpeechStarted
                        await self.barge_in('Turn parcial')
                elif ty == 'Termination':
                    return
                elif ty not in (None, 'Begin') and 'error' in str(ty).lower():
                    self.info('AssemblyAI error: %s', str(m)[:200])
        except websockets.exceptions.ConnectionClosed as e:
            code = getattr(e, 'code', None) or getattr(getattr(e, 'rcvd', None), 'code', None)
            self.info('AssemblyAI desconectado (%s)', code)

    async def aai_close(self):
        ws = self.aai_ws
        if ws is None:
            return
        try:
            await ws.send(json.dumps({'type': 'Terminate'}))
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline:
                raw = await asyncio.wait_for(ws.recv(), max(0.1, deadline - time.monotonic()))
                if isinstance(raw, str) and json.loads(raw).get('type') == 'Termination':
                    break
        except Exception:  # noqa: BLE001
            pass
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass

    # ---- limite de tiempo
    async def time_limit(self):
        await asyncio.sleep(self.max_seconds)
        self.info('limite de %ds alcanzado: despedida y corte', self.max_seconds)
        self.closing = True
        t = self.resp_task
        if t is not None and not t.done():
            t.cancel()
            await asyncio.gather(t, return_exceptions=True)
        try:
            self.messages.append({'role': 'assistant', 'content': 'Despedida por límite de tiempo'})
            name = await self.say(FAREWELL_LIMIT, mark='limit')
            self.close_after_mark = name
            await asyncio.sleep(12)  # tope por si Twilio no devuelve la marca
        except Exception as e:  # noqa: BLE001
            self.info('error en despedida: %s', e)
        self.done.set()

    # ---- eventos de Twilio
    async def on_start(self, msg):
        st = msg.get('start', {})
        self.stream_sid = st.get('streamSid') or msg.get('streamSid')
        self.call_sid = st.get('callSid', 'unknown')
        params = st.get('customParameters', {}) or {}
        self.caller = params.get('caller', '')
        self.info('start streamSid=%s caller=%s', self.stream_sid, self.caller)
        if not caller_allowed(self.caller):
            self.info('llamador no permitido: %s', self.caller)
            return False
        self.http = httpx.AsyncClient(limits=httpx.Limits(keepalive_expiry=120.0))
        self.tasks.append(asyncio.ensure_future(self.warm_groq()))
        if os.getenv('NIX_STREAMS_RECORD', '1') == '1':
            asyncio.get_event_loop().run_in_executor(None, self._start_recording)
        if EL_WS_ON:
            self._el_ensure()
        if FILLER_MS:
            self.tasks.append(asyncio.ensure_future(self.load_fillers()))
        self.tasks.append(asyncio.ensure_future(self.stt_loop()))
        self.tasks.append(asyncio.ensure_future(self.time_limit()))
        self.tasks.append(asyncio.ensure_future(self.greet()))
        return True

    async def warm_groq(self):
        """Abre la conexion TLS con Groq antes del primer turno (y la mantiene viva con un ping barato)."""
        try:
            while not self.closing:
                t0 = time.monotonic()
                await self.http.get('https://api.groq.com/openai/v1/models',
                                    headers={'Authorization': 'Bearer %s' % self.keys['groq']}, timeout=10.0)
                if not getattr(self, '_groq_warm', False):
                    self._groq_warm = True
                    self.info('Groq precalentado (%d ms)', int((time.monotonic() - t0) * 1000))
                await asyncio.sleep(20)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            self.info('warm Groq: %s', str(e)[:80])

    async def greet(self):
        try:
            await self.say(GREETING, mark='greet')
            self.info('saludo enviado')
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            self.info('error en saludo: %s', e)

    def on_media(self, msg):
        media = msg.get('media', {})
        if media.get('track', 'inbound') != 'inbound':
            return
        try:
            data = base64.b64decode(media.get('payload', ''))
        except Exception:  # noqa: BLE001
            return
        if audioop is not None and data:
            try:
                voiced = audioop.rms(audioop.ulaw2lin(data, 2), 2) > VAD_RMS
            except Exception:  # noqa: BLE001
                voiced = False
            if voiced:
                now = time.monotonic()
                if not self.in_voice and (self.t_last_voice is None or now - self.t_last_voice > 0.6):
                    self.t_voice_start = now
                self.in_voice = True
                self.t_last_voice = now
            else:
                self.in_voice = False
                self.maybe_speculate()
        if self.audio_q.full():
            try:
                self.audio_q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        self.audio_q.put_nowait(data)

    def on_mark(self, msg):
        name = msg.get('mark', {}).get('name')
        self.pending_marks.discard(name)
        if not self.pending_marks and (self.resp_task is None or self.resp_task.done()):
            self.playing = False
        if name and name == self.close_after_mark:
            self.info('marca de cierre recibida: colgando')
            self.done.set()

    async def cleanup(self):
        self.closing = True
        for t in self.tasks + ([self.resp_task] if self.resp_task else []):
            if not t.done():
                t.cancel()
        await asyncio.gather(*[t for t in self.tasks if t], return_exceptions=True)
        if self.resp_task:
            await asyncio.gather(self.resp_task, return_exceptions=True)
        for t in (self.filler_t, self.el_reader_t):
            if t is not None and not t.done():
                t.cancel()
        if self.spec is not None:
            sp, self.spec = self.spec, None
            sp['task'].cancel()
        if self.el_ws is not None:
            try:
                await self.el_ws.close()
            except Exception:  # noqa: BLE001
                pass
        await self.aai_close()
        if self.http is not None:
            try:
                await self.http.aclose()
            except Exception:  # noqa: BLE001
                pass
        self.save_transcript()
        self.info('especulacion: %d aciertos, %d descartes', self.n_spec_hit, self.n_spec_miss)
        self.info('mensajes AssemblyAI por tipo: %s', self.aai_types)
        self.info('llamada terminada (%d s, %d turnos)', int(time.monotonic() - self.t_start), self.turn_n)


@router.websocket('/voice/streams/ws')
async def streams_ws(ws: WebSocket):
    await ws.accept()
    s = Session(ws)
    recv_t = None
    try:
        async def reader():
            while True:
                raw = await ws.receive_text()
                msg = json.loads(raw)
                ev = msg.get('event')
                if ev == 'connected':
                    log.info('connected (twilio)')
                elif ev == 'start':
                    if not await s.on_start(msg):
                        return
                elif ev == 'media':
                    s.on_media(msg)
                elif ev == 'mark':
                    s.on_mark(msg)
                elif ev == 'stop':
                    s.info('stop')
                    return
        recv_t = asyncio.ensure_future(reader())
        done_t = asyncio.ensure_future(s.done.wait())
        await asyncio.wait([recv_t, done_t], return_when=asyncio.FIRST_COMPLETED)
        done_t.cancel()
        if recv_t.done() and recv_t.exception() is not None:
            exc = recv_t.exception()
            if not isinstance(exc, WebSocketDisconnect):
                s.info('error en lector: %r', exc)
    except Exception as e:  # noqa: BLE001
        log.info('error en conexion: %r', e)
    finally:
        if recv_t is not None and not recv_t.done():
            recv_t.cancel()
        try:
            await s.cleanup()
        except Exception as e:  # noqa: BLE001
            log.info('error en limpieza: %r', e)
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass
