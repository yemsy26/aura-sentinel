"""Un grande.json, grande.tmp o grande_anterior.json que no se puede escribir (carpeta o solo lectura) no corta las
órdenes ni el modo grande: lo que no cabe en disco vale mientras Aura siga abierta (m4214)."""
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

from test_agente import borrar, sin_lecciones_reales
from test_grande import APROBADO, GIT, LLMGrabador, escribir, llamada

from agente import config, grande
from agente.bucle import Agente

setUpModule = sin_lecciones_reales

NADA = {"content": "Hola.", "tool_calls": [], "finish_reason": "stop", "usage": {}}
PARTE = {"titulo": "Ventas", "archivos": ["ventas/precios.py"], "terminado": "t", "prueba": "verificar"}
GRANDE = "/grande cambia algo en todos los módulos"


def hacer_parte() -> list[dict]:
    return [llamada("editar", ruta="ventas/precios.py", buscar="x * 2", reemplazar="x * 3"),
            llamada("terminar", resumen="precio listo."), APROBADO]


def plan_y_parte() -> list[dict]:
    return [llamada("plan_partes", partes=[PARTE]), *hacer_parte()]


def estado(modo: str = "en_curso", tarea: str = "TAREA VIEJA") -> dict:
    parte = {**PARTE, "estado": "pendiente", "intentos": 0, "pasos": 0, "segundos": 0, "resumen": "", "commit": "",
             "motivo": ""}
    return {"version": 1, "estado": modo, "tarea": tarea, "convenciones": "", "git": "sin git: prueba",
            "errores_previos": [], "partes": [parte]}


class GrandeEstadoTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_gre_")).resolve()
        self.addCleanup(borrar, self.dir)
        escribir(self.dir, "ventas/__init__.py", "")
        escribir(self.dir, "ventas/precios.py", "def precio(x):\n    return x * 2\n\n\nprint(precio(1))\n")
        self.agente_dir = self.dir / ".agente"
        self.json = self.agente_dir / "grande.json"
        self.tmp = self.agente_dir / "grande.tmp"
        self.anterior = self.agente_dir / "grande_anterior.json"
        for memoria in (grande._sin_guardar, grande._avisado):
            memoria.clear()
            self.addCleanup(memoria.clear)
        falso = lambda cfg: ("http://falso", "falso", 32768)
        for p in (mock.patch("agente.bucle.cliente.detectar", falso), mock.patch("agente.bucle.cliente.LLM", LLMGrabador),
                  mock.patch("agente.bucle.entorno", lambda: "prueba"), mock.patch.dict(os.environ, GIT)):
            p.start()
            self.addCleanup(p.stop)
        LLMGrabador.respuestas, LLMGrabador.recibido = [], []
        self.avisos: list[str] = []

    def agente(self) -> Agente:
        a = Agente(config.cargar(), self.dir, interactivo=False)
        a.emitir = lambda tipo, **datos: self.avisos.append(datos["texto"]) if tipo == "aviso" else None
        a._decir = lambda texto: None
        self.addCleanup(a.h.detener_todos)
        return a

    def orden(self, a: Agente, guion: list[dict], texto: str) -> str:
        LLMGrabador.respuestas, LLMGrabador.recibido = list(guion) + [NADA] * 8, []
        return a.tarea(texto)

    def no_escribo(self, nombre: str = "grande.json") -> list[str]:
        return [t for t in self.avisos if t.startswith(f"No puedo escribir .agente/{nombre} ")]

    def carpeta(self, ruta: Path) -> None:
        escribir(ruta, "de_alguien.txt", "x")

    def intacta(self, ruta: Path) -> None:
        self.assertEqual([p.name for p in ruta.iterdir()], ["de_alguien.txt"])

    def terminado_sin_guardar(self, r: str) -> None:
        self.assertTrue(r.startswith("Modo grande terminado: 1 partes"), r)
        self.assertNotIn("grande.json", r)  # no se dice que quedó donde no se pudo escribir
        self.assertEqual(len(self.no_escribo()), 1, self.avisos)
        self.assertEqual(grande.cargar(self.agente_dir)["estado"], "terminado")

    def test_una_carpeta_llamada_grande_json_se_queda(self):
        self.carpeta(self.json)
        a = self.agente()
        self.assertEqual(self.orden(a, [NADA], "di hola"), "Hola.")
        self.terminado_sin_guardar(self.orden(a, plan_y_parte(), GRANDE))
        self.intacta(self.json)
        self.assertFalse(self.tmp.exists())
        self.assertFalse(self.anterior.exists())

    def test_otro_modo_grande_con_el_mismo_fallo_no_repite_el_aviso(self):
        self.carpeta(self.json)
        a = self.agente()
        self.terminado_sin_guardar(self.orden(a, plan_y_parte(), GRANDE))
        escribir(self.dir, "ventas/precios.py", "def precio(x):\n    return x * 2\n\n\nprint(precio(1))\n")
        self.terminado_sin_guardar(self.orden(a, plan_y_parte(), GRANDE))

    def test_una_carpeta_llamada_grande_tmp_no_corta_el_modo_grande(self):
        self.carpeta(self.tmp)
        self.terminado_sin_guardar(self.orden(self.agente(), plan_y_parte(), GRANDE))
        self.intacta(self.tmp)
        self.assertFalse(self.json.exists())

    def test_grande_anterior_que_no_se_puede_escribir(self):
        for caso in ("carpeta", "solo lectura"):
            with self.subTest(caso):
                shutil.rmtree(self.agente_dir, ignore_errors=True)
                escribir(self.dir, "ventas/precios.py", "def precio(x):\n    return x * 2\n\n\nprint(precio(1))\n")
                self.avisos.clear()
                grande.guardar(self.agente_dir, estado("terminado"))
                if caso == "carpeta":
                    self.carpeta(self.anterior)
                else:
                    escribir(self.agente_dir, "grande_anterior.json", "viejo")
                    os.chmod(self.anterior, stat.S_IREAD)
                r = self.orden(self.agente(), plan_y_parte(), GRANDE)
                self.assertTrue(r.startswith("Modo grande terminado: 1 partes"), r)
                self.assertIn("Detalle en .agente/grande.json.", r)
                self.assertEqual(len(self.no_escribo("grande_anterior.json")), 1, self.avisos)
                self.assertEqual(self.no_escribo(), [])
                if caso == "carpeta":
                    self.intacta(self.anterior)
                else:
                    self.assertEqual(self.anterior.read_text(encoding="utf-8"), "viejo")
                    os.chmod(self.anterior, stat.S_IREAD | stat.S_IWRITE)

    def test_solo_lectura_las_ordenes_siguen_con_un_solo_aviso(self):
        grande.guardar(self.agente_dir, estado())
        os.chmod(self.json, stat.S_IREAD)
        a = self.agente()
        self.assertEqual(self.orden(a, [NADA], "di hola"), "Hola.")
        self.assertEqual(self.orden(a, [NADA], "di adiós"), "Hola.")
        self.assertEqual(grande.cargar(self.agente_dir)["estado"], "aparcado")  # manda lo de memoria
        r = self.orden(a, hacer_parte(), "continúa el modo grande")
        self.terminado_sin_guardar(r)
        self.assertFalse(self.tmp.exists())

    def test_detenido_solo_en_memoria_se_reanuda_con_continua(self):
        self.carpeta(self.tmp)
        a = self.agente()
        pasos, a.cfg["max_pasos"] = a.cfg["max_pasos"], 2
        sin_fin = [llamada("leer", ruta="ventas/precios.py"), llamada("leer", ruta="ventas/precios.py", desde=2)]
        r = self.orden(a, [llamada("plan_partes", partes=[PARTE]), *sin_fin, *sin_fin], GRANDE)
        self.assertTrue(r.startswith("Detenido: la parte 1/1 (Ventas)"), r)
        self.assertIn("solo está en memoria", r)
        self.assertNotIn("queda en .agente/grande.json", r)
        a.cfg["max_pasos"] = pasos
        r = self.orden(a, hacer_parte(), "continúa")
        self.assertTrue(LLMGrabador.recibido[0]["mensajes"][1]["content"].startswith("MODO GRANDE — PARTE 1/1"))
        self.terminado_sin_guardar(r)

    def test_un_plan_nuevo_que_no_sale_no_resucita_el_anterior(self):
        grande.guardar(self.agente_dir, estado())
        self.carpeta(self.tmp)
        a = self.agente()
        self.orden(a, [NADA], "di hola")  # aparcado solo en memoria
        r = self.orden(a, [NADA] * grande.PASOS_PLAN, GRANDE)
        self.assertTrue(r.startswith("Detenido: el modelo no entregó un plan"), r)
        self.assertIsNone(grande.cargar(self.agente_dir))

    def test_si_no_se_puede_ni_mover_ni_borrar_lo_viejo_ya_no_manda(self):
        grande.guardar(self.agente_dir, estado())
        fallo = mock.Mock(side_effect=PermissionError)
        with mock.patch("pathlib.Path.replace", fallo), mock.patch("pathlib.Path.unlink", fallo):
            grande._archivar(self.agente_dir, self.avisos.append)
        self.assertTrue(self.json.is_file())
        self.assertIsNone(grande.cargar(self.agente_dir))
        self.assertEqual(len(self.no_escribo("grande_anterior.json")), 1, self.avisos)

    def test_cuando_vuelve_a_poder_escribirse_manda_el_disco(self):
        d = self.agente_dir
        self.carpeta(self.tmp)
        self.assertFalse(grande.guardar(d, estado(tarea="UNO"), self.avisos.append))
        self.assertFalse(grande.guardar(d, estado(tarea="DOS"), self.avisos.append))
        self.assertEqual(len(self.no_escribo()), 1, self.avisos)
        self.assertEqual(grande.cargar(d)["tarea"], "DOS")
        shutil.rmtree(self.tmp)
        self.assertTrue(grande.guardar(d, estado(tarea="TRES"), self.avisos.append))
        self.assertNotIn(d, grande._sin_guardar)
        self.assertEqual(grande.cargar(d)["tarea"], "TRES")
        grande._archivar(d, self.avisos.append)  # con archivos sanos se mueve, como siempre
        self.assertTrue(self.anterior.is_file())
        self.assertFalse(self.json.exists())
        self.assertEqual(len(self.avisos), 1, self.avisos)
        self.carpeta(self.tmp)  # un fallo nuevo, después de escribir bien, se vuelve a decir
        self.assertFalse(grande.guardar(d, estado(tarea="CUATRO"), self.avisos.append))
        self.assertEqual(len(self.no_escribo()), 2, self.avisos)


if __name__ == "__main__":
    unittest.main()
