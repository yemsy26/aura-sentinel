"""La cuenta sin local fijo que no encuentra dónde elegirlo (panadería m4316)."""
import ast
import types
import unittest
from pathlib import Path

from agente.cuenta_sin_local import cuenta_sin_local

APP = '''
@app.route("/ventas")
@login_required
def ver_ventas():
    return render_template("ventas.html", user=current_user())

@app.route("/api/ventas", methods=["POST"])
@login_required
def crear_venta():
    user = current_user()
    data = request.get_json()
    sucursal_id = user["sucursal_id"]
    if not sucursal_id:
        sucursal_id = data.get("sucursal_id")
    if not sucursal_id:
        return jsonify({"error": "Debe indicar la sucursal"}), 400
    db.execute("INSERT INTO ventas (sucursal_id) VALUES (?)", (sucursal_id,))
'''
SEMILLA = '''
usuarios = [("admin", "admin123", "dueno", None), ("cajero1", "caja123", "cajero", 1)]
for username, password, rol, sucursal_id in usuarios:
    cur.execute("INSERT INTO usuarios (username, password, rol, sucursal_id) VALUES (?, ?, ?, ?)", (username, password, rol, sucursal_id))
'''
MENU = '<nav><a href="/ventas">Ventas</a></nav>'
VENTAS = "<script>fetch('/api/ventas', {method: 'POST', body: JSON.stringify({items: carrito})})</script>"
USUARIOS = "<script>fetch('/api/usuarios', {method: 'POST', body: JSON.stringify({sucursal_id: s})})</script>"


def mira(app=APP, semilla=SEMILLA, menu=MENU, ventas=VENTAS, sql=(), otras=None):
    inf = types.SimpleNamespace(errores=[], avisos=[])
    raiz = Path("/p")
    arboles = {raiz / "app.py": ast.parse(app), raiz / "seed.py": ast.parse(semilla)}
    pantallas = {"base.html": menu, "ventas.html": ventas, "usuarios.html": USUARIOS, **(otras or {})}
    cuenta_sin_local(raiz, arboles, list(sql), {raiz / p: t for p, t in pantallas.items()}, inf)
    return inf.errores


