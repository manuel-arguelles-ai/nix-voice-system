# Voz a texto (STT) en streaming: decisión y respaldos

Decidido el **21-nov-2026**. En producción se usa `assemblyai-stt-3-7-realtime-agent` (cierra el turno ~200 ms antes que el modelo de esta tabla y acierta mejor el nombre propio); la tabla compara proveedores entre sí.

## Decisión

| Rol | Proveedor y configuración |
|---|---|
| **Principal** | **AssemblyAI** · `assemblyai-stt-3-7-realtime` · modo `balanced` |
| Respaldo A | Deepgram · Nova-3 · `language=es` · `endpointing=300` |
| Respaldo B | ElevenLabs Scribe · `scribe_v3_live` · `language_code=es` · `vad_silence_threshold_secs=0.5` |

Los respaldos no tienen orden de prioridad: Deepgram es el más rápido; ElevenLabs es el más barato y comparte cuenta con la voz (TTS).
La voz de salida elegida es aparte: ElevenLabs `eleven_flash_v2_5` con una voz configurable con `ELEVENLABS_VOICE_ID`.

## Resultados medidos (14 turnos de un mismo hablante, audio de teléfono 8 kHz, a ritmo de tiempo real)

Latencia = segundos desde el último sonido de voz hasta la transcripción final. Medida desde el Mac hacia cada proveedor, **no** desde Twilio. Referencia: Twilio `Gather` hoy ≈ 2,7 s.

| Configuración | Mediana | p90 | Costo/hora |
|---|---|---|---|
| AssemblyAI 3.7 `balanced` | 0,64 s | 0,90 s | US$ 0,30 |
| Deepgram Nova-3 `es`, endpointing 300 | 0,42 s | 0,49 s | US$ 0,29 |
| ElevenLabs Scribe v3 Live, VAD 0,5 s | 0,55 s | 0,72 s | US$ 0,22 |

Exactitud en frases clave (juicio manual, sin texto verdadero):
- «cuándo naciste» y «Estados Unidos a Perú»: solo AssemblyAI `balanced` las acierta. Deepgram y ElevenLabs fallan ambas.
- «cuéntame del proyecto de voz que tenemos»: Deepgram y ElevenLabs aciertan; AssemblyAI falla.
- «Nix»: ningún proveedor lo acierta de forma fiable (0 o 1 de 5 turnos).

Muestra pequeña: tómese como indicio, no veredicto. Falta un benchmark con guion leído exacto.

## Configuraciones descartadas (no usar)

| Configuración | Motivo |
|---|---|
| AssemblyAI `min_latency` | Misma velocidad que `balanced`; una vez transcribió «esos mierdas, Perú» |
| AssemblyAI `universal-streaming-multilingual` (US$ 0,15/h) | Modelo reemplazado; sin mayúsculas ni puntuación; 4 de 14 sin transcripción final |
| Deepgram `language=multi` | Misma latencia, peor texto («Order needs», «mister John») |
| Deepgram `es-419` | Sin mejora frente a `es` |
| ElevenLabs sin `language_code` | Detecta idiomas equivocados («Grazie, Nick. Ciao.») |
| ElevenLabs `scribe_v2_realtime` | Anterior; v3 Live es algo mejor |
| ElevenLabs VAD por defecto | Cierra la frase a los ~1,5 s |

## Parámetros exactos

**AssemblyAI** (docs vigentes, verificado con la API el 21-nov-2026)
- URL: `wss://streaming.assemblyai.com/v3/ws?speech_model=assemblyai-stt-3-7-realtime&mode=balanced&language_codes=es&encoding=pcm_s16le&sample_rate=8000`
- Auth: header `Authorization: <api_key>` (sin `Bearer`).
- Audio: frames binarios PCM 16 bits mono, 8 kHz, bloques de 50 ms.
- Respuesta: mensajes `Turn`; el final de frase es `end_of_turn: true`. Cada `Turn` reemplaza al anterior, no se concatena.
- Cierre: enviar `{"type":"Terminate"}` y leer hasta `Termination`. Se factura por **duración de sesión abierta**, no por audio enviado; una sesión sin cerrar corre hasta 3 h.
- Plan gratis: 5 sesiones nuevas por minuto. Pasarse da error 1008 («Too many sessions were started in the last minute»); ocurrió en la prueba mientras se usaba la cuenta en paralelo. Hay US$ 50 de crédito de bienvenida; no está claro si aplican a streaming.
- Key: variable de entorno `ASSEMBLYAI_API_KEY`.

