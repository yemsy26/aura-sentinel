"""Borrar: lo que el agente creó en la tarea no pide permiso; lo que ya estaba sí, también si el borrado va en un script.

Todo ocurre dentro de una carpeta temporal propia de cada prueba.
"""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.herramientas import Herramientas

BORRA_CARPETA = "import shutil\nfor d in ['datos']:\n    shutil.rmtree(d)\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.raiz = Path(self.tmp.name) / "proyecto"
        (self.raiz / "datos").mkdir(parents=True)
        (self.raiz / "datos" / "clientes.csv").write_text("a;b\n", encoding="utf-8")
        (Path(self.tmp.name) / "vecina").mkdir()
        self.h = Herramientas(self.raiz)
        self.h.nueva_tarea(1, "haz una copia de seguridad y luego bórrala")

    def nueva_carpeta(self, nombre="copia"):
        (self.raiz / nombre / "sub").mkdir(parents=True)
        (self.raiz / nombre / "sub" / "x.txt").write_text("x", encoding="utf-8")


class Ordenes(Base):
    def test_lo_creado_en_la_tarea_se_borra_sin_permiso(self):
        for orden in ("rmdir /s /q copia", "rd /q /s .\\copia", 'if exist "copia" rmdir /s /q "copia"',
                      "rm -rf copia", "Remove-Item copia -Recurse -Force", "rmdir /s /q copia 2>nul",
                      "del /q copia\\sub\\*.txt", "rmdir /s /q copia && echo listo"):
            with self.subTest(orden=orden):
                self.nueva_carpeta() if not (self.raiz / "copia").exists() else None
                self.assertIsNone(self.h._permitido(orden))

    def test_se_borra_de_verdad(self):
        self.nueva_carpeta()
        self.assertIn("exit=0", self.h.ejecutar("rmdir /s /q copia"))
        self.assertFalse((self.raiz / "copia").exists())

    def test_lo_que_ya_estaba_pide_permiso(self):
        self.nueva_carpeta()
        for orden in ("rmdir /s /q datos", "rmdir /s /q copia datos", "rmdir /s /q copia && rmdir /s /q datos",
                      "rmdir /s /q .", "rmdir /s /q ..\\vecina", "rmdir /s /q %TEMP%\\x", "cd datos && rmdir /s /q copia",
                      "rmdir /s /q .agente", "del /s /q *.txt", "rmdir /s /q d*"):
            with self.subTest(orden=orden):
                self.assertIn("BLOQUEADO", self.h._permitido(orden) or "")

    def test_con_permiso_del_usuario_si(self):
        self.h.confirmar = lambda comando, motivo: True
        self.assertIsNone(self.h._permitido("rmdir /s /q datos"))

    def test_archivo_que_ya_estaba_movido_a_carpeta_nueva(self):
        self.nueva_carpeta()
        os.replace(self.raiz / "datos" / "clientes.csv", self.raiz / "copia" / "clientes.csv")
        self.assertIn("BLOQUEADO", self.h._permitido("rmdir /s /q copia") or "")

    def test_sin_saber_que_habia_no_se_borra_nada(self):
        h = Herramientas(self.raiz.parent / "vecina")
        (h.raiz / "copia").mkdir()
        self.assertIn("BLOQUEADO", h._permitido("rmdir /s /q copia") or "")

    def test_continua_conserva_lo_que_habia(self):
        self.nueva_carpeta()
        h = Herramientas(self.raiz)  # Aura reabierto
        h.nueva_tarea(1, "")
        self.assertIsNone(h._permitido("rmdir /s /q copia"))
        self.assertIn("BLOQUEADO", h._permitido("rmdir /s /q datos") or "")

    def test_el_mensaje_no_invita_a_buscar_otra_via(self):
        texto = self.h._permitido("rmdir /s /q datos")
        self.assertNotIn("Busca otra forma", texto)
        self.assertIn("script", texto)


