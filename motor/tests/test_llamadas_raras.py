"""Llamadas mal escritas, como las mandan otros modelos y servidores:
- argumentos que no son un objeto ([...], "x", 5) tiraban la tarea entera con AttributeError;
- las llamadas posteriores a «terminar» (o a la 5.ª repetición) quedaban en el historial sin resultado;
- un JSON con saltos de línea sin escapar no se reconocía, y un <tool_call> ilegible acababa en una respuesta vacía
  (o, detrás de una frase, se perdía sin aviso);
- un ejemplo de llamada en un bloque ``` se ejecutaba de verdad."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import config, grande
from agente.bucle import Agente
from agente.contexto import json_valido
from agente.llamadas import acaba_en_llamada, argumentos, llamadas_en_texto, llamadas_rotas

NO_OBJETOS = ('[{"ruta": "a.txt"}]', "[1]", '"x"', "5", "true")
EN_JSON = '```json\n{"name": "escribir", "arguments": {"ruta": "x.txt", "contenido": "ejemplo"}}\n```'
EN_PYTHON = '```python\nescribir(ruta="x.txt", contenido="ejemplo")\n```'


def texto(t: str) -> dict:
    return {"content": t, "finish_reason": "stop", "usage": {}, "tool_calls": []}


def pide(*llamadas: tuple[str, str]) -> dict:
    """Un turno con llamadas nativas: (herramienta, argumentos tal como llegan del servidor)."""
    return {"content": "", "finish_reason": "tool_calls", "usage": {},
            "tool_calls": [{"id": f"c{i}", "name": n, "arguments": a} for i, (n, a) in enumerate(llamadas)]}


def escribe(ruta: str, contenido: str = "hola\n") -> tuple[str, str]:
    return "escribir", json.dumps({"ruta": ruta, "contenido": contenido})


class Argumentos(unittest.TestCase):
    def test_formas_que_valen_como_objeto(self):
        for crudo in (None, "", "{}", "[]", "null", '""'):
            self.assertEqual(argumentos(crudo), {}, crudo)
        self.assertEqual(argumentos(json.dumps(json.dumps({"ruta": "a"}))), {"ruta": "a"})  # codificado dos veces
        self.assertEqual(argumentos('{"contenido": "uno\ndos\t3"}'), {"contenido": "uno\ndos\t3"})

    def test_lo_que_no_es_objeto_es_un_error_que_el_modelo_puede_leer(self):
        for crudo in (*NO_OBJETOS, '{"ruta": "cort'):
            with self.assertRaises(ValueError, msg=crudo):
                argumentos(crudo)

    def test_al_historial_solo_va_json_estricto(self):
        self.assertEqual(json_valido('{"a":  1}'), '{"a":  1}')  # byte a byte: caché de prompt
        self.assertEqual(json.loads(json_valido('{"a": "x\ny"}')), {"a": "x\ny"})
        for crudo in (*NO_OBJETOS, '{"a": "cort', None):
            self.assertEqual(json_valido(crudo), "{}", crudo)

    def test_en_texto_se_leen_los_saltos_sin_escapar(self):
        llamada = '{"name": "escribir", "arguments": {"ruta": "a.txt", "contenido": "uno\ndos"}}'
        for texto_modelo in (f"<tool_call>{llamada}</tool_call>", llamada, f"[TOOL_CALLS][{llamada}]"):
            halladas = llamadas_en_texto(texto_modelo)
            self.assertEqual([c["name"] for c in halladas], ["escribir"], texto_modelo)
            self.assertEqual(json.loads(halladas[0]["arguments"])["contenido"], "uno\ndos")


class Bucle(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_llamadas_"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.guion = []
        prueba = self

        class Falso:
            def __init__(self, base, modelo, contexto, cfg):
                self.base, self.modelo, self.contexto, self.cfg = base, modelo, contexto, cfg
                self.info = {}

            def chat(self, mensajes, herramientas, max_tokens, razonar, al_progreso=None):
                return {"reasoning": "", **(prueba.guion.pop(0) if prueba.guion else texto("fin"))}

        for p in (mock.patch("agente.bucle.cliente.detectar", lambda cfg: ("http://falso", "modelo-x", 32768)),
                  mock.patch("agente.bucle.cliente.LLM", Falso), mock.patch("agente.bucle.entorno", lambda: "prueba")):
            p.start()
            self.addCleanup(p.stop)
        self.a = Agente(json.loads(json.dumps(config.DEFECTO)), self.dir, interactivo=False)
        self.addCleanup(self.a.cerrar)
        self.a._revisar = lambda *a, **k: ("REVISIÓN: aprobado", True)

    def resultados(self) -> list[str]:
        return [m["content"] for m in self.a.ctx.mensajes if m["role"] == "tool"]

    def sin_resultado(self) -> list[str]:
        faltan, ms = [], self.a.ctx.mensajes
        for i, m in enumerate(ms):
            pedidas = [tc["id"] for tc in m.get("tool_calls") or []]
            siguen = {s.get("tool_call_id") for s in ms[i + 1:i + 1 + len(pedidas)] if s["role"] == "tool"}
            faltan += [x for x in pedidas if x not in siguen]
        return faltan

    def test_argumentos_que_no_son_un_objeto_no_tiran_la_tarea(self):
        for crudo in NO_OBJETOS:
            self.guion = [pide(("escribir", crudo)), pide(escribe("a.txt")), texto("Hecho.")]
            self.assertEqual(self.a.tarea("crea a.txt"), "Hecho.", crudo)
        self.assertTrue(any(r.startswith("Argumentos JSON inválidos") for r in self.resultados()))
        self.assertTrue((self.dir / "a.txt").is_file())

    def test_cinco_ilegibles_seguidas_detienen_la_tarea(self):
        self.guion = [pide(("escribir", "[1]")) for _ in range(6)]
        r = self.a.tarea("crea a.txt")
        self.assertTrue(r.startswith("Detenido:"), r)
        self.assertTrue(grande.INCOMPLETA.match(r))
        self.assertEqual(len(self.guion), 1)

    def test_una_llamada_que_se_lee_reinicia_la_cuenta(self):
        malas = [pide(("escribir", "[1]")) for _ in range(4)]
        self.guion = [*malas, pide(escribe("a.txt")), *malas, texto("Hecho.")]
        self.assertEqual(self.a.tarea("crea a.txt"), "Hecho.")

    def test_lo_pedido_despues_de_terminar_no_se_ejecuta_pero_tiene_resultado(self):
        self.guion = [pide(("terminar", '{"resumen": "listo"}'), escribe("tarde.txt"), escribe("tarde2.txt"))]
        self.assertEqual(self.a.tarea("saluda"), "listo")
        self.assertFalse((self.dir / "tarde.txt").exists())
        self.assertEqual(self.sin_resultado(), [])

    def test_tras_parar_por_repeticion_cada_llamada_tiene_resultado(self):
        (self.dir / "a.txt").write_text("hola\n", encoding="utf-8")
        self.guion = [pide(*[("leer", '{"ruta": "a.txt"}')] * 5, escribe("tarde.txt"))]
        self.assertTrue(self.a.tarea("lee a.txt").startswith("Detenido:"))
        self.assertFalse((self.dir / "tarde.txt").exists())
        self.assertEqual(self.sin_resultado(), [])

    def test_un_tool_call_ilegible_se_pide_otra_vez(self):
        self.guion = [texto('<tool_call>{"name": "escribir", "arguments": {mal}}</tool_call>'),
                      pide(escribe("a.txt")), texto("Hecho.")]
        self.assertEqual(self.a.tarea("crea a.txt"), "Hecho.")
        self.assertTrue((self.dir / "a.txt").is_file())

    def test_si_sigue_ilegible_el_usuario_lee_que_paso(self):
        self.guion = [texto("<tool_call>{mal</tool_call>") for _ in range(4)]
        r = self.a.tarea("crea a.txt")
        self.assertTrue(r.startswith("Detenido:"), r)
        self.assertTrue(grande.INCOMPLETA.match(r))
        self.assertEqual(len(self.guion), 1)  # dos avisos al modelo y a la tercera se para
        avisos = [m for m in self.a.ctx.mensajes if str(m.get("content")).startswith("No pude leer tu llamada")]
        self.assertEqual(len(avisos), 2)

    OTROS_ROTOS = (
        "<function=escrbir><parameter=ruta>a.txt</parameter></function>",
        "<function=escribir>{mal</function>",
        "<function=escrbir>\n<parameter=ruta>\na.txt",
        '[TOOL_CALLS]escribir[ARGS]{"ruta": }',
        '[TOOL_CALLS][{"name": "escrbir", "arguments": {}}]',
        '<|python_tag|>{"name": "escribir", mal}',
        '<|python_tag|>{"name": "escrbir", "parameters": {}}<|eom_id|>',
    )

    def test_otros_formatos_ilegibles_se_piden_otra_vez(self):
        for roto in self.OTROS_ROTOS:
            for t in (roto, "Voy a crearlo.\n" + roto):
                with self.subTest(t=t):
                    self.assertEqual(llamadas_en_texto(t), [])
                    self.assertTrue(acaba_en_llamada(t))

    def test_menciones_y_ejemplos_de_otros_formatos_no_se_avisan(self):
        for t in ("Mistral usa [TOOL_CALLS] antes de la llamada.", "Llama usa <|python_tag|> y luego JSON",
                  "Qwen escribe <function=nombre> y los parámetros.", "La etiqueta es `<function=x>{`",
                  "```\n<function=x>{mal</function>\n```", "```\n[TOOL_CALLS][{mal}]", "[TOOL_CALLS][{mal}] es el formato.",
                  "<function=x>{mal</function> es un ejemplo."):
            with self.subTest(t=t):
                self.assertFalse(acaba_en_llamada(t))

    def test_en_la_tarea_un_function_ilegible_avisa_y_se_para_a_la_tercera(self):
        self.guion = [texto("Voy.\n<function=escrbir>{mal</function>") for _ in range(4)]
        self.assertTrue(self.a.tarea("crea a.txt").startswith("Detenido:"))
        self.assertEqual((self.avisos_de_ilegible(), len(self.guion)), (2, 1))

    def test_con_una_pregunta_delante_de_otro_formato_contesta_el_usuario(self):
        self.guion = [texto('¿Lo creo?\n[TOOL_CALLS]escribir[ARGS]{"ruta": }')]
        self.assertEqual(self.a.tarea("crea a.txt"), "¿Lo creo?")
        self.assertEqual(self.avisos_de_ilegible(), 0)

    def test_rota_junto_a_buena_en_otros_formatos(self):
        f = "<function=escribir><parameter=ruta>a.txt</parameter><parameter=contenido>x</parameter></function>"
        m = '[TOOL_CALLS]escribir[ARGS]{"ruta": "a.txt", "contenido": "x"}'
        j = '{"name": "escribir", "arguments": {"ruta": "a.txt", "contenido": "x"}}'
        for t in (f + "\n<function=escrbir></function>", f + "<function=escribir>{mal</function>",
                  m + "escrbir[ARGS]{}", m + "[TOOL_CALLS]escribir[ARGS]{mal}", f'[TOOL_CALLS][{j}, {{"name": "escrbir"}}]',
                  f"<|python_tag|>{j}; {{mal}}", f'<|python_tag|>{j}; {{"name": "escrbir"}}<|eom_id|>'):
            with self.subTest(t=t):
                self.assertEqual((len(llamadas_en_texto(t)), llamadas_rotas(t)), (1, 1))

    def test_lo_que_no_es_una_llamada_rota(self):
        j = '{"name": "escribir", "arguments": {"ruta": "a.txt", "contenido": "[TOOL_CALLS]x[ARGS]{mal <function=y>{"}}'
        f = "<function=escribir><parameter=ruta>a.txt</parameter></function>"
        for t in (f"<tool_call>{j}</tool_call>", f"[TOOL_CALLS][{j}]", f"<|python_tag|>{j}<|eom_id|>",
                  f + " La etiqueta es `<function=x>{`", f + "\n```\n<function=x>{mal</function>\n```",
                  f + " Qwen usa <function=nombre> así.", f'<|python_tag|>{j}; {{"dato": 1}}'):
            with self.subTest(t=t):
                self.assertEqual(llamadas_rotas(t), 0)

    def test_tool_calls_repetido_se_leen_todas(self):
        t = '[TOOL_CALLS]leer[ARGS]{"ruta": "a"}[TOOL_CALLS]leer[ARGS]{"ruta": "b"}'
        self.assertEqual((len(llamadas_en_texto(t)), llamadas_rotas(t)), (2, 0))

    def test_un_function_dentro_de_un_texto_no_es_otra_llamada(self):
        dentro = "<function=leer><parameter=ruta>b</parameter></function>"
        j = json.dumps({"name": "escribir", "arguments": {"ruta": "a.txt", "contenido": dentro}})
        r = llamadas_en_texto(f"<tool_call>{j}</tool_call>")
        self.assertEqual([c["name"] for c in r], ["escribir"])

    def avisos_de_ilegible(self) -> int:
        return sum(str(m.get("content")).startswith("No pude leer tu llamada") for m in self.a.ctx.mensajes)

    def test_una_llamada_ilegible_tras_una_frase_se_pide_otra_vez(self):
        self.guion = [texto("Voy a crearlo.\n<tool_call>{mal</tool_call>"), pide(escribe("a.txt")), texto("Hecho.")]
        self.assertEqual(self.a.tarea("crea a.txt"), "Hecho.")
        self.assertTrue((self.dir / "a.txt").is_file())
        self.assertEqual(self.avisos_de_ilegible(), 1)

    def test_tras_una_frase_tambien_se_para_a_la_tercera(self):
        self.guion = [texto("Voy.\n<tool_call>{mal</tool_call>") for _ in range(4)]
        self.assertTrue(self.a.tarea("crea a.txt").startswith("Detenido:"))
        self.assertEqual((self.avisos_de_ilegible(), len(self.guion)), (2, 1))

    def test_con_el_plan_a_medias_el_aviso_es_el_de_la_llamada(self):
        self.a.h.plan_texto = lambda: "- [ ] paso"
        self.guion = [texto("Voy.\n<tool_call>{mal</tool_call>"), texto("¿Sigo?")]
        self.assertEqual(self.a.tarea("crea a.txt"), "¿Sigo?")
        self.assertEqual(self.avisos_de_ilegible(), 1)

    def test_una_mencion_o_un_ejemplo_con_texto_detras_no_piden_nada(self):
        self.guion = [texto("Así sería:\n<tool_call>{mal</tool_call>\nYa está revisado.")]
        self.assertTrue(self.a.tarea("revisa").endswith("Ya está revisado."))
        self.assertEqual(self.avisos_de_ilegible(), 0)

    def test_si_antes_pregunta_contesta_el_usuario(self):
        self.guion = [texto("¿Lo creo yo?\n<tool_call>{mal</tool_call>")]
        self.assertEqual(self.a.tarea("crea a.txt"), "¿Lo creo yo?")
        self.assertEqual(self.avisos_de_ilegible(), 0)

    BUENA = '<tool_call>{"name": "escribir", "arguments": {"ruta": "a.txt", "contenido": "hola"}}</tool_call>'
    ROTA = '<tool_call>{"name": "escribir", "arguments": {mal}}</tool_call>'
    FIN = '<tool_call>{"name": "terminar", "arguments": {"resumen": "listo"}}</tool_call>'

    def test_la_rota_junto_a_una_buena_se_le_dice_al_modelo(self):
        for t in (self.BUENA + self.ROTA, self.ROTA + "\n" + self.BUENA):
            self.guion = [texto(t), texto("Hecho."), texto("Hecho.")]  # b.txt no llega a existir: se recuerda una vez
            self.assertEqual(self.a.tarea("crea a.txt y b.txt"),
                             "[AVISO: la tarea termina SIN crear b.txt, que pediste.]\nHecho.")
            self.assertTrue((self.dir / "a.txt").is_file())
            self.assertIn("NO se ejecutó", self.resultados()[-1])
            self.assertEqual(self.sin_resultado(), [])

    def test_no_se_termina_con_una_llamada_perdida(self):
        self.guion = [texto(self.ROTA + self.FIN), pide(("listar", "{}")), texto(self.FIN)]
        self.assertEqual(self.a.tarea("saluda"), "listo")
        self.assertEqual(self.guion, [])  # el primer terminar no cerró la tarea
        self.assertEqual(self.sin_resultado(), [])

    def test_si_insiste_en_terminar_con_la_rota_se_detiene(self):
        self.guion = [texto(self.ROTA + self.FIN) for _ in range(4)]
        r = self.a.tarea("saluda")
        self.assertTrue(r.startswith("Detenido:"), r)
        self.assertTrue(grande.INCOMPLETA.match(r))
        self.assertEqual(len(self.guion), 1)
        self.assertEqual(self.sin_resultado(), [])

    def test_la_etiqueta_dentro_de_una_buena_o_mencionada_no_cuenta(self):
        dentro = self.BUENA.replace('"hola"', '"usa <tool_call>{x"')
        funcion = ("<function=escribir>\n<parameter=ruta>\nc.txt\n</parameter>\n<parameter=contenido>\n"
                   "<tool_call>{x</tool_call>\n</parameter>\n</function>")
        for t in (dentro, funcion, "La etiqueta `<tool_call>` se usa así.\n" + self.BUENA):
            self.assertEqual(llamadas_rotas(t), 0, t)
        self.assertEqual(llamadas_rotas(self.BUENA + self.ROTA + "<tool_call>\n<function=no_hay>"), 2)

    def avisos_de_ejemplo(self) -> int:
        return sum(str(m.get("content")).startswith("No ejecuté el bloque") for m in self.a.ctx.mensajes)

    def test_un_ejemplo_no_se_ejecuta(self):
        self.guion = [texto(f"El formato es:\n{EN_JSON}\nEs solo un ejemplo."), texto("Era un ejemplo.")]
        self.assertEqual(self.a.tarea("explica el formato"), "Era un ejemplo.")
        self.assertFalse((self.dir / "x.txt").exists())
        self.assertEqual(self.avisos_de_ejemplo(), 1)

    def test_a_una_pregunta_se_responde_con_su_ejemplo_y_sin_aviso(self):
        self.guion = [texto(f"Así:\n{EN_PYTHON}")]
        self.assertIn("```python", self.a.tarea("¿cómo se escribe un archivo?"))
        self.assertFalse((self.dir / "x.txt").exists())
        self.assertEqual(self.avisos_de_ejemplo(), 0)

    def test_si_era_una_llamada_el_modelo_la_repite_sola_y_se_ejecuta(self):
        self.guion = [texto(f"{EN_JSON}\nEspero el resultado."), texto(EN_JSON), texto("Hecho.")]
        self.assertEqual(self.a.tarea("crea x.txt"), "Hecho.")
        self.assertTrue((self.dir / "x.txt").is_file())

    def test_el_aviso_se_da_una_sola_vez(self):
        self.guion = [texto(f"{EN_JSON}\nEspero.") for _ in range(4)]
        self.a.tarea("crea x.txt")  # el bloque, el recordatorio de que falta x.txt y el cierre
        self.assertEqual(self.avisos_de_ejemplo(), 1)
        self.assertEqual(len(self.guion), 1)

    def test_tras_una_llamada_nativa_un_bloque_json_es_un_ejemplo(self):
        self.guion = [pide(("listar", "{}")), texto(f"Por ejemplo:\n{EN_JSON}"), texto("Hecho.")]
        self.assertEqual(self.a.tarea("explica el formato"), "Hecho.")
        self.assertFalse((self.dir / "x.txt").exists())


class Ejemplos(unittest.TestCase):
    def nombres(self, t: str, **k) -> list[str]:
        return [c["name"] for c in llamadas_en_texto(t, **k)]

    def test_cuando_la_respuesta_acaba_en_una_llamada(self):
        for t in ("Voy.\n<tool_call>{mal</tool_call>", 'Voy.\n<tool_call>\n{"name": {mal}}',
                  "Voy.\n<tool_call>\n<function=no_hay>", 'Voy.\n<tool_call>\nescribir(ruta="x")\n</tool_call>\n',
                  "<tool_call>{a</tool_call>\n<tool_call>{b</tool_call>"):
            self.assertTrue(acaba_en_llamada(t), t)
        for t in ("La etiqueta es `<tool_call>` y dentro va el JSON.", "<tool_call>{mal</tool_call>\nEs un ejemplo.",
                  "Así:\n```\n<tool_call>{mal</tool_call>\n```", "Se cierra con </tool_call>", "Usa <tool_call>"):
            self.assertFalse(acaba_en_llamada(t), t)

    def test_con_texto_detras_no_es_una_llamada(self):
        for t in (f"{EN_JSON}\nEs un ejemplo.", f"{EN_PYTHON}\nEs un ejemplo.", f"Podrías usar:\n{EN_PYTHON}"):
            self.assertEqual(self.nombres(t), [], t)

    def test_lo_que_sigue_siendo_llamada(self):
        for t in (f"Voy a crearlo.\n{EN_JSON}", EN_JSON, EN_PYTHON):
            self.assertEqual(self.nombres(t), ["escribir"], t)
        self.assertEqual(self.nombres(f"Uno:\n{EN_JSON}\nY otro:\n{EN_JSON}\n"), ["escribir", "escribir"])
        self.assertEqual(self.nombres(f"{EN_PYTHON}\n\n{EN_PYTHON}"), ["escribir", "escribir"])
        self.assertEqual(self.nombres('```tool_code\nlistar(ruta=".")\n```\nEspero.'), ["listar"])

    def test_sin_bloques_genericos_quedan_las_marcas_de_llamada(self):
        for t in (EN_JSON, EN_PYTHON):
            self.assertEqual(self.nombres(t, genericos=False), [], t)
        for t in ('```tool_code\nlistar(ruta=".")\n```', '<tool_call>{"name": "listar", "arguments": {}}</tool_call>'):
            self.assertEqual(self.nombres(t, genericos=False), ["listar"], t)


if __name__ == "__main__":
    unittest.main()
