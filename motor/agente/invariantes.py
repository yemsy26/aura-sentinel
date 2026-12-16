"""Reglas de negocio que un documento (orden, factura, venta) debe cumplir y que el código suele olvidar (m4305).

Solo mira SQL escrito a mano dentro de rutas web de Python. Cada regla marca cuando NO ve en la ruta ninguna comprobación
parecida: es un aviso para revisar, no una prueba. Ante la duda no marca (una comprobación en un auxiliar que la ruta llama,
o cualquier mención del estado, cuentan como guardia).
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

CIERRE = re.compile(r"^(factur|emitid|cerrad|cobrad|pagad)\w*$", re.IGNORECASE)
LINEA = re.compile(r"(item|items|linea|lineas|detalle|detalles|producto|productos|articulo|articulos|partida|partidas|"
                   r"concepto|conceptos|renglon|renglones|servicio|servicios|repuesto|repuestos)$", re.IGNORECASE)
PAGO = re.compile(r"^(pago|abono|cobro|payment)s?$", re.IGNORECASE)
FACTURA = re.compile(r"^(factura|invoice)s?$", re.IGNORECASE)
SALDO = re.compile(r"\b(saldo|pendiente|restante|deuda|adeud\w*|balance|por_pagar|resta)\b", re.IGNORECASE)
VACIA = re.compile(r"\b(\w*items?|lineas?|detalles?|productos?|carrito|cart|renglones|total|subtotal|count|len)\b", re.IGNORECASE)
SQL_INSERT = re.compile(r"\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+(\w+)\s*(?:\(([^)]*)\))?", re.IGNORECASE)
SQL_UPDATE = re.compile(r"\bUPDATE\s+(\w+)\s+SET\s+(.*)", re.IGNORECASE | re.DOTALL)
SQL_DELETE = re.compile(r"\bDELETE\s+FROM\s+(\w+)", re.IGNORECASE)
SQL_ESTADO = re.compile(r"\b(?:estado|status)\s*=\s*'(\w+)'", re.IGNORECASE)
RUTA = re.compile(r"\.(route|get|post|put|delete|patch)\b")


def _singular(t: str) -> str:
    t = t.lower()
    for fin in ("es", "s"):
        if t.endswith(fin) and len(t) > len(fin) + 2:
            return t[:-len(fin)]
    return t


def _sql(f: ast.AST) -> list[tuple[int, str]]:
    cadenas = []
    for n in ast.walk(f):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            cadenas.append((n.lineno, n.value))
        elif isinstance(n, ast.JoinedStr):
            cadenas.append((n.lineno, "".join(v.value if isinstance(v, ast.Constant) else "?" for v in n.values)))
    return [(l, c) for l, c in cadenas if re.search(r"\b(INSERT|UPDATE|DELETE)\b", c, re.IGNORECASE)]


class _Funcion:
    def __init__(self, nodo: ast.AST, archivo: Path):
        self.nodo, self.archivo = nodo, archivo
        self.nombre = nodo.name
        self.texto = ast.unparse(nodo)  # con sus decoradores
        self.es_ruta = any(RUTA.search(ast.unparse(d)) for d in nodo.decorator_list)
        self.escribe: list[tuple[int, str, str, str]] = []  # (línea, verbo, tabla, resto del SQL)
        self.cierra: list[tuple[int, str, str]] = []  # (línea, tabla, estado)
        for linea, c in _sql(nodo):
            for m in SQL_INSERT.finditer(c):
                self.escribe.append((linea, "INSERT", m.group(1).lower(), (m.group(2) or "").lower()))
            for m in SQL_UPDATE.finditer(c):
                self.escribe.append((linea, "UPDATE", m.group(1).lower(), m.group(2).lower()))
                e = SQL_ESTADO.search(m.group(2))
                if e and CIERRE.match(e.group(1)):
                    self.cierra.append((linea, m.group(1).lower(), e.group(1).lower()))
            for m in SQL_DELETE.finditer(c):
                self.escribe.append((linea, "DELETE", m.group(1).lower(), ""))
        self.llama = {n.func.id if isinstance(n.func, ast.Name) else n.func.attr
                      for n in ast.walk(nodo) if isinstance(n, ast.Call) and isinstance(n.func, (ast.Name, ast.Attribute))}


def _funciones(raiz: Path, rutas: list[Path]) -> list[_Funcion] | None:
    res = []
    for p in rutas:
        if p.name.startswith("test") or p.name.endswith("_test.py") or "tests" in p.relative_to(raiz).parts:
            continue
        try:
            arbol = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, ValueError):
            return None  # sin leer todo el proyecto no sé qué comprueba cada auxiliar
        res += [_Funcion(n, p) for n in ast.walk(arbol) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    return res


def _alcance(f: _Funcion, todas: dict[str, list[_Funcion]]) -> list[_Funcion]:
    """La ruta y los auxiliares que llama (un nivel): lo que escribe o comprueba uno, lo hace la ruta."""
    return [f] + [g for nombre in f.llama for g in todas.get(nombre, []) if g is not f and not g.es_ruta]


def _menciona(alcance: list[_Funcion], patron: re.Pattern) -> bool:
    return any(patron.search(g.texto) for g in alcance)


def _hay_prueba_de_vacio(alcance: list[_Funcion]) -> bool:
    """Alguna condición (if, assert o comparación) que nombra líneas o total."""
    for g in alcance:
        for n in ast.walk(g.nodo):
            if isinstance(n, (ast.If, ast.IfExp, ast.Assert)) and VACIA.search(ast.unparse(n.test)):
                return True
            if isinstance(n, ast.Compare) and VACIA.search(ast.unparse(n)):
                return True
    return False


def documentos_sin_guardia(raiz: Path, rutas: list[Path], inf) -> None:
    funciones = _funciones(raiz, rutas)
    if not funciones:
        return
    por_nombre: dict[str, list[_Funcion]] = {}
    for f in funciones:
        por_nombre.setdefault(f.nombre, []).append(f)
    # tablas que el código pasa a un estado de cierre (facturado, cerrado...): tabla -> (estado, archivo, línea)
    cerradas: dict[str, tuple[str, Path, int]] = {}
    for f in funciones:
        for linea, tabla, estado in f.cierra:
            cerradas.setdefault(tabla, (estado, f.archivo, linea))
    avisos: list[tuple[Path, int, str]] = []
    for f in (f for f in funciones if f.es_ruta):
        alcance = _alcance(f, por_nombre)
        escribe = [e for g in alcance for e in g.escribe]
        crea = {t for _, v, t, _ in escribe if v == "INSERT"}
        cierra = {t for g in alcance for _, t, _ in g.cierra}
        # A: líneas de un documento ya cerrado que se pueden cambiar
        for tabla, (estado, archivo, linea) in cerradas.items():
            if tabla in crea or tabla in cierra:
                continue
            hijas = sorted({t for _, v, t, _ in escribe if t.startswith(_singular(tabla) + "_") and LINEA.search(t)})
            if hijas and not _menciona(alcance, re.compile(r"\b(estado|status)\b|" + re.escape(estado), re.IGNORECASE)):
                avisos.append((f.archivo, f.nodo.lineno, (f"la ruta «{f.nombre}» cambia {', '.join(hijas)} sin mirar si «{tabla}» ya está «{estado}» "
                               f"(tu código lo deja así en {archivo.name}:{linea}): se pueden agregar, quitar o cambiar líneas "
                               "de un documento ya cerrado y el total deja de coincidir con lo cobrado. Antes de escribir, lee el "
                               f"estado y rechaza si es «{estado}».")))
        # B: pago sin tope
        for _, verbo, tabla, resto in escribe:
            if verbo == "INSERT" and PAGO.match(tabla) and re.search(r"\b(monto|importe|amount|valor)\b", resto) \
                    and not _menciona(alcance, SALDO):
                avisos.append((f.archivo, f.nodo.lineno, (f"la ruta «{f.nombre}» guarda un pago en «{tabla}» sin compararlo con el saldo pendiente: se puede "
                               "cobrar más de lo que debe la factura. Calcula saldo = total - ya pagado y rechaza si monto > saldo.")))
                break
        # C: factura sin líneas
        for _, verbo, tabla, _ in escribe:
            if verbo == "INSERT" and FACTURA.match(tabla) and not _hay_prueba_de_vacio(alcance):
                avisos.append((f.archivo, f.nodo.lineno, (f"la ruta «{f.nombre}» crea una factura sin comprobar que tenga líneas ni total mayor que 0: se "
                               "puede facturar una orden vacía. Antes de insertar, `if not items:` (o `total <= 0`) y rechaza.")))
                break
    vistos = set()
    for archivo, linea, texto in avisos:
        if (archivo, texto) in vistos:
            continue
        vistos.add((archivo, texto))
        inf.aviso_arriba(f"{archivo.relative_to(raiz).as_posix()}:{linea}: {texto}")
