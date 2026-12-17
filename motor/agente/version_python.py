"""El Python del equipo no es el que pide el proyecto (m4306): avisar con la solución concreta, sin dar el fallo por bueno.

Sin esto, un `pip install` que dice «requires a different Python» o un `SyntaxError` por usar `match` en un Python viejo se
leen como fallos del código; el modelo los esquiva o los da por «cosas del entorno» y cierra con «todo bien». Aquí se saca
lo que pide el proyecto (pyproject, setup, .python-version, runtime.txt, README, sintaxis usada), se compara con el Python
que se va a usar y se dice qué hacer: reutilizar un intérprete ya instalado o bajar uno propio con uv (no toca el del sistema).
"""
from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
from pathlib import Path

from .proyecto import archivos

Version = tuple[int, ...]
PREFERIDOS = (12, 13, 11, 10, 9, 8, 14)  # el que más ruedas (wheels) de paquetes tiene primero
OPERADOR = re.compile(r"^\s*(~=|==|!=|<=|>=|<|>)\s*(\d+(?:\.\d+)*)(\.\*)?\s*$")
PIP_PIDE = re.compile(r"(?:requires a different Python|Requires-Python|requires Python|does not satisfy Python"
                      r"|No matching distribution found|python_requires"
                      r"|SyntaxError|cannot import name|ImportError: |AttributeError: module"
                      r"|ModuleNotFoundError: No module named)", re.IGNORECASE)
PIP_ESPECIFICACION = re.compile(r"(?:not in|Requires-Python|requires Python|does not satisfy Python)\s*'?\"?"
                                r"((?:\s*(?:~=|==|!=|<=|>=|<|>)\s*\d+(?:\.\d+)*(?:\.\*)?\s*,?)+)", re.IGNORECASE)


def _ver(texto: str) -> Version:
    return tuple(int(x) for x in texto.split("."))


class Requisito:
    """Un conjunto de condiciones sobre la versión de Python («>=3.10,<3.13»)."""

    def __init__(self, condiciones: list[tuple[str, Version, bool]], origen: str) -> None:
        self.condiciones = condiciones
        self.origen = origen

    @classmethod
    def de_texto(cls, texto: str, origen: str) -> Requisito | None:
        condiciones: list[tuple[str, Version, bool]] = []
        for trozo in texto.replace(";", ",").split(","):
            if not trozo.strip():
                continue
            m = OPERADOR.match(trozo)
            if not m:
                return None
            op, ver, comodin = m.group(1), _ver(m.group(2)), bool(m.group(3))
            if op == "~=" and len(ver) >= 2:
                condiciones.append((">=", ver, False))
                condiciones.append(("<", ver[:-2] + (ver[-2] + 1,), False))
            elif op != "!=":
                condiciones.append((op, ver, comodin))
        return cls(condiciones, origen) if condiciones else None

    @classmethod
    def minima(cls, ver: Version, origen: str) -> Requisito:
        return cls([(">=", ver, False)], origen)

    @classmethod
    def exacta(cls, ver: Version, origen: str) -> Requisito:
        return cls([("==", ver[:2], True)], origen)

    def cumple(self, v: Version) -> bool:
        for op, ver, comodin in self.condiciones:
            n = len(ver)
            if op == ">=" and not v >= ver:
                return False
            if op == ">" and not v > ver:
                return False
            if op == "<" and not v < ver:
                return False
            if op == "<=" and not v[:n] <= ver:
                return False
            if op == "==" and v[:n] != ver:
                return False
        return True

    def texto(self) -> str:
        return ", ".join(f"{op}{'.'.join(map(str, ver))}{'.*' if com else ''}" for op, ver, com in self.condiciones)