**Deepgram**
- URL: `wss://api.deepgram.com/v1/listen?model=nova-3&language=es&encoding=linear16&sample_rate=8000&channels=1&interim_results=true&endpointing=300&smart_format=true&vad_events=true&utterance_end_ms=1000`
- Auth: header `Authorization: Token <key>`. Audio binario; cierre con `{"type":"CloseStream"}`.
- Final de frase: mensaje `Results` con `speech_final: true`. Texto: unir los `is_final`.
- Key: variable de entorno `DEEPGRAM_API_KEY`.
- Un turno de la prueba tardó 4,2 s en todas las configuraciones de Deepgram (caso atípico sin explicar).

**ElevenLabs Scribe**
- URL: `wss://api.elevenlabs.io/v1/speech-to-text/realtime?model_id=scribe_v3_live&audio_format=pcm_8000&language_code=es&commit_strategy=vad&vad_silence_threshold_secs=0.5`
- Auth: header `xi-api-key`. Audio: JSON `{"message_type":"input_audio_chunk","audio_base_64":"...","sample_rate":8000}`.
- Mensajes: `session_started`, `partial_transcript`, `committed_transcript` (= final de frase). Modelos válidos hoy: `scribe_v2_realtime` y `scribe_v3_live`.
- Key: variable de entorno `ELEVENLABS_API_KEY`. Debe tener permiso de speech-to-text y de text-to-speech; una key restringida puede devolver 401/402.

## Problemas conocidos

- **«Nix» se transcribe mal:** variantes vistas: Mix, Nick, Next, Nex, Nico, Miguel, mixto. El asistente no necesita oír su nombre para responder, pero conviene normalizarlo en el código antes de usarlo o guardarlo.
- Falta probar palabras clave (`keyterms`) para «Nix» en AssemblyAI y Deepgram.
- El ruido y la entrada de Twilio en vivo pueden cambiar la latencia respecto a lo medido desde el Mac.

## Repetir el benchmark

Probador en `tests/stt-benchmark/stt/` (los clips de voz y los resultados no se versionan; están en `.gitignore`).

```bash
cd tests/stt-benchmark
python3 -I stt/harness.py "$PWD" assemblyai "assemblyai-stt-3-7-realtime/balanced"
python3 -I stt/harness.py "$PWD" deepgram ep300
python3 -I stt/harness.py "$PWD" elevenlabs v3_vad0.5
python3 -I stt/summarize.py "$PWD"
```

Para AssemblyAI en plan gratis, el probador espera 13 s entre clips para no pasar el límite de sesiones.
Costos y planes verificados en las páginas oficiales el 21-nov-2026; cambian, revisar antes de decidir.

## Re-evaluación del 24-nov-2026: Deepgram NO sustituye a AssemblyAI

Medido con el mismo arnés y los mismos 14 clips, comparando contra **el modelo que está en
producción** (`assemblyai-stt-3-7-realtime-agent`), no contra el `balanced` del 21-nov:

| Config | n | mediana cierre de turno | p90 | máx |
|---|---|---|---|---|
| AssemblyAI `-agent` (producción) | 14 | **445 ms** | 590 ms | 1 610 ms |
| Deepgram nova-3 `endpointing=300` | 14 | 425 ms | 470 ms | **4 260 ms** |

- La diferencia de medianas es **−20 ms**: no compensa cambiar de proveedor.
- Deepgram es más consistente en p90 (470 vs 590) pero tiene un **outlier de 4,26 s** frente a 1,61 s.
- Calidad empatada en errores; Deepgram falla en clips distintos («cuándo no existe», «Gracias, muchacho»).

**Decisión: se queda AssemblyAI `-agent`.** El margen real del cierre de turno no está en el
proveedor, está en que el harness **subestima ~380 ms** respecto a una llamada real (445 vs 826 ms
con el mismo modelo); esa brecha es de transporte (Twilio + reloj del stream), no del modelo.

## keyterms_prompt (24-nov)

`_aai_url` envía `keyterms_prompt` con los términos de `NIX_KEYTERMS` (por defecto «Nix»). **Debe ser un array JSON**: una cadena separada por comas devuelve
`error 3006 «Invalid 'keyterms_prompt': Invalid JSON array»` y la sesión de STT no abre.
Resultado medido: 4/4 clips aciertan «Nix» (antes «Mix», «Nils», «Nex»).
