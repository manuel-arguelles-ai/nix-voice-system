# Nix Voice System · imagen de despliegue
#
# Base 3.12, NO 3.13+: `audioop` se elimino en 3.13 y el codigo lo usa para el VAD local
# (audioop.rms) y para el plan B de encoding (audioop.ulaw2lin). Con 3.13+ el servicio
# arranca pero el VAD y pcm_s16le fallan en silencio. Verificado: el host del VPS (3.14)
# responde ModuleNotFoundError: No module named 'audioop'.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY deploy/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# Solo el codigo: config/.env, transcripts/ y los clips de voz no entran en la imagen.
COPY src/ /app/src/

# PROJECT_DIR se resuelve como la carpeta padre de src/ (igual que en macOS).
# PYTHONPATH=/app/src reproduce el sys.path que deja launchd al ejecutar el script,
# necesario porque nix_voice_complete hace `from nix_streams import ...` en absoluto.
ENV NIX_PROJECT_DIR=/app \
    NIX_ENV_FILE=/app/config/.env \
    PYTHONPATH=/app/src \
    SERVER_PORT=8080

RUN useradd -r -u 10001 nix \
    && mkdir -p /app/transcripts /app/assets/fillers /app/config \
    && chown -R nix:nix /app/transcripts /app/assets
USER nix

EXPOSE 8080

# --workers 1 a proposito: el estado de la conversacion vive en memoria de la Session.
# Escalar en async, no en procesos; con varios workers se rompe el estado por llamada.
CMD ["uvicorn", "nix_voice_complete:app", "--host", "0.0.0.0", "--port", "8080", \
     "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header"]
