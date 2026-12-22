"""El dinero de los encargos que no llega ni a la caja ni a los informes (panadería m4317).

El encargo guarda su total, pero el cierre y los informes solo suman las ventas: lo cobrado por encargos no existe para el negocio.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .modelos_orm import altas_de, modelo_de, modelos_de
from .pedido_web import entre_parentesis, textos_de
from .proyecto import relativa
from .sin_pantalla import rutas_de

ENCARGO = re.compile(r"(?:pedido|encargo|orden|order)(?:s|es)?(?:_cliente\w*)?", re.IGNORECASE)
DE_ENCARGO = re.compile(r"pedido|encargo|\borden(?:es)?(?:\b|_(?!by))|\borders?(?!\w*\W*by\b|_by|ed)", re.IGNORECASE)
VENTA = re.compile(r"(?:venta|sale|factura)s?", re.IGNORECASE)
DINERO = re.compile(r"(?:precio_)?total\w*|monto\w*|importe\w*|amount", re.IGNORECASE)
CUENTAS = re.compile(r"caja|cierre|arqueo|report|informe|estadistic|resumen|dashboard|cash", re.IGNORECASE)
# El cobro va por otro lado, o es una compra a un proveedor
OTRO_CAMINO = re.compile(r"\b\w*(?:pago|cobro|abono|anticipo|ingreso|payment)s?\b|\bventa_id\b|\bproveedor_id\b|\bmovimientos?_?(?:de_)?caja\b|MovimientoCaja", re.IGNORECASE)
# «tipo_pago» es una columna de la venta, no otro sitio donde se guarde el cobro
TIPO_PAGO = re.compile(r"\b(?:tipo|metodo|forma|medio)s?_(?:de_)?(?:pago|cobro)s?\b", re.IGNORECASE)  # efectivo o tarjeta: no es otro camino
COMO_PAGA = re.compile(r"\b(?:tipo|metodo|forma|medio)s?_(?:de_)?(?:pago|cobro)s?\b|\b(?:venta|proveedor)_id\b", re.IGNORECASE)
Funcion = (ast.FunctionDef, ast.AsyncFunctionDef)


def _suma(n: ast.AST) -> list[ast.AST]:
    """Lo que entra en una cuenta: lo que va dentro de sum(…) o se añade con += ."""
    if isinstance(n, ast.Call) and (n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")).lower() in ("sum", "fsum"):
        return list(n.args)
    return [n.value] if isinstance(n, ast.AugAssign) and isinstance(n.op, ast.Add) else []


def _de_que_suma(f: ast.AST, modelos: dict) -> set[str]:
    """Los modelos cuyo dinero (o cuyas líneas) se suma en la función."""
    res = set()
    for n in ast.walk(f):
        for parte in _suma(n):
            for x in ast.walk(parte):
                if isinstance(x, ast.Attribute) and (m := modelo_de(x.value, f, modelos)) and x.attr in modelos[m]:
                    res.add(m)
    return res


def pedido_sin_caja(raiz: Path, arboles: dict[Path, ast.AST], sql: list[str], visible: str, inf) -> None:
    textos = [*(t for a in arboles.values() for t in textos_de(a)), *sql]
    junto, rutas = "\n".join(textos), rutas_de(arboles, lecturas=True)
    cuentas = [r for r in rutas if CUENTAS.search(r.regla + " " + r.nombre)]
    if not cuentas or re.search(r"(?:pedidos?|encargos?|orden(?:es)?|orders?)\w*\s*\|\s*sum\b", visible, re.IGNORECASE):
        return
    modelos = modelos_de(arboles)
    funciones = [f for a in arboles.values() for f in ast.walk(a) if isinstance(f, Funcion)]
    guardan: list[tuple[str, str, Path, int]] = []
    if modelos:
        encargos = [m for m, campos in modelos.items() if ENCARGO.fullmatch(m) and not any(OTRO_CAMINO.search(TIPO_PAGO.sub("", c)) for c in campos)]
        ventas = [m for m in modelos if VENTA.fullmatch(m)]
        if not encargos or not ventas or any(OTRO_CAMINO.fullmatch(m) for m in modelos):
            return
        suman = set().union(*(_de_que_suma(f, modelos) for f in funciones))
        crean = [f for f in funciones if any(isinstance(n, ast.Call) and getattr(n.func, "id", "") in ventas for n in ast.walk(f))]
        if not suman & set(ventas) or any(DE_ENCARGO.search(m) for m in suman) or any(DE_ENCARGO.search(ast.unparse(f)) for f in crean):
            return
        guardan = [(m, k.arg, p, n.lineno) for m, n, p in altas_de(arboles, modelos) if m in encargos for k in n.keywords if k.arg and DINERO.fullmatch(k.arg)]
    else:
        propias = "\n".join(entre_parentesis(junto, m.end()) for m in re.finditer(r"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"`\[]?(\w+)[\"`\]]?\s*\(", junto, re.IGNORECASE)
                            if ENCARGO.fullmatch(m.group(1)))
        tablas = {x.lower() for x in re.findall(r"\b(?:FROM|JOIN|INTO|UPDATE|TABLE)\s+(\w+)", junto, re.IGNORECASE)}
        motes = {x.lower() for x in re.findall(r"\bAS\s+(\w+)", junto, re.IGNORECASE)} - tablas  # «SUM(total) AS ingresos» solo es un nombre
        nombres = "\n".join(x for x in re.findall(r"\w+", COMO_PAGA.sub("", junto)) if x.lower() not in motes)
        if OTRO_CAMINO.search(TIPO_PAGO.sub("", propias)) or OTRO_CAMINO.search(nombres) or not re.search(r"\bSUM\s*\([^;]*?\bFROM\s+\w*(?:venta|sale|factura)", junto, re.IGNORECASE | re.DOTALL):
            return
        if any(re.search(r"\bSUM\s*\(", t, re.IGNORECASE) and re.search(r"\b(?:FROM|JOIN)\s+\w*(?:pedido|encargo|orden|order)", t, re.IGNORECASE) for t in textos):
            return
        if any(re.search(r"\bINSERT\s+INTO\s+\w*(?:venta|sale|factura)", x := ast.unparse(f), re.IGNORECASE) and DE_ENCARGO.search(x) for f in funciones):
            return
        if any(DE_ENCARGO.search(ast.unparse(x)) for f in funciones for n in ast.walk(f) for x in _suma(n)):
            return
        for p, a in arboles.items():
            for n in ast.walk(a):
                for m in re.finditer(r"\bINSERT\s+INTO\s+(\w+)\s*\(", n.value, re.IGNORECASE) if isinstance(n, ast.Constant) and isinstance(n.value, str) else ():
                    dinero = [c.strip() for c in entre_parentesis(n.value, m.end()).split(",") if DINERO.fullmatch(c.strip())]
                    if ENCARGO.fullmatch(m.group(1)) and dinero:
                        guardan.append((m.group(1), dinero[0], p, n.lineno))
    if guardan:
        que, campo, p, linea = guardan[0]
        inf.errores.append(f"{relativa(p, raiz)}:{linea} — El dinero de los encargos no llega a ninguna cuenta: «{que}» guarda su «{campo}», pero "
                           f"{', '.join(dict.fromkeys(r.regla for r in cuentas[:3]))} solo suma las ventas. Lo que se cobra por encargos no sale en la caja ni en los "
                           "informes. Al entregar (o cobrar) el encargo, registra su venta con su total, o súmalo en el cierre y en los informes; luego "
                           "pruébalo: un encargo entregado tiene que subir el esperado de la caja de ese día")
