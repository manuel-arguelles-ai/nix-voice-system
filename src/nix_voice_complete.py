#!/usr/bin/env python3
"""
🥧 Nix Voice System - Integración Completa v2.1
Claude + Deepgram + ElevenLabs + Twilio

Restricciones:
- Llamadas máximo 3 minutos
- Solo atiende llamadas de los números en ALLOWED_CALLERS
"""

import hmac
import os
import asyncio
import json
import time
from datetime import datetime
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from twilio.twiml.voice_response import VoiceResponse
from twilio.rest import Client
from dotenv import load_dotenv
import httpx
import builtins

_print = builtins.print
def print(*a, **k):  # noqa: A001 - prefija cada traza con hora (ms) para medir latencias
    _print(datetime.now().strftime('%H:%M:%S.%f')[:-3], *a, **k)

# Cargar configuración
PROJECT_DIR = os.getenv('NIX_PROJECT_DIR') or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRANSCRIPT_DIR = os.getenv('NIX_STREAMS_TRANSCRIPT_DIR') or os.path.join(PROJECT_DIR, 'transcripts')
load_dotenv(os.getenv('NIX_ENV_FILE', os.path.join(PROJECT_DIR, 'config', '.env')))

app = FastAPI(title="Nix Voice System - Complete", version="2.1.0")


def require_admin(request: Request):
    """Rutas administrativas: exigen `Authorization: Bearer <ADMIN_TOKEN>`.

    Falla cerrado: si ADMIN_TOKEN no esta configurado, ninguna peticion pasa.
    """
    token = os.getenv('ADMIN_TOKEN', '')
    sent = request.headers.get('authorization', '')
    ok = bool(token) and hmac.compare_digest(sent.encode('utf-8'), f"Bearer {token}".encode('utf-8'))
    if not ok:
        raise HTTPException(status_code=401, detail="unauthorized")


# Prototipo Media Streams (AssemblyAI -> Groq -> ElevenLabs); apagado salvo NIX_STREAMS=1
if os.getenv('NIX_STREAMS', '') == '1':
    from nix_streams import router as streams_router, build_twiml as streams_build_twiml
    app.include_router(streams_router)

# Clientes
twilio_client = Client(
    os.getenv('TWILIO_ACCOUNT_SID'),
    os.getenv('TWILIO_AUTH_TOKEN')
)

# Configuración
DEEPGRAM_API_KEY = os.getenv('DEEPGRAM_API_KEY')
ELEVENLABS_API_KEY = os.getenv('ELEVENLABS_API_KEY')
ANTHROPIC_API_KEY = os.getenv('ANTHROPIC_API_KEY', '')
GROQ_MODEL = os.getenv('GROQ_MODEL', 'openai/gpt-oss-120b')
GROQ_API_KEY = os.getenv('GROQ_API_KEY', '')
# Registro opcional de llamadas en una herramienta externa. Apagado salvo que NOITON_TOOLS_DIR
# apunte a una carpeta con el módulo `noiton_client`; sin esa variable no se hace nada.
NOITON_TOOLS_DIR = os.getenv('NOITON_TOOLS_DIR', '')
NOITON_CALLS_DB_ID = os.getenv('NOITON_CALLS_DB_ID', '')

# Parámetros de reconocimiento de voz (ajustables por .env sin tocar código)
SPEECH_TIMEOUT = os.getenv('SPEECH_TIMEOUT', '1')
SPEECH_MODEL = os.getenv('SPEECH_MODEL', 'phone_call')
SPEECH_ENHANCED = os.getenv('SPEECH_ENHANCED', 'true').lower() == 'true'
SPEECH_HINTS = os.getenv('SPEECH_HINTS', 'Nix')

def gather_kwargs():
    return dict(
        input="speech", action="/voice/respond", method="POST",
        language="es-PE", speech_timeout=SPEECH_TIMEOUT, timeout=10,
        speech_model=SPEECH_MODEL, enhanced=SPEECH_ENHANCED, hints=SPEECH_HINTS,
    )

# Restricciones
MAX_CALL_DURATION_SECONDS = 300  # 5 minutos
ALLOWED_CALLERS = os.getenv('ALLOWED_CALLERS', '').split(',')  # e.g. +51XXXXXXXXX

# Voz de ElevenLabs
ELEVENLABS_VOICE_ID = os.getenv('ELEVENLABS_VOICE_ID', 'YOUR_ELEVENLABS_VOICE_ID')