def decodificar(datos: bytes) -> str:
    """Un manifiesto guardado desde PowerShell puede ser UTF-16: sin esto no se le ve ninguna clave."""
    if datos[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return datos.decode("utf-16", errors="replace")
    return datos.decode("utf-8-sig", errors="replace")


def _leer(ruta: Path) -> str:
    try:
        return decodificar(ruta.read_bytes())
    except OSError:
        return ""


# Los archivos donde el proyecto DECLARA qué Python pide (no lo que se deduce del código).
CLAVES = {"pyproject.toml": re.compile(r"""requires-python\s*=\s*["']([^"']+)["']"""),
          "setup.cfg": re.compile(r"""python_requires\s*[=:]\s*["']?([<>=~!.*0-9, ]+)["']?"""),
          "setup.py": re.compile(r"""python_requires\s*[=:]\s*["']?([<>=~!.*0-9, ]+)["']?""")}
VERSIONES = (".python-version", "runtime.txt")
MANIFIESTOS = (*CLAVES, *VERSIONES)


def declarado(nombre: str, texto: str) -> str | None:
    """Lo que el manifiesto declara tal cual está escrito («>=3.10,<3.14», «3.12»); None si no declara nada."""
    patron = CLAVES.get(nombre) or re.compile(r"(\d+\.\d+(?:\.\d+)?)")
    m = patron.search(texto)
    return m.group(1).strip() if m else None


def requisito(nombre: str, espec: str) -> Requisito | None:
    if nombre in VERSIONES:
        return Requisito.exacta(_ver(espec), nombre) if re.fullmatch(r"\d+\.\d+(?:\.\d+)?", espec) else None
    return Requisito.de_texto(espec, nombre)


SONDEO = [(3, m, p) for m in range(6, 21) for p in (0, 5, 99)]


def aflojada(nombre: str, antes: str | None, texto_nuevo: str) -> str:
    """«antes → ahora» si `texto_nuevo` deja usar una versión de Python que `antes` no dejaba (o borra la declaración); '' si
    aprieta, no toca esa línea o no se puede juzgar (clave ilegible)."""
    if not antes or nombre not in MANIFIESTOS or (viejo := requisito(nombre, antes)) is None:
        return ""
    ahora = declarado(nombre, texto_nuevo)
    if ahora is None:
        return f"{antes} → (sin declarar)"
    if (nuevo := requisito(nombre, ahora)) is None:
        return ""
    return f"{antes} → {ahora}" if any(nuevo.cumple(v) and not viejo.cumple(v) for v in SONDEO) else ""


def _por_sintaxis(pys: list[Path], raiz: Path) -> Requisito | None:
    """La versión mínima que el propio código exige: `match` 3.10, `except*` y tomllib 3.11, `type X =` 3.12."""
    mejor: tuple[Version, str] | None = None
    for p in pys[:400]:
        try:
            arbol = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, ValueError, OSError):
            continue
        for n in ast.walk(arbol):
            minimo: Version | None = None
            if isinstance(n, getattr(ast, "Match", ())):
                minimo, que = (3, 10), "match"
            elif isinstance(n, getattr(ast, "TryStar", ())):
                minimo, que = (3, 11), "except*"
            elif isinstance(n, getattr(ast, "TypeAlias", ())) or getattr(n, "type_params", None):
                minimo, que = (3, 12), "genéricos/type X = ..."
            elif isinstance(n, ast.Import) and any(a.name == "tomllib" for a in n.names):
                minimo, que = (3, 11), "import tomllib"
            elif isinstance(n, ast.ImportFrom) and (n.module == "tomllib" or (
                    n.module in ("enum", "typing") and any(a.name in ("StrEnum", "Self") for a in n.names))):
                minimo, que = (3, 11), "tomllib/StrEnum/Self"
            if minimo and (mejor is None or minimo > mejor[0]):
                try:
                    donde = p.relative_to(raiz)
                except ValueError:
                    donde = p
                mejor = (minimo, f"el código usa {que} en {donde}:{getattr(n, 'lineno', 1)}")
    return Requisito.minima(mejor[0], mejor[1]) if mejor else None


