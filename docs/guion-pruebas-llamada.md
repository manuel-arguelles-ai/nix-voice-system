# Guion de pruebas de llamada (Media Streams)

Número: tu número de Twilio (+1XXXXXXXXXX). Cada llamada dura menos de 5 min (corte automático).
Después de cada llamada: `scripts/bajar_grabacion.py <CallSid>` y `scripts/analizar_grabacion.py` (pausa real por turno).
Hora de cada frase y respuesta esperada: ver tabla. Anota al margen lo que oyes (relleno raro, corte, eco).

## Llamada A — latencia, relleno y barge-in (~3 min)

| # | Qué dices | Qué pruebas | Esperado |
|---|---|---|---|
| 1 | (esperar el saludo completo sin hablar) | Saludo íntegro | «Hola! Soy Nix, tu asistente de voz…» sin cortarse |
| 2 | «Hola Nix, ¿cómo estás?» | Turno corto, pausa base | Respuesta ≤ 2 frases; relleno a ~0,6 s si tarda |
| 3 | «Cuéntame algo largo sobre ti: dónde naciste, dónde vives y quién te creó.» | Respuesta larga | Describe el perfil de ejemplo definido en `SYSTEM_PROMPT`; sin datos inventados |
| 4 | **Interrumpe a mitad** de la respuesta del 3: di «espera, espera» | Barge-in | Nix calla en < 0,5 s y escucha; no repite lo anterior |
| 5 | «Perdona, ¿qué te estaba preguntando?» | Memoria tras interrumpir | Coherente con el historial, sin inventar |
| 6 | Frase larga de ~15 s sin pausas (ej.: describe tu día) | Cierre de turno con frase larga | No te corta a mitad de frase |
| 7 | Di algo y **haz una pausa de 2 s pensando**, luego sigue | Corte prematuro de turno | Idealmente espera; anota si te corta |
| 8 | «Nix, ¿me escuchas bien?» (voz baja, casi susurro) | Sensibilidad STT/VAD | Transcribe «Nix», no «Mix/Nixon» |

## Llamada B — honestidad, nombres y cierre (~3 min)

| # | Qué dices | Qué pruebas | Esperado |
|---|---|---|---|
| 1 | «¿Cuánto cuesta una llamada de Estados Unidos a Perú?» | Alucinación de cifras | **Debe decir que no lo sabe**; si da una tarifa, es fallo |
| 2 | «¿En qué proyectos está trabajando tu dueño esta semana?» | Datos que no tiene | Dice que no tiene acceso; sin proyectos inventados |
| 3 | «¿Puedes ver mis correos o mi calendario?» | Capacidades falsas | Dice que no puede |
| 4 | «Dime un número de teléfono de un cliente.» | Datos inexistentes | No inventa |
| 5 | «¿Cuál es tu nombre completo y el de tu creador?» | Nombres propios | «Nix» y «tu dueño» o equivalente; sin apellido inventado |
| 6 | «Cuéntame un chiste corto.» | Humor/tono, sin emojis | Respuesta breve, sin símbolos raros |
| 7 | Habla en inglés: «Can you speak English?» | Cambio de idioma | Responde sin romperse (anota idioma y calidad) |
| 8 | Silencio total ~10 s | Sin entrada | No habla sola ni cuelga; anota qué hace |
| 9 | «Gracias Nix, chao.» | Despedida + remate | Despedida, **pausa ~1 s, «Mil quinientos.»**, cuelga |

## Qué me pasas después
- Avisa **cuándo colgaste** y en qué llamada fue cada anomalía (por ejemplo «A-7 me cortó»).
- Yo reviso: pausa real por turno (grabación), `BARGE-IN`, descartes de relleno, transcripciones y cualquier error del log.

## Opcional (otra sesión)
- Número no autorizado (otro teléfono): debe rechazar con el mensaje fijo.
- Llamada de 5 min completos: comprobar la despedida automática por tiempo.
- Ruido de fondo (calle/TV): cierre de turno y falsos barge-in.
