"""El motor no da por terminado lo que no está: archivo pedido sin crear, parte que no toca nada, plan sin aprobar, revisor
mudo, indicaciones perdidas al reanudar y órdenes nuevas tomadas por «continúa»."""
import json
import queue
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_grande as base  # el módulo, no sus clases: así sus pruebas no se repiten aquí
from test_agente import sin_lecciones_reales

from agente import grande
from agente.bucle import APROBAR_PLAN
from agente.herramientas import archivos_por_crear

setUpModule = sin_lecciones_reales

SIN_CREAR = "[AVISO: la tarea termina SIN crear ventas.py, que pediste.]"
CODIGO = "def total(x):\n    return x\n\n\nprint(total(1))\n"


def texto(t: str) -> dict:
    return {"content": t, "tool_calls": [], "finish_reason": "stop", "usage": {}}


def plan(*archivos: str) -> dict:
    return base.llamada("plan_partes", partes=[{"titulo": "Parte", "archivos": list(archivos), "terminado": "t",
                                                "prueba": "verificar"}])


class Caso(base.Temporal):
    agente = base.TestFlujo.agente
    _proyecto = base.TestFlujo._proyecto

    def tearDown(self):
        for p in getattr(self, "parches", []):
            p.stop()
        super().tearDown()

    def con_preguntas(self, a, *contestaciones: str) -> list[str]:
        preguntas, quedan = [], list(contestaciones)

        def responder(tipo, **k):
            preguntas.append(json.dumps(k, ensure_ascii=False))
            return {"texto": quedan.pop(0), "si": False}

        a.revisar_plan, a.responder = True, responder
        return preguntas

    def recibido(self) -> str:
        return json.dumps([x["mensajes"] for x in base.LLMGrabador.recibido], ensure_ascii=False)


class ArchivoPedido(Caso):
    def test_lo_que_se_manda_borrar_o_solo_se_menciona_no_se_pide_crear(self):
        for orden, piden in (("elimina viejo.py y crea nuevo.py", {"nuevo.py"}),
                             ("borra src/a.py, b.py y crea c.py", {"c.py"}),
                             ("renombra el archivo viejo.py y escribe las pruebas", set()),
                             ("crea borrar.py y app.py con opción para eliminar", {"borrar.py", "app.py"}),
                             ("explícame ventas.py", set())):
            self.assertEqual(archivos_por_crear(orden), piden, orden)

    def test_insistir_en_terminar_no_lo_da_por_creado(self):
        a = self.agente()
        base.LLMGrabador.respuestas = [base.llamada("terminar", resumen=f"Listo {i}") for i in range(1, 8)]
        r = a.tarea("crea ventas.py con una función total")
        self.assertTrue(r.startswith(SIN_CREAR), r)
        self.assertTrue(grande.INCOMPLETA.match(r))

    def test_cerrar_con_texto_tampoco(self):
        a = self.agente()
        base.LLMGrabador.respuestas = [texto("He creado ventas.py.")] * 4
        r = a.tarea("crea ventas.py con una función total")
        self.assertTrue(r.startswith(SIN_CREAR), r)
        self.assertGreater(len(base.LLMGrabador.recibido), 1)  # antes de rendirse se lo dice al modelo

    def test_creado_no_lleva_aviso(self):
        a = self.agente()
        base.LLMGrabador.respuestas = [base.llamada("escribir", ruta="ventas.py", contenido=CODIGO),
                                       base.llamada("terminar", resumen="Listo."), base.APROBADO]
        r = a.tarea("crea ventas.py con una función total")
        self.assertNotIn("SIN crear", r)
        self.assertNotIn("Sin revisión", r)


class RevisorMudo(Caso):
    def test_reintenta_y_si_no_responde_lo_dice(self):
        a = self.agente()
        base.LLMGrabador.respuestas = [base.llamada("escribir", ruta="ventas.py", contenido=CODIGO),
                                       base.llamada("terminar", resumen="Listo."), texto(""), texto("")]
        r = a.tarea("crea ventas.py con una función total")
        self.assertIn("Sin revisión independiente", r)
        self.assertEqual(base.LLMGrabador.respuestas, [])
        self.assertFalse((self.dir / ".agente" / "revision.json").exists())

    def test_si_responde_al_reintento_no_hay_nota(self):
        a = self.agente()
        base.LLMGrabador.respuestas = [base.llamada("escribir", ruta="ventas.py", contenido=CODIGO),
                                       base.llamada("terminar", resumen="Listo."), texto(""), base.APROBADO]
        self.assertNotIn("Sin revisión", a.tarea("crea ventas.py con una función total"))


