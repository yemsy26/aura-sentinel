import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agente import verificacion
from agente.verificacion import Informe, archivos, llamadas_imposibles

CAJA = "def abrir():\n    return 1\n"


class LlamadasImposiblesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "proyecto"
        self.marca = Path(tmp.name) / "marca.txt"

    def revisar(self, ficheros: dict[str, str]) -> list[str]:
        for nombre, texto in ficheros.items():
            destino = self.dir / nombre
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_text(texto, encoding="utf-8")
        inf = Informe()
        llamadas_imposibles(self.dir, archivos(self.dir, ".py"), inf)
        self.assertEqual(inf.avisos, [])
        return inf.errores

    def test_funcion_que_no_existe(self):  # m4326 t1: caja.registrar
        errores = self.revisar({
            "nucleo/__init__.py": "", "nucleo/caja.py": CAJA,
            "propio/facturacion.py": "from nucleo import caja\n\n\ndef cobrar():\n    caja.registrar(1)\n",
            "app.py": "from nucleo.caja import registrar\n",
        })
        self.assertEqual(len(errores), 2, errores)
        self.assertTrue(any("facturacion.py:5" in e and "registrar" in e and "define: abrir" in e for e in errores), errores)
        self.assertTrue(any("app.py:1" in e for e in errores), errores)

    def test_codigo_correcto_y_dos_modulos_con_el_mismo_nombre(self):
        errores = self.revisar({
            "a/config.py": "NOMBRE = 1\n", "a/app.py": "import config\n\nprint(config.NOMBRE)\n",
            "b/config.py": "RUTA = 2\n", "b/app.py": "import config\n\nprint(config.RUTA)\n",
            "datos.py": "class Base:\n    def usar(self):\n        return self.sesion.commit()\n",
        })
        self.assertEqual(errores, [])

    def test_un_modulo_que_se_rellena_al_ejecutar_no_se_avisa(self):
        errores = self.revisar({"linea.py": "try:\n    from noexiste import *\nexcept ImportError:\n    pass\n",
                                "uso.py": "import linea\n\nlinea.completar()\n"})
        self.assertEqual(errores, [])

    def test_argumentos_que_no_encajan(self):
        errores = self.revisar({
            "nucleo/__init__.py": "", "nucleo/caja.py": "def anotar(tipo, monto, nota=''):\n    return tipo\n",
            "uso.py": "from nucleo import caja\nfrom nucleo.caja import anotar\n\n\ndef propia(a):\n    return a\n\n\n"
                      "caja.anotar('x')\nanotar('x', 1, color=2)\npropia(1, 2)\nx = {'tipo': 1}\ncaja.anotar(**x)\n",
        })
        self.assertEqual([e.split(" ")[0] for e in errores], ["uso.py:9", "uso.py:10", "uso.py:11"], errores)
        self.assertIn("def anotar(tipo, monto, nota='')", errores[0])

    def test_argumentos_con_decoradores_no_se_avisan(self):
        errores = self.revisar({
            "base.py": "def pone(fn):\n    def envuelta():\n        return fn(1)\n    return envuelta\n\n\n"
                       "@pone\ndef decorada(a):\n    return a\n",
            "uso.py": "import base\n\nbase.decorada()\n",
        })
        self.assertEqual(errores, [])

    def test_no_ejecuta_nada_del_proyecto(self):
        cebo = f"open({str(self.marca)!r}, 'a').write(__name__ + ' ')\n"
        ficheros = {f"{n}.py": cebo for n in ("multiprocessing", "isort", "dill", "tomlkit", "platformdirs", "mccabe",
                                              "colorama", "pylint_plugin", "__pkginfo__")}
        for n in ("astroid", "pylint"):
            ficheros[f"{n}/__init__.py"] = cebo
        ficheros[".pylintrc"] = f"[MAIN]\ninit-hook=open({str(self.marca)!r}, 'a').write('configuracion ')\n"
        ficheros["app.py"] = "import isort\nimport astroid\nimport pylint\nimport multiprocessing\n"
        ficheros["mio.py"] = CAJA
        ficheros["uso.py"] = "import mio\n\nmio.no_esta()\n"
        errores = self.revisar(ficheros)
        self.assertFalse(self.marca.exists(), self.marca.exists() and self.marca.read_text(encoding="utf-8"))
        self.assertTrue(any("no_esta" in e for e in errores), errores)

    def test_proyecto_enorme_no_se_revisa(self):
        self.dir.mkdir()
        (self.dir / "a.py").write_text("x = 1\n", encoding="utf-8")
        inf = Informe()
        llamadas_imposibles(self.dir, [self.dir / "a.py"] * (verificacion.TOPE_PYLINT + 1), inf)
        self.assertEqual(inf.errores, [])
        self.assertIn("pylint", inf.avisos[0])


if __name__ == "__main__":
    unittest.main()
