"""El Robot de notebooks contra un anfitrión con un EV3 simulado «realista» (estado con puertos, modos y movimiento)."""
import asyncio
import threading
import time

import pytest

from ev3_webrtc import Robot
from ev3_webrtc.anfitrion import Anfitrion
from ev3_webrtc.robot import ErrorRobot

from .broker_falso import BrokerFalso


def puerto_vacio():
    return {"id": None, "tipo": None, "modo": None, "valor": None}


class EV3Falso:
    """Fuente con puertos 1 touch, 2 color, 3 gyro, 4 ultrasonic, A y B motores grandes."""

    def __init__(self):
        p = {n: puerto_vacio() for n in "1234ABCD"}
        p["1"] = {"id": 16, "tipo": "touch", "modo": "presionado", "valor": False, "modos": ["presionado", "golpes"]}
        p["2"] = {"id": 29, "tipo": "color", "modo": "color", "valor": "rojo", "modos": ["color", "reflejado", "ambiente", "rgb"]}
        p["3"] = {"id": 32, "tipo": "gyro", "modo": "angulo", "valor": 0, "modos": ["angulo", "velocidad"]}
        p["4"] = {"id": 30, "tipo": "ultrasonic", "modo": "distancia", "valor": 0.42, "modos": ["distancia"]}
        for m in "AB":
            p[m] = {"id": 7, "tipo": "motor_grande", "modo": "posicion", "valor": 0, "familia": "motor", "ocupado": False,
                    "velocidad": 0}
        self.puertos = p
        self.pausa = False
        self.ordenes = []
        self.botones = {b: False for b in ("arriba", "abajo", "izquierda", "derecha", "centro", "atras")}
        self.cerrojo = threading.Lock()

    def estado(self):
        with self.cerrojo:
            import copy
            return {"conexion": "conectado", "transporte": "falso", "nombre": "FALSO", "firmware": "1", "latenciaMs": 1, "hz": 10,
                    "led": {"color": "verde", "efecto": "fijo"}, "pantalla": [], "pausa": self.pausa, "puertos": copy.deepcopy(self.puertos),
                    "botones": dict(self.botones), "bateria": {"voltaje": 7.9, "corriente": 0.1, "porcentaje": 80}}

    async def ejecutar(self, orden):
        self.ordenes.append(orden)
        op = orden["op"]
        with self.cerrojo:
            if op == "modo":
                self.puertos[orden["puerto"]]["modo"] = orden["modo"]
            elif op == "reiniciar":
                self.puertos[orden["puerto"]]["valor"] = 0
            elif op == "mover":
                for m in orden["motores"]:
                    self.puertos[m]["velocidad"] = orden["velocidad"]
            elif op == "mover_grados":
                for m in orden["motores"]:
                    self.puertos[m]["ocupado"] = True
                asyncio.get_running_loop().call_later(0.5, self._terminar, orden["motores"], orden["grados"])

    def _terminar(self, motores, grados):
        with self.cerrojo:
            for m in motores:
                self.puertos[m]["ocupado"] = False
                self.puertos[m]["valor"] += grados

    async def parar_todo(self):
        self.ordenes.append({"op": "parar_todo"})


class Sala:
    """Broker + anfitrión en un hilo con su propio bucle, para poder usar el Robot síncrono como en un notebook."""

    def __init__(self):
        self.bucle = asyncio.new_event_loop()
        threading.Thread(target=self.bucle.run_forever, daemon=True).start()
        self.broker = BrokerFalso()
        self.fuente = EV3Falso()
        self.anfitrion = Anfitrion(self.fuente, servidores_ice=[])
        self.correr(self.broker.iniciar())
        self.anfitrion.broker = self.broker.url
        self.codigo = self.correr(self.anfitrion.abrir())

    def correr(self, corrutina, t=20):
        return asyncio.run_coroutine_threadsafe(corrutina, self.bucle).result(t)

    def cerrar(self):
        self.correr(self.anfitrion.cerrar())
        self.correr(self.broker.detener())
        self.bucle.call_soon_threadsafe(self.bucle.stop)


@pytest.fixture
def sala():
    s = Sala()
    yield s
    s.cerrar()


@pytest.fixture
def robot(sala):
    r = Robot(sala.codigo, broker=sala.broker.url, servidores_ice=[], timeout=20)
    yield r, sala.fuente, sala
    r.cerrar()


def test_lectura_por_tipo(robot):
    r, *_ = robot
    assert r.dispositivos() == {"touch": ["1"], "color": ["2"], "gyro": ["3"], "ultrasonic": ["4"], "motor_grande": ["A", "B"]}
    assert r.leer("ultrasonic") == 0.42 and r.leer("ultrasonido") == 0.42
    assert r.leer("touch") is False and r.leer("color") == "rojo" and r.leer("4") == 0.42
    assert r.leer_todos("motor_grande") == {"A": 0, "B": 0}
    assert r.conectado and "FALSO" in repr(r)


