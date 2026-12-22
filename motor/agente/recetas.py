"""Producir sin gastar (m4314): la panadería dejaba hornear productos que no tenían receta —24 de los 36 de ejemplo—, sin
descontar ingredientes y con coste 0, y las recetas de los demás llevaban los ingredientes de otro.

Ninguna prueba lo veía, porque con el único producto que se probaba todo cuadraba.
"""
from __future__ import annotations

import ast
import re
import sqlite3
from pathlib import Path

from .datos_sin_alta import bases_sqlite
from .modelos_orm import modelos_de
from .pedido_web import entre_parentesis, textos_de
from .proyecto import relativa
from .sin_pantalla import rutas_de

RECETA = re.compile(r"recet|recipe", re.IGNORECASE)
LEE_RECETA = re.compile(r"\b(?:FROM|JOIN)\s+\w*(?:recet|recipe)\w*|\b(?:Receta|Recipe)\w*\.query\b|\b(?:query|select)\(\s*(?:\w+\.)?(?:Receta|Recipe)"
                        r"|\.(?:recetas?|recipes?)\b(?!\()", re.IGNORECASE)
INSERTA_RECETA = re.compile(r"\bINSERT\s+INTO\s+(\w*(?:recet|recipe)\w*)\s*\(([^()]*)\)", re.IGNORECASE)
BORRA = re.compile(r"\bDELETE\s+FROM\s+\w*(?:recet|recipe)", re.IGNORECASE)
PRODUCE = re.compile(r"\bINSERT\s+INTO\s+\w*(?:producci|production|hornead|lote)\w*|\bUPDATE\s+produc\w*\s+SET\b[^;]*?(?:stock|existencia)\w*\s*=[^;]*?\+"
                     r"|\b(?:Producci[oó]n|Production|Lote|Hornada)\w*\([^)]*=", re.IGNORECASE)
DE_PRODUCTO = re.compile(r"^(?:produc\w*_id|id_produc\w*)$", re.IGNORECASE)
DE_INGREDIENTE = re.compile(r"^(?:(?:ingred|insumo|materia)\w*_id|id_(?:ingred|insumo|materia)\w*)$", re.IGNORECASE)
LOCAL = re.compile(r"^(?:local|sucursal|tienda|panaderia|sede|negocio|store|branch)_id$", re.IGNORECASE)


def _mira_vacio(f: ast.AST, nombres: set[str]) -> bool:
    """¿Alguna condición pregunta si la receta viene vacía (o si lo que se sacó de ella se quedó en nada)?

    Lo que se pregunta DENTRO del bucle que la recorre no cuenta: con la receta vacía no se llega a preguntar (m4315:
    `for r in receta: if ing["stock"] < …` apagaba el aviso)."""
    def suyo(n: ast.AST) -> bool:
        return isinstance(n, ast.Name) and n.id in nombres or isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("len", "any", "bool", "sum") \
            and bool(n.args) and any(isinstance(x, ast.Name) and x.id in nombres for x in ast.walk(n.args[0]))
    dentro = {id(x) for b in ast.walk(f) if isinstance(b, (ast.For, ast.AsyncFor)) and (LEE_RECETA.search(ast.unparse(b.iter)) or any(
        isinstance(y, ast.Name) and y.id in nombres for y in ast.walk(b.iter))) for s in b.body for x in ast.walk(s)}
    for n in ast.walk(f):
        if not isinstance(n, (ast.If, ast.IfExp, ast.While, ast.Assert)) or id(n) in dentro:
            continue
        for x in ast.walk(n.test):
            if RECETA.search(ast.unparse(x)) or suyo(x) and x in (n.test, *(v for b in ast.walk(n.test) if isinstance(b, ast.BoolOp) for v in b.values)):
                return True
            if isinstance(x, ast.UnaryOp) and isinstance(x.op, ast.Not) and suyo(x.operand):
                return True
            if isinstance(x, ast.Compare) and suyo(x.left) and any(isinstance(c, ast.Constant) and c.value in (0, 1, None) for c in x.comparators):
                return True
    return False


def _salen_de(f: ast.AST, leen: set[str]) -> set[str]:
    """Variables con la receta, y las que se van llenando al recorrerla."""
    def es_receta(v: ast.AST) -> bool:
        return bool(LEE_RECETA.search(ast.unparse(v))) or any(isinstance(n, ast.Call) and _llamada(n) in leen for n in ast.walk(v))
    nombres: set[str] = set()
    for _ in range(3):
        for n in ast.walk(f):
            if isinstance(n, ast.Assign) and (es_receta(n.value) or any(isinstance(x, ast.Name) and x.id in nombres for x in ast.walk(n.value))):
                nombres |= {x.id for t in n.targets for x in ast.walk(t) if isinstance(x, ast.Name)}
            elif isinstance(n, (ast.For, ast.AsyncFor)) and (es_receta(n.iter) or any(isinstance(x, ast.Name) and x.id in nombres for x in ast.walk(n.iter))):
                for x in (x for s in n.body for x in ast.walk(s)):
                    for t in x.targets if isinstance(x, ast.Assign) else [x.target] if isinstance(x, ast.AugAssign) else []:
                        nombres |= {y.id for y in ast.walk(t) if isinstance(y, ast.Name)}
                    if isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and x.func.attr in ("append", "add") and isinstance(x.func.value, ast.Name):
                        nombres.add(x.func.value.id)
    return nombres


