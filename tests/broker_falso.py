"""Broker MQTT-sobre-WebSocket mínimo para las pruebas (sin red externa): CONNECT, SUBSCRIBE, PUBLISH."""
from __future__ import annotations

import websockets

from ev3_webrtc.senalizacion import LectorMQTT, paquete


class BrokerFalso:
    def __init__(self) -> None:
        self.suscriptores: dict[str, set] = {}
        self.servidor = None
        self.url = ""

    async def iniciar(self) -> None:
        self.servidor = await websockets.serve(self._atender, "127.0.0.1", 0, subprotocols=["mqtt"])
        puerto = self.servidor.sockets[0].getsockname()[1]
        self.url = f"ws://127.0.0.1:{puerto}/"

    async def detener(self) -> None:
        self.servidor.close()
        await self.servidor.wait_closed()

    async def _atender(self, ws) -> None:
        lector = LectorMQTT()
        try:
            async for datos in ws:
                for tipo, _, cuerpo in lector.agregar(datos):
                    if tipo == 1:
                        await ws.send(bytes([0x20, 2, 0, 0]))
                    elif tipo == 8:
                        largo = int.from_bytes(cuerpo[2:4], "big")
                        self.suscriptores.setdefault(cuerpo[4:4 + largo].decode(), set()).add(ws)
                        await ws.send(bytes([0x90, 3]) + cuerpo[:2] + bytes([0]))
                    elif tipo == 3:
                        largo = int.from_bytes(cuerpo[:2], "big")
                        tema = cuerpo[2:2 + largo].decode()
                        for s in list(self.suscriptores.get(tema, ())):
                            await s.send(paquete(0x30, cuerpo))
                    elif tipo == 12:
                        await ws.send(bytes([0xD0, 0]))
        except websockets.ConnectionClosed:
            pass
        finally:
            for s in self.suscriptores.values():
                s.discard(ws)
