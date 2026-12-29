"""Una prueba que fallaba y se quita no puede desaparecer sin que se diga (m4334)."""
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agente import sin_lecciones_reales
from test_datos_vigilados import Caido
from test_grande import GIT, LLMGrabador, llamada

from agente import config, pruebas_rotas
from agente.bucle import Agente
from agente.herramientas import Herramientas

setUpModule = sin_lecciones_reales

ALTA = "import unittest\n\nclass Taller(unittest.TestCase):\n    def test_alta(self):\n        self.assertTrue(True)\n"
DOS = ALTA + "\n    def test_entregar_orden(self):\n        self.assertEqual(400, 302)\n"
CORRER = f'"{sys.executable}" -m unittest discover -p "test*.py"'
FALLO = ("FAIL: test_entregar_orden (test_taller.Taller.test_entregar_orden)\n----\nAssertionError: 400 != 302\n"
         "Ran 2 tests in 0.001s\n\nFAILED (failures=1)\n")
BIEN = "..\n----\nRan 2 tests in 0.001s\n\nOK\n"
QUITADA = ["test_entregar_orden (test_taller.py)"]
TEXTO = {"content": "Hecho.", "tool_calls": [], "finish_reason": "stop", "usage": {}}


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name).resolve()

    def poner(self, texto, nombre="test_taller.py"):
        (self.dir / nombre).parent.mkdir(exist_ok=True)
        (self.dir / nombre).write_text(texto, encoding="utf-8")


class Registro(Base):
    def anotar(self, salida, codigo=1, comando="python -m unittest discover -p test*.py"):
        pruebas_rotas.anotar(self.dir, self.dir / ".agente", comando, codigo, salida)

    def quitadas(self):
        return pruebas_rotas.quitadas(self.dir, self.dir / ".agente")

    def test_quitar_la_que_fallaba(self):
        self.poner(DOS)
        self.anotar(FALLO)
        self.assertEqual(self.quitadas(), [])
        self.poner(ALTA)
        self.anotar(BIEN, 0)  # que las demás pasen no la olvida
        self.assertEqual(self.quitadas(), QUITADA)

    def test_arreglada_antes_de_quitarla(self):
        self.poner(DOS)
        self.anotar(FALLO)
        self.anotar(BIEN, 0)
        self.poner(ALTA)
        self.assertEqual(self.quitadas(), [])

    def test_movida_a_otro_archivo(self):
        self.poner(DOS)
        self.anotar(FALLO)
        self.poner(DOS, "tests/test_ordenes.py")
        (self.dir / "test_taller.py").unlink()
        self.assertEqual(self.quitadas(), [])

    def test_archivo_a_medias_o_borrado(self):
        self.poner(DOS)
        self.anotar(FALLO)
        self.poner("def test_x(:\n")
        self.assertEqual(self.quitadas(), [])
        (self.dir / "test_taller.py").unlink()
        self.assertEqual(self.quitadas(), QUITADA)

    def test_correr_una_sola_no_olvida_las_demas(self):
        self.poner(DOS)
        self.anotar(FALLO)
        self.anotar("Ran 1 test in 0.001s\n\nOK\n", 0, "python -m unittest test_taller.Taller.test_alta")
        self.anotar("1 passed in 0.01s\n", 0, "python -m pytest -q -k alta")
        self.poner(ALTA)
        self.assertEqual(self.quitadas(), QUITADA)

    def test_pytest_que_para_en_el_primer_fallo(self):
        self.poner(DOS, "tests/test_taller.py")
        self.anotar("FAILED tests/test_taller.py::Taller::test_entregar_orden - assert 400\n1 failed in 0.10s\n")
        self.anotar("FAILED tests/test_taller.py::Taller::test_alta - assert\n1 failed in 0.10s\n", 1, "-x")
        self.poner(ALTA, "tests/test_taller.py")
        self.assertEqual(self.quitadas(), QUITADA)

    def test_lo_que_no_es_del_proyecto_no_se_apunta(self):
        self.poner(ALTA)
        self.anotar("ERROR: test_taller (unittest.loader._FailedTest.test_taller)\nRan 1 test in 0.0s\n\nFAILED (errors=1)\n")
        self.anotar("FAIL: test_de_libreria (paquete.Cosa.test_de_libreria)\nRan 1 test in 0.0s\n\nFAILED (failures=1)\n")
        self.assertEqual(self.quitadas(), [])


