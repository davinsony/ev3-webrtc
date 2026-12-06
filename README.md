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

- `ev3_webrtc.robot`: `Robot("ABC234")`, la misma API por tipo del Puente EV3 (`leer`, `mover`, `mover_grados`, `parar`, pantalla, tono, led…)
  pero entrando a una sala; es lo que se usa en Colab (`ejemplos/colab.ipynb`). Velocidad solo en %; sin `calibrar()` ni `sonido()` de archivos.

```python
from ev3_webrtc import Robot
r = Robot("ABC234")          # sala del EV3 real (página de EV3 Web) o del simulado en Webots
r.leer("ultrasonic"); r.mover("motor_grande", 50); r.parar()
```

Pendiente: TURN (coturn y/o servicio administrado + endpoint de credenciales) y probar Colab de extremo a extremo.

Pasajeros: `Robot("ABC234", pasajero=True)` entra solo a ver (hasta 8 por sala; `Robot.pasajeros` dice cuántos hay).

Guía para estudiantes (navegador, Colab con EV3 real y con Webots): [docs/guia-estudiantes.md](docs/guia-estudiantes.md).

Instalar: `pip install git+https://github.com/davinsony/ev3-webrtc.git`

## Pruebas

    python -m venv .venv && .venv\Scripts\pip install -e ".[dev]" && .venv\Scripts\python -m pytest
