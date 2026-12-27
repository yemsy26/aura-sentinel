"""Cierre honesto: cifras del resumen contra lo que midió el motor, y el estado delante del resumen."""
import ast
import os
import tempfile
import time
import unittest
from pathlib import Path

from agente import verificacion
from agente.cierre_honesto import (
    bloque_de_estado,
    contar_pruebas,
    contradicciones_de_pruebas,
    pendientes_de_verificar,
    pruebas_vaciadas,
)
from agente.proyecto import Informe

OK40 = {"archivos": 3, "corridas": True, "pasan": 40, "fallan": 0}
FALLA = {"archivos": 3, "corridas": True, "pasan": 39, "fallan": 1}


class ContarPruebas(unittest.TestCase):
    def test_pytest(self):
        self.assertEqual(contar_pruebas("....\n39 passed, 1 failed in 2.1s"), {"pasan": 39, "fallan": 1})
        self.assertEqual(contar_pruebas("1 failed, 20 passed in 1s"), {"pasan": 20, "fallan": 1})
        self.assertEqual(contar_pruebas("40 passed in 2s"), {"pasan": 40, "fallan": 0})

    def test_unittest(self):
        self.assertEqual(contar_pruebas("Ran 12 tests in 0.1s\n\nOK"), {"pasan": 12, "fallan": 0})
        self.assertEqual(contar_pruebas("Ran 12 tests in 0.1s\n\nFAILED (failures=2, errors=1)"), {"pasan": 9, "fallan": 3})

    def test_no_se_entiende(self):
        self.assertEqual(contar_pruebas("nada"), {})

    def test_una_saltada_no_cuenta_como_pasada(self):  # m4329: «39 pruebas pasando» eran 33 y 6 vacías
        self.assertEqual(contar_pruebas("33 passed, 6 skipped in 2s"), {"pasan": 33, "fallan": 0, "saltadas": 6})
        self.assertEqual(contar_pruebas("Ran 39 tests in 1s\n\nOK (skipped=6)"), {"pasan": 33, "fallan": 0, "saltadas": 6})
        hechos = {"archivos": 2, "corridas": True, "pasan": 33, "fallan": 0, "saltadas": 6}
        self.assertIn("6 se saltan", contradicciones_de_pruebas("39 pruebas pasando.", hechos)[0])
        self.assertEqual(contradicciones_de_pruebas("33/39 pruebas, el resto saltadas.", hechos), [])


class PruebasVaciadas(unittest.TestCase):
    def test_solo_el_salto_sin_condicion(self):
        codigo = '''
import shutil, unittest, pytest


class T(unittest.TestCase):
    def test_vacia(self):
        with app.app_context():
            datos.uno("SELECT 1")
            self.skipTest("Test complejo omitido")

    def test_segun_el_equipo(self):
        if not shutil.which("node"):
            self.skipTest("sin node")

    def test_sale_antes(self):
        if shutil.which("node"):
            return
        self.skipTest("sin node")

    def test_sin_modulo(self):
        try:
            import flask
        except ImportError:
            self.skipTest("sin flask")

    @unittest.skipIf(True, "x")
    def test_condicional(self):
        pass

    @unittest.skip("luego")
    def test_marcada(self):
        pass


def test_suelta():
    pytest.skip("no")


class Levanta(unittest.TestCase):
    def setUp(self):
        raise unittest.SkipTest("no")
'''
        self.assertEqual(pruebas_vaciadas(ast.parse(codigo)), ["T.test_vacia", "T.test_marcada", "test_suelta", "Levanta.setUp"])


