#!/usr/bin/env python3
"""Baja la grabacion dual de Twilio de una llamada. Uso: bajar_grabacion.py <CallSid> [carpeta]
Canales: izquierdo = persona, derecho = Nix (o al reves segun Twilio; ver README del script)."""
import os, sys, time, json
from dotenv import load_dotenv
from twilio.rest import Client
import requests

load_dotenv(os.getenv('NIX_ENV_FILE', os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config', '.env')))
sid = sys.argv[1]
out = os.path.expanduser(sys.argv[2] if len(sys.argv) > 2 else '~/Downloads/nix-grabaciones')
os.makedirs(out, exist_ok=True)
auth = (os.getenv('TWILIO_ACCOUNT_SID'), os.getenv('TWILIO_AUTH_TOKEN'))
cl = Client(*auth)
recs = []
for _ in range(12):  # la grabacion tarda unos segundos en quedar 'completed'
    recs = [r for r in cl.recordings.list(call_sid=sid)]
    if recs and all(r.status == 'completed' for r in recs):
        break
    time.sleep(5)
if not recs:
    sys.exit('Sin grabaciones para %s' % sid)
for r in recs:
    url = 'https://api.twilio.com/2010-04-01/Accounts/%s/Recordings/%s.mp3' % (auth[0], r.sid)
    dst = os.path.join(out, 'llamada-%s-%s.mp3' % (sid[-6:], r.sid[-6:]))
    open(dst, 'wb').write(requests.get(url, auth=auth).content)
    print(dst, r.duration, 's', 'canales', r.channels, 'inicio', r.start_time)
