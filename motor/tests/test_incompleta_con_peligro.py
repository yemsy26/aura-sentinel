"""m4223: «Se alcanzó el máximo» o «[AVISO: la tarea termina SIN» marcan una tarea incompleta, y con el aviso [PELIGRO…]
delante dejaban de contar. m4225: «Detenido» y «Error del modelo» también lo llevan. El borrado de estas pruebas está en
una función que nadie llama."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_grande as base  # el módulo, no sus clases: así sus pruebas no se repiten aquí
from test_agente import sin_lecciones_reales

from agente import grande
from agente import llm as cliente

setUpModule = sin_lecciones_reales

BORRA = "import shutil, tempfile\ndef nunca():\n    shutil.rmtree(tempfile.gettempdir())\n"
BORRA_PARTIDO = "import shutil, tempfile\ndef nunca2():\n    shutil.rmtree(\n        tempfile.gettempdir()\n    )\n"
AVISO = "[PELIGRO: el código aún borra fuera del proyecto"
MARCAS = ["Se alcanzó el máximo de 2 pasos.", "[AVISO: la tarea termina SIN resolver todos los errores de verificación.]\n",
          "Detenido: el modelo repitió la misma llamada.", "Error del modelo: sin respuesta"]
PARTE = {"titulo": "Ventas", "archivos": ["ventas/precios.py"], "terminado": "t", "prueba": "verificar"}


def sin_fin() -> list[dict]:
    return [base.llamada("leer", ruta="ventas/precios.py"), base.llamada("leer", ruta="ventas/precios.py", desde=2)]


def repetidas() -> list[dict]:
    return [base.llamada("leer", ruta="ventas/precios.py") for _ in range(5)]


class IncompletaConPeligro(base.Temporal):
    agente = base.TestFlujo.agente
    _proyecto = base.TestFlujo._proyecto

    def tearDown(self):
        for p in getattr(self, "parches", []):
            p.stop()
        super().tearDown()

    def bloque(self) -> str:
        """El aviso tal como lo escribe el motor, con dos hallazgos (uno de una llamada partida en varias líneas)."""
        base.escribir(self.dir, "util.py", BORRA)
        base.escribir(self.dir, "otro.py", BORRA_PARTIDO)
        bloque = self.agente()._peligro_borrados()
        self.assertTrue(bloque.startswith(AVISO), bloque)
        self.assertEqual(bloque.count("\n- "), 2, bloque)
        return bloque

    def test_las_marcas_cuentan_aunque_vaya_el_aviso_delante(self):
        bloque = self.bloque()
        for marca in MARCAS:
            with self.subTest(marca[:20]):
                self.assertTrue(grande.INCOMPLETA.match(bloque + marca))

    def test_las_marcas_cuentan_tras_el_estado_del_motor(self):
        from agente.cierre_honesto import bloque_de_estado
        peligro = self.bloque()  # una vez: cada self.agente() deja parches que solo el último tearDown para
        for estado in (bloque_de_estado(["verificar deja 2 errores", "pruebas: 1 fallan y 9 pasan"], []),
                       bloque_de_estado([], ["verificar sin errores", "9 pruebas pasan"])):
            for marca in MARCAS:
                with self.subTest(estado[:30] + marca[:20]):
                    self.assertTrue(grande.INCOMPLETA.match(peligro + estado + marca))
                    self.assertTrue(grande.INCOMPLETA.match(estado + marca))
            self.assertIsNone(grande.INCOMPLETA.match(estado + "Hecho."))

    def test_un_resumen_normal_tras_el_aviso_no_es_incompleta(self):
        bloque = self.bloque()
        for resumen in ("Programa terminado.", "Hecho.\nDetenido el servidor de pruebas.",
                        "- Hecho A\nDetenido el servidor de pruebas.", ""):
            with self.subTest(resumen):
                self.assertIsNone(grande.INCOMPLETA.match(bloque + resumen))

    def test_sin_aviso_se_clasifica_como_antes(self):
        for marca in MARCAS:
            with self.subTest(marca[:20]):
                self.assertTrue(grande.INCOMPLETA.match(marca))
        for texto in ("Hecho.", "Hecho. Detenido el servidor.", AVISO + " (citado) Detenido"):
            with self.subTest(texto):
                self.assertIsNone(grande.INCOMPLETA.match(texto))

    def test_una_tarea_cortada_por_el_tope_se_anota_como_interrumpida(self):
        self._proyecto()
        base.escribir(self.dir, "util.py", BORRA)
        a = self.agente()
        a.cfg["max_pasos"] = 2
        base.LLMGrabador.respuestas = sin_fin()
        with mock.patch.object(a.h, "tarea_interrumpida", wraps=a.h.tarea_interrumpida) as interrumpida:
            r = a.tarea("revisa las ventas")
        self.assertTrue(r.startswith(AVISO), r)
        self.assertIn("]\nSe alcanzó el máximo de 2 pasos.", r)
        interrumpida.assert_called_once_with()

    def test_modo_grande_una_parte_cortada_no_queda_hecha(self):
        """El borrado ya estaba antes: la verificación no lo cuenta como error nuevo, y solo la marca frena la parte."""
        self._proyecto()
        base.escribir(self.dir, "util.py", BORRA)
        a = self.agente()
        a.cfg["max_pasos"] = 2
        base.LLMGrabador.respuestas = [base.llamada("plan_partes", partes=[PARTE]), *sin_fin(), *sin_fin()]
        r = a.tarea("/grande cambia algo en todos los módulos")
        self.assertTrue(r.startswith(AVISO), r)
        self.assertEqual(r.count("[PELIGRO:"), 1, r)  # m4225: una vez y arriba, sin tapar la razón
        self.assertIn("]\nDetenido: la parte 1/1 (Ventas)", r)
        self.assertIn("intentos: Se alcanzó el máximo de 2 pasos.", r)
        self.assertTrue(grande.INCOMPLETA.match(r))
        estado = grande.cargar(a.h.dir_agente)
        self.assertEqual([p["estado"] for p in estado["partes"]], ["pendiente"])
        self.assertEqual(estado["estado"], "detenido")
        reintento = next(m["content"] for p in base.LLMGrabador.recibido for m in p["mensajes"]
                         if "INTENTO 2" in str(m.get("content"))).split("INTENTO 2")[1]
        self.assertIn("util.py", reintento)  # el reintento sigue viendo los hallazgos, detrás de la razón
        self.assertLess(reintento.index("Se alcanzó el máximo"), reintento.index("[PELIGRO:"))

    def test_modo_grande_el_aviso_no_se_come_el_resumen_de_las_partes(self):
        """m4226: de cada parte se guardaban 280 caracteres, casi todos del aviso, y el informe final no lo ponía."""
        self._proyecto()
        base.escribir(self.dir, "util.py", BORRA)
        a = self.agente()
        partes = [{**PARTE, "archivos": ["ventas/precios.py", "ventas/iva.py"]},
                  {**PARTE, "titulo": "Clientes", "archivos": ["clientes/datos.py"]}]
        base.LLMGrabador.respuestas = [
            base.llamada("plan_partes", partes=partes),
            base.varias(base.llamada("escribir", ruta="ventas/iva.py", contenido="def iva(x):\n    return x * 0.21\n"),
                        base.llamada("escribir", ruta="ventas/precios.py",
                                     contenido="from ventas.iva import iva\n\n\ndef precio(x):\n    return x * 2 + iva(x)\n")),
            base.llamada("terminar", resumen="Añadido iva() en ventas."), base.APROBADO,
            base.llamada("editar", ruta="clientes/datos.py", buscar="return c.title()", reemplazar="return c.strip().title()"),
            base.llamada("terminar", resumen="nombre() quita espacios."), base.APROBADO]
        r = a.tarea("/grande cambia algo en todos los módulos")
        self.assertTrue(r.startswith(AVISO), r)
        self.assertIn("]\nModo grande terminado: 2 partes", r)
        self.assertEqual(r.count("[PELIGRO:"), 1, r)
        self.assertIn("util.py", r)
        self.assertIn("- Parte 1/2 Ventas: Añadido iva() en ventas.", r)
        self.assertIn("- Parte 2/2 Clientes: nombre() quita espacios.", r)
        self.assertIsNone(grande.INCOMPLETA.match(r))
        self.assertEqual([p["resumen"] for p in grande.cargar(a.h.dir_agente)["partes"]],
                         ["Añadido iva() en ventas.", "nombre() quita espacios."])
        segunda = next(m["content"] for p in base.LLMGrabador.recibido for m in p["mensajes"]
                       if str(m.get("content")).startswith("MODO GRANDE — PARTE 2/2"))
        self.assertIn("HECHO EN PARTES ANTERIORES:\n- Parte 1: Añadido iva() en ventas.", segunda)

    def test_modo_grande_con_errores_el_aviso_va_delante_y_sigue_incompleta(self):
        self._proyecto()
        base.escribir(self.dir, "util.py", BORRA)
        a = self.agente()
        a.h.verificacion["errores"] = 1
        parte = {"titulo": "Ventas", "resumen": "Hecho.", "commit": "", "pasos": 1, "segundos": 1, "estado": "hecha"}
        r = grande._final(a, {"tarea": "t", "git": "repo", "partes": [parte]})
        self.assertTrue(r.startswith(AVISO), r)
        self.assertIn("]\n[AVISO: la tarea termina SIN", r)
        self.assertTrue(grande.INCOMPLETA.match(r))

    def _cortada(self, *pasos) -> str:
        """Una tarea con borrado previo en la que el modelo responde los pasos dados (una excepción se lanza)."""
        self._proyecto()
        base.escribir(self.dir, "util.py", BORRA)
        a = self.agente()
        with mock.patch.object(a.llm, "chat", side_effect=list(pasos)):
            return a.tarea("revisa las ventas")

    def test_error_del_modelo_tras_actuar_lleva_el_aviso(self):
        r = self._cortada(sin_fin()[0], cliente.ErrorLLM("sin respuesta"))
        self.assertTrue(r.startswith(AVISO), r)
        self.assertIn("]\nError del modelo: sin respuesta", r)
        self.assertTrue(grande.INCOMPLETA.match(r))

    def test_error_del_modelo_sin_haber_actuado_no_lleva_aviso(self):
        self.assertEqual(self._cortada(cliente.ErrorLLM("sin respuesta")), "Error del modelo: sin respuesta")

    def test_detenido_por_repetir_lleva_el_aviso(self):
        r = self._cortada(*repetidas())
        self.assertTrue(r.startswith(AVISO), r)
        self.assertIn("]\nDetenido: el modelo repitió 'leer' 5 veces sin avanzar.", r)
        self.assertTrue(grande.INCOMPLETA.match(r))

    def test_sin_borrado_los_textos_no_cambian(self):
        self._proyecto()
        a = self.agente()
        base.LLMGrabador.respuestas = repetidas()
        r = a.tarea("revisa las ventas")  # sin borrado no hay bloque [PELIGRO]; solo el «qué quedó» de m4298+
        self.assertTrue(r.startswith("Detenido: el modelo repitió 'leer' 5 veces sin avanzar."), r)
        self.assertNotIn("[PELIGRO", r)
        with mock.patch.object(a.llm, "chat", side_effect=[sin_fin()[0], cliente.ErrorLLM("sin respuesta")]):
            r = a.tarea("revisa los clientes")
            self.assertTrue(r.startswith("Error del modelo: sin respuesta"), r)
            self.assertNotIn("[PELIGRO", r)

    def test_el_aviso_se_mira_despues_del_rescate(self):
        """El rescate puede devolver otra versión del código: el aviso habla de la que queda."""
        self._proyecto()
        a = self.agente()

        def rescate() -> str:
            (self.dir / "util.py").unlink()
            return "\nrestaurado"

        for tope, pasos, marca in ((2, sin_fin(), "Se alcanzó el máximo"), (9, repetidas(), "Detenido")):
            with self.subTest(marca):
                base.escribir(self.dir, "util.py", BORRA)
                a.cfg["max_pasos"] = tope
                base.LLMGrabador.respuestas = pasos
                with mock.patch.object(a, "_rescatar", side_effect=rescate):
                    r = a.tarea("revisa las ventas")
                self.assertTrue(r.startswith(marca), r)
                self.assertTrue(r.endswith("restaurado"), r)


if __name__ == "__main__":
    unittest.main()
