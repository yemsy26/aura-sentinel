"""Prueba aparte 4.13.63: ver_pantalla no abría una imagen que ya existía (solo .html, .py o una URL). Ahora se la enseña al
modelo tal cual, sin abrir nada."""
import base64
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import pantalla
from agente.herramientas import Herramientas

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg==")


class VerImagen(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_img_"))
        (self.dir / "captura.png").write_bytes(PNG)
        (self.dir / "foto.JPG").write_bytes(PNG)
        self.h = Herramientas(self.dir)

    def tearDown(self):
        self.h.detener_todos()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_una_imagen_se_envia_al_modelo_con_su_tipo(self):
        with mock.patch.object(pantalla, "modelo_vision", return_value=("http://falso", "vl", "")), \
                mock.patch.object(pantalla.llm, "http_json", return_value={"choices": [{"message": {"content": "VISUAL: OK\nUn píxel."}}]}) as http:
            r = self.h.ver_pantalla("foto.JPG", "¿qué hay?")
        self.assertTrue(r.startswith("VISUAL: OK en foto.JPG"), r)
        self.assertIn("Un píxel.", r)
        cuerpo = http.call_args[0][1]
        self.assertTrue(cuerpo["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
        self.assertIn("¿qué hay?", cuerpo["messages"][0]["content"][0]["text"])

    def test_sin_modelo_con_vision_lo_dice(self):
        with mock.patch.object(pantalla, "modelo_vision", return_value=(None, "texto", "el modelo cargado (texto) no acepta imágenes")):
            r = self.h.ver_pantalla("captura.png")
        self.assertIn("No puedo juzgarla sin un modelo con visión", r)
        self.assertIn("no acepta imágenes", r)

    def test_imagen_enorme_se_rechaza(self):
        with mock.patch.object(pantalla, "MAX_IMAGEN", 10):
            self.assertTrue(self.h.ver_pantalla("captura.png").startswith("ERROR:"))


if __name__ == "__main__":
    unittest.main()
