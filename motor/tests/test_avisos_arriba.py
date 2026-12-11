"""Avisos de la web que no deben quedar enterrados entre el ruido, y la entrada de un proyecto con blueprint (carpeta 33)."""
import shutil
import tempfile
import unittest
from pathlib import Path

from agente import verificacion
from agente.proyecto import Informe


class AvisosArriba(unittest.TestCase):
    def test_el_aviso_importante_sale_primero(self):
        inf = Informe()
        for i in range(12):
            inf.avisos.append(f"tests/t.py:{i} variable asignada y NUNCA usada")
        inf.aviso_arriba("1 archivo se carga de internet (cdn.jsdelivr.net): chart.js@4")
        lineas = [x for x in inf.texto(10000).splitlines() if x.startswith("- ")]
        self.assertIn("de internet", lineas[0])
        self.assertEqual(len(lineas), 13)

    def test_el_resto_conserva_su_orden(self):
        inf = Informe()
        inf.avisos += ["a", "b"]
        inf.aviso_arriba("z")
        inf.avisos.append("c")
        lineas = [x for x in inf.texto(1000).splitlines() if x.startswith("- ")]
        self.assertEqual(lineas, ["- z", "- a", "- b", "- c"])

    def test_cuenta_como_aviso(self):
        inf = Informe()
        inf.aviso_arriba("x")
        self.assertIn("1 AVISOS", inf.texto(1000))


class EntradaConBlueprint(unittest.TestCase):
    def setUp(self):
        self.raiz = Path(tempfile.mkdtemp(prefix="agente_t_"))
        self.addCleanup(shutil.rmtree, self.raiz, ignore_errors=True)

    def test_main_sin_arranque_cede_ante_app(self):
        (self.raiz / "main.py").write_text("from flask import Blueprint\nmain_bp = Blueprint('main', __name__)\n")
        (self.raiz / "app.py").write_text("if __name__ == '__main__':\n    crear_app().run()\n")
        rutas = [self.raiz / "main.py", self.raiz / "app.py"]
        self.assertEqual(verificacion.entrada_python(self.raiz, rutas).name, "app.py")

    def test_main_con_arranque_sigue_ganando(self):
        (self.raiz / "main.py").write_text("if __name__ == '__main__':\n    pass\n")
        (self.raiz / "app.py").write_text("if __name__ == '__main__':\n    pass\n")
        rutas = [self.raiz / "main.py", self.raiz / "app.py"]
        self.assertEqual(verificacion.entrada_python(self.raiz, rutas).name, "main.py")

    def test_sin_ninguno_con_arranque_queda_como_antes(self):
        (self.raiz / "main.py").write_text("x = 1\n")
        self.assertEqual(verificacion.entrada_python(self.raiz, [self.raiz / "main.py"]).name, "main.py")


if __name__ == "__main__":
    unittest.main()
