"""Interoperabilidad: el ControlRemoto de la página (TS, en Node con werift) contra este anfitrión."""
import asyncio
import shutil
from pathlib import Path

import pytest

from ev3_webrtc.anfitrion import Anfitrion

from .broker_falso import BrokerFalso
from .test_sala import FuenteFalsa

WEB = Path(__file__).resolve().parents[2] / "ev3-web"

pytestmark = pytest.mark.skipif(
    not (WEB / "node_modules").exists() or shutil.which("npx") is None, reason="falta ev3-web con npm install")


async def test_piloto_ts_con_anfitrion_python():
    broker = BrokerFalso()
    await broker.iniciar()
    fuente = FuenteFalsa()
    anfitrion = Anfitrion(fuente, broker=broker.url, servidores_ice=[])
    codigo = await anfitrion.abrir()
    try:
        proc = await asyncio.create_subprocess_shell(
            f'npx tsx tests/e2e/piloto-simulado.ts {codigo} {broker.url}', cwd=WEB,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        salida, _ = await asyncio.wait_for(proc.communicate(), 60)
        texto = salida.decode(errors="replace")
        assert "ESTADO FALSO" in texto and "ORDEN ok" in texto and "FIN" in texto, texto
        assert fuente.ordenes == [{"op": "mover", "motores": ["B"], "velocidad": 40}]
        limite = asyncio.get_running_loop().time() + 10
        while anfitrion.fase != "esperando":  # el piloto salió: la sala queda libre (por «adios» o por falta de latidos)
            assert asyncio.get_running_loop().time() < limite, anfitrion.fase
            await asyncio.sleep(0.1)
    finally:
        await anfitrion.cerrar()
        await broker.detener()


async def test_pasajero_ts_con_anfitrion_python():
    """Un pasajero de la página recibe el estado, su orden se rechaza y el anfitrión Python no la ejecuta."""
    broker = BrokerFalso()
    await broker.iniciar()
    fuente = FuenteFalsa()
    anfitrion = Anfitrion(fuente, broker=broker.url, servidores_ice=[])
    codigo = await anfitrion.abrir()
    try:
        proc = await asyncio.create_subprocess_shell(
            f'npx tsx tests/e2e/piloto-simulado.ts {codigo} {broker.url} pasajero', cwd=WEB,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        salida, _ = await asyncio.wait_for(proc.communicate(), 60)
        texto = salida.decode(errors="replace")
        assert "ESTADO FALSO" in texto and "ORDEN error: Eres pasajero" in texto and "FIN" in texto, texto
        assert fuente.ordenes == []
    finally:
        await anfitrion.cerrar()
        await broker.detener()
