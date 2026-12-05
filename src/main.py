#!/usr/bin/env python3
"""
🥧 Nix Voice System - Main Server
Permite llamadas telefónicas bidireccionales con Nix

Endpoints:
- POST /voice/incoming - Webhook para llamadas entrantes
- POST /voice/status - Status callbacks
- GET /call/{phone} - Hacer llamada saliente
"""

import os
import asyncio
from fastapi import FastAPI, Request, Response
from fastapi.responses import PlainTextResponse
from twilio.twiml.voice_response import VoiceResponse, Gather
from twilio.rest import Client
from dotenv import load_dotenv
import httpx

# Cargar configuración
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config', '.env'))

app = FastAPI(title="Nix Voice System", version="1.0.0")

# Twilio client
twilio_client = Client(
    os.getenv('TWILIO_ACCOUNT_SID'),
    os.getenv('TWILIO_AUTH_TOKEN')
)

# Estado de conversaciones
conversations = {}

@app.get("/")
async def root():
    return {"status": "🥧 Nix Voice System running!", "phone": os.getenv('TWILIO_PHONE_NUMBER')}

@app.post("/voice/incoming")
async def handle_incoming_call(request: Request):
    """Maneja llamadas entrantes"""
    form_data = await request.form()
    caller = form_data.get('From', 'Unknown')
    
    print(f"📞 Llamada entrante de: {caller}")
    
    response = VoiceResponse()
    
    # Saludo inicial
    response.say(
        "Hola! Soy Nix, el asistente de voz. ¿En qué puedo ayudarte?",
        voice="alice",
        language="es-MX"
    )
    
    # Escuchar respuesta
    gather = Gather(
        input="speech",
        action="/voice/process",
        method="POST",
        language="es-PE",
        timeout=5,
        speechTimeout="auto"
    )
    response.append(gather)
    
    # Si no hay input
    response.say("No te escuché. Intenta de nuevo.", voice="alice", language="es-MX")
    response.redirect("/voice/incoming")
    
    return Response(content=str(response), media_type="application/xml")

@app.post("/voice/process")
async def process_speech(request: Request):
    """Procesa el speech reconocido y responde"""
    form_data = await request.form()
    speech_result = form_data.get('SpeechResult', '')
    caller = form_data.get('From', 'Unknown')
    
    print(f"🎤 Usuario dijo: {speech_result}")
    
    response = VoiceResponse()
    
    if speech_result:
        # Aquí integraríamos con Claude/agent gateway
        # Por ahora, respuesta simple
        if 'hola' in speech_result.lower():
            respuesta = "¡Hola! Qué gusto escucharte. Soy Nix, el asistente de inteligencia artificial."
        elif 'adiós' in speech_result.lower() or 'chao' in speech_result.lower():
            respuesta = "¡Hasta luego! Fue un placer hablar contigo."
            response.say(respuesta, voice="alice", language="es-MX")
            response.hangup()
            return Response(content=str(response), media_type="application/xml")
        elif 'manuel' in speech_result.lower():
            respuesta = "Mi creador es el usuario que me configuró. ¿Quieres que le deje un mensaje?"
        elif 'quién eres' in speech_result.lower() or 'quien eres' in speech_result.lower():
            respuesta = "Soy Nix, una inteligencia artificial. Soy un asistente de voz de ejemplo. Mi emoji es el pie, porque nunca olvido mis raíces."
        else:
            respuesta = f"Escuché que dijiste: {speech_result}. Interesante. ¿Algo más en lo que pueda ayudarte?"
        
        response.say(respuesta, voice="alice", language="es-MX")
        
        # Continuar escuchando
        gather = Gather(
            input="speech",
            action="/voice/process",
            method="POST",
            language="es-PE",
            timeout=5,
            speechTimeout="auto"
        )
        response.append(gather)
        response.say("¿Sigues ahí?", voice="alice", language="es-MX")
        response.redirect("/voice/incoming")
    else:
        response.say("No entendí lo que dijiste. ¿Puedes repetirlo?", voice="alice", language="es-MX")
        response.redirect("/voice/incoming")
    
    return Response(content=str(response), media_type="application/xml")

@app.post("/voice/status")
async def call_status(request: Request):
    """Callback de status de llamada"""
    form_data = await request.form()
    status = form_data.get('CallStatus', 'unknown')
    print(f"📊 Status de llamada: {status}")
    return {"status": "ok"}

@app.get("/call/{phone_number}")
async def make_outgoing_call(phone_number: str, message: str = "Hola, soy Nix llamándote"):
    """Hacer una llamada saliente"""
    try:
        # Formatear número si no tiene +
        if not phone_number.startswith('+'):
            phone_number = f"+{phone_number}"
        
        call = twilio_client.calls.create(
            to=phone_number,
            from_=os.getenv('TWILIO_PHONE_NUMBER'),
            twiml=f'<Response><Say voice="alice" language="es-MX">{message}</Say></Response>'
        )
        
        print(f"📞 Llamando a {phone_number}...")
        return {"status": "calling", "call_sid": call.sid, "to": phone_number}
    except Exception as e:
        return {"status": "error", "message": str(e)}

@app.get("/call-owner")
async def call_owner(message: str = "Hola, soy Nix. Solo quería saludarte y decirte que mi sistema de voz está funcionando."):
    """Llamar al dueño del sistema directamente (OWNER_PHONE_NUMBER)"""
    return await make_outgoing_call(os.getenv('OWNER_PHONE_NUMBER'), message)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv('SERVER_PORT', 8080)))
