import tempfile
import unittest
from pathlib import Path

from agente.verificacion import Informe, datos_rotos_pisados

BASE = """import json, os
def cargar():
    try:
        with open("d.json") as f:
            return json.load(f)
    except {tipo}:
        {cuerpo}
def guardar(d):
    with open("d.json", "w") as f:
        json.dump(d, f)
def agregar(x):
    d = cargar()
    d.append(x)
    guardar(d)
"""


def errores(codigo, nombre="app.py"):
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / nombre
        p.write_text(codigo, encoding="utf-8")
        inf = Informe()
        datos_rotos_pisados(Path(t), [p], inf)
        return inf.errores


class DatosRotosPisados(unittest.TestCase):
    def test_marca_lista_vacia_que_se_guarda(self):
        for tipo in ("(json.JSONDecodeError, KeyError) as e", "Exception", "ValueError"):
            self.assertEqual(len(errores(BASE.format(tipo=tipo, cuerpo="return []"))), 1, tipo)

    def test_no_marca_si_no_se_pierden_datos(self):
        for tipo, cuerpo in (("FileNotFoundError", "return []"), ("ValueError", "raise"), ("ValueError", "return {}"),
                             ("ValueError", "return None"), ("ValueError", "os.replace('d.json', 'd.roto'); return []")):
            self.assertEqual(errores(BASE.format(tipo=tipo, cuerpo=cuerpo)), [], f"{tipo} {cuerpo}")

    def test_no_marca_lectura_sin_guardado_ni_archivos_de_pruebas(self):
        codigo = BASE.format(tipo="ValueError", cuerpo="return []")
        self.assertEqual(errores(codigo.split("def guardar")[0]), [])
        self.assertEqual(errores(codigo, "test_app.py"), [])


if __name__ == "__main__":
    unittest.main()
