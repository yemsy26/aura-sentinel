"""Pruebas que se vieron fallar y después se quitaron.

m4334: el modelo reescribió tests/test_taller.py sin test_entregar_orden, que fallaba porque no se podía entregar ninguna
orden; las demás pasaron y nada lo dijo. Se apunta cada prueba que falla (en ejecutar y en verificar), se olvida cuando una
corrida la da por buena y, si deja de existir mientras seguía fallando, se avisa al modelo y al usuario.
"""
from __future__ import annotations

import ast
import json
import os
import re
from pathlib import Path

from .proyecto import IGNORAR

ARCHIVO = "pruebas_rotas.json"
AVISO = ("\n[OJO: has quitado o renombrado pruebas que fallaban la última vez que se ejecutaron: {}. Quitar una prueba no arregla lo que "
         "comprobaba: restáurala y arregla el programa (o la propia prueba, si es ella la que está mal). Si la quitas a "
         "propósito, dilo al terminar y por qué.]")

_UNITTEST = re.compile(r"^(?:FAIL|ERROR): (test\w*) \(([\w.]+)\)", re.MULTILINE)
_PYTEST = re.compile(r"^(?:FAILED|ERROR) (\S+?\.py)::(?:\w+::)*(test\w*)", re.MULTILINE)
_BIEN_UNITTEST = re.compile(r"^(test\w*) \(([\w.]+)\) \.\.\. ok\b", re.MULTILINE)
_BIEN_PYTEST = re.compile(r"(\S+?\.py)::(?:\w+::)*(test\w*)(?:\[\S*\])? PASSED")
# La corrida llegó al veredicto: solo entonces lo que no figura como fallo pasó
_VEREDICTO = re.compile(r"^Ran [1-9]\d* tests? in [\s\S]*?^(?:OK|FAILED)\b|\b\d+ (?:passed|failed)\b[^\n]*\bin \d+\.\d+s", re.MULTILINE)
_SIN_CARGAR = re.compile(r"_FailedTest|ERROR collecting|Interrupted:|(?:setUp|tearDown)(?:Class|Module) \(")
_PARA_PRONTO = re.compile(r"(?<!\S)(?:-x|--exitfirst|--maxfail\S*|-f|--failfast)(?!\S)")


def _definidas(raiz: Path) -> tuple[dict[str, dict[str, int]], set[str]]:
    """{nombre de prueba: {archivo sin .py: veces}} y los archivos que ahora no se pueden leer (a medio escribir)."""
    defs: dict[str, dict[str, int]] = {}
    rotos: set[str] = set()
    for carpeta, dirs, nombres in os.walk(raiz):
        dirs[:] = [d for d in dirs if d not in IGNORAR and not d.startswith(".")]
        for n in nombres:
            if not n.endswith(".py"):
                continue
            try:
                texto = (Path(carpeta) / n).read_text(encoding="utf-8-sig", errors="replace")
                if "def test" not in texto:
                    continue
                arbol = ast.parse(texto)
            except (OSError, SyntaxError, ValueError, RecursionError):
                rotos.add(n[:-3])
                continue
            for nodo in ast.walk(arbol):
                if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)) and nodo.name.startswith("test"):
                    veces = defs.setdefault(nodo.name, {})
                    veces[n[:-3]] = veces.get(n[:-3], 0) + 1
    return defs, rotos


def _leer(dir_agente: Path) -> dict[str, int]:
    try:
        datos = json.loads((dir_agente / ARCHIVO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return datos if isinstance(datos, dict) else {}


def _guardar(dir_agente: Path, datos: dict[str, int]) -> None:
    try:
        if datos:
            dir_agente.mkdir(parents=True, exist_ok=True)
            (dir_agente / ARCHIVO).write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
        else:
            (dir_agente / ARCHIVO).unlink(missing_ok=True)
    except OSError:
        pass


def olvidar(dir_agente: Path) -> None:
    _guardar(dir_agente, {})


def _sigue(clave: str, veces: int, defs: dict, rotos: set) -> bool:
    """¿La prueba sigue ahí? En su archivo, movida a otro (no hay menos con ese nombre) o en un archivo que no se lee."""
    archivo, nombre = clave.split("::", 1)
    donde = defs.get(nombre, {})
    return archivo in donde or archivo in rotos or sum(donde.values()) >= veces


def _cubre(comando: str, clave: str, defs: dict) -> bool:
    """¿La orden ejecutaba esa prueba? Sin nombrar archivo ni prueba (discover, pytest a secas) se ejecutan todas."""
    archivo, nombre = clave.split("::", 1)
    if m := re.search(r"(?<!\S)-k[ =]?[\"']?(\w+)", comando):
        return m[1] in nombre
    palabras = set(re.findall(r"\w+", comando))
    if nombradas := palabras & set(defs):
        return nombre in nombradas
    if nombrados := palabras & {a for donde in defs.values() for a in donde}:
        return archivo in nombrados
    return True


def anotar(raiz: Path, dir_agente: Path, comando: str, codigo: int | None, salida: str) -> None:
    """Apunta lo que falló en esta corrida y olvida lo que la corrida dio por bueno."""
    salida = salida.replace("\r\n", "\n")
    fallan = [(m[1], m[2].split(".")) for m in _UNITTEST.finditer(salida)]
    fallan += [(m[2], [Path(m[1].replace("\\", "/")).stem]) for m in _PYTEST.finditer(salida)]
    bien = [(m[1], m[2].split(".")) for m in _BIEN_UNITTEST.finditer(salida)]
    bien += [(m[2], [Path(m[1].replace("\\", "/")).stem]) for m in _BIEN_PYTEST.finditer(salida)]
    datos = _leer(dir_agente)
    veredicto = codigo is not None and bool(_VEREDICTO.search(salida))
    if not (fallan or (datos and (bien or veredicto))):
        return
    defs, rotos = _definidas(raiz)
    nuevas = {f"{archivo}::{nombre}": sum(defs[nombre].values())
              for nombre, partes in fallan for archivo in defs.get(nombre, {}) if archivo in partes}
    completa = veredicto and (codigo == 0 or not (_PARA_PRONTO.search(comando) or _SIN_CARGAR.search(salida)))
    pasadas = {f"{archivo}::{nombre}" for nombre, partes in bien for archivo in partes}
    for clave, veces in list(datos.items()):
        # La que ya no existe no se olvida aunque todo pase: es justo la que hay que contar
        if clave not in nuevas and _sigue(clave, veces, defs, rotos) and (
                clave in pasadas or (completa and _cubre(comando, clave, defs))):
            del datos[clave]
    _guardar(dir_agente, {**datos, **nuevas})


def quitadas(raiz: Path, dir_agente: Path) -> list[str]:
    """Las que fallaban la última vez y ya no existen, como «test_x (test_a.py)»."""
    datos = _leer(dir_agente)
    if not datos:
        return []
    defs, rotos = _definidas(raiz)
    return sorted(f"{clave.split('::')[1]} ({clave.split('::')[0]}.py)"
                  for clave, veces in datos.items() if not _sigue(clave, veces, defs, rotos))
