"""Modos de Aura: en Asistido se pide permiso como siempre; en Autónomo no se pregunta nada, lo que necesitaba permiso
no se ejecuta (y se dice al final) y los 200 pasos se alargan solo mientras haya avance, hasta un tope."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_revisar_plan
from test_agente import llamada

from agente import config

FIN = {"content": "Listo.", "tool_calls": [], "finish_reason": "stop", "usage": {}}
BORRAR = "rmdir /s /q basura"


class Modos(unittest.TestCase):
    mision = test_revisar_plan.RevisarPlan.mision
    resultados = staticmethod(test_revisar_plan.RevisarPlan.resultados)

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_modos_"))
        (self.dir / "basura").mkdir()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    @staticmethod
    def respuesta(eventos: list) -> list[str]:
        return [e["respuesta"] for e in eventos if e["tipo"] == "fin"]

    def test_autonomo_no_pregunta_rechaza_sigue_y_lo_dice(self):
        enviados, eventos = self.mision([
            llamada("ejecutar", comando=BORRAR),
            llamada("preguntar", pregunta="¿Qué color?", opciones=["azul", "rojo"]),
            llamada("escribir", ruta="a.txt", contenido="x"),
            FIN,
        ], [{"tipo": "tarea", "texto": "crea un archivo", "modo": "autonomo", "revisar_plan": True}, {"tipo": "salir"}])
        r = self.resultados(enviados)
        self.assertIn("BLOQUEADO", r[0])
        self.assertIn("No hay nadie a quien preguntar", r[1])
        self.assertTrue(r[2].startswith("OK"))
        self.assertFalse([e for e in eventos if e["tipo"] in ("confirmar", "pregunta")])
        self.assertTrue((self.dir / "basura").is_dir())
        self.assertIn("No se ejecutó (modo Autónomo", self.respuesta(eventos)[0])
        self.assertIn(BORRAR, self.respuesta(eventos)[0])

    def test_despues_de_autonomo_asistido_vuelve_a_pedir_permiso(self):
        _, eventos = self.mision([
            llamada("escribir", ruta="a.txt", contenido="x"), FIN,
            llamada("ejecutar", comando=BORRAR), FIN,
        ], [{"tipo": "tarea", "texto": "crea un archivo", "modo": "autonomo"},
            {"tipo": "tarea", "texto": "borra la carpeta basura", "modo": "asistido"},
            {"tipo": "respuesta", "si": False},
            {"tipo": "salir"}])
        self.assertEqual(len([e for e in eventos if e["tipo"] == "confirmar"]), 1)
        self.assertNotIn("No se ejecutó", self.respuesta(eventos)[1])

    def pasos(self, modo: str, respuestas: list) -> str:
        cfg = {**config.cargar(), "max_pasos": 2, "max_pasos_autonomo": 5}
        with mock.patch.object(config, "cargar", lambda *a, **k: cfg):
            _, eventos = self.mision(respuestas, [{"tipo": "tarea", "texto": "haz archivos", "modo": modo},
                                                  {"tipo": "salir"}])
        return self.respuesta(eventos)[0]

    @staticmethod
    def escrituras(n: int) -> list:
        return [llamada("escribir", ruta=f"{i}.txt", contenido=str(i)) for i in range(n)]

    def test_autonomo_con_avance_sigue_hasta_el_tope(self):
        self.assertIn("máximo de 5 pasos", self.pasos("autonomo", self.escrituras(6)))
        self.assertEqual(len(list(self.dir.glob("*.txt"))), 5)

    def test_autonomo_sin_avance_se_detiene(self):
        lecturas = [llamada("leer", ruta=f"no_{i}.txt") for i in range(6)]
        self.assertIn("máximo de 2 pasos", self.pasos("autonomo", lecturas))

    def test_asistido_se_detiene_aunque_avance(self):
        self.assertIn("máximo de 2 pasos", self.pasos("asistido", self.escrituras(6)))
        self.assertEqual(len(list(self.dir.glob("*.txt"))), 2)


if __name__ == "__main__":
    unittest.main()
