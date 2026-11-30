"""m4216 node_palabras: el modelo puso «@echo off» y «pause» en los comandos; crear_bat los numeraba como pasos y, con el
pause de la plantilla, con doble clic había que pulsar una tecla dos veces."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agente import borrar

from agente.herramientas import Herramientas

FINAL = "if not defined AGENTE_NOPAUSE pause"


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_pausa_"))
        self.h = Herramientas(self.dir)

    def tearDown(self):
        self.h.detener_todos()
        borrar(self.dir)

    def crear(self, comandos) -> tuple[str, list[str]]:
        res = self.h.crear_bat("run", comandos)
        self.assertTrue(res.startswith("OK"), res)
        return res, (self.dir / "run.bat").read_text(encoding="utf-8").splitlines()

    def pausas(self, lineas) -> list[str]:
        return [x for x in lineas if re.match(r"(?i)@?pause\b", x) or x == FINAL]


class SeQuitan(Base):
    def test_el_caso_de_node(self):
        res, lineas = self.crear(["@echo off", "title Contador de Palabras", "node src/contador.js", "pause"])
        self.assertEqual(self.pausas(lineas), [FINAL])
        self.assertIn("echo [1/1] node src/contador.js", lineas)
        self.assertIn("title Contador de Palabras", lineas)
        self.assertEqual([x for x in lineas if "echo off" in x.lower()], ["@echo off"])
        self.assertIn("(1 pasos)", res)

    def test_variantes_del_final(self):
        for cola in (["pause >nul"], ["@pause"], ["PAUSE"], ["pause>nul"], ["pause", "echo Adios"], ["pause", "pause"],
                     ["echo Listo", "  pause  "]):
            _, lineas = self.crear(["ver", *cola])
            self.assertEqual(self.pausas(lineas), [FINAL], cola)
            self.assertIn("echo [1/1] ver", lineas, cola)

    def test_como_texto_de_varias_lineas(self):
        _, lineas = self.crear("@ECHO OFF\nver\npause\n")
        self.assertEqual(self.pausas(lineas), [FINAL])
        self.assertIn("echo [1/1] ver", lineas)

    def test_con_doble_clic_pide_una_sola_tecla(self):
        marca = self.dir / "marca.bat"
        marca.write_text("@echo off\nchcp 65001 >nul\npause\n", encoding="utf-8")
        entorno = {k: v for k, v in os.environ.items() if k != "AGENTE_NOPAUSE"}

        def abrir(bat: Path) -> str:
            return subprocess.run(["cmd", "/c", str(bat)], cwd=self.dir, env=entorno, input="\n\n\n\n", capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=60, check=False).stdout

        mensaje = abrir(marca).strip()  # «Presione una tecla…» en el idioma de este Windows
        self.assertTrue(mensaje)
        self.crear(["@echo off", "ver", "pause"])
        self.assertEqual(abrir(self.dir / "run.bat").count(mensaje), 1)


class SeQuedan(Base):
    def test_pause_en_medio(self):
        _, lineas = self.crear(["ver", "pause", "vol"])
        self.assertIn("echo [2/3] pause", lineas)
        self.assertEqual(self.pausas(lineas), ["pause", FINAL])

    def test_ordenes_que_solo_lo_nombran(self):
        for orden in ("python pause.py", "ver & pause", "timeout /t 3", "ver pause"):
            _, lineas = self.crear(["ver", orden])
            self.assertTrue(any(x.startswith("echo [2/2] ") for x in lineas), orden)
        _, lineas = self.crear(["ver", "echo pause", "echo @echo off es la primera linea"])
        self.assertIn("echo pause", lineas)
        self.assertTrue(any("es la primera linea" in x for x in lineas))


if __name__ == "__main__":
    unittest.main()
