#!/bin/bash
# Compara configuraciones de cierre de turno de AssemblyAI con clips reales (simulador). Salida: tests/latency/out/
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE/../stt-benchmark"
OUT="$HERE/out"; mkdir -p "$OUT"
CLIPS="78ea5b_t1 78ea5b_t2 78ea5b_t3 63a555_t2 63a555_t3 63a555_t4"
run() { # nombre, env...
  name=$1; shift
  ( export NIX_STREAMS_ALLOW_ALL=1 NIX_STREAMS_RECORD=0 NIX_SPEC_MS=0 NIX_FILLER_MS=0 NIX_STREAMS_TRANSCRIPT_DIR=$OUT/$name "$@"
    /usr/bin/python3 -m uvicorn app_8081:app --port 8081 >$OUT/$name.log 2>&1 & echo $! >$OUT/pid
    sleep 4
    for c in $CLIPS; do /usr/bin/python3 simulate_twilio.py $c --tag m >/dev/null 2>&1; sleep 14; done
    kill $(cat $OUT/pid) )
}
run base
run max640 NIX_AAI_MAX_TURN_SILENCE=640
run max800 NIX_AAI_MAX_TURN_SILENCE=800
run minlat NIX_AAI_MODE=min_latency
run agente NIX_AAI_MODEL=assemblyai-stt-3-7-realtime-agent
echo FIN > $OUT/FIN
