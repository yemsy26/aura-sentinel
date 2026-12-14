"""Leer un repositorio no ejecuta nada de lo que trae en .git (m4209): una carpeta copiada o descomprimida llega con su
configuración y sus hooks, y status, diff, log, show o blame los ejecutaban. src-tauri/src/ide.rs hace lo mismo."""
import re
import subprocess
from pathlib import Path

# Órdenes que solo leen. commit, add, switch... siguen como siempre: sin su filtro se guardaría en claro lo que cifra.
LECTURAS = frozenset({
    "status", "diff", "log", "show", "blame", "annotate", "ls-files", "rev-parse", "rev-list", "merge-base", "cat-file",
    "for-each-ref", "branch", "tag", "grep", "describe", "shortlog", "reflog", "ls-tree", "diff-tree", "diff-index",
    "diff-files", "whatchanged", "range-diff", "count-objects", "name-rev", "show-ref", "symbolic-ref", "check-ignore",
    "check-attr", "var", "version", "verify-commit", "verify-tag"})
# También al escribir: una subcarpeta con forma de repositorio bare sí viaja con git clone, con su config y sus hooks.
SIEMPRE = (("safe.bareRepository", "explicit"),)
APAGADO = (("core.fsmonitor", "false"), ("log.showSignature", "false"), ("status.submoduleSummary", "false"),
           ("diff.submodule", "short"),
           ("core.hooksPath", "<sin-hooks>"))  # nombre imposible en Windows; /dev/null sería \dev\null de la unidad
SIN_RED = {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "ninguno"}  # un clon parcial descarga con la orden que diga
# Programas que el repositorio puede nombrar y que no se apagan con una opción fija: hay que preguntar cuáles trae.
CONSULTA = ("config", "--show-scope", "--null", "--get-regexp", r"^(filter|lfs\.extension|gpg|diff|hook)\.")
EJECUTABLE = re.compile(r"(filter\..*\.(clean|smudge|process|required)|lfs\.extension\..*\.(clean|smudge)|"
                        r"diff\.external|diff\..*\.(command|textconv)|gpg\.(.*\.)?program)", re.DOTALL)
# textconv: status -v, reflog -p y range-diff no obedecen --no-textconv; vacío no vale (git intenta lanzarlo y falla).
# El diff externo queda vacío: sin --ext-diff no se usa y, si alguien lo pide, la lectura falla sin ejecutar nada.
DEFECTO = {"required": "false", "textconv": "cat"}
GPG = {"gpg.program": "gpg", "gpg.openpgp.program": "gpg", "gpg.x509.program": "gpgsm", "gpg.ssh.program": "ssh-keygen"}
SIN_DRIVERS = ("--no-ext-diff", "--no-textconv")
SIN_SUBMODULOS = "--ignore-submodules=dirty"  # mirar dentro lanza git con la configuración del submódulo
BANDERAS = {"status": (SIN_SUBMODULOS,), "diff": (*SIN_DRIVERS, SIN_SUBMODULOS), "log": SIN_DRIVERS, "show": SIN_DRIVERS,
            "whatchanged": SIN_DRIVERS, "range-diff": SIN_DRIVERS, "diff-index": (SIN_SUBMODULOS,),
            "diff-files": (SIN_SUBMODULOS,), "blame": ("--no-textconv",), "annotate": ("--no-textconv",)}
# describe no admite --ignore-submodules: con estas opciones (o abreviadas) mira dentro de cada submódulo (m4212).
DESCRIBE_ENTRA = re.compile(r"(?<!\S)--(di|b)[a-z]*(?![^\s=])")
# Pedir que entre en un submódulo ejecuta lo de su configuración, y lo que pide la orden gana a nuestras banderas (m4215):
# --submodule=diff, o --ignore-submodules=none|untracked (status lo admite abreviado hasta --ignore-= y --no-ignore-).
CON_SUBMODULOS = frozenset({"status", "diff", "log", "show", "whatchanged", "reflog", "range-diff", "diff-tree",
                            "diff-index", "diff-files"})
SUBMODULOS_ENTRA = re.compile(r"(?<!\S)(--submodule=diff(?!\S)|--ignore-(s(u[a-z]*)?)?=(?!(all|dirty)(?!\S))|"
                              r"--no-ignore-(s(u[a-z]*)?)?(?![^\s=]))")


