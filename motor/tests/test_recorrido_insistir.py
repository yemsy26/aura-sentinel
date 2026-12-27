"""m4332: el recorrido insiste con lo que no entró, dice qué alta quedó sin probar y ve un «None» y un menú repetido."""
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from agente import rechazos, recorrido_web
from agente.sin_pantalla import BASES, direcciones_propias

# Flask no está en el entorno del motor: las pruebas con una web de verdad usan un Python que lo tenga (si no hay, se saltan).
PY_FLASK = os.environ.get("AURA_PRUEBA_PY_FLASK") or (sys.executable if importlib.util.find_spec("flask") else None)

# La orden se rechaza mientras no haya un vehículo (se visita antes de darlo de alta) y solo falla cuando ya tiene un cargo.
TALLER = '''
import sqlite3
from flask import Flask, abort, redirect, request

app = Flask(__name__)


def base():
    c = sqlite3.connect("datos.db")
    c.row_factory = sqlite3.Row
    return c


base().executescript("""create table if not exists vehiculos(id integer primary key, placa text);
create table if not exists ordenes(id integer primary key, trabajo text);
create table if not exists cargos(id integer primary key, orden_id int, detalle text, monto text);""")


def pagina(cuerpo):
    return ('<!doctype html><html lang="es"><body><nav><a href="/">Taller</a><a href="/inicio">Taller</a>'
            '<a href="/ordenes">Órdenes</a><a href="/vehiculos">OTRA</a></nav>' + cuerpo + "</body></html>")


@app.route("/inicio")
def a_casa():
    return redirect("/")


@app.route("/")
def inicio():
    return pagina('<p>ENTREGADAS entregadas</p><a href="/ordenes/nueva">Nueva orden</a> <a href="/vehiculos/nuevo">Nuevo vehículo</a>')


@app.route("/vehiculos")
def vehiculos():
    return pagina("".join(f"<p>{f['placa']}</p>" for f in base().execute("select * from vehiculos")))


@app.route("/vehiculos/nuevo", methods=["GET", "POST"])
def vehiculo_nuevo():
    if request.method == "POST":
        with base() as c:
            c.execute("insert into vehiculos(placa) values (?)", (request.form.get("placa", ""),))
        return redirect("/vehiculos")
    return pagina('<form method="post"><input name="placa" required><button type="submit">Crear</button></form>')


@app.route("/ordenes")
def ordenes():
    return pagina("".join(f'<a href="/ordenes/{f["id"]}">Orden {f["id"]}</a>' for f in base().execute("select * from ordenes")))


@app.route("/ordenes/nueva", methods=["GET", "POST"])
def orden_nueva():
    aviso = ""
    if request.method == "POST":
        with base() as c:
            if c.execute("select 1 from vehiculos").fetchone():
                n = c.execute("insert into ordenes(trabajo) values (?)", (request.form.get("trabajo", ""),)).lastrowid
                c.commit()
                return redirect(f"/ordenes/{n}")
        aviso = '<p class="error">Primero registra un vehículo.</p>'
    return pagina(aviso + '<form method="post"><input name="trabajo" required><button type="submit">Crear</button></form>')


@app.route("/ordenes/<int:n>")
def orden(n):
    if not base().execute("select 1 from ordenes where id=?", (n,)).fetchone():
        abort(404)
    filas = "".join(f"<li>{x['detalle']}: {x['COLUMNA']}</li>" for x in base().execute("select * from cargos where orden_id=?", (n,)))
    return pagina(f'<ul>{filas}</ul><form method="post" action="/ordenes/{n}/cargos"><input name="detalle" required>'
                  '<input type="number" name="monto" required><button type="submit">Añadir</button></form>')


@app.route("/ordenes/<int:n>/cargos", methods=["POST"])
def cargo(n):
    with base() as c:
        c.execute("insert into cargos(orden_id, detalle, monto) values (?,?,?)",
                  (n, request.form.get("detalle", ""), request.form.get("monto", "")))
    return redirect(f"/ordenes/{n}")


if __name__ == "__main__":
    app.run(port=5050)
'''
MALO = TALLER.replace("COLUMNA", "subtotal").replace("ENTREGADAS", "None").replace("OTRA", "Órdenes")
BUENO = TALLER.replace("COLUMNA", "monto").replace("ENTREGADAS", "0").replace("OTRA", "Vehículos")

