"""Lo que verificar no vio en m4333 y se ve leyendo el código: el fallo y lo parecido que está bien."""
import ast
import shutil
import tempfile
import unittest
from pathlib import Path

from agente.base_negocio import ORIGEN
from agente.consultas_rotas import consultas_rotas
from agente.pedidos_mal import pedidos_mal
from agente.plantillas_mal import plantillas_mal
from agente.proyecto import Informe

ESQUEMA = """
CREATE TABLE cargos (id INTEGER PRIMARY KEY, cuenta_id INTEGER, concepto TEXT, cantidad REAL, precio REAL, producto_id INTEGER);
CREATE TABLE gastos (id INTEGER PRIMARY KEY, cantidad REAL, precio REAL);
CREATE TABLE servicios (id INTEGER PRIMARY KEY, precio REAL);
CREATE TABLE cuentas (id INTEGER PRIMARY KEY, origen TEXT);
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def escribir(self, ruta: str, texto: str) -> None:
        p = self.dir / ruta
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(texto, encoding="utf-8")

    def leer(self):
        arboles = {p: ast.parse(p.read_text(encoding="utf-8")) for p in sorted(self.dir.rglob("*.py"))}
        sql = [p.read_text(encoding="utf-8") for p in sorted(self.dir.rglob("*.sql"))]
        pantallas = {p: p.read_text(encoding="utf-8") for p in sorted(self.dir.rglob("*.html"))}
        return arboles, sql, pantallas


class TestCuentas(Base):
    def mirar(self, codigo: str) -> Informe:
        self.escribir("propio/taller.py", "import sqlite3\nfrom nucleo import cuentas, inventario\n" + codigo)
        arboles, sql, _ = self.leer()
        inf = Informe()
        pedidos_mal(self.dir, arboles, sql, inf)
        return inf

    QUITAR = """
def quitar(cargo_id, cuenta_id):
    cargo = uno("SELECT * FROM cargos WHERE id = ?", (cargo_id,))
{devuelve}    cuentas.quitar(cargo_id, 1)
"""

    def test_quitar_y_ademas_sumar_existencias(self):
        inf = self.mirar(self.QUITAR.format(devuelve='    inventario.mover(1, cargo["producto_id"], cargo["cantidad"], "ajuste", 1)\n'))
        [error] = inf.errores
        self.assertIn("taller.py:6", error)
        self.assertIn("dos veces", error)

    def test_quitar_solo_esta_bien(self):
        self.assertEqual(self.mirar(self.QUITAR.format(devuelve="")).errores, [])

    def test_mover_en_la_otra_rama_esta_bien(self):
        codigo = """
def quitar(cargo_id, propio):
    cargo = uno("SELECT * FROM cargos WHERE id = ?", (cargo_id,))
    if propio:
        cuentas.quitar(cargo_id, 1)
    else:
        inventario.mover(1, cargo["producto_id"], cargo["cantidad"], "ajuste", 1)
"""
        self.assertEqual(self.mirar(codigo).errores, [])

    def test_anular_solo_si_hay_algo_pagado_y_en_efectivo(self):
        inf = self.mirar("""
def estado(cuenta_id, info):
    if info and info["saldo"] > 0:
        raise ValueError("cobra antes")
    ejecutar("UPDATE ordenes SET estado = 'cancelado'")
    if info and info["pagado"] > 0:
        cuentas.anular(cuenta_id, 1, devolver=True, medio="efectivo")
""")
        self.assertEqual(inf.errores, [])
        self.assertEqual(len(inf.avisos), 2)
        self.assertIn("info['pagado'] > 0", inf.avisos[0])
        self.assertIn("siempre en efectivo", inf.avisos[1])

    def test_anular_sin_medio_depende_de_la_base_del_proyecto(self):
        codigo = """
def cancelar(cuenta_id):
    ejecutar("UPDATE ordenes SET estado = 'cancelado'")
    cuentas.anular(cuenta_id, 1)
"""
        for defecto, avisos in (("None", 0), ('"efectivo"', 1)):
            self.escribir("nucleo/cuentas.py", f"def anular(cuenta_id, usuario_id, devolver=True, medio={defecto}):\n    pass\n")
            inf = self.mirar(codigo)
            self.assertEqual(len(inf.avisos), avisos, defecto)
        self.assertIn('name="medio"', inf.avisos[0])

    def test_anular_siempre_con_la_forma_de_pago_pedida_esta_bien(self):
        inf = self.mirar("""
def cancelar(cuenta_id, medio):
    ejecutar("UPDATE ordenes SET estado = 'cancelado'")
    cuentas.anular(cuenta_id, 1, devolver=True, medio=medio)