def requisitos(raiz: Path, pys: list[Path]) -> list[Requisito]:
    """Lo que el proyecto pide, de más a menos fiable."""
    salida: list[Requisito] = []
    for nombre in MANIFIESTOS:
        if (espec := declarado(nombre, _leer(raiz / nombre))) and (r := requisito(nombre, espec)):
            salida.append(r)
    if not salida:
        for nombre in ("README.md", "README.txt", "README"):
            m = re.search(r"Python\s*(3\.\d+)\s*(?:\+|o (?:superior|mayor|posterior)|or (?:higher|newer|later))",
                          _leer(raiz / nombre), re.IGNORECASE)
            if m:
                salida.append(Requisito.minima(_ver(m.group(1)), nombre))
                break
    if sintaxis := _por_sintaxis(pys, raiz):
        salida.append(sintaxis)
    return salida


def version_de(python: str) -> Version | None:
    """La versión del intérprete que se va a usar (None si no se puede saber)."""
    if python.lower() in ("python", "python.exe"):
        # Sin esto Windows busca antes en la carpeta del propio motor y da SU Python (3.12), no el que usará cmd (m4307).
        python = shutil.which("python") or python
    try:
        r = subprocess.run([python, "-c", "import sys;print('%d.%d.%d'%sys.version_info[:3])"], check=False, capture_output=True,
                           text=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"\d+\.\d+\.\d+", r.stdout or "")
    return _ver(m.group(0)) if m else None


def _uv() -> str | None:
    return shutil.which("uv") or next((str(p) for p in (Path.home() / ".local" / "bin" / "uv.exe",) if p.exists()), None)


