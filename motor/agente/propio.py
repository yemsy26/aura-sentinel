"""Qué había en el proyecto al empezar la tarea: lo demás lo creó el agente y lo puede borrar sin permiso.

Antes, borrar su propia carpeta pedía permiso; en modo Autónomo se rechazaba y el modelo lo rodeaba con un script que sí
borraba (también habría borrado lo del usuario). Ahora lo propio se borra con la orden normal, y un script nuevo o cambiado
en la tarea no puede borrar lo que ya estaba (guarda/sitecustomize.py). Un archivo «ya estaba» si su ruta o su número de
archivo en el disco (se conserva al moverlo) estaban al empezar. Sin foto, nada se considera propio."""
import fnmatch
import glob
import json
import os
import re
import sqlite3
import time
from pathlib import Path

from .en_curso import sello
from .filas_base import contar_filas, copiar_bases, es_base, filas_perdidas

ARCHIVO = "previos.json"  # estado del motor (estado_motor.ESTADO)
PODAR = {".git", "node_modules", ".venv", "venv", "target"}  # se anota la carpeta, no lo de dentro
MAXIMO = 50_000
GUARDA = Path(__file__).resolve().parent / "guarda"

BORRAR = re.compile(r"""^\(?\s*(?:if\s+(?:not\s+)?exist\s+(?:"[^"]*"|\S+)\s+)?\(?\s*"""
                    r"""(del|erase|rd|rmdir|rm|remove-item|ri)\b(.*?)\s*\)?$""", re.IGNORECASE)
TOKEN = re.compile(r""""[^"]*"|'[^']*'|[^\s,]+""")
# Cualquier borrado, también el simple («del a.txt», «rmdir vieja»), allí donde puede empezar una orden.
INICIO_ORDEN = (r"""(?:^|[&|;({@]|(?:/c|/k|-c|-command)\s+["']?|\b(?:call|do)\s+|"""
                r"""\bif\s+(?:/i\s+)?(?:not\s+)?exist\s+(?:"[^"]*"|\S+)\s+)\s*""")
BORRADO = re.compile(INICIO_ORDEN + r"""(?:del|erase|rd|rmdir|rm|remove-item|ri)(?:\.exe)?(?![^\s/&|;)}"'])"""
                     r"""((?:"[^"]*"|'[^']*'|[^&|;<>"'(){}\r\n])*)""", re.IGNORECASE)
CAMBIA = re.compile(INICIO_ORDEN + r"""(?:cd|chdir|pushd|set-location|sl)(?:\s+/d)?(?=\s)\s*"""
                    r"""("[^"]*"|'[^']*'|[^&|;<>"'(){}\r\n]+)""", re.IGNORECASE)
AQUI = re.compile(r"%~dp0|%cd%|\$PSScriptRoot|\$PWD", re.IGNORECASE)
OPCION = re.compile(r"^(?:(?:/[a-z](?::\w*)?)+|-[rfdv]+|-(?:recurse|force|path|literalpath)|--recursive|--force)$",
                    re.IGNORECASE)
SEPARADOR = re.compile(r"""("[^"]*"|'[^']*')|(&&|\|\||&)""")
SIN_SALIDA = re.compile(r"\s*[12]?>\s*(?:nul\b|&[12])", re.IGNORECASE)
SCRIPT = re.compile(r"""(?<![\w.-])((?:[\w.:-]+[\\/])*[\w.-]+\.(?:py|[cm]?js))(?![\w.-])|(?<=\s-m\s)([\w.]+)""")
CORRE = re.compile(r"""\b(?:python[\d.]*w?|py)(?:\.exe)?["']?\s+(?:-[XW]\s+\S+\s+|-[\w.]+\s+)*"""
                   r"""("[^"]+\.py"|'[^']+\.py'|[^\s"'&|<>;()-][^\s"'&|<>;()]*\.py)(?![\w.])""", re.IGNORECASE)
PRUEBAS = re.compile(r"\b(?:unittest|pytest|node\s+--test)\b")
ARCHIVO_PRUEBA = re.compile(r"^(?:test.*\.py|.*_test\.py|conftest\.py|.*\.(?:test|spec)\.[cm]?js)$", re.IGNORECASE)


