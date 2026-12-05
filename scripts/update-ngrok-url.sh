#!/bin/bash
# Script para obtener y guardar la URL de ngrok
# Se ejecuta después de que ngrok inicia

sleep 5  # Esperar a que ngrok esté listo

while true; do
    NGROK_URL=$(curl -s http://localhost:4040/api/tunnels | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['tunnels'][0]['public_url'] if d.get('tunnels') else '')" 2>/dev/null)
    
    if [ -n "$NGROK_URL" ]; then
        echo "$NGROK_URL" > /tmp/ngrok_url.txt
        echo "$(date): ngrok URL updated: $NGROK_URL"
        break
    fi
    
    echo "$(date): Waiting for ngrok..."
    sleep 2
done
