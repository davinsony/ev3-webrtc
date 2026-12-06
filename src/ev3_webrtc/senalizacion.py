"""
Señalización de EV3 Web en Python, compatible byte a byte con
src/remoto/senalizacion.ts y src/remoto/mqtt.ts:

- MQTT 3.1.1 mínimo sobre WebSocket seguro (subprotocolo "mqtt"), QoS 0.
- Tema = "ev3web/v1/" + 12 primeros bytes de SHA-256("ev3-web/sala/<código>") en hex.
- Mensajes = base64(iv[12] + AES-GCM(clave, JSON {de, para?, msg})), con la
  clave PBKDF2-SHA256(código, "ev3-web/clave/v1", 200 000 iteraciones).
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
from collections.abc import Callable
from urllib.parse import unquote, urlsplit, urlunsplit

import websockets
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

log = logging.getLogger("ev3_webrtc.senalizacion")

BROKERS_PUBLICOS = (
    "wss://public:public@public.cloud.shiftr.io",
    "wss://broker.emqx.io:8084/mqtt",
    "wss://broker.hivemq.com:8884/mqtt",
)
ALFABETO_SALA = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
LARGO_SALA = 6


def normalizar_codigo(codigo: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", codigo.upper())


def codigo_valido(codigo: str) -> bool:
    return len(codigo) == LARGO_SALA and all(c in ALFABETO_SALA for c in codigo)


def nuevo_codigo_sala() -> str:
    return "".join(ALFABETO_SALA[b % len(ALFABETO_SALA)] for b in os.urandom(LARGO_SALA))


def leer_enlace(texto: str, broker: str | None = None) -> tuple[str, str | None]:
    """Acepta «ABC123» o el enlace «https://…#piloto=ABC123&broker=…»."""
    t = texto.strip()
    piloto = re.search(r"piloto=([A-Za-z0-9]+)", t)
    b = re.search(r"broker=([^&\s]+)", t)
    return normalizar_codigo(piloto.group(1) if piloto else t), broker or (unquote(b.group(1)) if b else None)


def leer_turn(texto: str) -> str | None:
    """El servicio de credenciales TURN del enlace («…&turn=https%3A%2F%2F…»), si lo trae."""
    m = re.search(r"turn=([^&\s]+)", texto)
    return unquote(m.group(1)) if m else None


def separar_broker(broker: str) -> tuple[str, str | None, str | None]:
    """(url sin credenciales, usuario, clave)."""
    p = urlsplit(broker)
    usuario = unquote(p.username) if p.username else None
    clave = unquote(p.password) if p.password else None
    host = p.hostname or ""
    if p.port:
        host += f":{p.port}"
    return urlunsplit((p.scheme, host, p.path or "/", p.query, "")), usuario, clave


def derivar(codigo: str) -> tuple[str, bytes]:
    h = hashlib.sha256(f"ev3-web/sala/{codigo}".encode()).digest()
    tema = "ev3web/v1/" + h[:12].hex()
    clave = hashlib.pbkdf2_hmac("sha256", codigo.encode(), b"ev3-web/clave/v1", 200_000, 32)
    return tema, clave


# --- MQTT --------------------------------------------------------------------------------

def _largo(n: int) -> bytes:
    out = bytearray()
    while True:
        b, n = n % 128, n // 128
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _cadena(s: str | bytes) -> bytes:
    b = s.encode() if isinstance(s, str) else s
    return len(b).to_bytes(2, "big") + b


def paquete(tipo: int, *partes: bytes) -> bytes:
    cuerpo = b"".join(partes)
    return bytes([tipo]) + _largo(len(cuerpo)) + cuerpo


class LectorMQTT:
    """Rearma paquetes MQTT de un flujo de bytes."""

    def __init__(self) -> None:
        self._bufer = b""

    def agregar(self, datos: bytes) -> list[tuple[int, int, bytes]]:
        self._bufer += datos
        paquetes = []
        while len(self._bufer) >= 2:
            mult, largo, i = 1, 0, 1
            while True:
                if i >= len(self._bufer):
                    return paquetes
                b = self._bufer[i]
                largo += (b & 0x7F) * mult
                mult *= 128
                i += 1
                if not b & 0x80:
                    break
            if len(self._bufer) < i + largo:
                break
            primero = self._bufer[0]
            paquetes.append((primero >> 4, primero & 0x0F, self._bufer[i:i + largo]))
            self._bufer = self._bufer[i + largo:]
        return paquetes


