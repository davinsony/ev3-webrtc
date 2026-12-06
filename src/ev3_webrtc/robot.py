"""
`Robot` para notebooks (Google Colab, Jupyter): la misma API en español que el `Robot` de Puente EV3 (`robot_cliente.py`), pero en
lugar de hablar con PuenteEV3.exe por ZeroMQ entra a una **sala** de EV3 Web como piloto. Sirve igual para

- un EV3 real conectado a la página de EV3 Web (pestaña Remoto → «Crear sala»), y
- el EV3 simulado de Webots (el código de la sala aparece en la pantalla del ladrillo).

```python
from ev3_webrtc import Robot
r = Robot("ABC234")            # el código de la sala (o el enlace de «Pilotear»)
r.leer("ultrasonic")           # 0.42  (metros; None si no ve nada)
r.mover("motor_grande", 50)    # -100 a 100
r.parar()
```

Diferencias con el Puente: `leer()` devuelve el último estado recibido (se actualiza unas 10 veces por segundo, con hasta ~0,2 s de
retraso); la velocidad solo se da en % (sin `grados_por_segundo`, `rpm`…); no hay `calibrar()` ni `sonido()` de archivos.

Seguridad: el piloto manda latidos cada 250 ms desde un hilo propio; si el kernel muere o se pierde la red, el robot para los motores
al segundo. Si interrumpes una celda (■) los motores siguen: ejecuta `r.parar()`.
"""
from __future__ import annotations

import asyncio
import os
import threading
import time
import warnings
from collections.abc import Coroutine
from typing import Any

from .piloto import Piloto
from .senalizacion import BROKERS_PUBLICOS, codigo_valido, leer_enlace, leer_turn
from .turn import STUN_POR_DEFECTO, para_python, pedir_servidores_ice

PUERTOS_SENSOR = ("1", "2", "3", "4")
PUERTOS_MOTOR = ("A", "B", "C", "D")
PUERTOS = PUERTOS_SENSOR + PUERTOS_MOTOR
SINONIMOS = {
    "tacto": "touch", "contacto": "touch",
    "ultrasonido": "ultrasonic", "ultrasonico": "ultrasonic", "ultrasónico": "ultrasonic",
    "giroscopio": "gyro", "giro": "gyro",
    "infrarrojo": "infrared", "ir": "infrared",
    "luz": "color",
    "motor_large": "motor_grande", "large_motor": "motor_grande",
    "motor_medium": "motor_mediano", "medium_motor": "motor_mediano",
}
TIPOS_CONOCIDOS = ("touch", "color", "ultrasonic", "gyro", "infrared", "motor_grande", "motor_mediano", "motor")
ESPERA_ESTADO_S = 0.45    # tras una orden de movimiento, lo que tarda el estado en reflejar «ocupado»


class ErrorRobot(RuntimeError):
    """Algo salió mal con el robot (mensaje en español, listo para mostrar)."""


def _canonico(nombre: Any) -> str:
    n = str(nombre).strip().lower()
    return SINONIMOS.get(n, n)


def _puerto(p: Any) -> str | None:
    return None if p is None else str(p).upper()


