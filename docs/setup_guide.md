# Nix Voice System - Setup Guide

## 🎯 Overview

Este sistema permite a Nix hacer y recibir llamadas telefónicas con voz en tiempo real.

## 📋 Requisitos Previos

1. **Python 3.9+** ✅ (instalado)
2. **Cuenta Twilio** con número telefónico
3. **Cuenta Deepgram** para STT
4. **Cuenta ElevenLabs** para TTS
5. **URL pública** (ngrok o similar) para webhooks

## 🔧 Configuración

### 1. Variables de Entorno

Copia el template y configura tus credenciales:

```bash
cd nix-voice-system/config
cp .env.example .env
nano .env  # o tu editor preferido
```

### 2. Twilio Setup

1. Crea cuenta en [twilio.com](https://www.twilio.com)
2. Compra un número telefónico (~$1/mes)
3. Obtén Account SID y Auth Token del dashboard
4. Configura los webhooks del número:
   - Voice webhook: `https://tu-url.ngrok.io/webhook/incoming-call`
   - Status callback: `https://tu-url.ngrok.io/webhook/call-status`

### 3. Deepgram Setup

1. Crea cuenta en [deepgram.com](https://deepgram.com)
2. Genera API key
3. Free tier: $200 de crédito inicial

### 4. ElevenLabs Setup

1. Crea cuenta en [elevenlabs.io](https://elevenlabs.io)
2. Genera API key
3. (Opcional) Clona una voz personalizada para Nix

### 5. Exponer servidor (ngrok)

```bash
# Instalar ngrok si no lo tienes
brew install ngrok

# Exponer el puerto
ngrok http 8080
```

Copia la URL HTTPS (ej: `https://abc123.ngrok.io`) al `.env`

## 🚀 Ejecución

```bash
cd nix-voice-system/src
python3 main.py
```

## 📞 Uso

### Recibir llamadas
Simplemente llama al número Twilio configurado.

### Hacer llamadas (API)
```bash
curl -X POST "http://localhost:8080/api/make-call" \
  -H "Content-Type: application/json" \
  -d '{"to": "+51999999999", "message": "Hola, soy Nix"}'
```

### Ver llamadas activas
```bash
curl "http://localhost:8080/api/calls"
```

### Colgar llamada
```bash
curl -X POST "http://localhost:8080/api/hangup?call_sid=CAXXXXX"
```

## 🔊 Clonar Voz para Nix

Para darle a Nix una voz única:

1. Graba 1-2 minutos de audio claro en español
2. Sube a ElevenLabs > Voices > Add Voice > Instant Voice Cloning
3. Copia el Voice ID al `.env`

## 🐛 Troubleshooting

### "Connection refused" en webhooks
- Verifica que ngrok esté corriendo
- Verifica que la URL en Twilio coincida con ngrok

### Audio cortado o delay alto
- Reduce la calidad de TTS si es necesario
- Verifica latencia de red

### No transcribe el español
- Verifica que `STT_LANGUAGE=es` en settings

## 💰 Costos Estimados

| Servicio | Costo |
|----------|-------|
| Twilio número | ~$1/mes |
| Twilio minutos | ~$0.01/min |
| Deepgram | ~$0.0043/min |
| ElevenLabs | ~$5-22/mes |
| **Total** | **~$10-30/mes + uso** |

---

Documentación creada por Nix 🥧
