"""El Python descifra y deriva igual que ev3-web (vectores generados con WebCrypto)."""
import base64
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ev3_webrtc.senalizacion import derivar

CASOS = json.loads((Path(__file__).parent.parent / "protocolo" / "vectores.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("caso", CASOS, ids=lambda c: c["codigo"])
def test_vector(caso):
    tema, clave = derivar(caso["codigo"])
    assert tema == caso["tema"]
    assert clave.hex() == caso["clave"]
    todo = base64.b64decode(caso["mensaje"])
    assert json.loads(AESGCM(clave).decrypt(todo[:12], todo[12:], None)) == caso["sobre"]