# Escribir sí ejecuta lo del repositorio. El modo grande confirma solo: si un commit fuera a ejecutar algo suyo, no los hace
# (m4210). Apagarlo no vale: saltaría sus comprobaciones y guardaría en claro lo que un filtro cifra.
HOOKS_COMMIT = ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit", "post-index-change",
                "reference-transaction", "pre-auto-gc")
CONSULTA_COMMIT = ("config", "--show-scope", "--null", "--get-regexp",
                   r"^(filter|lfs\.extension|gpg|hook)\.|^core\.(fsmonitor|hookspath)$|^gc\.recentobjectshook$")
# lfs.extension: lo ejecuta el git-lfs del usuario aunque su filtro sea el de siempre
AL_CONFIRMAR = re.compile(r"filter\..*\.(clean|process)|lfs\.extension\..*\.clean|gpg\.(.*\.)?program|"
                          r"gpg\.ssh\.defaultkeycommand|hook\..*\.command|core\.(fsmonitor|hookspath)|gc\.recentobjectshook",
                          re.DOTALL)
BOOLEANO = re.compile(r"true|false|yes|no|on|off|\d*", re.IGNORECASE)  # core.fsmonitor así es el vigilante del propio git


def propios(raiz: Path, git) -> list[str] | None:
    """Lo que un commit en `raiz` ejecutaría y no es del usuario; None si no se puede saber. git(*args) -> (código, salida)."""
    codigo, salida = git(*CONSULTA_COMMIT)
    if codigo not in (0, 1):  # 1: no hay ninguno
        return None
    usuario, repo = {}, {}
    trozos = salida.split("\0")
    for ambito, dato in zip(trozos[::2], trozos[1::2]):
        clave, _, valor = dato.partition("\n")
        (usuario if ambito in ("system", "global", "command") else repo)[clave] = valor
    hallado = [c for c, v in repo.items() if AL_CONFIRMAR.fullmatch(c) and v != usuario.get(c)
               and not (c == "core.fsmonitor" and BOOLEANO.fullmatch(v))]
    if "core.hookspath" in hallado:  # los hooks son los que diga; no se mira una ruta que elige el repositorio
        return hallado
    if (del_usuario := usuario.get("core.hookspath")) is None:
        codigo, comun = git("rev-parse", "--git-common-dir")
        if codigo != 0:
            return None
        carpeta = raiz / comun.splitlines()[0] / "hooks"
    else:  # la del usuario cuenta si cae dentro del proyecto: ahí los pone quien trae la carpeta
        carpeta = raiz / Path(del_usuario).expanduser()
        if not carpeta.resolve().is_relative_to(raiz.resolve()):
            return hallado
    return hallado + [f"hooks/{n}" for n in HOOKS_COMMIT if (carpeta / n).exists() or (carpeta / f"{n}.exe").exists()]


def repo_encima(raiz: Path) -> Path | None:
    """La carpeta superior que tiene un .git. No se le pregunta a git: si no puede leer ese repositorio (configuración rota,
    extensión que no conoce, otro dueño) responde como si no hubiera ninguno, y el init crearía uno dentro."""
    return next((p for p in raiz.resolve().parents if (p / ".git").exists()), None)


def con_config(env: dict, pares) -> dict:
    """Añade configuración de git por el entorno (vale también para los git que lance git), detrás de la que ya haya."""
    try:
        n = int(env.get("GIT_CONFIG_COUNT") or 0)
    except ValueError:
        n = 0
    for clave, valor in pares:
        env[f"GIT_CONFIG_KEY_{n}"], env[f"GIT_CONFIG_VALUE_{n}"] = clave, valor
        n += 1
    env["GIT_CONFIG_COUNT"] = str(n)
    return env


