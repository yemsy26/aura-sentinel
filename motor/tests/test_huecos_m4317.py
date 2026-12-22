"""Lo que la panadería de la m4317 entregó mal y el motor no vio: local único, encargos sin cobrar, costo sin ganancia, receta repetida, cajero sin local."""
import ast
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agente.acabado import acabado

MODELOS = '''
class Local(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(80))
class Usuario(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    usuario = db.Column(db.String(80))
    rol = db.Column(db.String(20))
    local_id = db.Column(db.Integer, db.ForeignKey("local.id"))
class Producto(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    precio = db.Column(db.Float)
    costo = db.Column(db.Float)
    local_id = db.Column(db.Integer, db.ForeignKey("local.id"), nullable=False)
class Receta(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    producto_id = db.Column(db.Integer, nullable=False)
    ingrediente_id = db.Column(db.Integer, nullable=False)
    cantidad = db.Column(db.Float)
class Venta(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    total = db.Column(db.Float)
    local_id = db.Column(db.Integer, db.ForeignKey("local.id"), nullable=False)
class Pedido(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    total = db.Column(db.Float)
    estado = db.Column(db.String(20))
'''
APP = '''
from flask import Flask, request, render_template
from modelos import Local, Pedido, Producto, Receta, Usuario, Venta
def sembrar():
    db.session.add(Local(nombre="Central"))
    db.session.commit()
@app.route("/productos", methods=["POST"])
def crear_producto():
    db.session.add(Producto(precio=float(request.form["precio"]), costo=float(request.form["costo"]), local_id=current_user.local_id))
@app.route("/usuarios/nuevo", methods=["POST"])
def nuevo_usuario():
    usuario, rol = request.form.get("usuario"), request.form.get("rol")
    local_id = request.form.get("local_id", type=int)
    if not usuario or not rol:
        return "faltan datos", 400
    db.session.add(Usuario(usuario=usuario, rol=rol, local_id=local_id))
@app.route("/recetas", methods=["POST"])
def nueva_receta():
    linea = Receta(producto_id=request.form["producto_id"], ingrediente_id=request.form["ingrediente_id"], cantidad=float(request.form["cantidad"]))
    db.session.add(linea)
@app.route("/ventas", methods=["POST"])
def vender():
    lid = current_user.local_id
    if lid <= 0:
        return "elige local", 400
    db.session.add(Venta(total=float(request.form["total"]), local_id=lid))
@app.route("/pedidos", methods=["POST"])
def encargar():
    db.session.add(Pedido(total=float(request.form["total"]), estado="pendiente"))
@app.route("/caja")
def caja():
    ventas = Venta.query.order_by(Venta.id).all()
    return render_template("caja.html", esperado=sum(v.total for v in ventas))
@app.route("/reportes")
def reportes():
    return render_template("caja.html", total=db.session.query(db.func.sum(Venta.total)).scalar())
'''
PANTALLA = '''<form method="post" action="/productos"><input name="precio"><input name="costo" type="number"><select name="local_id"><option>1</option></select></form>
<p>{{ esperado }}</p>'''


