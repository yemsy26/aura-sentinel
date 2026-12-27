"""Quien atiende tiene que elegir un cliente en su formulario y darlo de alta le da 403 (recepción del taller, m4332)."""
import ast
import tempfile
import unittest
from pathlib import Path

from agente.permisos_pantalla import permisos_pantalla
from agente.proyecto import Informe

GUARDA = '''from functools import wraps
from flask import abort
from flask_login import current_user


def exige(*roles):
    def decorar(vista):
        @wraps(vista)
        def protegida(*args, **kwargs):
            if current_user.rol != "admin" and current_user.rol not in roles:
                abort(403)
            return vista(*args, **kwargs)
        return protegida
    return decorar
'''
CLIENTES = '''from flask import Blueprint, render_template, request
from acceso import exige
bp = Blueprint("clientes", __name__, url_prefix="/clientes")


@bp.route("")
@exige("gerente", "cajero")
def lista():
    return render_template("clientes.html", clientes=todos("SELECT * FROM clientes"))


@bp.route("/nuevo", methods=["GET", "POST"])
@exige("gerente")
def nuevo():
    if request.method == "POST":
        ejecutar("INSERT INTO clientes (nombre) VALUES (?)", (request.form["nombre"],))
    return render_template("cliente_nuevo.html")


@bp.route("/<int:cliente_id>/vehiculo/nuevo", methods=["POST"])
@exige("gerente")
def vehiculo_nuevo(cliente_id):
    ejecutar("INSERT INTO vehiculos (cliente_id, placa) VALUES (?, ?)", (cliente_id, request.form["placa"]))
    return ""
'''
ORDENES = '''from flask import Blueprint, render_template, request
from acceso import exige
bp = Blueprint("ordenes", __name__, url_prefix="/ordenes")


@bp.route("/nueva", methods=["GET", "POST"])
@exige("gerente", "cajero")
def nueva():
    if request.method == "POST":
        ejecutar("INSERT INTO ordenes (cliente_id, vehiculo_id) VALUES (?, ?)", (request.form["cliente_id"], request.form["vehiculo_id"]))
    return render_template("orden_nueva.html")
'''
AYUDA = '<p>Si el cliente no tiene vehículo registrado, créalo primero desde la pantalla del cliente.</p>'
ORDEN = '''<form method="post">
<label>Cliente <select name="cliente_id" required><option value="">Elige</option></select></label>
<label>Vehículo <select name="vehiculo_id" required><option value="">Elige</option></select></label>
''' + AYUDA + '''
<button>Guardar</button></form>'''
USUARIOS = '<select name="rol">' + "".join(f'<option value="{r}">{r}</option>' for r in ("admin", "gerente", "cajero", "operario")) + "</select>"
SOLO_JEFE = '@exige("gerente")\ndef nuevo():'