def _clave(p: Path, raiz: Path) -> str:
    return p.relative_to(raiz).as_posix().lower()


REDIRIGE = re.compile(r"""(>>?)\s*("[^"]+"|'[^']+'|[^\s&|<>()]+)""")
PISA = re.compile(r"(?<![\w.\\/-])(move|mv|ren|rename|copy|cp|xcopy|move-item|rename-item|copy-item|cpi|mi|"
                  r"set-content|clear-content|add-content|out-file)\s+([^&|<>\r\n]+)", re.IGNORECASE)


def carpetas_de(linea: str, raiz: Path) -> list[Path]:
    """La raíz y las carpetas a las que la línea entra con «cd»: una ruta relativa puede partir de cualquiera."""
    bases = [raiz]
    for m in CAMBIA.finditer(linea):
        bases.append(Path(os.path.abspath(bases[-1] / os.path.expandvars(m.group(1).strip().strip("\"'")))))
    return bases


def corridos(linea: str, raiz: Path):
    """Los .py que la línea le pasa a Python y que existen."""
    bases = carpetas_de(linea, raiz)
    for m in CORRE.finditer(linea):
        for base in bases:
            ruta = Path(os.path.abspath(base / m.group(1).strip("\"'")))
            if ruta.is_file():
                yield ruta


def nombrados(linea: str, raiz: Path):
    """Las rutas que nombran los borrados de la línea, con los comodines ya abiertos (None: llegan por una tubería)."""
    limpia = SIN_SALIDA.sub("", linea)
    bases = carpetas_de(limpia, raiz)
    for m in BORRADO.finditer(limpia):
        destinos, tokens = [], TOKEN.findall(m.group(1))
        while tokens:
            t = tokens.pop(0)
            if t.lower() == "-erroraction" and tokens:
                tokens.pop(0)
            elif not (t.startswith("-") or OPCION.match(t)):
                destinos.append(t.strip("\"'"))
        if not destinos and m.group(0).startswith("|"):  # lo que llegue por la tubería: no se sabe qué es
            yield None
        for texto in destinos:
            texto = os.path.expanduser(os.path.expandvars(AQUI.sub(".\\\\", texto)))
            for base in bases:
                ruta = os.path.abspath(base / texto)
                if any(c in texto for c in "*?"):
                    yield from (Path(x) for x in glob.glob(ruta))
                else:
                    yield Path(ruta)


def negado(p: Path, negados: set[str]) -> bool:
    """¿p es, o está dentro de, algo cuyo borrado se negó? Vaciarlo o pisarlo es borrarlo de otra manera."""
    clave = os.path.normcase(os.path.abspath(p))
    return any(clave == n or clave.startswith(n + os.sep) for n in negados)


def pisa(linea: str, raiz: Path, protegido, anadir: bool = True) -> bool:
    """¿La orden redirige, mueve, renombra, vacía o copia encima de algo protegido? «anadir»: añadir al final cuenta."""
    destinos = [m.group(2) for m in REDIRIGE.finditer(linea) if anadir or m.group(1) == ">"]
    for m in PISA.finditer(linea):
        orden = m.group(1).lower()
        if orden == "add-content" and not anadir:
            continue
        args = [t for t in TOKEN.findall(m.group(2)) if not (t.startswith("-") or OPCION.match(t))]
        destinos += args[-1:] if orden in ("copy", "cp", "xcopy", "copy-item", "cpi") else args
    return any(protegido(Path(os.path.abspath(raiz / d.strip("\"'")))) for d in destinos)