class Contradicciones(unittest.TestCase):
    def test_todo_pasa_con_una_fallada(self):  # el caso del taller: «todo pasando (39/40)»
        self.assertTrue(contradicciones_de_pruebas("Listo, todas las pruebas pasan (39/40).", FALLA))
        self.assertTrue(contradicciones_de_pruebas("Los 40 tests pasan.", FALLA))

    def test_resumen_que_cuenta_el_fallo_no_se_rechaza(self):
        self.assertEqual(contradicciones_de_pruebas("39 tests pasan y 1 falla: lo dejo anotado.", FALLA), [])

    def test_cifra_inflada(self):
        self.assertTrue(contradicciones_de_pruebas("Los 60 tests pasan.", OK40))

    def test_cifra_menor_es_un_subconjunto(self):
        self.assertEqual(contradicciones_de_pruebas("Los 12 tests de ventas pasan.", OK40), [])

    def test_cifra_exacta(self):
        self.assertEqual(contradicciones_de_pruebas("40 tests pasan.", OK40), [])
        self.assertEqual(contradicciones_de_pruebas("Todas las pruebas pasan.", OK40), [])

    def test_sin_afirmar_nada_de_pruebas(self):
        self.assertEqual(contradicciones_de_pruebas("Hice la pantalla de ventas.", FALLA), [])

    def test_pruebas_no_ejecutadas(self):
        no = {"archivos": 2, "corridas": False}
        self.assertTrue(contradicciones_de_pruebas("Todos los tests pasan.", no))

    def test_sin_medida_no_opina(self):
        for hechos in (None, {}, {"archivos": 0}):  # puede haber pruebas de npm o cargo que el motor no mide
            self.assertEqual(contradicciones_de_pruebas("Todos los tests pasan.", hechos), [])


class Estado(unittest.TestCase):
    def test_con_pendientes(self):
        b = bloque_de_estado(["verificar deja 2 errores"], ["40 pruebas pasan"])
        self.assertIn("TERMINADO CON PENDIENTES", b)
        self.assertIn("verificar deja 2 errores", b)
        self.assertNotIn("40 pruebas pasan", b)

    def test_limpio(self):
        self.assertIn("[ESTADO: TERMINADO. Comprobado por el motor: 40 pruebas pasan; verificar sin errores.]",
                      bloque_de_estado([], ["40 pruebas pasan", "verificar sin errores"]))

    def test_nada_que_decir(self):
        self.assertEqual(bloque_de_estado([], []), "")
        self.assertEqual(bloque_de_estado([], ["verificar sin errores"]), "")

    def test_errores_del_informe(self):
        inf = Informe()
        inf.errores = ["a.py:3 mal", "Tests FALLAN (pytest -q):\n    1 failed", "c.py:9 peor", "d.py:1 otro"]
        inf.avisos = ["algo"]
        self.assertEqual(pendientes_de_verificar(inf.texto(5000)),
                         ["a.py:3 mal", "Tests FALLAN (pytest -q):", "c.py:9 peor"])


class MedidaEnVerificar(unittest.TestCase):
    def _proyecto(self, ficheros: dict[str, str]):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        raiz = Path(d.name)
        for n, t in ficheros.items():
            (raiz / n).parent.mkdir(parents=True, exist_ok=True)
            (raiz / n).write_text(t, encoding="utf-8")
        return raiz

    def _correr(self, raiz):
        import sys
        inf = Informe()
        verificacion.tests_python(raiz, sorted(raiz.rglob("*.py")), sys.executable, inf)
        return inf

    def test_cuenta_las_que_fallan(self):
        raiz = self._proyecto({"app.py": "def f():\n    return 1\n",
                               "test_app.py": "import app\n\n\ndef test_a():\n    assert app.f() == 1\n\n\ndef test_b():\n    assert app.f() == 2\n"})
        h = self._correr(raiz).hechos["pruebas"]
        self.assertTrue(h["corridas"])
        self.assertEqual((h["pasan"], h["fallan"]), (1, 1))

    def test_pruebas_que_nadie_ejecuta(self):
        raiz = self._proyecto({"app.py": "def f():\n    return 1\n",
                               "test_app.py": "import app\n\n\ndef test_a():\n    assert app.f() == 1\n",
                               "tests/check_extra.py": "import app\n\n\ndef test_x():\n    assert app.f() == 3\n"})
        inf = self._correr(raiz)
        self.assertEqual([r.replace("\\", "/") for r in inf.hechos["pruebas"]["sin_recoger"]], ["tests/check_extra.py"])
        self.assertTrue(any("check_extra.py" in a and "no lo recoge" in a for a in inf.avisos))

    def test_las_vaciadas_salen_en_el_informe(self):
        raiz = self._proyecto({"app.py": "def f():\n    return 1\n",
                               "test_app.py": "import pytest\nimport app\n\n\ndef test_a():\n    assert app.f() == 1\n\n\n"
                                              "def test_b():\n    pytest.skip('luego')\n"})
        inf = self._correr(raiz)
        h = inf.hechos["pruebas"]
        self.assertEqual((h["pasan"], h["saltadas"], h["vaciadas"]), (1, 1, ["test_app.py::test_b"]))
        self.assertTrue(any("test_app.py::test_b" in a for a in inf.avisos))

    def test_un_modulo_con_testcase_suelto_no_es_de_pruebas(self):
        raiz = self._proyecto({"app.py": "def f():\n    return 1\n",
                               "test_app.py": "import app\n\n\ndef test_a():\n    assert app.f() == 1\n",
                               "util.py": "import unittest\n\n\nclass Base(unittest.TestCase):\n    pass\n"})
        self.assertEqual(self._correr(raiz).hechos["pruebas"]["sin_recoger"], [])


