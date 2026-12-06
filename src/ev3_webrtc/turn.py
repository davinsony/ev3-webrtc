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


async def servidores_ice(url: str | None, base: list[dict] | None = None) -> list[dict]:
    """`base` (STUN por defecto) más los servidores TURN del servicio, si hay URL."""
    base = list(STUN_POR_DEFECTO if base is None else base)
    if not url:
        return base
    return base + await asyncio.to_thread(pedir_servidores_ice, url)
