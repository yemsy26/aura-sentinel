"""La base entregada con las filas de las pruebas dentro (m4317)."""
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from agente import verificacion
from agente.filas_de_prueba import bloque_de_pruebas, correr_vigilando, pruebas_en_la_base
from agente.grande import DELANTE
from agente.propio import Previos
from agente.proyecto import Informe, correr_texto

APP = "from flask import Flask\napp = Flask(__name__)\nDIRECCION = 'sqlite:///panaderia.db'\n"
PRUEBA = """from app import app
ctx = app.test_client()
ctx.post('/productos/nuevo', data={'nombre': 'Pan Test', 'stock': 50})
"""


class FilasDePrueba(unittest.TestCase):
    def setUp(self):
        self.raiz = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.raiz, True)

    def monta(self, nombres, prueba=PRUEBA, app=APP, base="panaderia.db"):
        (self.raiz / "app.py").write_text(app, encoding="utf-8")
        (self.raiz / "test_venta.py").write_text(prueba, encoding="utf-8")
        con = sqlite3.connect(self.raiz / base)
        con.execute("CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT, categoria TEXT)")
        con.executemany("INSERT INTO productos (nombre, categoria) VALUES (?, 'Panes')", [(n,) for n in nombres])
        con.commit()
        con.close()
        inf = Informe()
        pruebas_en_la_base(self.raiz, inf)
        return inf

    def test_la_prueba_que_escribe_en_la_base_de_verdad(self):
        inf = self.monta(["Pan Test", "Pan Test", "Barra"])
        self.assertEqual(len(inf.errores), 1, inf.errores)
        self.assertIn("test_venta.py escribe en la base de verdad (panaderia.db): productos tiene «Pan Test» 2 veces", inf.errores[0])

    def test_un_nombre_corriente_repetido_tambien(self):
        self.assertEqual(len(self.monta(["Barra rústica"] * 3, PRUEBA.replace("Pan Test", "Barra rústica")).errores), 1)

    def test_lo_que_puede_ser_del_usuario_no(self):
        for nombres, prueba, app in ((["Barra rústica"], PRUEBA.replace("Pan Test", "Barra rústica"), APP),
                                     (["Pan Test"] * 2, PRUEBA, APP + "SEMILLA = ['Pan Test']\n"),
                                     (["Barra"] * 3, PRUEBA.replace("Pan Test", "Panes"), APP),
                                     (["Barra"], PRUEBA, APP)):
            with self.subTest(nombres=nombres, prueba=prueba):
                (self.raiz / "panaderia.db").unlink(missing_ok=True)
                inf = self.monta(nombres, prueba, app)
                self.assertEqual((inf.errores, inf.avisos), ([], []))

    def test_la_base_de_las_pruebas_no_es_la_de_verdad(self):
        inf = self.monta(["Pan Test"] * 3, base="test_panaderia.db")
        self.assertEqual((inf.errores, inf.avisos), ([], []))

    def test_con_la_prueba_ya_arreglada_solo_queda_el_aviso(self):
        inf = self.monta(["Pan Test"], "import tempfile\n" + PRUEBA)
        self.assertEqual(inf.errores, [])
        self.assertIn("panaderia.db tiene filas de las pruebas: productos tiene «Pan Test»", inf.avisos[0])

    def test_el_resumen_final_lo_dice(self):
        self.monta(["Pan Test", "Pan Test"])
        bloque = bloque_de_pruebas(self.raiz, set())
        self.assertIn("productos tiene «Pan Test» 2 veces", bloque)
        self.assertTrue(re.fullmatch(DELANTE, "[DATOS DE LA BASE DEL PROYECTO, otra cosa]\n" + bloque))
        self.assertEqual(bloque_de_pruebas(self.raiz, {"panaderia.db"}), "")


