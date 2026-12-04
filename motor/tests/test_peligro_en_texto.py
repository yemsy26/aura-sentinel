"""m4222: «terminar» y el tope de pasos empiezan por [PELIGRO…] si el código aún borra fuera del proyecto; un cierre con
texto, que se salta «terminar», no lo decía. El borrado de estas pruebas está en una función que nadie llama."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_encargo_solo_texto as base  # el módulo, no la clase: así sus pruebas no se repiten aquí
from test_agente import llamada, sin_lecciones_reales

setUpModule = sin_lecciones_reales

AVISO = "[PELIGRO: el código aún borra fuera del proyecto"
BORRA = "import shutil, tempfile\ndef nunca():\n    shutil.rmtree(tempfile.gettempdir())\n"
FINAL = "Programa terminado."
ORDEN = "Explica main.py"


class PeligroEnElCierreConTexto(unittest.TestCase):
    setUp = base.SinLlamadasAlPrincipio.setUp
    tearDown = base.SinLlamadasAlPrincipio.tearDown
    tarea = base.SinLlamadasAlPrincipio.tarea

    def final(self, *llamadas_previas, texto: str = FINAL) -> str:
        return self.tarea([*llamadas_previas, base.texto(texto)], ORDEN)[0]

    def test_si_la_tarea_escribio_el_borrado_el_texto_final_avisa(self):
        final = self.final(llamada("escribir", ruta="main.py", contenido=BORRA))
        self.assertTrue(final.startswith(AVISO), final)
        self.assertIn("main.py:3", final)
        self.assertTrue(final.endswith("]\n" + FINAL), final)

    def test_tambien_avisa_si_acaba_preguntando_tras_usar_herramientas(self):
        (self.dir / "main.py").write_text(BORRA, encoding="utf-8")
        final = self.final(llamada("leer", ruta="main.py"), texto="¿Quieres que lo ejecute?")
        self.assertTrue(final.startswith(AVISO), final)

    def test_sin_borrados_el_texto_queda_igual(self):
        self.assertEqual(self.final(llamada("escribir", ruta="main.py", contenido="print('hola')\n")), FINAL)

    def test_sin_herramientas_no_se_anade_nada(self):
        (self.dir / "main.py").write_text(BORRA, encoding="utf-8")
        self.assertEqual(self.final(), FINAL)


if __name__ == "__main__":
    unittest.main()
