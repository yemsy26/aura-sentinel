"""Lo que la pantalla no deja hacer pero el servidor acepta: JSON con -5 y cosas de otro local (m4313)."""
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

from agente.servidor_directo import servidor_directo

TABLAS = ('C = """CREATE TABLE usuarios (id INTEGER PRIMARY KEY, nombre TEXT, panaderia_id INTEGER);\n'
          'CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT, stock INTEGER, panaderia_id INTEGER);"""\n')
SIN_LOCAL = TABLAS.replace("nombre TEXT, panaderia_id INTEGER);\nCREATE", "nombre TEXT);\nCREATE")


def mira(codigo: str, sql=(), comparar: bool = False):
    inf = SimpleNamespace(errores=[], avisos=[])
    raiz = Path("C:/x")
    servidor_directo(raiz, {raiz / "app.py": ast.parse(codigo)}, list(sql), inf)
    return [e for e in inf.errores if ("sin convertirlo antes" in e) == comparar]


def venta(antes: str = "", cantidad: str = 'item["cantidad"]', nombre: str = "crear_venta", guarda: str = 'db.execute("INSERT INTO ventas (n) VALUES (?)", (n,))') -> str:
    return (f'@app.route("/v", methods=["POST"])\ndef {nombre}():\n    data = request.get_json()\n    for item in data.get("items", []):\n'
            f'        n = {cantidad}\n        {antes or "pass"}\n        {guarda}\n    return "ok"\n')


def cambio(consulta: str = "SELECT * FROM productos WHERE id = ?", despues: str = "pass", puerta: str = "login_required", tablas: str = TABLAS, resto: str = "") -> str:
    return (f'{tablas}{resto}@app.route("/m", methods=["POST"])\n@{puerta}\ndef crear_merma():\n    pid = current_user.panaderia_id\n'
            f'    prod = db.execute("{consulta}", (1,)).fetchone()\n    {despues}\n    db.execute("INSERT INTO mermas (panaderia_id) VALUES (?)", (pid,))\n')


def ruta_y_logica(llamada: str, ruta: str = "pass", guarda: str = "pass") -> str:
    return (f"def api_venta():\n    data = request.get_json()\n    lineas = data.get('lineas', [])\n    {ruta}\n    return {llamada}\n"
            f"def registrar_venta(local, lineas):\n    for li in lineas:\n        {guarda}\n        total = precio * li['cantidad']\n"
            "        db.execute('UPDATE productos SET stock = stock - ? WHERE id = ?', (li['cantidad'], li['id']))\n")


