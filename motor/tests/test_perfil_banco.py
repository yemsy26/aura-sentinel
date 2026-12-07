import importlib
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

BENCH = Path(__file__).resolve().parents[2] / "bench"


@unittest.skipUnless((BENCH / "correr.py").is_file(), "sin bench (motor instalado)")
class PerfilDelBanco(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(BENCH))
        self.addCleanup(sys.path.remove, str(BENCH))
        self.correr = importlib.import_module("correr")
        self.M = self.correr.M
        self.addCleanup(setattr, self.M, "ENV", self.M.ENV)
        self.M.ENV = {"X": "1"}
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)

    def test_copia_y_pasa_la_carpeta_al_motor(self):
        origen = Path(self.t.name) / "gemma4.json"
        origen.write_text(json.dumps({"muestreo": {"temperature": 1.0}}), encoding="utf-8")
        self.assertEqual(self.correr.preparar_perfil(origen), "gemma4.json")
        carpeta = Path(self.M.ENV["AGENTE_PERFILES"])
        self.assertNotEqual(carpeta, origen.parent)
        self.assertEqual(json.loads((carpeta / "gemma4.json").read_text(encoding="utf-8"))["muestreo"]["temperature"], 1.0)
        self.assertTrue(origen.is_file())

    def test_archivo_malo_sale_con_error(self):
        for nombre in ("a b.json", "x.txt"):
            (Path(self.t.name) / nombre).write_text("{}", encoding="utf-8")
            with self.assertRaises(SystemExit):
                self.correr.preparar_perfil(Path(self.t.name) / nombre)
        with self.assertRaises(SystemExit):
            self.correr.preparar_perfil(Path(self.t.name) / "falta.json")
        self.assertNotIn("AGENTE_PERFILES", self.M.ENV)

    def test_un_proceso_que_queda_vivo_no_bloquea_el_banco(self):
        # m4260: la misión dejó una ventana abierta, heredó la tubería y el banco esperó 5 h
        self.addCleanup(setattr, self.M, "MOTOR", self.M.MOTOR)
        self.M.ENV = dict(os.environ)
        self.M.MOTOR = Path.cwd()
        codigo = "import subprocess,sys;subprocess.Popen([sys.executable,'-c','import time;time.sleep(40)']);print('hola')"
        t0 = time.time()
        texto, parada = self.correr.correr_agente([sys.executable, "-c", codigo], 5)
        self.assertLess(time.time() - t0, 25)
        self.assertIn("hola", texto)
        self.assertEqual(parada, "")


class MotorUsaLaVariable(unittest.TestCase):
    def test_variable_cambia_la_carpeta_del_usuario(self):
        from agente import perfiles
        with mock.patch.dict(os.environ, {"AGENTE_PERFILES": "C:/otra"}):
            importlib.reload(perfiles)
            self.assertEqual(perfiles.DIR_USUARIO, Path("C:/otra"))
        importlib.reload(perfiles)
        self.assertEqual(perfiles.DIR_USUARIO.name, "perfiles")
        self.assertNotEqual(perfiles.DIR_USUARIO, Path("C:/otra"))


if __name__ == "__main__":
    unittest.main()
