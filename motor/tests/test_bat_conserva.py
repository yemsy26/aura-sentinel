"""m4326: al rehacer el ABRIR.bat de la base se perdía la instalación de requirements.txt (una ronda) o «--abrir» (otra)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agente import borrar

from agente.herramientas import Herramientas

BASE = Path(__file__).resolve().parent.parent / "agente" / "bases" / "negocio" / "ABRIR.bat"


class AlRehacerElBat(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_conserva_"))
        self.h = Herramientas(self.dir)
        (self.dir / "app.py").write_text('import sys\nabrir = "--abrir" in sys.argv\n', encoding="utf-8")
        (self.dir / "requirements.txt").write_text("flask>=3,<4\n", encoding="utf-8")

    def tearDown(self):
        self.h.detener_todos()
        borrar(self.dir)

    def rehacer(self, comandos, anterior=None, **k) -> tuple[str, str]:
        (self.dir / "ABRIR.bat").write_text(anterior or BASE.read_text(encoding="utf-8"), encoding="utf-8")
        res = self.h.crear_bat("ABRIR.bat", comandos, **k)
        self.assertTrue(res.startswith("OK"), res)
        return res, (self.dir / "ABRIR.bat").read_text(encoding="utf-8")

    def test_no_pierde_la_instalacion_ni_abrir(self):
        res, bat = self.rehacer(["python app.py"])
        self.assertIn("%PY% app.py --abrir", bat)
        self.assertEqual(bat.count("pip install -q -r requirements.txt"), 1)
        self.assertLess(bat.index("pip install"), bat.index("%PY% app.py --abrir"))
        self.assertIn("Conservé", res)
        res, otra = self.rehacer(["python app.py"], anterior=bat)  # rehecho dos veces: igual
        self.assertEqual(otra, bat)

    def test_con_venv_no_se_instala_dos_veces(self):
        _, bat = self.rehacer(["python app.py"], usar_venv=True)
        self.assertIn("%PY% app.py --abrir", bat)
        self.assertEqual(bat.count("-r requirements.txt"), 1)

    def test_no_pone_una_opcion_que_el_script_ya_no_entiende(self):
        (self.dir / "app.py").write_text("print(1)\n", encoding="utf-8")
        _, bat = self.rehacer(["python app.py"])
        self.assertNotIn("--abrir", bat)

    def test_un_bat_nuevo_queda_como_antes(self):
        res = self.h.crear_bat("run", ["python app.py"])
        bat = (self.dir / "run.bat").read_text(encoding="utf-8")
        self.assertNotIn("--abrir", bat)
        self.assertNotIn("pip install", bat)
        self.assertNotIn("Conservé", res)


if __name__ == "__main__":
    unittest.main()