class ElJsonSinComprobar(unittest.TestCase):
    def test_la_cantidad_que_nadie_mira(self):
        errores = mira(venta())
        self.assertEqual(len(errores), 1)
        self.assertIn("app.py:2 crear_venta() no mira «cantidad»", errores[0])

    def test_comparar_con_el_stock_no_basta(self):
        self.assertEqual(len(mira(venta('if prod["stock"] < n: abort(400)'))), 1)

    def test_convertir_a_numero_no_quita_los_negativos(self):
        self.assertEqual(len(mira(venta(cantidad='int(item["cantidad"])'))), 1)

    def test_que_otra_ruta_la_mire_no_protege_a_esta(self):
        otra = "def mermas():\n    cantidad = request.get_json()['cantidad']\n    if cantidad <= 0: abort(400)\n"
        self.assertEqual(len(mira(otra + venta())), 1)

    def test_calla_si_se_mira(self):
        for antes in ("if n <= 0: abort(400)", 'if item["cantidad"] < 1: abort(400)', "if not 0 < n < 1000: abort(400)", "n = max(0, n)"):
            with self.subTest(antes):
                self.assertEqual(mira(venta(antes)), [])

    def test_calla_si_la_mira_una_ayuda(self):
        ayuda = "def positivo(x):\n    x = int(x)\n    if x <= 0: raise ValueError\n    return x\n"
        self.assertEqual(mira(ayuda + venta(cantidad='positivo(item["cantidad"])')), [])

    def test_calla_si_se_valida_el_pedido_entero(self):
        ayuda = "def validar(d):\n    return all(i['cantidad'] > 0 for i in d['items'])\n"
        self.assertEqual(mira(ayuda + venta().replace("    for item", "    if not validar(data): abort(400)\n    for item")), [])

    def test_calla_en_los_ajustes_y_si_no_guarda(self):
        self.assertEqual(mira(venta(nombre="ajustar_stock")), [])
        self.assertEqual(mira(venta(guarda="total = n * 2")), [])

    def test_sigue_la_cantidad_hasta_la_funcion_que_guarda(self):
        # panadería de m4314: la ruta pasa las líneas y otro archivo suma, cobra y guarda sin mirarlas
        for llamada in ("registrar_venta(1, lineas)", "registrar_venta(local=1, lineas=lineas)", "logica.registrar_venta(1, data.get('lineas'))"):
            with self.subTest(llamada):
                errores = mira(ruta_y_logica(llamada))
                self.assertEqual(len(errores), 1)
                self.assertIn("registrar_venta() no mira «cantidad»", errores[0])

    def test_calla_si_lo_mira_la_ruta_o_quien_guarda(self):
        llamada = "registrar_venta(1, lineas)"
        self.assertEqual(mira(ruta_y_logica(llamada, ruta="for x in lineas:\n        if int(x['cantidad']) <= 0: abort(400)")), [])
        self.assertEqual(mira(ruta_y_logica(llamada, guarda="if li['cantidad'] <= 0: raise ValueError")), [])
        ayuda = "def revisar(lineas):\n    return all(float(x['cantidad']) > 0 for x in lineas)\n"
        self.assertEqual(mira(ayuda + ruta_y_logica(llamada, ruta="if not revisar(lineas): abort(400)")), [])
        # el precio pasa por crear() y lo mira positivo(), dos funciones más allá
        self.assertEqual(mira("def positivo(x):\n    if float(x) <= 0: raise ValueError\ndef crear(precio):\n    positivo(precio)\n    db.execute('INSERT INTO p (x) VALUES (?)')\n"
                              "def alta():\n    data = request.get_json()\n    precio = data['precio']\n    crear(precio)\n"), [])

    def test_calla_si_hay_dos_funciones_con_ese_nombre(self):
        self.assertEqual(mira(ruta_y_logica("registrar_venta(1, lineas)") + "class Otra:\n    def registrar_venta(self, a, b): pass\n"), [])

    def test_comparar_sin_convertir(self):
        for pide in ('data.get("cantidad", 0)', 'data["cantidad"]', 'request.json.get("cantidad")'):
            with self.subTest(pide):
                errores = mira(f"def alta():\n    data = request.get_json()\n    n = {pide}\n    if n <= 0: abort(400)\n", comparar=True)
                self.assertEqual(len(errores), 1)
                self.assertIn("app.py:4 alta() `n <= 0`", errores[0])

    def test_comparar_calla_si_se_convierte_o_se_captura(self):
        for antes, pide, compara in (("", 'int(data.get("cantidad", 0))', "if n <= 0: abort(400)"),
                                     ("", 'data.get("cantidad")', "if not isinstance(n, int) or isinstance(data.get('cantidad'), bool) or n <= 0: abort(400)"),
                                     ("", 'data.get("cantidad")', "n = float(n)\n    if n <= 0: abort(400)"),
                                     ("", 'data.get("cantidad")', "try:\n        if n <= 0: abort(400)\n    except (TypeError, ValueError): abort(400)"),
                                     ("", 'len(data.get("lineas"))', "if n <= 0: abort(400)"),
                                     ("", 'request.args.get("n", 1, type=int)', "if n <= 0: abort(400)")):
            with self.subTest(pide + compara):
                self.assertEqual(mira(f"def alta():\n    data = request.get_json()\n    n = {pide}\n    {compara}\n", comparar=True), [])

    def test_calla_si_lo_impide_la_base(self):
        self.assertEqual(mira(venta(), ["CREATE TABLE detalle (cantidad INTEGER CHECK (cantidad > 0))"]), [])


