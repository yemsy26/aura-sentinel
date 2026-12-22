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
        salida = h.crear_bat(nombre, comandos, usar_venv=usar_venv)
        self.assertIn("OK creado", salida)
        return salida

    def a_mano(self, orden: str, nombre: str = "test.bat"):
        self.poner(nombre, '@echo off\ncd /d "%~dp0"\npython -m venv .venv\ncall .venv\\Scripts\\activate.bat\n'
                           f"if exist requirements.txt python -m pip install -r requirements.txt\n{orden}\n")

    def errores(self) -> list[str]:
        inf = Informe()
        bats(self.dir, sorted(self.dir.rglob("*.bat")), inf)
        return [e for e in inf.errores if "pytest" in e]


class DaError(Base):
    def test_el_caso_de_la_tienda(self):
        self.poner("requirements.txt", "Flask>=3.1\nFlask-Login>=0.6\nFlask-SQLAlchemy>=3.1\n")
        self.a_mano("python -m pytest tests/ -v")
        e = self.errores()
        self.assertEqual(len(e), 1, e)
        self.assertIn("test.bat", e[0])
        self.assertIn("requirements.txt", e[0])

    def test_sin_requirements(self):
        self.a_mano("python -m pytest -q")
        self.assertEqual(len(self.errores()), 1)

    def test_pytest_como_orden(self):
        self.poner("requirements.txt", "flask\n")
        self.a_mano("pytest -v")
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
        self.a_mano("python -m pytest")
        self.assertEqual(len(self.errores()), 1)


class CrearBatLoInstala(Base):
    """m4324 (r12, pasos 598-600): verificar y terminar rechazaban el test.bat que crear_bat acababa de generar."""

    def lineas(self, nombre: str = "test.bat") -> list[str]:
        return (self.dir / nombre).read_text(encoding="utf-8").splitlines()

    def test_lo_instala_antes_de_lanzarlo(self):
        casos = (["python -m pytest tests/ -v"], ["pytest -v"], ["py -m pytest"], ["echo pruebas", "python -m pytest -q"],
                 ["if exist tests (\n  python -m pytest\n)"])
        for requisitos in (None, "Flask>=3.1\n"):
            if requisitos:
                self.poner("requirements.txt", requisitos)
            for comandos in casos:
                self.crear("test.bat", comandos)
                self.assertEqual(self.errores(), [], comandos)
                lineas = self.lineas()
                instala = [i for i, x in enumerate(lineas) if x.startswith("python -m pip install -q pytest ||")]
                self.assertEqual(len(instala), 1, comandos)
                primero = next(i for i, x in enumerate(lineas) if x.startswith("echo [1/"))
                self.assertLess(instala[0], primero, comandos)  # dentro del .venv ya activado y antes de los pasos
                self.assertGreater(instala[0], next(i for i, x in enumerate(lineas) if "activate.bat" in x), comandos)

    def test_cada_bat_instala_el_suyo(self):
        self.poner("requirements.txt", "flask\n")
        for nombre in ("test.bat", "run_tests.bat"):
            self.crear(nombre, ["python -m pytest"])
            instala = [x for x in self.lineas(nombre) if x.startswith("python -m pip install -q pytest ||")]
            self.assertEqual(len(instala), 1, nombre)
        self.assertEqual(self.errores(), [])

    def test_con_otro_entorno_no_se_instala_donde_no_sirve(self):
        self.poner("requirements.txt", "flask\n")
        casos = (["python -m venv venv", "call venv\\Scripts\\activate.bat", "python -m pytest"],
                 ["venv\\Scripts\\python.exe -m pytest"])
        for comandos in casos:
            salida = self.crear("test.bat", comandos)
            self.assertIn("OJO", salida, comandos)
            self.assertNotIn("install -q pytest", "\n".join(self.lineas("test.bat")))
            self.assertTrue(self.errores(), comandos)

    def test_una_carpeta_scripts_propia_no_es_otro_entorno(self):
        self.crear("test.bat", [r"python tools\scripts\preparar.py", "python -m pytest"])
        self.assertIn("pip install -q pytest", "\n".join(self.lineas()))

    def test_se_instala_justo_antes_del_paso_que_lo_lanza(self):
        self.poner("requirements.txt", "flask\n")
        salida = self.crear("test.bat", ["cd api", "call .venv\\Scripts\\activate.bat", "python -m pytest"])
        lineas = self.lineas("test.bat")
        i = next(n for n, x in enumerate(lineas) if x.startswith("python -m pip install -q pytest ||"))
        self.assertNotIn("OJO", salida)
        self.assertTrue(lineas[i + 1].startswith("echo [3/3]"), lineas)

    def test_no_anade_nada_si_no_hace_falta(self):
        for requisitos, comandos in (("flask\npytest\n", ["python -m pytest"]), ("flask\n", ["python app.py"]),
                                     ("flask\n", ["pip install pytest", "python -m pytest"])):
            self.poner("requirements.txt", requisitos)
            self.crear("test.bat", comandos)
            self.assertFalse([x for x in self.lineas() if x.startswith("python -m pip install -q pytest ||")], comandos)

    def test_sin_venv_propio_avisa_en_la_respuesta(self):
        self.poner("requirements.txt", "flask\n")
        self.crear("run.bat", ["python app.py"])
        h = Herramientas(self.dir, max_chars=30000, timeout=30)
        self.addCleanup(h.detener_todos)
        r = h.crear_bat("test.bat", ["call .venv\\Scripts\\activate.bat", "python -m pytest"])
        self.assertIn("nada lo instala", r)
        self.assertNotIn("pip install -q pytest", (self.dir / "test.bat").read_text(encoding="utf-8"))
        self.assertNotIn("OJO", h.crear_bat("otro.bat", ["python app.py"]))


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
