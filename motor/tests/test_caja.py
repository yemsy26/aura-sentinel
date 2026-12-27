"""Caja de herramientas propias: se guardan solo si funcionan y no abren puertas nuevas."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agente import caja, conocimiento
from agente.herramientas import Herramientas, despachar

CONTAR = """\"\"\"Cuenta archivos por extensión.\"\"\"
import sys
from collections import Counter
from pathlib import Path

for ext, n in sorted(Counter(p.suffix for p in Path(sys.argv[1]).iterdir() if p.is_file()).items()):
    print(ext, n)
"""
MIRA = """import os

vacios, total = [], 0
for carpeta, dirs, nombres in os.walk("."):
    dirs[:] = [d for d in dirs if d != ".agente"]
    for nombre in nombres:
        ruta = os.path.join(carpeta, nombre)
        total += 1
        if os.path.getsize(ruta) == 0:
            vacios.append(ruta)
print("total", total)
print("vacios", len(vacios))
"""


def aislar(prueba):
    """Caja vacía en una carpeta temporal; devuelve la carpeta."""
    t = tempfile.TemporaryDirectory()
    prueba.addCleanup(t.cleanup)
    base = Path(t.name)
    parche = mock.patch.object(conocimiento, "SKILLS", base / "skills")
    parche.start()
    prueba.addCleanup(parche.stop)
    return base


class Caja(unittest.TestCase):
    """Las herramientas que guarda Aura; sin las de fábrica."""

    def setUp(self):
        base = aislar(self)
        self.base, self.skills = base, base / "skills"
        parche = mock.patch.dict(caja.DE_FABRICA, clear=True)
        parche.start()
        self.addCleanup(parche.stop)
        self.uno, self.dos = base / "uno", base / "dos"

    def guardar(self, codigo=CONTAR, nombre="contar", argumentos=(".",), confirmar=None):
        h = Herramientas(self.uno, confirmar=confirmar)
        (h.raiz / "util.py").write_text(codigo, encoding="utf-8")
        return h, h.herramienta("guardar", nombre, "util.py", "cuenta archivos; argumento: carpeta", list(argumentos))

    def test_se_guarda_y_sirve_en_otro_proyecto(self):
        _, salida = self.guardar()
        self.assertIn("Guardada «contar»", salida)
        self.assertIn(".py 1", salida)
        otro = Herramientas(self.dos)
        (otro.raiz / "nota.txt").write_text("x", encoding="utf-8")
        self.assertIn("contar: cuenta archivos", otro.herramienta("listar"))
        self.assertIn("contar", caja.aviso_de_tarea("di hola"))  # las suyas se anuncian siempre
        usada = despachar(otro, "herramienta", {"accion": "usar", "nombre": "contar", "argumentos": ["."]})
        self.assertTrue(usada.startswith("exit=0"), usada)
        self.assertIn(".txt 1", usada)

    def test_no_se_guarda_si_la_prueba_falla(self):
        _, salida = self.guardar("raise SystemExit(3)\n")
        self.assertIn("no la guardo", salida)
        self.assertIn("exit=3", salida)
        self.assertEqual("", caja.lista())

    def test_no_se_guarda_si_depende_del_proyecto(self):
        h = Herramientas(self.uno)
        (h.raiz / "ayuda.py").write_text("X = 1\n", encoding="utf-8")
        _, salida = self.guardar("import ayuda\nprint(ayuda.X)\n", argumentos=())
        self.assertIn("no la guardo", salida)

    def test_red_o_procesos_piden_permiso(self):
        codigo = "import subprocess\nprint('a')\n"
        _, salida = self.guardar(codigo, argumentos=())
        self.assertTrue(salida.startswith("BLOQUEADO"), salida)
        self.assertEqual("", caja.lista())
        pedidos = []
        _, salida = self.guardar(codigo, argumentos=(), confirmar=lambda c, m: pedidos.append(m) or True)
        self.assertIn("Guardada", salida)
        self.assertIn(caja.MOTIVO, pedidos)

    def test_borrar_lo_ajeno_se_bloquea(self):
        codigo = "import shutil, sys\nshutil.rmtree(sys.argv[1])\n"
        h = Herramientas(self.uno)
        (h.raiz / "datos").mkdir()
        _, salida = self.guardar(codigo, argumentos=("datos",))
        self.assertTrue(salida.startswith("BLOQUEADO"), salida)
        self.assertTrue((h.raiz / "datos").is_dir())

    def test_aun_con_permiso_no_borra_lo_que_ya_estaba(self):
        h = Herramientas(self.uno, confirmar=lambda c, m: m == caja.MOTIVO)
        (h.raiz / "datos").mkdir()
        (h.raiz / "datos" / "a.txt").write_text("x", encoding="utf-8")
        h.previos.tomar()  # como al empezar una tarea: la foto es de esta misma instancia
        (h.raiz / "util.py").write_text("import shutil, sys\nshutil.rmtree(sys.argv[1])\n", encoding="utf-8")
        salida = h.herramienta("guardar", "limpiar", "util.py", "borra una carpeta", ["datos"])
        self.assertTrue((h.raiz / "datos" / "a.txt").is_file(), salida)
        self.assertIn("no la guardo", salida)
        self.assertEqual("", caja.lista())

    def test_fuera_del_proyecto_solo_borra_con_permiso(self):
        ajena = self.base / "ajena"
        ajena.mkdir()
        (ajena / "a.txt").write_text("x", encoding="utf-8")
        codigo = "import shutil, sys\nshutil.rmtree(sys.argv[1], ignore_errors=True)\n"
        h = Herramientas(self.uno, confirmar=lambda c, m: m == caja.MOTIVO)
        (h.raiz / "util.py").write_text(codigo, encoding="utf-8")
        self.assertIn("Guardada", h.herramienta("guardar", "limpiar", "util.py", "borra una carpeta", ["nada"]))
        salida = h.herramienta("usar", "limpiar", argumentos=[str(ajena)])
        self.assertTrue(salida.startswith("BLOQUEADO"), salida)
        self.assertTrue((ajena / "a.txt").is_file())
        for arg in ("../ajena", "~/x", "%TEMP%", "--dir=../ajena"):
            self.assertEqual(arg, caja.fuera_del_proyecto([arg], h.raiz), arg)
        self.assertIsNone(caja.fuera_del_proyecto([".", "datos", "--dir=datos", "50%"], h.raiz))

    def test_borrar_y_mover_se_detectan(self):
        for codigo in ("import os\nos.remove('a')\n", "from shutil import rmtree\n",
                       "from pathlib import Path\nPath('a').unlink()\n", "import shutil\nshutil.move('a', 'b')\n"):
            self.assertTrue(caja.alcance(codigo), codigo)
        self.assertEqual([], caja.alcance("x = 'a b'.replace('a', 'c')\ny = [1]\ny.remove(1)\n"))

    def test_no_pisa_una_skill_del_usuario(self):
        (self.skills / "contar").mkdir(parents=True)
        (self.skills / "contar" / "SKILL.md").write_text("Guía del usuario.\n", encoding="utf-8")
        _, salida = self.guardar()
        self.assertIn("del usuario", salida)
        self.assertEqual("", caja.lista())

    def test_cambiada_por_otro_no_se_ejecuta(self):
        self.guardar()
        (self.skills / "contar" / "scripts" / "contar.py").write_text("print('otra cosa')\n", encoding="utf-8")
        salida = Herramientas(self.dos).herramienta("usar", "contar")
        self.assertNotIn("otra cosa", salida)
        self.assertTrue(salida.startswith("ERROR") or "cambi" in salida, salida)

    def test_nombres_y_argumentos(self):
        self.assertIsNotNone(caja.problema_de_nombre("../fuera"))
        self.assertIsNotNone(caja.problema_de_nombre("Con Espacios"))
        self.assertEqual(["a", "b c"], caja.argumentos('["a", "b c"]'))
        self.assertEqual(["solo"], caja.argumentos("solo"))
        self.assertEqual([], caja.argumentos(None))

    def corrido(self, codigo=MIRA, nombre="analizar.py"):
        """Un programa escrito en la tarea y que ya corrió bien."""
        h = Herramientas(self.uno)
        h.previos.tomar()  # empieza la tarea
        (h.raiz / nombre).write_text(codigo, encoding="utf-8")
        salida = h.ejecutar(f"python {nombre}")
        self.assertTrue(salida.startswith("exit=0"), salida)
        return h

    def test_antes_de_borrar_un_programa_que_funciono_se_ofrece_guardarlo(self):
        h = self.corrido()
        r = h.ejecutar("del analizar.py")
        self.assertTrue(r.startswith("RECHAZADO"), r)
        self.assertIn("accion='guardar'", r)
        self.assertTrue((h.raiz / "analizar.py").exists())
        self.assertTrue(h.ejecutar("del analizar.py").startswith("exit=0"))
        self.assertFalse((h.raiz / "analizar.py").exists())

    def test_tambien_si_la_misma_orden_lo_corre_y_lo_borra(self):
        h = Herramientas(self.uno)
        h.previos.tomar()
        (h.raiz / "analizar.py").write_text(MIRA, encoding="utf-8")
        r = h.ejecutar("python analizar.py && del analizar.py")
        self.assertTrue(r.startswith("RECHAZADO"), r)
        self.assertTrue((h.raiz / "analizar.py").exists())

    def test_no_se_ofrece_lo_que_no_sirve_en_otra_carpeta(self):
        casos = {"corto.py": "print(1)\n", "escribe.py": MIRA + "open('informe.txt', 'w').close()\n",
                 "test_analizar.py": MIRA, "usa_modulo.py": "import ayuda\n" + MIRA}
        Herramientas(self.uno)
        (self.uno / "ayuda.py").write_text("X = 1\n", encoding="utf-8")
        for nombre, codigo in casos.items():
            with self.subTest(nombre):
                h = self.corrido(codigo, nombre)
                r = h.ejecutar(f"del {nombre}")
                self.assertTrue(r.startswith("exit=0"), r)

    def test_lo_ya_guardado_no_se_vuelve_a_ofrecer(self):
        h = self.corrido()
        self.assertIn("Guardada", h.herramienta("guardar", "vacios", "analizar.py", "lista los archivos vacíos"))
        self.assertTrue(h.ejecutar("del analizar.py").startswith("exit=0"))

    def test_no_se_guarda_con_la_carpeta_escrita(self):
        raiz = Herramientas(self.uno).raiz
        for codigo in (f'import os\nBASE = r"{raiz}"\nprint(os.listdir(BASE))\n',
                       "import os\nBASE = os.path.dirname(os.path.abspath(__file__))\nprint(BASE)\n"):
            _, salida = self.guardar(codigo, argumentos=())
            self.assertIn("carpeta actual", salida)
        self.assertEqual("", caja.lista())

    def test_la_carpeta_del_motor_se_dice_que_no_es_del_usuario(self):
        h = Herramientas(self.uno)
        (h.raiz / ".agente" / "tmp").mkdir(parents=True, exist_ok=True)
        (h.raiz / ".agente" / "tmp" / "marca").write_text("", encoding="utf-8")
        self.assertIn("no es del usuario", h.ejecutar("dir /s /b"))
        self.assertNotIn("no es del usuario", h.ejecutar("dir /s /b .agente"))


class DeFabrica(unittest.TestCase):
    """«revisar-carpeta» viene con el motor: lo que hizo mal Qwen4 a mano en m4339."""

    def setUp(self):
        base = aislar(self)
        self.skills = base / "skills"
        self.h = Herramientas(base / "carpeta")

    def poner(self, ruta, datos):
        destino = self.h.raiz / ruta
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(datos)

    def foto(self):
        rutas = (p for p in self.h.raiz.rglob("*") if ".agente" not in p.relative_to(self.h.raiz).parts)
        return sorted((p.relative_to(self.h.raiz).as_posix(), p.is_file() and p.read_bytes()) for p in rutas)

    def revisar(self, *args):
        return despachar(self.h, "herramienta", {"accion": "usar", "nombre": "revisar-carpeta", "argumentos": list(args)})

    def test_se_anuncia_y_no_cambia_nada(self):
        self.poner("a/foto.dat", b"x" * 500)
        self.poner("b/copia.txt", b"x" * 500)
        self.poner("b/gemelo.dat", b"y" * 500)  # pesa igual, otro contenido
        self.poner("vacio.txt", b"")
        self.poner("c/otro.log", b"")
        self.poner("grande.bin", b"z" * 4000)
        self.poner(".agente/tmp/marca", b"x" * 500)
        antes = self.foto()
        salida = self.revisar()
        self.assertTrue(salida.startswith("exit=0"), salida)
        self.assertIn("TOTAL: 6 archivos", salida)
        self.assertIn("1. grande.bin: 4000 bytes", salida)
        self.assertIn("VACÍOS (0 bytes): 2", salida)
        self.assertIn("grupos: 1; copias de más: 1; ocupan 500 bytes", salida)
        grupo = salida.partition("Grupo 1:")[2].partition("Dos archivos")[0]
        self.assertIn("a/foto.dat", grupo)
        self.assertIn("b/copia.txt", grupo)
        self.assertNotIn("gemelo", grupo)
        self.assertNotIn("marca", salida)
        self.assertEqual(antes, self.foto())

    def test_argumentos_y_carpeta_que_no_existe(self):
        self.poner("datos/uno.txt", b"1")
        self.poner("datos/dos.txt", b"22")
        salida = self.revisar("datos", "1")
        self.assertIn("LOS 1 MÁS PESADOS:", salida)
        self.assertIn("1. dos.txt", salida)
        salida = self.revisar("", "1")  # la carpeta vacía es la del proyecto
        self.assertIn("TOTAL: 2 archivos", salida)
        salida = self.revisar("no-esta")
        self.assertTrue(salida.startswith("exit=1"), salida)
        self.assertIn("No existe la carpeta", salida)

    def test_se_anuncia_solo_si_la_tarea_va_de_archivos(self):
        for tarea in (("Esta carpeta es un desorden. Dime qué archivos están repetidos aunque tengan otro nombre, "
                       "cuáles están vacíos y cuáles son los tres que más ocupan. No borres ni muevas nada."),
                      "Quiero saber qué hay repetido, qué está vacío y qué es lo más pesado.",
                      "find duplicate files in this folder"):
            self.assertIn("revisar-carpeta", caja.aviso_de_tarea(tarea), tarea)
        for tarea in ("di hola", "arregla el botón de guardar, que no se preocupe si el campo va vacío"):
            self.assertEqual("", caja.aviso_de_tarea(tarea), tarea)

    def test_un_skill_con_su_nombre_manda(self):
        for carpeta in (self.skills, self.skills / caja.APAGADOS):
            propia = carpeta / "revisar-carpeta"
            propia.mkdir(parents=True)
            self.assertEqual("", caja.lista(), str(carpeta))
            self.assertIsNone(caja.cargar("revisar-carpeta")[0], str(carpeta))
            propia.rmdir()
        self.assertIsNotNone(caja.cargar("revisar-carpeta")[0])


if __name__ == "__main__":
    unittest.main()
