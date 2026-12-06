"""Salas WebRTC para controlar un LEGO EV3 (real o simulado) desde el navegador, Python o Colab."""

__version__ = "0.1.0"


def __getattr__(nombre):    # `from ev3_webrtc import Robot` sin cargar aiortc hasta que hace falta
    if nombre in ("Robot", "ErrorRobot"):
        from . import robot
        return getattr(robot, nombre)
    raise AttributeError(nombre)
