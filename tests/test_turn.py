"""Credenciales TURN: el cliente las pide a un servicio HTTP (aquí uno falso) y las suma al STUN."""
import http.server
import json
import threading

import pytest

from ev3_webrtc.robot import ErrorRobot, Robot
from ev3_webrtc.senalizacion import leer_turn
from ev3_webrtc.turn import STUN_POR_DEFECTO, pedir_servidores_ice

ICE = [{"urls": ["stun:stun.cloudflare.com:3478"]},
       {"urls": ["turns:turn.cloudflare.com:443?transport=tcp"], "username": "u", "credential": "c"}]


@pytest.fixture
def servicio():
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            cuerpo = json.dumps({"iceServers": ICE, "ttl": 60} if self.path == "/credenciales" else {"x": 1}).encode()
            self.send_response(200 if self.path in ("/credenciales", "/mal") else 404)
            self.end_headers()
            self.wfile.write(cuerpo)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_pedir_servidores(servicio):
    assert pedir_servidores_ice(servicio + "/credenciales") == ICE


def test_errores_claros(servicio):
    with pytest.raises(ConnectionError, match="no trae iceServers"):
        pedir_servidores_ice(servicio + "/mal")
    with pytest.raises(ConnectionError, match="HTTP 404"):
        pedir_servidores_ice(servicio + "/otra")
    with pytest.raises(ConnectionError, match="No se pudieron"):
        pedir_servidores_ice("http://127.0.0.1:1/credenciales", timeout=1)


def test_enlace_trae_turn():
    assert leer_turn("https://x/#piloto=ABC234&turn=https%3A%2F%2Fa.b%2Fcredenciales") == "https://a.b/credenciales"
    assert leer_turn("ABC234") is None


def test_robot_pide_turn_antes_de_entrar(servicio):
    with pytest.raises(ErrorRobot, match="HTTP 404"):
        Robot("ABC234", turn=servicio + "/otra")
    assert STUN_POR_DEFECTO[0]["urls"].startswith("stun:")


def test_para_python_elige_turns_443_y_quita_stun():
    from ev3_webrtc.turn import para_python
    todos = [{"urls": ["stun:stun.cloudflare.com:3478"]},
             {"urls": ["turn:t.x:3478?transport=udp", "turn:t.x:3478?transport=tcp", "turns:t.x:5349?transport=tcp",
                       "turn:t.x:443?transport=udp", "turns:t.x:443?transport=tcp"], "username": "u", "credential": "c"}]
    assert para_python([STUN_POR_DEFECTO[0]] + todos) == [{"urls": ["turns:t.x:443?transport=tcp"], "username": "u", "credential": "c"}]
    sin_turn = [STUN_POR_DEFECTO[0]]
    assert para_python(sin_turn) == sin_turn
