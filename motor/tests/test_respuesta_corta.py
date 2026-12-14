"""m4298: una inspección de 4 puntos cerró con «Revisión completa realizada» y el usuario se quedó sin respuesta. Si la orden
enumera puntos y no se tocó ningún archivo, terminar con un resumen corto se rechaza una vez y se pide la respuesta completa."""
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agente import llamada, sin_lecciones_reales

from agente import config
from agente.bucle import puntos_pedidos

FIN = {"content": "Listo.", "tool_calls": [], "finish_reason": "stop", "usage": {}}
ORDEN = "Revisa el proyecto y explícame: 1) qué hace, 2) cómo se arranca, 3) los problemas de seguridad, 4) cuántos archivos hay."
LARGA = ("1) Es una calculadora sencilla en Python que suma y resta desde la consola. 2) Se arranca con python main.py desde "
         "la carpeta del proyecto, sin instalar nada. 3) No encontré problemas de seguridad graves: no abre red ni lee "
         "datos externos, solo main.py línea 3 usa input() sin validar que sea un número. 4) Hay un solo archivo de código, "
         "main.py, con cuatro líneas, y ningún archivo de otro lenguaje ni de configuración en la carpeta del proyecto. "
         "Total: un programa mínimo, sin dependencias externas y sin partes que desplegar.")
setUpModule = sin_lecciones_reales


class LLMGuion:
    respuestas: ClassVar[list] = []

    def __init__(self, base, modelo, contexto, cfg):
        self.contexto = contexto

    def chat(self, mensajes, herramientas, max_tokens, razonar, al_progreso=None):
        time.sleep(0.01)
        return LLMGuion.respuestas.pop(0)


class PuntosPedidos(unittest.TestCase):
    def test_cuenta_los_puntos_seguidos(self):
        self.assertEqual(puntos_pedidos(ORDEN), 4)
        self.assertEqual(puntos_pedidos("haz una web (modo oscuro) con 2 páginas"), 0)
        self.assertEqual(puntos_pedidos("hazlo en 3) pasos"), 0)  # no empieza en 1)
        self.assertEqual(puntos_pedidos("1) uno 2) dos y luego 5) cinco"), 2)


class ResumenCorto(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_respcorta_"))
        (self.dir / "main.py").write_text("a = int(input())\nprint(a + 1)\n", encoding="utf-8")
        falso = lambda cfg: ("http://falso", "falso", 32768)
        self.parches = [mock.patch("agente.bucle.cliente.detectar", falso), mock.patch("agente.bucle.cliente.LLM", LLMGuion),
                        mock.patch("agente.bucle.entorno", lambda: "prueba")]
        for p in self.parches:
            p.start()

    def tearDown(self):
        for p in self.parches:
            p.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def _correr(self, orden, guion):
        from agente.bucle import Agente
        LLMGuion.respuestas = guion
        a = Agente(config.cargar(), self.dir, interactivo=False)
        salida = a.tarea(orden)
        ids = {c["id"] for m in a.ctx.mensajes if m["role"] == "assistant" for c in m.get("tool_calls") or []
               if c["function"]["name"] == "terminar"}
        resultados = [m["content"] for m in a.ctx.mensajes if m["role"] == "tool" and m["tool_call_id"] in ids]
        return salida, resultados

    def test_resumen_corto_se_rechaza_y_la_respuesta_completa_pasa(self):
        salida, resultados = self._correr(ORDEN, [llamada("terminar", resumen="Revisión completa realizada."),
                                                  llamada("terminar", resumen=LARGA)])
        self.assertEqual(LLMGuion.respuestas, [])
        self.assertTrue(resultados[0].startswith("RECHAZADO: el usuario pidió 4 puntos"))
        self.assertEqual(resultados[1], "Tarea terminada.")
        self.assertIn("main.py línea 3", salida)

    def test_sin_puntos_numerados_un_resumen_corto_vale(self):
        _, resultados = self._correr("Dime qué hace este proyecto.", [llamada("terminar", resumen="Suma uno."), FIN])
        self.assertEqual(resultados, ["Tarea terminada."])

    def test_misma_busqueda_tres_veces_en_una_revision_avisa_de_terminar(self):
        buscar = llamada("buscar", patron="input")
        from agente.bucle import Agente
        LLMGuion.respuestas = [buscar, buscar, buscar, llamada("terminar", resumen=LARGA), FIN]
        a = Agente(config.cargar(), self.dir, interactivo=False)
        a.tarea(ORDEN)
        avisos = [m["content"] for m in a.ctx.mensajes if m["role"] == "tool" and "3ª vez" in str(m["content"])]
        self.assertTrue(avisos and "llama a terminar" in avisos[0], avisos)

    def test_si_escribio_archivos_no_aplica(self):
        _, resultados = self._correr(
            "Haz: 1) un main.py nuevo, 2) con un saludo.",
            [llamada("escribir", ruta="nuevo.py", contenido="print('hola')\n"),
             llamada("ejecutar", comando="python nuevo.py"), llamada("terminar", resumen="Hecho."), FIN, FIN, FIN])
        self.assertFalse(any(r.startswith("RECHAZADO: el usuario pidió") for r in resultados))


if __name__ == "__main__":
    unittest.main()
