"""Mapa de datos del plan: quién crea cada dato y quién lo usa, antes de programar (m4312)."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import mapa_datos as md
from agente.herramientas import Herramientas

PASOS = [
    "Diseñar la arquitectura: Flask + SQLite, roles (admin, cajero)",
    "Implementar modelo de datos: Usuario, Producto, Receta, Venta",
    "Implementar ventas: mostrador y carrito",
    "Crear tests de roles",
    "Crear run.bat",
    "Verificar el sistema completo",
]
DATOS = [
    "Usuario | admin, en la pantalla Usuarios | login",
    "Producto | admin, en la pantalla Productos | ventas, inventario",
    "Receta | panadero, en la pantalla Recetas | producción",
    "Venta | cajero, en la pantalla Ventas | caja, reportes",
]
APP = '''import sqlite3
from flask import Flask, render_template, request
app = Flask(__name__)
def con():
    return sqlite3.connect("x.db")
def init_db():
    con().executescript("""CREATE TABLE usuarios (id INTEGER PRIMARY KEY, nombre TEXT);
    CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT);
    CREATE TABLE recetas (id INTEGER PRIMARY KEY, nombre TEXT);
    CREATE TABLE ventas (id INTEGER PRIMARY KEY, total REAL);""")
    con().execute("INSERT INTO usuarios (nombre) VALUES ('admin')")
@app.route("/ventas/nueva", methods=["POST"])
def vender():
    con().execute("INSERT INTO ventas (total) VALUES (?)", (request.form["total"],))
    return render_template("ventas.html")
'''
ALTAS = '''@app.route("/usuarios/nuevo", methods=["POST"])
def nuevo_usuario():
    con().execute("INSERT INTO usuarios (nombre) VALUES (?)", (request.form["nombre"],))
    return "ok"
@app.route("/productos/nuevo", methods=["POST"])
def nuevo_producto():
    con().execute("INSERT INTO productos (nombre) VALUES (?)", (request.form["nombre"],))
    return "ok"
@app.route("/recetas/nueva", methods=["POST"])
def nueva_receta():
    con().execute("INSERT INTO recetas (nombre) VALUES (?)", (request.form["nombre"],))
    return "ok"
'''
MENU = '<a href="/ventas/nueva">Vender</a>'
MENU_ALTAS = MENU + '<a href="/usuarios/nuevo">U</a><a href="/productos/nuevo">P</a><a href="{{ url_for(\'nueva_receta\') }}">R</a>'


class LeerMapaTest(unittest.TestCase):
    def test_formas_de_escribirlo(self):
        quiero = ["* Producto | admin, en Productos | ventas"]
        for datos in (["Producto | admin, en Productos | ventas"], "- Producto | admin, en Productos | ventas\n",
                      [{"dato": "Producto", "crea": "admin, en Productos", "usa": "ventas"}],
                      {"Producto": {"crea": "admin, en Productos", "usa": "ventas"}},
                      [["Producto", "admin, en Productos", "ventas"]], ["Producto -> admin, en Productos -> ventas"]):
            self.assertEqual(quiero, [d.linea() for d in md.leer_mapa(datos)], datos)

    def test_vacio(self):
        for datos in (None, [], "", 3, [""]):
            self.assertEqual([], md.leer_mapa(datos))


class HuecosTest(unittest.TestCase):
    def test_mapa_completo_sin_huecos(self):
        self.assertEqual([], md.huecos(md.leer_mapa(DATOS), PASOS))

    def test_dato_que_nadie_crea(self):
        for quien in ("nadie", "", "-", "no se indica", "por definir"):
            h = md.huecos(md.leer_mapa([*DATOS[2:], "Usuario | admin, en Usuarios | login", f"Producto | {quien} | ventas"]), PASOS)
            self.assertEqual(1, len(h), quien)
            self.assertIn("«Producto»", h[0])

    def test_solo_datos_iniciales(self):
        h = md.huecos(md.leer_mapa([*DATOS, "Local | datos iniciales | ventas"]), PASOS)
        self.assertEqual(1, len(h))
        self.assertIn("«Local»", h[0])
        for vale in ("lista fija en los datos iniciales", "datos iniciales y admin en la pantalla Locales", "automático, al vender"):
            self.assertEqual([], md.huecos(md.leer_mapa([*DATOS, f"Local | {vale} | ventas"]), PASOS), vale)

    def test_dato_del_plan_que_falta_en_el_mapa(self):
        h = md.huecos(md.leer_mapa(DATOS[:2] + DATOS[3:]), PASOS)
        self.assertEqual(1, len(h))
        self.assertIn("Receta", h[0])

    def test_nombres_en_plural_o_con_otra_forma(self):
        pasos = ["Crear modelos: LoteProduccion, Productos, Ventas, VentaItem, Usuario"]
        mapa = md.leer_mapa(["lotes de producción | panadero, en Producción | x", "producto | admin, en P | x",
                             "venta | cajero, en V | x", "usuarios | admin, en U | x"])
        self.assertEqual([], md.huecos(mapa, pasos))


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_mapa_")).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.h = Herramientas(self.dir)

    def poner(self, app: str, menu: str) -> None:
        (self.dir / "templates").mkdir(exist_ok=True)
        (self.dir / "app.py").write_text(app, encoding="utf-8")
        (self.dir / "templates" / "base.html").write_text(menu, encoding="utf-8")
        (self.dir / "templates" / "ventas.html").write_text("<h1>Ventas</h1>", encoding="utf-8")

    def lineas(self) -> list[str]:
        return (self.dir / ".agente" / "plan.md").read_text(encoding="utf-8").splitlines()

    def test_sin_mapa_lo_pide_dos_veces_y_luego_deja_seguir(self):
        for _ in range(2):
            r = self.h.plan(PASOS)
            self.assertTrue(r.startswith("RECHAZADO"), r)
            self.assertIn("datos", r)
            self.assertFalse((self.dir / ".agente" / "plan.md").exists())
        r = self.h.plan(PASOS)
        self.assertTrue(r.startswith("Plan guardado (6 pasos)"), r)
        self.assertIn("[Aviso]", r)

    def test_planes_que_no_lo_necesitan(self):
        for pasos in (["Corregir el total de la venta", "verificar"], ["Crear juego.py con pygame", "Crear run.bat"],
                      ["Crear index.html con el menú y las secciones", "verificar"], ["Crear la base de datos SQLite y la consola", "tests"],
                      ["Leer models.py para ver el esquema de base de datos", "Revisar las pantallas y el login", "verificar"]):
            self.assertTrue(self.h.plan(pasos).startswith("Plan guardado"), pasos)
            self.assertFalse([l for l in self.lineas() if md.PASO in l or l.startswith("* ")])

    def test_con_mapa_anade_el_paso_antes_de_las_pruebas(self):
        r = self.h.plan(PASOS, DATOS)
        self.assertTrue(r.startswith("Plan guardado (7 pasos)"), r)
        pasos = [l for l in self.lineas() if l.startswith("- [ ]")]
        self.assertIn(md.PASO, pasos[3])
        self.assertIn("Producto (admin, en la pantalla Productos)", pasos[3])
        self.assertIn("Crear tests", pasos[4])
        self.assertEqual([f"* {d}" for d in DATOS], [l for l in self.lineas() if l.startswith("* ")])

    def test_mapa_con_huecos(self):
        r = self.h.plan(PASOS, DATOS[:1] + DATOS[2:])
        self.assertTrue(r.startswith("RECHAZADO"), r)
        self.assertIn("Producto", r)
        self.assertTrue(self.h.plan(PASOS, DATOS).startswith("Plan guardado"))

    def test_rehacer_el_plan_conserva_el_mapa(self):
        self.h.plan(PASOS, DATOS)
        r = self.h.plan(["Hacer las ventas", md.PASO + "viejo", "Verificar todo"])
        self.assertTrue(r.startswith("Plan guardado (3 pasos)"), r)
        self.assertEqual(4, len([l for l in self.lineas() if l.startswith("* ")]))
        self.assertEqual(1, sum(md.PASO in l for l in self.lineas()))
        self.assertNotIn("viejo", r)

    def test_el_mapa_de_otra_tarea_no_va_en_un_arreglo(self):
        self.h.plan(PASOS, DATOS)
        otra = Herramientas(self.dir)
        self.assertTrue(otra.plan(["Corregir el color del botón", "verificar"]).startswith("Plan guardado (2 pasos)"))
        self.assertFalse([l for l in self.lineas() if l.startswith("* ")])

    def test_paso_de_altas_sin_hacer(self):
        """La panadería: productos y recetas sin alta, usuarios solo de los datos iniciales."""
        self.poner(APP, MENU)
        self.h.plan(PASOS, DATOS)
        for _ in range(2):
            r = self.h.paso_hecho(4)
            self.assertTrue(r.startswith("RECHAZADO"), r)
            for nombre in ("«Usuario»", "«Producto»", "«Receta»"):
                self.assertIn(nombre, r)
            self.assertNotIn("«Venta»", r)
        r = self.h.paso_hecho(4)
        self.assertTrue(r.startswith("Paso 4 marcado"), r)
        self.assertIn("SIN RESOLVER", r)

    def test_paso_de_altas_hecho(self):
        self.poner(APP + ALTAS, MENU_ALTAS)
        self.h.plan(PASOS, DATOS)
        self.assertEqual("Paso 4 marcado como hecho. Siguiente: 1. " + PASOS[0], self.h.paso_hecho(4))

    def test_alta_que_ninguna_pagina_enlaza(self):
        self.poner(APP + ALTAS, MENU_ALTAS.replace('<a href="/productos/nuevo">P</a>', ""))
        self.h.plan(PASOS, DATOS)
        r = self.h.paso_hecho(4)
        self.assertTrue(r.startswith("RECHAZADO"), r)
        self.assertIn("/productos/nuevo", r)
        self.assertNotIn("«Receta»", r)

    def test_dato_sin_tabla_avisa_sin_frenar(self):
        self.poner(APP + ALTAS, MENU_ALTAS)
        self.h.plan(PASOS, [*DATOS, "Proveedor | admin, en la pantalla Proveedores | compras"])
        r = self.h.paso_hecho(4)
        self.assertTrue(r.startswith("Paso 4 marcado"), r)
        self.assertIn("Proveedor", r)

    def test_api_con_prefijo_aparte(self):
        app = APP + ALTAS.replace('"/', '"/api/')
        self.poner(app, MENU + "<script>api('/usuarios/nuevo'); api('/productos/nuevo'); api(`/recetas/nueva`)</script>")
        self.h.plan(PASOS, DATOS)
        self.assertTrue(self.h.paso_hecho(4).startswith("Paso 4 marcado"))


if __name__ == "__main__":
    unittest.main()
