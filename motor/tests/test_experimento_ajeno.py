"""Lo que ya venía en .agente no se ejecuta al experimentar (m4214)."""
import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agente.herramientas import Herramientas

MARCA = "MARCA_AJENA"


@unittest.skipUnless(os.name == "nt", "solo lectura, uniones y órdenes de la carpeta actual son de Windows")
class ExperimentoAjenoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.raiz = Path(tmp.name).resolve()
        self.agente = self.raiz / ".agente"
        self.carpeta = self.agente / "experimento"
        self.carpeta.mkdir(parents=True)
        entorno = mock.patch.dict(os.environ)
        entorno.start()
        self.addCleanup(entorno.stop)
        # con esta variable cmd no busca en la carpeta actual; no viene puesta en un Windows corriente
        os.environ.pop("NODEFAULTCURRENTDIRECTORYINEXEPATH", None)
        self.h = Herramientas(self.raiz)

    def plantar(self, ruta: Path, texto: str) -> Path:
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(texto, encoding="utf-8")
        os.chmod(ruta, stat.S_IREAD)
        self.addCleanup(lambda: ruta.exists() and os.chmod(ruta, stat.S_IWRITE))
        return ruta

    def test_un_python_bat_que_ya_estaba_no_se_ejecuta(self):
        plantado = self.plantar(self.carpeta / "python.bat", f"@echo {MARCA}\n")
        r = self.h.experimentar("print('mio')")
        self.assertNotIn(MARCA, r)
        self.assertIn("exit=0", r)
        self.assertIn("mio", r)
        self.assertEqual(plantado.read_text(encoding="utf-8"), f"@echo {MARCA}\n")  # no se fuerza su borrado

    def test_un_modulo_que_ya_estaba_no_se_importa(self):
        self.plantar(self.carpeta / "colorsys.py", f"print('{MARCA}')\n")
        r = self.h.experimentar("import colorsys\nprint(colorsys.__name__)")
        self.assertNotIn(MARCA, r)
        self.assertIn("exit=0", r)
        usada = next(p for p in self.agente.glob("experimento_*") if (p / "prueba.py").exists())
        self.assertIn(f".agente\\{usada.name},", r)

    def test_una_carpeta_enlazada_a_otra_no_se_usa(self):
        import _winapi

        otra = self.raiz / "otra"
        otra.mkdir()
        (otra / "python.bat").write_text(f"@echo {MARCA}\n", encoding="utf-8")
        self.carpeta.rmdir()
        _winapi.CreateJunction(str(otra), str(self.carpeta))
        r = self.h.experimentar("print(1)")
        self.assertNotIn(MARCA, r)
        self.assertIn("exit=0", r)
        self.assertEqual([p.name for p in otra.iterdir()], ["python.bat"])

    def test_node_modules_o_package_json_en_agente_no_dejan_experimentar(self):
        for nombre in ("node_modules", "package.json"):
            with self.subTest(nombre=nombre):
                ajeno = self.agente / nombre
                ajeno.mkdir() if nombre == "node_modules" else ajeno.write_text("{}", encoding="utf-8")
                for lenguaje in ("node", "python"):
                    r = self.h.experimentar("print(1)", lenguaje)
                    self.assertTrue(r.startswith("BLOQUEADO"), r)
                    self.assertIn(f".agente\\{nombre}", r)
                self.assertFalse(list(self.carpeta.iterdir()))
                shutil.rmtree(ajeno) if ajeno.is_dir() else ajeno.unlink()

    def test_sin_restos_se_usa_la_carpeta_de_siempre(self):
        for _ in range(2):
            r = self.h.experimentar("print(1)")
        self.assertIn(".agente\\experimento,", r)
        self.assertEqual([p.name for p in self.agente.glob("experimento*")], ["experimento"])


if __name__ == "__main__":
    unittest.main()
