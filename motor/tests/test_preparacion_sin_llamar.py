"""m4241: pytest no llama setUp en una clase que no hereda de unittest.TestCase; las pruebas escribían en el gastos.json real."""
import ast
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.verificacion import informe_proyecto, preparacion_sin_llamar

MALA = """import os
import app

class TestDatos:
    def setUp(self):
        app.RUTA = "temporal.json"

    def test_corrupto(self):
        with open(app.RUTA, "w") as f:
            f.write("basura")
        assert os.path.exists(app.RUTA)
"""


def marcados(codigo: str) -> list:
    return [(c, m) for _, c, m in preparacion_sin_llamar(ast.parse(codigo))]


class TestDeteccion(unittest.TestCase):
    def test_se_marca(self):
        self.assertEqual(marcados(MALA), [("TestDatos", "setUp")])
        self.assertEqual(marcados(MALA.replace("class TestDatos:", "class TestDatos(object):")), [("TestDatos", "setUp")])
        clase = "class TestX:\n    @classmethod\n    def setUpClass(cls): pass\n    def test_a(self): pass\n"
        self.assertEqual(marcados(clase), [("TestX", "setUpClass")])

    def test_no_se_marca(self):
        casos = [MALA.replace("class TestDatos:", "class TestDatos(unittest.TestCase):"),
                 MALA.replace("class TestDatos:", "class TestDatos(Base):"),
                 MALA.replace("class TestDatos:", "class Datos:"),
                 MALA.replace("def setUp", "def setup_method"),
                 MALA.replace("def test_corrupto", "def corrupto"),
                 MALA.replace("    def setUp", "    __test__ = False\n\n    def setUp"),
                 MALA.replace("    def setUp", "    @pytest.fixture(autouse=True)\n    def setUp"),
                 MALA + "\n    def setup_method(self):\n        self.setUp()\n"]
        for codigo in casos:
            with self.subTest(codigo=codigo):
                self.assertEqual(marcados(codigo), [])


class TestVerificar(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_preparacion_"))
        (self.dir / "app.py").write_text('RUTA = "datos.json"\n', encoding="utf-8")
        (self.dir / "datos.json").write_text("mis datos", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_da_error_y_no_ejecuta_las_pruebas(self):
        (self.dir / "test_app.py").write_text(MALA, encoding="utf-8")
        inf = informe_proyecto(self.dir, sys.executable, ".")
        self.assertEqual(sum("pytest NO llama a TestDatos.setUp()" in e for e in inf.errores), 1, inf.errores)
        self.assertEqual((self.dir / "datos.json").read_text(encoding="utf-8"), "mis datos")

    def test_un_modulo_que_no_recoge_pytest_no_se_marca(self):
        (self.dir / "tests").mkdir()
        (self.dir / "tests" / "ayuda.py").write_text(MALA, encoding="utf-8")
        inf = informe_proyecto(self.dir, sys.executable, ".")
        self.assertFalse([e for e in inf.errores if "NO llama" in e], inf.errores)


if __name__ == "__main__":
    unittest.main()
