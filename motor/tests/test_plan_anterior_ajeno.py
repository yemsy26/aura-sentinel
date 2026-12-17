"""Un .agente/plan_anterior.md que no se puede escribir (carpeta traída con el proyecto) no impide las órdenes (m4214)."""
import os
import re
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_grande import APROBADO, GIT, LLMGrabador, escribir, llamada

from agente import config, grande
from agente.bucle import Agente

LISTO = {"content": "Listo.", "tool_calls": [], "finish_reason": "stop", "usage": {}}
HAZ = "haz un programa que salude"


def sin_bloque(t: str) -> str:
    """El cierre antepone el bloque de cambios medido por el motor; estos tests miran lo demás."""
    return re.sub(r"\[CAMBIOS EN EL PROYECTO[^\n]*\]\n", "", t)


class PlanAnteriorAjenoTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_pla_")).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.plan = self.dir / ".agente" / "plan.md"
        self.anterior = self.dir / ".agente" / "plan_anterior.md"
        falso = lambda cfg: ("http://falso", "falso", 32768)
        for p in (mock.patch("agente.bucle.cliente.detectar", falso), mock.patch("agente.bucle.cliente.LLM", LLMGrabador),
                  mock.patch("agente.bucle.entorno", lambda: "prueba"), mock.patch.dict(os.environ, GIT)):
            p.start()
            self.addCleanup(p.stop)
        LLMGrabador.respuestas, LLMGrabador.recibido = [], []
        self.avisos: list[str] = []

    def plantar(self) -> Path:
        self.anterior.mkdir(parents=True)
        dentro = self.anterior / "de_alguien.txt"
        dentro.write_text("x", encoding="utf-8")
        return dentro

    def agente(self) -> Agente:
        a = Agente(config.cargar(), self.dir, interactivo=False)
        a.emitir = lambda tipo, **datos: self.avisos.append(datos["texto"]) if tipo == "aviso" else None
        a._decir = lambda texto: None
        self.addCleanup(a.h.detener_todos)
        return a

    def codigo(self, a: Agente, texto: str, *antes: dict) -> str:
        LLMGrabador.respuestas = [*antes, llamada("escribir", ruta="app.py", contenido="print(1)\n"),
                                  llamada("ejecutar", comando="python app.py"), llamada("terminar", resumen=texto),
                                  APROBADO] + [LISTO] * 8
        return sin_bloque(a.tarea(HAZ))

    def con_plan(self, a: Agente, texto: str) -> str:
        return self.codigo(a, texto, llamada("plan", pasos=[f"escribir {texto}"]), llamada("paso_hecho", numero=1))

    def del_plan(self) -> list[str]:
        return [t for t in self.avisos if "plan_anterior.md" in t]

    def test_carpeta_las_ordenes_terminan_y_avisa_una_vez(self):
        dentro = self.plantar()
        a = self.agente()
        for texto in ("primero", "segundo"):
            self.assertEqual(self.con_plan(a, texto), texto)
            self.assertFalse(self.plan.exists())
        self.assertEqual(self.codigo(a, "tercero"), "tercero")
        self.assertEqual(len(self.del_plan()), 1, self.avisos)
        self.assertTrue(dentro.is_file())

    def test_solo_lectura_de_otra_sesion(self):
        self.con_plan(self.agente(), "primero")
        antes = self.anterior.read_text(encoding="utf-8")
        os.chmod(self.anterior, stat.S_IREAD)
        self.addCleanup(os.chmod, self.anterior, stat.S_IREAD | stat.S_IWRITE)
        a = self.agente()
        for texto in ("segundo", "tercero"):
            self.assertEqual(self.con_plan(a, texto), texto)
            self.assertFalse(self.plan.exists())
        self.assertEqual(self.anterior.read_text(encoding="utf-8"), antes)
        self.assertEqual(len(self.del_plan()), 1, self.avisos)

    def test_vuelve_a_archivarse_y_vuelve_a_avisar(self):
        self.plantar()
        a = self.agente()
        self.con_plan(a, "primero")
        shutil.rmtree(self.anterior)
        self.con_plan(a, "segundo")
        self.assertIn("escribir segundo", self.anterior.read_text(encoding="utf-8"))
        self.assertEqual(len(self.del_plan()), 1, self.avisos)
        self.anterior.unlink()
        self.plantar()
        self.con_plan(a, "tercero")
        self.assertEqual(len(self.del_plan()), 2, self.avisos)

    def test_normal_archiva_y_no_avisa(self):
        a = self.agente()
        self.assertEqual(self.con_plan(a, "primero"), "primero")
        self.assertEqual(self.con_plan(a, "segundo"), "segundo")
        self.assertFalse(self.plan.exists())
        self.assertIn("escribir segundo", self.anterior.read_text(encoding="utf-8"))
        self.assertEqual(self.del_plan(), [])

    def detener(self) -> None:
        """Modo grande de una parte que no termina en dos intentos: deja plan.md con la lista de partes."""
        escribir(self.dir, "main.py", "from ventas.precios import precio\n\nif __name__ == '__main__':\n    print(precio(2))\n")
        escribir(self.dir, "ventas/__init__.py", "")
        escribir(self.dir, "ventas/precios.py", "def precio(x):\n    return x * 2\n")
        a = self.agente()
        a.cfg["max_pasos"] = 2
        parte = {"titulo": "Ventas", "archivos": ["ventas/precios.py"], "terminado": "t", "prueba": "verificar"}
        sin_fin = [llamada("leer", ruta="ventas/precios.py"), llamada("leer", ruta="ventas/precios.py", desde=2)]
        LLMGrabador.respuestas = [llamada("plan_partes", partes=[parte]), *sin_fin, *sin_fin] + [LISTO] * 8
        r = sin_bloque(a.tarea("/grande cambia algo en todos los módulos"))
        self.assertTrue(r.startswith("Detenido: la parte 1/1"), r)
        self.assertIn(". Parte: Ventas", self.plan.read_text(encoding="utf-8"))

    def continuar(self) -> str:
        LLMGrabador.respuestas = [llamada("editar", ruta="ventas/precios.py", buscar="x * 2", reemplazar="x * 3"),
                                  llamada("terminar", resumen="Ventas listo."), APROBADO] + [LISTO] * 8
        return sin_bloque(self.agente().tarea("continúa"))

    def test_grande_continua_y_termina(self):
        dentro = self.plantar()
        self.detener()
        r = self.continuar()
        self.assertTrue(r.startswith("Modo grande terminado"), r)
        self.assertEqual(grande.cargar(self.dir / ".agente")["estado"], "terminado")
        self.assertFalse(self.plan.exists())
        self.assertTrue(dentro.is_file())

    def test_grande_aparcado_la_orden_corriente_hace_su_trabajo(self):
        dentro = self.plantar()
        self.detener()
        self.avisos.clear()
        a = self.agente()
        self.assertEqual(self.codigo(a, "corriente"), "corriente")
        self.assertEqual(grande.cargar(self.dir / ".agente")["estado"], "aparcado")
        self.assertFalse(self.plan.exists())
        self.assertEqual(len(self.del_plan()), 1, self.avisos)
        self.assertEqual(self.codigo(a, "siguiente"), "siguiente")
        self.assertTrue(dentro.is_file())

    def test_grande_normal_archiva_y_no_avisa(self):
        self.detener()
        self.assertEqual(self.codigo(self.agente(), "corriente"), "corriente")
        self.assertIn(". Parte: Ventas", self.anterior.read_text(encoding="utf-8"))
        self.assertFalse(self.plan.exists())
        self.assertEqual(self.del_plan(), [])


if __name__ == "__main__":
    unittest.main()
