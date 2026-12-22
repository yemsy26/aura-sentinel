"""Mermas y producción que cambian las existencias de otro local con solo cambiar el id (panadería m4320).

La panadería r9 descontaba la merma con ``UPDATE productos SET stock = stock - ? WHERE id=?``: con el id de un pan de otra
panadería, el panadero del Centro bajaba las existencias del Norte. La venta sí miraba ``AND panaderia_id=?``; la merma y la
producción, no.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .local_unico import LOCALES, Funcion
from .pedidos_mal import de_la_peticion
from .proyecto import relativa
from .sin_pantalla import rutas_de
from .stock_comun import STOCK, columnas

CAMBIA = re.compile(r"\bUPDATE\s+[\"'`\[]?(\w+)[\"'`\]]?\s+SET\s+[^;]*?\bWHERE\s+(?:\w+\.)?id\s*=\s*(?:\?|%s|:\w+)\s*;?\s*$", re.IGNORECASE)
EXISTENCIAS = re.compile(r"\bSET\s+[^;]*?\b(?:stock\w*|existencias?\w*)\s*=", re.IGNORECASE)
SOLO_DUENO = re.compile(r"(?i)due[nñ]os?|admin\w*|owners?|super\w*")


def de_local(col: str) -> bool:
    x = re.sub(r"^id_|_id$", "", col.lower())
    return x != col.lower() and bool(LOCALES.fullmatch(x) or re.fullmatch(r"\w+er[ií]as?", x))


def alcance(f: ast.AST, funciones: dict[str, ast.AST]) -> list[ast.AST]:
    """La función y las de casa a las que llama (tres niveles)."""
    nodos, vistas = [f], {getattr(f, "name", "")}
    for _ in range(3):
        for g in list(nodos):
            for nombre in sorted(set(re.findall(r"\b(\w+)\(", ast.unparse(g))) & set(funciones) - vistas):
                vistas.add(nombre)
                nodos.append(funciones[nombre])
    return nodos


def sucio(e: ast.AST, sucias: set[str]) -> bool:
    return bool(re.search(r"\brequest\.|get_json", ast.unparse(e)) or {x.id for x in ast.walk(e) if isinstance(x, ast.Name)} & sucias)


def suciedad(nodos: list[ast.AST]) -> dict[int, set[str]]:
    """Qué nombres de cada función traen algo del cliente: la ruta (y lo que llega en la dirección) y lo que se pasa a las de casa."""
    sucias = {id(nodos[0]): de_la_peticion(nodos[0], {a.arg for a in nodos[0].args.args})}
    for g in nodos[1:]:
        params, semilla = [a.arg for a in g.args.args if a.arg not in ("self", "cls")], set()
        for h in nodos:
            for c in (x for x in ast.walk(h) if id(h) in sucias and isinstance(x, ast.Call)):
                if (c.func.id if isinstance(c.func, ast.Name) else getattr(c.func, "attr", None)) == g.name:
                    semilla |= {params[i] for i, a in enumerate(c.args) if i < len(params) and sucio(a, sucias[id(h)])}
                    semilla |= {k.arg for k in c.keywords if k.arg in params and sucio(k.value, sucias[id(h)])}
        sucias[id(g)] = de_la_peticion(g, semilla)
    return sucias


TODA_LA_TABLA = re.compile(r"(?is)^\s*SELECT\b[^;]*?\bFROM\s+[\"'`\[]?(\w+)[\"'`\]]?\s*(?:ORDER\s+BY\b[^;]*)?;?\s*$")
TODOS_ORM = re.compile(r"\b(\w+)\.query\.all\(\)|query\((\w+)\)\.all\(\)|select\((\w+)\)\)\.all\(\)")


def _a_todos(raiz: Path, p: Path, f: ast.AST, locales: dict[str, str], inf) -> None:
    """m4320: un ajuste recorre todos los locales y les pone a todos las mismas existencias (+500 en los tres)."""
    asignado = {d.id: n.value for n in ast.walk(f) if isinstance(n, ast.Assign) for d in n.targets if isinstance(d, ast.Name)}
    sucias = de_la_peticion(f, {a.arg for a in f.args.args})
    for n in (x for x in ast.walk(f) if isinstance(x, ast.For) and isinstance(x.target, ast.Name)):
        fuente = asignado.get(n.iter.id, n.iter) if isinstance(n.iter, ast.Name) else n.iter
        tablas = [m.group(1) for c in ast.walk(fuente) if isinstance(c, ast.Constant) and isinstance(c.value, str) and (m := TODA_LA_TABLA.match(c.value))]
        tablas += [x for m in TODOS_ORM.finditer(ast.unparse(fuente)) for x in m.groups() if x]
        if not any(LOCALES.fullmatch(x.lower()) for x in tablas):
            continue
        for c in (x for b in n.body for x in ast.walk(b) if isinstance(x, ast.Call) and len(x.args) > 1 and isinstance(x.args[0], ast.Constant)
                  and isinstance(x.args[0].value, str) and isinstance(x.args[1], (ast.Tuple, ast.List))):
            m = re.search(r"(?is)\bUPDATE\s+[\"'`\[]?(\w+)", c.args[0].value)
            if not m or (t := m.group(1).lower()) not in locales or not EXISTENCIAS.search(c.args[0].value) \
                    or not re.search(rf"(?is)\bWHERE\b[^;]*\b{locales[t]}\s*=", c.args[0].value):
                continue
            if any(n.target.id in {y.id for y in ast.walk(e) if isinstance(y, ast.Name)} for e in c.args[1].elts) and any(sucio(e, sucias) for e in c.args[1].elts):
                inf.errores.append(f"{relativa(p, raiz)}:{c.lineno} — {f.name}() cambia las existencias de «{t}» en todos los locales a la vez: recorre "
                                   "todos los locales y a cada uno le pone lo que llega en la petición, así un ajuste o una entrada en un local suma o "
                                   f"resta también en los demás. Cambia solo la fila del local de quien lo pide («WHERE … AND {locales[t]}=?»); pruébalo "
                                   "ajustando en un local y mirando que los otros no cambian")
                return


def _local_por_defecto(raiz: Path, p: Path, f: ast.AST, hechos: set, inf) -> None:
    """m4320: si quien lo pide no tiene local (el dueño), se usa el local 1 sin preguntar."""
    if p in hechos:
        return
    def nombre(e):
        if isinstance(e, ast.Attribute):
            return e.attr
        return e.slice.value if isinstance(e, ast.Subscript) and isinstance(e.slice, ast.Constant) and isinstance(e.slice.value, str) else ""
    def numero(e):
        return isinstance(e, ast.Constant) and type(e.value) is int and e.value > 0
    for n in ast.walk(f):
        col, k = "", None
        if isinstance(n, ast.IfExp) and numero(n.orelse):
            col, k = nombre(n.test), n.orelse.value
        elif isinstance(n, ast.BoolOp) and isinstance(n.op, ast.Or) and numero(n.values[-1]):
            col, k = nombre(n.values[0]), n.values[-1].value
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" and len(n.args) == 2 \
                and not re.match(r"request\.(?:form|args|values|json|files|cookies)\b", ast.unparse(n.func.value)) \
                and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str) and numero(n.args[1]):
            col, k = n.args[0].value, n.args[1].value
        if col and de_local(col):
            hechos.add(p)
            inf.errores.append(f"{relativa(p, raiz)}:{n.lineno} — {f.name}() usa el local {k} cuando quien lo pide no tiene local («{ast.unparse(n)[:70]}»): "
                               "el dueño (o un usuario sin local) registra ventas, cierres o producción en ese local sin elegirlo ni saberlo. Pide elegir "
                               "el local (o recházalo con un mensaje claro) en vez de suponer uno; pruébalo entrando como dueño")
            return


def otro_local(raiz: Path, base: Path, arboles: dict[Path, ast.AST], sql: list[str], inf) -> None:
    textos = [*sql, *(n.value for a in arboles.values() for n in ast.walk(a) if isinstance(n, ast.Constant) and isinstance(n.value, str) and "CREATE" in n.value.upper())]
    cols, _ = columnas(base, textos, arboles)
    locales = {t: c for t, cs in cols.items() if any(STOCK.fullmatch(x) for x in cs) for c in sorted(cs) if de_local(c)}
    if not locales:
        if any(de_local(c) for cs in cols.values() for c in cs):
            donde = {id(f): p for p, a in arboles.items() for f in ast.walk(a) if isinstance(f, Funcion)}
            hechos: set[Path] = set()
            for r in rutas_de(arboles):
                if re.search(r"\brequest\.|get_json|current_user", ast.unparse(r.funcion)):
                    _local_por_defecto(raiz, donde.get(id(r.funcion), r.donde), r.funcion, hechos, inf)
        return
    funciones = {f.name: f for a in arboles.values() for f in ast.walk(a) if isinstance(f, Funcion)}
    donde = {id(f): p for p, a in arboles.items() for f in ast.walk(a) if isinstance(f, Funcion)}
    vistos: set[tuple[str, str]] = set()
    por_defecto: set[Path] = set()
    for r in rutas_de(arboles):
        f = r.funcion
        if not re.search(r"\brequest\.|get_json", ast.unparse(f)):
            continue
        _a_todos(raiz, donde.get(id(f), r.donde), f, locales, inf)
        _local_por_defecto(raiz, donde.get(id(f), r.donde), f, por_defecto, inf)
        roles = [x for d in f.decorator_list if re.search(r"rol|role|permis", t := ast.unparse(d), re.IGNORECASE) for x in re.findall(r"['\"](\w+)['\"]", t)]
        if roles and all(SOLO_DUENO.fullmatch(x) for x in roles):
            continue  # el dueño lleva todos los locales
        nodos = alcance(f, funciones)
        cadenas = [(g, c) for g in nodos for c in ast.walk(g) if isinstance(c, ast.Constant) and isinstance(c.value, str)]
        todo = "\n".join(ast.unparse(g) for g in nodos)
        sucias = suciedad(nodos)
        llamadas = {id(a): x for g in nodos for x in ast.walk(g) if isinstance(x, ast.Call) for a in x.args[:1]}
        for g, c in cadenas:
            if not (m := CAMBIA.search(c.value.strip())) or not EXISTENCIAS.search(c.value) or (t := m.group(1).lower()) not in locales or (g.name, t) in vistos:
                continue
            if not (x := llamadas.get(id(c))) or len(x.args) < 2 or not sucio(x.args[1].elts[-1] if isinstance(x.args[1], (ast.Tuple, ast.List)) and x.args[1].elts else x.args[1], sucias.get(id(g), set())):
                continue  # el id no lo manda el cliente (sale de la base, por ejemplo)
            col = locales[t]
            if (any(re.search(rf"\b{t}\b[\s\S]*\b{col}\b", c2.value, re.IGNORECASE) for _, c2 in cadenas if re.search(r"\b(?:FROM|JOIN|UPDATE)\b", c2.value, re.IGNORECASE))
                    or re.search(rf"\[['\"]{col}['\"]\]\s*(?:!=|==)|\.{col}\s*(?:!=|==)|(?:!=|==)\s*[\w.]+\[['\"]{col}['\"]\]", todo)):
                continue  # la fila se busca (o se compara) con el local de quien la pide
            vistos.add((g.name, t))
            inf.errores.append(f"{relativa(donde.get(id(g), r.donde), raiz)}:{c.lineno} — {g.name}() (desde {f.name}()) cambia las existencias "
                               f"de «{t}» solo por su id («{' '.join(c.value.split())[:70]}») sin mirar de qué local es: si el id es de otro local (basta cambiarlo en "
                               "la petición, o que la receta apunte a un ingrediente de otro local) descuenta o suma género de ese otro local. Busca la fila con «WHERE id=? AND "
                               f"{col}=?» (el local de quien lo pide) y, si no es suyo, no cambies nada y dilo con un mensaje claro; pruébalo con el id de uno de otro local")
