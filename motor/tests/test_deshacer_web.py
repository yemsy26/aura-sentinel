"""m4333: «Quitar» devolvía las existencias dos veces (y otra con la cuenta anulada) o daba 500, y cancelar una orden sin pagos
dejaba su cuenta por cobrar. El recorrido nunca pulsaba Quitar, Anular ni Cancelar."""
import importlib.util
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from agente import deshacer_web, recorrido_web
from agente.base_en_servidor import detectar

PY_FLASK = os.environ.get("AURA_PRUEBA_PY_FLASK") or (sys.executable if importlib.util.find_spec("flask") else None)
BASE = Path(__file__).resolve().parents[1] / "agente" / "bases" / "negocio"

TALLER = '''
import sqlite3
from flask import Flask, redirect, request, session

ARREGLADO = False
CON_ROLES = False  # como en m4333: «Quitar» solo lo ven gerente y cajero, y no hay más cuenta que la del dueño
app = Flask(__name__)
app.secret_key = "x"


def base():
    c = sqlite3.connect("datos.db", isolation_level=None)
    c.row_factory = sqlite3.Row
    return c


base().executescript("""
create table if not exists sucursales(id integer primary key, nombre text, activo int default 1);
create table if not exists usuarios(id integer primary key, usuario text, rol text, sucursal_id int);
create table if not exists productos(id integer primary key, nombre text);
create table if not exists existencias(sucursal_id int, producto_id int, cantidad real check (cantidad >= 0),
                                       primary key (sucursal_id, producto_id));
create table if not exists cuentas(id integer primary key, origen text, origen_id int, anulada_en text, pagado real default 0);
create table if not exists cargos(id integer primary key, cuenta_id int, producto_id int, concepto text, cantidad real, precio real);
create table if not exists ordenes(id integer primary key, trabajo text, estado text default 'abierta', cuenta_id int);
insert or ignore into sucursales(id, nombre) values (1, 'Principal'), (2, 'Anexo');
insert or ignore into usuarios values (1, 'dueno', 'admin', 1);
insert or ignore into productos values (1, 'Filtro');
insert or ignore into existencias values (1, 1, 5);
""")


def pagina(cuerpo):
    return ('<!doctype html><html lang="es"><body><nav><a href="/">Inicio</a><a href="/ordenes">Órdenes</a>'
            '<a href="/ordenes/nueva">Nueva orden</a></nav>' + cuerpo + "</body></html>")


def yo():
    return base().execute("select * from usuarios where usuario = ?", (session.get("usuario"),)).fetchone()


@app.before_request
def puerta():
    if CON_ROLES and request.path != "/entrar" and not yo():
        return redirect("/entrar")


@app.route("/entrar", methods=["GET", "POST"])
def entrar():
    if request.method == "POST" and (request.form["usuario"], request.form["clave"]) == ("dueno", "dueno1234"):
        session["usuario"] = "dueno"
        return redirect("/")
    return pagina('<form method="post"><input name="usuario" required><input type="password" name="clave" required>'
                  '<button>Entrar</button></form>')


def boton(accion, texto, campos=""):
    return f'<form method="post" action="{accion}">{campos}<button type="submit">{texto}</button></form>'


def mover(c, producto, cantidad):
    c.execute("update existencias set cantidad = cantidad + ? where producto_id = ? and sucursal_id = 1", (cantidad, producto))


def lineas(c, cuenta):
    return c.execute("select * from cargos where cuenta_id = ?", (cuenta,)).fetchall()


def anular(c, cuenta):
    for g in lineas(c, cuenta):
        if g["producto_id"]:
            mover(c, g["producto_id"], g["cantidad"])
    c.execute("update cuentas set anulada_en = 'hoy' where id = ?", (cuenta,))


@app.route("/")
def inicio():
    return pagina("<p>Taller</p>")


@app.route("/ordenes")
def ordenes():
    return pagina("".join(f'<a href="/ordenes/{o["id"]}">Orden {o["id"]}</a>' for o in base().execute("select * from ordenes")))


@app.route("/ordenes/nueva", methods=["GET", "POST"])
def nueva():
    if request.method == "POST":
        c = base()
        oid = c.execute("insert into ordenes(trabajo) values (?)", (request.form["trabajo"],)).lastrowid
        cid = c.execute("insert into cuentas(origen, origen_id) values ('orden', ?)", (oid,)).lastrowid
        c.execute("update ordenes set cuenta_id = ? where id = ?", (cid, oid))
        return redirect(f"/ordenes/{oid}")
    return pagina('<form method="post"><input name="trabajo" required><button>Crear orden</button></form>')


@app.route("/ordenes/<int:oid>")
def orden(oid):
    c = base()
    o = c.execute("select * from ordenes where id = ?", (oid,)).fetchone()
    u = yo() if CON_ROLES else None
    if u and u["rol"] != "admin" and u["sucursal_id"] != 2:  # las órdenes son del Anexo, la primera por nombre
        return redirect("/")
    h = f'<h1>Orden {oid}: {o["estado"]}</h1><a href="/cuentas/{o["cuenta_id"]}">Ver cuenta completa</a>'
    if o["estado"] == "abierta":
        h += (f'<form method="post" action="/ordenes/{oid}/repuesto"><select name="producto_id" required><option value="">Elige'
              '</option><option value="1">Filtro</option></select><input type="number" name="cantidad" min="1" required>'
              '<button>Agregar repuesto</button></form>'
              f'<form method="post" action="/ordenes/{oid}/servicio"><input name="concepto" required>'
              '<input type="number" name="precio" required><button>Agregar servicio</button></form>'
              f'<form method="post" action="/ordenes/{oid}/estado"><select name="estado"><option value="abierta">Abierta</option>'
              '<option value="cancelada">Cancelar</option></select><button>Actualizar estado</button></form>')
        for g in lineas(c, o["cuenta_id"]):
            tipo = "repuesto" if g["producto_id"] else "servicio"
            h += f'<p>{g["concepto"]}</p>'
            if not u or u["rol"] in ("gerente", "cajero"):
                h += boton(f"/ordenes/{oid}/quitar_{tipo}/{g['id']}", "Quitar")
    return pagina(h)


@app.route("/ordenes/<int:oid>/repuesto", methods=["POST"])
def repuesto(oid):
    c = base()
    o = c.execute("select * from ordenes where id = ?", (oid,)).fetchone()
    q = float(request.form["cantidad"])
    if q <= c.execute("select cantidad from existencias where sucursal_id = 1").fetchone()[0]:
        c.execute("insert into cargos(cuenta_id, producto_id, concepto, cantidad, precio) values (?, 1, 'Filtro', ?, 10)",
                  (o["cuenta_id"], q))
        mover(c, 1, -q)
    return redirect(f"/ordenes/{oid}")


@app.route("/ordenes/<int:oid>/servicio", methods=["POST"])
def servicio(oid):
    c = base()
    o = c.execute("select * from ordenes where id = ?", (oid,)).fetchone()
    c.execute("insert into cargos(cuenta_id, concepto, cantidad, precio) values (?, ?, 1, ?)",
              (o["cuenta_id"], request.form["concepto"], float(request.form["precio"])))
    return redirect(f"/ordenes/{oid}")


@app.route("/ordenes/<int:oid>/quitar_repuesto/<int:cargo>", methods=["POST"])
def quitar_repuesto(oid, cargo):
    c = base()
    o = c.execute("select * from ordenes where id = ?", (oid,)).fetchone()
    g = c.execute("select * from cargos where id = ?", (cargo,)).fetchone()
    if o["estado"] != "abierta" or g is None:
        return pagina("<p>No se puede quitar.</p>"), 409
    if not ARREGLADO:
        mover(c, g["producto_id"], g["cantidad"])
    if c.execute("select anulada_en from cuentas where id = ?", (o["cuenta_id"],)).fetchone()[0]:
        return pagina("<p>La cuenta está anulada.</p>")
    mover(c, g["producto_id"], g["cantidad"])
    c.execute("delete from cargos where id = ?", (cargo,))
    return redirect(f"/ordenes/{oid}")


@app.route("/ordenes/<int:oid>/quitar_servicio/<int:cargo>", methods=["POST"])
def quitar_servicio(oid, cargo):
    c = base()
    g = c.execute("select * from cargos where id = ?", (cargo,)).fetchone()
    if g and (ARREGLADO or g["origen"]):
        c.execute("delete from cargos where id = ?", (cargo,))
    return redirect(f"/ordenes/{oid}")


@app.route("/ordenes/<int:oid>/estado", methods=["POST"])
def estado(oid):
    c = base()
    o = c.execute("select * from ordenes where id = ?", (oid,)).fetchone()
    if o["estado"] != "abierta":
        return redirect(f"/ordenes/{oid}")
    nuevo = request.form["estado"]
    c.execute("update ordenes set estado = ? where id = ?", (nuevo, oid))
    cuenta = c.execute("select * from cuentas where id = ?", (o["cuenta_id"],)).fetchone()
    if nuevo == "cancelada" and not cuenta["anulada_en"] and (ARREGLADO or cuenta["pagado"] > 0):
        anular(c, cuenta["id"])
    return redirect(f"/ordenes/{oid}")


@app.route("/cuentas/<int:cid>")
def cuenta(cid):
    c = base()
    h = f"<h1>Cuenta {cid}</h1>"
    if not c.execute("select anulada_en from cuentas where id = ?", (cid,)).fetchone()[0]:
        h += "".join(boton(f"/cuentas/{cid}/quitar/{g['id']}", "Quitar") for g in lineas(c, cid))
        h += boton(f"/cuentas/{cid}/anular", "Anular cuenta")
    return pagina(h)


@app.route("/cuentas/<int:cid>/quitar/<int:cargo>", methods=["POST"])
def cuenta_quitar(cid, cargo):
    c = base()
    g = c.execute("select * from cargos where id = ?", (cargo,)).fetchone()
    if g is None or c.execute("select anulada_en from cuentas where id = ?", (cid,)).fetchone()[0]:
        return pagina("<p>Ese cargo ya no está.</p>"), 409
    if g["producto_id"]:
        mover(c, g["producto_id"], g["cantidad"])
    c.execute("delete from cargos where id = ?", (cargo,))
    return redirect(f"/cuentas/{cid}")


@app.route("/cuentas/<int:cid>/anular", methods=["POST"])
def cuenta_anular(cid):
    c = base()
    if c.execute("select anulada_en from cuentas where id = ?", (cid,)).fetchone()[0]:
        return pagina("<p>La cuenta ya está anulada.</p>"), 409
    anular(c, cid)
    return redirect(f"/cuentas/{cid}")


if __name__ == "__main__":
    app.run()
'''

