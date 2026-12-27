"""Base probada de negocio: un sistema de ventas pedido en una carpeta sin código parte de agente/bases, no de cero."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agente import sin_lecciones_reales
from test_en_curso import Base
from test_terminar_revision import FIN

from agente import base_negocio, verificacion
from agente.proyecto import Informe

setUpModule = sin_lecciones_reales
RAIZ = Path(__file__).resolve().parents[2]
PY_FLASK = os.environ.get("AURA_PRUEBA_PY_FLASK") or (sys.executable if importlib.util.find_spec("flask") else None)
FERRETERIA = ("Necesito un sistema para mi ferretería. Tengo un administrador y empleados que atienden el mostrador. "
              "Quiero registrar los productos con su costo, su precio de venta y cuántos hay en existencia, y tener una "
              "lista de clientes. Cada venta tiene que descontar las existencias. Que funcione con un doble clic.")
NEGOCIOS = (
    FERRETERIA,
    ("Quiero un sistema completo para una cadena de 3 panaderías: que lo pueda abrir con doble clic. Cada panadería "
     "produce, vende al mostrador y hace pedidos por encargo. Hay dueño, encargado, panadero y cajero. Quiero "
     "controlar los ingredientes, el cierre de caja y que no me deje vender lo que no hay."),
    ("hazme un programa para mi taller mecanico, con ordenes de trabajo, repuestos con su stock y cobrar las "
     "reparaciones"),
)
OTROS = (
    "Hazme una página web para mi tienda que muestre los productos que vendo, con fotos.",
    "En esta carpeta está ventas.csv. Haz un programa que diga cuánto se vendió de cada producto.",
    "Hazme un programa que lea mis facturas en PDF y sume el total.",
    "¿Cómo hago un sistema de ventas con inventario para mi tienda?",
    "Hazme un sistema de ventas con inventario y empleados en React y Node.",
    "Quiero una aplicación de escritorio para las ventas y el inventario de mi tienda.",
    "Arregla el error del login.",
)


class Deteccion(unittest.TestCase):
    def test_un_sistema_de_ventas(self):
        for texto in NEGOCIOS:
            with self.subTest(texto[:40]):
                self.assertTrue(base_negocio.pide_negocio(texto))

    def test_lo_que_no_es_un_negocio_entero(self):
        for texto in OTROS:
            with self.subTest(texto[:40]):
                self.assertFalse(base_negocio.pide_negocio(texto))


class Carpeta(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_base_"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def poner(self, nombre: str, texto: str = "x", raiz: Path | None = None) -> Path:
        p = (raiz or self.dir) / nombre
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(texto, encoding="utf-8")
        return p

    def test_documentos_y_estado_de_aura_no_son_codigo(self):
        for nombre in ("README.md", "precios.csv", "logo.png", ".agente/nota.py"):
            self.poner(nombre)
        self.assertTrue(base_negocio.sin_codigo(self.dir))
        self.poner("viejo/app.py")
        self.assertFalse(base_negocio.sin_codigo(self.dir))

    def test_copiar_no_pisa_lo_que_habia(self):
        leeme = self.poner("README.md", "lo mío")
        creados = base_negocio.copiar(self.dir)
        self.assertEqual(leeme.read_text(encoding="utf-8"), "lo mío")
        self.assertNotIn(leeme, creados)
        self.assertIn(self.dir / "app.py", creados)
        self.assertIn(self.dir / "nucleo" / "esquema.sql", creados)

    def test_copiar_no_lleva_datos_ni_claves(self):
        origen = self.dir / "origen"
        for nombre in ("app.py", "datos.db", "clave_secreta.txt", "__pycache__/app.py"):
            self.poner(nombre, raiz=origen)
        with mock.patch.object(base_negocio, "ORIGEN", origen):
            creados = base_negocio.copiar(self.dir / "destino")
        self.assertEqual(creados, [self.dir / "destino" / "app.py"])


PORTADA_PROPIA = ('def ver():\n    return render_template("inicio.html")\n\n\n'
                  '@bp.route("/sucursal-activa"')
PANTALLA_PROPIA = '{% extends "base.html" %}\n{% block contenido %}<h1>Mi taller</h1>{% endblock %}\n'


class Adaptada(unittest.TestCase):
    """Lo que BASE.md manda cambiar (nombre, moneda, portada) no rompe las pruebas ni deja piezas sueltas."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_base_"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        base_negocio.copiar(self.dir)
        vista = self.dir / "vistas" / "inicio.py"  # la portada se reescribe: queda el cambio de sucursal, lo demás no
        texto, cambios = re.subn(r'def ver\(\):.*?@bp\.route\("/sucursal-activa"', lambda _: PORTADA_PROPIA,
                                 vista.read_text(encoding="utf-8"), flags=re.DOTALL)
        self.assertEqual(cambios, 1)
        texto = re.sub(r"^(from datetime|from nucleo import|from nucleo\.datos) .*\n", "", texto, flags=re.MULTILINE)
        vista.write_text(texto, encoding="utf-8")
        (self.dir / "plantillas" / "inicio.html").write_text(PANTALLA_PROPIA, encoding="utf-8")

    @unittest.skipUnless((verificacion.BIN / "vulture.exe").exists(), "sin vulture en el venv")
    def test_una_portada_propia_no_deja_funciones_sin_usar(self):
        inf = Informe()
        verificacion.codigo_muerto(self.dir, verificacion.archivos(self.dir, ".py"), inf)
        self.assertNotIn(verificacion.SIN_ANALISIS, inf.avisos)
        self.assertEqual(inf.errores, [])

    @unittest.skipUnless(PY_FLASK, "sin Flask en este intérprete (ni AURA_PRUEBA_PY_FLASK)")
    def test_las_pruebas_de_la_base_siguen_pasando(self):
        negocio = self.dir / "negocio.py"
        texto = negocio.read_text(encoding="utf-8")
        for antes, despues in (('MONEDA = "Bs"', 'MONEDA = "$"'), ("NOMBRE = ", 'NOMBRE = "Mi taller"  # ')):
            self.assertIn(antes, texto)
            texto = texto.replace(antes, despues, 1)
        negocio.write_text(texto, encoding="utf-8")
        r = subprocess.run([PY_FLASK, "-m", "unittest", "discover", "-s", "tests", "-t", "."], cwd=self.dir,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, check=False)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])