class Huecos(unittest.TestCase):
    def mira(self, *cambios, pantalla=PANTALLA, mas="", modelos=MODELOS):
        app = APP
        for a, b in cambios:
            self.assertIn(a, app + modelos)
            app, modelos = app.replace(a, b), modelos.replace(a, b)
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d)
            (raiz / "modelos.py").write_text(modelos, "utf-8")
            (raiz / "app.py").write_text(app + mas, "utf-8")
            ast.parse(app + mas)
            (raiz / "templates").mkdir()
            (raiz / "templates" / "caja.html").write_text(pantalla, "utf-8")
            inf = SimpleNamespace(errores=[], avisos=[], hechos={})
            inf.aviso_arriba = inf.avisos.append
            acabado(raiz, raiz, inf)
        return inf.errores

    def dice(self, errores, texto):
        return [e for e in errores if texto in e]

    def test_los_ve_todos(self):
        e = self.mira()
        for texto in ("Solo existe un local", "El dinero de los encargos", "Se pide «costo»", "dos veces el mismo ingrediente", "crea usuarios sin local_id"):
            self.assertEqual(1, len(self.dice(e, texto)), texto)
        self.assertIn("vender() (app.py:", self.dice(e, "crea usuarios sin local_id")[0])

    def test_local_que_se_crea_en_pantalla_vale(self):
        mas = '\n@app.route("/locales", methods=["POST"])\ndef nuevo_local():\n    db.session.add(Local(nombre=request.form["nombre"]))\n'
        self.assertEqual([], self.dice(self.mira(mas=mas), "Solo existe un local"))

    def test_local_que_crea_una_ayuda_llamada_desde_la_pagina_vale(self):
        mas = '\ndef guardar(n):\n    db.session.add(Local(nombre=n))\n@app.route("/locales", methods=["POST"])\ndef nuevo_local():\n    guardar(request.form["nombre"])\n'
        self.assertEqual([], self.dice(self.mira(mas=mas), "Solo existe un local"))

    def test_sin_elegir_local_en_ninguna_pantalla_no_se_dice_nada(self):
        self.assertEqual([], self.dice(self.mira(pantalla="<p>hola</p>"), "Solo existe un local"))

    def test_encargos_que_si_llegan_a_la_caja(self):
        for mas in ('\ndef cobrado():\n    return sum(p.total for p in Pedido.query.all())\n',
                    '\n@app.route("/pedidos/entregar", methods=["POST"])\ndef entregar():\n    pedido = Pedido.query.get(1)\n    db.session.add(Venta(total=pedido.total, local_id=1))\n'):
            self.assertEqual([], self.dice(self.mira(mas=mas), "El dinero de los encargos"))
        self.assertEqual([], self.dice(self.mira(modelos=MODELOS + "class Pago(db.Model):\n    id = db.Column(db.Integer, primary_key=True)\n"), "El dinero de los encargos"))
        self.assertEqual([], self.dice(self.mira(modelos=MODELOS + "    proveedor_id = db.Column(db.Integer)\n"), "El dinero de los encargos"))  # es una compra

    def test_costo_que_se_usa(self):
        mas = "\ndef gana(p, n):\n    return (p.precio - p.costo) * n\n"
        self.assertEqual([], self.dice(self.mira(mas=mas), "Se pide «costo»"))
        self.assertEqual([], self.dice(self.mira(pantalla=PANTALLA + "<td>{{ p.precio - p.costo }}</td>"), "Se pide «costo»"))
        self.assertEqual([], self.dice(self.mira(pantalla=PANTALLA.replace('name="costo"', 'name="color"')), "Se pide «"))

    def test_receta_que_no_se_repite(self):
        texto = "dos veces el mismo ingrediente"
        mira = ("    db.session.add(linea)", "    if Receta.query.filter_by(producto_id=linea.producto_id, ingrediente_id=linea.ingrediente_id).first():\n        return 'ya está', 400\n    db.session.add(linea)")
        self.assertEqual([], self.dice(self.mira(mira), texto))
        unica = ("    cantidad = db.Column(db.Float)", "    cantidad = db.Column(db.Float)\n    __table_args__ = (db.UniqueConstraint('producto_id', 'ingrediente_id'),)")
        self.assertEqual([], self.dice(self.mira(unica), texto))
        rehace = ("    linea = Receta(", "    Receta.query.filter_by(producto_id=1).delete()\n    linea = Receta(")
        self.assertEqual([], self.dice(self.mira(rehace), texto))

    def test_usuario_con_local_obligatorio_o_mirado(self):
        texto = "crea usuarios sin local_id"
        self.assertEqual([], self.dice(self.mira(("if not usuario or not rol:", "if not usuario or not rol or (rol != 'admin' and not local_id):")), texto))
        self.assertEqual([], self.dice(self.mira(("    if lid <= 0:", "    if not lid or lid <= 0:")), texto))
        self.assertEqual([], self.dice(self.mira(("    if lid <= 0:", "    if lid is None:")), texto))