HUMEDAD = "def test_humedad_reduce_fuego():\n    baja, alta = quemar(0), quemar(1)\n{}\n"
FUEGO = "FAILED test_fuego.py::test_humedad_reduce_fuego - assert 1 < 1\n1 failed in 0.10s\n"
PASA = "1 passed in 0.10s\n"


class Aflojadas(Base):
    """m4344: `assert alta < baja` fallaba, se cambió a `<=` y la misión cerró TERMINADO."""
    anotar = Registro.anotar

    def cambio(self, antes, despues):
        """Lo que se dice de la prueba tras fallar con `antes`, cambiar a `despues` y pasar."""
        self.poner(HUMEDAD.format(antes), "test_fuego.py")
        self.anotar(FUEGO, 1, "python -m pytest -q")
        self.poner(HUMEDAD.format(despues), "test_fuego.py")
        self.anotar(PASA, 0, "python -m pytest -q")
        dichas = pruebas_rotas.aflojadas(self.dir, self.dir / ".agente")
        pruebas_rotas.olvidar(self.dir / ".agente")
        for d in dichas:
            self.assertTrue(d.startswith("test_humedad_reduce_fuego (test_fuego.py): "), d)
        return "".join(d.split(": ", 1)[1] for d in dichas)

    def test_cambios_que_exigen_menos(self):
        for antes, despues, que in [
                ("    assert alta < baja", "    assert alta <= baja", "sean iguales"),
                ("    assert baja > alta", "    assert baja >= alta", "sean iguales"),
                ("    assert alta == 3", "    assert alta <= 3", "valor exacto"),
                ("    assert alta == 200", "    assert alta in (200, 302)", "valor exacto"),
                ("    assert alta == 3", "    assert alta == 3 or alta == 4", "alternativa"),
                ("    assert alta < baja", "    assert True", "siempre se cumple"),
                ("    assert alta < baja\n    assert alta >= 0", "    assert alta >= 0", "menos cosas (2 → 1)"),
                ("    assert alta < baja", "    pytest.skip('a veces empata')", "se salta")]:
            with self.subTest(despues=despues):
                self.assertIn(que, self.cambio(antes, despues))

    def test_cambios_que_no_exigen_menos(self):
        for antes, despues in [
                ("    assert alta < baja", "    assert alta < baja"),
                ("    assert alta == 400", "    assert alta == 302"),  # otro valor esperado, igual de estricto
                ("    assert alta <= baja", "    assert alta < baja"),
                ("    assert alta < baja\n    assert alta >= 0", "    assert alta < baja and alta >= 0"),
                ("    assert alta == 0", "    assert alta == 1\n    assert baja >= 0")]:
            with self.subTest(despues=despues):
                self.assertEqual(self.cambio(antes, despues), "")

    def test_devolverla_a_como_estaba(self):
        self.poner(HUMEDAD.format("    assert alta < baja"), "test_fuego.py")
        self.anotar(FUEGO, 1, "python -m pytest -q")
        self.poner(HUMEDAD.format("    assert alta <= baja"), "test_fuego.py")
        self.anotar(FUEGO, 1, "python -m pytest -q")  # sigue fallando: manda lo que comprobaba la primera vez
        self.anotar(PASA, 0, "python -m pytest -q")
        self.assertTrue(pruebas_rotas.aflojadas(self.dir, self.dir / ".agente"))
        self.poner(HUMEDAD.format("    assert alta < baja"), "test_fuego.py")
        self.anotar(PASA, 0, "python -m pytest -q")
        self.assertEqual(pruebas_rotas.aflojadas(self.dir, self.dir / ".agente"), [])
        self.assertEqual(pruebas_rotas._leer(self.dir / ".agente"), {})  # arreglada de verdad, se olvida

    def test_registro_de_una_version_anterior(self):
        self.poner(DOS)
        (self.dir / ".agente").mkdir()
        (self.dir / ".agente" / pruebas_rotas.ARCHIVO).write_text('{"test_taller::test_entregar_orden": 1}', encoding="utf-8")
        self.assertEqual(pruebas_rotas.aflojadas(self.dir, self.dir / ".agente"), [])
        self.poner(ALTA)
        self.assertEqual(pruebas_rotas.quitadas(self.dir, self.dir / ".agente"), QUITADA)


