"""Formularios que dicen «creada» y tiran en silencio lo que no entienden (panadería m4315: «Harina:500, Agua:300»)."""
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

from agente.dato_tirado import dato_tirado

RAIZ = Path("C:/proyecto")
MODELO = '''
def add_item(pid, ing, cant):
    return add_receta(pid, ing, cant)
def add_receta(pid, ing, cant):
    conn.execute("INSERT INTO recetas (p, i, c) VALUES (?,?,?)", (pid, ing, cant))
'''
RUTA = MODELO + '''
def nueva():
    texto = request.form.get("ingredientes", "")
    for item in texto.split(","):
        item = item.strip()
        if ":" in item:
            nombre, cant = item.split(":", 1)
            ing = buscar(nombre)
            if ing:
                add_item(1, ing, cant)
    flash("Receta creada correctamente.", "success")
'''


def errores(codigo: str) -> list[str]:
    inf = SimpleNamespace(errores=[], avisos=[])
    dato_tirado(RAIZ, {RAIZ / "app.py": ast.parse(codigo)}, inf)
    return inf.errores


class DatoTirado(unittest.TestCase):
    def test_dice_creada_y_no_guarda(self):
        e = errores(RUTA)
        self.assertEqual(len(e), 1)
        self.assertIn("(nueva)", e[0])

    def test_avisa_de_lo_que_no_vale(self):
        con_aviso = RUTA.replace("                add_item(1, ing, cant)\n", "                add_item(1, ing, cant)\n            else:\n"
                                 "                return error(nombre)\n        else:\n            return error(item)\n")
        self.assertEqual(errores(con_aviso), [])

    def test_lo_cuenta_y_lo_mira_despues(self):
        cuenta = RUTA.replace("                add_item(1, ing, cant)\n", "                add_item(1, ing, cant)\n                hechos += 1\n").replace(
            '    flash("Receta', '    if not hechos:\n        return error("nada")\n    flash("Receta')
        self.assertEqual(errores(cuenta), [])

    def test_saltarse_lo_vacio_no_es_tirar(self):
        limpio = MODELO + '''
def nueva():
    for linea in request.form["notas"].splitlines():
        linea = linea.strip()
        if not linea:
            continue
        add_receta(1, linea, 1)
    flash("Notas guardadas correctamente")
'''
        self.assertEqual(errores(limpio), [])

    def test_lo_tira_con_un_except(self):
        mudo = MODELO + '''
def nueva():
    for linea in request.form["notas"].splitlines():
        try:
            nombre, cant = linea.split(":")
            add_receta(1, nombre, float(cant))
        except ValueError:
            pass
    return jsonify({"mensaje": "Receta guardada"})
'''
        self.assertEqual(len(errores(mudo)), 1)
        self.assertEqual(errores(mudo.replace("            pass", "            malas.append(linea)").replace(
            '    return json', '    if malas:\n        return error(malas)\n    return json')), [])

    def test_lista_que_se_guarda_despues(self):
        lista = MODELO + '''
def nueva():
    items = []
    for trozo in request.form["ingredientes"].split(","):
        if ":" in trozo:
            items.append(trozo.split(":"))
    guardar_todo(items)
    flash("Receta guardada")
'''
        self.assertEqual(len(errores(lista)), 1)
        self.assertEqual(errores(lista.replace("    guardar_todo", "    if not items:\n        return error()\n    guardar_todo")), [])

    def test_sin_mensaje_de_exito(self):
        self.assertEqual(errores(RUTA.replace('flash("Receta creada correctamente.", "success")', "return pagina()")), [])


if __name__ == "__main__":
    unittest.main()