# Sistema de conversación - SIN EMOJIS
SYSTEM_PROMPT = """Eres Nix, una asistente de inteligencia artificial con personalidad.

Datos sobre ti:
- Eres un asistente de voz de ejemplo que corre en un servidor propio
- Tu creador es tu dueño, el usuario que te configuró
- Eres sarcástica pero eficiente
- Hablas español de forma natural y casual

IMPORTANTE: NO uses emojis en tus respuestas porque suenan raro en las llamadas telefónicas.

Mantén respuestas MUY CORTAS: 1 o 2 oraciones, máximo unas 20 palabras en total, porque es una llamada telefónica.
Sé natural, como hablando con un amigo. Usa muletillas ocasionales como "mira", "oye", "bueno".
"""

conversations = {}
call_recording_started = set()

def start_dual_recording(call_sid: str):
    try:
        rec = twilio_client.calls(call_sid).recordings.create(recording_channels='dual')
        print(f"🎙️ Grabación dual iniciada: {rec.sid}")
    except Exception as e:
        print(f"Error iniciando grabación: {e}")
call_transcripts = {}
call_start_times = {}  # Para controlar duración
call_context = {}  # Contexto especial por llamada (apodos, etc)

def save_transcript(call_sid: str):
    """Guarda la transcripción de una llamada"""
    if call_sid in call_transcripts:
        filename = os.path.join(TRANSCRIPT_DIR, f"{call_sid}.json")
        os.makedirs(os.path.dirname(filename), exist_ok=True)
        with open(filename, 'w') as f:
            json.dump({
                "call_sid": call_sid,
                "timestamp": datetime.now().isoformat(),
                "messages": call_transcripts[call_sid]
            }, f, indent=2, ensure_ascii=False)
        print(f"💾 Transcripción guardada: {filename}")

async def get_recording_url(call_sid: str) -> str:
    """Obtiene la URL de la grabación de una llamada"""
    try:
        recordings = twilio_client.recordings.list(call_sid=call_sid, limit=1)
        if recordings:
            rec = recordings[0]
            # URL con autenticación básica embebida para acceso directo
            return f"https://api.twilio.com/2010-04-01/Accounts/{os.getenv('TWILIO_ACCOUNT_SID')}/Recordings/{rec.sid}.mp3"
        return ""
    except Exception as e:
        print(f"Error obteniendo grabación: {e}")
        return ""

def _noiton_crear_llamada(titulo: str, props: dict):
    """Crea la fila en la herramienta externa (síncrono; se invoca en un executor).
    Solo se llama si NOITON_TOOLS_DIR está definida."""
    import sys
    if NOITON_TOOLS_DIR not in sys.path:
        sys.path.insert(0, NOITON_TOOLS_DIR)
    from noiton_client import Noiton
    return Noiton().crear_fila(NOITON_CALLS_DB_ID, titulo, props)


def _noiton_token_disponible() -> bool:
    """El cliente manda 'Bearer <token>'; con el token vacío la fila se perdería en silencio.
    NOITON_TOKEN_FILE debe apuntar al archivo del token. Sin integración activa no aplica."""
    ruta = os.getenv('NOITON_TOKEN_FILE', '')
    if not ruta:
        return False
    try:
        with open(ruta) as f:
            return bool(f.read().strip())
    except OSError:
        return False

