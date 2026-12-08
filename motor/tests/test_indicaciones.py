"""Lo que el usuario escribe mientras el agente trabaja: llega antes del siguiente paso y no se cierra sin leerlo."""
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from agente import config
from agente.bucle import Agente

MOTOR = Path(__file__).resolve().parent.parent


def turno(texto="", nombre="", **args):
    llamadas = [{"id": f"c{nombre}", "name": nombre, "arguments": json.dumps(args)}] if nombre else []
    return {"content": texto, "tool_calls": llamadas, "finish_reason": "stop", "usage": {}}


class DuranteLaTarea(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def mision(self, guion: list) -> tuple[str, list, Agente]:
        """guion: (respuesta del modelo, lo que el usuario escribe mientras el modelo la genera o None)."""
        enviados, buzon = [], queue.Queue()

        class LLM:
            info, contexto, modelo = {}, 32768, "falso"

            def __init__(self, *a):
                self.base = "http://falso"

            def chat(self, mensajes, herramientas, max_tokens, razonar, al_progreso=None):
                enviados.append([m["content"] for m in mensajes if m["role"] != "system"])
                respuesta, escrito = guion.pop(0)
                if escrito:
                    buzon.put(escrito)
                return respuesta

        with mock.patch("agente.bucle.cliente.detectar", lambda cfg: ("http://falso", "falso", 32768)), \
                mock.patch("agente.bucle.cliente.LLM", LLM), mock.patch("agente.bucle.entorno", lambda: "prueba"):
            agente = Agente(config.cargar(), self.dir, interactivo=False)
            self.addCleanup(agente.cerrar)
            agente.indicaciones = buzon
            respuesta = agente.tarea("anota el saludo")
        return respuesta, enviados, agente

    def test_llega_antes_del_siguiente_paso_y_cuenta_como_encargo(self):
        _, enviados, agente = self.mision([
            (turno(nombre="escribir", ruta="notas.txt", contenido="hola\n"), "mejor en inglés"),
            (turno("Hecho."), None)])
        self.assertNotIn("mejor en inglés", "".join(enviados[0]))
        self.assertIn("MIENTRAS TRABAJAS", enviados[1][-1])
        self.assertTrue(enviados[1][-1].endswith("mejor en inglés"))
        self.assertIn("mejor en inglés", agente.ctx.peticion())

    def test_terminar_no_cierra_con_algo_sin_leer(self):
        respuesta, enviados, _ = self.mision([
            (turno(nombre="terminar", resumen="listo"), "falta la despedida"),
            (turno(nombre="terminar", resumen="listo con despedida"), None)])
        self.assertEqual(respuesta, "listo con despedida")
        self.assertIn("No terminé: el usuario acaba de escribirte", "".join(enviados[1]))

    def test_responder_con_texto_tampoco_cierra(self):
        respuesta, enviados, _ = self.mision([(turno("Hola."), "y adiós"), (turno("Adiós."), None)])
        self.assertEqual(respuesta, "Adiós.")
        self.assertEqual(len(enviados), 2)


# El protocolo de verdad, con tubería real: lo que lanza el motor no puede heredar la tubería.
GUION = r'''
import json, subprocess, sys, time
from unittest import mock
from agente import __main__ as cli, config

def turno(texto="", nombre="", **args):
    llamadas = [{"id": "c1", "name": nombre, "arguments": json.dumps(args)}] if nombre else []
    return {"content": texto, "tool_calls": llamadas, "finish_reason": "stop", "usage": {}}

class LLM:
    info, contexto, modelo = {}, 32768, "falso"
    turnos = 0

    def __init__(self, *a):
        self.base = "http://falso"

    def chat(self, mensajes, *a, **k):
        LLM.turnos += 1
        if LLM.turnos == 1:
            time.sleep(1.5)  # mientras tanto llega la indicación
            return turno(nombre="ejecutar", comando="python -c \"import sys; print(len(sys.stdin.read()))\"")
        leido = any("en inglés" in str(m["content"]) for m in mensajes)
        salida = next(m["content"] for m in mensajes if m["role"] == "tool")
        hijo = subprocess.run([sys.executable, "-c", "import sys; print(len(sys.stdin.read()))"], capture_output=True,
                              text=True, timeout=15)  # sin stdin=: hereda la del motor, como git o nvidia-smi
        return turno(f"leido={leido} salida={salida.split()} hereda={hijo.stdout.strip()}")

falso = lambda cfg: ("http://falso", "falso", 32768)
with mock.patch.object(cli, "detectar", falso), mock.patch("agente.bucle.cliente.detectar", falso), \
        mock.patch("agente.bucle.cliente.LLM", LLM), mock.patch("agente.bucle.entorno", lambda: "prueba"):
    sys.exit(cli.modo_json(config.cargar(), sys.argv[1]))
'''


class ConTuberia(unittest.TestCase):
    def test_el_comando_no_se_cuelga_y_la_indicacion_llega(self):
        carpeta = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, carpeta, ignore_errors=True)
        motor = subprocess.Popen([sys.executable, "-c", GUION, str(carpeta)], cwd=MOTOR, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8",
                                 env={**os.environ, "PYTHONUTF8": "1"})
        reloj = threading.Timer(60, motor.kill)
        reloj.start()
        self.addCleanup(reloj.cancel)

        def mandar(**orden):
            motor.stdin.write(json.dumps(orden) + "\n")
            motor.stdin.flush()

        mandar(tipo="tarea", texto="cuenta lo que entra")
        mandar(tipo="indicacion", texto="en inglés")
        eventos = []
        for linea in motor.stdout:
            eventos.append(json.loads(linea))
            if eventos[-1]["tipo"] == "fin":
                break
        mandar(tipo="salir")  # con la tubería aún abierta tiene que salir
        self.assertEqual(motor.wait(30), 0)
        motor.stdin.close()
        motor.stdout.close()
        self.assertEqual(eventos[-1]["tipo"], "fin", eventos)
        self.assertIn("leido=True", eventos[-1]["respuesta"])
        self.assertIn("hereda=0", eventos[-1]["respuesta"])  # la entrada heredada está vacía


if __name__ == "__main__":
    unittest.main()
