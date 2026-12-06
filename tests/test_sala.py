"""Anfitrión y piloto aiortc en el mismo proceso, con un broker local y una fuente falsa."""
import asyncio

import pytest

from ev3_webrtc.anfitrion import Anfitrion
from ev3_webrtc.piloto import Piloto

from .broker_falso import BrokerFalso


class FuenteFalsa:
    def __init__(self):
        self.ordenes, self.paradas = [], 0

    def estado(self):
        return {"conexion": "conectado", "nombre": "FALSO", "puertos": {}, "botones": {}, "bateria": None}

    async def ejecutar(self, orden):
        if orden["op"] == "volumen":
            raise RuntimeError("sin volumen")
        self.ordenes.append(orden)

    async def parar_todo(self):
        self.paradas += 1


async def esperar(cond, s=15.0):
    limite = asyncio.get_running_loop().time() + s
    while not cond():
        assert asyncio.get_running_loop().time() < limite, "tiempo agotado"
        await asyncio.sleep(0.05)


@pytest.fixture
async def sala():
    broker = BrokerFalso()
    await broker.iniciar()
    fuente = FuenteFalsa()
    anfitrion = Anfitrion(fuente, broker=broker.url, servidores_ice=[])
    codigo = await anfitrion.abrir()
    pilotos = []

    async def nuevo():
        p = Piloto(broker.url, [])
        pilotos.append(p)
        await p.entrar(codigo)
        return p

    yield anfitrion, fuente, nuevo
    for p in pilotos:
        await p.salir()
    await anfitrion.cerrar()
    await broker.detener()


async def test_estado_orden_y_error(sala):
    anfitrion, fuente, nuevo = sala
    p = await nuevo()
    await esperar(lambda: p.fase == "conectado" and p.estado() is not None)
    assert p.estado()["nombre"] == "FALSO" and anfitrion.fase == "conectado"
    await p.ejecutar({"op": "mover", "motores": ["B"], "velocidad": 50})
    assert fuente.ordenes == [{"op": "mover", "motores": ["B"], "velocidad": 50}]
    with pytest.raises(RuntimeError, match="sin volumen"):
        await p.ejecutar({"op": "volumen", "volumen": 5})
    with pytest.raises(RuntimeError, match="inválida"):
        await p.ejecutar({"op": "borrar_todo"})


async def test_segundo_piloto_ocupado(sala):
    anfitrion, _, nuevo = sala
    p1 = await nuevo()
    await esperar(lambda: p1.fase == "conectado")
    p2 = await nuevo()
    await esperar(lambda: "otro piloto" in p2.mensaje)
    assert p2.fase != "conectado" and anfitrion.fase == "conectado"
    assert "tomar_control" in p2.mensaje


async def test_tomar_el_control(sala):
    anfitrion, fuente, nuevo = sala
    p1 = await nuevo()
    await esperar(lambda: p1.fase == "conectado")
    p2 = Piloto(anfitrion.broker, [])
    p2.tomar = True
    await p2.entrar(anfitrion.codigo)
    try:
        await esperar(lambda: p2.fase == "conectado" and p2.estado() is not None)
        await esperar(lambda: "tomó el control" in p1.mensaje, 5)
        assert p1.fase != "conectado" and fuente.paradas >= 1
    finally:
        await p2.salir()


async def test_watchdog_para_y_libera(sala, monkeypatch):
    import ev3_webrtc.anfitrion as a
    monkeypatch.setattr(a, "WATCHDOG_S", 0.5)
    monkeypatch.setattr(a, "LIBERAR_S", 2.0)
    anfitrion, fuente, nuevo = sala
    p = await nuevo()
    await esperar(lambda: p.fase == "conectado")
    for t in p._tareas:       # el piloto se «cuelga»: deja de latir
        t.cancel()
    antes = fuente.paradas
    await esperar(lambda: fuente.paradas > antes, 5)
    await esperar(lambda: anfitrion.fase == "esperando", 8)


async def test_segundo_piloto_tras_salir_el_primero(sala):
    anfitrion, fuente, nuevo = sala
    p1 = await nuevo()
    await esperar(lambda: p1.fase == "conectado" and p1.estado() is not None)
    await p1.salir()
    await esperar(lambda: anfitrion.fase == "esperando")
    p2 = await nuevo()
    await esperar(lambda: p2.fase == "conectado" and p2.estado() is not None)
    await p2.ejecutar({"op": "parar", "freno": True})