def test_errores_claros(robot):
    r, *_ = robot
    with pytest.raises(ErrorRobot, match="Hay 2 'motor_grande'"):
        r.leer("motor_grande")
    with pytest.raises(ErrorRobot, match="No conozco"):
        r.leer("laser")
    with pytest.raises(ErrorRobot, match="No hay ningún 'infrared'"):
        r.leer("infrared")
    with pytest.raises(ErrorRobot, match="En el puerto 1 hay un touch"):
        r.leer("color", puerto=1)
    with pytest.raises(ErrorRobot, match="solo se da en %"):
        r.mover("motor_grande", puerto="A", rpm=30)
    with pytest.raises(ErrorRobot, match="-100 a 100"):
        r.mover("A", 150)


def test_motores_y_ordenes(robot):
    r, fuente, _ = robot
    r.mover("motor_grande", 40, indice=2)
    r.mover(["A", "B"], 30)
    r.mover({"A": 10, "B": -10})
    r.parar("A", freno=True)
    r.parar()
    assert fuente.ordenes == [
        {"op": "mover", "motores": ["B"], "velocidad": 40.0},
        {"op": "mover", "motores": ["A", "B"], "velocidad": 30.0},
        {"op": "mover_varios", "velocidades": {"A": 10.0, "B": -10.0}},
        {"op": "parar", "freno": True, "motores": ["A"]},
        {"op": "parar", "freno": False},
    ]


def test_mover_grados_espera_y_posicion(robot):
    r, *_ = robot
    t0 = time.monotonic()
    r.mover_grados("A", 360, 50)
    assert time.monotonic() - t0 >= 0.4          # esperó a que terminara
    assert not r.ocupado() and r.posicion("A") == 360
    r.mover_grados("B", 90, esperar=False)
    assert r.ocupado("B")                          # aunque el estado aún no lo refleje
    r.esperar_motores("B", timeout=5)
    assert r.posicion("B") == 90
    r.reiniciar("A")
    time.sleep(0.4)
    assert r.posicion("A") == 0


def test_modo_alias_ladrillo(robot):
    r, fuente, *_ = robot
    r.modo("color", "reflejado")
    assert r.estado()["puertos"]["2"]["modo"] == "reflejado"
    with pytest.raises(ErrorRobot, match="Modos válidos"):
        r.modo("color", "inexistente")
    assert r.alias("touch", "parachoques") == "1" and r.leer("parachoques") is False
    r.quitar_alias("parachoques")
    r.tono(440, 0.2)
    r.led("rojo", "parpadeo")
    r.pantalla_texto("Hola", 10, 50, 2, limpiar=True)
    assert {"op": "tono", "frecuencia": 440, "duracion": 200, "volumen": 50} in fuente.ordenes
    assert {"op": "led", "color": "rojo", "efecto": "parpadeo"} in fuente.ordenes
    assert fuente.ordenes[-1] == {"op": "pantalla", "acciones": [
        {"accion": "limpiar"}, {"accion": "texto", "texto": "Hola", "x": 10, "y": 50, "fuente": 2}]}
    assert r.bateria()["porcentaje"] == 80 and r.boton("centro") is False
    with pytest.raises(ErrorRobot, match="no está disponible"):
        r.calibrar()


def test_sala_invalida_y_robot_ocupado(robot):
    r, fuente, sala = robot
    with pytest.raises(ErrorRobot, match="no es un código"):
        Robot("hola")
    with pytest.raises(ErrorRobot, match="otro piloto"):
        Robot(sala.codigo, broker=sala.broker.url, servidores_ice=[], timeout=6)


def test_pausa_de_la_simulacion(robot):
    r, ev3, _ = robot
    assert r.en_pausa is False
    ev3.pausa = True
    time.sleep(0.4)
    assert r.en_pausa is True
    ev3.pausa = False
    time.sleep(0.4)
    assert r.en_pausa is False


def test_esperar_motores_avisa_si_esta_en_pausa(robot):
    import warnings
    r, ev3, _ = robot
    ev3.puertos["A"]["ocupado"] = True
    ev3.pausa = True
    time.sleep(0.4)
    with warnings.catch_warnings(record=True) as avisos:
        warnings.simplefilter("always")
        with pytest.raises(ErrorRobot, match="a tiempo"):
            r.esperar_motores("A", timeout=0.6)
    assert any("en pausa" in str(a.message) for a in avisos)


def test_tomar_control_de_una_sala_ocupada(robot):
    r, ev3, sala = robot
    r2 = Robot(sala.codigo, broker=sala.broker.url, servidores_ice=[], timeout=20, tomar_control=True)
    try:
        assert r2.conectado and r2.dispositivos()
        time.sleep(0.5)
        assert not r.conectado
    finally:
        r2.cerrar()


def test_robot_pasajero_solo_ve(robot):
    r, ev3, sala = robot
    p = Robot(sala.codigo, broker=sala.broker.url, servidores_ice=[], timeout=20, pasajero=True)
    try:
        assert p.es_pasajero and p.conectado
        assert p.dispositivos() == {"touch": ["1"], "color": ["2"], "gyro": ["3"], "ultrasonic": ["4"], "motor_grande": ["A", "B"]}
        assert p.leer("ultrasonic") == 0.42
        with pytest.raises(ErrorRobot, match="pasajero"):
            p.mover("A", 50)
        assert ev3.ordenes == []
        time.sleep(0.5)
        assert r.conectado and r.pasajeros == 1 and p.pasajeros == 1     # el piloto sigue y los dos ven al pasajero
    finally:
        p.cerrar()
