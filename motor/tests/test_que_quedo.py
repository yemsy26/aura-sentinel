"""Prueba aparte 4.13.63: el servidor del modelo cortó la tarea por «RAM critical» y el usuario solo leyó el error, sin saber
qué archivos ya estaban hechos ni cómo seguir. Si la tarea se corta a medias, el mensaje dice qué quedó hecho."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agente import llamada, sin_lecciones_reales

from agente import config
from agente.llm import ErrorLLM

setUpModule = sin_lecciones_reales
CAIDA = ErrorLLM("HTTP 503: RAM critical")


class LLMGuion:
    respuestas: ClassVar[list] = []

    def __init__(self, base, modelo, contexto, cfg):
        self.contexto = contexto

    def chat(self, mensajes, herramientas, max_tokens, razonar, al_progreso=None):
        r = LLMGuion.respuestas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class QueQuedo(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_quedo_"))
        falso = lambda cfg: ("http://falso", "falso", 32768)
        self.parches = [mock.patch("agente.bucle.cliente.detectar", falso), mock.patch("agente.bucle.cliente.LLM", LLMGuion),
                        mock.patch("agente.bucle.entorno", lambda: "prueba")]
        for p in self.parches:
            p.start()

    def tearDown(self):
        for p in self.parches:
            p.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def _correr(self, guion):
        from agente.bucle import Agente
        LLMGuion.respuestas = guion
        return Agente(config.cargar(), self.dir, interactivo=False).tarea("Crea una web con a.py y b.py y pruébala.")

    def test_caida_tras_escribir_dice_que_archivos_hay(self):
        salida = self._correr([llamada("escribir", ruta="a.py", contenido="print('a')\n"),
                               llamada("escribir", ruta="b.py", contenido="print('b')\n"), CAIDA])
        self.assertTrue(salida.startswith("Error del modelo: HTTP 503: RAM critical"), salida)
        self.assertIn("archivos escritos: a.py, b.py", salida)
        self.assertIn("2 pasos", salida)
        self.assertIn("continúa", salida)

    def test_caida_sin_hacer_nada_no_añade_nada(self):
        salida = self._correr([CAIDA])
        self.assertEqual(salida, "Error del modelo: HTTP 503: RAM critical")

    def test_caida_tras_solo_leer_dice_que_no_hay_archivos(self):
        (self.dir / "main.py").write_text("print(1)\n", encoding="utf-8")
        salida = self._correr([llamada("leer", ruta="main.py"), CAIDA])
        self.assertIn("sin archivos escritos", salida)

    def test_un_escribir_con_error_no_cuenta(self):
        salida = self._correr([llamada("escribir", ruta="a.py"), CAIDA])  # falta el contenido: error de argumentos
        self.assertNotIn("a.py", salida.split("Error del modelo")[1].split("HTTP 503")[1])


if __name__ == "__main__":
    unittest.main()
