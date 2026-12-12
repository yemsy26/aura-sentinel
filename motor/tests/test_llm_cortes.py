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
                self.assertRaisesRegex(llm.ErrorLLM, "Conexión perdida"):
            cliente.chat([{"role": "user", "content": "hola"}], None, 16, razonar=False)


if __name__ == "__main__":
    unittest.main()
