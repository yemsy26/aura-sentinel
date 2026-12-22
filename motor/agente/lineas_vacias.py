"""Registros que se guardan aunque ninguna de sus líneas sea válida (panadería m4323).

En la producción de la panadería r11 el bucle salta las filas con cantidad vacía, negativa o que no es número (``continue``) y las
buenas se van sumando a un diccionario. Después se guarda la cabecera (``INSERT INTO producciones``) sin mirar si el diccionario
quedó vacío: mandar «-1», «0» o «abc» registraba una producción sin nada, con su fecha y su usuario, y se veía en los informes.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .local_unico import Funcion
from .pedidos_mal import de_la_peticion
from .proyecto import relativa
from .sin_pantalla import rutas_de

INSERTA = re.compile(r"(?i)\bINSERT\s+(?:OR\s+\w+\s+)?INTO\b")
LLENA = ("append", "add", "update", "extend", "setdefault", "insert")
INTERNAS = {"len", "bool", "any", "all", "sum", "max", "min", "list", "dict", "set", "tuple", "sorted", "enumerate", "zip", "float",
            "int", "str", "print", "isinstance", "round", "abs", "range", "reversed", "map", "filter", "repr", "type"}


def _nombres(e: ast.AST) -> set[str]:
    return {x.id for x in ast.walk(e) if isinstance(x, ast.Name)}


def _contenedor_vacio(v: ast.AST) -> bool:
    if isinstance(v, ast.Dict):
        return not v.keys
    if isinstance(v, (ast.List, ast.Set)):
        return not v.elts
    return (isinstance(v, ast.Call) and not v.args and not v.keywords and ast.unparse(v.func).split(".")[-1] in ("dict", "list", "set", "defaultdict", "Counter", "OrderedDict")
            ) or (isinstance(v, ast.Call) and ast.unparse(v.func).split(".")[-1] == "defaultdict")


def _sin_anidar(cuerpo: list[ast.stmt]):
    """Las sentencias de un bucle sin entrar en otros bucles ni en funciones."""
    for s in cuerpo:
        yield s
        if isinstance(s, (ast.For, ast.While, ast.AsyncFor, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        for campo in ("body", "orelse", "finalbody"):
            yield from _sin_anidar(getattr(s, campo, []) or [])
        for h in getattr(s, "handlers", []) or []:
            yield from _sin_anidar(h.body)


def _llena(s: ast.AST, c: str) -> bool:
    """¿La sentencia añade algo al contenedor `c` (`c[k] = ...`, `c[k] += ...`, `c.append(...)`)?"""
    if isinstance(s, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
        destinos = s.targets if isinstance(s, ast.Assign) else [s.target]
        return any(isinstance(d, ast.Subscript) and isinstance(d.value, ast.Name) and d.value.id == c for d in destinos)
    return (isinstance(s, ast.Expr) and isinstance(s.value, ast.Call) and isinstance(s.value.func, ast.Attribute) and s.value.func.attr in LLENA
            and isinstance(s.value.func.value, ast.Name) and s.value.func.value.id == c)


def _pregunta(t: ast.AST, ns: set[str]) -> bool:
    """¿La condición mira si el contenedor (o algo sacado de él) está vacío o es cero?"""
    if isinstance(t, ast.Name):
        return t.id in ns
    if isinstance(t, ast.UnaryOp):
        return _pregunta(t.operand, ns)
    if isinstance(t, ast.BoolOp):
        return any(_pregunta(v, ns) for v in t.values)
    if isinstance(t, ast.NamedExpr):
        return _pregunta(t.value, ns)
    if isinstance(t, ast.Call):
        if isinstance(t.func, ast.Attribute) and isinstance(t.func.value, ast.Name) and t.func.value.id in ns:
            return t.func.attr in ("keys", "values", "items")
        return ast.unparse(t.func) in ("len", "bool", "any", "all", "sum", "max", "min") and any(_nombres(a) & ns for a in t.args)
    if isinstance(t, ast.Compare):
        if all(isinstance(o, (ast.In, ast.NotIn)) for o in t.ops):
            return False  # «x in c» pregunta por una clave, no por si hay algo
        return any(_pregunta(p, ns) for p in [t.left, *t.comparators])
    return False


def _tests(f: ast.AST, desde: int):
    for n in ast.walk(f):
        if getattr(n, "lineno", 0) < desde:
            continue
        if isinstance(n, (ast.If, ast.IfExp, ast.Assert, ast.While)):
            yield n.test
        elif isinstance(n, ast.comprehension):
            yield from n.ifs


def _derivados(f: ast.AST, c: str, desde: int) -> set[str]:
    ns = {c}
    for _ in range(3):
        for n in ast.walk(f):
            if isinstance(n, ast.Assign) and getattr(n, "lineno", 0) >= desde and _nombres(n.value) & ns:
                ns |= {d.id for d in n.targets if isinstance(d, ast.Name)}
    return ns


def _inserta(n: ast.AST) -> bool:
    if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)):
        return False
    if n.func.attr in ("execute", "executemany", "executescript"):
        return bool(n.args) and bool(INSERTA.search(ast.unparse(n.args[0])))
    return n.func.attr in ("add", "add_all", "create", "bulk_create") and bool(re.search(r"session|objects|\bdb\b", ast.unparse(n.func.value)))


def _inserciones(n: ast.AST, ns: set[str], desde: int, en_su_bucle: bool = False):
    """Los INSERT que se ejecutan aunque el contenedor esté vacío (los de un bucle sobre él no se ejecutan)."""
    for h in ast.iter_child_nodes(n):
        propio = en_su_bucle or (isinstance(h, (ast.For, ast.AsyncFor)) and bool(_nombres(h.iter) & ns))
        if getattr(h, "lineno", 0) >= desde and not propio and _inserta(h):
            yield h
        yield from _inserciones(h, ns, desde, propio)


def _huecos(f: ast.AST, funciones: dict[str, ast.AST]) -> list[tuple[int, str, int]]:
    sucias = de_la_peticion(f, {a.arg for a in f.args.args})
    huecos = []
    for bucle in (n for n in ast.walk(f) if isinstance(n, (ast.For, ast.AsyncFor))):
        if not (_nombres(bucle.iter) & sucias or re.search(r"\brequest\.|get_json", ast.unparse(bucle.iter))):
            continue
        dentro = list(_sin_anidar(bucle.body))
        salta = any(isinstance(s, ast.Continue) for s in dentro)
        anidadas = {id(x) for g in dentro if isinstance(g, (ast.If, ast.Try)) for x in ast.walk(g)}
        contenedores = {s.targets[0].id for s in ast.walk(f) if isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name)
                        and s.lineno < bucle.lineno and _contenedor_vacio(s.value)}
        for c in sorted(contenedores):
            if not any(_llena(s, c) and (salta or id(s) in anidadas) for s in dentro):
                continue
            fin = bucle.end_lineno or bucle.lineno
            ns = _derivados(f, c, bucle.lineno)
            if any(_pregunta(t, ns) for t in _tests(f, fin + 1)):
                continue
            if any(isinstance(x, ast.Call) and isinstance(x.func, ast.Name) and x.func.id in funciones and x.func.id not in INTERNAS
                   and any(_nombres(a) & ns for a in [*x.args, *(k.value for k in x.keywords)]) for x in ast.walk(f) if getattr(x, "lineno", 0) > fin):
                continue  # se lo pasa a una función de la casa, que seguramente lo comprueba
            if (ins := list(_inserciones(f, ns, fin + 1))):
                huecos.append((ins[0].lineno, c, bucle.lineno))
    return huecos


def lineas_vacias(raiz: Path, arboles: dict[Path, ast.AST], inf) -> None:
    funciones = {f.name: f for a in arboles.values() for f in ast.walk(a) if isinstance(f, Funcion)}
    donde = {id(f): p for p, a in arboles.items() for f in ast.walk(a) if isinstance(f, Funcion)}
    hallazgos: list[tuple[Path, int, str, str]] = []
    for r in rutas_de(arboles):
        f = r.funcion
        if not re.search(r"\brequest\.|get_json", ast.unparse(f)):
            continue
        if (h := _huecos(f, funciones)):
            hallazgos.append((donde.get(id(f), r.donde), h[0][0], f.name, h[0][1]))
    if hallazgos:
        p, linea, _, _ = hallazgos[0]
        lista = ", ".join(f"{n}() con «{c}»" for _, _, n, c in hallazgos[:6])
        inf.errores.append(f"{relativa(p, raiz)}:{linea} — {len(hallazgos)} ruta(s) guardan el registro aunque ninguna línea sea válida ({lista}): el bucle salta "
                           "las filas con cantidad vacía, negativa o que no es número y, si todas se saltan, el registro se guarda igual, vacío. Después del bucle "
                           "rechaza con 400 y un mensaje claro cuando no quede ninguna línea válida, antes de guardar nada ni tocar existencias; pruébalo mandando "
                           "solo «-1», «0» o «abc»")