class Scripts(Base):
    def correr(self, codigo, nombre="_borrar_tmp.py"):
        self.h.escribir(nombre, codigo)
        return self.h.ejecutar(f"python {nombre}")

    def test_script_nuevo_no_borra_lo_que_ya_estaba(self):
        for codigo in (BORRA_CARPETA, "import os\nos.remove('datos/' + 'clientes.csv')\n",
                       "from pathlib import Path\nfor p in Path('datos').iterdir():\n    p.unlink()\n"):
            with self.subTest(codigo=codigo):
                salida = self.correr(codigo)
                self.assertNotIn("exit=0", salida)
                self.assertIn("necesita el permiso", salida)
                self.assertTrue((self.raiz / "datos" / "clientes.csv").exists())

    def test_script_nuevo_borra_lo_que_creo_el_agente(self):
        self.nueva_carpeta()
        salida = self.correr("import shutil, tempfile, os\nshutil.rmtree('copia')\n"
                             "f = tempfile.mkstemp()\nos.close(f[0])\nos.remove(f[1])\n")
        self.assertIn("exit=0", salida)
        self.assertFalse((self.raiz / "copia").exists())

    def test_script_por_un_bat_nuevo(self):
        self.h.escribir("_b.py", BORRA_CARPETA)
        self.h.escribir("limpiar.bat", "@echo off\npython _b.py\n")
        self.h.ejecutar("limpiar.bat")
        self.assertTrue((self.raiz / "datos" / "clientes.csv").exists())

    def test_script_que_ya_estaba_y_reescribe(self):
        (self.raiz / "util.py").write_text("print(1)\n", encoding="utf-8")
        self.h.nueva_tarea(1, "otra tarea")
        self.correr(BORRA_CARPETA, "util.py")
        self.assertTrue((self.raiz / "datos" / "clientes.csv").exists())

    def test_script_que_ya_estaba_sin_tocar_no_cambia(self):
        (self.raiz / "limpia.py").write_text(BORRA_CARPETA, encoding="utf-8")
        os.utime(self.raiz / "limpia.py", (1_000_000, 1_000_000))
        self.h.nueva_tarea(1, "ejecuta la limpieza del proyecto")
        self.assertIn("exit=0", self.h.ejecutar("python limpia.py"))

    def test_pruebas_nuevas_no_borran_lo_que_ya_estaba(self):
        self.h.escribir("test_copia.py", "import unittest, shutil\nclass T(unittest.TestCase):\n"
                        "    def test_a(self):\n        shutil.rmtree('datos')\n")
        self.assertIn("necesita el permiso", self.h.ejecutar("python -m unittest test_copia"))
        self.h.ejecutar("python -m unittest discover")
        self.assertTrue((self.raiz / "datos" / "clientes.csv").exists())

    def test_en_segundo_plano(self):
        self.h.escribir("_b.py", BORRA_CARPETA)
        self.addCleanup(self.h.detener_todos)
        salida = self.h.ejecutar("python _b.py", fondo=True)
        self.assertIn("necesita el permiso", salida)
        self.assertTrue((self.raiz / "datos" / "clientes.csv").exists())

    @unittest.skipUnless(shutil.which("node"), "sin Node")
    def test_node(self):
        for nombre, codigo in (("a.js", "require('fs').rmSync('datos', {recursive: true})\n"),
                               ("b.mjs", "import {unlinkSync} from 'node:fs'\nunlinkSync('datos/clientes.csv')\n"),
                               ("c.js", "require('fs').promises.rm('datos', {recursive: true}).catch(e => {"
                                        "console.log(e.message); process.exit(1)})\n")):
            with self.subTest(nombre=nombre):
                self.h.escribir(nombre, codigo)
                salida = self.h.ejecutar(f"node {nombre}")
                self.assertNotIn("exit=0", salida)
                self.assertIn("necesita el permiso", salida)
                self.assertTrue((self.raiz / "datos" / "clientes.csv").exists())
        self.nueva_carpeta()
        self.h.escribir("d.js", "require('fs').rmSync('copia', {recursive: true})\n")
        self.assertIn("exit=0", self.h.ejecutar("node d.js"))

    def test_experimento(self):
        ruta = str(self.raiz / "datos")
        salida = self.h.experimentar(f"import shutil\nshutil.rmtree({ruta!r})\n")
        self.assertIn("necesita el permiso", salida)
        self.assertTrue((self.raiz / "datos" / "clientes.csv").exists())


if __name__ == "__main__":
    unittest.main()
