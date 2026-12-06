# ev3-webrtc

Salas WebRTC para controlar un LEGO EV3 (real o simulado) desde el navegador, Python o Google Colab.
Compatible con la sala de [EV3 Web](../ev3-web): el mismo protocolo, la misma señalización cifrada.

```
Anfitrión (robot real o Webots) ──MQTT cifrado (encuentro)── Piloto (página, MCP, Colab)
          └──────────── WebRTC DataChannel «control» (directo o por TURN) ────────────┘
```

- `ev3_webrtc.senalizacion`: MQTT sobre WebSocket + AES-GCM; el código de 6 caracteres deriva tema y clave.
- `ev3_webrtc.anfitrion`: crea la sala y sirve una `Fuente` (`estado()`, `ejecutar(orden)`, `parar_todo()`); un piloto a la vez, watchdog de 1 s.
- `ev3_webrtc.piloto`: entra a una sala, recibe el estado y envía órdenes.
- `protocolo/`: vectores de cifrado generados con WebCrypto (`generar_vectores.mjs`); las pruebas de Python los verifican.

Pendiente: TURN (coturn y/o servicio administrado + endpoint de credenciales), fachada `Robot` para Colab.

## Pruebas

    python -m venv .venv && .venv\Scripts\pip install -e ".[dev]" && .venv\Scripts\python -m pytest
