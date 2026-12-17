import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agente import version_python as vp
from agente.proyecto import Informe

INSTALADOS = [((3, 14, 5), r"C:\py314\python.exe"), ((3, 13, 16), r"C:\uv\py313\python.exe"), ((3, 12, 12), r"C:\mini\python.exe")]


def avisos(archivos: dict[str, str], actual=(3, 9, 0), conocidos=INSTALADOS) -> list[str]:
    with tempfile.TemporaryDirectory() as d:
        raiz = Path(d)
        for nombre, texto in archivos.items():
            (raiz / nombre).write_text(texto, encoding="utf-8")
        pys = sorted(raiz.glob("*.py"))
        inf = Informe()
        vp.comprobar(raiz, pys, "python", inf, version=lambda _p: actual, conocidos=conocidos)
        return inf.avisos


class RequisitoTest(unittest.TestCase):
    def test_rango(self):
        r = vp.Requisito.de_texto(">=3.10,<3.13", "x")
        self.assertTrue(r.cumple((3, 12, 5)))
        self.assertFalse(r.cumple((3, 9, 9)))
        self.assertFalse(r.cumple((3, 13, 0)))
        self.assertFalse(r.cumple((3, 14, 5)))

    def test_compatible_y_comodin(self):
        self.assertTrue(vp.Requisito.de_texto("~=3.9", "x").cumple((3, 14, 0)))
        self.assertFalse(vp.Requisito.de_texto("~=3.9.2", "x").cumple((3, 10, 0)))
        self.assertTrue(vp.Requisito.de_texto("==3.11.*", "x").cumple((3, 11, 8)))
        self.assertFalse(vp.Requisito.de_texto("==3.11.*", "x").cumple((3, 12, 0)))

    def test_texto_raro_no_se_interpreta(self):
        self.assertIsNone(vp.Requisito.de_texto("cualquiera", "x"))


class ComprobarTest(unittest.TestCase):
    def test_pyproject_pide_mas_y_hay_uno_instalado(self):
        a = avisos({"pyproject.toml": '[project]\nrequires-python = ">=3.12"\n', "m.py": "x = 1\n"})
        self.assertEqual(len(a), 1)
        self.assertIn("ENTORNO", a[0])
        self.assertIn("3.12", a[0])
        self.assertIn(r"C:\mini\python.exe", a[0])  # prefiere 3.12 al 3.13/3.14
        self.assertNotIn("uv python install", a[0])

    def test_sin_python_adecuado_baja_uno_privado(self):
        a = avisos({"pyproject.toml": '[project]\nrequires-python = ">=3.10"\n'}, conocidos=[((3, 9, 0), "p")])
        self.assertIn("uv python install 3.12", a[0])
        self.assertIn("PRIVADO", a[0])

    def test_tope_superior_con_python_nuevo(self):
        a = avisos({"pyproject.toml": '[project]\nrequires-python = ">=3.9,<3.13"\n'}, actual=(3, 14, 5))
        self.assertIn("<3.13", a[0])
        self.assertIn(r"C:\mini\python.exe", a[0])

    def test_python_version_y_runtime(self):
        self.assertEqual(len(avisos({".python-version": "3.11\n"}, actual=(3, 14, 5))), 1)
        self.assertEqual(len(avisos({"runtime.txt": "python-3.11.4\n"}, actual=(3, 11, 9))), 0)

    def test_sintaxis_match_en_python_viejo(self):
        a = avisos({"m.py": "match x:\n    case 1:\n        pass\n"}, actual=(3, 9, 0))
        self.assertEqual(len(a), 1)
        self.assertIn("match", a[0])
        self.assertIn("m.py:1", a[0])

    def test_sintaxis_ok_si_el_python_alcanza(self):
        self.assertEqual(avisos({"m.py": "match x:\n    case 1:\n        pass\n"}, actual=(3, 12, 0)), [])

    def test_readme_solo_cuenta_sin_otra_fuente(self):
        self.assertEqual(len(avisos({"README.md": "Requiere Python 3.11+\n"}, actual=(3, 9, 0))), 1)
        self.assertEqual(avisos({"README.md": "Requiere Python 3.11+\n", "pyproject.toml": 'requires-python = ">=3.8"'},
                                actual=(3, 9, 0)), [])

    def test_sin_requisitos_o_sin_version_no_avisa(self):
        self.assertEqual(avisos({"m.py": "x = 1\n"}), [])
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "pyproject.toml").write_text('requires-python = ">=3.12"', encoding="utf-8")
            inf = Informe()
            vp.comprobar(Path(d), [], "python", inf, version=lambda _p: None)
            self.assertEqual(inf.avisos, [])

    def test_venv_existente_no_se_borra(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d)
            (raiz / ".venv").mkdir()
            reqs = [vp.Requisito.de_texto(">=3.12", "x")]
            t = vp.solucion(raiz, reqs, INSTALADOS, True)
            self.assertNotIn("--clear", t)
            self.assertIn("pendiente", t)

    def test_sin_uv_primero_lo_instala(self):
        with tempfile.TemporaryDirectory() as d:
            reqs = [vp.Requisito.de_texto(">=3.12", "x")]
            self.assertIn("pip install --user uv", vp.solucion(Path(d), reqs, INSTALADOS, False))

    def test_requisitos_imposibles(self):
        with tempfile.TemporaryDirectory() as d:
            reqs = [vp.Requisito.de_texto(">=3.20", "x")]
            self.assertEqual(vp.solucion(Path(d), reqs, [], True), "")