class TestListoConPendientes(unittest.TestCase):
    """m4317: la cabecera decía «con pendientes» y el resumen acababa en «✅ Listo para producción»."""

    def test_se_desmiente_al_lado(self):
        from agente.cierre_honesto import desmentir_listo
        nota = "[el motor NO lo confirma: quedan los pendientes de arriba]"
        for t in ("✅ **Listo para producción**: El sistema funciona correctamente", "Está listo para uso en producción mañana.",
                  "Todo funciona correctamente", "Ya está lista para usar", "La web es 100% funcional"):
            self.assertEqual(desmentir_listo(t).count(nota), 1, t)
        self.assertEqual(desmentir_listo("Está listo para usar. Puerto 5000."), f"Está listo para usar {nota}. Puerto 5000.")

    def test_lo_que_no_presume_se_queda_igual(self):
        from agente.cierre_honesto import desmentir_listo
        for t in ("No está listo para producción: falta la caja.", "Aún no listo para usar", "Lista de precios para el cajero",
                  "Arreglé el cierre y la venta.", "El botón «Todo» funciona con el filtro"):
            self.assertEqual(desmentir_listo(t), t)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- en el bucle: puerta y estado del cierre
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_grande as base
from test_agente import sin_lecciones_reales

setUpModule = sin_lecciones_reales


