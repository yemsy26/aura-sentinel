"""12-27: con Basalt 0.11.0 una misión se cortó a los 70 pasos porque la tarjeta de video no tenía memoria para que la
conversación creciera («the KV pool had no room…»). Basalt conserva la conversación: el motor la acorta y sigue."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_grande
import test_que_quedo as quedo
from test_agente import llamada, sin_lecciones_reales

from agente import grande
from agente.llm import ErrorLLM

setUpModule = sin_lecciones_reales
LLENO = ErrorLLM("{'type': 'server_error', 'message': 'the KV pool had no room for this conversation to grow while every "
                 "running request waited for room; the conversation is kept, so asking again continues it'}")
FIN = {"content": "Listo: a.py imprime a.", "finish_reason": "stop", "usage": {}, "tool_calls": []}
ESCRIBIR_A = llamada("escribir", ruta="a.py", contenido="print('a')\n")
ESCRIBIR_B = llamada("escribir", ruta="b.py", contenido="print('b')\n")
AVISO = "cierra otros programas"


class SinSitio(unittest.TestCase):
    def setUp(self):
        quedo.QueQuedo.setUp(self)
        real = quedo.LLMGuion.chat

        def chat(llm, mensajes, herramientas, *args):
            if herramientas is None:  # el resumen de la compactación no gasta el guion
                return dict(FIN, content="resumen")
            return real(llm, mensajes, herramientas, *args)

        parche = mock.patch.object(quedo.LLMGuion, "chat", chat)
        parche.start()
        self.addCleanup(parche.stop)

    tearDown = quedo.QueQuedo.tearDown

    def _correr(self, guion):
        return quedo.QueQuedo._correr(self, guion)

    def test_acorta_la_conversacion_y_sigue(self):
        from agente.bucle import Agente
        forzados = []
        real = Agente._compactar

        def contar(agente, forzar=False):
            forzados.append(forzar)
            real(agente, forzar)

        with mock.patch.object(Agente, "_compactar", contar):
            salida = self._correr([ESCRIBIR_A, ESCRIBIR_B, LLENO] + [FIN] * 6)
        self.assertIn("Listo", salida)
        self.assertNotIn("Error del modelo", salida)
        self.assertEqual(forzados, [True])

    def test_no_reintenta_sin_fin_y_dice_que_hacer(self):
        salida = self._correr([ESCRIBIR_A, LLENO, LLENO, LLENO])
        self.assertIn("Error del modelo", salida)
        self.assertIn(AVISO, salida)
        self.assertIn("archivos escritos: a.py", salida)
        self.assertEqual(quedo.LLMGuion.respuestas, [])

    def test_cada_fallo_suelto_vuelve_a_contar_desde_cero(self):
        salida = self._correr([ESCRIBIR_A, LLENO, LLENO, ESCRIBIR_B, LLENO, LLENO] + [FIN] * 6)
        self.assertIn("Listo", salida)
        self.assertNotIn("Error del modelo", salida)

    def test_otro_error_no_lleva_ese_aviso(self):
        salida = self._correr([ErrorLLM("HTTP 503: RAM critical")])
        self.assertEqual(salida, "Error del modelo: HTTP 503: RAM critical")


class PlanDelModoGrande(test_grande.Temporal):
    """El modo grande pide el plan en un bucle propio: ahí también hay que acortar y repetir."""
    PLAN = llamada("plan_partes", partes=[{"titulo": "Uno", "archivos": ["a.py"], "terminado": "existe", "prueba": "verificar"},
                                          {"titulo": "Dos", "archivos": ["b.py"], "terminado": "existe", "prueba": "verificar"}])

    def _planificar(self, guion):
        def chat(llm, mensajes, herramientas, *args):
            r = test_grande.LLMGrabador.respuestas.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

        a = test_grande.TestFlujo.agente(self)
        test_grande.LLMGrabador.respuestas = list(guion)
        with mock.patch.object(test_grande.LLMGrabador, "chat", chat):
            return grande.planificar(a, "crea dos módulos")

    def tearDown(self):
        for p in getattr(self, "parches", []):
            p.stop()
        super().tearDown()

    def test_acorta_lo_leido_y_vuelve_a_pedir_el_plan(self):
        estado = self._planificar([LLENO, self.PLAN])
        self.assertIsInstance(estado, dict, estado)
        self.assertEqual([p["titulo"] for p in estado["partes"]], ["Uno", "Dos"])

    def test_el_plan_tampoco_reintenta_sin_fin(self):
        salida = self._planificar([LLENO, LLENO, LLENO, self.PLAN])
        self.assertIn("Error del modelo", salida)
        self.assertIn(AVISO, salida)
        self.assertEqual(len(test_grande.LLMGrabador.respuestas), 1)


if __name__ == "__main__":
    unittest.main()
