"""Docker cerrado: con permiso se abre y se repite el comando; sin permiso, no. Aquí no se abre ni se ejecuta nada."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agente import docker_app, ecosistemas, herramientas
from agente.herramientas import Herramientas


class TestDockerCerrado(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.activo, self.instalado, self.arranca = False, True, True
        self.preguntas, self.lanzados, self.comandos = [], [], []
        self.respuesta = True
        which = shutil.which
        for objeto, nombre, nuevo in [
            (shutil, "which", lambda n, *a, **k: ("docker.exe" if self.instalado else None) if n == "docker" else which(n, *a, **k)),
            (ecosistemas, "docker_activo", lambda: self.activo),
            (docker_app, "programa", lambda: Path(r"C:\Program Files\Docker\Docker\Docker Desktop.exe")),
            (docker_app, "lanzar", self._lanzar),
            (docker_app, "ESPERA", 0.2),
            (docker_app, "PAUSA", 0.01),
            (herramientas, "correr", self._correr),
        ]:
            parche = mock.patch.object(objeto, nombre, nuevo)
            parche.start()
            self.addCleanup(parche.stop)
        self.h = Herramientas(self.dir, confirmar=self._confirmar)

    def _confirmar(self, comando, motivo):
        self.preguntas.append((comando, motivo))
        return self.respuesta

    def _lanzar(self, ruta):
        self.lanzados.append(ruta)
        self.activo = self.arranca

    def _correr(self, comando, cwd, limite, entorno=None, quedan=None):
        self.comandos.append(comando)
        return (0, b"hecho") if self.activo else (1, b"error during connect")

    def test_con_permiso_abre_y_repite_una_vez(self):
        r = self.h.ejecutar("docker compose up -d")
        self.assertTrue(r.startswith("exit=0"), r)
        self.assertEqual((len(self.preguntas), len(self.lanzados), len(self.comandos)), (1, 1, 2))
        self.assertIn("abrir Docker Desktop", self.preguntas[0][1])
        self.assertIn("lo he abierto", r)

    def test_sin_permiso_no_abre_ni_vuelve_a_preguntar(self):
        self.respuesta = False
        r = self.h.ejecutar("docker ps")
        self.assertIn("no tengo permiso para abrirlo", r)
        self.assertIn("no tengo permiso", self.h.ejecutar("docker ps"))
        self.assertEqual((len(self.preguntas), self.lanzados, len(self.comandos)), (1, [], 2))
        self.h.nueva_tarea(texto="otra cosa")
        self.h.ejecutar("docker ps")
        self.assertEqual(len(self.preguntas), 2)

    def test_sin_nadie_a_quien_preguntar(self):
        self.h.confirmar = None
        self.assertIn("no tengo permiso", self.h.ejecutar("docker ps"))
        self.assertEqual(self.lanzados, [])

    def test_no_arranca_a_tiempo(self):
        self.arranca = False
        r = self.h.ejecutar("docker ps")
        self.assertIn("no ha respondido", r)
        self.assertEqual(len(self.comandos), 1)

    def test_no_instalado(self):
        self.instalado = False
        r = self.h.ejecutar("docker ps")
        self.assertIn("no está instalado", r)
        self.assertEqual((self.preguntas, self.lanzados, len(self.comandos)), ([], [], 1))

    def test_en_marcha_y_falla_por_otra_cosa(self):
        self.activo = True
        with mock.patch.object(herramientas, "correr", lambda *a, **k: (125, b"no such image")):
            r = self.h.ejecutar("docker run nada")
        self.assertTrue(r.startswith("exit=125"), r)
        self.assertNotIn("Docker", r)
        self.assertEqual(self.preguntas, [])

    def test_sin_docker_en_la_orden_ni_se_mira(self):
        with mock.patch.object(ecosistemas, "docker_activo", side_effect=AssertionError("no debía mirar")):
            for orden in ("pip install docker", "python -c \"print('docker run')\"", "docker --version", "type docker-compose.yml"):
                self.h.ejecutar(orden)
        self.assertEqual(self.preguntas, [])

    def test_no_repite_lo_que_no_es_docker(self):
        r = self.h.ejecutar("python migrar.py && docker compose up -d")
        self.assertIn("ejecútalo otra vez", r)
        self.assertEqual((len(self.lanzados), len(self.comandos)), (1, 1))

    def test_docker_dentro_de_un_bat(self):
        (self.dir / "arrancar.bat").write_text("@echo off\ndocker compose up -d\n", encoding="utf-8")
        r = self.h.ejecutar("arrancar.bat")
        self.assertIn("ejecútalo otra vez", r)
        self.assertEqual(len(self.lanzados), 1)

    def test_verificar_abre_antes_de_construir(self):
        (self.dir / "Dockerfile").write_text("FROM python:3.12-slim\n", encoding="utf-8")
        construidos = []

        def correr_texto(cmd, *a, **k):
            construidos.append(cmd[1])
            return 0, ""

        with mock.patch.object(ecosistemas, "correr_texto", correr_texto):
            inf = ecosistemas.Informe()
            inf.abrir_docker = self.h._abrir_docker
            ecosistemas.docker(self.dir, self.dir, inf)
        self.assertEqual(len(self.lanzados), 1)
        self.assertIn("build", construidos)


class TestPrograma(unittest.TestCase):
    def test_solo_el_de_la_carpeta_del_sistema(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)
        with mock.patch.dict("os.environ", {"ProgramFiles": str(base)}):
            self.assertIsNone(docker_app.programa())
            exe = base / "Docker" / "Docker" / "Docker Desktop.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"")
            self.assertEqual(docker_app.programa(), exe)

    def test_lo_abre_el_explorador(self):
        with mock.patch.object(docker_app.subprocess, "Popen") as popen:
            docker_app.lanzar(Path(r"C:\x\Docker Desktop.exe"))
        args = popen.call_args[0][0]
        self.assertTrue(args[0].lower().endswith("explorer.exe"), args)
        self.assertEqual(args[1], r"C:\x\Docker Desktop.exe")

    def test_que_ordenes_usan_docker(self):
        for orden in ("docker ps", "cd web && docker compose up", "docker-compose up", '"C:\\x\\docker.exe" run a'):
            self.assertTrue(docker_app.usa_docker(orden), orden)
        for orden in ("pip install docker", "echo docker", "docker --version", "docker compose config -q", "dir docker"):
            self.assertFalse(docker_app.usa_docker(orden), orden)


if __name__ == "__main__":
    unittest.main()
