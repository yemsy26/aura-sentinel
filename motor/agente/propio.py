"""Qué había en el proyecto al empezar la tarea: lo demás lo creó el agente y lo puede borrar sin permiso.

Antes, borrar su propia carpeta pedía permiso; en modo Autónomo se rechazaba y el modelo lo rodeaba con un script que sí
borraba (también habría borrado lo del usuario). Ahora lo propio se borra con la orden normal, y un script nuevo o cambiado
en la tarea no puede borrar lo que ya estaba (guarda/sitecustomize.py). Un archivo «ya estaba» si su ruta o su número de
archivo en el disco (se conserva al moverlo) estaban al empezar. Sin foto, nada se considera propio."""
import fnmatch
import json
import os
import re
import time
from pathlib import Path

from .en_curso import sello

ARCHIVO = "previos.json"  # estado del motor (estado_motor.ESTADO)
PODAR = {".git", "node_modules", ".venv", "venv", "target"}  # se anota la carpeta, no lo de dentro
MAXIMO = 50_000
GUARDA = Path(__file__).resolve().parent / "guarda"

BORRAR = re.compile(r"""^\(?\s*(?:if\s+(?:not\s+)?exist\s+(?:"[^"]*"|\S+)\s+)?\(?\s*"""
                    r"""(del|erase|rd|rmdir|rm|remove-item|ri)\b(.*?)\s*\)?$""", re.IGNORECASE)
TOKEN = re.compile(r""""[^"]*"|'[^']*'|[^\s,]+""")
OPCION = re.compile(r"^(?:(?:/[a-z](?::\w*)?)+|-[rfdv]+|-(?:recurse|force|path|literalpath)|--recursive|--force)$",
                    re.IGNORECASE)
SEPARADOR = re.compile(r"""("[^"]*"|'[^']*')|(&&|\|\||&)""")
SIN_SALIDA = re.compile(r"\s*[12]?>\s*(?:nul\b|&[12])", re.IGNORECASE)
SCRIPT = re.compile(r"""(?<![\w.-])((?:[\w.:-]+[\\/])*[\w.-]+\.(?:py|[cm]?js))(?![\w.-])|(?<=\s-m\s)([\w.]+)""")
PRUEBAS = re.compile(r"\b(?:unittest|pytest|node\s+--test)\b")
ARCHIVO_PRUEBA = re.compile(r"^(?:test.*\.py|.*_test\.py|conftest\.py|.*\.(?:test|spec)\.[cm]?js)$", re.IGNORECASE)


def _clave(p: Path, raiz: Path) -> str:
    return p.relative_to(raiz).as_posix().lower()


class Previos:
    def __init__(self, raiz: Path, dir_agente: Path):
        self.raiz, self.archivo = raiz, dir_agente / ARCHIVO
        self.rutas: set[str] | None = None
        self.ids: set[int] = set()
        self.desde = 0.0

    def tomar(self) -> None:
        rutas, ids, desde = set(), set(), time.time()
        for carpeta, sub, archivos in os.walk(self.raiz):
            if Path(carpeta) == self.raiz:
                sub[:] = [s for s in sub if s != ".agente"]
            for nombre in [*sub, *archivos]:
                p = Path(carpeta, nombre)
                rutas.add(_clave(p, self.raiz))
                try:
                    ids.add(os.lstat(p).st_ino)
                except OSError:
                    pass
            sub[:] = [s for s in sub if s.lower() not in PODAR]
            if len(rutas) > MAXIMO:
                rutas = None
                break
        self.rutas, self.ids, self.desde = rutas, ids - {0}, desde
        datos = {"sello": sello(self.archivo.parent), "raiz": str(self.raiz), "desde": desde, "ids": sorted(self.ids),
                 "rutas": None if rutas is None else sorted(rutas)}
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
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            pass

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
