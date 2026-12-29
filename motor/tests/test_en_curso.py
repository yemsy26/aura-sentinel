"""«continúa» no sustituye la tarea en curso (m4213): la revisión, el resumen, la compactación y un agente recién arrancado
siguen teniendo lo que el usuario pidió y los archivos que hay que entregar."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agente import llamada, sin_lecciones_reales
from test_terminar_revision import APROBADO, FIN

from agente import config, grande

setUpModule = sin_lecciones_reales
MANDATO = "Haz un inventario para mi ferretería y entrega main.py y informe.md con lo que hiciste."
PEDIDOS = {"main.py", "informe.md"}


class LLMGuion:
    respuestas: ClassVar[list] = []
    recibido: ClassVar[list] = []

    def __init__(self, base, modelo, contexto, cfg):
        self.contexto, self.modelo = contexto, modelo

    def chat(self, mensajes, herramientas, max_tokens, razonar, al_progreso=None):
        LLMGuion.recibido.append([dict(m) for m in mensajes])
        return LLMGuion.respuestas.pop(0) if LLMGuion.respuestas else FIN


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_en_curso_"))
        falso = lambda cfg: ("http://falso", "falso", 32768)
        parches = [mock.patch("agente.bucle.cliente.detectar", falso), mock.patch("agente.bucle.cliente.LLM", LLMGuion),
                   mock.patch("agente.bucle.entorno", lambda: "prueba")]
        for p in parches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.dir, True)
        LLMGuion.respuestas, LLMGuion.recibido = [], []

    def agente(self, carpeta: Path | None = None):
        from agente.bucle import Agente
        a = Agente(config.cargar(), carpeta or self.dir, interactivo=False)
        a.cfg = dict(a.cfg, max_pasos=8)
        self.addCleanup(a.cerrar)
        return a

    def pedir(self, a, texto: str, *respuestas: dict) -> str:
        LLMGuion.respuestas, LLMGuion.recibido = list(respuestas), []
        return a.tarea(texto)

    def al_modelo(self) -> str:
        """Lo que lee el modelo en la primera petición, sin el prompt de sistema."""
        return "\n".join(m.get("content") or "" for m in LLMGuion.recibido[0][1:])


class MismoProceso(Base):
    def test_continuar_conserva_la_tarea_y_lo_que_hay_que_entregar(self):
        a = self.agente()
        self.pedir(a, MANDATO, FIN)
        self.pedir(a, "continúa", FIN)
        self.assertEqual(a.ctx.tarea, MANDATO)
        self.assertEqual(a.ctx.anadidos, [])
        self.assertEqual(a.requeridos, PEDIDOS)

    def test_revisor_resumen_y_compactacion_reciben_el_mandato_y_lo_anadido(self):
        a = self.agente()
        self.pedir(a, MANDATO, FIN)
        anadido = "continúa, pero guarda los productos en SQLite"
        self.pedir(a, anadido, llamada("escribir", ruta="main.py", contenido="print('uno')\n"),
                   llamada("escribir", ruta="informe.md", contenido="# informe\n"),
                   llamada("terminar", resumen="Listo."), APROBADO)
        peticiones = [m[-1]["content"] for m in LLMGuion.recibido if "PETICIÓN DEL USUARIO" in m[-1]["content"]]
        self.assertEqual(len(peticiones), 1)
        for texto in (peticiones[0], (self.dir / ".agente" / "resumen.md").read_text(encoding="utf-8")):
            self.assertIn(MANDATO, texto)
            self.assertIn(f"DESPUÉS EL USUARIO AÑADIÓ: {anadido}", texto)
        a.ctx._resumir(a.llm, "")
        self.assertIn(f"TAREA: {MANDATO}", a.ctx.mensajes[1]["content"])
        self.assertIn(anadido, a.ctx.mensajes[1]["content"])

    def test_lo_anadido_llega_al_revisor_con_un_mandato_largo(self):
        a = self.agente()
        self.pedir(a, "Haz un programa. " + "x" * 3100, FIN)
        self.pedir(a, "continúa y añade un botón para salir", FIN)
        LLMGuion.recibido = []
        a.llm.chat = mock.Mock(return_value=APROBADO)
        (self.dir / "main.py").write_text("print(1)\n", encoding="utf-8")
        a._revisar()
        peticion = a.llm.chat.call_args.args[0][1]["content"]
        self.assertIn("Haz un programa. xxx", peticion)
        self.assertIn("añade un botón para salir", peticion)

    def test_lo_que_anota_el_agente_no_se_vuelve_peticion_del_usuario(self):
        a = self.agente()
        self.pedir(a, MANDATO, FIN)
        a.llm.chat = mock.Mock(return_value=APROBADO)
        (self.dir / "main.py").write_text("print(1)\n", encoding="utf-8")
        a._revisar("El empleado no puede ver las cuotas", "seguridad de roles", "mira la pantalla de cobros")
        texto = a.llm.chat.call_args.args[0][1]["content"]
        peticion, notas = texto.split("FÍJATE ESPECIALMENTE EN", 1)
        self.assertIn(MANDATO, peticion)
        self.assertIn("EL USUARIO PIDE REVISAR: mira la pantalla de cobros", peticion)
        self.assertNotIn("El empleado no puede ver las cuotas", peticion)
        self.assertIn("NO son requisitos del usuario", notas)
        self.assertIn("El empleado no puede ver las cuotas\nseguridad de roles", notas)

    def test_una_orden_nueva_sustituye_la_tarea(self):
        a = self.agente()
        self.pedir(a, MANDATO, FIN)
        for orden in ("Segundo, crea notas.txt", "Seguridad: revisa login.py", "Terminal de ventas en caja.py",
                      "Resume LEEME.md en corto.txt", "Continuidad del negocio en plan.txt"):
            with self.subTest(orden=orden):
                self.pedir(a, orden, FIN)
                self.assertEqual(a.ctx.tarea, orden)
                self.assertEqual(len(a.requeridos - PEDIDOS), len(a.requeridos), a.requeridos)
                self.assertTrue(a.requeridos)

    def test_formas_de_pedir_que_siga(self):
        a = self.agente()
        self.pedir(a, MANDATO, FIN)
        for orden in ("continua", "Continúa.", "ok, sigue", "sí, continúa con la tarea", "continau", "resume",
                      "retoma donde te quedaste", "termina lo que falta", "reanuda", "por favor continúa"):
            with self.subTest(orden=orden):
                self.pedir(a, orden, FIN)
                self.assertEqual(a.ctx.tarea, MANDATO)
                self.assertEqual(a.ctx.anadidos, [])

    def test_lo_anadido_no_se_repite_y_suma_archivos(self):
        a = self.agente()
        self.pedir(a, MANDATO, FIN)
        for _ in range(2):
            self.pedir(a, "continúa y entrega también ayuda.txt", FIN)
        self.assertEqual(a.ctx.anadidos, ["continúa y entrega también ayuda.txt"])
        self.assertEqual(a.requeridos, PEDIDOS | {"ayuda.txt"})


class ProcesoNuevo(Base):
    def antes(self) -> None:
        a = self.agente()
        self.pedir(a, MANDATO, FIN)
        a.cerrar()

    def test_continuar_recupera_la_tarea(self):
        self.antes()
        a = self.agente()
        avisos, salida = [], a._salida
        a._salida = lambda *x, **k: (avisos.append(" ".join(map(str, x))), salida(*x, **k))
        self.pedir(a, "continúa", FIN)
        self.assertIn("TAREA EN CURSO", self.al_modelo())
        self.assertIn(MANDATO, self.al_modelo())
        self.assertEqual(a.ctx.tarea, MANDATO)
        self.assertEqual(a.requeridos, PEDIDOS)
        self.assertEqual(sum("Retomo la tarea que pediste antes" in x for x in avisos), 1, avisos)

    def test_terminar_exige_lo_que_se_pidio_antes_de_cerrar(self):
        self.antes()
        a = self.agente()
        self.pedir(a, "continúa", llamada("escribir", ruta="main.py", contenido="print('uno')\n"),
                   llamada("terminar", resumen="Listo."), FIN)
        resultados = [m["content"] for m in a.ctx.mensajes if m["role"] == "tool"]
        self.assertTrue(any(r.startswith("RECHAZADO: el usuario pidió informe.md") for r in resultados), resultados)

    def test_tras_nueva_conversacion_continuar_retoma(self):
        a = self.agente()
        self.pedir(a, MANDATO, FIN)
        a.ctx.vaciar()
        self.assertEqual((a.ctx.tarea, len(a.ctx.mensajes)), ("", 1))
        self.pedir(a, "continúa", FIN)
        self.assertIn(MANDATO, self.al_modelo())
        self.assertEqual(a.ctx.tarea, MANDATO)

    def test_una_orden_nueva_no_lleva_la_tarea_anterior(self):
        self.antes()
        a = self.agente()
        self.pedir(a, "crea notas.txt", FIN)
        self.assertNotIn("ferretería", self.al_modelo())
        self.assertEqual(a.requeridos, {"notas.txt"})

    def test_tarea_ajena_rota_o_rara_no_se_usa(self):
        self.antes()
        guardado = (self.dir / ".agente" / "tarea.json").read_text(encoding="utf-8")
        bueno = json.loads(guardado)
        casos = {"copiada de otra carpeta": guardado, "rota": "{", "lista": "[1]", "vacía": "{}",
                 "tipos raros": json.dumps({**bueno, "anadidos": 3}), "tarea numérica": json.dumps({**bueno, "tarea": 7})}
        for nombre, contenido in casos.items():
            with self.subTest(nombre):
                carpeta = Path(tempfile.mkdtemp(prefix="agente_en_curso_"))
                self.addCleanup(shutil.rmtree, carpeta, True)
                (carpeta / ".agente").mkdir()
                if nombre != "copiada de otra carpeta":  # estas se prueban en su sitio: el sello es bueno
                    carpeta = self.dir
                (carpeta / ".agente" / "tarea.json").write_text(contenido, encoding="utf-8")
                a = self.agente(carpeta)
                self.pedir(a, "continúa", FIN)
                self.assertNotIn("ferretería", self.al_modelo())
                self.assertEqual(a.requeridos, set())

    def test_sin_tarea_guardada_lo_pedido_al_continuar_es_la_tarea(self):
        a = self.agente()
        self.pedir(a, "continúa con la tienda y entrega tienda.py", FIN)
        self.assertEqual(a.ctx.tarea, "continúa con la tienda y entrega tienda.py")
        self.assertEqual(a.requeridos, {"tienda.py"})

    def test_sin_tarea_guardada_continuar_a_secas_no_guarda_nada(self):
        a = self.agente()
        self.pedir(a, "continúa", FIN)
        self.assertFalse((self.dir / ".agente" / "tarea.json").exists())


class ModoGrande(Base):
    def test_guarda_la_tarea_grande_y_las_partes_no_la_pisan(self):
        a = self.agente()
        (self.dir / "main.py").write_text("print(1)\n", encoding="utf-8")
        with mock.patch.object(grande, "planificar", return_value="No se pudo planificar."):
            a.tarea("/grande cambia los textos y entrega informe.md")
        d = json.loads((self.dir / ".agente" / "tarea.json").read_text(encoding="utf-8"))
        self.assertEqual((d["tarea"], d["requeridos"]), ("cambia los textos y entrega informe.md", ["informe.md"]))
        LLMGuion.respuestas = [FIN]
        a.tarea("PARTE 1/1: cambia main.py", max_pasos=2, requeridos={"main.py"})
        self.assertEqual(json.loads((self.dir / ".agente" / "tarea.json").read_text(encoding="utf-8")), d)


if __name__ == "__main__":
    unittest.main()