class EnElBucle(base.Temporal):
    agente = base.TestFlujo.agente

    def tearDown(self):
        for p in getattr(self, "parches", []):
            p.stop()
        super().tearDown()

    def _tras_verificar(self, errores=0, informe="", hechos=None):
        base.escribir(self.dir, "app.py", "def f():\n    return 1\n")
        a = self.agente()
        a.h.paso = a.h.paso_escritura = a.inicio_tarea = 3
        a.h.paso_prueba, a.revisiones = 4, 2  # la revisión independiente y la ejecución ya pasaron
        a.h.verificacion = {"paso": 4, "errores": errores, "informe": informe, "ruta": "", "hechos": {"pruebas": hechos or {}}}
        return a

    def test_la_puerta_rechaza_la_cifra_inflada_y_solo_una_vez(self):
        a = self._tras_verificar(0, "OK:", OK40)
        r = a._puede_terminar(0, 5, "Los 60 tests pasan.")
        self.assertTrue(r.startswith("RECHAZADO: tu resumen no coincide"), r)
        self.assertNotIn("no coincide", a._puede_terminar(1, 6, "Los 60 tests pasan."))

    def test_la_puerta_rechaza_el_todo_pasa_si_el_motor_midio_fallos(self):
        a = self._tras_verificar(0, "OK:", FALLA)  # sin errores de verificar: solo la cifra delata
        self.assertTrue(a._puede_terminar(0, 5, "Todas las pruebas pasan (40/40).").startswith("RECHAZADO: tu resumen no coincide"))

    def test_la_puerta_deja_pasar_el_resumen_que_cuenta_el_fallo(self):
        a = self._tras_verificar(1, "ERRORES (corrígelos todos):\n- Tests FALLAN", FALLA)
        self.assertNotIn("no coincide", a._puede_terminar(0, 5, "39 tests pasan y 1 falla: queda pendiente."))

    def test_la_clave_mal_situada_para_el_cierre_una_vez_y_queda_pendiente(self):  # m4335
        a = self._tras_verificar(0, "OK:", OK40)
        base.escribir(self.dir, "clave_secreta.txt", "0a1b2c3d" * 8)
        resumen = "La contraseña inicial está en el archivo `clave_secreta.txt`."
        r = a._puede_terminar(0, 5, resumen)
        self.assertTrue(r.startswith("RECHAZADO: el resumen dice que la contraseña está en «clave_secreta.txt»"), r)
        self.assertNotIn("la contraseña está en", a._puede_terminar(1, 6, resumen) or "")
        e = a._estado_del_cierre(resumen)
        self.assertIn("TERMINADO CON PENDIENTES", e)
        self.assertIn("la contraseña está en «clave_secreta.txt»", e)

    def test_la_clave_y_la_interfaz_que_no_son_quedan_pendientes_aunque_salte_la_valvula(self):  # m4336
        a = self._tras_verificar(0, "OK:", OK40)
        base.escribir(self.dir, "app.py", 'crear("admin", cifrar("fabrica123"))\n@app.route("/login")\ndef login(): pass\n')
        resumen = "Usuario `admin`, contraseña `otra999`. La interfaz quedó probada."
        self.assertEqual(a._puede_terminar(4, 9, resumen), "")  # sin más rechazos
        e = a._estado_del_cierre(resumen)
        self.assertIn("TERMINADO CON PENDIENTES", e)
        self.assertIn("la contraseña «otra999» que da el resumen no la crea el programa", e)
        self.assertIn("no se vio ninguna pantalla de dentro", e)
        a.h.vistas = ["http://localhost:5000/panel"]
        e = a._estado_del_cierre("Usuario `admin`, contraseña `fabrica123`. La interfaz quedó probada.")
        self.assertIn("ESTADO: TERMINADO.", e)

    def test_lo_que_el_motor_no_pudo_probar_para_el_cierre_una_vez(self):  # m4311: la panadería en la que no se podía vender
        a = self._tras_verificar(0, "OK:", OK40)
        a.h.verificacion["hechos"]["sin_probar"] = ["la venta: no hay productos"]
        r = a._puede_terminar(0, 5, "Sistema listo.")
        self.assertTrue(r.startswith("RECHAZADO: verificar no pudo probar la venta: no hay productos"), r)
        self.assertNotIn("no pudo probar", a._puede_terminar(1, 6, "Sistema listo.") or "")
        e = a._estado_del_cierre("Sistema listo.")
        self.assertIn("TERMINADO CON PENDIENTES", e)
        self.assertIn("el motor no pudo probar la venta: no hay productos", e)

    def test_lo_no_probado_de_una_verificacion_vieja_no_cuenta(self):
        a = self._tras_verificar(0, "OK:", OK40)
        a.h.verificacion["hechos"]["sin_probar"] = ["la venta: x"]
        self.assertEqual(a._sin_probar(), ["la venta: x"])
        a.h.paso_escritura = 9
        self.assertEqual(a._sin_probar(), [])

    def test_la_valvula_verifica_lo_escrito_despues_y_rechaza_una_sola_vez(self):  # m4326: taller sin verificar
        a = self._tras_verificar(0, "OK:", OK40)
        a.h.paso_escritura = 9
        def falla(*x, **k):
            a.h.verificacion = {"paso": 9, "errores": 2, "informe": "ERRORES: x", "ruta": "", "hechos": {}}
            return "ERRORES: x"
        a.h.verificar_cmd = falla
        r = a._puede_terminar(4, 9, "Listo.")
        self.assertTrue(r.startswith("RECHAZADO: lo que cambiaste"), r)
        a.h.paso_escritura = 10
        self.assertEqual(a._puede_terminar(5, 10, "Listo."), "")

    def test_la_valvula_no_vuelve_a_verificar_si_no_se_escribio(self):
        a = self._tras_verificar(1, "ERRORES: x", OK40)
        a.h.verificar_cmd = lambda *x, **k: self.fail("no había nada nuevo que verificar")
        self.assertEqual(a._puede_terminar(4, 9, "Listo."), "")

    def test_restaurar_guarda_copia_de_lo_que_pisa(self):
        base.escribir(self.dir, "app.py", "x = 1\n")
        a = self.agente()
        a.h._checkpoint()
        base.escribir(self.dir, "app.py", "x = 2\n")
        r = a.h.restaurar()
        self.assertIn("antes_de_restaurar", r)
        copia = next((a.h.dir_agente / "antes_de_restaurar").rglob("app.py"))
        self.assertEqual(copia.read_text(encoding="utf-8").strip(), "x = 2")

    def test_restaurar_no_reescribe_lo_que_ya_estaba_igual(self):  # m4329: «63 archivos modificados» sin haberlos tocado
        base.escribir(self.dir, "app.py", "x = 1\n")
        igual = Path(self.dir) / "igual.py"
        igual.write_bytes(b"y = 1\r\n")
        a = self.agente()
        a.h._checkpoint()
        base.escribir(self.dir, "app.py", "x = 2\n")
        os.utime(igual, (1_000_000, 1_000_000))
        r = a.h.restaurar()
        self.assertIn(": 1 archivos.", r)
        self.assertEqual(igual.read_bytes(), b"y = 1\r\n")
        self.assertEqual(igual.stat().st_mtime, 1_000_000)

    def test_la_prueba_vaciada_para_el_cierre_una_vez_y_queda_pendiente(self):
        hechos = {**OK40, "saltadas": 1, "vaciadas": ["test_app.py::T.test_orden"]}
        base.escribir(self.dir, "test_app.py", "x = 1\n")
        a = self._tras_verificar(0, "OK:", hechos)
        a.h.previos.desde = 0.0
        r = a._puede_terminar(0, 5, "Listo.")
        self.assertIn("se saltan siempre", r)
        self.assertNotIn("se saltan siempre", a._puede_terminar(1, 6, "Listo."))
        e = a._estado_del_cierre("Listo.")
        self.assertIn("TERMINADO CON PENDIENTES", e)
        self.assertIn("test_app.py::T.test_orden", e)
        a.h.previos.desde = time.time() + 60  # el archivo ya estaba así antes de la tarea: no es suyo
        self.assertEqual(a._vaciadas(), [])
        self.assertIn("1 saltadas, sin comprobar", a._estado_del_cierre("Listo."))

    def test_verificacion_vieja_no_se_usa_para_contradecir(self):
        a = self._tras_verificar(0, "", OK40)
        a.h.paso_escritura = 9  # se escribió después de verificar
        self.assertIsNone(a._hechos_de_pruebas())

    def test_estado_con_pendientes_delante_del_resumen(self):
        a = self._tras_verificar(1, "ERRORES (corrígelos todos):\n- app.py:3 mal\n", FALLA)
        e = a._estado_del_cierre("Listo.")
        self.assertIn("TERMINADO CON PENDIENTES", e)
        self.assertIn("app.py:3 mal", e)
        self.assertIn("1 fallan y 39 pasan", e)

    def test_estado_limpio(self):
        a = self._tras_verificar(0, "OK:", OK40)
        e = a._estado_del_cierre("Listo.")
        self.assertIn("ESTADO: TERMINADO.", e)
        self.assertIn("40 pruebas pasan", e)

    def test_cambio_posterior_a_la_verificacion_es_pendiente(self):
        a = self._tras_verificar(0, "OK:", OK40)
        a.h.paso_escritura = 9
        self.assertIn("después de la última verificación", a._estado_del_cierre("Listo."))

    def test_pantalla_con_problemas_descartada_sale_como_pendiente(self):
        a = self._tras_verificar(0, "OK:", OK40)
        a.h.vistas_mal["http://localhost:5000"] = (4, "El botón queda cortado")
        e = a._estado_del_cierre("Listo.")
        self.assertIn("TERMINADO CON PENDIENTES", e)
        self.assertIn("marcó PROBLEMAS: El botón queda cortado", e)
        a.h.paso_escritura = 9  # se cambió código y no se volvió a mirar
        self.assertIn("se cambió código después y no se volvió a mirar", a._estado_del_cierre("Listo."))
        a.h.vistas_mal.clear()  # una captura posterior sin problemas lo quita
        self.assertNotIn("PROBLEMAS", a._estado_del_cierre("Listo."))

    def test_sin_codigo_escrito_no_dice_nada(self):
        a = self.agente()
        self.assertEqual(a._estado_del_cierre("Hecho."), "")


