"""m4216 tienda_roles: test.bat creaba .venv, instalaba solo requirements.txt (sin pytest) y lanzaba «python -m pytest»:
«No module named pytest» con doble clic. El agente probó con el pytest del sistema y verificar daba 0 errores."""
import shutil
import tempfile
import unittest
from pathlib import Path

from agente.herramientas import Herramientas
from agente.proyecto import Informe
from agente.verificacion import bats


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="test_sin_pytest_"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def poner(self, nombre: str, texto: str):
        p = self.dir / nombre
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(texto, encoding="utf-8")

    def crear(self, nombre: str, comandos: list, usar_venv: bool = True):
        h = Herramientas(self.dir, max_chars=30000, timeout=30)
        self.addCleanup(h.detener_todos)
        self.assertIn("OK creado", h.crear_bat(nombre, comandos, usar_venv=usar_venv))

    def errores(self) -> list[str]:
        inf = Informe()
        bats(self.dir, sorted(self.dir.rglob("*.bat")), inf)
        return [e for e in inf.errores if "pytest" in e]


class DaError(Base):
    def test_el_caso_de_la_tienda(self):
        self.poner("requirements.txt", "Flask>=3.1\nFlask-Login>=0.6\nFlask-SQLAlchemy>=3.1\n")
        self.crear("test.bat", ["python -m pytest tests/ -v"])
        e = self.errores()
        self.assertEqual(len(e), 1, e)
        self.assertIn("test.bat", e[0])
        self.assertIn("requirements.txt", e[0])

    def test_sin_requirements(self):
        self.crear("test.bat", ["python -m pytest -q"])
        self.assertEqual(len(self.errores()), 1)

    def test_pytest_como_orden(self):
        self.poner("requirements.txt", "flask\n")
        self.crear("test.bat", ["pytest -v"])
        self.assertEqual(len(self.errores()), 1)

    def test_bat_a_mano_con_el_python_del_venv(self):
        self.poner("test.bat", '@echo off\ncd /d "%~dp0"\npython -m venv .venv\n.venv\\Scripts\\pip install -r requirements.txt\n'
                               ".venv\\Scripts\\python.exe -m pytest\n")
        self.poner("requirements.txt", "flask\n# pytest no se usa\n")
        self.assertEqual(len(self.errores()), 1)

    def test_otro_bat_crea_el_venv(self):
        self.poner("requirements.txt", "flask\n")
        self.crear("run.bat", ["python app.py"])
        self.poner("test.bat", '@echo off\ncd /d "%~dp0"\ncall .venv\\Scripts\\activate.bat\npython -m pytest\n')
        self.assertEqual(len(self.errores()), 1)

    def test_un_requirements_dev_que_nadie_instala(self):
        self.poner("requirements.txt", "flask\n")
        self.poner("requirements-dev.txt", "pytest\n")
        self.crear("test.bat", ["python -m pytest"])
        self.assertEqual(len(self.errores()), 1)


class NoDaError(Base):
    def test_requirements_trae_pytest(self):
        for linea in ("pytest", "pytest>=8.0", "PyTest == 9.2.0", "pytest-flask", "pytest[testing]; python_version>'3'"):
            self.poner("requirements.txt", f"flask\n{linea}\n")
            self.crear("test.bat", ["python -m pytest"])
            self.assertEqual(self.errores(), [], linea)

    def test_requirements_incluye_otro_archivo(self):
        self.poner("requirements.txt", "-r base/dev.txt\n")
        self.poner("base/dev.txt", "pytest\n")
        self.crear("test.bat", ["python -m pytest"])
        self.assertEqual(self.errores(), [])

    def test_el_bat_lo_instala(self):
        self.poner("requirements.txt", "flask\n")
        for orden in ("pip install pytest", 'python -m pip install -q "pytest>=8"', "pip install flask pytest-cov"):
            self.crear("test.bat", [orden, "python -m pytest"])
            self.assertEqual(self.errores(), [], orden)

    def test_el_bat_instala_requirements_dev(self):
        self.poner("requirements-dev.txt", "pytest\n")
        self.crear("test.bat", ["pip install -r requirements-dev.txt", "python -m pytest"])
        self.assertEqual(self.errores(), [])

    def test_otro_bat_lo_instala(self):
        self.crear("install.bat", ["pip install pytest"])
        self.poner("test.bat", '@echo off\ncd /d "%~dp0"\ncall .venv\\Scripts\\activate.bat\npytest\n')
        self.assertEqual(self.errores(), [])

    def test_sin_venv(self):
        self.crear("test.bat", ["python -m pytest"], usar_venv=False)
        self.assertEqual(self.errores(), [])

    def test_no_se_puede_saber(self):
        casos = (["pip install -e .[test]", "pytest"], ["pip install .", "pytest"], ["uv sync", "pytest"],
                 ["pip install -r %EXTRA%", "pytest"], ["pip install -r no_existe.txt", "pytest"])
        for comandos in casos:
            self.crear("test.bat", comandos)
            self.assertEqual(self.errores(), [], comandos)

    def test_venv_con_paquetes_del_sistema(self):
        self.poner("test.bat", '@echo off\ncd /d "%~dp0"\npython -m venv --system-site-packages .venv\n'
                               "call .venv\\Scripts\\activate.bat\npython -m pytest\n")
        self.assertEqual(self.errores(), [])

    def test_solo_lo_menciona(self):
        self.poner("requirements.txt", "flask\n")
        self.crear("run.bat", ["echo usa python -m pytest para probar", "python -m unittest"])
        self.assertEqual(self.errores(), [])


if __name__ == "__main__":
    unittest.main()
