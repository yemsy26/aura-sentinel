"""m4221: un resumen final con bloques cortos (cómo ejecutarlo, estructura) y más de 25 líneas en total recibía el empujón
«No pegues código en el chat» y se perdía (m4220, csv r2: quedó «Entendido… ¿Qué necesitas que haga?»). El empujón es para
el código pegado en vez de escribirlo: cuentan las líneas dentro de los bloques, no las de toda la respuesta."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_encargo_solo_texto as base  # el módulo, no la clase: así sus pruebas no se repiten aquí
from test_agente import llamada, sin_lecciones_reales
from test_terminar_revision import LLMLento

from agente import config

setUpModule = sin_lecciones_reales

NO_PEGUES = "No pegues código en el chat"
ESCRIBIR = llamada("escribir", ruta="main.py", contenido="print('hola')\n")
OTRO = base.texto("Entendido. ¿Qué necesitas que haga?")


def bloque(lineas: int) -> str:
    return "```python\n" + "x = 1\n" * lineas + "```\n"


RESUMEN = base.texto("Programa terminado.\n\n" + "- una nota sobre lo hecho\n" * 24
                     + "Para abrirlo:\n" + bloque(2) + "Pruebas:\n" + bloque(2))


class ResumenConBloques(unittest.TestCase):
    setUp = base.SinLlamadasAlPrincipio.setUp
    tearDown = base.SinLlamadasAlPrincipio.tearDown

    def tarea(self, respuestas: list):
        """Devuelve (respuesta final, nº de empujones «No pegues código»)."""
        from agente.bucle import Agente
        LLMLento.respuestas = respuestas
        a = Agente(config.cargar(), self.dir, interactivo=False)
        final = a.tarea(base.MANDATO)
        self.assertEqual(LLMLento.respuestas, [])  # se consumió el guion entero
        return final, sum(1 for m in a.ctx.mensajes if m["role"] == "user" and m["content"].startswith(NO_PEGUES))

    def test_un_resumen_largo_con_bloques_cortos_es_la_respuesta_final(self):
        final, empujones = self.tarea([llamada("plan", pasos=["escribir main.py"]), ESCRIBIR,
                                       llamada("paso_hecho", numero=1), RESUMEN])
        self.assertEqual(empujones, 0)
        self.assertEqual(final, RESUMEN["content"].strip())

    def test_un_archivo_pegado_en_el_chat_se_sigue_empujando(self):
        _, empujones = self.tarea([base.texto("Aquí está:\n" + bloque(30)), ESCRIBIR, OTRO])
        self.assertEqual(empujones, 1)

    def test_varios_bloques_que_suman_mucho_codigo_se_siguen_empujando(self):
        _, empujones = self.tarea([base.texto("Aquí están:\n" + bloque(14) + bloque(14)), ESCRIBIR, OTRO])
        self.assertEqual(empujones, 1)


if __name__ == "__main__":
    unittest.main()
