"""Un repositorio que llega con su .git: leerlo no ejecuta nada suyo (m4209) y el modo grande no lo confirma (m4210). Sin modelo.
Las trampas son inofensivas: cada una deja una marca en una carpeta temporal."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agente import git_seguro, grande
from agente.herramientas import Herramientas

IDENTIDAD = {"GIT_AUTHOR_NAME": "Prueba", "GIT_AUTHOR_EMAIL": "prueba@local", "GIT_COMMITTER_NAME": "Prueba",
             "GIT_COMMITTER_EMAIL": "prueba@local"}
LECTURAS = ("status -v", "-C . status", "diff HEAD", "diff --ext-diff HEAD", "log -p", "log --show-signature -1",
            "reflog -p", "show HEAD", "blame a.txt", "range-diff HEAD~1..HEAD HEAD~1..HEAD")
FIRMA = "gpgsig -----BEGIN PGP SIGNATURE-----\n \n falsa\n -----END PGP SIGNATURE-----\n"


@unittest.skipUnless(shutil.which("git"), "git no instalado")
class TestGitAjeno(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="agente_ga_"))
        self.dir = self.base / "repo"
        self.dir.mkdir()
        (self.base / "global").write_text("")  # la configuración git de quien prueba no cuenta
        self.entorno = mock.patch.dict(os.environ, dict(IDENTIDAD, GIT_CONFIG_NOSYSTEM="1",
                                                        GIT_CONFIG_GLOBAL=str(self.base / "global")))
        self.entorno.start()
        self.h = Herramientas(self.dir, max_chars=6000, timeout=30)
        self.git("init", "-q")
        self.escribir(".gitattributes", "*.txt filter=x diff=x\n")
        for texto, mensaje in (("1\n", "uno"), ("2\n", "dos")):
            self.escribir("a.txt", texto)
            self.git("add", "-A")
            self.git("commit", "-qm", mensaje)
        self.escribir("a.txt", "3\n")
        self.git("add", "-A")

    def tearDown(self):
        self.h.detener_todos()
        self.entorno.stop()
        for p in self.base.rglob("*"):  # los objetos de .git son de solo lectura
            os.chmod(p, 0o777)
        shutil.rmtree(self.base, ignore_errors=True)

    def git(self, *args, cwd=None, entrada=None) -> str:
        r = subprocess.run(["git", *args], cwd=cwd or self.dir, input=entrada, capture_output=True, check=True)
        return r.stdout.decode()

    def escribir(self, ruta, texto):
        (self.dir / ruta).write_text(texto, encoding="utf-8", newline="\n")

    def trampa(self, nombre) -> str:
        return f"echo m >> '{(self.base / ('marca_' + nombre)).as_posix()}'"

    def marcas(self) -> list[str]:
        """Las que haya, y las borra para la orden siguiente."""
        halladas = list(self.base.glob("marca_*"))
        for p in halladas:
            p.unlink()
        return sorted(p.name.removeprefix("marca_") for p in halladas)

    def poner_trampas(self):
        # un commit "firmado" (firma falsa) para que log.showSignature tenga a quién llamar
        cabecera, _, mensaje = self.git("cat-file", "commit", "HEAD").partition("\n\n")
        firmado = f"{cabecera}\n{FIRMA}\n{mensaje}".encode()
        self.git("update-ref", "HEAD", self.git("hash-object", "-t", "commit", "-w", "--stdin", entrada=firmado).strip())
        gpg = self.base / "gpg_falso"
        gpg.write_text(f"#!/bin/sh\n{self.trampa('gpg')}\n", newline="\n")
        hook = self.dir / ".git" / "hooks" / "post-index-change"
        hook.write_text(f"#!/bin/sh\n{self.trampa('hook')}\n", newline="\n")
        for clave, valor in (("core.fsmonitor", self.trampa("monitor") + "; false"),
                             ("filter.x.clean", self.trampa("filtro") + "; cat"),
                             ("diff.x.textconv", self.trampa("textconv") + "; cat"),
                             ("diff.external", f'sh -c "{self.trampa("externo")}"'),
                             ("log.showSignature", "true"), ("gpg.program", gpg.as_posix())):
            self.git("config", clave, valor)

    def test_las_lecturas_no_ejecutan_nada(self):
        self.poner_trampas()
        os.utime(self.dir / "a.txt", (1_600_000_000, 1_600_000_000))  # si no, status no siempre relee y el filtro no corre
        self.git("status")
        self.git("log", "-1", "-p", "--ext-diff")
        self.assertEqual({"monitor", "filtro", "hook", "gpg", "externo"} - set(self.marcas()), set())  # están vivas
        ordenes = [{"accion": a} for a in ("estado", "diff", "log")]
        ordenes += [{"accion": "otro", "comando": c} for c in LECTURAS]
        for orden in ordenes:
            with self.subTest(**orden):
                self.escribir("a.txt", "3\n")  # tocado: git tiene que releerlo con sus filtros
                self.h.git(**orden)
                self.assertEqual(self.marcas(), [])
        self.assertIn("a.txt", self.h.git(accion="estado"))
        self.assertIn("uno", self.h.git(accion="log"))

    def exigir_hooks_por_configuracion(self):
        version = tuple(int(x) for x in self.git("version").split()[2].split(".")[:2])
        if version < (2, 54):
            self.skipTest(f"git {version[0]}.{version[1]} no tiene hooks por configuración (desde 2.54)")

    def hook_en_config(self, nombre, marca, *destino, eventos=("post-index-change", "reference-transaction")):
        self.git("config", *destino, f"hook.{nombre}.command", self.trampa(marca))
        for evento in eventos:
            self.git("config", *destino, "--add", f"hook.{nombre}.event", evento)

    def test_las_lecturas_no_ejecutan_hooks_de_la_configuracion(self):
        self.exigir_hooks_por_configuracion()
        (self.dir / "sub").mkdir()
        self.git("config", "extensions.worktreeConfig", "true")
        self.git("config", "include.path", "mas")
        nombres = ("simple", "con.punto y espacio=igual", "")
        for i, nombre in enumerate(nombres):
            self.hook_en_config(nombre, f"nombre{i}")
        self.git("config", "hook.simple.enabled", "true")
        otro = self.dir / "otro"  # otro repositorio, para leer con -C
        self.git("init", "-q", "otro")
        (otro / "b.txt").write_text("1\n")
        self.git("add", "-A", cwd=otro)
        self.git("commit", "-qm", "b", cwd=otro)
        self.git("config", "hook.deotro.command", self.trampa("otro"), cwd=otro)
        self.git("config", "hook.deotro.event", "post-index-change", cwd=otro)
        self.hook_en_config("incluido", "incluido", "-f", str(self.dir / ".git" / "mas"))
        self.hook_en_config("arbol", "arbol", "--worktree")
        with open(self.dir / ".git" / "config", "a", encoding="utf-8", newline="\n") as f:  # sintaxis vieja
            f.write(f'[hook.Vieja]\n\tcommand = "{self.trampa("vieja")}"\n\tevent = post-index-change\n')
        self.marcas()
        self.escribir("a.txt", "3\n")
        self.git("status")
        self.git("branch", "control")
        (otro / "b.txt").write_text("1\n")
        self.git("status", cwd=otro)
        vivos = {"nombre0", "nombre1", "nombre2", "incluido", "arbol", "vieja", "otro"}
        self.assertEqual(vivos - set(self.marcas()), set())  # están vivos
        ordenes = [{"accion": a} for a in ("estado", "diff", "log")]
        ordenes += [{"accion": "otro", "comando": c} for c in
                    (*LECTURAS, "describe --always --dirty", "branch nueva", "tag t1", "-C sub status", "-C otro status")]
        for orden in ordenes:
            with self.subTest(**orden):
                self.escribir("a.txt", "3\n")
                (otro / "b.txt").write_text("1\n")
                self.h.git(**orden)
                self.assertEqual(self.marcas(), [])
        self.assertIn("a.txt", self.h.git(accion="estado"))
        self.assertIn("nueva", self.h.git(accion="otro", comando="branch"))  # la rama se creó: solo el hook no saltó
        self.hook_en_config("post-index-change", "evento")  # nombre de un evento: git nuevo se niega a todo
        self.marcas()
        self.escribir("a.txt", "3\n")
        self.h.git(accion="estado")
        self.assertEqual(self.marcas(), [])

    def submodulo(self) -> Path:
        origen = self.base / "origen"
        self.git("init", "-q", str(origen))
        (origen / ".gitattributes").write_text("*.txt filter=x\n")
        (origen / "c.txt").write_text("1\n")
        self.git("add", "-A", cwd=origen)
        self.git("commit", "-qm", "c", cwd=origen)
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", origen.as_posix(), "mod")
        self.git("commit", "-qm", "mod")
        return self.dir / "mod"

    def test_describe_no_entra_en_los_submodulos(self):
        self.assertIn("-dirty", self.h.git(accion="otro", comando="describe --always --dirty"))  # sin submódulos, sí
        mod = self.submodulo()
        self.git("config", "filter.x.clean", self.trampa("submodulo") + "; cat", cwd=mod)
        (mod / "c.txt").write_text("1\n")
        self.git("describe", "--always", "--dirty")
        self.assertIn("submodulo", self.marcas())  # vivo: describe entra en el submódulo
        for comando in ("describe --always --dirty", "describe --always --broken", "describe --always --dir",
                        'describe --always "--dirty=-x"', "-C . describe --always --dirty"):
            with self.subTest(comando):
                (mod / "c.txt").write_text("1\n")
                salida = self.h.git(accion="otro", comando=comando)
                self.assertEqual(self.marcas(), [])
                self.assertIn("submódulos", salida)
        self.assertNotIn("exit=", self.h.git(accion="otro", comando="describe --always"))

    def test_leer_no_ejecuta_los_hooks_de_la_configuracion_de_un_submodulo(self):
        self.exigir_hooks_por_configuracion()
        mod = self.submodulo()
        self.git("config", "hook.sub.command", self.trampa("submodulo"), cwd=mod)
        self.git("config", "hook.sub.event", "post-index-change", cwd=mod)
        self.marcas()
        (mod / "c.txt").write_text("1\n")
        self.git("status")
        self.assertIn("submodulo", self.marcas())  # vivo: el status de arriba entra en el submódulo
        ordenes = [{"accion": a} for a in ("estado", "diff", "log")]
        ordenes += [{"accion": "otro", "comando": c} for c in
                    ("diff HEAD", "describe --always --dirty", "diff-index HEAD", "diff-files", "grep --recurse-submodules 1",
                     "ls-files --recurse-submodules")]
        for orden in ordenes:
            with self.subTest(**orden):
                (mod / "c.txt").write_text("1\n")
                self.h.git(**orden)
                self.assertEqual(self.marcas(), [])

    def submodulo_con_cambios(self) -> Path:
        """Con un commit nuevo preparado arriba (hay diferencias que pintar) y trampas en su configuración."""
        mod = self.submodulo()
        (mod / "c.txt").write_text("2\n")
        self.git("commit", "-qam", "c2", cwd=mod)
        self.git("add", "mod")
        for clave, valor in (("filter.x.clean", self.trampa("filtro") + "; cat"),
                             ("diff.external", f'sh -c "{self.trampa("externo")}"')):
            self.git("config", clave, valor, cwd=mod)
        (mod / "c.txt").write_text("3\n")
        self.marcas()
        return mod

    def test_no_se_entra_en_los_submodulos_aunque_la_orden_lo_pida(self):
        mod = self.submodulo_con_cambios()
        self.git("diff", "--submodule=diff", "--cached")
        self.git("status", "--ignore-submodules=none")
        self.assertEqual(self.marcas(), ["externo", "filtro"])  # vivos
        (self.base / "incluido").write_text("[diff]\n\tsubmodule = diff\n")
        rechazadas = ("diff --submodule=diff --cached", "log -p --submodule=diff", "show --submodule=diff HEAD",
                      "diff-tree -p --submodule=diff HEAD~1 HEAD", "diff-index -p --submodule=diff --cached HEAD",
                      "reflog -p --submodule=diff", 'diff --sub""module=diff --cached', "-C . log -p --submodule=diff",
                      "status --ignore-submodules=none", "status --ignore-submodules=untracked", "status --ignore-=none",
                      "status --no-ignore-submodules", "status --no-ignore-", 'status "--ignore-s=none"',
                      "diff --ignore-submodules=none", "diff-index --ignore-submodules=none HEAD",
                      "diff-files --ignore-submodules=untracked")
        neutralizadas = ("-c diff.submodule=diff diff --cached", "-c Diff.Submodule=diff log -p",
                         f"-c include.path={(self.base / 'incluido').as_posix()} show HEAD")
        for comando in (*rechazadas, *neutralizadas):
            with self.subTest(comando):
                (mod / "c.txt").write_text("3\n")
                salida = self.h.git(accion="otro", comando=comando)
                self.assertEqual(self.marcas(), [])
                if comando in rechazadas:
                    self.assertIn("git -C <carpeta del submódulo>", salida)
                else:
                    self.assertIn("Subproject commit", salida)
        (mod / "c.txt").write_text("3\n")
        self.assertIn("c.txt", self.h.git(accion="otro", comando="-C mod status"))  # la alternativa que se le dice
        self.assertEqual(self.marcas(), [])

    def test_las_opciones_parecidas_no_se_rechazan(self):
        self.submodulo_con_cambios()
        for comando in ("diff --submodule --cached", "diff --submodule=log --cached", "status --ignore-submodules",
                        "status --ignore-submodules=all", "diff --ignore-submodules=dirty", "status --ignored",
                        "status --ignored=matching", "diff --ignore-space-change", "diff --ignore-all-space --cached",
                        "diff --ignore-matching-lines=x", "log --grep=--submodule=diff", "log -S--submodule=diff",
                        "-c diff.submodule=diff status", "grep -e --submodule=diff"):
            with self.subTest(comando):
                salida = self.h.git(accion="otro", comando=comando)
                self.assertNotIn("Aura no lo hace", salida)
                if not comando.startswith("grep"):  # sin coincidencias, grep sale con 1
                    self.assertNotIn("exit=", salida)
                self.assertEqual(self.marcas(), [])

    def test_el_hook_de_configuracion_del_usuario_salta_al_confirmar_y_no_al_leer(self):
        self.exigir_hooks_por_configuracion()
        self.hook_en_config("mio", "usuario", "--global", eventos=("pre-commit", "post-index-change"))
        self.escribir("a.txt", "4\n")
        self.h.git(accion="estado")
        self.assertEqual(self.marcas(), [])
        self.h.git(accion="commit", mensaje="tres")
        self.assertIn("usuario", self.marcas())

    def test_el_filtro_del_usuario_se_respeta(self):
        self.git("config", "--global", "filter.x.clean", "sed s/3/TRES/")
        self.git("config", "filter.x.clean", self.trampa("filtro") + "; cat")
        self.escribir("a.txt", "3\n")
        self.assertIn("+TRES", self.h.git(accion="diff"))
        self.assertEqual(self.marcas(), [])

    def test_commit_sigue_usando_el_filtro_del_repositorio(self):
        self.git("config", "filter.x.clean", self.trampa("filtro") + "; cat")
        self.escribir("a.txt", "4\n")
        self.h.git(accion="commit", mensaje="tres")
        self.assertIn("filtro", self.marcas())

    def test_subcarpeta_con_forma_de_repositorio_no_se_lee(self):
        # viaja con git clone: HEAD, config, objects/ y refs/ como archivos normales
        docs = self.dir / "docs"
        self.git("init", "-q", "--bare", "docs")
        for clave, valor in (("core.bare", "false"), ("core.worktree", "."),
                             ("core.fsmonitor", self.trampa("monitor") + "; false")):
            self.git("config", clave, valor, cwd=docs)
        h = Herramientas(docs, max_chars=6000, timeout=30)
        for accion in ("estado", "diff", "log"):
            with self.subTest(accion=accion):
                self.assertIn("safe.bareRepository", h.git(accion=accion))
                self.assertEqual(self.marcas(), [])

    def hook(self, nombre, carpeta=None):
        ruta = (carpeta or self.dir / ".git" / "hooks") / nombre
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(f"#!/bin/sh\n{self.trampa(nombre)}\n", newline="\n")
        return ruta

    def test_el_modo_grande_no_confirma_con_programas_del_repositorio(self):
        orden = self.trampa("orden") + "; cat"
        for clave in ("filter.x.clean", "filter.x.process", "lfs.extension.x.clean", "core.fsmonitor", "gpg.program",
                      "gpg.ssh.defaultKeyCommand", "gc.recentObjectsHook", "hook.mio.command", "core.hooksPath"):
            with self.subTest(clave):
                self.git("config", clave, orden)
                motivo = grande.preparar_git(self.h)
                self.assertTrue(motivo.startswith("sin git: el repositorio trae programas propios"), motivo)
                self.assertIn(clave.lower(), motivo)
                self.assertEqual(self.marcas(), [])
                self.git("config", "--unset", clave)
        for nombre in git_seguro.HOOKS_COMMIT:
            with self.subTest(nombre):
                ruta = self.hook(nombre)
                self.assertIn(f"hooks/{nombre}", grande.preparar_git(self.h))
                ruta.unlink()
        with self.subTest("en un archivo que incluye la configuración del repositorio"):
            (self.dir / ".git" / "mas").write_text('[filter "y"]\n\tclean = cat\n')
            self.git("config", "include.path", "mas")
            self.assertIn("filter.y.clean", grande.preparar_git(self.h))
            self.git("config", "--unset", "include.path")
        with self.subTest("hooks del usuario, dentro del proyecto"):
            self.git("config", "--global", "core.hooksPath", ".githooks")
            self.hook("pre-commit", self.dir / ".githooks")
            self.assertIn("hooks/pre-commit", grande.preparar_git(self.h))
        self.assertEqual(self.marcas(), [])

    def test_el_modo_grande_confirma_con_lo_del_usuario(self):
        self.assertEqual(grande.preparar_git(self.h), "repo")  # solo los .sample de git init
        self.hook("pre-push")
        self.git("config", "--global", "filter.x.clean", "cat")
        self.git("config", "filter.x.clean", "cat")  # git lfs install --local repite el del usuario
        self.git("config", "core.fsmonitor", "true")  # el vigilante de git, no un programa
        self.assertEqual(grande.preparar_git(self.h), "repo")
        self.git("config", "--unset", "core.fsmonitor")
        fuera = self.base / "mis_hooks"
        self.hook("pre-commit", fuera)
        self.git("config", "--global", "core.hooksPath", fuera.as_posix())
        estado = {"git": grande.preparar_git(self.h)}
        antes = grande._sucios(self.h)
        self.escribir("b.md", "nuevo\n")
        self.assertRegex(grande._commit(self.h, estado, "Parte 1/1: b", antes), r"^[0-9a-f]{7,}$")
        self.assertEqual(self.marcas(), ["pre-commit"])  # el hook del usuario sigue saltando

    def test_un_hook_que_aparece_a_mitad_detiene_los_commits(self):
        estado = {"git": grande.preparar_git(self.h)}
        antes, cabeza = grande._sucios(self.h), self.git("rev-parse", "HEAD")
        self.hook("pre-commit")
        self.escribir("b.md", "nuevo\n")
        self.assertEqual(grande._commit(self.h, estado, "Parte 1/1: b", antes), "")
        self.assertIn("hooks/pre-commit", estado["git"])
        self.assertEqual((self.git("rev-parse", "HEAD"), self.marcas()), (cabeza, []))

    def test_el_modo_grande_no_toca_un_git_incompleto(self):
        self.git("config", "filter.x.clean", self.trampa("filtro") + "; cat")
        self.hook("pre-commit")
        (self.dir / ".git" / "HEAD").unlink()
        self.assertTrue(grande.preparar_git(self.h).startswith("sin git: hay un .git que git no reconoce"))
        self.assertFalse((self.dir / ".git" / "HEAD").exists())
        self.assertEqual(self.marcas(), [])

    def test_sin_poder_comprobar_no_hay_commits(self):
        self.assertIsNone(git_seguro.propios(self.dir, lambda *args: (128, "fatal: bad config")))
        with mock.patch.object(self.h, "_git", lambda *args, **k: (128, "fatal: bad config")):
            self.assertTrue(grande._impedimento(self.h).startswith("sin git: no pude comprobar"))

    def test_lo_que_se_anula(self):
        salida = ("global\0filter.lfs.clean\ngit-lfs clean -- %f\0local\0filter.lfs.clean\nmalo\0"
                  "local\0filter.x.required\ntrue\0local\0diff.y.textconv\nmalo\0local\0diff.external\nmalo\0"
                  "worktree\0gpg.ssh.program\nmalo\0local\0diff.algorithm\nhistogram\0")
        self.assertEqual(git_seguro.anulados(salida), [("filter.lfs.clean", "git-lfs clean -- %f"),
                                                       ("filter.x.required", "false"), ("diff.y.textconv", "cat"),
                                                       ("diff.external", ""), ("gpg.ssh.program", "ssh-keygen")])

    def test_los_hooks_de_la_configuracion_se_apagan_por_nombre(self):
        salida = ("global\0hook.mio.command\nbueno\0local\0hook.a.command\nmalo\0local\0hook.a.event\npre-commit\0"
                  "local\0hook.a.enabled\ntrue\0worktree\0hook.con.punto y=.event\npost-index-change\0"
                  "local\0hook..command\nmalo\0local\0hook.jobs\n4\0")
        self.assertEqual(git_seguro.anulados(salida), [(f"hook.{n}.enabled", "false")
                                                       for n in ("mio", "a", "con.punto y=", "")])
        self.assertRegex(git_seguro.CONSULTA[-1], r"\bhook\b")


if __name__ == "__main__":
    unittest.main()
