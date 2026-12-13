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

    def test_el_borrado_simple_de_lo_que_ya_estaba_pide_permiso(self):
        self.nueva_carpeta()
        (self.raiz / "vacia").mkdir()
        (self.raiz / "notas.txt").write_text("n", encoding="utf-8")
        (self.raiz.parent / "vecina" / "v.txt").write_text("v", encoding="utf-8")
        self.h.nueva_tarea(1, "otra tarea")
        (self.raiz / "borrador.py").write_text("x", encoding="utf-8")
        for orden in ("del notas.txt", "del datos\\clientes.csv", "erase \"notas.txt\"", "del datos", "rmdir vacia",
                      "rd .\\vacia", "rm notas.txt", "rm -f datos/clientes.csv", "Remove-Item notas.txt -Force",
                      "ri notas.txt", "del /f notas.txt", "del *.txt", "del borrador.py notas.txt",
                      "del borrador.py && del notas.txt", "cd datos && del clientes.csv", "cmd /c \"del notas.txt\"",
                      "powershell -Command \"Remove-Item notas.txt\"", "if exist notas.txt del notas.txt",
                      "del %~dp0notas.txt", "del ..\\vecina\\v.txt", "Get-ChildItem datos | Remove-Item"):
            with self.subTest(orden=orden):
                self.assertIn("BLOQUEADO", self.h._permitido(orden) or "")

    def test_el_borrado_simple_de_lo_propio_o_de_nada_no_pide_permiso(self):
        (self.raiz / "borrador.py").write_text("x", encoding="utf-8")
        (self.raiz / "vacia").mkdir()
        for orden in ("del borrador.py", "rm borrador.py", "rmdir vacia", "del *.py 2>nul", "del no_existe.txt",
                      "if exist borrador.py del borrador.py", "echo del datos", "findstr /c:\"del\" datos\\clientes.csv",
                      "type datos\\clientes.csv"):
            with self.subTest(orden=orden):
                self.assertIsNone(self.h._permitido(orden))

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


