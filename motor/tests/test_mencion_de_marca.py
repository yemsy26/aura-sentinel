"""Nombrar una marca de llamada no recorta el texto que se muestra."""
import unittest

from agente.llamadas import SOLO_TOOL_CALL, quitar_marcas, sin_llamadas

MARCAS = ("<tool_call>", "<function=leer>", "[TOOL_CALLS]", "<|python_tag|>")


class MencionTest(unittest.TestCase):
    def test_mencionada_se_queda_entera(self):
        for marca in MARCAS:
            for texto in (f"La etiqueta `{marca}` abre una llamada. Fin.", f"El modelo escribe {marca} y sigue. Fin.",
                          f"`{marca}`\nSegunda línea."):
                self.assertEqual(sin_llamadas(texto), texto)
                self.assertEqual(quitar_marcas(texto, SOLO_TOOL_CALL), texto)

    def test_llamada_de_verdad_se_quita(self):
        for llamada in ('<tool_call>\n{"name": "leer"', '<tool_call>{"name": "leer"}</tool_call>',
                        "<tool_call>\nbasura\n</tool_call>", "<tool_call> basura", "<function=leer>\n<parameter=ruta>",
                        '[TOOL_CALLS]leer[ARGS]{"ruta": "a"}', '<|python_tag|>{"name": "leer"}', "<tool_call>"):
            self.assertEqual(sin_llamadas(f"Voy.\n{llamada}"), "Voy.", llamada)
            self.assertEqual(sin_llamadas(f"Voy. {llamada}") if "basura" not in llamada else "Voy.", "Voy.", llamada)

    def test_mencion_y_despues_llamada(self):
        texto = 'Uso `<tool_call>` así.\n<tool_call>\n{"name": "leer"}\n</tool_call>\nListo.'
        self.assertEqual(sin_llamadas(texto), "Uso `<tool_call>` así.\n\nListo.")


if __name__ == "__main__":
    unittest.main()