class LoDeOtroLocal(unittest.TestCase):
    def test_buscar_solo_por_id(self):
        errores = mira(cambio())
        self.assertEqual(len(errores), 1)
        self.assertIn("crear_merma() busca en «productos» solo por id", errores[0])
        self.assertIn("AND panaderia_id = ?", errores[0])

    def test_tambien_al_cambiar_la_fila(self):
        self.assertEqual(len(mira(cambio("UPDATE productos SET stock = stock - 1 WHERE id = ?"))), 1)

    def test_calla_si_la_consulta_o_el_codigo_miran_el_local(self):
        self.assertEqual(mira(cambio("SELECT * FROM productos WHERE id = ? AND panaderia_id = ?")), [])
        self.assertEqual(mira(cambio(despues='if prod["panaderia_id"] != pid: abort(403)')), [])
        self.assertEqual(mira(cambio(despues="es_suyo(prod)", resto="def es_suyo(p):\n    if p['panaderia_id'] != current_user.panaderia_id: abort(403)\n")), [])

    def test_calla_si_lo_mira_una_funcion_varias_llamadas_abajo(self):
        cadena = ("def de_mi_local(p):\n    if p['panaderia_id'] != current_user.panaderia_id: abort(403)\n    return p\n"
                  "def _orden(i):\n    return de_mi_local(buscar(i))\n"
                  "def _abierta(i):\n    return _orden(i)\n")
        self.assertEqual(mira(cambio(despues="_abierta(1)", resto=cadena)), [])
        self.assertEqual(len(mira(cambio(despues="_abierta(1)", resto=cadena.replace("de_mi_local(buscar(i))", "buscar(i)")))), 1)
        # un método `get` de casa que mira el local no hace que cualquier `.get(` cuente
        metodo = cadena + "def get(i):\n    return _abierta(i)\n"
        self.assertEqual(len(mira(cambio(despues='prod.get("stock")', resto=metodo))), 1)

    def test_calla_si_es_solo_del_dueno(self):
        self.assertEqual(mira(cambio(puerta='requiere_rol("dueno")')), [])
        self.assertEqual(len(mira(cambio(puerta='requiere_rol("dueno", "cajero")'))), 1)

    def test_calla_si_la_gente_no_es_de_un_local(self):
        self.assertEqual(mira(cambio(tablas=SIN_LOCAL)), [])


GENTE = ('C = """CREATE TABLE usuarios (id INTEGER PRIMARY KEY, usuario TEXT, rol TEXT, local_id INTEGER);\n'
         'CREATE TABLE mermas (id INTEGER PRIMARY KEY, n INTEGER, local_id INTEGER NOT NULL);"""\n'
         'CUENTAS = [("admin", "admin", None), ("juan", "cajero", 1)]\n')
AYUDA = 'def mi_local():\n    return session.get("local_id")\n'


def merma(valor: str = "mi_local()", antes: str = "pass", puerta: str = "login_required", gente: str = GENTE, guarda: str = "pass") -> str:
    return (f'{gente}{AYUDA}@app.route("/m", methods=["POST"])\n@{puerta}\ndef api_merma():\n    n = 1\n    local = {valor}\n    {antes}\n'
            f'    anotar(n, local)\ndef anotar(n, sitio):\n    {guarda}\n    db.execute("INSERT INTO mermas (n, local_id) VALUES (?, ?)", (n, sitio))\n')


def sin_local(codigo: str):
    return [e for e in mira(codigo) if "no es de ningún local" in e]


class LaCuentaSinLocal(unittest.TestCase):
    def test_el_dueno_no_puede_guardar(self):
        for valor in ("mi_local()", 'session["local_id"]', "current_user.local_id"):
            errores = sin_local(merma(valor))
            self.assertEqual(len(errores), 1, valor)
            self.assertIn("api_merma() → mermas.local_id", errores[0])

    def test_calla_si_se_mira_o_hay_un_local_de_respaldo(self):
        for antes in ("if not local: abort(400)", "if local is None: abort(400)", "local = local or 1"):
            self.assertEqual(sin_local(merma(antes=antes)), [], antes)
        self.assertEqual(sin_local(merma("mi_local() or 1")), [])
        self.assertEqual(sin_local(merma('session.get("local_id", 1)')), [])
        self.assertEqual(sin_local(merma(guarda="if sitio is None: raise ValueError()")), [])

    def test_calla_si_todas_las_cuentas_tienen_local_o_la_base_admite_el_vacio(self):
        self.assertEqual(sin_local(merma(gente=GENTE.replace('"admin", None', '"admin", 1'))), [])
        self.assertEqual(sin_local(merma(gente=GENTE.replace("rol TEXT, local_id INTEGER", "rol TEXT, local_id INTEGER NOT NULL"))), [])
        self.assertEqual(sin_local(merma(gente=GENTE.replace("local_id INTEGER NOT NULL);", "local_id INTEGER);"))), [])
        self.assertEqual(sin_local(merma(gente=GENTE.replace("local_id INTEGER NOT NULL);", "local_id INTEGER NOT NULL DEFAULT 1);"))), [])

    def test_calla_si_esa_cuenta_no_entra_ahi(self):
        self.assertEqual(sin_local(merma(puerta='rol("cajero")')), [])
        self.assertEqual(len(sin_local(merma(puerta='rol("admin", "cajero")'))), 1)


if __name__ == "__main__":
    unittest.main()