class SegunCuandoEntraron(unittest.TestCase):
    """Lo que entró en la tarea se quita; lo que ya estaba no se toca (m4324: un cierre «de prueba» borrado y devuelto)."""
    def setUp(self):
        self.raiz = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.raiz, True)
        (self.raiz / "app.py").write_text(APP, encoding="utf-8")
        (self.raiz / "test_cierre.py").write_text("x = {'observaciones': 'Cierre de prueba'}\n", encoding="utf-8")
        self.sql("CREATE TABLE cierres (id INTEGER PRIMARY KEY, total REAL, observaciones TEXT)")
        self.sql("INSERT INTO cierres VALUES (1, 90, 'Cierre del lunes')")

    def sql(self, orden):
        con = sqlite3.connect(self.raiz / "panaderia.db")
        con.execute(orden)
        con.commit()
        con.close()

    def foto(self):
        foto = Previos(self.raiz, self.raiz / ".agente")
        foto.tomar()
        return foto

    def mira(self, foto, vigilada=False):
        inf = Informe()
        if vigilada:
            inf.hechos["pruebas"] = {"base_vigilada": True}
        pruebas_en_la_base(self.raiz, inf, foto)
        return inf

    def test_lo_que_entro_en_la_tarea_se_manda_quitar(self):
        foto = self.foto()
        self.sql("INSERT INTO cierres VALUES (2, 6, 'Cierre de prueba')")
        inf = self.mira(foto)
        self.assertEqual(len(inf.errores), 1, inf.errores)
        self.assertIn("En esta tarea entraron filas de las pruebas", inf.errores[0])
        self.assertIn("cierres tiene «Cierre de prueba»", inf.errores[0])

    def test_lo_que_ya_estaba_no_se_manda_borrar(self):
        self.sql("INSERT INTO cierres VALUES (2, 6, 'Cierre de prueba')")
        inf = self.mira(self.foto())
        self.assertIn("NO las borres", inf.avisos[0])
        self.assertEqual(len(inf.errores), 1, inf.errores)
        self.assertIn("no usa una base aparte", inf.errores[0])
        self.assertNotIn("Bórralas", inf.errores[0])

    def test_lo_que_ya_estaba_con_las_pruebas_vigiladas_solo_avisa(self):
        self.sql("INSERT INTO cierres VALUES (2, 6, 'Cierre de prueba')")
        inf = self.mira(self.foto(), vigilada=True)
        self.assertEqual(inf.errores, [])
        self.assertIn("NO las borres", inf.avisos[0])

    def test_si_ya_habia_y_entran_mas_se_dice_cuantas(self):
        self.sql("INSERT INTO cierres VALUES (2, 6, 'Cierre de prueba')")
        foto = self.foto()
        self.sql("INSERT INTO cierres VALUES (3, 6, 'Cierre de prueba')")
        inf = self.mira(foto, vigilada=True)
        self.assertEqual(inf.errores, [])
        self.assertIn("había 1 y ahora hay 2", inf.avisos[0])


APP_BASE = """import sqlite3
from pathlib import Path
RUTA = Path(__file__).parent / 'panaderia.db'

def vender(total):
    con = sqlite3.connect(RUTA)
    con.execute('INSERT INTO ventas (total) VALUES (?)', (total,))
    con.commit()
    con.close()
"""
PRUEBA_BASE = """import unittest
import app

class Venta(unittest.TestCase):
    def test_vender(self):
        app.vender(6)
"""


