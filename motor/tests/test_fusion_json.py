"""m4279 git_conflicto: el agente «fusionó» config.json metiendo la versión de ajustes en un bloque anidado. Las líneas
estaban en el archivo, así que la comparación línea a línea no veía nada: `version` seguía valiendo 1."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.fusion import perdidas, rechazo

BASE = '{\n  "nombre": "demo",\n  "color": "azul",\n  "version": 1\n}\n'
MAIN = '{\n  "nombre": "demo-main",\n  "color": "rojo",\n  "version": 1\n}\n'
AJUSTES = '{\n  "nombre": "demo",\n  "color": "verde",\n  "version": 2\n}\n'
ANIDADO = ('{\n  "nombre": "demo-main",\n  "color": "rojo",\n  "version": 1,\n  "ajustes": {\n    "nombre": "demo",\n'
           '    "color": "verde",\n    "version": 2\n  }\n}\n')
QUIEN = ("main", "ajustes")


def seguras(resultado, base=BASE, a=MAIN, b=AJUSTES):
    return [(p.lado, p.clave, p.linea) for p in perdidas(base, a, b, resultado, QUIEN) if not p.otro_la_toco]


class TestFusionJson(unittest.TestCase):
    def test_bloque_anidado(self):
        self.assertEqual(seguras(ANIDADO), [("ajustes", "version", '"version": 2')])
        texto = rechazo({"config.json": [p for p in perdidas(BASE, MAIN, AJUSTES, ANIDADO, QUIEN) if not p.otro_la_toco]})
        self.assertIn("clave `version`", texto)

    def test_resultado_correcto(self):
        for color in ("rojo", "verde"):
            bien = AJUSTES.replace('"demo"', '"demo-main"').replace("verde", color)
            self.assertEqual(seguras(bien), [])

    def test_no_repite_lo_que_ya_vio_la_comparacion_por_lineas(self):
        self.assertEqual(seguras(AJUSTES), [("main", "", '"nombre": "demo-main",')])

    def test_clave_anidada(self):
        base = '{"a": {"x": 1, "y": 1}}'
        self.assertEqual(seguras('{"a": {"x": 2, "y": 1}, "y": 2}', base, '{"a": {"x": 2, "y": 1}}', '{"a": {"x": 1, "y": 2}}'),
                         [("ajustes", "a.y", '"y": 2')])

    def test_si_no_es_json_no_se_inventa_nada(self):
        self.assertEqual(seguras("uno\ndos\n", "uno\n", "uno\n", "uno\ndos\n"), [])


if __name__ == "__main__":
    unittest.main()
