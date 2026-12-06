"""Credenciales TURN: pide a un servicio (el Worker de `turn/worker` o `turn/credenciales.py` de EV3 Web) los servidores ICE temporales.

El servicio responde `{"iceServers": [...]}` (lo mismo que espera la página). Sin dependencias: usa `urllib` en un hilo.
"""
from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request

STUN_POR_DEFECTO = [{"urls": "stun:stun.l.google.com:19302"}]


def pedir_servidores_ice(url: str, timeout: float = 8.0) -> list[dict]:
    """Servidores ICE del servicio de credenciales (bloqueante). Lanza ConnectionError con un mensaje en español."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "ev3-webrtc"}), timeout=timeout) as r:
            datos = json.load(r)
    except urllib.error.HTTPError as exc:
        raise ConnectionError(f"El servicio de credenciales TURN respondió HTTP {exc.code}.") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise ConnectionError(f"No se pudieron obtener las credenciales TURN de {url}: {getattr(exc, 'reason', exc)}") from None
    servidores = datos.get("iceServers")
    if not isinstance(servidores, list):
        raise ConnectionError("La respuesta del servicio TURN no trae iceServers.")
    return servidores


# aiortc usa UN solo servidor TURN (el primero válido) y un solo STUN. Orden de preferencia: lo que atraviesa la red más cerrada primero
# (TLS por 443 es lo único que sale de la red de la universidad).


def _puntaje(url: str) -> tuple:
    u = url.lower()
    return (not (u.startswith("turns:") and ":443" in u),      # turns:...:443 primero
            not u.startswith("turns:"),                       # luego cualquier turns:
            "transport=udp" in u and ":443" in u,             # UDP 443 no lo soporta aiortc de forma fiable: al final
            "transport=tcp" not in u)                         # luego TCP antes que UDP


def para_python(servidores: list[dict]) -> list[dict]:
    """Deja lo que aiortc puede usar: un solo TURN (la ruta más robusta) y, si hay TURN, sin STUN (el STUN tarda 5 s en equipos con
    interfaces sin salida y el relay ya cubre todos los casos). Sin TURN, se devuelve tal cual."""
    turn = []
    for s in servidores:
        urls = [s["urls"]] if isinstance(s["urls"], str) else list(s["urls"])
        if s.get("username"):
            turn += [(u, s) for u in urls if u.lower().startswith(("turn:", "turns:"))]
    if not turn:
        return servidores
    url, srv = min(turn, key=lambda x: _puntaje(x[0]))
    return [{"urls": [url], "username": srv["username"], "credential": srv["credential"]}]


async def servidores_ice(url: str | None, base: list[dict] | None = None) -> list[dict]:
    """`base` (STUN por defecto) más los servidores TURN del servicio, si hay URL."""
    base = list(STUN_POR_DEFECTO if base is None else base)
    if not url:
        return base
    return para_python(base + await asyncio.to_thread(pedir_servidores_ice, url))