# Cuatro altas que nunca entran: dos hay que decirlas; un dato repetido o mal escrito no prueba nada contra la web.
ATASCADA = '''
from flask import Flask, request

app = Flask(__name__)
RECHAZOS = {"turnos": "No hay cupo para hoy.", "clientes": "Ya existe un cliente con ese nombre.",
            "proveedores": "El teléfono no es válido."}


def pagina(cuerpo):
    return '<!doctype html><html lang="es"><body>' + cuerpo + "</body></html>"


@app.route("/")
def inicio():
    return pagina("".join(f'<a href="/{n}/nuevo">{n}</a> ' for n in ["ordenes", *RECHAZOS]))


@app.route("/ordenes/nuevo", methods=["GET", "POST"])
def orden():
    return pagina('<form method="post"><select name="vehiculo_id" required><option value="">Elige</option></select>'
                  '<button type="submit">Crear</button></form>')


@app.route("/<que>/nuevo", methods=["GET", "POST"])
def alta(que):
    aviso = f'<p class="error">{RECHAZOS[que]}</p>' if request.method == "POST" else ""
    return pagina(aviso + '<form method="post"><input name="nombre" required><button type="submit">Crear</button></form>')


if __name__ == "__main__":
    app.run(port=5050)
'''


# Lo que insistir no debe tocar: combinar opciones que dan 404, repetir un envío que sale de la app y deshacer lo recién creado.
DELICADA = '''
from flask import Flask, abort, redirect, request

app = Flask(__name__)
PEDIDOS = [1]


def pagina(cuerpo):
    return ('<!doctype html><html lang="es"><body><nav><a href="/">Inicio</a><a href="/ordenes/nueva">Nueva orden</a>'
            '<a href="/sms">Mensajes</a><a href="/avisos">Avisos</a><a href="/pedidos">Pedidos</a>'
            '<a href="/pedidos/nuevo">Nuevo pedido</a></nav>' + cuerpo + "</body></html>")


def lista(nombre, *textos):
    return f'<select name="{nombre}">' + "".join(f'<option value="{i}">{t}</option>' for i, t in enumerate(textos, 1)) + "</select>"


@app.route("/")
def inicio():
    return pagina("<p>Panel</p>")


@app.route("/ordenes/nueva", methods=["GET", "POST"])
def orden_nueva():
    aviso = ""
    if request.method == "POST":
        if request.form.get("cliente_id") != request.form.get("vehiculo_id"):
            abort(404)  # el vehículo no es de ese cliente
        aviso = '<p class="error">El vehículo ya tiene una orden abierta.</p>'
    return pagina(aviso + '<form method="post">' + lista("cliente_id", "Ana", "Beto") + lista("vehiculo_id", "AAA111", "BBB222")
                  + "<button>Crear</button></form>")


@app.route("/sms", methods=["GET", "POST"])
@app.route("/avisos", methods=["GET", "POST"])
def mensajes():
    motivo = "El proveedor no confirmó el envío." if request.path == "/sms" else "No hay saldo en el proveedor."
    aviso = f'<p class="error">{motivo}</p>' if request.method == "POST" else ""
    return pagina(aviso + '<form method="post">' + lista("cliente_id", "Ana", "Beto") + "<button>Enviar</button></form>")


@app.route("/pedidos")
def pedidos():
    return pagina("".join(f'<a href="/pedidos/{n}">Pedido {n}</a>' for n in PEDIDOS))


@app.route("/pedidos/nuevo", methods=["GET", "POST"])
def pedido_nuevo():
    if request.method == "POST":
        PEDIDOS.append(len(PEDIDOS) + 1)
        return redirect(f"/pedidos/{PEDIDOS[-1]}")
    return pagina('<form method="post"><input name="nombre" required><button>Crear</button></form>')


@app.route("/pedidos/<int:n>")
def pedido(n):
    return pagina("".join(f'<form method="post" action="/pedidos/{n}/{que}"><input type="number" name="cantidad">'
                          f"<button>{que}</button></form>" for que in ("void", "cancel", "avanzar", "cargos")))


@app.route("/pedidos/<int:n>/<que>", methods=["POST"])
def accion(n, que):
    return redirect(f"/pedidos/{n}")


if __name__ == "__main__":
    app.run(port=5050)
'''