class TestAltaDeCliente(unittest.TestCase):
    def informe(self, clientes=CLIENTES, ordenes=ORDENES, orden=ORDEN, **otros):
        archivos = {"acceso.py": GUARDA, "clientes.py": clientes, "ordenes.py": ordenes, "templates/orden_nueva.html": orden,
                    "templates/usuarios.html": USUARIOS, "templates/clientes.html": "<h1>Clientes</h1>",
                    "templates/cliente_nuevo.html": '<form method="post"><input name="nombre"></form>', **otros}
        with tempfile.TemporaryDirectory() as d:
            arboles, pantallas = {}, {}
            for nombre, texto in archivos.items():
                p = Path(d) / nombre
                if p.suffix == ".py":
                    arboles[p] = ast.parse(texto)
                else:
                    pantallas[p] = texto
            inf = Informe()
            permisos_pantalla(Path(d), arboles, pantallas, inf)
        return [e for e in inf.errores if "darlo de alta" in e], [a for a in inf.avisos if "darlo de alta" in a]

    def test_la_pantalla_manda_crearlo_y_la_ruta_lo_niega(self):
        errores, avisos = self.informe()
        self.assertEqual((len(errores), avisos), (1, []))
        for trozo in ("«cajero»", "/ordenes/nueva", "POST /clientes/nuevo", "clientes.py", "tampoco su vehiculo", "La propia pantalla"):
            self.assertIn(trozo, errores[0])

    def test_sin_que_la_pantalla_lo_mande_solo_avisa(self):
        errores, avisos = self.informe(orden=ORDEN.replace(AYUDA, ""))
        self.assertEqual((errores, len(avisos)), ([], 1))
        self.assertIn("di en el formulario quién lo registra", avisos[0])
        self.assertIn("solo si el encargo lo pide", avisos[0])

    def test_un_texto_que_nombra_al_jefe_o_no_manda_al_lector_solo_avisa(self):
        for texto in ("El cliente nuevo lo da de alta el encargado: debe registrarlo primero.", "Pide al gerente el cliente y créalo con él.",
                      "Para una orden, el cliente debe registrarse primero."):
            errores, avisos = self.informe(orden=ORDEN.replace(AYUDA, f"<p>{texto}</p>"))
            self.assertEqual((errores, len(avisos)), ([], 1), texto)

    def test_primero_registra_al_cliente_es_una_orden(self):
        errores, _ = self.informe(orden=ORDEN.replace(AYUDA, "<p>Si el cliente es nuevo, primero regístralo.</p>"))
        self.assertEqual(len(errores), 1)

    def test_con_la_direccion_escrita_en_el_formulario(self):
        errores, _ = self.informe(orden=ORDEN.replace('method="post"', 'method="post" action="{{ url_for(\'ordenes.nueva\') }}"'))
        self.assertEqual(len(errores), 1)

    def test_si_ese_rol_puede_registrarlo(self):
        self.assertEqual(self.informe(clientes=CLIENTES.replace(SOLO_JEFE, '@exige("gerente", "cajero")\ndef nuevo():')), ([], []))

    def test_si_lo_registra_otro_empleado(self):
        clientes = CLIENTES.replace(SOLO_JEFE, '@exige("cajero")\ndef nuevo():').replace('"gerente", "cajero")\ndef lista', '"cajero", "operario")\ndef lista')
        self.assertEqual(self.informe(clientes=clientes, ordenes=ORDENES.replace('"gerente", "cajero"', '"cajero", "operario"')), ([], []))

    def test_si_se_registra_en_el_mismo_formulario(self):
        ordenes = ORDENES.replace('        ejecutar("INSERT INTO ordenes', '        ejecutar("INSERT INTO clientes (nombre) VALUES (?)", (request.form.get("nombre"),))\n        ejecutar("INSERT INTO ordenes')
        self.assertEqual(self.informe(ordenes=ordenes), ([], []))

    def test_si_hay_un_registro_abierto(self):
        abierto = '\n\n@bp.route("/registro", methods=["POST"])\ndef registro():\n    ejecutar("INSERT INTO clientes (nombre) VALUES (?)", (request.form["nombre"],))\n    return ""\n'
        self.assertEqual(self.informe(clientes=CLIENTES + abierto), ([], []))

    def test_si_elegir_cliente_no_es_obligatorio(self):
        self.assertEqual(self.informe(orden=ORDEN.replace(" required", "")), ([], []))

    def test_si_ese_rol_no_lleva_clientes(self):
        clientes = CLIENTES.replace('"gerente", "cajero")\ndef lista', '"gerente")\ndef lista')
        self.assertEqual(self.informe(clientes=clientes), ([], []))

    def test_cobrar_a_quien_ya_debe_no_pide_altas(self):
        ordenes = ORDENES.replace('"/nueva"', '"/abonos"').replace("INSERT INTO ordenes ", "INSERT INTO abonos ")
        self.assertEqual(self.informe(ordenes=ordenes), ([], []))

    def test_con_un_alta_generica_no_se_juzga(self):
        self.assertEqual(self.informe(**{"datos.py": 'def alta(tabla):\n    ejecutar(f"INSERT INTO {tabla} (nombre) VALUES (?)")\n'}), ([], []))


if __name__ == "__main__":
    unittest.main()