class SalidaDeComandoTest(unittest.TestCase):
    def test_pip_dice_que_pide_otro_python(self):
        salida = "ERROR: Package 'foo' requires a different Python: 3.9.0 not in '>=3.11'"
        with tempfile.TemporaryDirectory() as d:
            pista = vp.pista_de_salida(Path(d), "python", salida, version=lambda _p: (3, 9, 0))
        self.assertIn(">=3.11", pista)
        self.assertIn("ENTORNO", pista)

    def test_salida_sin_relacion_no_da_pista(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(vp.pista_de_salida(Path(d), "python", "Traceback: KeyError", version=lambda _p: (3, 9, 0)), "")


class PistaEnEjecutarTest(unittest.TestCase):
    def test_la_orden_fallida_lleva_la_pista(self):
        from agente.herramientas import Herramientas
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "pyproject.toml").write_text('requires-python = ">=3.99"', encoding="utf-8")
            h = Herramientas(Path(d), max_chars=3000, timeout=30)
            salida = "ERROR: Package 'foo' requires a different Python: 3.14.5 not in '>=3.99'"
            pista = h._pista_python(salida)
            self.assertIn("ENTORNO", pista)
            self.assertEqual(h._pista_python("Traceback: KeyError"), "")


if __name__ == "__main__":
    unittest.main()


class PistaPorFalloDeCodigo(unittest.TestCase):
    def test_import_roto_por_version_avisa_del_entorno(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d)
            (raiz / "pyproject.toml").write_text('[project]\nname="x"\nrequires-python = ">=3.13"\n', encoding="utf-8")
            salida = "ImportError: cannot import name 'deprecated' from 'warnings'"
            pista = vp.pista_de_salida(raiz, "py", salida, version=lambda _p: (3, 12, 12))
            self.assertIn("ENTORNO", pista)

    def test_sin_desajuste_no_dice_nada(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d)
            (raiz / "pyproject.toml").write_text('[project]\nname="x"\nrequires-python = ">=3.10"\n', encoding="utf-8")
            salida = "SyntaxError: invalid syntax"
            self.assertEqual(vp.pista_de_salida(raiz, "py", salida, version=lambda _p: (3, 12, 12)), "")


class QuePythonSeUsa(unittest.TestCase):
    def test_python_a_secas_se_busca_en_el_path_y_no_junto_al_motor(self):
        llamadas = []

        def falso(cmd, **_):
            llamadas.append(cmd[0])
            return type("R", (), {"stdout": "3.14.5\n"})()

        with mock.patch.object(vp.shutil, "which", return_value=r"C:\scoop\python.exe"), \
                mock.patch.object(vp.subprocess, "run", falso):
            self.assertEqual(vp.version_de("python"), (3, 14, 5))
        self.assertEqual(llamadas, [r"C:\scoop\python.exe"])
