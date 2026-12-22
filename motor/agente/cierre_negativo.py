"""El cierre de caja que acepta -5 € contados (m4315).

Las dos panaderías hechas de cero lo aceptaban: la pantalla pone `min="0"`, pero el servidor guardaba lo que llegara y el
descuadre salía inventado. Los precios y las cantidades ya se miran aparte; lo contado en la caja no lleva esos nombres.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .ganancias import CREATE
from .pedido_web import PEDIDO, VALIDA_APARTE, datos_del_pedido, entre_parentesis, textos_de
from .proyecto import relativa
from .servidor_directo import argumentos_de, comparaciones_de, funciones_de, nombre_llamado, validadoras_de

CIERRE = re.compile(r"cierre|cerrar_?caja|arqueo|corte_?(?:de_?)?caja|cash_?(?:close|count)|close_?(?:cash|register)", re.IGNORECASE)
ENVIA = re.compile(r"\bPOST\b|\bPUT\b|\.(?:post|put)\(")
DINERO = re.compile(r"efectivo|tarjeta|contado|transferencia|declarado|importe|monto|total|cash|card|counted|amount", re.IGNORECASE)
CON_SIGNO = re.compile(r"diferenc|descuadre|ajust|_id\b|esperad|\bid_|fecha|nota|observ", re.IGNORECASE)
SUMA = re.compile(r"\bsum\s*\(", re.IGNORECASE)
A_NUMERO = re.compile(r"\b(?:int|float|Decimal)\(")


def _leidos(f: ast.AST, pedido: dict[str, str]) -> dict[str, set[str]]:
    """{campo del pedido: variables donde queda}, solo los que son dinero contado."""
    res: dict[str, set[str]] = {}

    def clave(n: ast.AST) -> str:
        if isinstance(n, ast.Call) and nombre_llamado(n) == "get" and isinstance(n.func, ast.Attribute) and n.args:
            dueno, k = n.func.value, n.args[0]
        elif isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Load):
            dueno, k = n.value, n.slice
        else:
            return ""
        if not (isinstance(k, ast.Constant) and isinstance(k.value, str) and DINERO.search(k.value) and not CON_SIGNO.search(k.value)):
            return ""
        return k.value if PEDIDO.search(ast.unparse(dueno)) or isinstance(dueno, ast.Name) and dueno.id in pedido else ""

    for n in ast.walk(f):
        if k := clave(n):
            res.setdefault(k, set())
    for n in ast.walk(f):
        if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
            for k in {clave(x) for x in ast.walk(n.value)} - {""}:
                res[k] |= {x.id for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) for x in ast.walk(t) if isinstance(x, ast.Name)}
    return res


def _miradas(f: ast.AST) -> str:
    """Lo que la función compara con un número, sin contar el descuadre (`abs(diferencia) < 0.01` no mira lo contado)."""
    return "\n".join(t for t in comparaciones_de(f) if not CON_SIGNO.search(t))


def _no_cierra_si_descuadra(f: ast.AST) -> bool:
    """`if abs(diferencia) > 0.01: return …` contra las ventas que suma él: -5 no cuadra y no llega a guardarse. Si lo esperado también viene
    del pedido, -5 contados contra -5 esperados sí cuadra."""
    return bool(SUMA.search(ast.unparse(f))) and any(
        isinstance(n, ast.If) and re.search(r"diferenc|descuadre|\babs\(", ast.unparse(n.test), re.IGNORECASE)
        and any(isinstance(x, (ast.Return, ast.Raise)) for c in n.body for x in ast.walk(c)) for n in ast.walk(f))


def cierre_negativo(raiz: Path, arboles: dict[Path, ast.AST], sql: list[str], inf) -> None:
    tablas = [t[m.start():m.end()] + entre_parentesis(t, m.end()) for t in [*sql, *(t for a in arboles.values() for t in textos_de(a) if "CREATE" in t.upper())]
              for m in CREATE.finditer(t) if CIERRE.search(m.group(1)) or re.search("caja", m.group(1), re.IGNORECASE)]
    if any(map(VALIDA_APARTE.search, tablas)):
        return
    funciones = funciones_de(arboles)
    veces = [f.name for _, f in funciones]
    propias = {f.name: f for _, f in funciones if veces.count(f.name) == 1}
    validadoras = validadoras_de([(p, f) for p, f in funciones if _miradas(f)])
    casos: dict[str, tuple[list[str], list[str]]] = {}
    for p, f in funciones:
        puertas = " ".join(map(ast.unparse, f.decorator_list))
        texto = ast.unparse(f)
        if not (ENVIA.search(puertas) and CIERRE.search(f"{puertas} {f.name}")) or VALIDA_APARTE.search(texto) or _no_cierra_si_descuadra(f) \
                or any(isinstance(n, ast.Call) and nombre_llamado(n) in propias and _no_cierra_si_descuadra(propias[nombre_llamado(n)]) for n in ast.walk(f)):
            continue
        campos = _leidos(f, datos_del_pedido(f))
        miradas = _miradas(f)
        sin_mirar, sin_convertir = [], []
        for campo, variables in campos.items():
            nombres = re.compile("|".join(rf"\b{re.escape(x.lower())}\b" for x in (campo, *variables)))
            if nombres.search(miradas):
                continue
            llevan = [(n, a) for n in ast.walk(f) if isinstance(n, ast.Call) and nombre_llamado(n) in propias and propias[nombre_llamado(n)] is not f
                      for a, v in argumentos_de(n, propias[nombre_llamado(n)]) if nombres.search(ast.unparse(v).lower())]
            if any(re.search(rf"\b{re.escape(a.lower())}\b", _miradas(propias[nombre_llamado(n)])) or
                   nombre_llamado(n) in validadoras and not CIERRE.search(nombre_llamado(n)) for n, a in llevan):
                continue  # la función a la que se lo pasa lo comprueba
            # validar(request.form), esquema.load(data): no sé qué mira
            if any(isinstance(n, ast.Call) and re.search(r"valid|check|comprob|schema|esquema|form$", nombre_llamado(n), re.IGNORECASE) and n.args for n in ast.walk(f)):
                continue
            sin_mirar.append(campo)
            if not A_NUMERO.search(texto) and not any(A_NUMERO.search(ast.unparse(propias[nombre_llamado(n)])) for n, _ in llevan):
                sin_convertir.append(campo)
        if sin_mirar:
            casos[f"{relativa(p, raiz)}:{f.lineno} {f.name}()"] = sin_mirar, sin_convertir
    if casos:
        letras = any(s for _, s in casos.values())
        inf.errores.append("El cierre de caja acepta dinero contado en negativo: "
                           + "; ".join(f"{d} no mira " + ", ".join(f"«{c}»" for c in campos) for d, (campos, _) in list(casos.items())[:4])
                           + ". Con -5 se guarda el cierre y el descuadre sale falso; el min= de la pantalla no protege"
                           + (", y como no se convierte a número, con «abc» da un error 500" if letras else "")
                           + ". En el servidor, antes de guardar: convierte con float() dentro de try, y si falla o es menor que 0 responde con un mensaje "
                           "claro y no cierres la caja (0 sí vale: un día sin efectivo)")