class TestCuentaSinLocal(unittest.TestCase):
    def test_el_dueno_sin_sucursal_no_puede_guardar_nada(self):
        errores = mira()
        self.assertEqual(len(errores), 1)
        self.assertIn("«admin» no tiene sucursal_id", errores[0])
        self.assertIn("/api/ventas", errores[0])

    def test_varias_rutas_son_un_solo_error(self):
        otra = APP.split('@app.route("/api/ventas"')[1].replace("crear_venta", "crear_merma")
        errores = mira(APP + '\n@app.route("/api/mermas"' + otra, ventas=VENTAS + VENTAS.replace("ventas", "mermas"))
        self.assertEqual(len(errores), 1)
        self.assertIn("/api/ventas, /api/mermas las exigen", errores[0].replace("la exigen", "las exigen"))

    def test_si_la_pantalla_la_pregunta_esta_bien(self):
        self.assertEqual(mira(ventas=VENTAS.replace("items: carrito", "items: carrito, sucursal_id: local.value")), [])
        self.assertEqual(mira(ventas=VENTAS + '<select name="sucursal_id"></select>'), [])

    def test_el_formulario_que_se_manda_a_su_propia_pagina(self):
        # inventario/nuevo.html de la panadería del usuario: <form method="POST"> sin action, con su desplegable
        app = APP[APP.index('@app.route("/api'):].replace('"/api/ventas"', '"/venta/nueva"').replace("request.get_json()", "request.form").replace(
            '["POST"]', '["GET", "POST"]') + '    return render_template("ventas/nueva.html")\n'
        menu = "<nav><a href=\"{{ url_for('crear_venta') }}\">Nueva</a></nav>"
        elige = '<form method="POST"><select name="sucursal_id"></select></form>'
        self.assertEqual(mira(app, menu=menu, ventas="", otras={"ventas/nueva.html": elige}), [])
        self.assertEqual(mira(app, menu=menu, ventas="", otras={"mermas/nueva.html": "<form method='POST'></form>", "ventas/nueva.html": elige}), [])
        self.assertEqual(len(mira(app, menu=menu, ventas="", otras={"ventas/nueva.html": '<form method="POST"><input name="total"></form>'})), 1)

    def test_si_todas_las_cuentas_tienen_local_esta_bien(self):
        self.assertEqual(mira(semilla=SEMILLA.replace("None", "1")), [])

    def test_si_esa_cuenta_no_entra_esta_bien(self):
        api = '@app.route("/api/ventas", methods=["POST"])\n@login_required'
        self.assertEqual(mira(APP.replace(api, api.replace("@login_required", '@roles("cajero")'))), [])
        self.assertEqual(len(mira(APP.replace(api, api.replace("@login_required", '@roles("cajero", "dueno")')))), 1)
        self.assertEqual(mira(APP.replace('@app.route("/ventas")\n@login_required', '@app.route("/ventas")\n@roles("cajero")')), [])
        dentro = APP.replace("    data = request.get_json()", '    if user["rol"] == "dueno":\n        return jsonify({"error": "No"}), 403\n    data = request.get_json()')
        self.assertEqual(mira(dentro), [])

    def test_si_el_menu_no_se_la_ensena_esta_bien(self):
        self.assertEqual(mira(menu="{% if user.rol != 'dueno' %}" + MENU + "{% endif %}"), [])
        self.assertEqual(mira(menu="{% if user.rol in ('cajero',) %}" + MENU + "{% endif %}"), [])
        self.assertEqual(mira(menu="{% if user.sucursal_id %}" + MENU + "{% endif %}"), [])
        self.assertEqual(len(mira(menu="{% if user.rol in ('dueno', 'cajero') %}" + MENU + "{% endif %}")), 1)
        self.assertEqual(len(mira(menu="{% if user.rol == 'cajero' %}<a href='/x'>x</a>{% endif %}" + MENU)), 1)

    def test_otras_maneras_de_crear_la_cuenta(self):
        directa = 'cur.execute("INSERT INTO usuarios (username, clave, rol, sucursal_id) VALUES (?, ?, \'dueno\', ?)", ("admin", generar("x"), None))'
        self.assertEqual(len(mira(semilla=directa)), 1)
        self.assertEqual(mira(semilla=directa.replace("None", "2")), [])
        self.assertEqual(len(mira(semilla='cur.execute("INSERT INTO usuarios (username, clave, rol) VALUES (?, ?, ?)", ("admin", generar("x"), "dueno"))')), 1)
        self.assertEqual(len(mira(semilla='db.session.add(Usuario(username="admin", rol="dueno"))')), 1)
        self.assertEqual(mira(semilla='db.session.add(Usuario(username="admin", rol="dueno", sucursal_id=1))'), [])
        en_sql = "INSERT INTO usuarios (username, clave, rol, sucursal_id) VALUES ('ana', 'x', 'cajero', 1), ('admin', 'a,b', 'dueno', NULL);"
        self.assertEqual(len(mira(semilla="", sql=[en_sql])), 1)
        self.assertEqual(mira(semilla="", sql=[en_sql.replace("NULL", "2")]), [])

    def test_si_la_base_pone_el_local_o_se_pone_despues_esta_bien(self):
        callada = 'cur.execute("INSERT INTO usuarios (username, clave, rol) VALUES (?, ?, ?)", ("admin", generar("x"), "dueno"))'
        tabla = "CREATE TABLE IF NOT EXISTS usuarios (id INTEGER PRIMARY KEY, rol TEXT NOT NULL, sucursal_id INTEGER%s, alta TEXT NOT NULL);"
        self.assertEqual(mira(semilla=callada, sql=[tabla % " NOT NULL DEFAULT 1"]), [])
        self.assertEqual(len(mira(semilla=callada, sql=[tabla % ""])), 1)
        self.assertEqual(len(mira(semilla=callada, sql=[tabla % " DEFAULT NULL"])), 1)
        modelo = "class Usuario(db.Model):\n    rol = db.Column(db.String, nullable=False)\n    sucursal_id = db.Column(db.Integer%s)\n"
        crea = 'admin = Usuario(username="admin", rol="dueno")\n'
        self.assertEqual(mira(semilla=modelo % ", default=1" + crea), [])
        self.assertEqual(len(mira(semilla=modelo % ", nullable=True" + crea)), 1)
        self.assertEqual(mira(semilla=modelo % "" + crea + "admin.sucursal_id = centro.id\nsuma = lambda x: x\n"), [])

    def test_en_una_sola_linea_y_con_formulario(self):
        junta = APP.replace('    sucursal_id = user["sucursal_id"]\n    if not sucursal_id:\n        sucursal_id = data.get("sucursal_id")\n',
                            '    sucursal_id = session.get("sucursal_id") or request.form.get("sucursal_id")\n')
        self.assertNotEqual(junta, APP)
        self.assertEqual(len(mira(junta)), 1)

    def test_si_no_se_rechaza_no_hay_nada_que_decir(self):
        self.assertEqual(mira(APP.replace('return jsonify({"error": "Debe indicar la sucursal"}), 400', "sucursal_id = 1")), [])


    def test_la_cuenta_se_lee_de_la_base_y_la_pantalla_la_manda_escondida(self):
        app = APP.replace("user = current_user()", 'user = db.execute("SELECT * FROM usuarios WHERE id = ?", (session["user_id"],)).fetchone()')
        escondida = '<form action="/api/ventas" method="post"><input type="hidden" name="sucursal_id" value="{{ sucursal_id }}"></form>'
        app = app.replace('render_template("ventas.html", user=current_user())', 'render_template("ventas.html", sucursal_id=sucursal_id)').replace(
            "def ver_ventas():", 'def ver_ventas():\n    sucursal_id = session.get("sucursal_id")')
        self.assertEqual(len(mira(app, ventas=escondida)), 1)
        self.assertEqual(mira(app, ventas=escondida + '<select name="sucursal_id"></select>'), [])


if __name__ == "__main__":
    unittest.main()