""")
        self.assertEqual(inf.avisos, [])


class TestConsultas(Base):
    def mirar(self, codigo: str) -> Informe:
        self.escribir("schema.sql", ESQUEMA)
        self.escribir("nucleo/cuentas.py", "import sqlite3\n\n\ndef cargos_de(cuenta_id):\n"
                                           '    return consultar("SELECT * FROM cargos WHERE cuenta_id = ? ORDER BY id", (cuenta_id,))\n')
        self.escribir("propio/taller.py", "from nucleo import cuentas\n" + codigo)
        arboles, sql, _ = self.leer()
        inf = Informe()
        consultas_rotas(self.dir, arboles, sql, inf)
        return inf

    def test_sumar_el_precio_sin_la_cantidad(self):
        [error] = self.mirar('TOTAL = """SELECT COALESCE(SUM(c.precio), 0) AS total FROM cargos c"""\n').errores
        self.assertIn("SUM(c.cantidad * c.precio)", error)
        self.assertIn("taller.py:2", error)

    def test_en_otra_tabla_solo_avisa(self):
        inf = self.mirar('TOTAL = "SELECT SUM(precio) AS total FROM gastos"\n')
        self.assertEqual(inf.errores, [])
        self.assertIn("«gastos»", inf.avisos[0])

    def test_sumas_que_estan_bien(self):
        inf = self.mirar('A = "SELECT SUM(cantidad * precio) AS total FROM cargos"\n'
                         'B = "SELECT SUM(precio) AS total FROM servicios"\n'
                         'C = "SELECT SUM(s.precio) AS total FROM servicios s JOIN cargos c ON c.id = s.id"\n')
        self.assertEqual((inf.errores, inf.avisos), ([], []))

    LEE = """
def quitar(cuenta_id):
    for cargo in cuentas.cargos_de(cuenta_id):
        if cargo["{}"]:
            pass
"""

    def test_clave_que_la_funcion_de_la_base_no_trae(self):
        [error] = self.mirar(self.LEE.format("origen")).errores
        self.assertIn('cargo["origen"]', error)
        self.assertIn("taller.py:5", error)
        # la tabla no la tiene: aconsejar pedirla en el SELECT no se puede cumplir
        self.assertIn("«cargos» no tiene «origen»; la tiene «cuentas»", error)
        self.assertNotIn("Pide la columna", error)

    def test_clave_que_esta_en_la_tabla_y_no_se_pidio(self):
        [error] = self.mirar("""
def ver(cargo_id):
    cargo = uno("SELECT concepto FROM cargos WHERE id = ?", (cargo_id,))
    return cargo["precio"]
""").errores
        self.assertIn('cargo["precio"]', error)
        self.assertIn("Pide la columna en el SELECT", error)
        self.assertNotIn("no tiene «", error)

    def test_clave_que_si_trae(self):
        self.assertEqual(self.mirar(self.LEE.format("concepto")).errores, [])


class TestPantallas(Base):
    def mirar(self) -> Informe:
        arboles, sql, pantallas = self.leer()
        inf = Informe()
        plantillas_mal(self.dir, self.dir / "otra", arboles, sql, pantallas, inf)
        return inf

    def maxlength(self, largo: int) -> Informe:
        self.escribir("nucleo/formulario.py", (ORIGEN / "nucleo" / "formulario.py").read_text(encoding="utf-8"))
        self.escribir("vistas/taller.py", """
@bp.route("/servicio", methods=["GET", "POST"])
def servicio():
    if request.method == "POST":
        guardar(formulario.texto(request.form.get("concepto"), "Concepto"))
    return render_template("servicio.html")
""")
        self.escribir("plantillas/servicio.html", f'<form method="post"><input name="concepto" required maxlength="{largo}"></form>\n')
        return self.mirar()

    def test_maxlength_mayor_que_el_limite(self):
        [aviso] = self.maxlength(200).avisos
        self.assertIn("«concepto» deja escribir 200 letras pero el servidor admite 120", aviso)

    def test_maxlength_dentro_del_limite(self):
        self.assertEqual(self.maxlength(120).avisos, [])

    def dueno(self, roles: str, otro: str = "") -> Informe:
        self.escribir("nucleo/acceso.py", """
def exige(*roles):
    def decorar(vista):
        def protegida(*args, **kwargs):
            if current_user.rol != "admin" and current_user.rol not in roles:
                abort(403)
            return vista(*args, **kwargs)
        return protegida
    return decorar
""")
        self.escribir("vistas/taller.py", """
bp = Blueprint("taller", __name__)


@bp.route("/orden/quitar", methods=["POST"])
@exige("gerente", "cajero")
def quitar():
    return redirect("/orden")


@bp.route("/orden")
@exige("gerente", "cajero", "operario")
def orden():
    return render_template("orden.html")
""")
        self.escribir("plantillas/orden.html", "{% if orden.estado != 'entregado' and " + roles + " %}\n"
                      '<form method="post" action="{{ url_for(\'taller.quitar\') }}"><button>Quitar</button></form>\n{% endif %}\n' + otro)
        return self.mirar()

    def test_el_dueno_no_ve_el_boton(self):
        inf = self.dueno("current_user.rol in ('gerente', 'cajero')")
        [aviso] = inf.avisos
        self.assertIn("orden.html:2 (solo «cajero» y «gerente»)", aviso)
        self.assertEqual(inf.errores, [])

    def test_con_el_dueno_en_la_lista(self):
        self.assertEqual(self.dueno("current_user.rol in ('admin', 'gerente', 'cajero')").avisos, [])

    def test_quitado_al_dueno_adrede(self):
        self.assertEqual(self.dueno("current_user.rol != 'admin'").avisos, [])

    def test_el_dueno_tiene_su_propio_formulario(self):
        suyo = ("{% if current_user.rol == 'admin' %}<form method=\"post\" action=\"{{ url_for('taller.quitar') }}\"></form>"
                "{% endif %}\n")
        self.assertEqual(self.dueno("current_user.rol == 'cajero'", suyo).avisos, [])


if __name__ == "__main__":
    unittest.main()
