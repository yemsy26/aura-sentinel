"""Llamadas mal escritas que se perdían sin aviso: código tras <|python_tag|> y un JSON roto detrás de otro bueno."""
import pytest
from test_grande import LLMGrabador, TestFlujo, llamada

from agente.grande import planificar
from agente.llamadas import acaba_en_llamada, llamadas_en_texto, llamadas_rotas

BUENA = '{"name":"leer","arguments":{"ruta":"a"}}'
ROTA = '{"name":"escribir","arguments":{"ruta":"b","contenido":"x "y""}}'


@pytest.mark.parametrize("texto", ['<|python_tag|>escribir(ruta="a", contenido="x")',
                                   'Voy.\n<|python_tag|>brave_search.call(query="x")<|eom_id|>'])
def test_codigo_tras_python_tag_se_nota(texto):
    assert not llamadas_en_texto(texto)
    assert acaba_en_llamada(texto)


@pytest.mark.parametrize("texto", [f"<tool_call>{BUENA}\n{ROTA}</tool_call>", f"```tool_call\n{BUENA}\n{ROTA}\n```",
                                   f"{BUENA}\n{ROTA}", f'<|python_tag|>{BUENA}; escribir(ruta="b")'])
def test_la_rota_detras_de_una_buena_se_cuenta(texto):
    assert [c["name"] for c in llamadas_en_texto(texto)] == ["leer"]
    assert llamadas_rotas(texto) == 1


@pytest.mark.parametrize("texto", ["Llama usa `<|python_tag|>print(1)`", "```\n<|python_tag|>print(1)\n```",
                                   "Se escribe <|python_tag|>print(x) y sigue la explicación.",
                                   f"<tool_call>{BUENA}\n{BUENA}</tool_call>", f"```tool_call\n{BUENA}\n```",
                                   f"{BUENA}\nListo."])
def test_menciones_y_llamadas_buenas_no_avisan(texto):
    assert llamadas_rotas(texto) == 0
    assert not acaba_en_llamada(texto) or llamadas_en_texto(texto)


class FasePlan(TestFlujo):
    def test_la_fase_de_plan_avisa(self):
        a = self.agente()
        texto = {"content": f"<tool_call>{BUENA}\n{ROTA}</tool_call>", "tool_calls": [], "finish_reason": "stop", "usage": {}}
        solo_rota = {**texto, "content": f"<tool_call>{ROTA}</tool_call>"}
        plan = llamada("plan_partes", partes=[{"titulo": "A", "archivos": ["a.py"], "terminado": "t", "prueba": "verificar"}])
        LLMGrabador.respuestas = [texto, solo_rota, plan]
        self.assertIsInstance(planificar(a, "añade a"), dict)
        self.assertIn("[AVISO: 1 llamada", LLMGrabador.recibido[1]["mensajes"][-1]["content"])
        self.assertIn("No pude leer tu llamada", LLMGrabador.recibido[2]["mensajes"][-1]["content"])


for _nombre in [n for n in dir(TestFlujo) if n.startswith("test_")]:
    setattr(FasePlan, _nombre, None)  # las suyas ya corren en test_grande
del TestFlujo