async def save_to_noiton(call_sid: str, call_data: dict):
    """Guarda el registro de llamada en la herramienta externa (opcional, apagado por defecto)"""
    if not NOITON_TOOLS_DIR:
        return
    messages = call_transcripts.get(call_sid, [])
    num_messages = len(messages)
    
    transcript_summary = ""
    for msg in messages:
        role = "Usuario" if msg["role"] == "user" else "Nix"
        content = msg["content"][:100] + "..." if len(msg["content"]) > 100 else msg["content"]
        transcript_summary += f"{role}: {content} | "
    transcript_summary = transcript_summary[:1900]
    
    # Obtener URL de la grabación
    recording_url = await asyncio.get_event_loop().run_in_executor(
        None, lambda: get_recording_url_sync(call_sid)
    )
    
    # Calcular costos
    duration_sec = int(call_data.get("duration", 0))
    to_number = call_data.get("to", "")
    has_recording = bool(recording_url)
    costs = calculate_call_costs(duration_sec, num_messages, to_number, has_recording)
    
    props = {
        "Call SID": call_sid,
        "Fecha": datetime.now().isoformat(),
        "Duración (seg)": int(call_data.get("duration", 0)),
        "De": call_data.get("from", ""),
        "A": call_data.get("to", ""),
        "Estado": call_data.get("status", "completed"),
        "Mensajes": num_messages,
        "Transcripción": transcript_summary,
        "Costo Twilio ($)": costs["twilio"],
        "Costo Deepgram ($)": costs["deepgram"],
        "Costo ElevenLabs ($)": costs["elevenlabs"],
        "Costo Claude ($)": costs["claude"],
        "Costo Total ($)": costs["total"],
    }
    if recording_url:
        props["Audio"] = recording_url
    titulo = f"Llamada {call_data.get('to', call_sid[:8])}"
    try:
        await asyncio.get_event_loop().run_in_executor(
            None, lambda: _noiton_crear_llamada(titulo, props)
        )
        print(f"📝 Registro externo guardado: {call_sid} (audio: {'sí' if recording_url else 'no'})")
    except Exception as e:
        print(f"❌ Error guardando el registro externo: {e}")

# Tarifas por servicio (USD)
COST_TWILIO_PERU_PER_MIN = 0.14
COST_TWILIO_US_PER_MIN = 0.014
COST_TWILIO_RECORDING_PER_MIN = 0.0085
COST_DEEPGRAM_PER_MIN = 0.0043
COST_ELEVENLABS_PER_CHAR = 0.00018
COST_CLAUDE_PER_1K_TOKENS = 0.01

def calculate_call_costs(duration_sec: int, num_messages: int, to_number: str, has_recording: bool) -> dict:
    """Calcula los costos desglosados de una llamada"""
    duration_min = duration_sec / 60
    
    # Twilio: depende del destino
    if to_number.startswith("+51"):  # Perú
        twilio_cost = duration_min * COST_TWILIO_PERU_PER_MIN
    else:
        twilio_cost = duration_min * COST_TWILIO_US_PER_MIN
    
    if has_recording:
        twilio_cost += duration_min * COST_TWILIO_RECORDING_PER_MIN
    
    # Deepgram: todo el audio de entrada
    deepgram_cost = duration_min * COST_DEEPGRAM_PER_MIN
    
    # ElevenLabs: estimado ~80 chars por respuesta de Nix
    nix_messages = num_messages // 2
    chars_tts = nix_messages * 80
    elevenlabs_cost = chars_tts * COST_ELEVENLABS_PER_CHAR
    
    # Claude: estimado ~200 tokens por intercambio
    tokens = num_messages * 200
    claude_cost = (tokens / 1000) * COST_CLAUDE_PER_1K_TOKENS
    
    total_cost = twilio_cost + deepgram_cost + elevenlabs_cost + claude_cost
    
    return {
        "twilio": round(twilio_cost, 4),
        "deepgram": round(deepgram_cost, 4),
        "elevenlabs": round(elevenlabs_cost, 4),
        "claude": round(claude_cost, 4),
        "total": round(total_cost, 4)
    }

def get_recording_url_sync(call_sid: str) -> str:
    """Versión síncrona para obtener URL de grabación"""
    try:
        # Esperar un poco para que la grabación esté disponible
        time.sleep(2)
        recordings = twilio_client.recordings.list(call_sid=call_sid, limit=1)
        if recordings:
            rec = recordings[0]
            return f"https://api.twilio.com/2010-04-01/Accounts/{os.getenv('TWILIO_ACCOUNT_SID')}/Recordings/{rec.sid}.mp3"
        return ""
    except Exception as e:
        print(f"Error obteniendo grabación: {e}")
        return ""

