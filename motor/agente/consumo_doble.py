"""Producir y vender gastan los mismos ingredientes dos veces (panadería m4323).

Producir 10 panes descuenta la harina de la receta; vender esos 10 panes la vuelve a descontar. El stock de ingredientes baja el doble
y el sistema se queda sin harina con la mitad de lo que gastó. Es uno u otro: producir baja ingredientes y sube el producto terminado,
y vender baja el producto terminado.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .proyecto import relativa
from .sin_pantalla import rutas_de

PRODUCE = re.compile(r"(?:^|_)(?:produccion(?:es)?|productions?|elaboracion(?:es)?|hornead[ao]s?|lotes?|cocci[oó]n)(?:_|$)")
VENDE = re.compile(r"(?:^|_)(?:ventas?|sales?|pedidos?|orders?|cobros?|cobrar|checkout)(?:_|$)")
STOCK = re.compile(r"stock\w*|existencias?|cantidad_(?:actual|disponible|stock)|disponibles?")
BAJA_SQL = re.compile(r"(?is)UPDATE\s+[\"'`\[]?(\w+)[\"'`\]]?\s+SET\s+(?:[^;\"']*?,\s*)?(\w+)\s*=\s*\2\s*-")
BAJA_ORM = re.compile(r"(?:(\w+)\.)?(\w+)\.(stock\w*|existencias?|cantidad_(?:actual|disponible|stock))\s*(?:-=|=\s*(?:\w+\.)*\3\s*-)")
INSERTA = re.compile(r"(?is)INSERT\s+(?:OR\s+\w+\s+)?INTO\s+[\"'`\[]?(\w+)")
CLASE = re.compile(r"\b([A-Z][a-z]\w*)\(")
# tirar, ajustar o mover lo que ya está hecho no es producirlo, aunque la ruta cuelgue de /produccion
NO_PRODUCE = re.compile(r"(?:^|_)(?:mermas?|desperdicios?|desechos?|p[eé]rdidas?|perdidas?|ajustes?|devoluci[oó]n(?:es)?|devolver|traslad\w*|transfer\w*)(?:_|$)")
SUBE = re.compile(r"(?i)\b(stock\w*|existencias?|cantidad_(?:actual|disponible|stock)|disponibles?)\s*(?:\+=|=\s*(?:\w+\.)*\1\s*\+)")


def _llave(nombre: str) -> str:
    return re.sub(r"s$", "", re.sub(r"(?<!^)(?=[A-Z])", "_", nombre).lower())


def _palabras(*partes: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", re.sub(r"(?<!^)(?=[A-Z])", "_", " ".join(partes)).lower())


def consumo_doble(raiz: Path, arboles: dict[Path, ast.AST], inf) -> None:
    fuentes: dict[Path, list[str]] = {p: p.read_text(encoding="utf-8", errors="replace").splitlines() for p in arboles}
    propias: dict[str, str] = {}
    for p, arbol in arboles.items():
        for f in ast.walk(arbol):
            if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
                propias.setdefault(f.name, "\n".join(fuentes[p][f.lineno - 1:f.end_lineno]))

    def texto(f, p) -> str:
        total = "\n".join(fuentes[p][f.lineno - 1:f.end_lineno])
        vistos = {f.name}
        for _ in range(2):  # la ruta suele llamar a una función que descuenta
            for nombre in sorted({n for n in re.findall(r"\b(\w+)\(", total) if n in propias and n not in vistos}):
                vistos.add(nombre)
                total += "\n" + propias[nombre]
        return total

    bajan: dict[str, dict[str, tuple[Path, int, str, str]]] = {"produce": {}, "vende": {}}
    for r in rutas_de(arboles):
        cuerpo = texto(r.funcion, r.donde)
        nombre_f = _palabras(r.funcion.name)
        hecho = _palabras(r.funcion.name, *INSERTA.findall(cuerpo), *CLASE.findall(cuerpo))
        # solo la dirección (/produccion/…) no basta: además tiene que subir algún stock
        produce = not NO_PRODUCE.search(nombre_f) and (PRODUCE.search(hecho) or (PRODUCE.search(_palabras(r.regla)) and SUBE.search(cuerpo)))
        lado = "produce" if produce and not VENDE.search(nombre_f) \
            else "vende" if VENDE.search(nombre_f) and not PRODUCE.search(nombre_f) else None
        if not lado:
            continue
        for t, col in ((m.group(1), m.group(2)) for m in BAJA_SQL.finditer(cuerpo)):
            if STOCK.fullmatch(col):
                bajan[lado].setdefault(_llave(t), (r.donde, r.funcion.lineno, r.funcion.name, f"{t}.{col}"))
        for m in BAJA_ORM.finditer(cuerpo):
            variable = m.group(2)
            clase = re.search(rf"\b{variable}\s*=\s*(?:db\.session\.get\(\s*)?([A-Z]\w+)|for\s+{variable}\s+in\s+([A-Z]\w+)\.", cuerpo)
            nombre = (clase.group(1) or clase.group(2)) if clase else variable
            bajan[lado].setdefault(_llave(nombre), (r.donde, r.funcion.lineno, r.funcion.name, f"{nombre}.{m.group(3)}"))
    comunes = sorted(set(bajan["produce"]) & set(bajan["vende"]))
    if not comunes:
        return
    p, linea, vende, col = bajan["vende"][comunes[0]]
    produce = bajan["produce"][comunes[0]][2]
    inf.errores.append(f"{relativa(p, raiz)}:{linea} — Los mismos ingredientes se descuentan dos veces: producir («{produce}») y vender («{vende}») bajan «{col}». "
                       "Si se producen 10 y se venden esos 10, el stock baja el doble y el sistema dice que falta lo que sobra. Elige un solo momento: "
                       "al producir bajan los ingredientes y sube el stock del producto terminado; al vender solo baja el stock del producto terminado")