# Datos en la base probada, con sus propias funciones: una venta, una cuenta con repuesto y servicio y un pedido
SEMBRAR = '''
from datetime import date
from app import crear_app
from nucleo import cuentas, inventario, pedidos, ventas

with crear_app().test_request_context():
    ids = [inventario.crear_producto({"nombre": n, "tipo": "producto", "unidad": "u", "precio": 10, "costo": 5, "minimo": 1},
                                     1, 30, 1) for n in ("Tornillo", "Martillo")]
    ventas.vender(1, 1, [(ids[0], 2)], "efectivo")
    c = cuentas.abrir(1, 1, "Ana")
    cuentas.cargar_producto(c, 1, ids[1], 3)
    cuentas.cargar(c, 1, "Mano de obra", 20)
    pedidos.crear(1, 1, {"cliente": "Luis", "telefono": "", "a_domicilio": False, "direccion": "",
                         "para": date.today().isoformat(), "anticipo": 0, "medio": "efectivo", "nota": ""}, [(ids[0], 1)])
'''


@unittest.skipUnless(PY_FLASK, "sin un Python con Flask")
class Deshacer(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_deshacer_"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.pulsados = []
        pulsar = deshacer_web._Pase.pulsar

        def apuntando(pase, reg, boton, *args, **kwargs):
            fotos = pulsar(pase, reg, boton, *args, **kwargs)
            if fotos is not None:  # solo lo que de verdad se pulsó
                self.pulsados.append(boton[2])
            return fotos

        parche = mock.patch.object(deshacer_web._Pase, "pulsar", apuntando)
        parche.start()
        self.addCleanup(parche.stop)

    def errores(self, accesos) -> list[dict]:
        r = recorrido_web.recorrer(self.dir / "app.py", PY_FLASK, accesos)
        self.assertIsNotNone(r)
        return [e for e in r["errores"] if "pulsar «" in e["que"]]

    def test_las_cuatro_fallas(self):
        (self.dir / "app.py").write_text(TALLER, encoding="utf-8")
        errores = self.errores([])
        junto = "\n".join(f"{e['que']} :: {e.get('pista', e['traza'])}" for e in errores)
        self.assertRegex(junto, r"quitar_repuesto/\d+; app\.py:\d+, quitar_repuesto\) :: las existencias de «Filtro» suben de más")
        self.assertRegex(junto, r"(?s)quitar_servicio.*No item with that key")
        self.assertRegex(junto, r"con la cuenta ya anulada \(POST /ordenes/\d+/quitar_repuesto")
        self.assertRegex(junto, r"/estado; app\.py:\d+, estado\) :: queda cancelado pero su cuenta")
        self.assertEqual(len(errores), 4, junto)

    def test_botones_que_el_dueno_no_ve(self):
        (self.dir / "app.py").write_text(TALLER.replace("CON_ROLES = False", "CON_ROLES = True"), encoding="utf-8")
        errores = self.errores([("dueno", "dueno1234")])
        junto = "\n".join(f"{e['que']} :: {e.get('pista', e['traza'])}" for e in errores)
        self.assertRegex(junto, r"como gerente \(POST /ordenes/\d+/quitar_repuesto/\d+; app\.py:\d+, quitar_repuesto\) :: las existencias")
        self.assertRegex(junto, r"(?s)como gerente \(POST /ordenes/\d+/quitar_servicio.*No item with that key")
        self.assertRegex(junto, r"como gerente con la cuenta ya anulada \(POST /ordenes/\d+/quitar_repuesto")
        self.assertRegex(junto, r"/estado; app\.py:\d+, estado\) :: queda cancelado pero su cuenta")
        self.assertEqual(len(errores), 4, junto)

    def test_bien_hecho_no_dice_nada(self):
        (self.dir / "app.py").write_text(TALLER.replace("ARREGLADO = False", "ARREGLADO = True"), encoding="utf-8")
        paradas, probar = [], recorrido_web.probar_deshacer

        def vigilando(sesiones, raiz, parar, *resto):
            return probar(sesiones, raiz, lambda: (paradas.append(True), parar()), *resto)

        with mock.patch.object(recorrido_web, "probar_deshacer", vigilando):
            r = recorrido_web.recorrer(self.dir / "app.py", PY_FLASK, [])
        self.assertEqual([e for e in r["errores"] if "pulsar «" in e["que"]], [])
        for trozo in ("quitar_repuesto", "quitar_servicio", "/estado", "/anular"):
            self.assertTrue(any(trozo in a for a in self.pulsados), (trozo, self.pulsados))
        # la web se paró para devolver la base y volvió a arrancar para las pruebas que quedaban
        self.assertEqual(paradas, [True])
        self.assertNotIn("no volvió a arrancar", "\n".join(r["cuentas"]["sin_entrar"]))
        self.assertGreater(r["hostiles"]["peticiones"], 0)

    def test_la_base_probada_no_da_ningun_aviso(self):
        shutil.copytree(BASE, self.dir, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("tests", "__pycache__", "*.db", "clave_secreta.txt"))
        subprocess.run([PY_FLASK, "-c", SEMBRAR], cwd=self.dir, check=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        self.assertEqual(self.errores([("dueno", "dueno1234")]), [])
        self.assertTrue(self.pulsados)
        print("\n  pulsado en la base:", sorted(set(self.pulsados)))


ORDENES = """
create table sucursales(id integer primary key, nombre text, activo int default 1);
create table usuarios(id integer primary key, usuario text, rol text, sucursal_id int);
create table productos(id integer primary key, nombre text);
create table existencias(sucursal_id int, producto_id int, cantidad real, primary key (sucursal_id, producto_id));
create table cuentas(id integer primary key, origen text, origen_id int, anulada_en text);
create table cargos(id integer primary key, cuenta_id int, producto_id int, cantidad real, precio real, quitado int default 0);
create table ordenes(id integer primary key, estado text default 'abierta', cuenta_id int);
insert into sucursales(id, nombre) values (1, 'Principal');
insert into usuarios values (1, 'dueno', 'gerente', 1);
insert into productos values (1, 'Filtro');
insert into existencias values (1, 1, 5);
insert into cuentas values (1, 'orden', 1, null);
insert into ordenes values (1, 'abierta', 1);
insert into cargos values (1, 1, 1, 1, 10, 0);
create table orden_servicios(id integer primary key, orden_id int, concepto text, precio real);
insert into orden_servicios values (10, 1, 'Cambio de aceite', 5);
"""


def formulario(accion, texto, campos=""):
    return f'<form method="post" action="{accion}">{campos}<button type="submit">{texto}</button></form>'


class Mini(recorrido_web._Recorrido):
    """Una app de órdenes que hace de sesión del recorrido, sin servidor: cada prueba le rompe una cosa. La orden 1 ya estaba."""

    def __init__(self, bd: Path, falla: str = ""):
        super().__init__("http://x/", bd.parent / "sin_registro.log", [])
        self.bd, self.falla, self.enviado, self.abierta = bd, falla, [], None
        self.usuario, self.salida = "dueno", ""
        self.hechos = [("/ordenes/nueva", ("/ordenes/nueva",), [("trabajo", "Prueba")], "")]
        self.fichas = [("/ordenes/1", "/ordenes/nueva")]

    def pagina(self, c, oid):
        cuerpo = f"<h1>Orden {oid}</h1>"
        if c.execute("select estado from ordenes where id = ?", (oid,)).fetchone()[0] != "abierta":
            return cuerpo
        cuerpo += formulario(f"/ordenes/{oid}/repuesto", "Agregar", '<select name="producto_id"><option value="1">Filtro</option>'
                             '</select><input type="number" name="cantidad" min="1">')
        devolver = '<select name="devolver"><option value="si">Sí</option><option value="no">No</option></select>'
        cuerpo += formulario(f"/ordenes/{oid}/estado", "Guardar", '<select name="estado"><option value="abierta">Abierta</option>'
                             '<option value="cancelada">Cancelar</option></select>' + (devolver if self.falla == "devolver" else ""))
        for (g,) in c.execute("select id from cargos where cuenta_id = (select cuenta_id from ordenes where id = ?) and not quitado",
                              (oid,)).fetchall():
            cuerpo += formulario(f"/ordenes/{oid}/quitar/{g}", "Quitar")
        if self.falla == "servicio":  # mano de obra: sin producto, en su propia tabla; la página enseña también la de antes
            cuerpo += formulario(f"/ordenes/{oid}/servicio", "Agregar servicio",
                                 '<input name="concepto"><input type="number" name="precio">')
            for (s,) in c.execute("select id from orden_servicios where orden_id in (?, 1)", (oid,)).fetchall():
                cuerpo += formulario(f"/ordenes/{oid}/quitar_servicio/{s}", "Quitar")
        return cuerpo

    def pedir(self, ruta, datos=None, metodo="get", desde=None):
        c = sqlite3.connect(self.bd, timeout=0.2)
        try:
            with c:
                return self.atender(c, ruta.split("?")[0], dict(datos or []), metodo)
        finally:
            c.close()

    def atender(self, c, ruta, datos, metodo):
        partes = ruta.strip("/").split("/")
        oid = int(partes[1]) if len(partes) > 1 and partes[1].isdigit() else 0
        if metodo != "post":
            if self.falla == "sin_commit" and self.abierta is None:  # la web escribe y no hace commit: deja la base bloqueada
                self.abierta = sqlite3.connect(self.bd, check_same_thread=False)
                self.abierta.execute("insert into productos(nombre) values ('a medias')")
            return 200, self.base + ruta[1:], self.pagina(c, oid) if oid else ""
        self.enviado.append(ruta)
        signo = -1 if self.falla == "compra" else 1  # en una compra, lo que se añade entra y al anular sale
        mover = "update existencias set cantidad = cantidad + ? where producto_id = 1"
        if ruta == "/ordenes/nueva":
            if self.falla == "sin_alta":
                return 200, self.base + "ordenes", '<a href="/ordenes/1">Orden 1</a>'
            oid = c.execute("insert into ordenes default values").lastrowid
            cid = c.execute("insert into cuentas(origen, origen_id) values ('orden', ?)", (oid,)).lastrowid
            c.execute("update ordenes set cuenta_id = ? where id = ?", (cid, oid))
            return 200, f"{self.base}ordenes/{oid}", self.pagina(c, oid)
        estado, cuenta = c.execute("select estado, cuenta_id from ordenes where id = ?", (oid,)).fetchone()
        if estado != "abierta" and self.falla != "compra":
            return 409, self.base + ruta[1:], ""
        if partes[2] == "repuesto":
            q = float(datos["cantidad"])
            c.execute("insert into cargos(cuenta_id, producto_id, cantidad, precio) values (?, 1, ?, 10)", (cuenta, q))
            c.execute(mover, (-q * signo,))
        elif partes[2] == "servicio":
            c.execute("insert into orden_servicios(orden_id, concepto, precio) values (?, ?, ?)",
                      (oid, datos["concepto"], datos["precio"]))
        elif partes[2] == "quitar_servicio":
            return 500, self.base + ruta[1:], "Traceback"
        elif partes[2] == "quitar":
            g = c.execute("select cantidad from cargos where id = ? and not quitado", (partes[3],)).fetchone()
            if not g:
                return 409, self.base + ruta[1:], ""
            c.execute(mover, (g[0] * signo,))
            borrar = "update cargos set quitado = 1" if self.falla == "suave" else "delete from cargos"
            c.execute(borrar + " where id = ?", (partes[3],))
        elif datos["estado"] == "cancelada":
            c.execute("update ordenes set estado = 'cancelada' where id = ?", (oid,))
            if datos.get("devolver") != "no":  # «no devolver lo cobrado» no es dejar la cuenta por cobrar
                for (q,) in c.execute("select cantidad from cargos where cuenta_id = ?", (cuenta,)).fetchall():
                    c.execute(mover, (q * signo,))
                c.execute("update cuentas set anulada_en = 'hoy' where id = ?", (cuenta,))
        return 200, f"{self.base}ordenes/{oid}", self.pagina(c, oid)


class SinServidor(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_deshacer_"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.bd = self.dir / "datos.db"
        self.sql(ORDENES)
        (self.dir / "app.py").write_text("import sqlite3\n", encoding="utf-8")

    def sql(self, guion):
        c = sqlite3.connect(self.bd)
        c.executescript(guion)
        c.close()

    def uno(self, consulta):
        c = sqlite3.connect(self.bd)
        try:
            return c.execute(consulta).fetchone()[0]
        finally:
            c.close()

    def pulsar(self, falla=""):
        web = Mini(self.bd, falla)
        errores = deshacer_web.probar([web], self.dir)
        return web, "\n".join(f"{e['que']} :: {e.get('pista', e['traza'])}" for e in errores), errores

    def test_bien_hecho_y_solo_en_lo_recien_creado(self):
        web, junto, errores = self.pulsar()
        self.assertEqual(errores, [], junto)
        self.assertTrue(any("/quitar/" in r for r in web.enviado) and any(r.endswith("/estado") for r in web.enviado), web.enviado)
        self.assertFalse([r for r in web.enviado if r.startswith("/ordenes/1/")], web.enviado)
        self.assertEqual(self.uno("select count(*) from ordenes"), 1)  # la base, como estaba
        self.assertEqual(self.uno("select cantidad from existencias"), 5)

    def test_quita_el_servicio_que_acaba_de_crear_y_nunca_el_que_habia(self):
        web, junto, errores = self.pulsar("servicio")
        quitados = [r for r in web.enviado if "/quitar_servicio/" in r]
        self.assertTrue(quitados, web.enviado)
        self.assertFalse([r for r in quitados if r.endswith("/10") or r.startswith("/ordenes/1/")], web.enviado)
        self.assertTrue([e for e in errores if e["estado"] == 500 and "quitar_servicio" in e["que"]], junto)

    def test_si_el_alta_no_crea_nada_no_se_pulsa_en_lo_que_habia(self):
        web, junto, errores = self.pulsar("sin_alta")
        self.assertEqual(errores, [], junto)
        self.assertEqual([r for r in web.enviado if r != "/ordenes/nueva"], [])

    def test_cancelar_devuelve_otra_vez_lo_ya_quitado(self):
        _, junto, errores = self.pulsar("suave")
        self.assertEqual(len(errores), 1, junto)
        self.assertRegex(junto, r"después de quitar líneas \(POST /ordenes/\d+/estado.*suben de más")

    def test_anular_una_compra_dos_veces(self):
        _, junto, errores = self.pulsar("compra")
        self.assertEqual(len(errores), 1, junto)
        self.assertRegex(junto, r"volver a pulsar «Cancelar».*/estado.*vuelven a cambiar al repetirlo")

    def test_la_otra_respuesta_de_devolver(self):
        _, junto, errores = self.pulsar("devolver")
        self.assertEqual(len(errores), 1, junto)
        self.assertRegex(junto, r"eligiendo devolver=no.*queda cancelado pero su cuenta")

    def test_con_un_servidor_de_datos_no_pulsa_nada(self):
        (self.dir / "app.py").write_text('import psycopg2\n\n\n@app.route("/ordenes/<int:oid>/anular", methods=["POST"])\n'
                                         "def anular(oid):\n    pass\n", encoding="utf-8")
        web, avisos = Mini(self.bd), []
        self.assertEqual(deshacer_web.probar([web], self.dir, avisos=avisos), [])
        self.assertEqual(web.enviado, [])
        self.assertIn("app.py: usa psycopg2", "\n".join(avisos))

    def test_una_url_de_servidor_en_config_json_aunque_haya_sqlite(self):
        (self.dir / "app.py").write_text('import json, sqlite3\n\n\n@app.route("/ordenes/<int:oid>/anular", methods=["POST"])\n'
                                         "def anular(oid):\n    pass\n", encoding="utf-8")
        (self.dir / "config.json").write_text('{"base": "postgresql://ana:c@db.local/negocio"}\n', encoding="utf-8")
        web, avisos = Mini(self.bd), []
        self.assertEqual(deshacer_web.probar([web], self.dir, avisos=avisos), [])
        self.assertEqual(web.enviado, [])
        self.assertIn("config.json", "\n".join(avisos))

    def test_un_db_host_sobrante_en_el_env_no_impide_pulsar(self):
        (self.dir / ".env").write_text("DB_HOST=localhost\n", encoding="utf-8")
        web, junto, errores = self.pulsar()
        self.assertEqual(errores, [], junto)
        self.assertTrue(any("/quitar/" in r for r in web.enviado), web.enviado)

    def test_que_cuenta_como_servidor_de_datos(self):
        si = {
            "import pymysql\n": "", "from mysql.connector import connect\n": "", "import MySQLdb\n": "",
            "from pymongo import MongoClient\n": "", "import redis\n": "", "import pyodbc\n": "",
            "import os\nRUTA = os.environ['DB_HOST']\n": "DB_HOST=db.local\n", "URL = 'postgresql://u@h/base'\n": "",
            "import os\napp.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('BASE')\n": "",
            "from sqlalchemy import create_engine\nimport ajustes\nmotor = create_engine(ajustes.URL)\n": "",
            "import sqlite3\n": "DATABASE_URL=mysql://u@h/base\n",
        }
        no = ["import sqlite3\n", "app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///datos.db'\n",
              "from sqlalchemy import create_engine\nRUTA = 'x.db'\nmotor = create_engine(f'sqlite:///{RUTA}')\n",
              "from sqlalchemy import create_engine\nURL = 'sqlite:///x.db'\nmotor = create_engine(URL)\n",
              "import redis\n"]  # un redis.py propio
        for codigo, env in si.items():
            with self.subTest(codigo=codigo, env=env):
                (self.dir / "app.py").write_text(codigo, encoding="utf-8")
                (self.dir / ".env").write_text(env, encoding="utf-8")
                self.assertIsNotNone(detectar(self.dir, {}))
        (self.dir / ".env").unlink()
        (self.dir / "redis.py").write_text("", encoding="utf-8")
        for codigo in no:
            with self.subTest(codigo=codigo):
                (self.dir / "app.py").write_text(codigo, encoding="utf-8")
                self.assertIsNone(detectar(self.dir, {}))

    def test_sin_las_tablas_de_la_base_no_se_escribe_ni_se_pulsa(self):
        c = sqlite3.connect(":memory:")
        self.addCleanup(c.close)
        c.execute("create table notas(id integer primary key)")
        pase = deshacer_web._Pase([Mini(self.bd)], self.dir, time.time() + 5)
        self.assertFalse(pase.elegir_base([c]))
        self.assertFalse(pase.tocado)

    def test_nunca_en_bloque_ni_en_lo_que_ya_habia(self):
        reg = {"ficha": "/ordenes/8", "nuevas": {"ordenes": {8}, "cargos": {5}}, "lineas": {5}}
        pase = deshacer_web._Pase([Mini(self.bd)], self.dir, time.time() + 5)

        def propio(accion, texto="Anular", datos=()):
            return pase.propio(reg, (None, "/ordenes/8", accion, list(datos), texto, None))

        self.assertTrue(propio("/ordenes/8/anular"))
        self.assertTrue(propio("/ordenes/8/quitar/5", "Quitar"))
        for accion, texto, datos in (("/ordenes/7/anular", "Anular", ()), ("/ordenes/8/quitar/4", "Quitar", ()),
                                     ("/historial/borrar", "Borrar", ()), ("/ordenes/8/borrar", "Borrar todo", ()),
                                     ("/ordenes/8/quitar", "Quitar", [("cargo_id", "4")])):
            with self.subTest(accion=accion, datos=datos):
                self.assertFalse(propio(accion, texto, datos))

    def test_de_quien_es_la_cuenta(self):
        cargos = {1: {"id": 1, "cuenta_id": 5, "cantidad": 1, "precio": 8}}

        def viva(tabla, filas, origen, origen_id, cancelada=7):
            antes = {tabla: filas, "cargos": cargos,
                     "cuentas": {1: {"id": 5, "origen": origen, "origen_id": origen_id, "anulada_en": None}}}
            ahora = dict(antes, **{tabla: {**filas, cancelada: dict(filas[cancelada], estado="cancelado")}})
            return deshacer_web._cuenta_viva(antes, ahora, cancelada)

        suyo = {7: {"id": 7, "cuenta_id": 5, "estado": "abierto"}}
        dos = {**suyo, 8: {"id": 8, "cuenta_id": 5, "estado": "abierto"}}
        self.assertEqual(viva("pedidos", suyo, "pedido", 7), (5, 1))
        self.assertIsNone(viva("pedidos", suyo, "mesa", 3))  # la cuenta de la mesa
        self.assertIsNone(viva("pedidos", dos, "pedido", 7))  # otro pedido vivo en la misma cuenta
        self.assertIsNone(viva("pedimentos", {7: {"id": 7, "estado": "abierto"}}, "pedido", 7))  # solo se parecen

    def con_plazo_corto(self, *args, **kwargs):
        """probar() con un plazo de 1 s para copiar y devolver, y en un hilo: si se cuelga, la prueba falla en vez de colgarse."""
        copiar, fin = deshacer_web._copiar, []
        with mock.patch.object(deshacer_web, "_copiar", lambda a, b, segundos=1: copiar(a, b, 1)):
            hilo = threading.Thread(target=lambda: fin.append(deshacer_web.probar(*args, **kwargs)), daemon=True)
            hilo.start()
            hilo.join(30)
        self.assertTrue(fin, "probar() no volvió")

    def test_con_la_base_bloqueada_no_pulsa(self):
        otro = sqlite3.connect(self.bd)
        self.addCleanup(otro.close)
        otro.execute("begin exclusive")
        web, notas = Mini(self.bd), []
        self.con_plazo_corto([web], self.dir, sin_probar=notas)
        self.assertEqual(web.enviado, [])
        self.assertIn("no pude copiar datos.db", "\n".join(notas))

    def test_para_la_web_antes_de_devolver_la_base(self):
        web, notas = Mini(self.bd, "sin_commit"), []
        self.con_plazo_corto([web], self.dir, lambda: web.abierta.close(), notas)
        self.assertNotIn("no pude devolver", "\n".join(notas))
        self.assertEqual(self.uno("select cantidad from existencias"), 5)

    def test_si_no_puede_devolver_la_base_lo_dice_y_no_se_cuelga(self):
        web, notas = Mini(self.bd, "sin_commit"), []
        self.addCleanup(lambda: web.abierta.close())
        self.con_plazo_corto([web], self.dir, None, notas)
        self.assertIn("no pude devolver datos.db", "\n".join(notas))


if __name__ == "__main__":
    unittest.main()