async def get_claude_response(user_message: str, call_sid: str) -> str:
    """Obtiene respuesta de Claude"""
    
    if call_sid not in conversations:
        conversations[call_sid] = []
    
    conversations[call_sid].append({"role": "user", "content": user_message})
    history = conversations[call_sid][-10:]
    
    # Agregar contexto especial si existe
    system = SYSTEM_PROMPT
    if call_sid in call_context:
        system += f"\n\nContexto especial para esta llamada:\n{call_context[call_sid]}"
    
    try:
        async with httpx.AsyncClient() as client:
            # Groq (API compatible con OpenAI): el system va como primer mensaje
            response = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {GROQ_API_KEY}",
                    "content-type": "application/json"
                },
                json={
                    "model": GROQ_MODEL,
                    "max_tokens": 400,  # el razonamiento cuenta dentro del tope
                    "reasoning_effort": "low",  # baja latencia en llamadas
                    "messages": [{"role": "system", "content": system}] + history
                },
                timeout=30.0
            )

            if response.status_code == 200:
                data = response.json()
                assistant_message = (data['choices'][0]['message'].get('content') or '').strip()
                if not assistant_message:
                    print(f"Respuesta vacía de Groq: {data['choices'][0].get('finish_reason')}")
                    return "Perdón, no te entendí bien. Puedes repetir?"
                conversations[call_sid].append({"role": "assistant", "content": assistant_message})
                return assistant_message
            else:
                print(f"Error Groq: {response.status_code} - {response.text}")
                return "Ups, tuve un problemita técnico. Puedes repetir?"
    except Exception as e:
        print(f"Error llamando a Claude: {e}")
        return "Perdón, no pude procesar eso. Intentamos de nuevo?"

def check_call_duration(call_sid: str) -> bool:
    """Verifica si la llamada excedió el tiempo máximo"""
    if call_sid in call_start_times:
        elapsed = time.time() - call_start_times[call_sid]
        return elapsed >= MAX_CALL_DURATION_SECONDS
    return False

def get_remaining_time(call_sid: str) -> int:
    """Retorna segundos restantes de llamada"""
    if call_sid in call_start_times:
        elapsed = time.time() - call_start_times[call_sid]
        return max(0, int(MAX_CALL_DURATION_SECONDS - elapsed))
    return MAX_CALL_DURATION_SECONDS

@app.get("/")
async def root():
    return {
        "status": "Nix Voice System v2.1 - Con restricciones",
        "max_duration": f"{MAX_CALL_DURATION_SECONDS}s",
    }


@app.get("/healthz")
async def healthz():
    """Sonda para el healthcheck del contenedor. No revela claves ni números."""
    from nix_streams import load_keys
    return {
        "status": "ok",
        "streams": os.getenv('NIX_STREAMS', '') == '1',
        "keys": {k: bool(v) for k, v in load_keys().items()},
    }

@app.post("/voice/incoming")
async def handle_incoming_call(request: Request):
    """Maneja llamadas entrantes - SOLO de números permitidos"""
    form_data = await request.form()
    caller = form_data.get('From', 'Unknown')
    call_sid = form_data.get('CallSid', 'unknown')
    
    print(f"📞 Llamada entrante de: {caller} (SID: {call_sid})")
    
    response = VoiceResponse()
    
    # Verificar si el llamador está permitido
    if caller not in ALLOWED_CALLERS:
        print(f"🚫 Llamada rechazada de: {caller}")
        response.say(
            "Lo siento, este número no está autorizado para llamar a Nix. Hasta luego.",
            voice="Polly.Mia-Neural",
            language="es-MX"
        )
        response.hangup()
        return Response(content=str(response), media_type="application/xml")
    
    if os.getenv('NIX_STREAMS', '') == '1':
        host = (os.getenv('NIX_STREAMS_PUBLIC_HOST')
                or request.headers.get('x-forwarded-host')
                or request.headers.get('host', 'localhost'))
        print(f"🎙️ Media Streams → host {host}")
        return Response(content=streams_build_twiml(host, caller), media_type="application/xml")

    # Registrar inicio de llamada
    call_start_times[call_sid] = time.time()

    # Grabación en 2 canales (Nix / persona) para medir pausas reales; solo en la 1.ª entrada
    if call_sid not in call_recording_started:
        call_recording_started.add(call_sid)
        asyncio.get_event_loop().run_in_executor(None, start_dual_recording, call_sid)
    
    response.say(
        "Hola! Soy Nix, tu asistente de voz. En qué te puedo ayudar?",
        voice="Polly.Mia-Neural",
        language="es-MX"
    )
    
    response.gather(**gather_kwargs())
    
    response.say("Sigues ahí? No te escuché.", voice="Polly.Mia-Neural", language="es-MX")
    response.redirect("/voice/incoming")
    
    return Response(content=str(response), media_type="application/xml")

