"""Cifras que salen y no son verdad (m4313): la ganancia que resta lo que costó hornear TODO, aunque la mitad siga en el
mostrador, y las sumas repetidas porque la consulta une cada venta con cada ingrediente de su receta.

Los informes abrían, las cuentas «cuadraban» con una venta de prueba y el dueño veía pérdidas donde había ganancia.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .pedido_web import entre_parentesis, textos_de
from .proyecto import relativa

GANANCIA = re.compile(r"gananc|utilidad|beneficio|margen|profit", re.IGNORECASE)
SALE_EN_PANTALLA = re.compile(GANANCIA.pattern + r"|\bneto\b|rentab|\bbalance\b|\bresultado del\b", re.IGNORECASE)
# El título de la página o el enlace del menú no son la cifra: «Reportes de rentabilidad» sin ninguna ganancia debajo.
ROTULOS = re.compile(r"<(h1|title|a)\b[^>]*>.*?</\1>|\{%-?\s*block\s+\w*tit\w*\s*-?%\}.*?\{%", re.IGNORECASE | re.DOTALL)
PIDE_COSTO = re.compile(r"<input\b[^>]*\bname=[\"'](\w*(?:costo?|coste|precio_compra|cost)(?:_\w+)?)[\"']", re.IGNORECASE)
RUTA = re.compile(r"\.(?:route|get|post)\(")
COSTE_PRODUCIDO = re.compile(r"\bSUM\s*\((?:(?!\bFROM\b).)*cost(?:(?!\bFROM\b).)*\bFROM\s+\w*(?:producc|production|lotes?\b|batch|hornead|fabricac)\w*"
                             r"|func\.sum\(\s*\w*(?:Producci|Production|Lote|Batch)\w*\.\w*cost", re.IGNORECASE | re.DOTALL)
INGRESOS = re.compile(r"\bSUM\s*\((?:(?!\bFROM\b).)*(?:total|precio|importe|monto|price|amount)(?:(?!\bFROM\b).)*\bFROM\s+\w*(?:venta|sale|factura)\w*"
                      r"|func\.sum\(\s*\w*(?:Venta|Sale|Factura)\w*\.", re.IGNORECASE | re.DOTALL)
# … FROM productos p LEFT JOIN venta_detalles vd: los ingresos salen de la tabla unida
INGRESOS_UNIDOS = re.compile(r"\bSUM\s*\((?:(?!\bFROM\b).)*(?:total|precio|importe|monto|price|amount)(?:(?!\bFROM\b).)*\bFROM\b(?:(?!\b(?:WHERE|GROUP)\b).)*"
                             r"\bJOIN\s+\w*(?:venta|sale|factura)\w*", re.IGNORECASE | re.DOTALL)
ENTRA, SALE = re.compile(r"ingres|venta|vendid|revenue|sales|factura", re.IGNORECASE), re.compile(r"cost|producc", re.IGNORECASE)
UNIDADES = re.compile(r"unid|cantid|produc|lote|qty|units", re.IGNORECASE)
CREATE = re.compile(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"'`\[]?(\w+)[\"'`\]]?\s*\(", re.IGNORECASE)
UNION = re.compile(r"\b(FROM|JOIN)\s+(\w+)(?:\s+(?:AS\s+)?(?!(?:ON|JOIN|LEFT|RIGHT|INNER|OUTER|FULL|CROSS|NATURAL|WHERE|GROUP|ORDER|LIMIT|HAVING|USING)\b)(\w+))?"
                   r"(?:\s+ON\s+(.*?))?(?=\s+(?:LEFT|RIGHT|INNER|OUTER|FULL|CROSS|NATURAL|JOIN|WHERE|GROUP|ORDER|LIMIT|HAVING)\b|\s*;?\s*$)",
                   re.IGNORECASE | re.DOTALL)
IGUAL = re.compile(r"\(?\s*(\w+)\.(\w+)\s*=\s*(\w+)\.(\w+)\s*\)?\s*")


def sin_subconsultas(sql: str) -> str:
    """El mismo SQL sin los (SELECT …) de dentro."""
    while m := re.search(r"\(\s*SELECT\b", sql, re.IGNORECASE):
        dentro = entre_parentesis(sql, m.start() + 1)
        sql = sql[:m.start()] + " 0 " + sql[m.start() + len(dentro) + 2:]
    return sql


def _ganancia_de_lo_producido(raiz: Path, arboles: dict[Path, ast.AST], inf) -> None:
    """`ingresos - costo` donde el costo es el de todo lo producido: lo que no se ha vendido sale como pérdida."""
    funciones = [(p, f) for p, a in arboles.items() for f in ast.walk(a) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
    consultas = {}
    for _, f in funciones:
        consultas[f.name] = textos_de(f) + [ast.unparse(n) for n in ast.walk(f) if isinstance(n, ast.Call) and "func.sum(" in ast.unparse(n)][:5]
    for p, f in funciones:
        if not GANANCIA.search(ast.unparse(f)):
            continue
        llama = {n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "") for n in ast.walk(f) if isinstance(n, ast.Call)}
        sql = consultas[f.name] + [t for nombre in llama - {f.name} for t in consultas.get(nombre, ())]
        if not (any(COSTE_PRODUCIDO.search(t) for t in sql) and any(INGRESOS.search(t) or INGRESOS_UNIDOS.search(sin_subconsultas(t)) for t in sql)):
            continue
        # el coste de cada unidad ya sacado (coste / unidades, o la media) es lo correcto
        if any(isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div) and SALE.search(ast.unparse(n.left)) and UNIDADES.search(ast.unparse(n.right))
               for n in ast.walk(f)) or any(re.search(r"\bAVG\s*\(|\)\s*/", t, re.IGNORECASE) for t in sql):
            continue
        for n in ast.walk(f):
            if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Sub):
                izquierda, derecha = ast.unparse(n.left), ast.unparse(n.right)
                if ENTRA.search(izquierda) and not SALE.search(izquierda) and SALE.search(derecha) and not re.search(r"[*/]", derecha):
                    # por producto es siempre falso; en el total del negocio puede ser una cuenta de caja, y se avisa
                    por_producto = any(COSTE_PRODUCIDO.search(t) and re.search(r"GROUP\s+BY|group_by", t, re.IGNORECASE) for t in sql)
                    (inf.errores if por_producto else inf.avisos).append(
                        f"La ganancia está mal calculada en {relativa(p, raiz)}:{n.lineno} (`{ast.unparse(n)[:80]}`): resta lo que costó TODO lo "
                        "producido, no lo vendido. Si se hornean 100 y se venden 10, las otras 90 siguen en existencias y aquí salen como pérdida. "
                        "Saca el coste de UNA unidad (receta × precio del ingrediente, o coste del lote ÷ unidades del lote) y multiplícalo por las "
                        "unidades VENDIDAS; compruébalo con una producción mayor que la venta")
                    return


def _tablas_de_lineas(textos: list[str]) -> set[str]:
    """Tablas con varias filas por cabecera: receta de un producto, líneas de una venta."""
    res = set()
    for t in textos:
        for m in CREATE.finditer(t):
            cuerpo = entre_parentesis(t, m.end())
            dueños = {c.lower() for c in re.findall(r"\b(\w+_id)\b", cuerpo)} - {"panaderia_id", "local_id", "sucursal_id", "tienda_id", "usuario_id", "user_id"}
            if len(dueños) >= 2 and re.search(r"\b(?:cantidad|cant|quantity|qty)\b", cuerpo, re.IGNORECASE) \
                    and not re.search(r"_id\b[^,]*\bUNIQUE\b|UNIQUE\s*\(\s*\w+\s*\)", cuerpo, re.IGNORECASE):
                res.add(m.group(1).lower())
    return res


def _sumandos(expresion: str) -> list[str]:
    """`a.x - b.y * c.z` → [a.x, b.y * c.z], sin entrar en los paréntesis."""
    res, hondo, desde = [], 0, 0
    for i, c in enumerate(expresion):
        hondo += (c == "(") - (c == ")")
        if c in "+-" and hondo == 0:
            res.append(expresion[desde:i])
            desde = i + 1
    return res + [expresion[desde:]]


def _repetidas(sql: str, lineas: set[str]) -> tuple[str, str] | None:
    """(lo que se suma de más, la tabla que lo repite) en una consulta de un solo SELECT."""
    if len(re.findall(r"\bSELECT\b", sql, re.IGNORECASE)) != 1:
        return None
    uniones = [(tipo.upper(), tabla.lower(), (alias or tabla).lower(), on or "") for tipo, tabla, alias, on in UNION.findall(sql)]
    if len(uniones) < 2 or uniones[0][0] != "FROM":
        return None
    repite, de, vistos = "", set(), {uniones[0][2]}  # alias de la tabla de líneas, y lo que cuelga de ella
    for _, tabla, alias, on in uniones[1:]:
        m = IGUAL.fullmatch(on.strip().lower())
        if not m:
            return None
        a, ca, b, cb = m.groups()
        (mia, otra, suya) = (ca, b, cb) if a == alias else (cb, a, ca)
        if otra in de:
            de.add(alias)
        elif tabla in lineas and mia != "id" and suya == "id" and otra in vistos:
            if repite:
                return None
            repite = tabla
            de.add(alias)
        vistos.add(alias)
    resto = re.split(r"\bWHERE\b|\bGROUP\s+BY\b", sql, maxsplit=1, flags=re.IGNORECASE)[1:]
    if not repite or any(re.search(rf"\b{re.escape(x)}\.", r, re.IGNORECASE) for x in de for r in resto):
        return None
    for m in re.finditer(r"\bSUM\s*\(", sql, re.IGNORECASE):
        expresion = entre_parentesis(sql, m.end())
        if re.match(r"\s*DISTINCT\b|\s*CASE\b", expresion, re.IGNORECASE):
            continue
        for s in _sumandos(expresion):
            usa = {x.lower() for x in re.findall(r"\b([A-Za-z_]\w*)\.", s)}
            if usa and not usa & de:
                return f"SUM({expresion.strip()[:60]})", repite
    return None


def _sumas_repetidas(raiz: Path, arboles: dict[Path, ast.AST], sueltos: list[str], inf) -> None:
    textos = {p: textos_de(a) for p, a in arboles.items()}
    lineas = _tablas_de_lineas([t for ts in textos.values() for t in ts if "CREATE" in t.upper()] + sueltos)
    if not lineas:
        return
    casos: dict[tuple[str, str], str] = {}
    for p, a in arboles.items():
        for n in ast.walk(a):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and "SUM" in n.value.upper() and (r := _repetidas(n.value, lineas)):
                casos.setdefault(r, f"{relativa(p, raiz)}:{n.lineno}")
    if casos:
        inf.errores.append("Sumas que salen multiplicadas: " + "; ".join(f"{donde} (`{suma}` al unir con «{tabla}»)" for (suma, tabla), donde in list(casos.items())[:4])
                          + ". Esa tabla tiene varias filas por cada una de las otras, así que la cantidad se suma una vez por fila: con tres ingredientes "
                          "en la receta sale el triple. Súmalo en una consulta aparte, sin esa unión, o agrupa antes la tabla de líneas en una subconsulta, "
                          "y compruébalo con un producto de varios ingredientes")


def _ganancia_que_no_sale(raiz: Path, arboles: dict[Path, ast.AST], visible: str, inf) -> None:
    """`reporte_ganancias()` está y una página la usa, pero ninguna pantalla enseña la ganancia (m4314)."""
    en_codigo = "\n".join(t for a in arboles.values() for t in textos_de(a) if re.search(r"<\w+[^>]*>", t))
    if not visible.strip() or SALE_EN_PANTALLA.search(ROTULOS.sub(" ", f"{visible}\n{en_codigo}")):
        return
    funciones = [(p, f) for p, a in arboles.items() for f in ast.walk(a) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
    de_rutas = "\n".join(ast.unparse(f) for _, f in funciones if any(RUTA.search(ast.unparse(d)) for d in f.decorator_list))
    for p, f in funciones:
        if not GANANCIA.search(f.name) or not re.search(rf"\b{re.escape(f.name)}\b", de_rutas):
            continue
        if re.search(r"\{\{[^}]*[\w)]\s*-\s*[\w(][^}]*\}\}|\$\{[^}]*[\w)]\s+-\s+[\w(][^}]*\}", visible):  # la pantalla puede restar ella misma
            return
        resta = any(isinstance(n, ast.Sub) for n in ast.walk(f)) or any(re.search(r"[\w)]\s+-\s+[\w(]", t) for t in textos_de(f))
        que = "pero ninguna pantalla la enseña" if resta else "pero ni la calcula (da los ingresos y los costes sueltos, sin restar) ni sale en ninguna pantalla"
        (inf.avisos if resta else inf.errores).append(
            f"{relativa(p, raiz)}:{f.lineno} {f.name}() se llama como la ganancia, {que}: quien abra el informe no sabrá cuánto gana. Enseña la ganancia "
            "con su nombre (lo vendido menos lo que costaron esas unidades), por producto y en total, y compruébala con una venta y una receta conocidas")
        return


def _costo_que_no_se_usa(raiz: Path, arboles: dict[Path, ast.AST], sql: list[str], visible: str, inf) -> None:
    """Se pide lo que cuesta cada cosa, hay ventas e informes, y con ese dato no se hace ninguna cuenta (panadería m4317)."""
    campo = PIDE_COSTO.search(visible)
    if not campo or SALE_EN_PANTALLA.search(visible):
        return
    codigo = "\n".join([*(ast.unparse(a) for a in arboles.values()), *sql])
    informe = re.search(r"['\"](/[\w/-]*(?:report|informe|estadistic)[\w/-]*)['\"]", codigo, re.IGNORECASE)
    if not informe or GANANCIA.search(codigo) or not re.search(r"\b(?:Venta|Sale|Factura)\w*\(|\bINSERT\s+INTO\s+\w*(?:venta|sale|factura)", codigo, re.IGNORECASE):
        return
    cuenta = re.compile(r"cost|precio_compra", re.IGNORECASE)
    for a in arboles.values():
        for n in ast.walk(a):
            if isinstance(n, ast.BinOp) and cuenta.search(ast.unparse(n)) and not isinstance(n.op, ast.Mod) or isinstance(n, ast.Call) and (
                    n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")) in ("sum", "fsum") and cuenta.search(ast.unparse(n)):
                return
    if any(re.search(r"cost\w*\s*[-*/+]|[-*/+]\s*(?:\w+\.)?(?:cost|precio_compra)|SUM\([^)]*cost", t, re.IGNORECASE) for a in arboles.values() for t in textos_de(a)):
        return
    if re.search(r"\{\{[^}]*(?:cost\w*\s*[-*/]|[-*/]\s*\w+\.cost)", visible, re.IGNORECASE):
        return
    inf.errores.append(f"Se pide «{campo.group(1)}» y no se usa para nada: ni {informe.group(1)} ni ninguna otra página calcula la ganancia, así que el dueño ve lo que "
                       "vende pero no lo que gana. Calcula lo que cuesta cada producto (con su receta, o su precio de compra), réstalo de lo vendido en el "
                       "mismo periodo y enseña ventas, costo y ganancia en el informe, solo a quien pueda verlo")


def ganancias(raiz: Path, arboles: dict[Path, ast.AST], sql: list[str], visible: str, inf) -> None:
    _ganancia_de_lo_producido(raiz, arboles, inf)
    _sumas_repetidas(raiz, arboles, sql, inf)
    _ganancia_que_no_sale(raiz, arboles, visible, inf)
    _costo_que_no_se_usa(raiz, arboles, sql, visible, inf)
