"""Lo que se lee con sqlite3 (`sqlite3.Row`) no se puede cambiar ni tiene `.get()`: `encargo["detalles"] = …` sobre una fila va
bien con la tabla vacía y da 500 para siempre en cuanto se guarda el primer registro (panadería, m4316)."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .proyecto import relativa

LEE = {"fetchall", "fetchone", "fetchmany", "execute"}
# lo que un diccionario tiene y una fila no (ni una lista de filas, así que da igual cuál de las dos sea)
DE_DICCIONARIO = {"get", "items", "values", "update", "setdefault"}
OTRA_BASE = re.compile(r"^\s*(?:import|from)\s+(?:pymysql|MySQLdb|mysql|psycopg2?|asyncpg|aiosqlite|flask_mysqldb|cs50|dataset|records|sqlalchemy|flask_sqlalchemy|peewee)\b", re.MULTILINE)
Funcion = (ast.FunctionDef, ast.AsyncFunctionDef)


def _propios(f: ast.AST) -> list[ast.AST]:
    """Los nodos de `f`, sin los de las funciones que lleva dentro."""
    res, pila = [], list(ast.iter_child_nodes(f))
    while pila:
        n = pila.pop()
        res.append(n)
        if not isinstance(n, (*Funcion, ast.Lambda, ast.ClassDef)):
            pila += ast.iter_child_nodes(n)
    return res


def _origenes(f: ast.AST, nodos: list[ast.AST]) -> dict[str, list[ast.AST | None]]:
    """{variable: de dónde sale cada vez}. None es «de otro sitio»: con eso ya no se dice nada de ella."""
    res: dict[str, list[ast.AST | None]] = {}

    def apunta(destino: ast.AST, valor: ast.AST | None) -> None:
        if isinstance(destino, ast.Name):
            res.setdefault(destino.id, []).append(valor)
        elif isinstance(destino, (ast.Tuple, ast.List)):
            contada = isinstance(valor, ast.Call) and getattr(valor.func, "id", "") == "enumerate" and valor.args and len(destino.elts) == 2
            for i, x in enumerate(destino.elts):
                apunta(x, valor.args[0] if contada and i else None)
        elif isinstance(destino, ast.Starred):
            apunta(destino.value, None)

    for a in (n for n in ast.walk(f.args) if isinstance(n, ast.arg)) if isinstance(f, Funcion) else ():
        res[a.arg] = [None]
    for n in nodos:
        if isinstance(n, ast.Assign):
            for t in n.targets:
                apunta(t, n.value)
        elif isinstance(n, (ast.AnnAssign, ast.NamedExpr)) and n.value:
            apunta(n.target, n.value)
        elif isinstance(n, ast.AugAssign):
            apunta(n.target, None)
        elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
            apunta(n.target, n.iter)
        elif isinstance(n, ast.withitem) and n.optional_vars:
            apunta(n.optional_vars, None)
    return res


def _es_fila(v: ast.AST | None, filas: set[str], lectoras: dict[str, bool]) -> bool:
    if isinstance(v, ast.BoolOp):
        return any(_es_fila(x, filas, lectoras) for x in v.values) and all(_es_fila(x, filas, lectoras) or _vacio(x) for x in v.values)
    if isinstance(v, ast.IfExp):
        return any(_es_fila(x, filas, lectoras) for x in (v.body, v.orelse)) and all(
            _es_fila(x, filas, lectoras) or _vacio(x) for x in (v.body, v.orelse))
    if isinstance(v, ast.Name):
        return v.id in filas
    if isinstance(v, ast.Subscript):  # filas[0]
        return isinstance(v.value, ast.Name) and v.value.id in filas and isinstance(v.slice, ast.Constant) and isinstance(v.slice.value, int)
    if isinstance(v, ast.Call):
        nombre = v.func.attr if isinstance(v.func, ast.Attribute) else getattr(v.func, "id", "")
        return lectoras.get(nombre, isinstance(v.func, ast.Attribute) and nombre in LEE)
    return False


def _vacio(v: ast.AST | None) -> bool:
    return isinstance(v, ast.Constant) and v.value is None or isinstance(v, (ast.List, ast.Tuple)) and not v.elts


def _filas(f: ast.AST, nodos: list[ast.AST], lectoras: dict[str, bool]) -> set[str]:
    """Las variables de `f` que solo pueden ser una fila de sqlite3 (o una lista de ellas)."""
    origen, filas = _origenes(f, nodos), set()
    while True:
        mas = {k for k, vs in origen.items() if any(_es_fila(v, filas, lectoras) for v in vs)
               and all(_es_fila(v, filas, lectoras) or _vacio(v) for v in vs)} - filas
        if not mas:
            return filas
        filas |= mas


def _lectoras(funciones: list[ast.AST]) -> dict[str, bool]:
    """{función del proyecto: ¿devuelve siempre filas tal cual?} Un `query()` que ya las pasa a dict no cuenta."""
    res = {f.name: False for f in funciones}
    for _ in range(3):
        nuevo: dict[str, bool] = {}
        for f in funciones:
            nodos = _propios(f)
            dev = [n.value for n in nodos if isinstance(n, ast.Return) and n.value is not None]
            filas = _filas(f, nodos, res)
            bien = any(_es_fila(v, filas, res) for v in dev) and all(_es_fila(v, filas, res) or _vacio(v) for v in dev)
            nuevo[f.name] = bien and nuevo.get(f.name, True)
        if nuevo == res:
            break
        res = nuevo
    return res


def fila_fija(raiz: Path, arboles: dict[Path, ast.AST], inf) -> None:
    textos = {p: ast.unparse(a) for p, a in arboles.items()}
    if not any(re.search(r"\bsqlite3\b", t) for t in textos.values()) or any(OTRA_BASE.search(t) for t in textos.values()):
        return
    if any(m[1] not in ("sqlite3.Row", "Row", "None") for t in textos.values() for m in re.finditer(r"\brow_factory\s*=\s*(\S+)", t)):
        return  # con una fábrica propia las filas ya son diccionarios
    lectoras = _lectoras([n for a in arboles.values() for n in ast.walk(a) if isinstance(n, Funcion)])
    for p, arbol in arboles.items():
        for f in [n for n in ast.walk(arbol) if isinstance(n, Funcion)]:
            nodos = _propios(f)
            filas, vistas = _filas(f, nodos, lectoras), set()
            for n in sorted((x for x in nodos if hasattr(x, "lineno")), key=lambda x: x.lineno):
                if isinstance(n, ast.Subscript) and isinstance(n.ctx, (ast.Store, ast.Del)) and isinstance(n.value, ast.Name):
                    nombre, hace = n.value.id, f"cambia una fila leída de la base ({ast.unparse(n)} = …)"
                elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in DE_DICCIONARIO and isinstance(n.func.value, ast.Name):
                    nombre, hace = n.func.value.id, f"usa {ast.unparse(n.func)}() con una fila leída de la base"
                else:
                    continue
                if nombre not in filas or nombre in vistas:
                    continue
                vistas.add(nombre)
                inf.errores.append(
                    f"{relativa(p, raiz)}:{n.lineno} {f.name}() {hace}, y las filas de sqlite3 ni se cambian ni son diccionarios: con la "
                    f"tabla vacía parece que va bien, pero en cuanto haya UN registro dará error 500 siempre. Pásala antes a diccionario "
                    f"(dict({nombre})) o convierte la lista al leerla: [dict(x) for x in …fetchall()]")
