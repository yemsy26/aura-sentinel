"""Un .agente/plan.md que no se puede escribir (carpeta o solo lectura) no deja sin plan ni bloquea órdenes (m4214)."""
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
from agente.herramientas import Herramientas

LISTO = {"content": "Listo.", "tool_calls": [], "finish_reason": "stop", "usage": {}}
HAZ = "haz un programa que salude"


def codigo(texto: str) -> list[dict]:
    return [llamada("escribir", ruta="app.py", contenido="print(1)\n"), llamada("ejecutar", comando="python app.py"),
            llamada("terminar", resumen=texto), APROBADO]


def con_plan(texto: str) -> list[dict]:
    return [llamada("plan", pasos=[f"escribir {texto}"]), llamada("paso_hecho", numero=1), *codigo(texto)]


class PlanCarpetaTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_plc_")).resolve()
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
        self.resultados: list[tuple[str, str]] = []

    def agente(self) -> Agente:
        a = Agente(config.cargar(), self.dir, interactivo=False)
        a.emitir = lambda tipo, **datos: self.avisos.append(datos["texto"]) if tipo == "aviso" else None
        a._decir = lambda texto: None
        mostrar = a._mostrar
        a._mostrar = lambda paso, nombre, args, res: (self.resultados.append((nombre, res)),
                                                      mostrar(paso, nombre, args, res))
        self.addCleanup(a.h.detener_todos)
        return a

    def orden(self, a: Agente, guion: list[dict], texto: str = HAZ) -> str:
        self.resultados.clear()
        LLMGrabador.respuestas = list(guion) + [LISTO] * 8
        return re.sub(r"\[CAMBIOS EN EL PROYECTO[^\n]*\]\n", "", a.tarea(texto))

    def de(self, herramienta: str) -> str:
        return "\n".join(res for nombre, res in self.resultados if nombre == herramienta)

    def del_plan(self) -> list[str]:
        return [t for t in self.avisos if ".agente/plan.md" in t]

    def plantar_carpeta(self) -> Path:
        if self.plan.is_file():
            self.plan.unlink()
        self.plan.mkdir(parents=True)
        dentro = self.plan / "de_alguien.txt"
        dentro.write_text("x", encoding="utf-8")
        return dentro

    def solo_lectura(self) -> None:
        os.chmod(self.plan, stat.S_IREAD)
        for ruta in (self.plan, self.anterior):  # al archivarse, la marca viaja a plan_anterior.md
            self.addCleanup(lambda r=ruta: r.is_file() and os.chmod(r, stat.S_IREAD | stat.S_IWRITE))

    def pendiente_de_otra_sesion(self) -> None:
        Herramientas(self.dir).escribir_plan(["- [ ] 1. paso viejo"])
        self.solo_lectura()

    def test_carpeta_el_plan_funciona_en_memoria(self):
        dentro = self.plantar_carpeta()
        self.anterior.write_text("de antes", encoding="utf-8")
        a = self.agente()
        # el primer terminar pasa por el revisor (APROBADO) y después se rechaza por el paso 2
        guion = [llamada("plan", pasos=["escribir", "anotar"]), llamada("paso_hecho", numero=1), *codigo("primero"),
                 llamada("paso_hecho", numero=2), llamada("terminar", resumen="primero")]
        self.assertEqual(self.orden(a, guion), "primero")
        self.assertIn("Plan guardado (2 pasos)", self.de("plan"))
        self.assertIn("Paso 2 marcado", self.de("paso_hecho"))
        self.assertIn("RECHAZADO", self.de("terminar"))  # el paso sin marcar sigue frenando
        self.assertEqual(self.orden(a, con_plan("segundo")), "segundo")
        self.assertEqual(self.orden(a, codigo("tercero")), "tercero")
        self.assertEqual(len(self.del_plan()), 1, self.avisos)
        self.assertTrue(dentro.is_file())
        self.assertEqual(self.anterior.read_text(encoding="utf-8"), "de antes")

    def test_solo_lectura_el_paso_pendiente_se_puede_marcar(self):
        self.pendiente_de_otra_sesion()
        a = self.agente()
        self.assertEqual(self.orden(a, [llamada("paso_hecho", numero=1), *codigo("primero")]), "primero")
        self.assertIn("Paso 1 marcado", self.de("paso_hecho"))
        self.assertEqual(self.orden(a, codigo("segundo")), "segundo")
        self.assertEqual(a.h.plan_texto(), "")

    def test_solo_lectura_manda_el_plan_nuevo(self):
        self.pendiente_de_otra_sesion()
        a = self.agente()
        self.assertEqual(self.orden(a, con_plan("nuevo")), "nuevo")
        self.assertNotIn("paso viejo", self.de("plan") + self.de("paso_hecho"))
        self.assertEqual(self.orden(a, codigo("segundo")), "segundo")
        self.assertEqual(len(self.del_plan()), 1, self.avisos)

    def test_ni_mover_ni_borrar_lo_viejo_no_vuelve(self):
        self.pendiente_de_otra_sesion()
        self.anterior.mkdir()
        a = self.agente()
        self.assertEqual(self.orden(a, con_plan("nuevo")), "nuevo")
        self.assertEqual(a.h.plan_texto(), "")
        self.assertEqual(self.orden(a, codigo("segundo")), "segundo")
        # y la lista de partes del modo grande, que solo está en memoria, tampoco frena la orden siguiente
        self.detener(a)
        self.assertEqual(self.orden(a, codigo("corriente")), "corriente")
        self.assertEqual(a.h.plan_texto(), "")

    def test_vuelve_al_archivo_y_vuelve_a_avisar(self):
        self.plantar_carpeta()
        a = self.agente()
        self.orden(a, con_plan("primero"))
        shutil.rmtree(self.plan)
        self.orden(a, con_plan("segundo"))
        self.assertIn("- [x] 1. escribir segundo", self.anterior.read_text(encoding="utf-8"))
        self.assertEqual(len(self.del_plan()), 1, self.avisos)
        self.plantar_carpeta()
        self.orden(a, con_plan("tercero"))
        self.assertEqual(len(self.del_plan()), 2, self.avisos)

    def test_normal_sellado_archivado_y_sin_aviso(self):
        self.assertEqual(self.orden(self.agente(), con_plan("primero")), "primero")
        guardado = self.anterior.read_text(encoding="utf-8")
        self.assertIn("<!-- sello ", guardado)
        self.assertIn("- [x] 1. escribir primero", guardado)
        self.assertFalse(self.plan.exists())
        self.assertEqual(self.del_plan(), [])

    def detener(self, a: Agente) -> None:
        """Modo grande de una parte que no termina en dos intentos: deja la lista de partes como plan."""
        escribir(self.dir, "main.py", "from ventas.precios import precio\n\nif __name__ == '__main__':\n    print(precio(2))\n")
        escribir(self.dir, "ventas/__init__.py", "")
        escribir(self.dir, "ventas/precios.py", "def precio(x):\n    return x * 2\n")
        antes, a.cfg["max_pasos"] = a.cfg["max_pasos"], 2
        parte = {"titulo": "Ventas", "archivos": ["ventas/precios.py"], "terminado": "t", "prueba": "verificar"}
        sin_fin = [llamada("leer", ruta="ventas/precios.py"), llamada("leer", ruta="ventas/precios.py", desde=2)]
        r = self.orden(a, [llamada("plan_partes", partes=[parte]), *sin_fin, *sin_fin],
                       "/grande cambia algo en todos los módulos")
        a.cfg["max_pasos"] = antes
        self.assertTrue(r.startswith("Detenido: la parte 1/1"), r)
        self.assertIn(". Parte: Ventas", a.h.plan_texto())

    def continuar(self) -> None:
        r = self.orden(self.agente(), [llamada("editar", ruta="ventas/precios.py", buscar="x * 2", reemplazar="x * 3"),
                                       llamada("terminar", resumen="Ventas listo."), APROBADO], "continúa")
        self.assertTrue(r.startswith("Modo grande terminado"), r)
        self.assertEqual(grande.cargar(self.dir / ".agente")["estado"], "terminado")

    def corriente(self) -> None:
        a = self.agente()
        self.assertEqual(self.orden(a, codigo("corriente")), "corriente")
        self.assertEqual(grande.cargar(self.dir / ".agente")["estado"], "aparcado")
        self.assertEqual(a.h.plan_texto(), "")

    def test_grande_con_carpeta_desde_antes_continua(self):
        dentro = self.plantar_carpeta()
        self.detener(self.agente())
        self.continuar()
        self.assertTrue(dentro.is_file())

    def test_grande_con_carpeta_desde_antes_orden_corriente_en_la_misma_sesion(self):
        dentro = self.plantar_carpeta()
        a = self.agente()
        self.detener(a)
        self.assertEqual(self.orden(a, codigo("corriente")), "corriente")
        self.assertEqual(a.h.plan_texto(), "")
        self.assertTrue(dentro.is_file())

    def test_grande_con_carpeta_despues_continua(self):
        self.detener(self.agente())
        dentro = self.plantar_carpeta()
        self.continuar()
        self.assertTrue(dentro.is_file())

    def test_grande_con_carpeta_despues_orden_corriente(self):
        self.detener(self.agente())
        dentro = self.plantar_carpeta()
        self.corriente()
        self.assertTrue(dentro.is_file())

    def test_grande_con_solo_lectura_despues_continua(self):
        self.detener(self.agente())
        self.solo_lectura()
        self.continuar()

    def test_grande_con_solo_lectura_despues_orden_corriente(self):
        self.detener(self.agente())
        self.solo_lectura()
        self.corriente()


if __name__ == "__main__":
    unittest.main()
