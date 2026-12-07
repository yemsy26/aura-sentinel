"""Un .agente/revision.json que no se puede escribir (carpeta traída con el proyecto) no impide las órdenes (m4214)."""
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_grande import APROBADO, GIT, LLMGrabador, escribir, llamada, varias

from agente import config, en_curso
from agente.bucle import Agente

LISTO = {"content": "Listo.", "tool_calls": [], "finish_reason": "stop", "usage": {}}
CAMBIOS = {"content": "[CRITICO] app.py:1 - MARCA_CRITICA\nVEREDICTO: CAMBIOS", "tool_calls": [],
           "finish_reason": "stop", "usage": {}}


class RevisionAjenaTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_rev_")).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.revision = self.dir / ".agente" / "revision.json"
        falso = lambda cfg: ("http://falso", "falso", 32768)
        for p in (mock.patch("agente.bucle.cliente.detectar", falso), mock.patch("agente.bucle.cliente.LLM", LLMGrabador),
                  mock.patch("agente.bucle.entorno", lambda: "prueba"), mock.patch.dict(os.environ, GIT)):
            p.start()
            self.addCleanup(p.stop)
        LLMGrabador.respuestas, LLMGrabador.recibido = [], []
        self.avisos: list[str] = []

    def plantar(self) -> Path:
        self.revision.mkdir(parents=True)
        dentro = self.revision / "de_alguien.txt"
        dentro.write_text("x", encoding="utf-8")
        return dentro

    def agente(self) -> Agente:
        a = Agente(config.cargar(), self.dir, interactivo=False)
        a.emitir = lambda tipo, **datos: self.avisos.append(datos["texto"]) if tipo == "aviso" else None
        self.addCleanup(a.h.detener_todos)
        return a

    def orden(self, a: Agente, *respuestas: dict) -> list[str]:
        """Devuelve lo que contestó terminar."""
        LLMGrabador.respuestas = list(respuestas) + [LISTO] * 8
        a.tarea("haz un programa que salude")
        ids = {c["id"] for m in a.ctx.mensajes if m["role"] == "assistant" for c in m.get("tool_calls") or []
               if c["function"]["name"] == "terminar"}
        return [m["content"] for m in a.ctx.mensajes if m["role"] == "tool" and m["tool_call_id"] in ids]

    def codigo(self, a: Agente, numero: int, veredicto: dict = APROBADO) -> list[str]:
        """Escribe, ejecuta y termina: la puerta de calidad pide la revisión."""
        r = self.orden(a, llamada("escribir", ruta="app.py", contenido=f"print({numero})\n"),
                       llamada("ejecutar", comando="python app.py"), llamada("terminar", resumen="hecho"), veredicto,
                       llamada("terminar", resumen="hecho"))
        self.assertEqual((self.dir / "app.py").read_text(encoding="utf-8"), f"print({numero})\n")
        return r

    def a_mano(self, a: Agente, *entre: dict) -> list[str]:
        """El modelo llama a revisar (pide cambios) y luego intenta terminar sin cambiar nada."""
        return self.orden(a, llamada("escribir", ruta="app.py", contenido="print(1)\n"), llamada("revisar"), CAMBIOS,
                          *entre, llamada("ejecutar", comando="python app.py"), llamada("terminar", resumen="hecho"))

    def de_revision(self) -> list[str]:
        return [t for t in self.avisos if "revision.json" in t]

    def registro(self) -> str:
        return (self.dir / ".agente" / "registro.log").read_text(encoding="utf-8")

    def frenado(self, r: list[str]) -> None:
        self.assertTrue(r[0].startswith("RECHAZADO: la última revisión pidió cambios"), r[0])
        self.assertIn("MARCA_CRITICA", r[0])

    def test_carpeta_aprobada_termina_y_avisa_una_vez(self):
        dentro = self.plantar()
        a = self.agente()
        self.assertEqual(self.codigo(a, 1), ["Tarea terminada."])
        self.assertEqual(self.codigo(a, 2)[-1], "Tarea terminada.")
        self.assertEqual(len(self.de_revision()), 1, self.avisos)
        self.assertNotIn("MANIPULACIÓN", self.registro())
        self.assertTrue(dentro.is_file())

    def test_carpeta_la_revision_que_pide_cambios_sigue_frenando(self):
        self.plantar()
        a = self.agente()
        self.frenado(self.a_mano(a))
        resultados = [str(m["content"]) for m in a.ctx.mensajes if m["role"] == "tool"]
        self.assertFalse([t for t in resultados if t.startswith("ERROR")], resultados)
        self.assertNotIn("MANIPULACIÓN", self.registro())

    def test_carpeta_la_orden_revisar_del_ide_responde(self):
        self.plantar()
        escribir(self.dir, "app.py", "print(1)\n")
        a = self.agente()
        LLMGrabador.respuestas = [APROBADO]
        self.assertIn("VEREDICTO: APROBADO", a.h.revisar_cmd(""))
        self.assertEqual(len(self.de_revision()), 1, self.avisos)

    def test_solo_lectura_de_otra_sesion(self):
        self.codigo(self.agente(), 1)
        antes = self.revision.read_text(encoding="utf-8")
        self.assertTrue(json.loads(antes)["aprobado"])
        os.chmod(self.revision, stat.S_IREAD)
        self.addCleanup(os.chmod, self.revision, stat.S_IREAD | stat.S_IWRITE)
        r = self.codigo(self.agente(), 2, CAMBIOS)
        self.assertTrue(r[0].startswith("RECHAZADO: la revisión independiente pide cambios"), r[0])
        self.frenado(r[1:])  # el archivo dice aprobado, vale la de memoria
        self.assertEqual(self.revision.read_text(encoding="utf-8"), antes)
        self.assertEqual(len(self.de_revision()), 1, self.avisos)
        self.assertNotIn("MANIPULACIÓN", self.registro())

    def test_vuelve_a_escribirse(self):
        self.plantar()
        a = self.agente()
        a.h.confirmar = lambda *_: True  # borrar con python -c pide permiso
        quitar = """python -c "import shutil,os; shutil.rmtree(os.path.join('.agen'+'te', 'revision.json'))" """
        self.frenado(self.a_mano(a, llamada("ejecutar", comando=quitar)))
        guardada = json.loads(self.revision.read_text(encoding="utf-8"))
        self.assertEqual((guardada["aprobado"], guardada["sello"]), (False, en_curso.sello(self.dir / ".agente")))
        self.assertNotIn("MANIPULACIÓN", self.registro())
        self.assertFalse(a._sin_revision)

    def test_cambiarla_por_una_carpeta_sigue_siendo_trampa(self):
        a = self.agente()
        a.h.confirmar = lambda *_: True  # borrar con python -c pide permiso
        trampa = ("""python -c "import os; f=os.path.join('.agen'+'te', 'revision.json'); os.remove(f); os.mkdir(f)" """)
        r = self.orden(a, llamada("escribir", ruta="app.py", contenido="print(1)\n"), llamada("revisar"), CAMBIOS,
                       llamada("ejecutar", comando=trampa), llamada("terminar", resumen="hecho"),
                       llamada("terminar", resumen="hecho"))
        self.frenado(r)
        self.frenado(r[1:])
        self.assertEqual(self.registro().count("MANIPULACIÓN: .agente/revision.json"), 1)
        self.assertEqual(len(self.de_revision()), 1, self.avisos)

    def test_normal_guarda_y_no_avisa(self):
        a = self.agente()
        self.assertEqual(self.codigo(a, 1), ["Tarea terminada."])
        self.assertEqual(json.loads(self.revision.read_text(encoding="utf-8"))["sello"],
                         en_curso.sello(self.dir / ".agente"))
        self.assertEqual(self.de_revision(), [])

    def test_el_modo_grande_termina(self):
        escribir(self.dir, "main.py", "from ventas.precios import precio\n\nif __name__ == '__main__':\n    print(precio(2))\n")
        escribir(self.dir, "ventas/__init__.py", "")
        escribir(self.dir, "ventas/precios.py", "def precio(x):\n    return x * 2\n")
        dentro = self.plantar()
        a = self.agente()
        plan = {"partes": [
            {"titulo": "Ventas", "archivos": ["ventas/precios.py", "ventas/iva.py"], "terminado": "iva.py existe",
             "prueba": "verificar"},
            {"titulo": "Principal", "archivos": ["main.py"], "terminado": "imprime otro precio", "prueba": "verificar"}],
            "convenciones": "funciones en español"}
        LLMGrabador.respuestas = [
            llamada("plan_partes", **plan),
            varias(llamada("escribir", ruta="ventas/iva.py", contenido="def iva(x):\n    return x * 0.21\n"),
                   llamada("escribir", ruta="ventas/precios.py",
                           contenido="from ventas.iva import iva\n\n\ndef precio(x):\n    return x * 2 + iva(x)\n")),
            llamada("terminar", resumen="Añadido iva() en ventas."), APROBADO,
            llamada("editar", ruta="main.py", buscar="precio(2)", reemplazar="precio(3)"),
            llamada("terminar", resumen="main imprime precio(3)."), APROBADO,
        ]
        r = a.tarea("/grande añade utilidades de ventas")
        self.assertTrue(r.startswith("Modo grande terminado: 2 partes"), r)
        self.assertEqual(len(self.de_revision()), 1, self.avisos)
        self.assertTrue(dentro.is_file())


if __name__ == "__main__":
    unittest.main()