class ClienteMQTT:
    def __init__(self, url: str, id_cliente: str, usuario: str | None = None, clave: str | None = None,
                 keep_alive: int = 30):
        self.url, self.id_cliente, self.usuario, self.clave, self.keep_alive = url, id_cliente, usuario, clave, keep_alive
        self._ws = None
        self._temas: dict[str, Callable[[bytes], None]] = {}
        self._id = 1
        self._tareas: list[asyncio.Task] = []
        self.al_cerrar: Callable[[str], None] | None = None

    async def conectar(self, timeout: float = 10.0) -> None:
        try:
            self._ws = await asyncio.wait_for(
                websockets.connect(self.url, subprotocols=["mqtt"], max_size=2**20, ping_interval=None), timeout)
        except (OSError, asyncio.TimeoutError, websockets.WebSocketException) as exc:
            raise ConnectionError(
                f"No se pudo conectar con el servidor de señalización ({self.url}): {exc or 'tiempo agotado'}. "
                "Algunas redes bloquean los puertos distintos del 443."
            ) from None
        banderas = 0x02 | (0x80 if self.usuario else 0) | (0x40 if self.usuario and self.clave else 0)
        carga = [_cadena(self.id_cliente)]
        if self.usuario:
            carga.append(_cadena(self.usuario))
            if self.clave:
                carga.append(_cadena(self.clave))
        cabecera = bytes([0, 4]) + b"MQTT" + bytes([4, banderas]) + self.keep_alive.to_bytes(2, "big")
        await self._ws.send(paquete(0x10, cabecera, *carga))
        lector = LectorMQTT()
        try:
            async with asyncio.timeout(timeout):
                while True:
                    datos = await self._ws.recv()
                    for tipo, _, cuerpo in lector.agregar(datos if isinstance(datos, bytes) else datos.encode()):
                        if tipo == 2:
                            if len(cuerpo) >= 2 and cuerpo[1] != 0:
                                raise ConnectionError(f"El servidor de señalización rechazó la conexión (código {cuerpo[1]}).")
                            self._lector = lector
                            self._tareas = [asyncio.create_task(self._leer()), asyncio.create_task(self._latir())]
                            return
        except TimeoutError:
            await self._ws.close()
            raise ConnectionError("El servidor de señalización no respondió.") from None

    async def _leer(self) -> None:
        try:
            async for datos in self._ws:
                for tipo, _, cuerpo in self._lector.agregar(datos if isinstance(datos, bytes) else datos.encode()):
                    if tipo == 3:
                        largo = int.from_bytes(cuerpo[:2], "big")
                        tema = cuerpo[2:2 + largo].decode()
                        f = self._temas.get(tema)
                        if f:
                            f(cuerpo[2 + largo:])
        except websockets.WebSocketException:
            pass
        if self.al_cerrar:
            self.al_cerrar("Se cerró la conexión con el servidor de señalización.")

    async def _latir(self) -> None:
        with contextlib.suppress(websockets.WebSocketException, asyncio.CancelledError):
            while True:
                await asyncio.sleep(self.keep_alive / 2)
                await self._ws.send(bytes([0xC0, 0]))

    async def suscribir(self, tema: str, f: Callable[[bytes], None]) -> None:
        self._temas[tema] = f
        ident = self._id
        self._id += 1
        await self._ws.send(paquete(0x82, ident.to_bytes(2, "big"), _cadena(tema), bytes([0])))

    async def publicar(self, tema: str, datos: bytes | str) -> None:
        if self._ws is None:
            return
        carga = datos.encode() if isinstance(datos, str) else datos
        with contextlib.suppress(websockets.WebSocketException):
            await self._ws.send(paquete(0x30, _cadena(tema), carga))

    async def cerrar(self) -> None:
        for t in self._tareas:
            t.cancel()
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._ws.send(bytes([0xE0, 0])), 2)
                await asyncio.wait_for(self._ws.close(), 2)
        self._ws = None


# --- Señalización cifrada ---------------------------------------------------------------

class Senalizacion:
    def __init__(self, broker: str):
        self.broker = broker
        self.id = base64.b64encode(secrets.token_bytes(6)).decode()
        self._mqtt: ClienteMQTT | None = None
        self._tema = ""
        self._aes: AESGCM | None = None
        self.al_mensaje: Callable[[dict, str], None] | None = None
        self.al_cerrar: Callable[[str], None] | None = None

    async def entrar(self, codigo: str) -> None:
        tema, clave = await asyncio.to_thread(derivar, codigo)
        self._tema, self._aes = tema, AESGCM(clave)
        url, usuario, contrasena = separar_broker(self.broker)
        self._mqtt = ClienteMQTT(url, "ev3web-" + re.sub(r"[^A-Za-z0-9]", "", self.id), usuario, contrasena)
        self._mqtt.al_cerrar = lambda m: self.al_cerrar and self.al_cerrar(m)
        await self._mqtt.conectar()
        await self._mqtt.suscribir(tema, self._recibir)

    def _recibir(self, datos: bytes) -> None:
        if self._aes is None:
            return
        try:
            todo = base64.b64decode(datos)
            sobre = json.loads(self._aes.decrypt(todo[:12], todo[12:], None))
        except Exception as exc:  # noqa: BLE001 - mensaje de otra sala o alterado
            log.debug("Mensaje descartado (%s)", type(exc).__name__)
            return
        log.debug("Mensaje %s de %s", sobre.get("msg", {}).get("tipo"), sobre.get("de"))
        if sobre.get("de") == self.id or (sobre.get("para") and sobre["para"] != self.id):
            return
        if self.al_mensaje:
            self.al_mensaje(sobre.get("msg", {}), sobre.get("de", ""))

    async def enviar(self, msg: dict, para: str | None = None) -> None:
        if self._mqtt is None or self._aes is None:
            return
        sobre = {"de": self.id, "para": para, "msg": msg} if para else {"de": self.id, "msg": msg}
        iv = os.urandom(12)
        cifrado = self._aes.encrypt(iv, json.dumps(sobre, separators=(",", ":")).encode(), None)
        await self._mqtt.publicar(self._tema, base64.b64encode(iv + cifrado).decode())

    async def cerrar(self) -> None:
        with contextlib.suppress(Exception):
            await self.enviar({"tipo": "adios"})
        if self._mqtt:
            await self._mqtt.cerrar()
        self._mqtt = None