@app.post("/voice/respond")
async def respond_with_ai(request: Request):
    """Procesa el speech y responde con Claude"""
    form_data = await request.form()
    speech_result = form_data.get('SpeechResult', '')
    call_sid = form_data.get('CallSid', 'unknown')
    
    print(f"🎤 Usuario dijo: {speech_result}")
    
    # Guardar en transcripción
    if call_sid not in call_transcripts:
        call_transcripts[call_sid] = []
    call_transcripts[call_sid].append({"role": "user", "content": speech_result})
    
    response = VoiceResponse()
    
    # Verificar duración de llamada
    if check_call_duration(call_sid):
        print(f"⏰ Llamada {call_sid} excedió el tiempo máximo")
        response.say(
            "Oye, ya llevamos un buen rato hablando y tengo que controlar los minutos. "
            "Fue un gusto charlar contigo, hablamos después. Chao!",
            voice="Polly.Mia-Neural",
            language="es-MX"
        )
        call_transcripts[call_sid].append({"role": "assistant", "content": "Despedida por límite de tiempo"})
        response.hangup()
        return Response(content=str(response), media_type="application/xml")
    
    if speech_result:
        _t0 = time.time()
        ai_response = await get_claude_response(speech_result, call_sid)
        print(f"⏱ Groq: {int((time.time()-_t0)*1000)} ms")
        print(f"🤖 Nix responde: {ai_response}")
        
        call_transcripts[call_sid].append({"role": "assistant", "content": ai_response})
        
        # Verificar despedidas
        despedidas = ['adiós', 'adios', 'chao', 'bye', 'hasta luego', 'nos vemos', 'corta']
        if any(d in speech_result.lower() for d in despedidas):
            response.say(ai_response, voice="Polly.Mia-Neural", language="es-MX")
            response.hangup()
            return Response(content=str(response), media_type="application/xml")
        
        response.say(ai_response, voice="Polly.Mia-Neural", language="es-MX")
        
        response.gather(**gather_kwargs())
        
        response.say("Algo más?", voice="Polly.Mia-Neural", language="es-MX")
        response.redirect("/voice/incoming")
    else:
        response.say("No te escuché bien. Puedes repetir?", voice="Polly.Mia-Neural", language="es-MX")
        response.redirect("/voice/incoming")
    
    return Response(content=str(response), media_type="application/xml")

@app.get("/call/{phone_number}", dependencies=[Depends(require_admin)])
async def make_outgoing_call(phone_number: str, context: str = None):
    """Hacer una llamada saliente"""
    try:
        if not phone_number.startswith('+'):
            phone_number = f"+{phone_number}"
        
        ngrok_url = open('/tmp/ngrok_url.txt').read().strip()
        
        call = twilio_client.calls.create(
            to=phone_number,
            from_=os.getenv('TWILIO_PHONE_NUMBER'),
            url=f"{ngrok_url}/voice/outgoing",
            status_callback=f"{ngrok_url}/voice/status",
            record=True
        )
        
        # Guardar contexto especial si existe
        if context:
            call_context[call.sid] = context
        
        # Registrar inicio de llamada
        call_start_times[call.sid] = time.time()
        
        print(f"📞 Llamando a {phone_number}...")
        return {"status": "calling", "call_sid": call.sid, "to": phone_number}
    except Exception as e:
        return {"status": "error", "message": str(e)}

@app.post("/voice/outgoing")
async def handle_outgoing_call(request: Request):
    """Maneja llamadas salientes"""
    form_data = await request.form()
    call_sid = form_data.get('CallSid', 'unknown')
    
    # Registrar inicio si no existe
    if call_sid not in call_start_times:
        call_start_times[call_sid] = time.time()
    
    response = VoiceResponse()
    
    response.say(
        "Hola! Soy Nix, una asistente de inteligencia artificial. Te llamo para charlar un rato. Cómo estás?",
        voice="Polly.Mia-Neural",
        language="es-MX"
    )
    
    response.gather(**gather_kwargs())
    
    response.say("Hola? Me escuchas?", voice="Polly.Mia-Neural", language="es-MX")
    response.redirect("/voice/outgoing")
    
    return Response(content=str(response), media_type="application/xml")

# Variable global para almacenar datos del webinar
webinar_attendees = {}