SQL = '''
from flask import Flask, request, render_template, session
db.executescript("""
CREATE TABLE usuarios (id INTEGER PRIMARY KEY, usuario TEXT, rol TEXT, local_id INTEGER);
CREATE TABLE recetas (id INTEGER PRIMARY KEY, producto_id INTEGER, ingrediente_id INTEGER, cantidad REAL);
CREATE TABLE ventas (id INTEGER PRIMARY KEY, total REAL);
CREATE TABLE pedidos (id INTEGER PRIMARY KEY, cliente TEXT, total REAL);
""")
@app.route("/recetas", methods=["POST"])
def linea():
    db.execute("INSERT INTO recetas (producto_id, ingrediente_id, cantidad) VALUES (?, ?, ?)", (request.form["p"], request.form["i"], request.form["c"]))
@app.route("/usuarios", methods=["POST"])
def alta():
    db.execute("INSERT INTO usuarios (usuario, rol, local_id) VALUES (?, ?, ?)", (request.form["u"], request.form["r"], request.form.get("local_id") or None))
@app.route("/pedidos", methods=["POST"])
def encargar():
    db.execute("INSERT INTO pedidos (cliente, total) VALUES (?, ?)", (request.form["c"], request.form["t"]))
@app.route("/vender", methods=["POST"])
def vender():
    if session["local_id"] < 1:
        return "elige", 400
    db.execute("INSERT INTO ventas (total) VALUES (?)", (request.form["t"],))
@app.route("/cierre")
def cierre():
    return render_template("caja.html", e=db.execute("SELECT SUM(total) FROM ventas").fetchone()[0])
'''


class HuecosSql(Huecos):
    """Lo mismo escrito con sqlite3."""

    def mira(self, *cambios, pantalla="<p>{{ e }}</p>", mas="", modelos=""):
        global APP
        guardada, APP = APP, SQL
        try:
            return super().mira(*cambios, pantalla=pantalla, mas=mas, modelos=modelos)
        finally:
            APP = guardada

    def test_los_ve_todos(self):
        e = self.mira()
        for texto in ("El dinero de los encargos", "dos veces el mismo ingrediente", "crea usuarios sin local_id"):
            self.assertEqual(1, len(self.dice(e, texto)), texto)

    def test_encargos_que_si_llegan_a_la_caja(self):
        for a, b in (("SELECT SUM(total) FROM ventas", "SELECT SUM(total) FROM (SELECT total FROM ventas UNION ALL SELECT total FROM pedidos)"),
                     ("cliente TEXT, total REAL", "cliente TEXT, total REAL, venta_id INTEGER")):
            self.assertEqual([], self.dice(self.mira((a, b)), "El dinero de los encargos"))

    def test_decir_como_paga_o_llamarlo_ingresos_no_lo_lleva_a_la_caja(self):
        for a, b in (("cliente TEXT, total REAL", "cliente TEXT, total REAL, tipo_pago TEXT"),
                     ("SELECT SUM(total) FROM ventas", "SELECT SUM(total) AS ingresos FROM ventas")):
            self.assertEqual(1, len(self.dice(self.mira((a, b)), "El dinero de los encargos")), b)

    def test_receta_que_no_se_repite(self):
        self.assertEqual([], self.dice(self.mira(("cantidad REAL)", "cantidad REAL, UNIQUE(producto_id, ingrediente_id))")), "dos veces el mismo"))

    def test_usuario_con_local_obligatorio_o_mirado(self):
        self.assertEqual([], self.dice(self.mira(('request.form.get("local_id") or None', 'request.form["local_id"]')), "crea usuarios"))
        self.assertEqual([], self.dice(self.mira(('if session["local_id"] < 1', 'if not session["local_id"] or session["local_id"] < 1')), "crea usuarios"))

    test_costo_que_se_usa = test_local_que_se_crea_en_pantalla_vale = test_local_que_crea_una_ayuda_llamada_desde_la_pagina_vale = None
    test_sin_elegir_local_en_ninguna_pantalla_no_se_dice_nada = None


if __name__ == "__main__":
    unittest.main()