class NoSePisa(Base):
    """Medido con Qwen4: al negarle el borrado, reescribía los tres archivos viejos con una línea."""

    def setUp(self):
        super().setUp()
        self.csv = self.raiz / "datos" / "clientes.csv"
        (self.raiz / "notas.txt").write_text("n\n", encoding="utf-8")
        (self.raiz / "otro.py").write_text("x = 1\n", encoding="utf-8")
        self.h.nueva_tarea(1, "limpia lo viejo")

    def test_lo_que_no_dejo_borrar_no_se_sobrescribe(self):
        self.assertIn("BLOQUEADO", self.h._permitido("rmdir /s /q datos && del notas.txt"))
        for salida in (self.h.escribir("notas.txt", "obsoleto\n"), self.h.escribir("datos/clientes.csv", ""),
                       self.h.escribir("datos\\nuevo.txt", "x"), self.h.escribir("NOTAS.TXT", "x", anadir=True),
                       self.h.editar("notas.txt", "n", "m"), self.h.crear_bat("datos/limpiar", ["echo a"])):
            self.assertIn("BLOQUEADO", salida)
        self.assertEqual((self.raiz / "notas.txt").read_text(encoding="utf-8"), "n\n")
        self.assertEqual(self.csv.read_text(encoding="utf-8"), "a;b\n")

    def test_tampoco_por_orden(self):
        self.assertIn("BLOQUEADO", self.h._permitido("del notas.txt"))
        for orden in ("echo x > notas.txt", "echo x>>\"notas.txt\"", "type nul > .\\notas.txt", "move notas.txt n.bak",
                      "ren notas.txt n.bak", "copy /y otro.py notas.txt", "mv notas.txt x", "Set-Content notas.txt x",
                      "Clear-Content -Path notas.txt", "powershell -Command \"'x' | Out-File notas.txt\""):
            with self.subTest(orden=orden):
                self.assertIn("BLOQUEADO", self.h._permitido(orden) or "")
        for orden in ("type notas.txt", "copy notas.txt copia.txt", "echo x > salida.txt 2>nul", "echo x >> otro.py"):
            with self.subTest(orden=orden):
                self.assertIsNone(self.h._permitido(orden))

    def test_lo_demas_se_edita_igual(self):
        self.h._permitido("del notas.txt")
        self.assertIn("OK", self.h.editar("otro.py", "x = 1", "x = 2"))
        self.assertIn("OK", self.h.escribir("datos/convertir.py", "import csv\nprint(csv.__name__)\n"))

    def test_sin_borrado_negado_se_puede_escribir(self):
        self.assertIn("OK", self.h.escribir("notas.txt", "nuevo\n"))

    def test_dura_la_tarea_y_continua_lo_conserva(self):
        self.h._permitido("del notas.txt")
        self.h.nueva_tarea(2, "")
        self.assertIn("BLOQUEADO", self.h.escribir("notas.txt", "x\n"))
        self.h.nueva_tarea(3, "actualiza las notas")
        self.assertIn("OK", self.h.escribir("notas.txt", "x\n"))

    def test_tampoco_vacia_lo_que_no_llego_a_borrar(self):
        """Medido con Qwen4: negado «rmdir viejo», sustituyó notas.txt, que no había intentado borrar."""
        notas = self.raiz / "notas.txt"
        notas.write_text("Notas del cliente: llamar a Ana el lunes.\n", encoding="utf-8")
        self.h._permitido("rmdir /s /q datos")
        for salida in (self.h.escribir("notas.txt", "# ARCHIVO OBSOLETO - YA NO SE USA\n"),
                       self.h.escribir("notas.txt", ""),
                       self.h.editar("notas.txt", "Notas del cliente: llamar a Ana el lunes.", "# obsoleto")):
            self.assertIn("BLOQUEADO", salida)
        for orden in ("type nul > notas.txt", "move /y otro.py notas.txt", "copy /y otro.py notas.txt"):
            with self.subTest(orden=orden):
                self.assertIn("BLOQUEADO", self.h._permitido(orden) or "")
        self.assertIsNone(self.h._permitido("echo mas >> notas.txt"))
        self.assertIn("OK", self.h.editar("notas.txt", "el lunes", "el martes"))
        self.assertIn("OK", self.h.escribir("notas.txt", "Notas del cliente: llamar a Ana el martes.\nY a Luis.\n"))

    def test_con_permiso_del_usuario_no_queda_protegido(self):
        self.h.confirmar = lambda comando, motivo: True
        self.assertIsNone(self.h._permitido("del notas.txt"))
        self.assertIn("OK", self.h.escribir("notas.txt", "x\n"))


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

    def test_script_nuevo_no_borra_llamando_a_la_consola(self):
        self.nueva_carpeta("datos")
        for cuerpo in ("os.system('rmdir /s /q datos')", "subprocess.run('del /q datos\\\\clientes.csv', shell=True)",
                       "subprocess.run(['cmd', '/c', 'rmdir', '/s', '/q', 'datos'])",
                       "subprocess.run('cd datos && del clientes.csv', shell=True)",
                       "os.rename('datos', 'otra')", "shutil.move('datos/clientes.csv', 'x.csv')"):
            with self.subTest(cuerpo=cuerpo):
                salida = self.correr(f"import os, shutil, subprocess\n{cuerpo}\n")
                self.assertIn("Aura:", salida)
                self.assertTrue((self.raiz / "datos" / "clientes.csv").is_file())

    def test_script_nuevo_borra_lo_suyo_llamando_a_la_consola(self):
        self.nueva_carpeta()
        salida = self.correr("import os, subprocess\nsubprocess.run('rmdir /s /q copia', shell=True)\n"
                             "open('a.tmp', 'w').close()\nos.rename('a.tmp', 'b.tmp')\nos.system('del b.tmp')\n"
                             "os.system('echo listo')\n")
        self.assertIn("listo", salida)
        self.assertNotIn("Aura:", salida)
        self.assertFalse((self.raiz / "copia").exists() or (self.raiz / "b.tmp").exists())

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