class Robot:
    """Controla un EV3 (real o simulado) por una sala WebRTC. Ver el módulo para el uso."""

    def __init__(self, sala: str, broker: str | None = None, servidores_ice: list[dict] | None = None,
                 timeout: float = 30.0, turn: str | None = None, tomar_control: bool = False,
                 pasajero: bool = False):
        """`sala`: el código (o el enlace de «Pilotear»). `turn`: dirección del servicio de credenciales TURN (hace falta en redes
        que bloquean WebRTC directo, como la de la universidad; también la toma de la variable EV3_TURN o del enlace)."""
        codigo, broker_enlace = leer_enlace(sala)
        turn = turn or leer_turn(sala) or os.environ.get("EV3_TURN")
        if servidores_ice is None:
            servidores_ice = list(STUN_POR_DEFECTO)
            if turn:
                try:
                    servidores_ice = para_python(servidores_ice + pedir_servidores_ice(turn))
                except ConnectionError as exc:
                    raise ErrorRobot(str(exc)) from None
        if not codigo_valido(codigo):
            raise ErrorRobot(f"«{sala}» no es un código de sala válido (son 6 letras y números, como ABC234).")
        self.sala = codigo
        self._alias: dict[str, str] = {}
        self._recien: dict[str, float] = {}    # puerto -> hasta cuándo se da por ocupado tras una orden de movimiento
        self._bucle = asyncio.new_event_loop()
        self._hilo = threading.Thread(target=self._correr, daemon=True, name="ev3-webrtc")
        self._hilo.start()
        self._piloto = Piloto(broker or broker_enlace or BROKERS_PUBLICOS[0], servidores_ice)
        self._piloto.tomar = tomar_control
        self._piloto.rol = "pasajero" if pasajero else "piloto"
        try:
            self._ejecutar(self._piloto.entrar(codigo), 15)
            self._esperar_robot(timeout)
        except BaseException:
            self.cerrar()
            raise

    # --- Infraestructura ------------------------------------------------------------------

    def _correr(self) -> None:
        asyncio.set_event_loop(self._bucle)
        self._bucle.run_forever()

    def _ejecutar(self, corrutina: Coroutine, timeout: float | None = None):
        try:
            return asyncio.run_coroutine_threadsafe(corrutina, self._bucle).result(timeout)
        except ConnectionError as exc:
            raise ErrorRobot(str(exc)) from None
        except RuntimeError as exc:
            raise ErrorRobot(str(exc)) from None
        except (TimeoutError, asyncio.TimeoutError):
            raise ErrorRobot("Se agotó el tiempo de espera de la sala.") from None

    def _esperar_robot(self, timeout: float) -> None:
        limite = time.monotonic() + timeout
        while time.monotonic() < limite:
            e = self._piloto.estado()
            if self._piloto.fase == "conectado" and e and e.get("puertos"):
                return
            time.sleep(0.1)
        raise ErrorRobot(f"No se encontró el robot en la sala {self.sala}: {self._piloto.mensaje or 'sin respuesta'} "
                         "(¿el código es el de ahora? ¿hay otro piloto conectado?)")

    def cerrar(self) -> None:
        """Sale de la sala (los motores se paran solos al segundo, o antes con `parar()`)."""
        if self._bucle.is_closed():
            return
        try:
            self._ejecutar(self._piloto.salir(), 8)
        except ErrorRobot:
            pass
        self._bucle.call_soon_threadsafe(self._bucle.stop)
        self._hilo.join(2)

    def __enter__(self) -> Robot:
        return self

    def __exit__(self, *exc) -> None:
        self.cerrar()

    def __repr__(self) -> str:
        e = self._piloto.estado() or {}
        return f"Robot(sala={self.sala!r}, robot={e.get('nombre')!r}, conectado={self.conectado})"

    # --- Estado ---------------------------------------------------------------------------

    def _estado(self) -> dict:
        e = self._piloto.estado()
        if e is None or self._piloto.fase != "conectado":
            raise ErrorRobot("Se perdió la conexión con el robot de la sala"
                             f"{': ' + self._piloto.mensaje if self._piloto.mensaje else ''}.")
        if e.get("conexion") != "conectado":
            raise ErrorRobot("El robot de la sala no está conectado a su EV3.")
        return e

    @property
    def conectado(self) -> bool:
        e = self._piloto.estado()
        return self._piloto.fase == "conectado" and bool(e) and e.get("conexion") == "conectado"

    def esperar_conexion(self, timeout: float = 30) -> None:
        """Espera hasta que el robot de la sala esté conectado a su EV3."""
        limite = time.monotonic() + timeout
        while not self.conectado:
            if time.monotonic() > limite:
                raise ErrorRobot("El robot no se conectó a tiempo.")
            time.sleep(0.1)

    def estado(self) -> dict:
        """Todo lo que sabe el robot: `puertos` (qué hay en cada uno, su modo y valor), `mapa` (tipo → puertos), `alias`,
        `botones`, `bateria`, `nombre`, `latenciaMs`…"""
        e = dict(self._estado())
        mapa: dict[str, list[str]] = {}
        for p, info in e["puertos"].items():
            if info.get("tipo"):
                mapa.setdefault(info["tipo"], []).append(p)
        e["mapa"] = mapa
        e["alias"] = dict(self._alias)
        return e

    def info(self) -> dict:
        e = self._piloto.estado() or {}
        return {"conectado": self.conectado, "sala": self.sala,
                "robot": {"nombre": e.get("nombre"), "firmware": e.get("firmware"), "transporte": e.get("transporte")}}

    def dispositivos(self) -> dict:
        """Qué hay conectado, agrupado por tipo: `{"touch": ["1"], "motor_grande": ["A", "C"]}`."""
        return self.estado()["mapa"]

    # --- Resolución de dispositivos ----------------------------------------------------------

    @staticmethod
    def _es_motor(info: dict) -> bool:
        return info.get("familia") == "motor" or str(info.get("tipo") or "").startswith("motor")

    def _resumen(self, puertos: dict) -> str:
        cosas = [f"{p}: {i['tipo']}" for p, i in puertos.items() if i.get("tipo")]
        return ", ".join(cosas) or "nada"

    def _resolver(self, nombre: Any, puerto: Any = None, indice: Any = None, familia: str | None = None) -> str:
        puertos = self._estado()["puertos"]
        n = _canonico(nombre)
        if n in self._alias:
            p = self._alias[n]
            self._validar(puertos, p, familia)
            return p
        puerto = _puerto(puerto)
        if n.upper() in PUERTOS and puerto is None:
            puerto, n = n.upper(), None
        if n is not None and n not in TIPOS_CONOCIDOS and not n.startswith("sensor_") \
                and n not in {str(i.get("tipo")) for i in puertos.values()}:
            raise ErrorRobot(f"No conozco el dispositivo '{nombre}'. Tipos válidos: {', '.join(TIPOS_CONOCIDOS)}, "
                             "o un alias definido.")
        if puerto is not None:
            if puerto not in PUERTOS:
                raise ErrorRobot(f"Puerto '{puerto}' inválido. Usa 1-4 para sensores o A-D para motores.")
            info = puertos[puerto]
            if info.get("error"):
                raise ErrorRobot(str(info["error"]))
            if not info.get("tipo"):
                raise ErrorRobot(f"No hay ningún dispositivo reconocido en el puerto {puerto}.")
            if n is not None and not self._coincide(info, n):
                raise ErrorRobot(f"En el puerto {puerto} hay un {info['tipo']}, no un {nombre}.")
            self._validar(puertos, puerto, familia)
            return puerto
        candidatos = [p for p, i in puertos.items() if i.get("tipo") and self._coincide(i, n)]
        if not candidatos:
            raise ErrorRobot(f"No hay ningún '{n}' conectado. Dispositivos detectados: {self._resumen(puertos)}.")
        if indice is not None:
            try:
                k = int(indice)
            except (TypeError, ValueError):
                raise ErrorRobot("El índice debe ser un número entero (1, 2, ...).") from None
            if not 1 <= k <= len(candidatos):
                raise ErrorRobot(f"Pediste el '{n}' número {k}, pero hay {len(candidatos)} (puertos {', '.join(candidatos)}).")
            puerto = candidatos[k - 1]
        elif len(candidatos) > 1:
            raise ErrorRobot(f"Hay {len(candidatos)} '{n}' en los puertos {', '.join(candidatos)}. "
                             "Indica cuál con puerto=..., indice=... o define un alias.")
        else:
            puerto = candidatos[0]
        self._validar(puertos, puerto, familia)
        return puerto

    def _coincide(self, info: dict, n: str) -> bool:
        return self._es_motor(info) if n == "motor" else info.get("tipo") == n

    def _validar(self, puertos: dict, puerto: str, familia: str | None) -> None:
        info = puertos[puerto]
        if not info.get("tipo"):
            raise ErrorRobot(f"No hay ningún dispositivo reconocido en el puerto {puerto}.")
        if familia == "motor" and not self._es_motor(info):
            raise ErrorRobot(f"El dispositivo del puerto {puerto} ({info['tipo']}) no es un motor.")
        if familia == "sensor" and self._es_motor(info):
            raise ErrorRobot(f"El dispositivo del puerto {puerto} ({info['tipo']}) no es un sensor.")

    def _motores(self, motor: Any, puerto: Any = None, indice: Any = None) -> list[str]:
        """Puertos de uno o varios motores (nombre, alias, puerto o lista)."""
        if isinstance(motor, (list, tuple)):
            if puerto is not None or indice is not None:
                raise ErrorRobot("Con una lista de motores no uses puerto= ni indice=.")
            puertos = [self._resolver(m, familia="motor") for m in motor]
        else:
            puertos = [self._resolver(motor, puerto, indice, "motor")]
        if len(set(puertos)) != len(puertos):
            raise ErrorRobot("Un motor aparece dos veces en la lista.")
        return puertos

    # --- Órdenes --------------------------------------------------------------------------

    @property
    def es_pasajero(self) -> bool:
        """`True` si entraste como pasajero: puedes leer sensores y ver el estado, pero no mover nada."""
        return self._piloto.rol == "pasajero"

    @property
    def pasajeros(self) -> int:
        """Cuántos pasajeros (solo ver) hay en la sala, según el robot."""
        return self._piloto.pasajeros

    def _orden(self, orden: dict) -> None:
        if self.es_pasajero:
            raise ErrorRobot("Eres pasajero: solo puedes ver. Entra sin pasajero=True para mover el robot.")
        self._estado()
        self._ejecutar(self._piloto.ejecutar(orden), 10)

    @staticmethod
    def _velocidad(velocidad: float | None, grados_por_segundo, radianes_por_segundo, rpm, unidad: str,
                   defecto: float = 50.0) -> float:
        if any(v is not None for v in (grados_por_segundo, radianes_por_segundo, rpm)) or unidad != "%":
            raise ErrorRobot("Por la sala la velocidad solo se da en % (-100 a 100): "
                             "grados_por_segundo, radianes_por_segundo, rpm y unidad no están disponibles todavía.")
        v = defecto if velocidad is None else float(velocidad)
        if not -100 <= v <= 100:
            raise ErrorRobot("La velocidad va de -100 a 100 (%).")
        return v

    def _marcar_ocupados(self, puertos: list[str]) -> None:
        """El estado tarda unos 0,2 s en reflejar «ocupado»: hasta entonces se da por ocupado, para que `ocupado()` y
        `esperar_motores()` no devuelvan antes de tiempo."""
        for p in puertos:
            self._recien[p] = time.monotonic() + ESPERA_ESTADO_S

    def leer(self, nombre: str, puerto: str | int | None = None, indice: int | None = None) -> Any:
        """Último valor de un sensor o la posición de un motor (touch → True/False; ultrasonic → metros o None; color → nombre;
        gyro → grados; motores → grados)."""
        p = self._resolver(nombre, puerto, indice)
        return self._estado()["puertos"][p].get("valor")

    def leer_todos(self, nombre: str) -> dict:
        """Valores de todos los dispositivos de un tipo: `{"1": True, "4": False}` (vacío si no hay)."""
        puertos = self._estado()["puertos"]
        n = _canonico(nombre)
        return {p: i.get("valor") for p, i in puertos.items() if i.get("tipo") and self._coincide(i, n)}

    def modo(self, nombre: str, modo: str, puerto: str | int | None = None, indice: int | None = None) -> None:
        """Cambia qué mide un sensor (color: color, reflejado, ambiente, rgb · gyro: angulo, velocidad · infrared: proximidad,
        buscador, remoto · touch: presionado, golpes). Vuelve cuando el robot ya reporta el modo nuevo."""
        p = self._resolver(nombre, puerto, indice, "sensor")
        modos = self._estado()["puertos"][p].get("modos") or []
        if modos and modo not in modos:
            raise ErrorRobot(f"El sensor del puerto {p} no tiene el modo '{modo}'. Modos válidos: {', '.join(modos)}.")
        self._orden({"op": "modo", "puerto": p, "modo": modo})
        limite = time.monotonic() + 3
        while self._estado()["puertos"][p].get("modo") != modo:
            if time.monotonic() > limite:
                raise ErrorRobot(f"El sensor del puerto {p} no cambió al modo '{modo}' a tiempo.")
            time.sleep(0.05)
        time.sleep(0.25)    # primer valor del modo nuevo

    def alias(self, dispositivo: str, nombre: str, puerto: str | int | None = None, indice: int | None = None) -> str:
        """Le pone un nombre propio a un dispositivo (solo en este notebook): `r.alias("touch", "parachoques", puerto=2)`."""
        n = _canonico(nombre)
        if n in TIPOS_CONOCIDOS or n.upper() in PUERTOS:
            raise ErrorRobot(f"'{nombre}' ya es un tipo o un puerto; elige otro nombre.")
        p = self._resolver(dispositivo, puerto, indice)
        self._alias[n] = p
        return p

    def quitar_alias(self, nombre: str) -> None:
        if self._alias.pop(_canonico(nombre), None) is None:
            raise ErrorRobot(f"No existe el alias '{nombre}'.")

    def reiniciar(self, nombre: str, puerto: str | int | None = None, indice: int | None = None) -> None:
        """Pone a cero la posición de un motor, el ángulo del gyro o los golpes del touch."""
        self._orden({"op": "reiniciar", "puerto": self._resolver(nombre, puerto, indice)})

    def mover(self, motor: str | list[str] | dict[str, float] = "motor", velocidad: float | None = None,
              puerto: str | int | None = None, indice: int | None = None, *,
              grados_por_segundo: float | None = None, radianes_por_segundo: float | None = None,
              rpm: float | None = None, unidad: str = "%") -> None:
        """Gira el motor sin parar hasta `parar()`. `motor` puede ser una lista (misma velocidad) o un diccionario
        `{motor: velocidad}` (una por motor). Velocidad en % (50 si no la das)."""
        if isinstance(motor, dict):
            if puerto is not None or indice is not None or velocidad is not None:
                raise ErrorRobot("Con un diccionario de velocidades, indica cada motor y su velocidad dentro de él "
                                 "y no uses velocidad=, puerto= ni indice=.")
            velocidades: dict[str, float] = {}
            for nombre, v in motor.items():
                p = self._resolver(nombre, familia="motor")
                if p in velocidades:
                    raise ErrorRobot("Un motor aparece dos veces en el diccionario.")
                velocidades[p] = self._velocidad(v, grados_por_segundo, radianes_por_segundo, rpm, unidad)
            self._orden({"op": "mover_varios", "velocidades": velocidades})
            return
        v = self._velocidad(velocidad, grados_por_segundo, radianes_por_segundo, rpm, unidad)
        self._orden({"op": "mover", "motores": self._motores(motor, puerto, indice), "velocidad": v})

    def parar(self, motor: str | list[str] | None = None, puerto: str | int | None = None, indice: int | None = None,
              freno: bool = False) -> None:
        """Detiene uno o varios motores; sin argumentos, **todos**."""
        orden: dict = {"op": "parar", "freno": bool(freno)}
        if motor is not None:
            orden["motores"] = self._motores(motor, puerto, indice)
        self._orden(orden)

    def mover_grados(self, motor: str | list[str], grados: float, velocidad: float | None = None,
                     puerto: str | int | None = None, indice: int | None = None, freno: bool = True,
                     esperar: bool = True, *, grados_por_segundo: float | None = None,
                     radianes_por_segundo: float | None = None, rpm: float | None = None, unidad: str = "%") -> None:
        """Gira el motor un número exacto de grados (±2°). Con `esperar=True` vuelve al terminar. (`freno` lo decide el robot.)"""
        v = self._velocidad(velocidad, grados_por_segundo, radianes_por_segundo, rpm, unidad)
        puertos = self._motores(motor, puerto, indice)
        self._orden({"op": "mover_grados", "motores": puertos, "grados": grados, "velocidad": v})
        self._marcar_ocupados(puertos)
        if esperar:
            self.esperar_motores(puertos)

    def mover_tiempo(self, motor: str | list[str], segundos: float, velocidad: float | None = None,
                     puerto: str | int | None = None, indice: int | None = None, freno: bool = True,
                     esperar: bool = True, *, grados_por_segundo: float | None = None,
                     radianes_por_segundo: float | None = None, rpm: float | None = None, unidad: str = "%") -> None:
        """Gira el motor durante un tiempo. Con `esperar=True` vuelve al terminar."""
        v = self._velocidad(velocidad, grados_por_segundo, radianes_por_segundo, rpm, unidad)
        puertos = self._motores(motor, puerto, indice)
        self._orden({"op": "mover_tiempo", "motores": puertos, "segundos": segundos, "velocidad": v})
        self._marcar_ocupados(puertos)
        if esperar:
            self.esperar_motores(puertos, timeout=segundos + 5)

    def posicion(self, motor: str | list[str] = "motor", puerto: str | int | None = None, indice: int | None = None) -> int:
        """Grados girados desde que se conectó el motor o desde `reiniciar()`."""
        return self.leer(motor, puerto=puerto, indice=indice)

    def ocupado(self, motor: str | list[str] | None = None, puerto: str | int | None = None,
                indice: int | None = None) -> bool:
        """`True` mientras un `mover_grados` o `mover_tiempo` sigue en curso (`None` = cualquier motor)."""
        puertos = self._estado()["puertos"]
        if motor is None:
            objetivo = [p for p, i in puertos.items() if i.get("tipo") and self._es_motor(i)]
        else:
            objetivo = self._motores(motor, puerto, indice)
        ahora = time.monotonic()
        return any(bool(puertos[p].get("ocupado")) or ahora < self._recien.get(p, 0.0) for p in objetivo)

    @property
    def en_pausa(self) -> bool:
        """`True` si el robot es una simulación (Webots) y está en pausa: los motores no se mueven."""
        try:
            return bool(self._estado().get("pausa"))
        except ErrorRobot:
            return False

    def esperar_motores(self, motor: str | list[str] | None = None, puerto: str | int | None = None,
                        indice: int | None = None, timeout: float | None = None) -> None:
        """Espera a que termine el movimiento. Si interrumpes la celda, los motores se detienen."""
        objetivo = None if motor is None else (motor if isinstance(motor, list) and all(m in PUERTOS for m in motor)
                                               else self._motores(motor, puerto, indice))
        limite = None if timeout is None else time.monotonic() + timeout
        avisado = False
        try:
            while self.ocupado(objetivo):
                if not avisado and self.en_pausa:
                    avisado = True
                    warnings.warn("La simulación de Webots está en pausa: el movimiento seguirá cuando la reanudes.", stacklevel=2)
                if limite is not None and time.monotonic() > limite:
                    raise ErrorRobot("El motor no terminó su movimiento a tiempo.")
                time.sleep(0.05)
        except KeyboardInterrupt:
            self.parar(objetivo)
            raise

    def velocidad(self, motor: str = "motor", puerto: str | int | None = None, indice: int | None = None,
                  unidad: str = "grados/s") -> float | None:
        """Velocidad real medida del motor, en °/s (negativa = hacia atrás); `None` si aún no hay datos."""
        if unidad != "grados/s":
            raise ErrorRobot("Por la sala la velocidad real solo se da en grados/s.")
        p = self._resolver(motor, puerto, indice, "motor")
        return self._estado()["puertos"][p].get("velocidad")

    def calibrar(self, *args, **kwargs) -> None:
        raise ErrorRobot("Calibrar los motores no está disponible por la sala: hazlo en Puente EV3 o en la página.")

    def calibracion(self) -> dict:
        raise ErrorRobot("La calibración de los motores no está disponible por la sala.")

    # --- Ladrillo: sonido, luz, pantalla, botones, batería ----------------------------------

    def tono(self, frecuencia: int, duracion: float = 0.5, volumen: int = 50, esperar: bool = False) -> None:
        """Toca un tono (Hz, segundos, volumen 0-100)."""
        self._orden({"op": "tono", "frecuencia": int(frecuencia), "duracion": int(round(duracion * 1000)),
                     "volumen": int(volumen)})
        if esperar:
            time.sleep(duracion)

    def sonido(self, archivo: str, volumen: int = 50) -> None:
        raise ErrorRobot("Los sonidos de archivo no están disponibles por la sala: usa `tono()`.")

    def parar_sonido(self) -> None:
        self.tono(1, 0.001, 0)

    def volumen(self, valor: int | None = None) -> int:
        """Cambia el volumen (0-100). Por la sala no se puede leer el volumen actual."""
        if valor is None:
            raise ErrorRobot("Por la sala no se puede leer el volumen; indícalo: r.volumen(40).")
        self._orden({"op": "volumen", "volumen": int(valor)})
        return int(valor)

    def led(self, color: str = "verde", modo: str = "fijo") -> None:
        """Luz de los botones: color verde/rojo/naranja/apagado; modo fijo/parpadeo/pulso."""
        self._orden({"op": "led", "color": color, "efecto": modo})

    def pantalla_dibujar(self, acciones: list) -> None:
        """Dibuja varias cosas de una vez: lista de `{"accion": "limpiar"|"texto"|"linea"|"circulo"|"rectangulo"|"pixel", ...}`."""
        self._orden({"op": "pantalla", "acciones": list(acciones)})

    def pantalla_limpiar(self) -> None:
        self.pantalla_dibujar([{"accion": "limpiar"}])

    def pantalla_texto(self, texto: str, x: int = 0, y: int = 0, fuente: int = 0, limpiar: bool = False) -> None:
        """Escribe texto (pantalla de 178×128; fuente 0 normal, 1 pequeña, 2 grande)."""
        acciones = [{"accion": "limpiar"}] if limpiar else []
        acciones.append({"accion": "texto", "texto": str(texto), "x": x, "y": y, "fuente": fuente})
        self.pantalla_dibujar(acciones)

    def pantalla_linea(self, x1: int, y1: int, x2: int, y2: int, borrar: bool = False) -> None:
        self.pantalla_dibujar([{"accion": "linea", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "borrar": borrar}])

    def pantalla_circulo(self, x: int, y: int, radio: int, relleno: bool = False, borrar: bool = False) -> None:
        self.pantalla_dibujar([{"accion": "circulo", "x": x, "y": y, "radio": radio, "relleno": relleno, "borrar": borrar}])

    def pantalla_rectangulo(self, x: int, y: int, ancho: int, alto: int, relleno: bool = False, borrar: bool = False) -> None:
        self.pantalla_dibujar([{"accion": "rectangulo", "x": x, "y": y, "ancho": ancho, "alto": alto,
                                "relleno": relleno, "borrar": borrar}])

    def pantalla_pixel(self, x: int, y: int, borrar: bool = False) -> None:
        self.pantalla_dibujar([{"accion": "pixel", "x": x, "y": y, "borrar": borrar}])

    def botones(self) -> dict:
        """Estado de los botones del ladrillo: arriba, abajo, izquierda, derecha, centro, atras."""
        return dict(self._estado().get("botones") or {})

    def boton(self, nombre: str = "centro") -> bool:
        b = self.botones()
        if nombre not in b:
            raise ErrorRobot(f"No conozco el botón '{nombre}'. Botones: {', '.join(b)}.")
        return bool(b[nombre])

    def esperar_boton(self, nombre: str = "centro", timeout: float | None = None) -> bool:
        """Espera a que se pulse un botón del ladrillo; `False` si se acaba el tiempo."""
        limite = None if timeout is None else time.monotonic() + timeout
        while not self.boton(nombre):
            if limite is not None and time.monotonic() > limite:
                return False
            time.sleep(0.05)
        return True

    def bateria(self) -> dict:
        """`{"voltaje": 7.9, "corriente": 0.18, "porcentaje": 85}` (puede faltar unos segundos tras conectar)."""
        b = self._estado().get("bateria")
        if not b:
            raise ErrorRobot("Todavía no hay lectura de la batería; espera unos segundos.")
        return dict(b)
