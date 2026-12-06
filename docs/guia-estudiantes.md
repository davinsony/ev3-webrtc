# Controlar un EV3 desde un navegador o desde Google Colab

Un EV3 (el real o el simulado en Webots) abre una **sala** con un código de 6 caracteres (por ejemplo `KM7R2P`). Quien conoce el código puede
pilotarlo: desde la página de EV3 Web (pestaña *Remoto*), o desde Python con `Robot("KM7R2P")`, por ejemplo en Google Colab.
**Solo un piloto a la vez**: si otro tiene el puesto, verás «El robot ya tiene otro piloto conectado». Además puede haber hasta 8 **pasajeros**, que solo ven (ver más abajo).

| Quiero… | El robot es… | Lo pilotas desde… |
|---|---|---|
| A. Probar rápido | EV3 simulado en Webots | la página (navegador) |
| B. Programar en Python | EV3 real | Colab |
| C. Programar en Python | EV3 simulado en Webots | Colab |

## A. Webots + navegador
1. Abre el mundo en Webots y dale *Play*. En la pantalla del ladrillo simulado aparece **SALA EV3** y el código.
2. En la página de EV3 Web: **Remoto → Entrar** (como piloto), escribe el código.
3. Si el chip dice «SIMULACIÓN EN PAUSA», Webots está pausado: dale *Play*.

## B. EV3 real + Colab
1. Conecta el EV3 a la página de EV3 Web (Bluetooth/USB/WiFi) en el computador que tiene el robot.
2. **Remoto → Crear sala** (rol robot). La página muestra el código.
3. En Colab, ver «Código en Colab» más abajo.

## C. Webots + Colab
1. Igual que en A: Play y el código en la pantalla del ladrillo simulado.
2. En Colab, ver «Código en Colab».

## Pasajeros (solo ver) y video
- **Pasajero**: entra a la misma sala sin quitarle el puesto al piloto. Ve el estado del robot (sensores, motores, pantalla) y, si el piloto lo
  enciende, el video; no puede mandar órdenes. En la página: **Remoto → Entrar como pasajero (solo ver)**, o el enlace `#pasajero=CODIGO` que
  muestra quien creó la sala. En Python: `Robot("KM7R2P", pasajero=True)` (`leer`, `dispositivos`, `posicion`… funcionan; `mover` da un error).
- **Video apagado por defecto**: la página del robot pide permiso de cámara al crear la sala, pero no transmite nada hasta que el piloto pulsa
  **Encender video** (barra sobre el video). Al irse el piloto vuelve a quedar apagado. Los pasajeros ven el video cuando el piloto lo enciende,
  pero no pueden encenderlo.

## Si el robot ya tiene piloto
Verás «El robot ya tiene otro piloto conectado (sin dar órdenes hace N s)». Si quien lo tiene se fue sin cerrar (una pestaña olvidada), pulsa
**Tomar el control** en la página (o `Robot("CODIGO", tomar_control=True)` en Python): el otro piloto verá «Otro piloto tomó el control».
Si solo quieres mirar, entra como pasajero.

## Varios robots en el mismo mundo de Webots
Cada robot tiene **su propia sala y su propio código** (aparece en la pantalla de cada robot simulado). Para controlar dos robots abre dos
conexiones: `a = Robot("CODIGO1")` y `b = Robot("CODIGO2")`, o dos pestañas de la página. La página y el MCP manejan un robot a la vez. Cómo
poner varios robots en el mundo: README del proyecto de Webots, sección «Varios robots en el mismo mundo».

## Código en Colab
```python
!pip install -q git+https://github.com/davinsony/ev3-webrtc.git
```
```python
from ev3_webrtc import Robot
r = Robot("KM7R2P")                  # el código de la sala
print(r.dispositivos())              # qué hay en cada puerto
print(r.leer("ultrasonic"))
r.mover_grados("motor_grande", 360, 50, indice=1)
r.mover(["B", "C"], 40); import time; time.sleep(1.5); r.parar()
r.cerrar()
```
Los mismos nombres que en Puente EV3 (`leer`, `mover`, `mover_grados`, `esperar_motores`, `tono`, `led`, `pantalla`…). Diferencias: la velocidad solo
va en %, y no existen `calibrar()` ni `sonido()` de archivos.

### Si estás en la red de la universidad
Solo sale el puerto 443, así que la conexión directa falla («ICE failed» o se queda esperando). Hace falta el servicio TURN:
```python
r = Robot("KM7R2P", turn="<la dirección que te da el profesor>")
```
(Colab corre en los servidores de Google, no en la red de la universidad: allí debería bastar `Robot("KM7R2P")` (esto aún no se ha probado desde la universidad). El problema está del lado del
robot: la página o Webots deben estar configurados con TURN si el robot está en la universidad.)
- Página: Remoto → «URL de credenciales TURN».
- Webots: `turn=<dirección>` en el `customData` del robot (o la variable de entorno `EV3_TURN`).

## Problemas frecuentes
- **«El robot ya tiene otro piloto conectado (sin dar órdenes hace N min)»**: otra pestaña o notebook tiene el puesto. Ciérralo, o entra con
  `Robot("KM7R2P", tomar_control=True)` para sacarlo (el otro piloto recibe «Otro piloto tomó el control»; los motores se paran).
- **«No es un código de sala»**: son 6 letras y números (sin 0/O ni 1/I); también sirve pegar el enlace de «Pilotear».
- **Los motores no se mueven en Webots y no hay error**: la simulación está en pausa (`r.en_pausa` es `True`; `esperar_motores()` avisa).
- **Tarda unos segundos en entrar**: es normal (negociación WebRTC); con TURN, un poco más.
- **Se detienen solos los motores**: si la conexión se corta más de 1 s, el robot para por seguridad; si pasan 5 s sin señales, libera la sala.
