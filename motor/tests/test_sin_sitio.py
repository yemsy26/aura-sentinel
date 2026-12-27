"""12-27: con Basalt 0.11.0 una misión se cortó a los 70 pasos porque la tarjeta de video no tenía memoria para que la
conversación creciera («the KV pool had no room…»). Basalt conserva la conversación: el motor la acorta y sigue."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_que_quedo as quedo
from test_agente import llamada, sin_lecciones_reales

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


if __name__ == "__main__":
    unittest.main()