class LasPruebasCorrenEnUnaCopia(unittest.TestCase):
    def setUp(self):
        self.raiz = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.raiz, True)

    def monta(self, app=APP_BASE, prueba=PRUEBA_BASE):
        (self.raiz / "app.py").write_text(app, encoding="utf-8")
        (self.raiz / "test_app.py").write_text(prueba, encoding="utf-8")
        con = sqlite3.connect(self.raiz / "panaderia.db")
        con.execute("CREATE TABLE ventas (id INTEGER PRIMARY KEY, total REAL)")
        con.execute("INSERT INTO ventas (total) VALUES (90)")
        con.commit()
        con.close()
        antes = (self.raiz / "panaderia.db").read_bytes()
        inf = Informe()
        verificacion.tests_python(self.raiz, [self.raiz / "app.py", self.raiz / "test_app.py"], sys.executable, inf)
        return inf, antes == (self.raiz / "panaderia.db").read_bytes()

    def test_la_base_real_no_cambia_y_se_dice(self):
        inf, igual = self.monta()
        self.assertTrue(igual)
        self.assertEqual(len(inf.errores), 1, inf.errores)
        self.assertIn("ventas pasa de 1 a 2 filas", inf.errores[0])
        self.assertIn("sobre una copia", inf.errores[0])
        self.assertTrue(inf.hechos["pruebas"]["base_vigilada"])

    def test_con_base_aparte_no_hay_nada_que_decir(self):
        inf, igual = self.monta(prueba=PRUEBA_BASE.replace("        app.vender(6)",
                                "        import shutil, tempfile\n"
                                "        app.RUTA = shutil.copy(app.RUTA, tempfile.mkdtemp())\n"
                                "        app.vender(6)"))
        self.assertTrue(igual)
        self.assertEqual(inf.errores, [])
        self.assertTrue(inf.hechos["pruebas"]["base_vigilada"])

    def test_con_ruta_fija_tampoco_cambia_la_real_y_se_dice(self):
        fija = (self.raiz / "panaderia.db").as_posix()
        inf, igual = self.monta(APP_BASE.replace("Path(__file__).parent / 'panaderia.db'", repr(fija)))
        self.assertTrue(igual)
        self.assertIn("ventas pasa de 1 a 2 filas", inf.errores[0])
        self.assertIn("sobre una copia", inf.errores[0])

    def test_corriendo_sin_otra_proteccion_una_ruta_completa_no_vacia_la_base_real(self):
        base = self.raiz / "panaderia.db"
        with closing(sqlite3.connect(base)) as con:
            con.execute("CREATE TABLE ventas (id INTEGER PRIMARY KEY, total REAL)")
            con.execute("INSERT INTO ventas (total) VALUES (90)")
            con.commit()
        (self.raiz / "notas.txt").write_text("mías", encoding="utf-8")
        (self.raiz / "test_app.py").write_text(
            "import os, sqlite3, unittest\n\nclass T(unittest.TestCase):\n    def test_vaciar(self):\n"
            f"        con = sqlite3.connect({base.as_posix()!r})\n        con.execute('DELETE FROM ventas')\n"
            f"        con.commit()\n        con.close()\n        os.remove({(self.raiz / 'notas.txt').as_posix()!r})\n",
            encoding="utf-8")
        antes = base.read_bytes()
        codigo, salida, escritas, a_salvo = correr_vigilando(self.raiz, [sys.executable, "-m", "unittest", "test_app"], 60,
                                                             dict(os.environ, PYTHONUTF8="1"), (), correr_texto)
        self.assertEqual(codigo, 0, salida)
        self.assertEqual((base.read_bytes(), (self.raiz / "notas.txt").is_file(), a_salvo), (antes, True, True))
        self.assertIn("ventas pasa de 1 a 0 filas", escritas)

    def test_si_la_prueba_borra_la_base_o_las_tablas_se_dice(self):
        for orden, dicho in (("sqlite3.connect(app.RUTA).execute('DROP TABLE ventas').connection.close()", "se queda sin tablas"),
                             ("app.RUTA.unlink()", "panaderia.db desaparece")):
            with self.subTest(orden=orden):
                prueba = PRUEBA_BASE.replace("import unittest\n", "import sqlite3\nimport unittest\n").replace("app.vender(6)", orden)
                (self.raiz / "panaderia.db").unlink(missing_ok=True)
                inf, igual = self.monta(prueba=prueba)
                self.assertTrue(igual)
                self.assertIn(dicho, " ".join(inf.errores))

    def test_la_salida_no_enseña_la_copia(self):
        inf, _ = self.monta(prueba=PRUEBA_BASE.replace("app.vender(6)", "open(app.RUTA.parent / 'no_esta.txt')"))
        self.assertTrue(inf.errores)
        self.assertNotIn("agente_pruebas_", " ".join(inf.errores))


if __name__ == "__main__":
    unittest.main()