class ParteSinCambios(Caso):
    def pedir(self, a) -> str:
        base.LLMGrabador.respuestas = [plan("ventas/precios.py"), base.llamada("terminar", resumen="Precio cambiado.")]
        return a.tarea("/grande cambia el precio de 1 a 2")

    def test_con_git_el_informe_lo_dice(self):
        self._proyecto()
        r = self.pedir(self.agente())
        self.assertIn("OJO: la parte 1 terminó sin modificar ningún archivo", r)
        self.assertIn("(SIN CAMBIOS)", r)
        self.assertNotIn("(commit", r)

    def test_sin_git_tambien(self):
        self._proyecto()
        base.escribir(self.dir, ".git/HEAD", "roto\n")
        r = self.pedir(self.agente())
        self.assertIn("Sin commits", r)
        self.assertIn("(SIN CAMBIOS)", r)


class PlanSinAprobar(Caso):
    def test_sin_respuesta_no_se_toca_nada_y_continua_vuelve_a_preguntar(self):
        self._proyecto()
        a = self.agente()
        preguntas = self.con_preguntas(a, "")
        base.LLMGrabador.respuestas = [plan("resumen.txt")]
        r = a.tarea("/grande crea resumen.txt")
        self.assertTrue(r.startswith("Detenido: el plan no está aprobado"), r)
        self.assertEqual(len(preguntas), 1)
        self.assertIn("resumen.txt", preguntas[0])
        self.assertFalse((self.dir / "resumen.txt").exists())
        self.assertFalse((self.dir / ".git").exists())
        preguntas = self.con_preguntas(a, "")
        base.LLMGrabador.respuestas = []
        self.assertTrue(a.tarea("continúa").startswith("Detenido: el plan no está aprobado"))
        self.assertEqual(len(preguntas), 1)

    def test_los_cambios_pedidos_rehacen_el_plan_y_llegan_a_la_parte(self):
        a = self.agente()
        preguntas = self.con_preguntas(a, "crea además ventas.py", APROBAR_PLAN)
        base.LLMGrabador.respuestas = [
            plan("resumen.txt"), plan("resumen.txt", "ventas.py"),
            base.llamada("escribir", ruta="resumen.txt", contenido="resumen\n"),
            base.llamada("escribir", ruta="ventas.py", contenido=CODIGO),
            base.llamada("terminar", resumen="Hecho."), base.APROBADO]
        r = a.tarea("/grande crea resumen.txt")
        self.assertTrue(r.startswith("Modo grande terminado: 1 partes"), r)
        self.assertEqual(len(preguntas), 2)
        self.assertIn("ventas.py", preguntas[1])
        self.assertIn("crea además ventas.py", json.dumps(base.LLMGrabador.recibido[2], ensure_ascii=False))
        estado = grande.cargar(self.dir / ".agente")
        self.assertNotIn("por_aprobar", estado)
        self.assertEqual(estado["tarea"], "crea resumen.txt")

    def test_un_archivo_de_la_tarea_fuera_del_plan_se_avisa(self):
        a = self.agente()
        base.LLMGrabador.respuestas = [
            plan("resumen.txt"), base.llamada("escribir", ruta="resumen.txt", contenido="resumen\n"),
            base.llamada("terminar", resumen="Hecho."), base.APROBADO] + [base.llamada("terminar", resumen="Hecho.")] * 6
        r = a.tarea("/grande crea resumen.txt y ventas.py")
        self.assertTrue(r.startswith(SIN_CREAR), r)


class IndicacionesYSeguir(Caso):
    def test_lo_anadido_sobrevive_y_llega_al_reanudar(self):
        self._proyecto()
        a = self.agente()
        a.cfg["max_pasos"] = 2
        a.indicaciones = queue.Queue()
        a.indicaciones.put("agrega descuento")
        leer = lambda: base.llamada("leer", ruta="ventas/precios.py")
        base.LLMGrabador.respuestas = [plan("ventas/precios.py")] + [leer() for _ in range(4)]
        a.tarea("/grande añade utilidades a todos los módulos")
        self.assertEqual(grande.cargar(self.dir / ".agente")["indicaciones"], ["agrega descuento"])
        a.indicadas = []  # como al cerrar y abrir Aura
        base.LLMGrabador.recibido, base.LLMGrabador.respuestas = [], [leer() for _ in range(4)]
        a.tarea("continúa y agrega IVA")
        self.assertIn("agrega descuento", self.recibido())
        self.assertIn("agrega IVA", self.recibido())

    def test_una_orden_nueva_no_reanuda(self):
        d = self.dir / ".agente"
        grande.guardar(d, {"estado": "detenido", "partes": []})
        for orden in ("Seguridad: revisa este formulario", "Resumen de ventas: añade un informe en PDF",
                      "Segundo botón para exportar", "Seguro médico: añade el campo"):
            with self.subTest(orden):
                self.assertIsNone(grande.pide_seguir(orden))
        for orden in ("continúa", "Sigue con lo que falta", "reanudar", "continúa en modo grande", "/grande continúa"):
            with self.subTest(orden):
                self.assertIsNotNone(grande.pide_seguir(orden))
        self.assertEqual(grande.modo("Seguridad: revisa este formulario", False, d), "")


if __name__ == "__main__":
    unittest.main()