def instalados() -> list[tuple[Version, str]]:
    """Los Python que uv ve ya instalados en el equipo: (versión, ruta). Sin los atajos (shims) ni rutas que ya no existen."""
    uv = _uv()
    if not uv:
        return []
    try:
        r = subprocess.run([uv, "python", "list", "--only-installed", "--output-format", "json"], check=False, capture_output=True,
                           text=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        datos = json.loads(r.stdout or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    return [(_ver(d["version"]), d["path"]) for d in datos
            if d.get("implementation") == "cpython" and d.get("path") and re.fullmatch(r"\d+\.\d+\.\d+", d.get("version", ""))
            and "\\shims\\" not in d["path"].lower() and Path(d["path"]).exists()]


def elegir(reqs: list[Requisito], conocidos: list[tuple[Version, str]]) -> tuple[Version, str] | None:
    """El Python ya instalado que cumple todo, por orden de PREFERIDOS (el que más ruedas de paquetes tiene primero)."""
    return next((c for m in PREFERIDOS for c in conocidos if c[0][:2] == (3, m) and all(r.cumple(c[0]) for r in reqs)), None)


def solucion(raiz: Path, reqs: list[Requisito], conocidos: list[tuple[Version, str]], hay_uv: bool) -> str:
    """Los comandos exactos: usar un Python ya instalado o bajar uno propio (privado) con uv."""
    propio = elegir(reqs, conocidos)
    carpeta = ".venv"
    pasos: list[str] = []
    if (raiz / ".venv").exists():  # puede ser del usuario: no se borra ni se recrea; se dice como pendiente
        return ("El `.venv` que ya hay no sirve para esa versión y NO lo borres ni lo recrees (puede ser del usuario): "
                "dilo en el informe como pendiente y cuenta con qué Python probaste.")
    if not hay_uv:
        pasos.append("`python -m pip install --user uv` (uv instala y maneja versiones de Python sin administrador)")
    if propio:
        pasos.append(f'`uv venv --seed --python "{propio[1]}" {carpeta}`')
        origen = f"Ya tienes un Python {'.'.join(map(str, propio[0]))} instalado"
    else:
        menor = next((m for m in PREFERIDOS if all(r.cumple((3, m, 99)) for r in reqs)), None)
        if menor is None:
            return ""
        pasos.append(f"`uv python install 3.{menor}` (baja un Python PRIVADO al perfil del usuario: sin administrador y "
                     "sin tocar el del sistema)")
        pasos.append(f"`uv venv --seed --python 3.{menor} {carpeta}`")
        origen = "No tienes un Python que sirva instalado"
    pasos.append(rf"`{carpeta}\Scripts\python.exe -m pip install -r requirements.txt` (o `-e .` si solo hay pyproject.toml)")
    return f"{origen}. Haz, en este orden: " + "; luego ".join(pasos) + "."


def _union(reqs: list[Requisito], base: list[Requisito]) -> list[Requisito]:
    """Lo que el proyecto pide ahora MÁS lo que pedía al empezar la tarea (sin repetir lo igual)."""
    textos = {(r.origen, r.texto()) for r in reqs}
    return reqs + [r for r in base if (r.origen, r.texto()) not in textos]


def aviso(raiz: Path, actual: Version, reqs: list[Requisito], conocidos=None, hay_uv: bool | None = None,
          base: list[Requisito] | None = None) -> str:
    """El aviso (o '') cuando `actual` no cumple lo que el proyecto pide. `base`: lo que pedía al empezar la tarea."""
    base = base or []
    todos = _union(reqs, base)
    falla = [r for r in todos if not r.cumple(actual)]
    if not falla:
        return ""
    hay_uv = bool(_uv()) if hay_uv is None else hay_uv
    en_base = {(r.origen, r.texto()) for r in base}
    pide = "; ".join(f"{r.texto()} (según {r.origen}{' al empezar la tarea' if (r.origen, r.texto()) in en_base else ''})"
                     for r in falla)
    return ("ENTORNO: el proyecto declara Python " + pide + f" y el que se va a usar es {'.'.join(map(str, actual))}. "
            "Lo que falle por eso (pip «requires a different Python», SyntaxError, paquetes o módulos que ese Python ya no trae) "
            "es del ENTORNO: corre las pruebas con un Python que cumpla lo declarado. "
            + (solucion(raiz, todos, conocidos if conocidos is not None else instalados(), hay_uv)
               or "No hay una versión de Python que cumpla todo a la vez: dilo en el informe como pendiente.")
            + " No toques requires-python, python_requires, .python-version ni el README para que el aviso desaparezca. "
            "Corregir código que usa una API retirada, o quitar un import muerto, sí es válido: dilo aparte. En el informe "
            "final di con qué Python probaste; si no pudiste probar con uno que cumpla, déjalo como pendiente.")


def comprobar(raiz: Path, pys: list[Path], python: str, inf, version=version_de, conocidos=None, base=None) -> None:
    """Avisa arriba del informe si el Python a usar no cumple lo que el proyecto pide."""
    reqs = requisitos(raiz, pys)
    if not reqs and not base:
        return
    actual = version(python)
    if actual is None:
        return
    texto = aviso(raiz, actual, reqs, conocidos, base=base)
    if texto:
        inf.aviso_arriba(texto)


def pista_de_salida(raiz: Path, python: str, salida: str, version=version_de, base=None) -> str:
    """Pista para un comando que acaba de fallar por la versión de Python (la salida de pip/uv lo dice)."""
    if not PIP_PIDE.search(salida):
        return ""
    reqs = requisitos(raiz, archivos_py(raiz))
    m = PIP_ESPECIFICACION.search(salida)
    if m and (r := Requisito.de_texto(re.sub(r"\s+", "", m.group(1)).rstrip(","), "la salida del comando")):
        reqs.append(r)
    actual = version(python)
    if (not reqs and not base) or actual is None:
        return ""
    texto = aviso(raiz, actual, reqs, base=base)
    return f"\n\n[{texto}]" if texto else ""


def archivos_py(raiz: Path) -> list[Path]:
    return archivos(raiz, ".py")
