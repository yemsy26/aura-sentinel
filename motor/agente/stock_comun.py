"""Un negocio de varios locales con un solo stock para todos (panadería m4319).

Lo que se hornea y lo que se vende se apunta por local, pero las existencias son una sola columna de la tabla de productos:
lo que hornea un local lo vende otro y nadie sabe qué hay en cada tienda.
"""
from __future__ import annotations

import ast
import re
import sqlite3
from pathlib import Path

from .datos_sin_alta import bases_sqlite
from .local_unico import LOCALES
from .modelos_orm import modelos_de
from .pedido_web import entre_parentesis
from .proyecto import relativa

CREA_TABLA = re.compile(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"'`\[]?(\w+)[\"'`\]]?\s*\(", re.IGNORECASE)
NO_COLUMNA = re.compile(r"(?i)foreign|primary|unique|check|constraint|index|key")
ENTRADA = re.compile(r"(?:^|_)(?:produccion(?:es)?|productions?|compras?|purchases?|entradas?|elaboracion(?:es)?|reposicion(?:es)?|"
                     r"hornead[ao]s?|lotes?|recepcion(?:es)?)(?:_|$)")
SALIDA = re.compile(r"(?:^|_)(?:ventas?|sales?|pedidos?|orders?|mermas?|salidas?|despachos?|consumos?)(?:_|$)")
PRODUCTO = re.compile(r"productos?|products?|articulos?|ingredientes?|insumos?|materias?_primas?|items?|inventarios?")
STOCK = re.compile(r"stock|stock_actual|existencias?|cantidad_(?:actual|disponible|stock)|disponibles?")
VENDIBLE = re.compile(r"productos?|products?|articulos?|items?|inventarios?")  # los ingredientes pueden estar en un almacén central
INSUMO = re.compile(r"ingredientes?|insumos?|materias?_primas?")
ALMACEN = re.compile(r"(?i)almac[eé]n|bodega|dep[oó]sito|centro_de_(?:acopio|distribucion)|\bcentral\b")  # si el código habla de uno, el stock único puede ser a propósito
POR_LOCAL = re.compile(r"(?:^|_)(?:stock|existencias?|inventarios?)(?:_|$)")


def _de_local(col: str) -> bool:
    return bool(LOCALES.fullmatch(re.sub(r"^id_|_id$", "", col.lower())))


def _de_producto(col: str) -> bool:
    return col.lower().endswith("_id") and bool(PRODUCTO.fullmatch(col.lower()[:-3]))


def columnas(base: Path, textos: list[str], arboles: dict[Path, ast.AST]) -> tuple[dict[str, set[str]], dict[str, int]]:
    """Las columnas de cada tabla (base, CREATE TABLE del código, modelos) y cuántas filas tiene cada una en la base."""
    cols: dict[str, set[str]] = {}
    filas: dict[str, int] = {}
    for con in bases_sqlite(base):
        try:
            for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                cols.setdefault(t.lower(), set()).update(r[1].lower() for r in con.execute(f'PRAGMA table_info("{t}")'))
                filas[t.lower()] = max(filas.get(t.lower(), 0), con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])
        except sqlite3.Error:
            continue
    for texto in textos:
        for m in CREA_TABLA.finditer(texto):
            for trozo in entre_parentesis(texto, m.end()).split(","):
                palabra = re.match(r"\s*[\"'`\[]?(\w+)", trozo)
                if palabra and not NO_COLUMNA.fullmatch(palabra.group(1)) and not palabra.group(1).isdigit():
                    cols.setdefault(m.group(1).lower(), set()).add(palabra.group(1).lower())
    for clase, campos in modelos_de(arboles).items():
        cols.setdefault(clase.lower(), set()).update(c.lower() for c in campos)
    return cols, filas


def stock_comun(raiz: Path, base: Path, arboles: dict[Path, ast.AST], sql: list[str], inf) -> None:
    textos = {p: p.read_text(encoding="utf-8", errors="replace") for p in arboles}
    cols, filas = columnas(base, [*textos.values(), *sql], arboles)
    locales = [t for t in cols if LOCALES.fullmatch(t)]
    if not locales or max(filas.get(t, 0) for t in locales) < 2:
        return  # ante la duda no se dice nada: sin una base con dos locales no se sabe si el negocio tiene varios
    por_local = lambda t: any(_de_local(c) for c in cols[t])
    entradas = sorted(t for t in cols if ENTRADA.search(t) and por_local(t))
    salidas = sorted(t for t in cols if SALIDA.search(t) and por_local(t))
    if not entradas or not salidas:
        return
    if any(por_local(t) and (POR_LOCAL.search(t) or any(_de_producto(c) for c in cols[t]) and any(STOCK.fullmatch(c) for c in cols[t]))
           for t in cols if t not in entradas and t not in salidas):
        return  # ya hay una tabla de existencias por local
    comunes = []
    central = any(ALMACEN.search(x) for x in [*textos.values(), *sql])
    for t in sorted(cols):
        stock = next((c for c in sorted(cols[t]) if STOCK.fullmatch(c)), None)
        if not stock or not (VENDIBLE.fullmatch(t) or INSUMO.fullmatch(t) and not central) or por_local(t):
            continue
        baja = re.compile(rf"(?is)UPDATE\s+[\"'`\[]?{t}[\"'`\]]?\s+SET\s+(?:[^;\"']*?,\s*)?{stock}\s*=\s*{stock}\s*-|\.{stock}\s*-=")
        donde = next(((p, texto.count("\n", 0, m.start()) + 1) for p, texto in textos.items() if (m := baja.search(texto))), None)
        if donde:
            comunes.append((t, stock, donde))
    if not comunes:
        return
    t, stock, (p, linea) = comunes[0]
    nombres = ", ".join(f"«{x}.{c}»" for x, c, _ in comunes)
    if all(INSUMO.fullmatch(x) for x, _, _ in comunes):
        inf.errores.append(f"{relativa(p, raiz)}:{linea} — Los ingredientes ({nombres}) son una sola cantidad para los {max(filas.get(x, 0) for x in locales)} locales, "
                           f"pero {', '.join([*entradas[:3], *salidas[:3]])} se apuntan en cada local: lo que gasta uno se lo quita a los demás y nadie sabe "
                           "qué ingredientes hay en cada tienda. Guarda las existencias por local (insumo, local, cantidad) y descuéntalas del local de quien "
                           "produce, vende o aparta mermas; si de verdad hay un almacén central, di en la pantalla desde dónde se reparte")
        return
    inf.errores.append(f"{relativa(p, raiz)}:{linea} — Un solo stock para todos los locales: {', '.join(entradas[:3])} y {', '.join(salidas[:3])} "
                       f"se apuntan por local, pero las existencias ({nombres}) son una sola para los {max(filas.get(x, 0) for x in locales)} locales: "
                       "lo que se hace en uno se vende en otro y nadie sabe qué queda en cada tienda. Guarda las existencias por local (producto, local, "
                       "cantidad) y úsalas al vender, producir, apuntar mermas y pedidos, cada uno en su local")
