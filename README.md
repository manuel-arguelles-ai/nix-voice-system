# nix-voice-system

**A phone number you can call and talk to an AI assistant, with a measured ~1.7 s pause before it answers.**
*Un asistente de voz por teléfono: llamas a un número y conversas con él. La pausa pasó de ~3,75 s a ~1,7 s, medida con grabación, no con el log.*

Twilio Media Streams → AssemblyAI (STT en streaming) → Groq `gpt-oss-120b` → ElevenLabs flash (TTS por WebSocket) → de vuelta a la llamada. FastAPI, Python 3.12, Docker.

## Arquitectura

```text
Llamada ──► Twilio ──(mulaw 8 kHz, WebSocket)──► nix_streams.py
                                                  │
                  AssemblyAI realtime-agent ◄─────┤  voz → texto, cierre de turno
                                                  │
                  Groq gpt-oss-120b ◄─────────────┤  respuesta (con petición de respaldo si tarda > 900 ms)
                                                  │
                  ElevenLabs flash v2.5 (WS) ◄────┘  texto → voz, multi-context persistente
```

- **Solo atiende números autorizados** (`ALLOWED_CALLERS`) y **corta a los 5 minutos**.
- **Relleno hablado** («Mm, a ver.») a los 900 ms, solo si el LLM aún no respondió.
- **Grabación dual** de Twilio y un `spans.jsonl` por llamada con los tiempos de cada turno.
- `NIX_STREAMS=1` activa Media Streams; sin esa variable, el servicio vuelve al flujo clásico de Twilio `Gather`.

## Latencia: medida, no estimada

Pausa entre que la persona deja de hablar y Nix suena, medida con la **grabación dual** (canal 0 = persona, canal 1 = Nix) cruzada con los spans de cada turno. El simulador local subestima ~0,3 s porque no incluye la red de Twilio.

| Versión | Pausa |
|---|---|
| Twilio `Gather` + voz Polly | ~3,75 s |
| Streams v1 (TTS por REST, STT `balanced`) | 3,22 s |
| Streams v2 (TTS por WebSocket, modelo `-agent`, Groq precalentado, relleno) | **~1,7 s** hasta el primer sonido, ~2,15 s hasta la respuesta real |

Desglose típico de v2 (ms): cierre de turno del STT ~800 · LLM 400–700 · primer byte de TTS ~270 · transporte ~330.

### Lo que se probó y se descartó (con datos)

| Palanca | Resultado |
|---|---|
| TTS REST → WebSocket multi-context | 645 → **271 ms** hasta el primer byte |
| AssemblyAI `balanced` → modelo `-agent` | cierre de turno 1002 → **786 ms**, mejor texto |
| Pipeline por frases | **Sin ganancia**: la primera frase llega 23 ms antes que la respuesta completa |
| Respuesta especulativa con texto parcial | **0 aciertos / 16 descartes** en 8 turnos: los parciales no son estables |
| Relleno a 600 ms | **Perjudicial**: la respuesta quedaba detrás del relleno |
| `max_turn_silence`, `min_latency` | No bajan el cierre de turno; el texto empeora |
| Groq 20b / qwen 27b | 100–150 ms más rápidos, pero **inventan datos** |

Los benchmarks de proveedores de voz a texto (AssemblyAI, Deepgram Nova-3, ElevenLabs Scribe) están en [`docs/stt-proveedores.md`](docs/stt-proveedores.md) y los scripts en [`tests/`](tests/). El arnés de STT subestima ~380 ms frente a una llamada real: sirve para **comparar proveedores entre sí**, no para afirmar la latencia de una llamada.

## Puesta en marcha

```bash
cp config/.env.example config/.env       # completa tus claves; config/.env está en .gitignore
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r deploy/requirements.txt
cd src && uvicorn nix_voice_complete:app --port 8080
```

Variables mínimas: `TWILIO_*`, `ASSEMBLYAI_API_KEY`, `GROQ_API_KEY`, `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID`, `ALLOWED_CALLERS`, `ADMIN_TOKEN`, `NIX_STREAMS=1`, `NIX_STREAMS_PUBLIC_HOST`.
Configura el webhook de voz de tu número de Twilio a `https://<tu-host>/voice/incoming`. Despliegue en un VPS con Docker y Traefik: [`docs/deploy-vps.md`](docs/deploy-vps.md). Guion de pruebas: [`docs/guion-pruebas-llamada.md`](docs/guion-pruebas-llamada.md).

> Usa **Python 3.12**: el código usa `audioop` (VAD local), que se eliminó en 3.13.

## Seguridad

- Ninguna clave se versiona ni se lee de rutas locales: todo viene de variables de entorno.
- Las llamadas entrantes solo se aceptan de `ALLOWED_CALLERS`.
- Las rutas administrativas (`/call*`, `/recordings`, `/transcripts`) exigen `Authorization: Bearer $ADMIN_TOKEN` y **fallan cerradas**: sin `ADMIN_TOKEN` configurado rechazan todo.
- En producción, Traefik solo publica `/voice/*` y `/healthz` ([`deploy/traefik-nix-voice.yml`](deploy/traefik-nix-voice.yml)): el resto ni siquiera es alcanzable desde Internet.
- La raíz y `/healthz` no revelan números de teléfono ni rutas del servidor.
- Cada llamada tiene corte automático a los 5 minutos para acotar el gasto.

## Estado

Proyecto personal en uso real. Pendiente: probar en llamada real el relleno a 900 ms y el respaldo de Groq, y un benchmark de STT con guion leído exacto.

## Licencia

MIT.
