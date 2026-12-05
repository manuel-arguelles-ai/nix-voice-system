"""App minima para probar nix_streams en el puerto 8081 (NO usar 8080: es el servicio real).
Arranque: ver simulate_twilio.py (docstring)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'src'))
from fastapi import FastAPI  # noqa: E402
from nix_streams import router  # noqa: E402

app = FastAPI(title='nix_streams (prueba)')
app.include_router(router)
