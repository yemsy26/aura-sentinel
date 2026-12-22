"""Hornear sin receta (m4314): sube el stock, no gasta ingredientes y el coste sale 0."""
import ast
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agente.recetas import recetas

PRODUCE = '''
def registrar_produccion(producto_id, cantidad):
    receta = db.execute("SELECT r.ingrediente_id, r.cantidad, i.stock FROM recetas r JOIN ingredientes i ON i.id = r.ingrediente_id WHERE r.producto_id = ?", (producto_id,)).fetchall()
{mira}    for r in receta:
        if r["stock"] < r["cantidad"] * cantidad:
            return False, "Falta ingrediente"
    for r in receta:
        db.execute("UPDATE ingredientes SET stock = stock - ? WHERE id = ?", (r["cantidad"] * cantidad, r["ingrediente_id"]))
    db.execute("UPDATE productos SET stock = stock + ? WHERE id = ?", (cantidad, producto_id))
    db.execute("INSERT INTO produccion (producto_id, cantidad) VALUES (?, ?)", (producto_id, cantidad))
    return True, "ok"
'''
SIN_MIRAR = PRODUCE.replace("{mira}", "")


class SinReceta(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.raiz = Path(carpeta.name)

    def siembra(self, productos, lleva, nombre="tienda.db"):
        con = sqlite3.connect(self.raiz / nombre)
        con.executescript("CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT, local_id INTEGER, activo INTEGER DEFAULT 1);"
                          "CREATE TABLE ingredientes (id INTEGER PRIMARY KEY, nombre TEXT, local_id INTEGER);"
                          "CREATE TABLE recetas (id INTEGER PRIMARY KEY, producto_id INTEGER, ingrediente_id INTEGER, cantidad REAL);"
                          "INSERT INTO ingredientes VALUES (1,'Harina',1),(2,'Levadura',1),(3,'Chocolate',1),(4,'Huevos',1),(5,'harina',2),(6,'levadura',2);")
        con.executemany("INSERT INTO productos VALUES (?,?,?,?)", productos)
        con.executemany("INSERT INTO recetas (producto_id, ingrediente_id, cantidad) VALUES (?,?,1)", lleva)
        con.commit()
        con.close()

    def mira(self, codigo):
        inf = SimpleNamespace(errores=[], avisos=[])
        recetas(self.raiz, self.raiz, {self.raiz / "app.py": ast.parse(codigo)}, [], inf)
        return inf

    def test_se_dice_cuantos_productos_no_tienen_receta(self):
        self.siembra([(1, "Barra", 1, 1), (2, "Cuerno", 1, 1), (3, "Tarta", 1, 1), (4, "Viejo", 1, 0)], [(1, 1), (1, 2)])
        inf = self.mira(SIN_MIRAR)
        self.assertEqual(len(inf.errores), 1)
        self.assertIn("app.py:2 registrar_produccion()", inf.errores[0])
        self.assertIn("2 de los 3 productos (Cuerno, Tarta)", inf.errores[0])

    def test_si_todos_tienen_receta_es_solo_un_aviso(self):
        self.siembra([(1, "Barra", 1, 1)], [(1, 1)])
        inf = self.mira(SIN_MIRAR)
        self.assertEqual((inf.errores, len(inf.avisos)), ([], 1))

    def test_mirar_el_ingrediente_dentro_del_bucle_no_es_mirar_si_hay_receta(self):
        """m4315: 9 de 13 productos sin receta y el motor callado, por el `if ing and …` de dentro del bucle."""
        self.siembra([(1, "Barra", 1, 1), (2, "Cuerno", 1, 1)], [(1, 1)])
        dentro = SIN_MIRAR.replace('        if r["stock"] <', '        ing = busca(r["ingrediente_id"])\n        if ing and ing["stock"] <')
        self.assertNotEqual(dentro, SIN_MIRAR)
        self.assertEqual(len(self.mira(dentro).errores), 1)

    def test_contar_dentro_del_bucle_y_mirar_fuera_si_vale(self):
        self.siembra([(1, "Barra", 1, 1), (2, "Cuerno", 1, 1)], [(1, 1)])
        fuera = SIN_MIRAR.replace('    db.execute("UPDATE productos', '    gastados = []\n    for r in receta:\n        gastados.append(r)\n    if not gastados:\n'
                                  '        return False, "nada"\n    db.execute("UPDATE productos')
        self.assertEqual((self.mira(fuera).errores, self.mira(fuera).avisos), ([], []))

    def test_si_el_codigo_mira_que_haya_receta_no_se_dice_nada(self):
        self.siembra([(1, "Barra", 1, 1), (2, "Cuerno", 1, 1)], [(1, 1)])
        for mira in ('if not receta:\n        return False, "sin receta"', 'if len(receta) == 0:\n        raise ValueError("sin receta")',
                     'coste = 0\n    for x in receta:\n        coste += x["cantidad"]\n    if coste <= 0:\n        return False, "nada"'):
            inf = self.mira(PRODUCE.replace("{mira}", f"    {mira}\n"))
            self.assertEqual((inf.errores, inf.avisos), ([], []), mira)

    def test_si_lo_mira_la_ruta_que_la_llama_tampoco(self):
        ruta = ('\n@app.route("/producir")\ndef producir():\n    if not db.execute("SELECT 1 FROM recetas WHERE producto_id = ?", (pid,)).fetchone():\n'
                '        return "sin receta"\n    return registrar_produccion(pid, 1)\n')
        inf = self.mira(SIN_MIRAR + ruta)
        self.assertEqual((inf.errores, inf.avisos), ([], []))

    def test_la_receta_que_lee_otra_funcion(self):
        codigo = ('def lineas(pid):\n    return db.execute("SELECT * FROM recetas WHERE producto_id = ?", (pid,)).fetchall()\n\n'
                  'def hornear(pid, n):\n    filas = lineas(pid)\n    for r in filas:\n        gasta(r)\n'
                  '    db.execute("INSERT INTO producciones (producto_id, cantidad) VALUES (?, ?)", (pid, n))\n')
        self.assertIn("app.py:4 hornear()", self.mira(codigo).avisos[0])
        self.assertEqual(self.mira(codigo.replace("    for r", "    if not filas:\n        return\n    for r")).avisos, [])

    def test_editar_la_receta_no_es_producir(self):
        inf = self.mira('def guardar(pid):\n    antes = db.execute("SELECT * FROM recetas WHERE producto_id = ?", (pid,)).fetchall()\n'
                        '    db.execute("DELETE FROM recetas WHERE producto_id = ?", (pid,))\n    db.execute("UPDATE productos SET stock = stock + 1")\n')
        self.assertEqual((inf.errores, inf.avisos), ([], []))

    def test_las_recetas_cambiadas_entre_locales(self):
        nombres = [(1, "Barra", 1, 1), (2, "Cuerno", 1, 1), (3, "Barra", 2, 1), (4, "Cuerno", 2, 1)]
        self.siembra(nombres, [(1, 1), (1, 2), (3, 3), (3, 4), (2, 3), (4, 1)])
        inf = self.mira('X = "SELECT * FROM recetas"')
        self.assertEqual((inf.errores, len(inf.avisos)), ([], 1))
        self.assertIn("«Barra»", inf.avisos[0])

    def test_la_misma_receta_en_cada_local_esta_bien(self):
        nombres = [(1, "Barra", 1, 1), (2, "Cuerno", 1, 1), (3, "Barra", 2, 1), (4, "Cuerno", 2, 1)]
        self.siembra(nombres, [(1, 1), (1, 2), (3, 5), (3, 6), (2, 1), (4, 5)])
        self.assertEqual(self.mira('X = "SELECT * FROM recetas"').avisos, [])


if __name__ == "__main__":
    unittest.main()
