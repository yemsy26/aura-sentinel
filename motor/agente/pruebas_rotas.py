"""Pruebas que se vieron fallar y después se quitaron o se aflojaron.

m4334: el modelo reescribió tests/test_taller.py sin test_entregar_orden, que fallaba porque no se podía entregar ninguna
orden; las demás pasaron y nada lo dijo. Se apunta cada prueba que falla (en ejecutar y en verificar), se olvida cuando una
corrida la da por buena y, si deja de existir mientras seguía fallando, se avisa al modelo y al usuario.

m4344: `assert quemado_alta < quemado_baja` fallaba (1 < 1), el modelo lo cambió a `<=` y cerró TERMINADO. De cada prueba que
falla se guarda lo que comprobaba; si después exige menos, se avisa igual y no se olvida aunque pase.
"""
from __future__ import annotations

import ast
import json
import os
import re
from collections import Counter
from pathlib import Path

from .proyecto import IGNORAR

ARCHIVO = "pruebas_rotas.json"
AVISO = ("\n[OJO: has quitado o renombrado pruebas que fallaban la última vez que se ejecutaron: {}. Quitar una prueba no arregla lo que "
         "comprobaba: restáurala y arregla el programa (o la propia prueba, si es ella la que está mal). Si la quitas a "
         "propósito, dilo al terminar y por qué.]")

AVISO_FLOJA = ("\n[OJO: has aflojado pruebas que fallaban: {}. Que pasen así no arregla lo que comprobaban: deja la comprobación como "
               "estaba y arregla el programa. Si la que estaba mal era la prueba, dilo al terminar y por qué.]")
_DE_UNITTEST = {"assertEqual": "Eq", "assertLess": "Lt", "assertLessEqual": "LtE", "assertGreater": "Gt",
                "assertGreaterEqual": "GtE", "assertIn": "In"}
_VUELTA = {"Gt": "Lt", "GtE": "LtE"}  # a > b se guarda como b < a

_UNITTEST = re.compile(r"^(?:FAIL|ERROR): (test\w*) \(([\w.]+)\)", re.MULTILINE)
_PYTEST = re.compile(r"^(?:FAILED|ERROR) (\S+?\.py)::(?:\w+::)*(test\w*)", re.MULTILINE)
_BIEN_UNITTEST = re.compile(r"^(test\w*) \(([\w.]+)\) \.\.\. ok\b", re.MULTILINE)
_BIEN_PYTEST = re.compile(r"(\S+?\.py)::(?:\w+::)*(test\w*)(?:\[\S*\])? PASSED")
# La corrida llegó al veredicto: solo entonces lo que no figura como fallo pasó
_VEREDICTO = re.compile(r"^Ran [1-9]\d* tests? in [\s\S]*?^(?:OK|FAILED)\b|\b\d+ (?:passed|failed)\b[^\n]*\bin \d+\.\d+s", re.MULTILINE)
_SIN_CARGAR = re.compile(r"_FailedTest|ERROR collecting|Interrupted:|(?:setUp|tearDown)(?:Class|Module) \(")
_PARA_PRONTO = re.compile(r"(?<!\S)(?:-x|--exitfirst|--maxfail\S*|-f|--failfast)(?!\S)")


def _comparacion(o: str, op: str, a: ast.expr, b: ast.expr) -> list[str]:
    a, b = ast.dump(a), ast.dump(b)
    if op in _VUELTA:
        op, a, b = _VUELTA[op], b, a
    return [o + op, a, b]


def _comparaciones(expr: ast.expr, o: str = "") -> list[list[str]]:
    """[operador, izquierda, derecha] de cada comparación de la expresión; las que están dentro de un «or» llevan «o:»."""
    if isinstance(expr, ast.BoolOp):
        o = "o:" if isinstance(expr.op, ast.Or) else o
        return [c for v in expr.values for c in _comparaciones(v, o)]
    if not isinstance(expr, ast.Compare):
        return []
    lados = [expr.left, *expr.comparators]
    return [_comparacion(o, type(op).__name__, a, b) for op, a, b in zip(expr.ops, lados, lados[1:])]


def _exige(prueba: ast.FunctionDef | ast.AsyncFunctionDef, de_clase: list[ast.expr]) -> dict:
    """Lo que comprueba una prueba, para saber después si exige menos."""
    n = siempre = 0
    comps: list[list[str]] = []
    salta = any(re.search("skip|xfail", ast.dump(d), re.IGNORECASE) for d in [*prueba.decorator_list, *de_clase])
    for nodo in ast.walk(prueba):
        if isinstance(nodo, ast.Assert):
            expr = nodo.test
        elif isinstance(nodo, ast.Call) and isinstance(nodo.func, (ast.Attribute, ast.Name)):
            nombre = nodo.func.attr if isinstance(nodo.func, ast.Attribute) else nodo.func.id
            salta = salta or nombre in ("skip", "skipTest", "xfail")
            if not re.match(r"assert|fail$|raises$", nombre):
                continue
            expr = nodo.args[0] if nombre == "assertTrue" and nodo.args else None
            if nombre in _DE_UNITTEST and len(nodo.args) >= 2:
                comps.append(_comparacion("", _DE_UNITTEST[nombre], *nodo.args[:2]))
        else:
            continue
        n += len(expr.values) if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And) else 1
        if isinstance(expr, ast.Constant) and expr.value:
            siempre += 1
        elif expr is not None:
            comps += _comparaciones(expr)
    return {"n": n, "siempre": siempre, "salta": salta, "comps": comps}


