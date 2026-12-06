"""Prueba si esta red llega a un servidor TURN y obtiene un candidato «relay» (lo que necesita la red de la universidad).

    python herramientas/probar_turn.py https://ev3-turn.<cuenta>.workers.dev/credenciales

Pide credenciales al servicio, y para cada URL turn:/turns: intenta una asignación (allocation) con aioice y dice si funcionó y en
cuánto tiempo. Ejecútalo desde la red donde fallaba WebRTC (EAFIT). Lo importante: que `turns:…:443` dé «OK».
"""
from __future__ import annotations

import asyncio
import re
import sys
import time

import aioice
from aioice import TransportPolicy

from ev3_webrtc.turn import pedir_servidores_ice

TURN = re.compile(r"^(turns?):([^:?]+)(?::(\d+))?(?:\?transport=(\w+))?$")


def destinos(servidores: list[dict]):
    for s in servidores:
        urls = [s["urls"]] if isinstance(s["urls"], str) else s["urls"]
        for u in urls:
            m = TURN.match(u)
            if m and s.get("username"):
                esquema, host, puerto, transporte = m.groups()
                ssl = esquema == "turns"
                yield u, host, int(puerto or (5349 if ssl else 3478)), (transporte or ("tcp" if ssl else "udp")), ssl, s["username"], s["credential"]


async def probar(u, host, puerto, transporte, ssl, usuario, clave) -> bool:
    c = aioice.Connection(ice_controlling=True, turn_server=(host, puerto), turn_username=usuario, turn_password=clave,
                          turn_ssl=ssl, turn_transport=transporte, transport_policy=TransportPolicy.RELAY)
    t0 = time.monotonic()
    try:
        await asyncio.wait_for(c.gather_candidates(), 12)
        relay = [x for x in c.local_candidates if x.type == "relay"]
        ok = bool(relay)
        print(f"{'OK  ' if ok else 'FALLA'} {u}  ({time.monotonic() - t0:.1f} s)" + (f"  relay {relay[0].host}:{relay[0].port}" if ok else "  sin candidato relay"))
        return ok
    except Exception as exc:  # noqa: BLE001
        print(f"FALLA {u}  ({type(exc).__name__}: {exc or 'tiempo agotado'})")
        return False
    finally:
        await c.close()


async def main(url: str) -> int:
    servidores = pedir_servidores_ice(url)
    print(f"Credenciales recibidas: {sum(len([s['urls']] if isinstance(s['urls'], str) else s['urls']) for s in servidores)} URLs ICE")
    resultados = [await probar(*d) for d in destinos(servidores)]
    print("\nResultado:", "hay al menos un camino por TURN" if any(resultados) else "ningún camino por TURN desde esta red")
    return 0 if any(resultados) else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(asyncio.run(main(sys.argv[1])))
