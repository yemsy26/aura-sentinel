"""Cuentas de dinero que salen en pantalla y no son verdad (panaderías m4318).

El coste es «la mitad del precio» o «por 0», el cierre de caja suma todas las ventas en una sola fila o se olvida del fondo con que se abrió.
Ningún programa falla por eso: la cifra sale, y está mal.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .ganancias import GANANCIA, sin_subconsultas
from .pedido_web import entre_parentesis, textos_de
from .proyecto import relativa

Funcion = (ast.FunctionDef, ast.AsyncFunctionDef)
COSTE = re.compile(r"(?:\w*_)?cost(?:[eo]s?|s)?(?:_\w+)?", re.IGNORECASE)
# El envío o la mano de obra sí pueden ser un porcentaje pactado
OTRO_COSTE = re.compile(r"env[ií]o|entrega|transporte|mano|obra|hora|fij|tarjeta|comisi|shipping", re.IGNORECASE)
COSTE_REAL = re.compile(r"cost|compra|receta|ingrediente|insumo", re.IGNORECASE)
A_OJO = re.compile(r"\*\s*0?\.\d+\b|\b0?\.\d+\s*\*|\*\s*0(?![\w.])|(?<![\w.])0\s*\*")
ALIAS = re.compile(r"^(.*)\s+AS\s+[\"'`\[]?(\w+)[\"'`\]]?\s*$", re.IGNORECASE | re.DOTALL)
TOTAL = re.compile(r"\b(?:SUM|COUNT|AVG|TOTAL)\s*\(", re.IGNORECASE)
COLUMNA = re.compile(r"(?:\w+\.)?[A-Za-z_]\w*(?:\s+(?:AS\s+)?\w+)?", re.IGNORECASE)
FONDO = re.compile(r"(?:fondo|monto|saldo|efectivo|importe|dinero|caja|cash|balance)_(?:de_)?(?:inicial|apertura)|fondo(?:_(?:de_)?caja|_fijo)?"
                   r"|opening_(?:amount|balance|cash)|initial_(?:amount|cash)", re.IGNORECASE)
ESPERADO = re.compile(r"esperad|te[oó]ric|expected|seg[uú]n_sistema|_sistema", re.IGNORECASE)
CONTADO = re.compile(r"contad|real|declarad|fisic|counted|actual|cierre|final", re.IGNORECASE)


def _campos(sql: str) -> list[list[str]]:
    """Lo que pide cada SELECT, campo a campo."""
    res = []
    for m in re.finditer(r"\bSELECT\b(?:\s+DISTINCT\b)?", sql, re.IGNORECASE):
        campos, hondo, desde = [], 0, m.end()
        for i in range(m.end(), len(sql) + 1):
            c = sql[i:i + 1]
            if not c or (hondo == 0 and (c == ")" or re.match(r"\bFROM\b", sql[i:i + 5], re.IGNORECASE) and not sql[i - 1].isalnum())):
                campos.append(sql[desde:i].strip())
                break
            if c == "," and hondo == 0:
                campos.append(sql[desde:i].strip())
                desde = i + 1
            hondo += (c == "(") - (c == ")")
        res.append([c for c in campos if c])
    return res


def _es_coste(nombre: str) -> bool:
    return bool(COSTE.fullmatch(nombre)) and not OTRO_COSTE.search(nombre)


def _a_ojo(expresion: str) -> bool:
    return bool(A_OJO.search(expresion)) and not COSTE_REAL.search(expresion)


def _nombre(n: ast.AST) -> str:
    return n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else ""


def _coste_a_ojo(arbol: ast.AST) -> tuple[int, str] | None:
    """Dónde el coste es una parte fija del precio (o cero) en vez de lo que costó."""
    for n in ast.walk(arbol):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and re.search(r"\bSELECT\b", n.value, re.IGNORECASE):
            for campo in (c for s in _campos(n.value) for c in s):
                if (m := ALIAS.match(campo)) and (_es_coste(m.group(2)) or GANANCIA.search(m.group(2))) and _a_ojo(m.group(1)):
                    return n.lineno, " ".join(campo.split())
        elif isinstance(n, ast.Call) and _nombre(n.func) == "label" and n.args and isinstance(n.args[0], ast.Constant):
            if _es_coste(str(n.args[0].value)) and _a_ojo(ast.unparse(n.func.value)):
                return n.lineno, ast.unparse(n)
        elif isinstance(n, ast.Assign) and any(_es_coste(_nombre(t)) for t in n.targets) and not isinstance(n.value, (ast.Constant, ast.Call)) and (
                _a_ojo(ast.unparse(n.value)) and not any(textos_de(n.value))):
            return n.lineno, ast.unparse(n)
    return None


def _ganancia_sin_mostrar(raiz: Path, arboles: dict[Path, ast.AST], pantallas: dict[Path, str], inf) -> None:
    """La ruta calcula la ganancia y se la da a su página, que no la pone."""
    for p, arbol in arboles.items():
        for n in ast.walk(arbol):
            if not (isinstance(n, ast.Call) and _nombre(n.func) in ("render_template", "render") and n.args):
                continue
            pagina = n.args[0].value if isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str) else ""
            datos = [k.arg for k in n.keywords if k.arg and GANANCIA.search(k.arg)]
            suya = [t for q, t in pantallas.items() if pagina and q.as_posix().endswith("/" + pagina)]
            if not datos or len(suya) != 1:
                continue
            trozos = re.findall(r"\{%-?\s*(?:include|import|from)\s+[\"']([^\"']+)", suya[0])
            texto = "\n".join([*suya, *(t for q, t in pantallas.items() if any(q.as_posix().endswith("/" + x) for x in trozos))])
            if any(GANANCIA.search(x) for x in re.findall(r"\{[{%].*?[%}]\}|<script\b.*?</script>", texto, re.DOTALL)) or re.search(r"\{\{[^}]*(?:[\w)]\s+-\s+[\w(]|tojson)[^}]*\}\}", texto):
                continue
            inf.errores.append(f"{relativa(p, raiz)}:{n.lineno} — La ganancia se calcula y no se ve: la ruta le pasa «{datos[0]}» a {pagina} y esa página no la "
                               "pone en ninguna parte. Enséñala con su nombre al lado de lo vendido y lo que costó, y compruébala con una venta de coste conocido")
            return


def _sin_agrupar(sql: str) -> str | None:
    """La columna suelta de un SELECT con sumas y sin GROUP BY: la base junta todo en una sola fila."""
    limpio = sin_subconsultas(sql)
    if re.search(r"\bGROUP\s+BY\b|\bOVER\s*\(|\bUNION\b|^\s*(?:WITH|INSERT|CREATE|UPDATE)\b", limpio, re.IGNORECASE):
        return None
    for campos in _campos(limpio)[:1]:
        sueltas = [c for c in campos if COLUMNA.fullmatch(c) and not re.match(r"(?:NULL|TRUE|FALSE|CURRENT_\w+)\b", c, re.IGNORECASE)]
        if any(TOTAL.search(c) for c in campos) and sueltas:
            return sueltas[0]
    return None


def _una_sola_fila(raiz: Path, arboles: dict[Path, ast.AST], inf) -> None:
    for p, arbol in arboles.items():
        for f in (x for x in ast.walk(arbol) if isinstance(x, Funcion)):
            for s in (s for s in ast.walk(f) if isinstance(s, ast.stmt) and not hasattr(s, "body") or isinstance(s, ast.For)):
                for n in ast.walk(s.iter if isinstance(s, ast.For) else s):
                    if not (isinstance(n, ast.Call) and _nombre(n.func) == "execute" and n.args and isinstance(n.args[0], ast.Constant)
                            and isinstance(n.args[0].value, str) and (suelta := _sin_agrupar(n.args[0].value))):
                        continue
                    codigo = ast.unparse(s.iter if isinstance(s, ast.For) else s)
                    quien = ast.unparse(n.func.value) if isinstance(n.func, ast.Attribute) else ""
                    despues = re.search(rf"(?<![\w.]){re.escape(quien)}\.(fetch\w+)\(", "\n".join(
                        ast.unparse(x) for x in ast.walk(f) if isinstance(x, ast.stmt) and not hasattr(x, "body") and x.lineno > s.lineno)) if quien else None
                    varias = ".fetchall(" in codigo or isinstance(s, ast.For) or (".fetch" not in codigo and despues and despues.group(1) == "fetchall")
                    if varias:
                        inf.errores.append(
                            f"{relativa(p, raiz)}:{n.lineno} — La suma sale junta en una sola fila: la consulta pide «{suelta}» al lado de un SUM/COUNT y no lleva GROUP BY, "
                            f"así que la base lo suma todo y se lo apunta a un solo «{suelta.split()[0].split('.')[-1]}» cualquiera. Añade «GROUP BY {suelta.split()[0]}» y "
                            "pruébalo con dos grupos distintos (por ejemplo una venta en efectivo y otra con tarjeta): cada uno tiene que salir con lo suyo")
                        return


def _fondo_olvidado(raiz: Path, arboles: dict[Path, ast.AST], sql: list[str], inf) -> None:
    """La caja se abre con un fondo y el cierre compara lo contado solo con las ventas: siempre sobra dinero."""
    columnas = set()
    for t in [*(t for a in arboles.values() for t in textos_de(a)), *sql]:
        for m in re.finditer(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?\W?(\w+)\W?\s*\(", t, re.IGNORECASE):
            columnas |= {c for c in re.findall(r"(?:^|[,(\n])\s*[\"'`\[]?(\w+)", entre_parentesis(t, m.end())) if FONDO.fullmatch(c)}
    for a in arboles.values():
        for n in ast.walk(a):
            if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value and re.search(r"\b(?:mapped_)?[Cc]olumn\(|Field\(", ast.unparse(n.value)):
                columnas |= {_nombre(t) for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if FONDO.fullmatch(_nombre(t))}
    if not columnas:
        return
    funciones = {f.name: (p, f) for p, a in arboles.items() for f in ast.walk(a) if isinstance(f, Funcion)}
    for p, f in funciones.values():
        resta = next((n for n in ast.walk(f) if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Sub)
                      and ESPERADO.search(ast.unparse(n.right)) and CONTADO.search(ast.unparse(n.left))), None)
        if resta is None:
            continue
        texto, vistas = ast.unparse(f), {f.name}
        for _ in range(3):
            for nombre in set(re.findall(r"\b(\w+)\(", texto)) & set(funciones) - vistas:
                vistas.add(nombre)
                texto += "\n" + ast.unparse(funciones[nombre][1])
        # SELECT * o el objeto entero puede traer el fondo con otro nombre: basta con que se nombre una apertura o un fondo
        if not re.search(r"fondo|apertura_|_apertura\b|_inicial\b|opening|initial", re.sub(r"(?:fecha|hora|id)_apertura", "", texto), re.IGNORECASE):
            col = min(columnas)
            inf.errores.append(f"{relativa(p, raiz)}:{resta.lineno} — El cierre de caja no cuenta el dinero con que se abrió: la caja guarda «{col}», pero {f.name}() calcula lo "
                               f"esperado sin él, así que con un fondo de 100 el cierre siempre dirá que sobran 100. Esperado en caja = {col} + ventas en efectivo. "
                               "Que la pantalla y el cierre usen la misma cuenta, y pruébalo: abrir con 100, vender 20 en efectivo, contar 120 → diferencia 0")
            return


def cuentas_inventadas(raiz: Path, arboles: dict[Path, ast.AST], sql: list[str], pantallas: dict[Path, str], inf) -> None:
    donde = [(p, *x) for p, a in arboles.items() if (x := _coste_a_ojo(a))]
    if donde:
        p, linea, que = donde[0]
        mas = f" (también en {', '.join(relativa(q, raiz) for q, *_ in donde[1:3])})" if donde[1:] else ""
        inf.errores.append(f"{relativa(p, raiz)}:{linea} — El coste es inventado: «{que[:90]}»{mas}. No sale de lo que costó, así que la ganancia que enseña el programa es falsa. "
                           "Calcula el coste con los datos de verdad (lo que lleva la receta por lo que cuesta cada ingrediente, o el precio de compra guardado en la venta); "
                           "si un producto no tiene coste puesto, dilo en la pantalla en vez de inventarlo")
    _ganancia_sin_mostrar(raiz, arboles, pantallas, inf)
    _una_sola_fila(raiz, arboles, inf)
    _fondo_olvidado(raiz, arboles, sql, inf)