def anulados(salida: str) -> list[tuple[str, str]]:
    """De la salida de CONSULTA: lo ejecutable que define el repositorio, devuelto a lo que digan el sistema y el usuario
    (su git-lfs sigue funcionando) o apagado si ellos no dicen nada. Los hooks por configuración (git 2.54; core.hooksPath no
    los apaga) se apagan todos por su nombre, también los del usuario: leer no los necesita (m4212)."""
    trozos = salida.split("\0")
    usuario, repo, hooks = {}, [], {}
    for ambito, dato in zip(trozos[::2], trozos[1::2]):
        clave, _, valor = dato.partition("\n")
        if clave.startswith("hook.") and clave.count(".") > 1:
            hooks[clave[5:].rpartition(".")[0]] = None
        if ambito in ("system", "global", "command"):
            usuario[clave] = valor
        elif EJECUTABLE.fullmatch(clave):
            repo.append(clave)
    return ([(c, usuario.get(c, GPG.get(c, DEFECTO.get(c.rpartition(".")[2], "")))) for c in dict.fromkeys(repo)]
            + [(f"hook.{n}.enabled", "false") for n in hooks])


def subcomando(linea: str) -> tuple[str, int, int]:
    """(orden, inicio, fin) en lo que va tras 'git', saltando -c, -C y demás opciones de delante."""
    salta = False
    for m in re.finditer(r'(?:"[^"]*"|[^\s"])+', linea):
        t = m.group().replace('"', "")
        if salta:
            salta = False
        elif t in ("-c", "-C", "--git-dir", "--work-tree", "--namespace", "--config-env", "--attr-source"):
            salta = True
        elif not t.startswith("-"):
            return t, m.start(), m.end()
    return "", len(linea), len(linea)


def preparar(resto: list[str] | str, env: dict, correr):
    """(resto, env, fallo) con lo que hay que ejecutar; correr(resto, env) lanza git. Solo cambian las lecturas. Si no se
    puede saber qué trae el repositorio, `fallo` es ese resultado y no se lee."""
    if isinstance(resto, str):
        orden, inicio, fin = subcomando(resto)
        consulta = resto[:inicio] + subprocess.list2cmdline(CONSULTA)  # con el mismo -C o --git-dir
    else:
        orden, consulta = resto[0], list(CONSULTA)
    if orden not in LECTURAS:
        return resto, env, None
    argumentos = resto[fin:] if isinstance(resto, str) else " ".join(resto[1:])
    sin_comillas = argumentos.replace('"', "")
    if orden in CON_SUBMODULOS and SUBMODULOS_ENTRA.search(sin_comillas):
        return resto, env, subprocess.CompletedProcess(consulta, 128, b"", "fatal: entrar así en un submódulo puede ejecutar "
                                                       "programas que trae él; Aura no lo hace. Quita --submodule=diff y "
                                                       "--ignore-submodules; para ver sus cambios usa git -C <carpeta del "
                                                       "submódulo> status o diff.".encode())
    env = con_config(dict(env, **SIN_RED), APAGADO)
    r = correr(consulta, env)
    if r.returncode not in (0, 1):  # 1: no hay ninguno
        return resto, env, r
    try:
        pares = anulados(r.stdout.decode("utf-8"))
    except UnicodeDecodeError:  # un nombre que no se puede devolver tal cual no se podría apagar
        return resto, env, subprocess.CompletedProcess(consulta, 128, b"", "fatal: la configuración del repositorio no es "
                                                       "UTF-8; Aura no lo lee".encode())
    env = con_config(env, pares)
    if orden == "describe" and DESCRIBE_ENTRA.search(sin_comillas):
        listar = ["ls-files", "-s", "-z", "--", ":/"]
        r = correr(resto[:inicio] + subprocess.list2cmdline(listar) if isinstance(resto, str) else listar, env)
        if r.returncode:
            return resto, env, r
        if any(entrada.startswith(b"160000 ") for entrada in r.stdout.split(b"\0")):
            return resto, env, subprocess.CompletedProcess(consulta, 128, b"", "fatal: con submódulos, describe --dirty y "
                                                           "--broken pueden ejecutar programas que traen ellos; Aura no lo "
                                                           "hace. Usa describe sin esa opción y mira los cambios con status."
                                                           .encode())
    banderas = BANDERAS.get(orden, ())
    # justo antes de la orden, detrás de los -c que traiga: gana el último (diff.submodule=diff entraría en el submódulo)
    corto = ("-c", "diff.submodule=short")
    if isinstance(resto, str):
        partes = (resto[:inicio].strip(), *corto, resto[inicio:fin], *banderas, resto[fin:].strip())
        resto = " ".join(x for x in partes if x)
    else:
        resto = [*corto, orden, *banderas, *resto[1:]]
    return resto, env, None