class CambiosDeLaTarea(EnElBucle):
    """El motor cuenta lo que cambió de verdad en el proyecto, sin fiarse del resumen del modelo."""

    def previos(self):
        from agente.propio import Previos
        for q in Path(self.dir).rglob("*"):  # el reloj de Windows va a saltos: lo recién escrito parecía posterior a la foto
            if q.is_file():
                os.utime(q, (time.time() - 5,) * 2)
        p = Previos(Path(self.dir), Path(self.dir) / ".agente")
        p.tomar()
        return p

    def cambios(self, p):
        from agente.cierre_honesto import cambios_de_tarea
        from agente.proyecto import IGNORAR
        return cambios_de_tarea(p, IGNORAR)

    def test_cuenta_creados_modificados_desaparecidos_y_vacias(self):
        base.escribir(self.dir, "viejo.py", "x = 1\n")
        base.escribir(self.dir, "se_va.txt", "adios\n")
        base.escribir(self.dir, "notas_personales.txt", "mias\n")
        p = self.previos()
        base.escribir(self.dir, "nuevo.py", "y = 2\n")
        Path(self.dir, "viejo.py").write_text("x = 2\n")
        os.utime(Path(self.dir, "viejo.py"), (time.time() + 5, time.time() + 5))
        Path(self.dir, "se_va.txt").unlink()
        Path(self.dir, ".basura").mkdir()
        c = self.cambios(p)
        self.assertEqual(c["creados"], ["nuevo.py"])
        self.assertEqual(c["modificados"], ["viejo.py"])
        self.assertEqual(c["desaparecidos"], ["se_va.txt"])
        self.assertEqual(c["vacias"], [".basura/"])
        from agente.cierre_honesto import bloque_de_cambios
        b = bloque_de_cambios(c)
        self.assertIn("creados 1 (nuevo.py)", b)
        self.assertIn("que ya existían y se modificaron 1 (viejo.py)", b)
        self.assertIn("que ya no están (borrados o movidos) 1 (se_va.txt)", b)
        self.assertIn("carpetas nuevas vacías 1 (.basura/)", b)
        self.assertNotIn("notas_personales", b)

    def test_lo_interno_no_cuenta(self):
        p = self.previos()
        for ruta in (".agente/x.json", "__pycache__/m.cpython-312.pyc", "node_modules/a/b.js", "mod.pyc"):
            base.escribir(self.dir, ruta, "z")
        self.assertEqual(self.cambios(p)["creados"], [])

    def test_sin_foto_o_sin_cambios_no_dice_nada(self):
        from agente.cierre_honesto import bloque_de_cambios
        base.escribir(self.dir, "a.py", "1\n")
        p = self.previos()
        self.assertEqual(bloque_de_cambios(self.cambios(p)), "")
        p.rutas = None
        self.assertIsNone(self.cambios(p))
        self.assertEqual(bloque_de_cambios(None), "")

    def test_muchos_nombres_se_resumen(self):
        from agente.cierre_honesto import bloque_de_cambios
        p = self.previos()
        for i in range(9):
            base.escribir(self.dir, f"f{i}.py", "1\n")
        b = bloque_de_cambios(self.cambios(p))
        self.assertIn("creados 9 (", b)
        self.assertIn("y 3 más", b)

    def test_el_cierre_lo_pone_delante_del_resumen(self):
        a = self.agente()
        a.h.nueva_tarea(0, "haz algo")
        base.escribir(self.dir, "hecho.py", "1\n")
        b = a._cambios()
        self.assertIn("CAMBIOS EN EL PROYECTO", b)
        self.assertIn("hecho.py", b)

    def test_lo_que_no_dejo_borrar_sale_en_el_cierre(self):
        a = self.agente()
        self.assertEqual(a._sin_permiso(), "")
        a.h.negados.add(os.path.normcase(os.path.abspath(Path(self.dir) / "copia_seguridad")))
        self.assertEqual(a._sin_permiso(), "[SIN PERMISO PARA BORRAR, siguen en el disco: copia_seguridad]\n")

    def test_el_modo_grande_ignora_los_bloques_del_motor_delante(self):
        import re

        from agente.grande import DELANTE, INCOMPLETA
        pref = ("[CAMBIOS EN EL PROYECTO, medidos por el motor: creados 1 (a.py)]\n"
                "[SIN PERMISO PARA BORRAR, siguen en el disco: x]\n")
        self.assertTrue(INCOMPLETA.match(pref + "Detenido por el usuario"))
        self.assertEqual(re.sub(rf"\A{DELANTE}", "", pref + "Hecho."), "Hecho.")
