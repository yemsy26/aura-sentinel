"""Una fila de sqlite3 no se puede cambiar: /encargos daba 500 para siempre con el primer encargo guardado (panadería, m4316)."""
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

from agente.fila_fija import fila_fija

RAIZ = Path("C:/proyecto")
BASE = '''
import sqlite3
def get_db():
    conn = sqlite3.connect("a.db")
    conn.row_factory = sqlite3.Row
    return conn
'''
LISTA = BASE + '''
def index():
    db = get_db()
    if suc:
        encargos = db.execute("SELECT * FROM encargos WHERE s = ?", (suc,)).fetchall()
    else:
        encargos = db.execute("SELECT * FROM encargos").fetchall()
    for enc in encargos:
        detalles = db.execute("SELECT * FROM d WHERE e = ?", (enc["id"],)).fetchall()
        enc["detalles"] = [dict(d) for d in detalles]
    return render_template("encargos.html", encargos=encargos)
'''


def errores(codigo: str) -> list[str]:
    inf = SimpleNamespace(errores=[], avisos=[])
    fila_fija(RAIZ, {RAIZ / "app.py": ast.parse(codigo)}, inf)
    return inf.errores


class FilaFija(unittest.TestCase):
    def test_cambia_la_fila_en_el_bucle(self):
        e = errores(LISTA)
        self.assertEqual(len(e), 1)
        self.assertIn("app.py:16 index()", e[0])
        self.assertIn("dict(enc)", e[0])

    def test_convertida_antes_no_dice_nada(self):
        self.assertEqual(errores(LISTA.replace("    for enc in encargos:\n", "    encargos = [dict(e) for e in encargos]\n    for enc in encargos:\n")), [])
        self.assertEqual(errores(LISTA.replace("    for enc in encargos:\n", "    for enc in encargos:\n        enc = dict(enc)\n")), [])
        self.assertEqual(errores(LISTA.replace("for enc in encargos:", "for enc in [dict(e) for e in encargos]:")), [])
        self.assertEqual(errores(LISTA.replace("for enc in encargos:", "for enc in map(dict, encargos):")), [])

    def test_con_fabrica_de_diccionarios_no_dice_nada(self):
        self.assertEqual(errores(LISTA.replace("conn.row_factory = sqlite3.Row", "conn.row_factory = a_dict")), [])
        self.assertEqual(errores(LISTA.replace("import sqlite3", "import sqlite3\nimport pymysql")), [])

    def test_get_sobre_una_fila(self):
        una = BASE + 'def buscar(i):\n    return get_db().execute("SELECT * FROM u WHERE id = ?", (i,)).fetchone()\n'
        self.assertEqual(len(errores(una + 'def ver(i):\n    u = buscar(i)\n    return u.get("rol")\n')), 1)
        self.assertEqual(errores(una + 'def ver(i):\n    u = buscar(i)\n    return u["rol"], u.keys()\n'), [])
        self.assertEqual(errores(una.replace("return get_db()", "f = get_db()").replace(".fetchone()\n", ".fetchone()\n    return dict(f) if f else None\n")
                                 + 'def ver(i):\n    u = buscar(i)\n    return u.get("rol")\n'), [])

    def test_consulta_propia_que_devuelve_filas_o_diccionarios(self):
        filas = BASE + ('def query(sql, a=(), one=False):\n    rv = get_db().execute(sql, a).fetchall()\n    return (rv[0] if rv else None) if one else rv\n'
                        'def ver():\n    for i, p in enumerate(query("SELECT 1")):\n        p["total"] = i\n')
        self.assertEqual(len(errores(filas)), 1)
        self.assertEqual(errores(filas.replace(".fetchall()\n", ".fetchall()\n    rv = [dict(r) for r in rv]\n")), [])

    def test_parametros_y_otros_diccionarios_no_cuentan(self):
        self.assertEqual(errores(BASE + 'def poner(fila):\n    fila["x"] = 1\n'), [])
        self.assertEqual(errores(BASE + 'def ver():\n    total = {}\n    for r in get_db().execute("SELECT 1"):\n        total[r["a"]] = r["b"]\n'
                                        '    return total.get("a")\n'), [])


if __name__ == "__main__":
    unittest.main()
