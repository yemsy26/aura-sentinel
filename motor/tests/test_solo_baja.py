"""Existencias que solo bajan (m4315): la harina se gasta al hornear y nadie puede sumar la que se compra."""
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

from agente.solo_baja import solo_baja

RAIZ = Path("C:/proyecto")
TABLA = '''
db.executescript("""CREATE TABLE ingredientes (id INTEGER PRIMARY KEY, nombre TEXT, stock REAL);
CREATE TABLE ventas (id INTEGER PRIMARY KEY, producto_id INTEGER);""")
'''
HORNEA = '''
def hornear(i, n):
    db.execute("UPDATE ingredientes SET stock = stock - ? WHERE id = ?", (n, i))
'''
AYUDA = '''
def ajustar(i, delta):
    db.execute("UPDATE ingredientes SET stock = stock + ? WHERE id = ?", (delta, i))
def hornear(i, n):
    ajustar(i, -(n * 2))
'''


class SoloBaja(unittest.TestCase):
    def mira(self, codigo, pantallas="<form></form>", tabla=TABLA):
        inf = SimpleNamespace(errores=[], avisos=[])
        solo_baja(RAIZ, {RAIZ / "app.py": ast.parse(tabla + codigo)}, [], {RAIZ / "t.html": pantallas} if isinstance(pantallas, str) else pantallas, inf)
        return inf.errores

    def test_se_gasta_y_nadie_lo_repone(self):
        e = self.mira(HORNEA)
        self.assertEqual(1, len(e))
        self.assertIn("«stock» de «ingredientes» (app.py:6)", e[0])

    def test_sumar_lo_que_llega_o_corregirlo_vale(self):
        self.assertEqual([], self.mira(HORNEA + 'def entra(i, n):\n    db.execute("UPDATE ingredientes SET stock = stock + ? WHERE id = ?", (n, i))\n'))
        self.assertEqual([], self.mira(HORNEA + 'def edita(i, n, s):\n    db.execute("UPDATE ingredientes SET nombre = ?, stock = ? WHERE id = ?", (n, s, i))\n'))

    def test_dos_modelos_con_la_misma_columna_no_se_tapan(self):
        """Panadería m4317: sumar el pan horneado no repone la harina."""
        modelos = """
class Ingrediente(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    stock = db.Column(db.Float)
class Producto(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    stock = db.Column(db.Float)
"""
        hornea = """
def hornear(i, p, n):
    ing = db.session.get(Ingrediente, i)
    ing.stock -= n
    pan = Producto.query.get(p)
    pan.stock += n
def vender(p, n):
    pan = Producto.query.get(p)
    pan.stock -= n
"""
        e = self.mira(hornea, tabla=modelos)
        self.assertEqual(1, len(e))
        self.assertIn("«stock» de «Ingrediente»", e[0])
        self.assertEqual([], self.mira(hornea + "def compra(i, n):\n    ing = Ingrediente.query.get(i)\n    ing.stock += n\n", tabla=modelos))
        self.assertEqual([], self.mira(hornea + "def ajusta(cosa, n):\n    cosa.stock += n\n", tabla=modelos))  # no se sabe de quién es

    def test_una_funcion_de_ajuste_llamada_solo_para_restar_no_repone(self):
        self.assertEqual(1, len(self.mira(AYUDA)))
        self.assertEqual([], self.mira(AYUDA + "def compra(i, n):\n    ajustar(i, n)\n"))
        self.assertEqual([], self.mira(HORNEA + "def compra(i, n):\n    hornear(i, -n)\n"))

    def test_columnas_al_vuelo(self):
        edita = '''
def cambiar(i, **kw):
    partes = [f"{k}=?" for k in kw]
    db.execute(f"UPDATE ingredientes SET {','.join(partes)} WHERE id=?", (*kw.values(), i))
'''
        self.assertEqual(1, len(self.mira(HORNEA + edita + "cambiar(1, nombre='x')\n")))
        self.assertEqual([], self.mira(HORNEA + edita + "cambiar(1, stock=3)\n"))
        self.assertEqual([], self.mira(HORNEA + edita + "cambiar(1, **datos)\n"))
        self.assertEqual([], self.mira(HORNEA + edita.replace("**kw", "kw")))

    def test_ante_la_duda_calla(self):
        self.assertEqual([], self.mira(HORNEA, pantallas=""))
        por_local = TABLA.replace("nombre TEXT, stock", "producto_id INTEGER, stock")
        self.assertEqual([], self.mira(HORNEA, tabla=por_local))
        self.assertEqual([], self.mira(HORNEA.replace("ingredientes", "lotes"), tabla=TABLA.replace("ingredientes", "lotes")))
        self.assertEqual([], self.mira(HORNEA + 'db.execute("CREATE TRIGGER t AFTER INSERT ON compras BEGIN SELECT 1; END")\n'))

    def test_con_un_orm(self):
        modelo = "class Insumo(db.Model):\n    stock = db.Column(db.Float)\ndef gasta(i, n):\n    i.stock -= n\n"
        self.assertIn("«stock» de «Insumo»", self.mira(modelo)[0])
        self.assertEqual([], self.mira(modelo + "def repone(i, n):\n    i.stock += n\n"))
        self.assertEqual([], self.mira(modelo + "def edita(i, f):\n    i.stock = float(f['stock'])\n"))
        self.assertEqual(1, len(self.mira(modelo.replace("i.stock -= n", "i.stock = max(0, i.stock - n)"))))

    def test_la_ruta_lo_admite_pero_ninguna_pantalla_lo_manda(self):
        """Panadería m4316: PUT /api/ingredientes/<id> acepta «stock» y el formulario solo pide nombre y unidad."""
        ruta = HORNEA + '''
@app.route("/api/ingredientes/<int:i>", methods=["PUT"])
def editar(i):
    data = request.get_json()
    fila = db.execute("SELECT * FROM ingredientes WHERE id = ?", (i,)).fetchone()
    nombre = data.get("nombre", fila["nombre"])
    stock = float(data.get("stock", fila["stock"]))
    db.execute("UPDATE ingredientes SET nombre = ?, stock = ? WHERE id = ?", (nombre, stock, i))
'''
        formulario = "<td data-stock=1>{{ i.stock }}</td><script>fetch(`/api/ingredientes/${id}`, {body: JSON.stringify({nombre: n%s})})</script>"
        e = self.mira(ruta, formulario % "")
        self.assertEqual(1, len(e))
        self.assertIn("editar() admite cambiarla, pero ninguna pantalla se la manda", e[0])
        for manda in (", stock: s", ", stock", ", 'stock': s"):
            self.assertEqual([], self.mira(ruta, formulario % manda), manda)
        self.assertEqual([], self.mira(ruta, formulario % "" + '<input name="stock">'))
        self.assertEqual([], self.mira(ruta, formulario % "" + '<input name="{{ columna }}">'))  # no se sabe qué manda
        # La manda otra pantalla que no llama a esa dirección: no repone nada
        otra = {RAIZ / "ingredientes.html": formulario % "", RAIZ / "productos.html": '<form action="/productos"><input name="stock"></form>'}
        self.assertEqual(1, len(self.mira(ruta, otra)))
        self.assertEqual([], self.mira(ruta, {**otra, RAIZ / "app.js": "const datos = {stock: s}"}))

    def test_si_el_valor_pasa_por_otra_funcion_tambien_se_sigue(self):
        ruta = HORNEA + '''
def guarda(i, cuanto):
    db.execute("UPDATE ingredientes SET stock = ? WHERE id = ?", (cuanto, i))
@app.route("/ajuste/<int:i>", methods=["POST"])
def ajuste(i):
    guarda(i, request.form["cantidad"])
'''
        self.assertEqual(1, len(self.mira(ruta, '<form action="/otra"></form>')))
        self.assertEqual([], self.mira(ruta, '<form action="/ajuste/3"><input name="cantidad"></form>'))
        self.assertEqual([], self.mira(ruta + "def recuento(i):\n    guarda(i, contar(i))\n", "<form></form>"))


if __name__ == "__main__":
    unittest.main()