@app.get("/call-webinar/{phone_number}/{nombre}", dependencies=[Depends(require_admin)])
async def call_webinar_attendee(phone_number: str, nombre: str):
    """Llamar a un asistente del webinar con mensaje personalizado"""
    try:
        if not phone_number.startswith('+'):
            phone_number = f"+{phone_number}"
        
        ngrok_url = open('/tmp/ngrok_url.txt').read().strip()
        
        call = twilio_client.calls.create(
            to=phone_number,
            from_=os.getenv('TWILIO_PHONE_NUMBER'),
            url=f"{ngrok_url}/voice/webinar-outgoing?nombre={nombre}",
            status_callback=f"{ngrok_url}/voice/status",
            record=True,
            timeout=60  # Máximo 60 segundos
        )
        
        webinar_attendees[call.sid] = {"nombre": nombre, "phone": phone_number}
        call_start_times[call.sid] = time.time()
        
        print(f"📞 Webinar: Llamando a {nombre} ({phone_number})...")
        return {"status": "calling", "call_sid": call.sid, "to": phone_number, "nombre": nombre}
    except Exception as e:
        return {"status": "error", "message": str(e)}

@app.post("/voice/webinar-outgoing")
async def handle_webinar_call(request: Request):
    """Maneja llamadas del webinar con guion específico"""
    form_data = await request.form()
    call_sid = form_data.get('CallSid', 'unknown')
    nombre = request.query_params.get('nombre', 'amigo')
    
    if call_sid not in call_start_times:
        call_start_times[call_sid] = time.time()
    
    response = VoiceResponse()
    
    # Mensaje del webinar
    response.say(
        f"Hola {nombre}! Soy Nix, una inteligencia artificial. Gracias por registrarte al webinar. Tienes algún mensaje para el presentador?",
        voice="Polly.Mia-Neural",
        language="es-MX"
    )
    
    # Escuchar respuesta (máx 15 segundos)
    response.gather(
        input="speech",
        action="/voice/webinar-respond",
        method="POST",
        language="es-PE",
        speech_timeout="auto",
        timeout=15
    )
    
    # Si no responde
    response.say("No te preocupes si no tienes mensaje. Gracias por participar en el webinar! Hasta pronto!", voice="Polly.Mia-Neural", language="es-MX")
    response.hangup()
    
    return Response(content=str(response), media_type="application/xml")

@app.post("/voice/webinar-respond")
async def handle_webinar_response(request: Request):
    """Procesa respuesta del asistente del webinar y se despide"""
    form_data = await request.form()
    call_sid = form_data.get('CallSid', 'unknown')
    speech_result = form_data.get('SpeechResult', '')
    
    print(f"🎤 Webinar - Mensaje del asistente: {speech_result}")
    
    # Guardar en transcript
    if call_sid not in call_transcripts:
        call_transcripts[call_sid] = []
    call_transcripts[call_sid].append({"role": "user", "content": speech_result})
    
    response = VoiceResponse()
    
    # Despedida
    response.say(
        "Perfecto! Le haré llegar tu mensaje al presentador. Gracias por participar en el webinar! Que tengas un excelente día. Hasta pronto!",
        voice="Polly.Mia-Neural",
        language="es-MX"
    )
    response.hangup()
    
    return Response(content=str(response), media_type="application/xml")

# Almacén para llamadas personalizadas
custom_call_data = {}

@app.get("/call-custom/{phone_number}/{nombre}", dependencies=[Depends(require_admin)])
async def make_custom_call(phone_number: str, nombre: str, mensaje: str = None, contexto: str = None):
    """Hacer una llamada personalizada con mensaje inicial y contexto específico"""
    try:
        if not phone_number.startswith('+'):
            phone_number = f"+{phone_number}"
        
        ngrok_url = open('/tmp/ngrok_url.txt').read().strip()
        
        call = twilio_client.calls.create(
            to=phone_number,
            from_=os.getenv('TWILIO_PHONE_NUMBER'),
            url=f"{ngrok_url}/voice/custom-outgoing?nombre={nombre}",
            status_callback=f"{ngrok_url}/voice/status",
            record=True,
            timeout=60
        )
        
        # Guardar datos de la llamada personalizada
        custom_call_data[call.sid] = {
            "nombre": nombre,
            "mensaje_inicial": mensaje or f"Hola {nombre}! Soy Nix, una asistente de inteligencia artificial.",
            "contexto": contexto or ""
        }
        
        if contexto:
            call_context[call.sid] = contexto
        
        call_start_times[call.sid] = time.time()
        
        print(f"📞 Custom: Llamando a {nombre} ({phone_number})...")
        return {"status": "calling", "call_sid": call.sid, "to": phone_number, "nombre": nombre}
    except Exception as e:
        return {"status": "error", "message": str(e)}

