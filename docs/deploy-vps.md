# Despliegue en un VPS

Servicio en `https://nix.example.com` (contenedor `nix-voice`, puerto interno 8798).
Sustituye a un túnel de ngrok: el audio ya no pasa por los edges de Singapur/São Paulo.

## Por qué el VPS gana latencia

Medido el 24-25 nov con los mismos clips y el mismo modelo:

| Componente | Equipo local | VPS (Nuremberg) |
|---|---|---|
| Cierre de turno STT | 759 ms | 777 ms |
| LLM (Groq) | 588 ms | **306 ms** |
| TTS primer byte | 260 ms | **129 ms** |
| **Pausa total** | 1 603 ms | **1 216 ms** |

El cierre de STT no mejora (es del proveedor), pero LLM y TTS casi se reducen a la mitad
por cercanía a los datacenters de Groq y ElevenLabs. Por WSS público: **1 121-1 145 ms**
medido en los spans del servidor.

## Requisitos que no son obvios

- **Python 3.12, no 3.13+.** `audioop` desaparece en 3.13 y el código lo usa para el VAD
  local (`audioop.rms`) y para el plan B `pcm_s16le`. El host del VPS tiene 3.14 y responde
  `ModuleNotFoundError: No module named 'audioop'`; por eso la imagen es `python:3.12-slim`.
- **`python-multipart`.** Twilio envía `application/x-www-form-urlencoded` a `/voice/*`.
  Sin esa librería, FastAPI lanza `AssertionError: The python-multipart library must be
  installed to use form parsing` y **todos** los webhooks devuelven 500.
- **Puerto en `172.18.0.1`, nunca `0.0.0.0`.** El gateway del overlay de Swarm (10.0.1.1)
  no es el host y produce 502 desde Traefik.
- **DNS-only (gris) en Cloudflare.** Con proxy naranja, Cloudflare corta websockets
  inactivos >~100 s y además rompe la validación HTTP-01 de Let's Encrypt.

## Procedimiento

```bash
# 1. Código (sin secretos: config/.env, transcripts, clips no se suben)
rsync -az --delete --exclude '__pycache__' --exclude '.git' \
  --exclude 'config/.env' --exclude 'transcripts' --exclude 'assets/fillers' \
  ./ vps:/opt/nix-voice/

# 2. Secretos: construir deploy/.env.runtime (ver «Variables» abajo) y subirlo
scp deploy/.env.runtime vps:/opt/nix-voice/deploy/.env.runtime
ssh vps 'chmod 600 /opt/nix-voice/deploy/.env.runtime'

# 3. Imagen y arranque
ssh vps 'cd /opt/nix-voice && docker build -f deploy/Dockerfile -t nix-voice:latest . \
  && docker compose -f deploy/docker-compose.yml up -d'

# 4. Ruta de Traefik (file provider, recarga en caliente)
scp deploy/traefik-nix-voice.yml vps:/etc/dokploy/traefik/dynamic/nix-voice.yml
```

## Variables de entorno (`deploy/.env.runtime`)

Las claves salen de `config/.env`; estas se definen además:

| Variable | Contenido |
|---|---|
| `ASSEMBLYAI_API_KEY` | key de AssemblyAI |
| `GROQ_API_KEY` | key de Groq |
| `ELEVENLABS_API_KEY` | key de ElevenLabs con permiso de TTS en plan de pago |
| `NIX_STREAMS_PUBLIC_HOST` | `nix.example.com` |
| `ADMIN_TOKEN` | secreto largo (`openssl rand -hex 32`); protege `/call*`, `/recordings` y `/transcripts` |

Con una key de plan Free, ElevenLabs puede devolver **402 `paid_plan_required`** y Nix
queda muda: verifica el plan antes de desplegar.

## Verificación

```bash
curl -s https://nix.example.com/healthz          # {"status":"ok","keys":{...true}}
curl -s -X POST https://nix.example.com/voice/incoming \
  -d 'From=%2B51XXXXXXXXX&CallSid=CAtest'             # TwiML con wss://nix.example.com
```

Prueba de audio de punta a punta sin llamada real (desde el propio VPS):

```bash
ssh vps 'docker run --rm --network host -e SIM_URL=wss://nix.example.com/voice/streams/ws \
  -v /tmp/nixbench:/bench -w /bench nix-voice:latest python simulate_twilio.py 78ea5b_t2 --tag wss'
```

## Reversión

El servicio local **no se apaga** hasta validar el VPS con una llamada real.

```bash
# Volver Twilio a ngrok (30 s, sin tocar código)
# voice_url = https://<tu-subdominio>.ngrok.app/voice/incoming

# Parar el servicio del VPS
ssh vps 'cd /opt/nix-voice && docker compose -f deploy/docker-compose.yml down'
```

## Riesgos conocidos

- **Swap al 98 %** (2 004 de 2 047 MB) con 12 contenedores en el mismo host. Nix usa ~58 MB,
  pero un vecino que crezca puede degradar el audio. Vigilar los primeros días.
- El contenedor tiene `mem_limit: 512m`: si se agota, el OOM killer lo mata y
  `restart: unless-stopped` lo levanta (se pierde la llamada en curso).
- `--workers 1` es deliberado: el estado de la conversación vive en memoria de la `Session`.
- Los `transcripts/` del VPS empiezan vacíos (volumen nuevo); los históricos están en el
  equipo local y en el respaldo `v1-estable`.
