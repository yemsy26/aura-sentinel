"""Un corte a media respuesta del modelo sale como ErrorLLM, no como un error sin tratar (sin red)."""
import http.client
import unittest
from unittest import mock

from agente import config, llm


class Cortada:
    """Respuesta que se corta al leerla."""
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, *_):
        raise http.client.IncompleteRead(b"")

    def __iter__(self):
        yield b'data: {"choices": [{"delta": {"content": "Ho"}}]}\n'
        raise http.client.IncompleteRead(b"")


class TestCortes(unittest.TestCase):
    def test_peticion_cortada(self):
        with mock.patch.object(llm.urllib.request, "urlopen", return_value=Cortada()), \
                self.assertRaisesRegex(llm.ErrorLLM, "Sin conexión"):
            llm.http_json("http://127.0.0.1:1/v1/models")

    def test_respuesta_del_modelo_cortada(self):
        cliente = llm.LLM("http://127.0.0.1:1", "m", 4096, config.DEFECTO, info={})
        with mock.patch.object(llm.urllib.request, "urlopen", return_value=Cortada()), \
                mock.patch.object(llm, "ESPERAS", ()), self.assertRaisesRegex(llm.ErrorLLM, "Conexión perdida"):
            cliente.chat([{"role": "user", "content": "hola"}], None, 16, razonar=False)


class Contesta(Cortada):
    """Respuesta que llega con lo que se le dé."""
    def __init__(self, linea: bytes):
        self.linea = linea

    def __iter__(self):
        yield b"data: " + self.linea + b"\n"
        yield b"data: [DONE]\n"


BIEN = b'{"choices": [{"delta": {"content": "Hola"}, "finish_reason": "stop"}]}'
SIN_RAM = b'{"error": "RAM critical (790 MiB free < 1024 MiB hard floor): request stopped"}'


class TestReintento(unittest.TestCase):
    def pedir(self, *lineas):
        """(respuesta o error, esperas hechas, avisos) si el servidor contesta esas líneas, una por petición."""
        cliente = llm.LLM("http://127.0.0.1:1", "m", 4096, config.DEFECTO, info={})
        avisos = []
        cliente.avisar = avisos.append
        with mock.patch.object(llm.urllib.request, "urlopen", side_effect=[Contesta(x) for x in lineas]), \
                mock.patch.object(llm.time, "sleep") as dormir:
            try:
                r = cliente.chat([{"role": "user", "content": "hola"}], None, 16, razonar=False)["content"]
            except llm.ErrorLLM as e:
                r = e
        return r, [c.args[0] for c in dormir.call_args_list], avisos

    def test_un_fallo_pasajero_se_repite(self):
        r, esperas, avisos = self.pedir(SIN_RAM, BIEN)
        self.assertEqual((r, esperas), ("Hola", [llm.ESPERAS[0]]))
        self.assertIn("RAM critical", avisos[0])

    def test_si_no_se_arregla_acaba_en_error(self):
        r, esperas, _ = self.pedir(*[SIN_RAM] * (len(llm.ESPERAS) + 1))
        self.assertIsInstance(r, llm.ErrorLLM)
        self.assertEqual(esperas, list(llm.ESPERAS))

    def test_lo_que_no_es_pasajero_no_espera(self):
        for error in (b'{"error": "cancelled"}', b'{"error": "context size exceeded"}',
                      b'{"error": "KV pool had no room"}'):
            r, esperas, _ = self.pedir(error)
            self.assertIsInstance(r, llm.ErrorLLM, error)
            self.assertEqual(esperas, [], error)


if __name__ == "__main__":
    unittest.main()