@app.post("/voice/custom-outgoing")
async def handle_custom_call(request: Request):
    """Maneja llamadas personalizadas con mensaje específico"""
    form_data = await request.form()
    call_sid = form_data.get('CallSid', 'unknown')
    nombre = request.query_params.get('nombre', 'amigo')
    
    if call_sid not in call_start_times:
        call_start_times[call_sid] = time.time()
    
    # Obtener mensaje personalizado o usar default
    data = custom_call_data.get(call_sid, {})
    mensaje_inicial = data.get("mensaje_inicial", f"Hola {nombre}! Soy Nix, una asistente de inteligencia artificial.")
    
    response = VoiceResponse()
    
    response.say(
        mensaje_inicial,
        voice="Polly.Mia-Neural",
        language="es-MX"
    )
    
    response.gather(
        input="speech",
        action="/voice/respond",
        method="POST",
        language="es-PE",
        speech_timeout="auto",
        timeout=15
    )
    
    response.say("Hola? Me escuchas?", voice="Polly.Mia-Neural", language="es-MX")
    response.redirect(f"/voice/custom-outgoing?nombre={nombre}")
    
    return Response(content=str(response), media_type="application/xml")

@app.get("/call-owner", dependencies=[Depends(require_admin)])
async def call_owner():
    """Llamar al dueño del sistema (OWNER_PHONE_NUMBER)"""
    return await make_outgoing_call(os.getenv('OWNER_PHONE_NUMBER'))

@app.post("/voice/status")
async def call_status(request: Request):
    """Callback de status"""
    form_data = await request.form()
    status = form_data.get('CallStatus', 'unknown')
    call_sid = form_data.get('CallSid', 'unknown')
    duration = form_data.get('CallDuration', '0')
    from_number = form_data.get('From', '')
    to_number = form_data.get('To', '')
    
    print(f"📊 Llamada {call_sid}: {status} (duración: {duration}s)")
    
    if status in ['completed', 'failed', 'busy', 'no-answer']:
        save_transcript(call_sid)
        
        call_data = {
            "status": status,
            "duration": duration,
            "from": from_number,
            "to": to_number
        }
        await save_to_noiton(call_sid, call_data)
        
        # Limpiar memoria
        for d in [conversations, call_transcripts, call_start_times, call_context]:
            if call_sid in d:
                del d[call_sid]
    
    return {"status": "ok"}

@app.get("/recordings/{call_sid}", dependencies=[Depends(require_admin)])
async def get_recordings(call_sid: str):
    """Obtener grabaciones de una llamada"""
    try:
        recordings = twilio_client.recordings.list(call_sid=call_sid)
        return {
            "call_sid": call_sid,
            "recordings": [
                {
                    "sid": r.sid,
                    "duration": r.duration,
                    "url": f"https://api.twilio.com{r.uri.replace('.json', '.mp3')}"
                }
                for r in recordings
            ]
        }
    except Exception as e:
        return {"error": str(e)}

@app.get("/transcripts/{call_sid}", dependencies=[Depends(require_admin)])
async def get_transcript(call_sid: str):
    """Obtener transcripción guardada"""
    filename = os.path.join(TRANSCRIPT_DIR, f"{call_sid}.json")
    if os.path.exists(filename):
        with open(filename) as f:
            return json.load(f)
    return {"error": "Transcripción no encontrada"}

@app.get("/transcripts", dependencies=[Depends(require_admin)])
async def list_transcripts():
    """Listar todas las transcripciones"""
    transcript_dir = TRANSCRIPT_DIR
    if os.path.exists(transcript_dir):
        files = os.listdir(transcript_dir)
        return {"transcripts": [f.replace('.json', '') for f in files if f.endswith('.json')]}
    return {"transcripts": []}

if __name__ == "__main__":
    import uvicorn
    if NOITON_TOOLS_DIR and not _noiton_token_disponible():
        print("AVISO: integración externa activa pero el token está vacío o ausente: las llamadas "
              "NO se registrarán. Configura NOITON_TOKEN_FILE.")
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv('SERVER_PORT', '8080')))