def _llamada(n: ast.Call) -> str:
    return n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")


def _produce_sin_mirar(arboles: dict[Path, ast.AST]) -> tuple[Path, ast.AST] | None:
    """La función que anota la producción leyendo la receta sin que nadie pregunte si la hay."""
    funciones = [(p, f) for p, a in arboles.items() for f in ast.walk(a) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
    texto = {id(f): "\n".join([*textos_de(f), ast.unparse(f)]) for _, f in funciones}
    llama = {id(f): {_llamada(n) for n in ast.walk(f) if isinstance(n, ast.Call)} for _, f in funciones}
    leen = {f.name for _, f in funciones if LEE_RECETA.search(texto[id(f)]) and not PRODUCE.search(texto[id(f)])}
    for p, f in funciones:
        t = texto[id(f)]
        ayudas = [g for _, g in funciones if g.name in llama[id(f)] and g is not f]
        if BORRA.search(t) or not (LEE_RECETA.search(t) or llama[id(f)] & leen) or not (PRODUCE.search(t) or any(PRODUCE.search(texto[id(g)]) for g in ayudas)):
            continue
        nombres = _salen_de(f, leen)
        cerca = ayudas + [g for _, g in funciones if f.name in llama[id(g)]]
        if nombres and not _mira_vacio(f, nombres) and not any(_mira_vacio(g, _salen_de(g, leen)) for g in cerca):
            return p, f
    return None


def _columnas(con: sqlite3.Connection, tabla: str) -> list[str]:
    return [c[1] for c in con.execute(f'PRAGMA table_info("{tabla}")')]


def _en_la_base(base: Path) -> tuple[int, list[str], list[str]]:
    """(productos, los que no tienen receta, los que llevan otros ingredientes según el local) en la base con más productos."""
    mejor: tuple[int, list[str], list[str]] = (0, [], [])
    for con in bases_sqlite(base):
        try:
            tablas = [n for (n,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            productos = next((t for t in tablas if t.lower() in ("productos", "producto", "products", "product")), "")
            receta = next((t for t in tablas if RECETA.search(t) and any(DE_PRODUCTO.match(c) for c in _columnas(con, t))), "")
            if not productos or not receta:
                continue
            suyas, de_receta = _columnas(con, productos), _columnas(con, receta)
            nombre = next((c for c in suyas if c.lower() in ("nombre", "name")), "")
            if not nombre or "id" not in suyas:
                continue
            producto = next(c for c in de_receta if DE_PRODUCTO.match(c))
            activo = next((f'WHERE COALESCE("{c}", 1) NOT IN (0, \'0\')' for c in suyas if c.lower() in ("activo", "activa", "active")), "")
            todos = con.execute(f'SELECT id, "{nombre}" FROM "{productos}" {activo} ORDER BY id').fetchall()
            con_receta = {i for (i,) in con.execute(f'SELECT DISTINCT "{producto}" FROM "{receta}"')}
            if not con_receta or len(todos) <= mejor[0]:
                continue
            mejor = len(todos), [str(n) for i, n in todos if i not in con_receta], _cruzadas(con, tablas, receta, productos, nombre, suyas, de_receta)
        except sqlite3.Error:
            continue
    return mejor


def _cruzadas(con, tablas: list[str], receta: str, productos: str, nombre: str, suyas: list[str], de_receta: list[str]) -> list[str]:
    """El mismo producto en varios locales con ingredientes distintos: los id se calcularon mal al sembrar."""
    local = next((c for c in suyas if LOCAL.match(c)), "")
    ingrediente = next((c for c in de_receta if DE_INGREDIENTE.match(c)), "")
    ingredientes = next((t for t in tablas if re.match(r"(?:ingredient|insumo|materia)", t, re.IGNORECASE) and "id" in _columnas(con, t)), "")
    suyo = next((c for c in _columnas(con, ingredientes) if c.lower() in ("nombre", "name")), "") if ingredientes else ""
    if not (local and ingrediente and suyo):
        return []
    producto = next(c for c in de_receta if DE_PRODUCTO.match(c))
    lleva: dict[str, dict[object, set[str]]] = {}
    for n, donde, que in con.execute(f'SELECT p."{nombre}", p."{local}", i."{suyo}" FROM "{receta}" r JOIN "{productos}" p ON p.id = r."{producto}" '
                                     f'JOIN "{ingredientes}" i ON i.id = r."{ingrediente}"'):
        lleva.setdefault(str(n), {}).setdefault(donde, set()).add(str(que).strip().lower())
    res = []
    for n, por_local in lleva.items():
        juegos = list(dict.fromkeys(frozenset(s) for s in por_local.values()))
        if len(juegos) > 1:
            res.append(f"«{n}» ({' / '.join(', '.join(sorted(j)[:4]) for j in juegos[:2])})")
    return res if len(res) > 1 else []


def _linea_repetible(arboles: dict[Path, ast.AST], sql: list[str]) -> tuple[Path, ast.AST, str] | None:
    """La página que añade un ingrediente a una receta y lo deja poner dos veces: luego se gasta el doble (panadería m4317)."""
    modelos = modelos_de(arboles)
    textos = "\n".join([*(t for a in arboles.values() for t in textos_de(a)), *sql])
    for r in rutas_de(arboles):
        cuerpo = ast.unparse(r.funcion)
        if BORRA.search(cuerpo) or re.search(r"\.delete\(|IntegrityError", cuerpo):  # la rehace entera, o la base la rechaza
            continue
        bucle = {id(x) for n in ast.walk(r.funcion) if isinstance(n, (ast.For, ast.While, ast.comprehension)) for x in ast.walk(n)}
        for n in ast.walk(r.funcion):
            if not isinstance(n, ast.Call) or id(n) in bucle:
                continue
            if (modelo := getattr(n.func, "id", "")) in modelos and RECETA.search(modelo):
                columnas = [k.arg for k in n.keywords if k.arg]
                clase = next((k for a in arboles.values() for k in ast.walk(a) if isinstance(k, ast.ClassDef) and k.name == modelo), None)
                unica = re.search(r"UniqueConstraint|unique=True|unique_together|unique_index", ast.unparse(clase)) or len(re.findall(r"primary_key=True", ast.unparse(clase))) > 1
                mira = re.search(rf"\b{modelo}\.(?:query|select)|\b(?:query|select|get)\(\s*{modelo}\b", cuerpo)
            elif n.args and isinstance(n.args[0], ast.Constant) and (m := INSERTA_RECETA.search(str(n.args[0].value))):
                modelo, columnas = m.group(1), [c.strip() for c in m.group(2).split(",")]
                crea = re.search(rf"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"'`\[]?{re.escape(modelo)}[\"'`\]]?\s*\(", textos, re.IGNORECASE)
                unica = not crea or re.search(r"\bUNIQUE\b|PRIMARY\s+KEY\s*\(", entre_parentesis(textos, crea.end()), re.IGNORECASE) or re.search(
                    rf"UNIQUE\s+INDEX[^;]*\b{re.escape(modelo)}\b|ON\s+CONFLICT", textos, re.IGNORECASE)
                mira = re.search(rf"\bSELECT\b[^;]*?\bFROM\s+{re.escape(modelo)}\b", cuerpo, re.IGNORECASE)
            else:
                continue
            if not unica and not mira and any(DE_PRODUCTO.match(c) for c in columnas) and any(DE_INGREDIENTE.match(c) for c in columnas):
                return r.donde, n, r.regla
    return None


def recetas(raiz: Path, base: Path, arboles: dict[Path, ast.AST], sql: list[str], inf) -> None:
    if repetible := _linea_repetible(arboles, sql):
        p, n, regla = repetible
        inf.errores.append(f"{relativa(p, raiz)}:{n.lineno} — {regla} deja poner dos veces el mismo ingrediente en la receta de un producto (basta pulsar dos veces): "
                           "al producir se gasta el doble y el costo sale mal. Si ya está, corrige su cantidad en vez de añadir otra línea, y pon la "
                           "pareja producto e ingrediente como única en la base")
    if not any(RECETA.search(t) for a in arboles.values() for t in textos_de(a)):
        return
    total, sin, cruzadas = _en_la_base(base)
    if hallada := _produce_sin_mirar(arboles):
        p, f = hallada
        nombres = list(dict.fromkeys(sin))
        cuantos = f" Ahora mismo están así {len(sin)} de los {total} productos ({', '.join(nombres[:4])}{'…' if len(nombres) > 4 else ''})." if sin else ""
        (inf.errores if sin else inf.avisos).append(
            f"{relativa(p, raiz)}:{f.lineno} {f.name}() produce igual un producto que no tiene receta: suben sus existencias, no gasta ningún ingrediente y "
            f"el coste sale 0.{cuantos} Si la receta viene vacía, no lo produzcas y responde «este producto no tiene receta»"
            + ("; y da de alta las recetas que faltan en los datos de ejemplo. Compruébalo produciendo uno de ellos" if sin else ""))
    if cruzadas:
        inf.avisos.append("El mismo producto lleva ingredientes distintos según el local: " + "; ".join(cruzadas[:3]) + ". Si no es a propósito, los datos "
                          "de ejemplo se sembraron con los id calculados a mano: busca cada producto y cada ingrediente por su nombre y su local")
