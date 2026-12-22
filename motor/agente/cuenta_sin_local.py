"""La cuenta que no tiene un local fijo y no encuentra dónde elegirlo (m4316).

El caso: una panadería con tres locales donde el empleado vende en el suyo y el dueño no tiene ninguno. El servidor lo
tenía previsto («si la cuenta no tiene sucursal, que la diga la petición»), pero ninguna pantalla la preguntaba: el dueño
veía Ventas, Producción y Encargos en el menú y todo lo que intentaba guardar acababa en «Debe indicar la sucursal».
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .pedido_web import PEDIDO, datos_del_pedido
from .proyecto import relativa
from .sin_pantalla import Ruta, direccion_de, nadie_la_manda, paginas_de, rutas_de, sale_en

CUENTA = re.compile(r"^(?:session|current_user|(?:g|request|self)\.(?:user|usuario)|user|usuario|usr|cuenta|empleado|yo)(?:\(\))?$")
MI_FILA = re.compile(r"\bFROM\s+\w*(?:usuario|user|cuenta|account|emplead)\w*\b.*\.fetchone\(\)", re.IGNORECASE | re.DOTALL)
MIA = re.compile(r"\bsession\b|\bcurrent_user\b|\buser_id\b|\busuario_id\b", re.IGNORECASE)
ESCONDIDO = re.compile(r"<input\b(?=[^>]*\btype\s*=\s*[\"']hidden)[^>]*\bvalue\s*=\s*[\"']\{\{\s*(?:(session|current_user)\.)?(\w+)\b[^>]*>", re.IGNORECASE)
TABLA = re.compile(r"usuario|user|cuenta|account|emplead|personal", re.IGNORECASE)
ALTA = re.compile(r"\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+[\"'`\[]?(\w+)[\"'`\]]?\s*\(([^()]*)\)\s*VALUES\s*(.*)", re.IGNORECASE | re.DOTALL)
FILA = re.compile(r"\(((?:'(?:[^']|'')*'|[^'()]|\([^()]*\))*)\)")
VALOR = re.compile(r"(?:'(?:[^']|'')*'|\([^()]*\)|[^,'()])+")
ROL = re.compile(r"\brol\b|\brole\b|\brol_|\bperfil\b|\bcargo\b|\bes_admin\b|\bis_admin\b", re.IGNORECASE)
JEFE = re.compile(r"admin|due[nñ][oa]|owner|jefe|gerente", re.IGNORECASE)
BLOQUE = re.compile(r"\{%-?\s*(if|elif|else|endif)\b(.*?)-?%\}", re.DOTALL)
Funcion = (ast.FunctionDef, ast.AsyncFunctionDef)


def _cadenas(n: ast.AST) -> set[str]:
    return {x.value.lower() for x in ast.walk(n) if isinstance(x, ast.Constant) and isinstance(x.value, str)}


def _lista(n: ast.AST | None, arbol: ast.AST) -> list[ast.AST]:
    """Las filas de una lista escrita en el código, o de la variable que la guarda."""
    if isinstance(n, ast.Name):
        n = next((x.value for x in ast.walk(arbol) if isinstance(x, ast.Assign) and any(isinstance(t, ast.Name) and t.id == n.id for t in x.targets)), None)
    return list(n.elts) if isinstance(n, (ast.List, ast.Tuple)) else []


def _nulo(n: ast.AST) -> bool:
    return isinstance(n, ast.Constant) and n.value is None


def _filas_sql(texto: str, columna: str) -> list[tuple[list[str], int | None]]:
    """[(valores de la fila, sitio de la columna)] de un INSERT de cuentas; sitio None si ni la nombra."""
    m = ALTA.search(texto)
    if not m or not TABLA.search(m[1]):
        return []
    columnas = [c.strip(" \"'`[]\n\t").lower() for c in m[2].split(",")]
    sitio = columnas.index(columna) if columna in columnas else None
    filas = [[v.strip() for v in VALOR.findall(f)] for f in FILA.findall(m[3])]
    return [(f, sitio) for f in filas if len(f) == len(columnas)]


def _la_pone_la_base(columna: str, arboles: dict[Path, ast.AST], sql: list[str]) -> bool:
    """¿Callarse la columna no la deja vacía? `sucursal_id INTEGER NOT NULL DEFAULT 1`, `sucursal_id = Column(…, default=1)`."""
    de_tabla = re.compile(rf"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?\W?\w*(?:{TABLA.pattern})\w*\W?\s*\((?:(?!CREATE\s+TABLE).)*?\b{re.escape(columna)}\b"
                          r"[^,;]*?\b(?:NOT\s+NULL|DEFAULT\s+(?!NULL))", re.IGNORECASE | re.DOTALL)
    if any(de_tabla.search(t) for t in (*sql, *(x.value for a in arboles.values() for x in ast.walk(a) if isinstance(x, ast.Constant) and isinstance(x.value, str)))):
        return True
    return any(isinstance(x, (ast.Assign, ast.AnnAssign)) and isinstance(x.value, ast.Call)
               and any(isinstance(t, ast.Name) and t.id.lower() == columna for t in (x.targets if isinstance(x, ast.Assign) else [x.target]))
               and any(k.arg in ("default", "server_default", "default_factory") and not _nulo(k.value) or k.arg == "nullable" and ast.unparse(k.value) == "False"
                       for k in x.value.keywords)
               for a in arboles.values() for c in ast.walk(a) if isinstance(c, ast.ClassDef) and TABLA.search(c.name) for x in c.body)


def _cuentas_sin(columna: str, arboles: dict[Path, ast.AST], sql: list[str]) -> list[set[str]]:
    """Los textos (nombre, rol…) de cada cuenta de ejemplo que se crea sin esa columna."""
    res = []
    callada = not _la_pone_la_base(columna, arboles, sql)  # si no la nombra, ¿se queda vacía?
    for texto in sql:
        for orden in texto.split(";"):
            for fila, sitio in _filas_sql(orden, columna):
                if "?" not in fila and (callada if sitio is None else fila[sitio].upper() == "NULL"):
                    res.append({v.strip("'").lower() for v in fila if v.startswith("'")})
    for arbol in arboles.values():
        despues = {ast.unparse(t.value) for x in ast.walk(arbol) if isinstance(x, ast.Assign) and not _nulo(x.value) for t in x.targets
                   if isinstance(t, ast.Attribute) and t.attr.lower() == columna}  # admin.sucursal_id = centro.id
        luego = {id(x.value) for x in ast.walk(arbol) if isinstance(x, ast.Assign) and any(ast.unparse(t) in despues for t in x.targets)}
        for n in ast.walk(arbol):
            if isinstance(n, (ast.For, ast.AsyncFor)) and isinstance(n.target, ast.Tuple):  # for usuario, clave, rol, sucursal_id in [...]
                nombres = [t.id.lower() if isinstance(t, ast.Name) else "" for t in n.target.elts]
                if columna in nombres and TABLA.search(ast.unparse(n)):
                    res += [_cadenas(x) for x in _lista(n.iter, arbol) if isinstance(x, ast.Tuple) and len(x.elts) == len(nombres)
                            and _nulo(x.elts[nombres.index(columna)])]
            if not isinstance(n, ast.Call):
                continue
            if n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str):  # execute("INSERT INTO usuarios …", (…))
                for fila, sitio in _filas_sql(n.args[0].value, columna):
                    dados = _lista(n.args[1], arbol) if len(n.args) > 1 else []
                    for d in dados if dados and all(isinstance(x, ast.Tuple) for x in dados) else [ast.Tuple(elts=dados)]:
                        marcas = fila[:sitio].count("?") if sitio is not None else 0
                        vacia = callada if sitio is None else fila[sitio].upper() == "NULL" or fila[sitio] == "?" and marcas < len(d.elts) and _nulo(d.elts[marcas])
                        if vacia:
                            res.append(_cadenas(d) | {v.strip("'").lower() for v in fila if v.startswith("'")})
            nombre = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
            if nombre[:1].isupper() and TABLA.search(nombre) and n.keywords and None not in [k.arg for k in n.keywords]:  # Usuario(rol="dueno", …)
                puesto = next((k.value for k in n.keywords if k.arg.lower() == columna), None)
                if (callada and id(n) not in luego) if puesto is None else _nulo(puesto):
                    res.append(_cadenas(n))
    return [c for c in res if c]


def _entra(f: ast.AST, cuenta: set[str], arboles: dict[Path, ast.AST]) -> bool:
    """¿Deja pasar esa ruta a la cuenta? Con un permiso que no se entiende, no."""
    for d in f.decorator_list:
        if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in ("route", "get", "post", "put", "patch", "delete", "api_route"):
            continue
        if isinstance(d, ast.Call) and (d.args or d.keywords):
            roles = _cadenas(d)
            for x in ast.walk(d):
                if isinstance(x, ast.Name) and x.id.isupper():
                    roles |= {s for a in arboles.values() for v in _lista(x, a) for s in _cadenas(v)}
            if not roles & cuenta:
                return False
        elif JEFE.search(ast.unparse(d)) and not any(JEFE.search(c) for c in cuenta):
            return False
    for n in ast.walk(f):
        if isinstance(n, ast.If) and ROL.search(ast.unparse(n.test)) and _rechaza(n.body):
            compara = [x for x in ast.walk(n.test) if isinstance(x, ast.Compare)]
            if len(compara) != 1:
                return False
            esta, niega = bool(_cadenas(compara[0]) & cuenta), isinstance(compara[0].ops[0], (ast.NotEq, ast.NotIn))
            if esta != niega:
                return False
    return True


def _rechaza(cuerpo: list[ast.AST]) -> bool:
    """¿Es la salida de un error? Un 4xx, un raise, un abort() o un flash()."""
    if not cuerpo or not isinstance(cuerpo[-1], (ast.Return, ast.Raise, ast.Expr)):
        return False
    return any(isinstance(n, ast.Raise) or isinstance(n, ast.Constant) and type(n.value) is int and 400 <= n.value < 500
               or isinstance(n, ast.Call) and ast.unparse(n.func).split(".")[-1] in ("abort", "flash") for c in cuerpo for n in ast.walk(c))


def _en_el_menu(pagina: Ruta | None, cuenta: set[str], columna: str, pantallas: dict[Path, str]) -> bool:
    """¿Alguna pantalla le enseña el enlace? Sin enlaces a la vista se da por que sí; detrás de un {% if %} dudoso, que no."""
    if pagina is None:
        return True
    enlace = re.compile(rf"""url_for\(\s*["']{re.escape(pagina.nombre)}["']|href\s*=\s*["']{direccion_de(pagina.regla, pagina.de_la_app).pattern}""")
    vistos = False
    for texto in pantallas.values():
        for m in enlace.finditer(texto):
            vistos, pila = True, []
            for b in BLOQUE.finditer(texto, 0, m.start()):
                if b[1] == "endif":
                    pila = pila[:-1]
                elif b[1] == "if":
                    pila.append(b[2])
                elif pila:
                    pila[-1] = " and or " + pila[-1] + b[2]
            if all(_se_cumple(c, cuenta, columna) for c in pila):
                return True
    return not vistos


def _se_cumple(condicion: str, cuenta: set[str], columna: str) -> bool:
    if columna in condicion.lower():
        return False
    if not ROL.search(condicion):
        return True
    esta = bool({c.lower() for c in re.findall(r"""["']([^"']*)["']""", condicion)} & cuenta)
    return not re.search(r"\b(?:and|or)\b", condicion) and esta != bool(re.search(r"!=|\bnot\b", condicion))


def _origen(nombre: str, f: ast.AST) -> tuple[set[str], set[str]]:
    """(columnas de la cuenta, claves del pedido) de las que puede salir esa variable."""
    sucio, de_cuenta, del_pedido = datos_del_pedido(f), set(), set()
    suyas = {t.id for a in ast.walk(f) if isinstance(a, ast.Assign) and MI_FILA.search(x := ast.unparse(a.value)) and MIA.search(x)
             for t in a.targets if isinstance(t, ast.Name)}  # u = conn.execute("SELECT local_id FROM usuarios WHERE id = ?", (session["user_id"],)).fetchone()
    for a in ast.walk(f):
        if not (isinstance(a, ast.Assign) and any(isinstance(t, ast.Name) and t.id == nombre for t in a.targets)):
            continue
        for n in ast.walk(a.value):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" and n.args:
                de, clave = n.func.value, n.args[0]
            elif isinstance(n, ast.Subscript):
                de, clave = n.value, n.slice
            elif isinstance(n, ast.Attribute) and CUENTA.search(ast.unparse(n.value)):
                de, clave = n.value, ast.Constant(n.attr)
            else:
                continue
            if not (isinstance(clave, ast.Constant) and isinstance(clave.value, str)):
                continue
            if isinstance(de, ast.Name) and de.id in sucio or PEDIDO.search(ast.unparse(de)):
                del_pedido.add(clave.value)
            elif (CUENTA.search(ast.unparse(de)) or isinstance(de, ast.Name) and de.id in suyas) and clave.value != "get":
                de_cuenta.add(clave.value.lower())
    return de_cuenta, del_pedido


def _sin_los_suyos(pantallas: dict[Path, str], arboles: dict[Path, ast.AST]) -> dict[Path, str]:
    """Las pantallas sin los campos escondidos que solo devuelven lo que ya tenía la cuenta: con la cuenta vacía, van vacíos."""
    res = {}
    for p, t in pantallas.items():
        def quitar(m: re.Match, p: Path = p) -> str:
            if m.group(1):
                return ""
            fs = [f for a in arboles.values() for f in ast.walk(a) if isinstance(f, Funcion) and f.decorator_list and any(sale_en(p, s) for s in _cadenas(f))]
            return "" if fs and all((o := _origen(m.group(2), f))[0] and not o[1] for f in fs) else m.group(0)
        res[p] = ESCONDIDO.sub(quitar, t) if "hidden" in t else t
    return res


def cuenta_sin_local(raiz: Path, arboles: dict[Path, ast.AST], sql: list[str], pantallas: dict[Path, str], inf) -> None:
    codigo = "\n".join([*(ast.unparse(a) for a in arboles.values()), *sql])
    paginas, mandan = rutas_de(arboles, lecturas=True), _sin_los_suyos(pantallas, arboles)
    malas: dict[str, list[tuple[Ruta, int, str]]] = {}
    for r in rutas_de(arboles):
        for n in ast.walk(r.funcion):
            if not (isinstance(n, ast.If) and isinstance(n.test, ast.UnaryOp) and isinstance(n.test.op, ast.Not) and isinstance(n.test.operand, ast.Name)
                    or isinstance(n, ast.If) and isinstance(n.test, ast.Compare) and isinstance(n.test.left, ast.Name)
                    and isinstance(n.test.ops[0], ast.Is) and _nulo(n.test.comparators[0])) or not _rechaza(n.body):
                continue
            nombre = n.test.operand.id if isinstance(n.test, ast.UnaryOp) else n.test.left.id
            de_cuenta, del_pedido = _origen(nombre, r.funcion)
            if len(de_cuenta) != 1 or not del_pedido or not all(nadie_la_manda(k, r, mandan, codigo, arboles) for k in del_pedido):
                continue
            columna, usan = next(iter(de_cuenta)), paginas_de(r, pantallas, arboles)
            for cuenta in _cuentas_sin(columna, arboles, sql):
                if not _entra(r.funcion, cuenta, arboles):
                    continue
                quien = {p: [f for a in arboles.values() for f in ast.walk(a) if isinstance(f, Funcion) and f.decorator_list
                             and any(sale_en(p, s) for s in _cadenas(f))] for p in usan}
                if any(not fs or any(_entra(f, cuenta, arboles) and _en_el_menu(next((x for x in paginas if x.funcion is f), None), cuenta, columna, pantallas)
                                     for f in fs) for p, fs in quien.items()):
                    malas.setdefault(columna, []).append((r, n.lineno, next((c for c in sorted(cuenta) if JEFE.search(c)), min(cuenta))))
                    break
    for columna, casos in malas.items():
        r, linea, quien = casos[0]
        donde = ", ".join(dict.fromkeys(c[0].regla for c in casos))
        inf.errores.append(f"{relativa(r.donde, raiz)}:{linea} — La cuenta «{quien}» no tiene {columna} y ninguna pantalla le deja elegirla: {donde} la "
                           f"exige{'n' if len(casos) > 1 else ''} y rechaza{'n' if len(casos) > 1 else ''} todo lo que esa cuenta guarda. Pon en esas pantallas un "
                           f"desplegable para elegirla cuando la cuenta no tenga una fija y manda «{columna}» en la petición, o no le enseñes esas pantallas")
