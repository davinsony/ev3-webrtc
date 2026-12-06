"""
Anfitrión de sala en Python (aiortc): el lado del robot, equivalente a AnfitrionRobot de
ev3-web/src/remoto/webrtc.ts sin cámara ni celulares.

Crea la sala (código de 6 caracteres), espera a un piloto (la página de EV3 Web, el MCP o un
notebook de Colab), le ofrece una conexión WebRTC con el DataChannel «control» y le envía el
estado a 10 Hz. Del piloto recibe latidos y órdenes. Un solo piloto a la vez.

El anfitrión no sabe nada del EV3: trabaja con una «fuente» mínima (ver `Fuente`). Webots,
el Puente o una prueba entregan la suya.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Callable
from typing import Protocol

from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from aiortc.sdp import candidate_from_sdp

from .senalizacion import BROKERS_PUBLICOS, Senalizacion, nuevo_codigo_sala

log = logging.getLogger("ev3_webrtc.anfitrion")

ESTADO_HZ = 10
WATCHDOG_S = 1.0       # sin latidos: se paran los motores
LIBERAR_S = 5.0        # sin latidos: se suelta al piloto (reconexiones que dejan pilotos zombis)
TOPE_BUFER = 64 * 1024
OPS = {"mover", "mover_varios", "mover_grados", "mover_tiempo", "parar", "reiniciar",
       "modo", "tono", "volumen", "led", "pantalla", "conducir"}


class Fuente(Protocol):
    """Lo que el anfitrión necesita del robot (real o simulado)."""

    def estado(self) -> dict:
        """Foto del robot con la forma de EstadoRobot de EV3 Web (puertos, botones, batería…)."""

    async def ejecutar(self, orden: dict) -> None:
        """Cumple una orden de EV3 Web; si no puede, lanza una excepción con el motivo."""

    async def parar_todo(self) -> None:
        """Para todos los motores."""


class Anfitrion:
    def __init__(self, fuente: Fuente, broker: str = BROKERS_PUBLICOS[0],
                 servidores_ice: list[dict] | None = None, codigo: str | None = None):
        self.fuente = fuente
        self.broker = broker
        self.servidores_ice = servidores_ice if servidores_ice is not None else [{"urls": "stun:stun.l.google.com:19302"}]
        self.codigo = codigo or nuevo_codigo_sala()
        self.fase = "apagado"          # apagado | esperando | conectando | conectado
        self.mensaje = ""
        self.al_cambiar: Callable[[], None] | None = None
        self._senal: Senalizacion | None = None
        self._pc: RTCPeerConnection | None = None
        self._canal = None
        self._piloto: str | None = None
        self._ultimo_latido = 0.0
        self._ultima_actividad = 0.0         # última orden (o conexión) del piloto actual
        self._detenido = False
        self._tareas: list[asyncio.Task] = []
        self._ice_antes: list[dict] = []     # candidatos del piloto que llegan antes de su respuesta
        self._orden_senal = asyncio.Lock()  # los mensajes de señalización se atienden en el orden en que llegan

    # --- Ciclo de vida -------------------------------------------------------------

    async def abrir(self) -> str:
        """Entra al broker y queda esperando pilotos. Devuelve el código de la sala."""
        self._senal = Senalizacion(self.broker)
        self._senal.al_mensaje = lambda m, de: self._tarea(self._al_senal(m, de))
        self._senal.al_cerrar = lambda m: self._cambiar(mensaje=m)
        await self._senal.entrar(self.codigo)
        self._cambiar("esperando", f"Sala {self.codigo} abierta; esperando al piloto.")
        self._tareas += [asyncio.create_task(self._enviar_estados()), asyncio.create_task(self._vigilar())]
        return self.codigo

    async def cerrar(self) -> None:
        if self._senal and self._piloto:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._senal.enviar({"tipo": "adios"}, self._piloto), 2)
        await self._cerrar_par()
        actual = asyncio.current_task()
        for t in list(self._tareas):
            if t is not actual:
                t.cancel()
        self._tareas.clear()
        if self._senal:
            await self._senal.cerrar()
        self._senal = None
        self._cambiar("apagado", "")

    def _cambiar(self, fase: str | None = None, mensaje: str | None = None) -> None:
        if fase:
            self.fase = fase
        if mensaje is not None:
            self.mensaje = mensaje
        if self.al_cambiar:
            self.al_cambiar()

    def _tarea(self, corrutina) -> None:
        t = asyncio.create_task(corrutina)
        self._tareas.append(t)
        t.add_done_callback(lambda x: self._tareas.remove(x) if x in self._tareas else None)

    # --- Señalización --------------------------------------------------------------

    async def _al_senal(self, m: dict, de: str) -> None:
        async with self._orden_senal:
            await self._atender_senal(m, de)

    async def _atender_senal(self, m: dict, de: str) -> None:
        try:
            tipo = m.get("tipo")
            if tipo == "hola" and m.get("rol") == "piloto":
                await self._al_hola(de, bool(m.get("tomar")))
            elif de == self._piloto and self._pc is not None:
                if tipo == "respuesta":
                    await self._pc.setRemoteDescription(RTCSessionDescription(sdp=m["sdp"], type="answer"))
                    antes, self._ice_antes = self._ice_antes, []
                    for c in antes:
                        await self._agregar_ice(c)
                elif tipo == "ice":
                    if self._pc.remoteDescription is None:
                        self._ice_antes.append(m.get("candidato") or {})
                    else:
                        await self._agregar_ice(m.get("candidato") or {})
                elif tipo == "adios":
                    await self._cerrar_par("El piloto salió.")
        except Exception as exc:  # noqa: BLE001
            log.warning("Error de señalización: %s", exc)
            await self._cerrar_par(f"Error al negociar la conexión: {exc}")

    async def _al_hola(self, de: str, tomar: bool = False) -> None:
        if self._piloto and self._piloto != de and self.fase == "conectado":
            if not tomar:
                inactivo = round(time.monotonic() - self._ultima_actividad)
                await self._senal.enviar({"tipo": "ocupado", "inactivoS": inactivo}, de)
                return
            # El nuevo piloto pidió explícitamente el control (p. ej. una pestaña olvidada tiene el puesto).
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._senal.enviar({"tipo": "adios", "motivo": "reemplazado"}, self._piloto), 2)
        pc = self._pc
        if self._piloto == de and pc and pc.connectionState not in ("failed", "closed"):
            # El piloto repite el saludo mientras espera: no se reinicia, se reenvía la oferta.
            if pc.localDescription and self.fase != "conectado":
                await self._senal.enviar({"tipo": "oferta", "sdp": pc.localDescription.sdp}, de)
            return
        await self._crear_conexion(de)

    async def _crear_conexion(self, piloto: str) -> None:
        await self._cerrar_par()
        self._piloto = piloto
        self._ice_antes = []
        servidores = [RTCIceServer(urls=s["urls"], username=s.get("username"), credential=s.get("credential"))
                      for s in self.servidores_ice]
        pc = RTCPeerConnection(RTCConfiguration(iceServers=servidores))
        self._pc = pc
        self._cambiar("conectando", "Conectando con el piloto…")
        canal = pc.createDataChannel("control", ordered=True)
        self._canal = canal

        @canal.on("open")
        def _abierto() -> None:
            self._ultimo_latido = self._ultima_actividad = time.monotonic()
            self._detenido = False
            self._cambiar("conectado", "Piloto conectado.")

        @canal.on("close")
        def _cerrado() -> None:
            if self._canal is canal:
                self._tarea(self._cerrar_par("Se cerró el canal con el piloto."))

        @canal.on("message")
        def _mensaje(datos) -> None:
            self._tarea(self._al_canal(datos))

        @pc.on("connectionstatechange")
        async def _estado() -> None:
            if pc is not self._pc:
                return
            if pc.connectionState == "failed":
                await self._cerrar_par("No se pudo establecer la conexión (hace falta un servidor TURN).")
            elif pc.connectionState == "disconnected":
                await self._parar()

        await pc.setLocalDescription(await pc.createOffer())  # aiortc reúne aquí todos los candidatos
        if self._pc is pc and self._senal:
            await self._senal.enviar({"tipo": "oferta", "sdp": pc.localDescription.sdp}, piloto)

    async def _agregar_ice(self, c: dict) -> None:
        texto = c.get("candidate") or ""
        if not texto or self._pc is None:
            return
        cand = candidate_from_sdp(texto.split(":", 1)[1] if texto.startswith("candidate:") else texto)
        cand.sdpMid = c.get("sdpMid")
        cand.sdpMLineIndex = c.get("sdpMLineIndex")
        with contextlib.suppress(Exception):
            await self._pc.addIceCandidate(cand)

    # --- Canal ---------------------------------------------------------------------

    async def _al_canal(self, datos) -> None:
        try:
            m = json.loads(datos)
        except (TypeError, ValueError):
            return
        t = m.get("t")
        if t == "latido":
            self._ultimo_latido = time.monotonic()
            self._detenido = False
        elif t == "orden":
            self._ultimo_latido = self._ultima_actividad = time.monotonic()
            orden = m.get("orden")
            try:
                if not isinstance(orden, dict) or orden.get("op") not in OPS:
                    raise ValueError("Orden inválida.")
                await self.fuente.ejecutar(orden)
                self._enviar({"t": "resultado", "id": m.get("id"), "ok": True})
            except Exception as exc:  # noqa: BLE001
                self._enviar({"t": "resultado", "id": m.get("id"), "ok": False, "error": str(exc) or type(exc).__name__})

    def _enviar(self, m: dict) -> None:
        c = self._canal
        if c is not None and c.readyState == "open":
            c.send(json.dumps(m, separators=(",", ":")))

    async def _enviar_estados(self) -> None:
        while True:
            c = self._canal
            if c is not None and c.readyState == "open" and c.bufferedAmount < TOPE_BUFER:
                try:
                    self._enviar({"t": "estado", "estado": self.fuente.estado()})
                except Exception as exc:  # noqa: BLE001
                    log.warning("No se pudo leer el estado: %s", exc)
            await asyncio.sleep(1 / ESTADO_HZ)

    async def _vigilar(self) -> None:
        while True:
            await asyncio.sleep(0.1)
            if self.fase != "conectado":
                continue
            sin = time.monotonic() - self._ultimo_latido
            if sin > LIBERAR_S:
                await self._cerrar_par("El piloto dejó de dar señales; sala libre.")
            elif sin > WATCHDOG_S and not self._detenido:
                self._detenido = True
                await self._parar()
                log.info("Sin noticias del piloto en %.1f s; motores parados.", WATCHDOG_S)

    async def _parar(self) -> None:
        with contextlib.suppress(Exception):
            await self.fuente.parar_todo()

    # --- Cierre del par ------------------------------------------------------------

    async def _cerrar_par(self, motivo: str | None = None) -> None:
        habia = self._pc is not None
        pc, self._pc, self._canal, self._piloto = self._pc, None, None, None
        if habia:
            await self._parar()
        if pc is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(pc.close(), 3)  # aiortc puede colgarse cerrando SCTP/DTLS
        if habia and self._senal:
            self._cambiar("esperando", motivo or f"Sala {self.codigo} abierta; esperando al piloto.")