class ConHerramientas(Base):
    def setUp(self):
        super().setUp()
        self.h = Herramientas(self.dir, max_chars=3000, timeout=60)

    def test_ejecutar_avisa_una_vez_y_continua_no_lo_olvida(self):
        self.poner(DOS)
        self.assertIn("FAIL: test_entregar_orden", self.h.ejecutar(CORRER))
        self.assertEqual(self.h.aviso_quitadas(), "")
        self.h.escribir("test_taller.py", ALTA)
        self.assertIn("test_entregar_orden", self.h.aviso_quitadas())
        self.assertEqual(self.h.aviso_quitadas(), "")
        self.h.nueva_tarea(texto="")  # «continúa»
        self.assertEqual(self.h.pruebas_quitadas(), QUITADA)
        self.h.nueva_tarea(texto="haz otra cosa")
        self.assertEqual(self.h.pruebas_quitadas(), [])

    def test_aflojarla_se_dice_sin_esperar_a_correrla(self):
        self.poner(DOS.replace("(400, 302)", "(int('400'), 302)"))
        self.h.ejecutar(CORRER)
        self.h.escribir("test_taller.py", DOS.replace("assertEqual(400, 302)", "assertLessEqual(int('400'), 999)"))
        self.assertIn("has aflojado pruebas que fallaban: test_entregar_orden (test_taller.py): ya no exige el valor exacto",
                      self.h.aviso_quitadas())
        self.assertEqual(self.h.aviso_quitadas(), "")

    def test_verificar_lo_apunta_y_lo_dice(self):
        self.h.escribir("test_taller.py", DOS)  # verificar solo ejecuta lo que ha escrito Aura
        self.h.verificar_cmd()
        self.assertNotIn("corrida", self.h.verificacion["hechos"].get("pruebas", {}))
        self.h.escribir("test_taller.py", ALTA)
        self.assertIn("has quitado o renombrado pruebas", self.h.verificar_cmd())


class EnElBucle(Base):
    ESCRIBE = llamada("escribir", ruta="test_taller.py", contenido=DOS)
    CORRE = llamada("ejecutar", comando=CORRER)
    QUITA = llamada("escribir", ruta="test_taller.py", contenido=ALTA)
    OTRA = llamada("ejecutar", comando='python -c "print(1)"')

    def correr(self, respuestas):
        falso = lambda cfg: ("http://falso", "falso", 32768)
        with mock.patch("agente.bucle.cliente.detectar", falso), mock.patch("agente.bucle.cliente.LLM", Caido), \
                mock.patch("agente.bucle.entorno", lambda: "prueba"), mock.patch.dict(os.environ, GIT), \
                redirect_stdout(io.StringIO()):
            LLMGrabador.respuestas, LLMGrabador.recibido = list(respuestas), []
            return Agente({**config.cargar(), "max_pasos": 20}, self.dir, interactivo=False).tarea("revisa las pruebas")

    def test_se_le_avisa_y_el_usuario_lo_lee_al_cerrar(self):
        r = self.correr([self.ESCRIBE, self.CORRE, self.QUITA, TEXTO, TEXTO, TEXTO])
        self.assertIn("has quitado o renombrado pruebas", str(LLMGrabador.recibido))
        self.assertIn("pruebas que fallaban y ya no existen", r)
        self.assertIn("test_entregar_orden", r)

    def test_aflojada_tambien_la_lee_el_usuario(self):
        afloja = llamada("escribir", ruta="test_taller.py", contenido=DOS.replace("self.assertEqual(400, 302)", "pass"))
        r = self.correr([self.ESCRIBE, self.CORRE, afloja, self.CORRE, TEXTO, TEXTO, TEXTO])
        self.assertIn("has aflojado pruebas que fallaban", str(LLMGrabador.recibido))
        self.assertIn("pruebas que fallaban y se aflojaron: test_entregar_orden", r)
        r = self.correr([self.ESCRIBE, self.CORRE, afloja, *[self.OTRA] * 5])
        self.assertIn("Detenido", r)
        self.assertIn("pruebas que fallaban y se aflojaron: test_entregar_orden", r)

    def test_tambien_si_se_corta(self):
        r = self.correr([self.ESCRIBE, self.CORRE, self.QUITA, *[self.OTRA] * 5])
        self.assertIn("Detenido", r)
        self.assertIn("pruebas que fallaban y ya no existen: test_entregar_orden", r)


if __name__ == "__main__":
    unittest.main()
