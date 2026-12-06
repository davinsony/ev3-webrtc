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

Roles y video de la sala:
- **Un piloto** manda órdenes; si otro intenta entrar recibe «ocupado» (con cuánto lleva quieto el actual). `Robot("ABC234", tomar_control=True)` o el botón **Tomar el control** de la página le quitan el puesto; el piloto anterior ve «Otro piloto tomó el control» y el nuevo queda protegido 30 s mientras conecta.
- **Pasajeros** (hasta 8): solo ven. No quitan el puesto al piloto.
- **Video**: la página del robot pide permiso de cámara al crear la sala pero **no transmite** hasta que el piloto pulsa «Encender video»; al irse el piloto vuelve a quedar apagado. Los pasajeros ven el video cuando el piloto lo enciende. (El anfitrión de Webots no tiene cámara.)
- **Varios robots en un mundo de Webots**: cada robot abre su propia sala (su código sale en su pantalla) y se maneja con su propio `Robot("CODIGO")`. Solo el primero abre el WiFi legacy (TCP 5555); los demás siguen solo con su sala.

Guía para estudiantes (navegador, Colab con EV3 real y con Webots): [docs/guia-estudiantes.md](docs/guia-estudiantes.md).

Instalar: `pip install git+https://github.com/davinsony/ev3-webrtc.git`

## Pruebas

    python -m venv .venv && .venv\Scripts\pip install -e ".[dev]" && .venv\Scripts\python -m pytest