class Instalador(unittest.TestCase):
    def test_la_base_va_entera_en_el_instalador(self):
        conf = RAIZ / "src-tauri" / "tauri.conf.json"
        if not conf.is_file():
            self.skipTest("sin tauri.conf.json (instalado)")
        recursos = json.loads(conf.read_text(encoding="utf-8"))["bundle"]["resources"]
        incluidos = set()
        for patron, destino in recursos.items():
            if "/bases/" not in patron:
                continue
            hallados = list((conf.parent / patron).parent.glob(Path(patron).name))
            self.assertTrue(hallados, f"Tauri falla con un patrón vacío: {patron}")
            self.assertEqual(patron.removeprefix("../").rsplit("/", 1)[0], destino.rstrip("/"))
            incluidos.update(p.resolve() for p in hallados)
        self.assertEqual({p.resolve() for p in base_negocio.archivos_base()} - incluidos, set())


class EnElAgente(Base):
    def test_carpeta_vacia_recibe_la_base_y_el_mapa(self):
        a = self.agente()
        self.pedir(a, FERRETERIA, FIN)
        self.assertTrue((self.dir / "app.py").is_file())
        self.assertIn("[BASE COPIADA]", self.al_modelo())
        self.assertIn("Reglas que no se rompen", self.al_modelo())
        self.assertTrue(a.h.autoria.es_de_aura())  # si no, verificar se negaría a ejecutarlo

    def test_continuar_no_la_copia_otra_vez_y_conserva_el_mapa(self):
        a = self.agente()
        self.pedir(a, FERRETERIA, FIN)
        (self.dir / "ABRIR.bat").unlink()
        self.pedir(a, "continúa", FIN)
        self.assertFalse((self.dir / "ABRIR.bat").exists())
        self.assertIn("[BASE COPIADA]", a.ctx.lecciones)

    def test_sin_la_base_instalada_la_tarea_sigue(self):
        with mock.patch.object(base_negocio, "ORIGEN", self.dir / "no_existe"):
            self.pedir(self.agente(), FERRETERIA, FIN)
        self.assertNotIn("[BASE COPIADA]", self.al_modelo())

    def test_con_codigo_o_apagada_no_se_copia(self):
        (self.dir / "tienda.py").write_text("x = 1\n", encoding="utf-8")
        self.pedir(self.agente(), FERRETERIA, FIN)
        self.assertFalse((self.dir / "app.py").exists())
        self.assertNotIn("[BASE COPIADA]", self.al_modelo())

        vacia = self.dir / "otra"
        vacia.mkdir()
        a = self.agente(vacia)
        a.cfg["base_negocio"] = False
        self.pedir(a, FERRETERIA, FIN)
        self.assertFalse((vacia / "app.py").exists())


if __name__ == "__main__":
    unittest.main()