def _aflojada(antes: dict, ahora: dict) -> str:
    """En qué exige menos que cuando fallaba; «» si no exige menos."""
    if ahora["salta"] and not antes["salta"]:
        return "ahora se salta"
    if ahora["siempre"] > antes["siempre"]:
        return "tiene una comprobación que siempre se cumple"
    eran, son = (Counter(map(tuple, x["comps"])) for x in (antes, ahora))
    perdidas = list((eran - son).elements())
    for op, a, b in (son - eran).elements():
        for vop, va, vb in perdidas:
            if (vop, op) == ("Lt", "LtE") and (a, b) == (va, vb):
                return "ahora también vale que sean iguales"
            # Un valor suelto repetido (0, "") no basta para decir que es la misma comprobación
            if vop == "Eq" and op in ("LtE", "In") and {x for x in (a, b) if not x.startswith("Constant(")} & {va, vb}:
                return "ya no exige el valor exacto"
            if op.startswith("o:") and not vop.startswith("o:") and {a, b} == {va, vb}:
                return "ahora vale otra alternativa (or)"
    if ahora["n"] < antes["n"]:
        return f"comprueba menos cosas ({antes['n']} → {ahora['n']})"
    return ""


def _floja(clave: str, dato: dict, exigen: dict) -> str:
    archivo, nombre = clave.split("::", 1)
    ahora = exigen.get((archivo, nombre))
    return _aflojada(dato["exige"], ahora) if dato["exige"] and ahora else ""


def _definidas(raiz: Path) -> tuple[dict[str, dict[str, int]], set[str], dict[tuple[str, str], dict]]:
    """{nombre de prueba: {archivo sin .py: veces}}, los archivos que ahora no se pueden leer (a medio escribir) y lo que
    comprueba cada prueba."""
    defs: dict[str, dict[str, int]] = {}
    exigen: dict[tuple[str, str], dict] = {}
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
            de_clase = {id(f): c.decorator_list for c in ast.walk(arbol) if isinstance(c, ast.ClassDef) for f in c.body}
            for nodo in ast.walk(arbol):
                if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)) and nodo.name.startswith("test"):
                    veces = defs.setdefault(nodo.name, {})
                    veces[n[:-3]] = veces.get(n[:-3], 0) + 1
                    exige = _exige(nodo, de_clase.get(id(nodo), []))
                    if otra := exigen.get((n[:-3], nodo.name)):  # el mismo nombre en dos clases: se suman
                        exige = {k: exige[k] + otra[k] if k != "salta" else exige[k] or otra[k] for k in exige}
                    exigen[n[:-3], nodo.name] = exige
    return defs, rotos, exigen


def _leer(dir_agente: Path) -> dict[str, dict]:
    try:
        datos = json.loads((dir_agente / ARCHIVO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(datos, dict):
        return {}
    # Un registro de una versión anterior solo guardaba las veces
    return {k: v if isinstance(v, dict) else {"veces": v, "exige": None} for k, v in datos.items()}


def _guardar(dir_agente: Path, datos: dict[str, dict]) -> None:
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
    defs, rotos, exigen = _definidas(raiz)
    nuevas = {f"{archivo}::{nombre}": {"veces": sum(defs[nombre].values()), "exige": exigen.get((archivo, nombre))}
              for nombre, partes in fallan for archivo in defs.get(nombre, {}) if archivo in partes}
    completa = veredicto and (codigo == 0 or not (_PARA_PRONTO.search(comando) or _SIN_CARGAR.search(salida)))
    pasadas = {f"{archivo}::{nombre}" for nombre, partes in bien for archivo in partes}
    for clave, dato in list(datos.items()):
        # La que ya no existe no se olvida aunque todo pase: es justo la que hay que contar. La que pasa aflojada, tampoco
        if clave not in nuevas and _sigue(clave, dato["veces"], defs, rotos) and (
                clave in pasadas or (completa and _cubre(comando, clave, defs))) and not _floja(clave, dato, exigen):
            del datos[clave]
    for clave, dato in nuevas.items():
        if clave in datos:  # manda lo que comprobaba la primera vez que se vio fallar
            dato["exige"] = datos[clave]["exige"] or dato["exige"]
        datos[clave] = dato
    _guardar(dir_agente, datos)


def quitadas(raiz: Path, dir_agente: Path) -> list[str]:
    """Las que fallaban la última vez y ya no existen, como «test_x (test_a.py)»."""
    datos = _leer(dir_agente)
    if not datos:
        return []
    defs, rotos, _ = _definidas(raiz)
    return sorted(f"{clave.split('::')[1]} ({clave.split('::')[0]}.py)"
                  for clave, dato in datos.items() if not _sigue(clave, dato["veces"], defs, rotos))


def aflojadas(raiz: Path, dir_agente: Path) -> list[str]:
    """Las que fallaban y ahora exigen menos, como «test_x (test_a.py): ahora se salta»."""
    datos = _leer(dir_agente)
    if not datos:
        return []
    exigen = _definidas(raiz)[2]
    return sorted(f"{clave.split('::')[1]} ({clave.split('::')[0]}.py): {que}"
                  for clave, dato in datos.items() if (que := _floja(clave, dato, exigen)))