class Previos:
    def __init__(self, raiz: Path, dir_agente: Path):
        self.raiz, self.archivo = raiz, dir_agente / ARCHIVO
        self.rutas: set[str] | None = None
        self.ids: set[int] = set()
        self.desde = 0.0
        self.filas: dict[str, dict[str, int]] = {}  # de las bases de datos que ya estaban (filas_base.py)
        self.copias = ""  # la carpeta con esas bases tal como estaban

    def tomar(self) -> None:
        rutas, ids, desde, bases = set(), set(), time.time(), []
        for carpeta, sub, archivos in os.walk(self.raiz):
            if Path(carpeta) == self.raiz:
                sub[:] = [s for s in sub if s != ".agente"]
            for nombre in [*sub, *archivos]:
                p = Path(carpeta, nombre)
                rutas.add(_clave(p, self.raiz))
                if es_base(rel := p.relative_to(self.raiz).as_posix()):
                    bases.append(rel)
                try:
                    ids.add(os.lstat(p).st_ino)
                except OSError:
                    pass
            sub[:] = [s for s in sub if s.lower() not in PODAR]
            if len(rutas) > MAXIMO:
                rutas = None
                break
        self.rutas, self.ids, self.desde = rutas, ids - {0}, desde
        self.filas = {} if rutas is None else contar_filas(self.raiz, bases)
        try:
            self.copias = copiar_bases(self.raiz, self.filas, self.archivo.parent)
        except (OSError, ValueError, sqlite3.Error):  # sin sitio o sin permiso: la tarea sigue, y el aviso dirá que no hay copia
            self.copias = ""
        datos = {"sello": sello(self.archivo.parent), "raiz": str(self.raiz), "desde": desde, "ids": sorted(self.ids),
                 "rutas": None if rutas is None else sorted(rutas), "filas": self.filas, "copias": self.copias}
        try:
            self.archivo.parent.mkdir(exist_ok=True)
            self.archivo.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
        except OSError:  # una carpeta con ese nombre: vale lo de memoria
            pass

    def cargar(self) -> None:
        """«continúa» tras reabrir Aura sigue con la foto de la tarea."""
        if self.rutas is not None:
            return
        try:
            datos = json.loads(self.archivo.read_text(encoding="utf-8"))
            if datos["sello"] == sello(self.archivo.parent) and datos["rutas"] is not None:
                self.rutas, self.ids, self.desde = set(datos["rutas"]), set(datos["ids"]), float(datos["desde"])
                self.filas = {b: {t: int(n) for t, n in f.items()} for b, f in datos.get("filas", {}).items()}
                self.copias = str(datos.get("copias", ""))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            pass

    def perdidas(self, cambios: dict[str, dict[str, int]]) -> dict[str, dict[str, str]]:
        """Los datos que estaban al empezar la tarea y ya no están (filas_base.py)."""
        return filas_perdidas(self.raiz, self.filas, cambios, self.copias)

    def estaba(self, p: Path) -> bool:
        """p (dentro del proyecto) o una carpeta podada que lo contiene ya estaban."""
        partes = _clave(p, self.raiz).split("/")
        if "/".join(partes) in self.rutas:
            return True
        if any(x in PODAR and "/".join(partes[:i + 1]) in self.rutas for i, x in enumerate(partes[:-1])):
            return True
        try:
            return os.lstat(p).st_ino in self.ids
        except OSError:
            return False

    def _propio(self, texto: str) -> bool:
        """¿Se puede borrar ese destino escrito en una orden? Dentro del proyecto y sin nada que ya estuviera."""
        if re.search(r"[%!$`^<>|()~]", texto):  # variables y sustituciones: no se sabe qué es
            return False
        p = Path(os.path.abspath(self.raiz / texto))
        if self.raiz not in p.parents or {".git", ".agente"} & {x.lower() for x in p.relative_to(self.raiz).parts}:
            return False
        if "*" in str(p.parent) or "?" in str(p.parent):
            return False
        if "*" in p.name or "?" in p.name:
            nombres = os.listdir(p.parent) if p.parent.is_dir() else []
            return all(self._propio(str(p.parent / n)) for n in nombres if fnmatch.fnmatch(n, p.name))
        if os.path.normcase(os.path.realpath(p)) != os.path.normcase(str(p)):  # por un enlace o una unión
            return False
        if not os.path.lexists(p):
            return True
        if self.estaba(p):
            return False
        for carpeta, sub, archivos in os.walk(p):
            for n in [*sub, *archivos]:
                hijo = os.path.join(carpeta, n)
                if (os.path.normcase(os.path.realpath(hijo)) != os.path.normcase(hijo) or self.estaba(Path(hijo))):
                    return False
        return True

    def _borra_solo_propio(self, orden: str) -> bool:
        if not (m := BORRAR.match(orden)):
            return False
        verbo, destinos, tokens = m.group(1).lower(), [], TOKEN.findall(m.group(2))
        while tokens:
            t = tokens.pop(0)
            if t.lower() == "-erroraction" and tokens:
                tokens.pop(0)
            elif OPCION.match(t):
                if verbo in ("del", "erase") and "/s" in t.lower():  # busca el nombre en todas las subcarpetas
                    return False
            else:
                destinos.append(t.strip("\"'"))
        return bool(destinos) and all(self._propio(d) for d in destinos)

    def _habia(self, p: Path) -> bool:
        """¿Borrar p se llevaría algo que no creó la tarea? Sin foto, o fuera del proyecto, todo lo que exista."""
        if not os.path.lexists(p):
            return False
        if self.rutas is None or (p != self.raiz and self.raiz not in p.parents):
            return True
        if p != self.raiz and self.estaba(p):
            return True
        return any(self.estaba(Path(carpeta, n))  # «del carpeta» borra lo de dentro
                   for carpeta, sub, archivos in os.walk(p) for n in [*sub, *archivos])

    def borra_previo(self, linea: str) -> bool:
        """¿Algún borrado de la línea, con opciones o sin ellas, toca algo que ya estaba?"""
        return any(True for _ in self.borrados(linea))

    def borrados(self, linea: str):
        """Lo que ya estaba y los borrados de la línea se llevarían (None: lo que llegue por una tubería)."""
        yield from (p for p in nombrados(linea, self.raiz) if p is None or self._habia(p))

    def sin_lo_propio(self, linea: str) -> str:
        """La línea sin los borrados que solo tocan lo creado en la tarea: lo que queda se sigue mirando."""
        if self.rutas is None:
            return linea
        limpia = SIN_SALIDA.sub("", linea)
        partes, ini = [], 0
        for m in SEPARADOR.finditer(limpia):
            if m.group(2):
                partes.append(limpia[ini:m.start()])
                ini = m.end()
        partes = [x.strip() for x in [*partes, limpia[ini:]]]
        if any(re.match(r"\(?\s*(cd|chdir|pushd|set-location|sl)\b", x, re.IGNORECASE) for x in partes):
            return linea
        resto = [x for x in partes if x and not self._borra_solo_propio(x)]
        return linea if len(resto) == len([x for x in partes if x]) else " & ".join(resto)

    def _cambiado(self, p: Path) -> bool:
        return (self.raiz in p.parents and p.is_file()
                and (not self.estaba(p) or p.stat().st_mtime >= self.desde))

    def _pruebas_nuevas(self) -> bool:
        for carpeta, sub, archivos in os.walk(self.raiz):
            sub[:] = [s for s in sub if s.lower() not in PODAR and s != ".agente"]
            if any(ARCHIVO_PRUEBA.match(a) and self._cambiado(Path(carpeta, a)) for a in archivos):
                return True
        return False

    def script_nuevo(self, lineas: list[str]) -> bool:
        """¿Alguna línea lanza un script, o unas pruebas, creados o cambiados en la tarea?"""
        if self.rutas is None:
            return False
        for linea in lineas:
            for ruta, modulo in SCRIPT.findall(linea):
                if self._cambiado(Path(os.path.abspath(self.raiz / (ruta or modulo.replace(".", "/") + ".py")))):
                    return True
            if PRUEBAS.search(linea) and self._pruebas_nuevas():
                return True
        return False

    def proteger(self, env: dict) -> dict:
        """El entorno con el que Python y Node no pueden borrar lo que ya estaba."""
        if self.rutas is None or not self.archivo.is_file():
            return env
        antes = env.get("PYTHONPATH")
        node = f'--require "{(GUARDA / "guarda.cjs").as_posix()}"'
        return dict(env, PYTHONPATH=f"{GUARDA}{os.pathsep}{antes}" if antes else str(GUARDA),
                    NODE_OPTIONS=f"{env.get('NODE_OPTIONS', '')} {node}".strip(), AURA_PREVIOS=str(self.archivo))
