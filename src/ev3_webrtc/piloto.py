"""
Piloto WebRTC en Python (aiortc), equivalente a ControlRemoto de
src/remoto/webrtc.ts: entra en la sala del celular sobre el robot, recibe el
estado por el DataChannel «control» y envía órdenes, latidos y pedidos de foto.
El video no se recibe (la transceptora se marca «inactive»): las fotos van por
el DataChannel.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Callable

from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from aiortc.sdp import candidate_from_sdp

from .senalizacion import Senalizacion

log = logging.getLogger("ev3_webrtc.piloto")

LATIDO_S = 0.25
SALUDO_S = 3.0
TIMEOUT_ORDEN_S = 3.0
TIMEOUT_ACCION_S = 5.0


def _duracion(s: float) -> str:
    return f"{int(s)} s" if s < 90 else f"{round(s / 60)} min"


class Piloto:
    def __init__(self, broker: str, servidores_ice: list[dict]):
        self.broker = broker
        self.servidores_ice = servidores_ice
        self._reemplazado = False   # otro piloto tomó el control: no se vuelve a pedir el puesto
        self.rol = "piloto"        # «pasajero»: solo ve (el robot rechaza lo que mande)
        self.video: dict | None = None      # último {activo, disponible} que informó el robot
        self.pasajeros = 0                  # pasajeros que informa el robot
        self.tomar = False       # al saludar, pedir el control aunque otro piloto lo tenga
        self._senal: Senalizacion | None = None
        self._pc: RTCPeerConnection | None = None
        self._canal = None
        self._robot: str | None = None
        self._sdp_oferta: str | None = None
        self._ultimo: dict | None = None
        self._id = 1
        self._pendientes: dict[int, asyncio.Future] = {}
        self._fotos: dict[int, tuple[dict[int, str], asyncio.Future]] = {}
        #: Última lista de celulares de la sala (la reparte el robot cada 200 ms) y cuándo llegó.
        self.celulares: tuple[list[dict], float] | None = None
        self._tareas: list[asyncio.Task] = []
        self.fase = "apagado"
        self.mensaje = ""
        self.al_registro: Callable[[str], None] | None = None

    # --- Estado ----------------------------------------------------------------------

    def estado(self) -> dict | None:
        return self._ultimo

    def _cambiar(self, fase: str | None = None, mensaje: str | None = None) -> None:
        if fase:
            self.fase = fase
        if mensaje is not None:
            self.mensaje = mensaje

    # --- Sala ------------------------------------------------------------------------

    async def entrar(self, codigo: str) -> None:
        await self.salir()
        self._reemplazado = False
        self._senal = Senalizacion(self.broker)
        self._senal.al_mensaje = lambda m, de: self._tarea(self._al_senal(m, de))
        self._senal.al_cerrar = lambda m: self._cambiar(mensaje=m)
        await self._senal.entrar(codigo)
        self._cambiar("esperando", "Buscando el robot en la sala…")
        self._tareas += [asyncio.create_task(self._saludar()), asyncio.create_task(self._latir())]

    def _tarea(self, corrutina) -> None:
        t = asyncio.create_task(corrutina)
        self._tareas.append(t)
        t.add_done_callback(lambda x: self._tareas.remove(x) if x in self._tareas else None)

    async def _saludar(self) -> None:
        while True:
            if self.fase == "esperando" and self._senal and not self._reemplazado:
                await self._senal.enviar({"tipo": "hola", "rol": self.rol, **({"tomar": True} if self.tomar and self.rol == "piloto" else {})})
            await asyncio.sleep(SALUDO_S)

    async def _latir(self) -> None:
        while True:
            self._enviar_canal({"t": "latido"})
            await asyncio.sleep(LATIDO_S)

    async def _al_senal(self, m: dict, de: str) -> None:
        try:
            tipo = m.get("tipo")
            if tipo == "oferta":
                if de == self._robot and m.get("sdp") == self._sdp_oferta:
                    return  # oferta reenviada: ya se respondió
                await self._aceptar_oferta(m["sdp"], de)
            elif tipo == "ice" and de == self._robot and self._pc:
                await self._agregar_ice(m.get("candidato") or {})
            elif tipo == "ocupado":
                s = m.get("inactivoS")
                extra = f" (sin dar órdenes hace {_duracion(s)})" if isinstance(s, (int, float)) and s >= 5 else ""
                if m.get("motivo") == "pasajeros_llenos":
                    self._cambiar(mensaje="La sala ya tiene el máximo de pasajeros.")
                else:
                    self._cambiar(mensaje=f"El robot ya tiene otro piloto conectado{extra}. Ciérralo, o entra con tomar_control=True.")
            elif tipo == "adios" and m.get("motivo") == "reemplazado":
                # Puede llegar después de que el canal ya se cerró (el robot cierra el par justo tras avisar).
                self._reemplazado = True
                await self._cerrar_par("Otro piloto tomó el control.")
                self._cambiar("esperando", "Otro piloto tomó el control.")
            elif tipo == "adios" and de == self._robot:
                await self._cerrar_par("El robot salió de la sala.")
        except Exception as exc:  # noqa: BLE001
            log.warning("Error de señalización: %s", exc)
            await self._cerrar_par(f"Error al negociar la conexión: {exc}")

    async def _aceptar_oferta(self, sdp: str, robot: str) -> None:
        await self._cerrar_par()
        self._robot, self._sdp_oferta = robot, sdp
        servidores = [RTCIceServer(urls=s["urls"], username=s.get("username"), credential=s.get("credential"))
                      for s in self.servidores_ice]
        pc = RTCPeerConnection(RTCConfiguration(iceServers=servidores))
        self._pc = pc
        self._cambiar("conectando", "Conectando con el robot…")

        @pc.on("datachannel")
        def _canal(canal) -> None:
            self._canal = canal

            @canal.on("message")
            def _mensaje(datos) -> None:
                self._al_canal(datos)

            @canal.on("close")
            def _cerrado() -> None:
                self._tarea(self._cerrar_par("Se cerró el canal con el robot."))

            if canal.readyState == "open":
                self._cambiar("conectado", "Conectado al robot.")
            else:
                canal.on("open", lambda: self._cambiar("conectado", "Conectado al robot."))

        @pc.on("connectionstatechange")
        async def _estado() -> None:
            if pc.connectionState == "failed":
                await self._cerrar_par("No se pudo establecer la conexión (prueba con un servidor TURN).")

        await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type="offer"))
        # Sin video: las fotos van por el DataChannel.
        for t in pc.getTransceivers():
            if t.kind in ("video", "audio"):
                t.direction = "inactive"
        respuesta = await pc.createAnswer()
        await pc.setLocalDescription(respuesta)  # aiortc reúne aquí todos los candidatos
        if self._senal and self._pc is pc:
            await self._senal.enviar({"tipo": "respuesta", "sdp": pc.localDescription.sdp}, robot)
        # El canal pudo abrirse antes de registrar el oyente «open».
        if self._canal is not None and self._canal.readyState == "open":
            self._cambiar("conectado", "Conectado al robot.")

    async def _agregar_ice(self, c: dict) -> None:
        texto = c.get("candidate") or ""
        if not texto or self._pc is None:
            return
        cand = candidate_from_sdp(texto.split(":", 1)[1] if texto.startswith("candidate:") else texto)
        cand.sdpMid = c.get("sdpMid")
        cand.sdpMLineIndex = c.get("sdpMLineIndex")
        with contextlib.suppress(Exception):
            await self._pc.addIceCandidate(cand)

    # --- Canal -------------------------------------------------------------------------

    def _al_canal(self, datos) -> None:
        try:
            m = json.loads(datos)
        except (TypeError, ValueError):
            return
        t = m.get("t")
        if t == "estado":
            self._ultimo = m.get("estado")
            if self.fase != "conectado":
                self._cambiar("conectado", "Conectado al robot.")
        elif t == "celulares":
            lecturas = m.get("lecturas")
            if isinstance(lecturas, list):
                validas = [x for x in lecturas if isinstance(x, dict) and isinstance(x.get("id"), str)
                           and isinstance(x.get("rol"), str)][:8]
                self.celulares = (validas, time.monotonic())
        elif t == "video":
            self.video = {"activo": bool(m.get("activo")), "disponible": bool(m.get("disponible", m.get("activo")))}
        elif t == "pasajeros":
            self.pasajeros = int(m.get("n") or 0)
        elif t == "registro":
            if self.al_registro:
                self.al_registro(f"[robot] {m.get('mensaje', '')}")
        elif t == "resultado":
            f = self._pendientes.pop(m.get("id"), None)
            if f and not f.done():
                if m.get("ok"):
                    f.set_result(None)
                else:
                    f.set_exception(RuntimeError(m.get("error") or "El robot no pudo cumplir la orden."))
        elif t == "foto_parte":
            entrada = self._fotos.get(m.get("id"))
            if entrada:
                partes, f = entrada
                partes[m["i"]] = m["datos"]
                if len(partes) == m["n"] and not f.done():
                    self._fotos.pop(m["id"], None)
                    f.set_result("".join(partes[i] for i in range(m["n"])))
        elif t == "foto_error":
            entrada = self._fotos.pop(m.get("id"), None)
            if entrada and not entrada[1].done():
                entrada[1].set_exception(RuntimeError(m.get("error") or "No se pudo tomar la foto."))

    def _enviar_canal(self, m: dict) -> bool:
        c = self._canal
        if c is None or c.readyState != "open":
            return False
        c.send(json.dumps(m, separators=(",", ":")))
        return True

    def _solo_piloto(self) -> None:
        if self.rol == "pasajero":
            raise RuntimeError("Eres pasajero: solo puedes ver.")

    async def ejecutar(self, orden: dict) -> None:
        self._solo_piloto()
        await self._pedir({"t": "orden", "orden": orden}, TIMEOUT_ORDEN_S, "El robot remoto no respondió a tiempo.")

    async def accion(self, accion: dict) -> None:
        """Cara, voz o linterna de los celulares del robot (src/celular/acciones.ts)."""
        self._solo_piloto()
        await self._pedir({"t": "accion", "accion": accion}, TIMEOUT_ACCION_S,
                          "El robot no respondió a la acción (¿la página del robot está actualizada?).")

    async def _pedir(self, mensaje: dict, timeout: float, al_vencer: str) -> None:
        ident = self._id
        self._id += 1
        f = asyncio.get_running_loop().create_future()
        self._pendientes[ident] = f
        if not self._enviar_canal({**mensaje, "id": ident}):
            self._pendientes.pop(ident, None)
            raise RuntimeError("No hay conexión con el robot remoto.")
        try:
            await asyncio.wait_for(f, timeout)
        except asyncio.TimeoutError:
            raise RuntimeError(al_vencer) from None
        finally:
            self._pendientes.pop(ident, None)

    async def parar_todo(self) -> None:
        with contextlib.suppress(Exception):
            await self.ejecutar({"op": "parar", "freno": True})

    def usar_camara(self, modo: str) -> bool:
        """Pide al robot otra cámara: «trasera», «frontal» o «ambas»."""
        return self.rol == "piloto" and self._enviar_canal({"t": "camara", "frontal": modo == "frontal", "modo": modo})

    async def foto(self, ancho: int = 640, timeout: float = 8.0) -> str:
        self._solo_piloto()
        ident = self._id
        self._id += 1
        f = asyncio.get_running_loop().create_future()
        self._fotos[ident] = ({}, f)
        if not self._enviar_canal({"t": "foto", "id": ident, "ancho": ancho}):
            self._fotos.pop(ident, None)
            raise RuntimeError("No hay conexión con el robot remoto.")
        try:
            return await asyncio.wait_for(f, timeout)
        except asyncio.TimeoutError:
            raise RuntimeError(
                "El celular del robot no envió la foto a tiempo (¿la página del celular está actualizada?)."
            ) from None
        finally:
            self._fotos.pop(ident, None)

    # --- Cierre ----------------------------------------------------------------------

    async def _cerrar_par(self, motivo: str | None = None) -> None:
        habia = self._pc is not None
        pc, self._pc, self._canal = self._pc, None, None
        self._robot = self._sdp_oferta = None
        self._ultimo = None
        self.celulares = None
        self.video, self.pasajeros = None, 0
        for f in list(self._pendientes.values()) + [f for _, f in self._fotos.values()]:
            if not f.done():
                f.set_exception(RuntimeError("Se perdió la conexión con el robot remoto."))
        self._pendientes.clear()
        self._fotos.clear()
        if pc is not None:
            # aiortc puede quedarse colgado cerrando SCTP/DTLS: se acota la espera.
            with contextlib.suppress(Exception):
                await asyncio.wait_for(pc.close(), 3)
        if habia and self._senal:
            if self._reemplazado:     # el aviso de «reemplazado» no debe pisarlo el cierre del canal, que llega después
                motivo = "Otro piloto tomó el control."
            self._cambiar("esperando", motivo or "Buscando el robot…")

    async def salir(self) -> None:
        if self._senal and self._robot:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._senal.enviar({"tipo": "adios"}, self._robot), 2)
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

ControlRemoto = Piloto  # nombre que usa el MCP