@unittest.skipUnless(PY_FLASK, "sin un Python con Flask")
class ConLaWeb(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="test_insistir_"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def recorrer(self, app):
        (self.dir / "app.py").write_text(app, encoding="utf-8")
        return recorrido_web.recorrer(self.dir / "app.py", PY_FLASK, [])

    def avisos(self, r):
        return [b["aviso"] for b in r["bloques_tirados"] if "aviso" in b]

    def test_crea_lo_que_antes_se_rechazo_y_le_anade_un_cargo(self):
        r = self.recorrer(MALO)
        # el envío del cargo (vuelve a la ficha) y abrirla después: el mismo fallo, visto de las dos maneras
        self.assertEqual({e["estado"] for e in r["errores"]}, {500}, r["errores"])
        self.assertTrue(all("IndexError" in e["traza"] and "/ordenes/1" in e["que"] for e in r["errores"]), r["errores"])
        avisos = self.avisos(r)
        self.assertTrue(any("«None»" in a and "None entregadas" in a for a in avisos), avisos)
        self.assertTrue(any("dos entradas «Órdenes»" in a and "/vehiculos" in a for a in avisos), avisos)
        self.assertEqual(r["cuentas"]["sin_entrar"], [])

    def test_la_misma_web_bien_hecha_no_tiene_nada(self):
        r = self.recorrer(BUENO)
        self.assertEqual(r["errores"], [])
        self.assertEqual(r["cuentas"]["sin_entrar"], [])
        self.assertFalse([a for a in self.avisos(r) if "None" in a or "menú" in a], self.avisos(r))
        self.assertTrue(any("POST /ordenes/1/cargos" in e for e in r["enviados"]), r["enviados"])

    def test_insistir_no_culpa_ni_repite_lo_que_no_debe(self):
        r = self.recorrer(DELICADA)
        enviados = [" ".join(e.split()[:2]) for e in r["enviados"]]
        # otra combinación de las listas que da 404 no es un fallo de la web
        self.assertTrue(any("-> 404" in e for e in r["enviados"]), r["enviados"])
        self.assertEqual(r["errores"], [])
        # un SMS o un aviso rechazado no se vuelve a mandar
        self.assertEqual([enviados.count("POST /sms"), enviados.count("POST /avisos")], [1, 1], enviados)
        # a lo recién creado se le añade un cargo; ni se anula ni se repite en él otra acción ya enviada
        self.assertIn("POST /pedidos/2/cargos", enviados)
        self.assertFalse([e for e in enviados if e in ("POST /pedidos/2/void", "POST /pedidos/2/cancel", "POST /pedidos/2/avanzar")])

    def test_dice_que_alta_quedo_sin_probar_y_por_que(self):
        sin = self.recorrer(ATASCADA)["cuentas"]["sin_entrar"]
        self.assertEqual(sorted(sin), [
            ("enviar el formulario de /ordenes/nuevo (POST /ordenes/nuevo): su lista obligatoria «vehiculo_id» no tiene nada "
             "que elegir"),
            "enviar el formulario de /turnos/nuevo (POST /turnos/nuevo): al enviarlo la web contestó «No hay cupo para hoy.»"])


class NoneALaVista(unittest.TestCase):
    def pantalla(self, cuerpo, idioma="es"):
        return recorrido_web._none_a_la_vista(f'<!doctype html><html lang="{idioma}"><body>{cuerpo}</body></html>')

    def test_donde_va_un_dato(self):
        for cuerpo in ("<p>None entregadas</p>", "<td>None</td>", "<td>Total: $None</td>", "<p>Cliente: None.</p>",
                       "<a href='/c/1'>Teléfono: None</a>", '<input name="t" value="None">', "<textarea> None </textarea>"):
            self.assertTrue(self.pantalla(cuerpo), cuerpo)

    def test_lo_que_no_es_un_dato_vacio(self):
        for cuerpo in ("<pre>x = None</pre><code>None</code>", "<select><option value=''>None</option></select>",
                       "<label>None</label>", "<p>En Python la palabra None significa que no hay valor</p>",
                       '<input type="hidden" name="t" value="None">', '<input type="radio" name="t" value="None">',
                       "<script>var x = 'None'</script>", "<p>Nonez</p>",
                       "<!-- None -->"):
            self.assertEqual(self.pantalla(cuerpo), "", cuerpo)

    def test_en_una_pantalla_en_ingles_es_una_palabra(self):
        self.assertEqual(self.pantalla("<td>None</td>", "en"), "")
        self.assertEqual(recorrido_web._none_a_la_vista("<html><body><p>Allergies: None</p></body></html>"), "")
        self.assertEqual(recorrido_web._none_a_la_vista('{"telefono": "None"}'), "")
        # sin lang no la hace española un nombre propio con tilde
        self.assertEqual(recorrido_web._none_a_la_vista("<html><body><h1>Café El Paso</h1><td>Allergens: None</td></body></html>"), "")


class MenuRepetido(unittest.TestCase):
    def entradas(self, menu):
        return recorrido_web._entradas_de_menu_repetidas(f"<html><body>{menu}</body></html>")

    def test_el_mismo_nombre_dos_veces(self):
        self.assertEqual(self.entradas('<nav><ul><li><a href="/informes">Informes</a></li><li><a class="x" href="/informes-taller">'
                                       '<i></i> Informes</a></li></ul></nav>'),
                         [["Informes", "/informes", "/informes-taller"]])

    def test_menus_que_no_confunden(self):
        dos = '<a href="/a">Lista de precios</a><a href="/b">Lista de precios</a>'
        for menu in (f"<nav><h6>Clientes</h6>{dos}</nav>", f'<nav><div class="dropdown-menu">{dos}</div></nav>',
                     f'<nav class="breadcrumb">{dos}</nav>',
                     '<nav><ul><li><a href="/a">Precios</a></li></ul><ul><li><a href="/b">Precios</a></li></ul></nav>',
                     '<nav><a href="/a">Precios</a></nav><nav><a href="/b">Precios</a></nav>',
                     '<nav><a href="/a/n">Nuevo</a><a href="/b/n">Nuevo</a></nav>', '<div><a href="/a">Ver caja</a><a href="/b">Ver caja</a></div>',
                     '<nav><a href="#">Informes</a><a href="#">Informes</a></nav>'):
            self.assertEqual(self.entradas(menu), [], menu)

    def test_la_misma_direccion_escrita_de_dos_maneras_no_cuenta(self):
        r = recorrido_web._Recorrido("http://127.0.0.1:1/", Path("no.log"), [])
        r._a_la_vista("/", "http://127.0.0.1:1/", '<nav><a href="/caja">Caja</a><a href="/caja/?desde=menu">Caja</a></nav>')
        self.assertEqual(r.menus_repetidos, {})

    def test_la_marca_que_lleva_al_inicio_no_es_una_entrada(self):
        for marca in ('<a href="/">Ventas</a>', '<a class="navbar-brand" href="/panel">Ventas</a>'):
            self.assertEqual(self.entradas(f'<nav>{marca}<a href="/ventas">Ventas</a></nav>'), [], marca)

    def test_dos_direcciones_con_la_misma_pantalla_no_se_avisan(self):
        menu = '<nav><a href="/panel">Resumen</a><a href="/resumen">Resumen</a></nav>'
        for iguales, avisadas in ((True, []), (False, ["Resumen"])):
            r = recorrido_web._Recorrido("http://127.0.0.1:1/", Path("no.log"), [])
            r.pedir = lambda d, iguales=iguales: (200, "http://127.0.0.1:1" + d, "<p>Resumen</p>" if iguales else f"<p>{d}</p>")
            r._a_la_vista("/", "http://127.0.0.1:1/", menu)
            self.assertEqual(list(r.menus_repetidos), avisadas)


class OtrasElecciones(unittest.TestCase):
    def lista(self, nombre, *textos):
        return {"tipo": "select", "name": nombre,
                "opciones": [{"texto": t, "valor": str(i), "desactivada": False} for i, t in enumerate(textos, 1)]}

    def test_primero_la_pareja_que_se_nombra(self):
        form = {"campos": [self.lista("cliente", "Ana Pérez", "Beto Díaz"), self.lista("vehiculo", "AAA (Beto Díaz)", "BBB (Ana Pérez)")]}
        otras = recorrido_web._otras_elecciones(form, [("cliente", "1"), ("vehiculo", "1")])
        self.assertEqual(otras[0], [("cliente", "1"), ("vehiculo", "2")])
        self.assertLessEqual(len(otras), recorrido_web.MAX_ELECCIONES)

    def test_no_se_prueban_otras_sobre_lo_que_ya_existe(self):
        personas = self.lista("persona", "Ana", "Beto")
        for campo in (self.lista("usuario_id", "admin", "maria"), self.lista("estado", "Activo", "Pausado"),
                      {"tipo": "password", "name": "nueva"}):
            form = {"campos": [personas, campo]}
            self.assertEqual(recorrido_web._otras_elecciones(form, [("persona", "1")]), [], campo)

    def test_nunca_una_opcion_que_apague(self):
        form = {"campos": [self.lista("tipo", "Normal", "Urgente", "Anulada")]}
        self.assertEqual(recorrido_web._otras_elecciones(form, [("tipo", "1")]), [[("tipo", "2")]])

    def test_sin_listas_no_hay_otras(self):
        self.assertEqual(recorrido_web._otras_elecciones({"campos": [{"tipo": "text", "name": "n"}]}, [("n", "a")]), [])


class Rechazado(unittest.TestCase):
    FORMA = '<form method="post"><input name="n"></form>'

    def con(self, despues, estado=200, al_volver=""):
        class R:
            salida = ""

            def pedir(self, ruta):
                return 200, "", al_volver

        return rechazos.rechazado(R(), self.FORMA, estado, despues, "/x")

    def test_lo_que_contesto(self):
        self.assertEqual(self.con('<p class="error">No hay cupo.</p>'), "No hay cupo.")
        self.assertEqual(self.con('<div class="alert alert-danger">Sin sala libre.</div>', 409), "Sin sala libre.")
        self.assertEqual(self.con("Bad Request", 400), "respondió 400")

    def test_cuando_no_es_un_rechazo(self):
        fijo = '<p class="error">Errores de hoy: 0</p>'
        self.assertIsNone(self.con(fijo, al_volver=fijo))
        self.assertIsNone(self.con('<p class="alert alert-success">Guardado.</p><p class="error">Ojo: quedan pocos.</p>'))
        self.assertIsNone(self.con('<p class="aviso">Bienvenido.</p>'))
        self.assertIsNone(self.con('<p class="error">No.</p>', 500))
        # un resultado pintado en rojo no es la web rechazando
        for clase in ("text-danger", "badge text-bg-danger"):
            self.assertIsNone(self.con(f'<p class="{clase}">Cuota mensual: $1.4</p>'), clase)


class DireccionesPropias(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="test_propias_"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_una_app_sin_base_es_toda_suya(self):
        (self.dir / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\n\n\n@app.route('/x', methods=['POST'])\n"
                                         "def x():\n    return ''\n", encoding="utf-8")
        self.assertIsNone(direcciones_propias(self.dir))

    def test_solo_lo_que_la_app_anadio_a_la_base(self):
        app = self.dir / "app"
        shutil.copytree(BASES / "negocio", app, ignore=shutil.ignore_patterns("__pycache__", "tests"))
        self.assertEqual(direcciones_propias(app), [])
        (app / "propio" / "talleres.py").write_text(
            'from flask import Blueprint\nbp = Blueprint("talleres", __name__, url_prefix="/talleres")\n\n\n'
            '@bp.route("/nuevo", methods=["GET", "POST"])\ndef nuevo():\n    return ""\n', encoding="utf-8")
        suyas = direcciones_propias(app)
        self.assertTrue(any(p.search("/talleres/nuevo") for p in suyas), suyas)
        self.assertFalse(any(p.search("/ventas/nueva") for p in suyas), suyas)


class SinServidorDeVerdad(recorrido_web._Recorrido):
    """Contesta sin red: la entrada tiene usuario y clave, y el envío solo entra si «carga» es un número."""
    ENTRAR = ('<form method="post" action="/entrar"><input name="usuario"><input type="password" name="clave">'
              '<button type="submit">Entrar</button></form>')
    ENVIO = '<form method="post" action="/envios/nuevo"><input name="destino"><input name="carga"></form>'

    def __init__(self, log: Path):
        super().__init__("http://127.0.0.1:1/", log, [])
        self.cola, self.vistas, self.enviados_a = [], set(), []

    def pedir(self, ruta, datos=None, metodo="get", desde=None):
        self.salida = ""
        if metodo != "post":
            return 200, self.base + ruta.lstrip("/"), self.ENTRAR if ruta == "/entrar" else self.ENVIO
        self.enviados_a.append((ruta, dict(datos)))
        if ruta == "/envios/nuevo" and not dict(datos)["carga"].isdigit():
            return 400, self.base + "envios/nuevo", '<p class="error">Carga: escribe un número.</p>' + self.ENVIO
        return 200, self.base + "envios", "<p>Guardado</p>"


class CampoQuePideUnNumero(unittest.TestCase):
    HOY = "2026-12-25"

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="test_numero_"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def valor(self, nombre, **mas):
        return recorrido_web.valor_de_campo({"tipo": "text", "name": nombre, **mas}, self.HOY)

    def test_con_teclado_numerico_va_un_numero(self):
        for nombre, sale in (("anio", "2026"), ("kilometraje", "1"), ("telefono", "600000000"), ("cedula", "12345678")):
            self.assertEqual(self.valor(nombre, inputmode="numeric"), sale, nombre)
        self.assertEqual(self.valor("kilometraje", inputmode="decimal"), "1")
        self.assertEqual(self.valor("kilometraje"), "Prueba")  # sin pedirlo, como antes
        self.assertEqual(self.valor("anio", inputmode="numeric", value="1999"), "1999")  # al editar, lo que ya tiene

    def test_si_la_web_pide_un_numero_se_reintenta_con_uno(self):
        web = SinServidorDeVerdad(self.dir / "web.log")
        pagina = web._leer(web.ENVIO)
        form = pagina.formularios[0]
        datos = recorrido_web._rellenar(form, self.HOY)
        self.assertEqual(dict(datos)["carga"], "Prueba")
        self.assertTrue(web._enviar("/envios/nuevo", "/envios/nuevo", pagina, form, "/envios/nuevo", ("envio",), datos))
        self.assertEqual([d for _, d in web.enviados_a], [{"destino": "Prueba", "carga": "Prueba"},
                                                          {"destino": "Prueba", "carga": "1"}])

    def test_tras_reiniciar_la_web_vuelve_a_entrar(self):
        web = SinServidorDeVerdad(self.dir / "web.log")
        web.usuario, web.clave, web.entrar_ruta = "ana", "Clave1234!", "/entrar"
        recorrido_web._volver_a_entrar(web)
        self.assertEqual(web.enviados_a, [("/entrar", {"usuario": "ana", "clave": "Clave1234!"})])


if __name__ == "__main__":
    unittest.main()
