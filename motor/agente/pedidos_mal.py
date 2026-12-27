"""Pedidos y ventas que se guardan mal o dejan mal las existencias (panadería m4318).

Un encargo de -5 barras, una fecha que no existe, y un encargo cancelado que ya había descontado el género y no lo devuelve.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .permisos_pantalla import dejan_pasar, guardas_de
from .proyecto import relativa
from .sin_pantalla import rutas_de

Funcion = (ast.FunctionDef, ast.AsyncFunctionDef)
CANTIDAD = re.compile(r"cantidad|\bcant\b|unidades|\bqty\b|quantity", re.IGNORECASE)
GUARDA = re.compile(r"INSERT\s+INTO|\.add(?:_all)?\(|\.save\(|objects\.create\(", re.IGNORECASE)
VALIDA_FECHA = re.compile(r"strptime|fromisoformat|\bparse\w*\(|\w*(?:valid|norm|comprueb|limpi|leer_fech|a_fecha|pars)\w*\(", re.IGNORECASE)
EXISTENCIAS = r"(?:stock\w*|existencias?\w*|inventario\w*|cantidad_(?:actual|disponible)|disponibles?)"
BAJA = re.compile(rf"\bSET\s+[^;]*?\b({EXISTENCIAS})\s*=\s*(?:MAX\(\s*0\s*,\s*)?(?:\w+\.)?\1\s*-|\.{EXISTENCIAS}\s*-=|\.({EXISTENCIAS})\s*=\s*[\w.\[\]]+\.\2\s*-", re.IGNORECASE)
SUBE = re.compile(rf"\b({EXISTENCIAS})\s*=\s*(?:\w+\.)?\1\s*\+|\.{EXISTENCIAS}\s*\+=|\.({EXISTENCIAS})\s*=\s*[\w.\[\]]+\.\2\s*\+|devolver\w*\(|reponer\w*\(|restaurar\w*\(", re.IGNORECASE)
TABLA = r"(\w*(?:pedido|encargo|venta|orden|order|sale)\w*)"
PONE_ESTADO = re.compile(rf"\bUPDATE\s+{TABLA}\s+SET\s+[^;]*?\b(?:estado|status)\s*=\s*\\?['\"]([\w ]+)\\?['\"]", re.IGNORECASE)
ESTADO_ORM = re.compile(r"\b(\w*(?:pedido|encargo|venta|orden|order|sale)\w*|p|v|e|o)\.(?:estado|status)\s*=\s*['\"]([\w ]+)['\"]", re.IGNORECASE)
CANCELADO = re.compile(r"cancel|anulad|void", re.IGNORECASE)
CERRADO = re.compile(r"entregad|complet|deliver|finaliz", re.IGNORECASE)


def _textos(f: ast.AST, funciones: dict[str, ast.AST]) -> str:
    """El código de la función y el de las de casa a las que llama."""
    texto, vistas = ast.unparse(f), {getattr(f, "name", "")}
    for _ in range(3):
        for nombre in set(re.findall(r"\b(\w+)\(", texto)) & set(funciones) - vistas:
            vistas.add(nombre)
            texto += "\n" + ast.unparse(funciones[nombre])
    return texto


def _comparada(nombre: str, f: ast.AST) -> bool:
    """La cantidad se mira contra 0 (o 1) en algún sitio de la función."""
    for n in ast.walk(f):
        if (isinstance(n, ast.Compare) and (re.search(rf"\b{re.escape(nombre)}\b", t := ast.unparse(n)) or CANTIDAD.search(t))
                and re.search(r"(?:<|>|<=|>=)\s*(?:0|1|0\.\d+)\b|\b(?:0|1)\s*(?:<|>)|isdigit", t)):
            return True
        if isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("max", "abs") and re.search(rf"\b{re.escape(nombre)}\b|cantidad", ast.unparse(n)):
            return True
    return False


def _cantidad_sin_mirar(raiz: Path, arboles: dict[Path, ast.AST], funciones: dict[str, ast.AST], esquema: str, inf) -> None:
    if re.search(r"CHECK\s*\(\s*\w*cantidad\w*\s*>|CheckConstraint\([^)]*cantidad", esquema, re.IGNORECASE):
        return
    rutas = {id(r.funcion) for r in rutas_de(arboles)}
    for p, a in arboles.items():
        for f in (x for x in ast.walk(a) if id(x) in rutas):
            if not GUARDA.search(texto := _textos(f, funciones)):
                continue
            for n in ast.walk(f):
                if not (isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)):
                    continue
                v = ast.unparse(n.value)
                if not re.match(r"(?:int|float|Decimal)\(", v) or not re.search(r"(?:\.get\(|\[)['\"]\w*(?:cantidad|unidades|qty|quantity)\w*['\"]", v, re.IGNORECASE):
                    continue
                nombre = n.targets[0].id
                if not re.search(rf"\*\s*{nombre}\b|\b{nombre}\s*\*", texto) or _comparada(nombre, f) or re.search(r"CHECK\s*\(\s*\w*cantidad", texto):
                    continue
                inf.errores.append(f"{relativa(p, raiz)}:{n.lineno} — {f.name}() acepta cantidades de 0 o negativas: «{v[:70]}» se multiplica por el precio y se guarda sin comprobar "
                                   "que sea mayor que 0, así que un pedido de -5 unidades queda con total negativo. La pantalla puede tener min=1, pero el servidor también tiene que "
                                   "mirarlo: si la cantidad es menor que 1, no guardes nada y dilo con un mensaje claro; pruébalo con -5 y con 0")
                return


CLAVE_CANTIDAD = re.compile(r"\[['\"]\w*(?:cantidad|unidades|qty|quantity)\w*['\"]\]|\.(?:get|getlist)\(['\"]\w*(?:cantidad|unidades|qty|quantity)\w*['\"]", re.IGNORECASE)
CANT_AMPLIA = re.compile(r"cantidad|\bcant\w*|unidades|\bqty\w*|quantity", re.IGNORECASE)
A_CERO = re.compile(r"(?:<|>|<=|>=)\s*(?:0|1|0\.\d+)\b|\b(?:0|1)\s*(?:<|>)")
VALIDADOR = re.compile(r"NumberRange\(|PositiveInt|PositiveFloat|conint\(|confloat\(|\bgt=0\b|\bge=1\b|min_value=1\b", re.IGNORECASE)


def _destino(d: ast.AST) -> set[str]:
    """Los nombres que recibe una asignación: en `d[clave] = …` es `d`, no `clave`."""
    if isinstance(d, (ast.Subscript, ast.Attribute, ast.Starred)):
        return _destino(d.value)
    if isinstance(d, (ast.Tuple, ast.List)):
        return {x for e in d.elts for x in _destino(e)}
    return {d.id} if isinstance(d, ast.Name) else set()


CONSULTA = re.compile(r"\.execute\(|fetch\w*\(|\.query\b|\.filter\w*\(|\.scalars?\(|\bselect\(")


def _nombres(e: ast.AST) -> set[str]:
    return {x.id for x in ast.walk(e) if isinstance(x, ast.Name)}


def _devuelve_filas(g: ast.AST, filas: set[str]) -> bool:
    """Todo lo que devuelve sale de la base, directamente o por otra función que lo hace."""
    base = set(filas)
    for _ in range(2):
        for n in ast.walk(g):
            if isinstance(n, ast.Assign) and (CONSULTA.search(ast.unparse(n.value)) or _nombres(n.value) & base):
                base |= {x for d in n.targets for x in _destino(d)}
    vuelve = [n.value for n in ast.walk(g) if isinstance(n, ast.Return) and n.value is not None and not isinstance(n.value, ast.Constant)]
    return bool(vuelve) and all(CONSULTA.search(ast.unparse(v)) or _nombres(v) & base for v in vuelve)


def _devuelven_filas(homonimas: dict[str, list[ast.AST]]) -> set[str]:
    """Las funciones de casa que devuelven filas (`query_db`, `obtener_pedido`)."""
    filas: set[str] = set()
    for _ in range(3):  # una puede apoyarse en otra
        filas = {n for n, fs in homonimas.items() if all(_devuelve_filas(g, filas) for g in fs)}
    return filas


def _es_busqueda(v: ast.AST, filas: set[str], sucias: set[str]) -> bool:
    """`obtener_pedido(pid)` o `db.session.get(Pedido, pid)`: la fila que se busca con un dato de la petición no es ese dato."""
    while isinstance(v, (ast.BoolOp, ast.Await, ast.Subscript, ast.Attribute)) or (isinstance(v, ast.Call) and getattr(v.func, "id", "") == "dict" and len(v.args) == 1):
        v = v.values[0] if isinstance(v, ast.BoolOp) else v.args[0] if isinstance(v, ast.Call) else v.value
    if not isinstance(v, ast.Call):
        return False
    nombre = getattr(v.func, "attr", getattr(v.func, "id", ""))
    de = v.func.value if isinstance(v.func, ast.Attribute) else None
    if de is not None and _sucio(de, sucias):
        return False  # request.form.get(…), datos.get(…)
    if nombre in ("get", "get_or_404") and len(v.args) > 1 and isinstance(m := v.args[0], ast.Name) and m.id[:1].isupper() and not m.id.isupper():
        return de is not None and bool(re.search(r"(?:db|session|sesion)$", ast.unparse(de)))
    return nombre in filas


def _miradas(f: ast.AST, filas: set[str], marcas: set[str]) -> dict[str, int]:
    """Filas traídas de la base -> primera línea donde se lee su estado o se pasan a una función. Un `pedido.estado = nuevo`
    posterior no convierte la fila en un dato del cliente: lo que se miró antes era lo que había en la base."""
    traidas = {d.id for n in ast.walk(f) if isinstance(n, ast.Assign) and (CONSULTA.search(ast.unparse(n.value)) or _es_busqueda(n.value, filas, set()))
               for d in n.targets if isinstance(d, ast.Name)}
    res: dict[str, int] = {}
    for n in ast.walk(f):
        quien = []
        if ((isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load) and (n.attr in ("estado", "status") or "!" + n.attr in marcas))
                or (isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Load) and isinstance(n.slice, ast.Constant) and n.slice.value in ("estado", "status"))):
            quien = [n.value]
        elif isinstance(n, ast.Call):
            quien = [*n.args, *(k.value for k in n.keywords)]
        for x in quien:
            if isinstance(x, ast.Name) and x.id in traidas:
                res[x.id] = min(n.lineno, res.get(x.id, n.lineno))
    return res


def de_la_peticion(f: ast.AST, semilla: set[str] = frozenset(), filas: set[str] | None = None, marcas: set[str] = frozenset()) -> set[str]:
    """Los nombres que guardan algo que llega de la petición (y lo que se saca de ellos). Con `filas` (las funciones de casa que
    devuelven filas), lo que se busca en la base con un dato de la petición tampoco cuenta."""
    sucias: set[str] = set(semilla)
    miradas = {} if filas is None else _miradas(f, filas, marcas)
    for _ in range(4):
        for n in ast.walk(f):
            pares = [(n.targets, n.value)] if isinstance(n, ast.Assign) else [([n.target], n.iter)] if isinstance(n, (ast.For, ast.comprehension)) else []
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("append", "extend", "insert", "add") and n.args:
                pares = [([n.func.value], n.args[-1])]  # lista.append(algo de la petición)
            for destinos, valor in pares:
                if CONSULTA.search(t := ast.unparse(valor)) or filas is not None and _es_busqueda(valor, filas, sucias):
                    continue  # lo que sale de la base ya no es lo que escribió el cliente
                if re.search(r"\brequest\.|get_json", t) or _nombres(valor) & sucias:
                    sucias |= {x for d in destinos for x in _destino(d)
                               if not (isinstance(d, (ast.Attribute, ast.Subscript)) and miradas.get(x, d.lineno) < d.lineno)}
    return sucias


def _cantidad_pedida(n: ast.AST, sucias: set[str]) -> bool:
    """`x["cantidad"]` o `x.get("cantidad")` sobre algo que llega de la petición."""
    if isinstance(n, ast.Subscript):
        base, clave = n.value, n.slice
    elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" and n.args:
        base, clave = n.func.value, n.args[0]
    else:
        return False
    return (isinstance(clave, ast.Constant) and isinstance(clave.value, str) and bool(CANTIDAD.search(clave.value))
            and ("request." in ast.unparse(base) or bool({x.id for x in ast.walk(base) if isinstance(x, ast.Name)} & sucias)))


def _baja_sin_mirar(raiz: Path, arboles: dict[Path, ast.AST], funciones: dict[str, ast.AST], esquema: str, inf) -> None:
    """La venta descuenta existencias con la cantidad tal como llega de la petición: -5, 0 y «abc» pasan (m4320)."""
    if re.search(r"CHECK\s*\(\s*\w*cantidad\w*\s*>", esquema, re.IGNORECASE) or any(VALIDADOR.search(ast.unparse(a)) for a in arboles.values()):
        return
    rutas = {id(r.funcion) for r in rutas_de(arboles)}
    for p, a in arboles.items():
        for f in (x for x in ast.walk(a) if id(x) in rutas):
            if not re.search(r"\brequest\.|get_json", ast.unparse(f)) or f"{f.name}() acepta cantidades" in " ".join(inf.errores):
                continue
            sucias = de_la_peticion(f)
            if not (pedidas := [x for x in ast.walk(f) if _cantidad_pedida(x, sucias)]):
                continue
            if not BAJA.search(texto := _textos(f, funciones)) or _comparada("cantidad", ast.parse(texto)):
                continue
            n = min(pedidas, key=lambda x: x.lineno)
            numero = re.search(r"(?:int|float|Decimal)\([^)]*(?:cantidad|unidades|qty|quantity)", texto, re.IGNORECASE)
            inf.errores.append(f"{relativa(p, raiz)}:{n.lineno} — {f.name}() descuenta existencias con la cantidad tal como llega («{ast.unparse(n)[:60]}»): "
                               f"no se mira que sea mayor que 0, así que una venta de -5 suma género y una de 0 queda guardada"
                               f"{'' if numero else ', y «abc» da error 500 porque ni se convierte a número'}. La pantalla puede tener min=1, pero el servidor "
                               "también tiene que mirarlo: convierte la cantidad a número y, si no es mayor que 0, no guardes nada y dilo con un mensaje claro; "
                               "pruébalo con -5, con 0 y con abc")
            return


def _fecha_sin_mirar(raiz: Path, arboles: dict[Path, ast.AST], funciones: dict[str, ast.AST], inf) -> None:
    for p, a in arboles.items():
        for f in (x for x in ast.walk(a) if isinstance(x, Funcion)):
            for n in ast.walk(f):
                if not (isinstance(n, ast.Compare) and len(n.ops) == 1 and isinstance(n.ops[0], (ast.Lt, ast.Gt, ast.LtE, ast.GtE)) and isinstance(n.left, ast.Name)):
                    continue
                nombre = n.left.id
                if "fecha" not in nombre.lower() or not re.search(r"hoy|today|now", ast.unparse(n.comparators[0]), re.IGNORECASE):
                    continue
                texto = _textos(f, funciones)
                llega = re.search(rf"\b{nombre} = [^\n]*(?:form|json|data|datos)\b[^\n]*['\"]\w*fecha\w*['\"]", texto)
                if not llega or VALIDA_FECHA.search("\n".join(x for x in texto.splitlines() if nombre in x)) or not GUARDA.search(texto):
                    continue
                inf.avisos.append(f"{relativa(p, raiz)}:{n.lineno} — {f.name}() compara la fecha como si fuera un texto: «2026-99-99» o «zzz» pasan el «{ast.unparse(n)}» y se guardan. "
                                  "Conviértela primero con date.fromisoformat() dentro de un try y, si no es una fecha, dilo sin guardar nada")
                return


def _lo_acepta(g: ast.AST, estado: str) -> bool:
    """La cancelación deja pasar un pedido que está en ese estado."""
    admitidos, negados, hay = set(), set(), False
    for n in ast.walk(g):
        if isinstance(n, ast.Compare) and re.search(r"estado|status", ast.unparse(n), re.IGNORECASE):
            dichos = {c.value.lower() for c in ast.walk(n) if isinstance(c, ast.Constant) and isinstance(c.value, str)} - {"estado", "status"}
            if isinstance(n.ops[0], (ast.NotIn, ast.NotEq)):
                admitidos, hay = admitidos | dichos, True
            else:
                negados |= dichos
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and (m := re.search(r"\bWHERE\b.*\b(?:estado|status)\s*(?:=|IN)\s*(.*)", n.value, re.IGNORECASE | re.DOTALL)
                ) and (dichos := set(re.findall(r"'([\w ]+)'", m.group(1).lower()))):
            admitidos, hay = admitidos | dichos, True
    return estado.lower() in admitidos if hay else estado.lower() not in negados


def _cancelar_sin_devolver(raiz: Path, arboles: dict[Path, ast.AST], funciones: dict[str, ast.AST], esquema: str, inf) -> None:
    if re.search(r"CREATE\s+TRIGGER", esquema, re.IGNORECASE):
        return
    todas = [(p, f, ast.unparse(f), _textos(f, funciones)) for p, a in arboles.items() for f in ast.walk(a) if isinstance(f, Funcion)]
    descuentan = []
    for _, f, suyo, texto in todas:
        if BAJA.search(texto):
            for t, e in [*PONE_ESTADO.findall(suyo), *ESTADO_ORM.findall(suyo)]:
                if not CANCELADO.search(e) and not CERRADO.search(e):
                    descuentan.append((f.name, t.lower(), e))
    for p, g, suyo, texto in todas:
        for t, e in [*PONE_ESTADO.findall(suyo), *ESTADO_ORM.findall(suyo)]:
            if not CANCELADO.search(e) or SUBE.search(texto) or BAJA.search(texto):
                continue
            for quien, tabla, estado in descuentan:
                if quien != g.name and (tabla == t.lower()) and _lo_acepta(g, estado):
                    inf.errores.append(f"{relativa(p, raiz)}:{g.lineno} — Cancelar no devuelve las existencias: {quien}() descuenta los productos al dejarlo «{estado}», y {g.name}() "
                                       f"deja cancelar uno «{estado}» sin sumarlos otra vez, así que lo cancelado desaparece del almacén. Al cancelar, si ya se había descontado, "
                                       "vuelve a sumar cada línea en la misma transacción y una sola vez; pruébalo: confirmar, cancelar, y las existencias quedan como al principio")
                    return
    _cancelar_tras_crear(raiz, todas, inf)


CREA = re.compile(rf"\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+{TABLA}\b", re.IGNORECASE)
PONE_ESTADO_DADO = re.compile(rf"\bUPDATE\s+{TABLA}\s+SET\s+[^;]*?\b(?:estado|status)\s*=\s*(?:\?|%s|:\w+)", re.IGNORECASE)


def _cancelar_tras_crear(raiz: Path, todas: list, inf) -> None:
    """m4319: el pedido descuenta el pan al crearse y «cambiar estado» acepta «cancelado» (un valor más de la lista) con
    UPDATE ... SET estado = ?, sin devolver nada: lo cancelado desaparece del almacén."""
    crean = {}
    for _, f, suyo, texto in todas:
        if BAJA.search(texto):
            for t in CREA.findall(suyo):
                crean.setdefault(t.lower(), f.name)
    for p, g, suyo, texto in todas:
        if g.name in crean.values() or SUBE.search(texto) or BAJA.search(texto):
            continue
        cancela = next((n.value for n in ast.walk(g) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                        and re.fullmatch(r"\w+", n.value) and CANCELADO.search(n.value)), None)
        tabla = next((t.lower() for t in PONE_ESTADO_DADO.findall(suyo) if t.lower() in crean), None)
        aparte = any(isinstance(n, ast.If) and cancela and cancela in ast.unparse(n.test) for n in ast.walk(g))
        if cancela and tabla and not aparte:
            inf.errores.append(f"{relativa(p, raiz)}:{g.lineno} — Cancelar no devuelve las existencias: {crean[tabla]}() descuenta los productos al crear "
                               f"el registro en {tabla}, y {g.name}() deja ponerlo «{cancela}» sin sumarlos otra vez, así que lo cancelado desaparece del almacén. "
                               "Al pasar a cancelado (y solo si antes no lo estaba), vuelve a sumar cada línea en la misma transacción; pruébalo: crear, cancelar, "
                               "y las existencias quedan como al principio")
            return


ESTADO_LIBRE = re.compile(r"\bSET\s+(?:[^;]*?,\s*)?(?:estado|status)\s*=\s*(?:\?|%s|:\w+)", re.IGNORECASE)
# El estado puede ir en cualquier sitio de la lista de columnas: `SELECT estado, total` se lee luego como fila[0] o desempaquetado.
LEE_ESTADO = re.compile(r"\bSELECT\s+((?:[\w.]+(?:\s+AS\s+\w+)?\s*,\s*)*)(?:\w+\.)?(?:estado|status)\b(?:\s+AS\s+\w+)?\s*(FROM\b)?", re.IGNORECASE)
VENTA_NUEVA = re.compile(r"INSERT\s+INTO\s+[\"'`]?venta|\bVenta\(|\bSale\(", re.IGNORECASE)


def _sucio(e: ast.AST, sucias: set[str]) -> bool:
    return bool(re.search(r"\brequest\.|get_json", ast.unparse(e)) or {x.id for x in ast.walk(e) if isinstance(x, ast.Name)} & sucias)


def _llamado(n: ast.AST) -> str:
    """El nombre de lo que se llama en `f(x)` o `o.f(x)`; en `o.f` (una propiedad), `f`."""
    n = n.func if isinstance(n, ast.Call) else n
    return getattr(n, "attr", getattr(n, "id", ""))


def _contesta_llamada(n: ast.AST, sucias: set[str], actuales: set[str], filas: set[str]) -> bool:
    """`esta_cerrado(fila)`, `obtener_estado(pid)` o `pedido.estados_permitidos()`: una función o un método de casa que contesta con
    el estado que ya tiene (marcas `%` y `!` de `_marcas`). No, si el dato del que lo lee es el que llega: `validar(request.form)`."""
    if isinstance(n, ast.Attribute):
        return "!" + n.attr in actuales and not _sucio(n.value, sucias)
    if not isinstance(n, ast.Call) or "%" + (nombre := _llamado(n)) not in actuales or isinstance(n.func, ast.Attribute) and _sucio(n.func.value, sucias):
        return False
    return not any(f"%{nombre}:{clave}" in actuales and _sucio(a, sucias) and not CONSULTA.search(ast.unparse(a)) and not _es_busqueda(a, filas, sucias)
                   for clave, a in [*enumerate(n.args), *((k.arg, k.value) for k in n.keywords)])


def _leido_de(n: ast.AST) -> ast.AST | None:
    """El `x` de `x["estado"]`, `x.estado` o `x.get("estado")`."""
    if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and n.slice.value in ("estado", "status"):
        return n.value
    if isinstance(n, ast.Attribute) and n.attr in ("estado", "status"):
        return n.value
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" and n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value in ("estado", "status"):
        return n.func.value
    return None


def _lee_estado(e: ast.AST, sucias: set[str], actuales: set[str] = frozenset()) -> bool:
    """`x["estado"]`, `x.estado` o `x.get("estado")` sobre algo que no llega de la petición, o sobre la fila que se busca en la base
    con un dato suyo: `obtener_pedido(pid)["estado"]`. También, llamar a lo que contesta con el estado. En `actuales`, `=nombre` es una
    función de casa que devuelve filas."""
    filas = {q[1:] for q in actuales if q.startswith("=")}
    for n in ast.walk(e):
        if _contesta_llamada(n, sucias, actuales, filas):
            return True
        base = _leido_de(n)
        if base is not None and (not _sucio(base, sucias) or CONSULTA.search(ast.unparse(base)) or _es_busqueda(base, filas, sucias)):
            return True
    return False


def _consulta_de_estado(e: ast.AST):
    """(posición del estado entre las columnas, si es la única) de una consulta que lo lee, o None."""
    for c in ast.walk(e):
        if isinstance(c, ast.Constant) and isinstance(c.value, str) and (m := LEE_ESTADO.search(c.value)):
            return m[1].count(","), not m[1] and bool(m[2])
    return None


def _consultas(f: ast.AST, asignaciones: list) -> dict[int, tuple[int, bool]]:
    """Las asignaciones que reciben el estado de una consulta: `fila = db.execute(SQL).fetchone()`, o `cur.execute(SQL)` y
    después `fila = cur.fetchone()` (cuenta la última orden de ese cursor antes de leer)."""
    ordenes = sorted(((n.lineno, n.func.value.id, _consulta_de_estado(n.args[0])) for n in ast.walk(f)
                      if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "execute"
                      and isinstance(n.func.value, ast.Name) and n.args), key=lambda x: x[0])
    consultas = {}
    for n in asignaciones:
        dato = _consulta_de_estado(n.value)
        for x in ast.walk(n.value):
            if dato is None and isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and x.func.attr.startswith("fetch") and isinstance(x.func.value, ast.Name):
                previas = [d for linea, cursor, d in ordenes if cursor == x.func.value.id and linea <= x.lineno]
                dato = previas[-1] if previas else None
        if dato is not None:
            consultas[id(n)] = dato
    return consultas


def _usa(e: ast.AST, actuales: set[str]) -> bool:
    """`e` menciona el estado actual: una variable que salió de él, o la columna de la fila que lo trae (`fila[0]`)."""
    return any(isinstance(x, (ast.Name, ast.Subscript)) and ast.unparse(x) in actuales for x in ast.walk(e))


def _tal_cual(v: ast.AST, actuales: set[str]) -> bool:
    """El valor es el propio dato (`fila["estado"]`, `x.get("estado")`, `(x or "").strip()`), no algo que se calcula con él (`SALTOS[x]`).
    Con `*` delante van en `actuales` las variables calculadas con el estado."""
    if isinstance(v, ast.Name):
        return "*" + v.id not in actuales
    if isinstance(v, ast.Subscript):
        return isinstance(v.slice, ast.Constant)
    if isinstance(v, ast.BoolOp):
        return _tal_cual(v.values[0], actuales) and all(isinstance(x, ast.Constant) for x in v.values[1:])
    if isinstance(v, ast.IfExp):
        return _tal_cual(v.body, actuales) and isinstance(v.orelse, ast.Constant)
    if isinstance(v, ast.Call):
        nombre = _llamado(v)
        if "%=" + nombre in actuales:
            return True  # `obtener_estado(pid)` devuelve el propio estado
        if nombre == "str" and v.args:
            return _tal_cual(v.args[0], actuales)
        if not isinstance(v.func, ast.Attribute):
            return False
        if nombre in ("strip", "lower", "upper", "casefold"):
            return _tal_cual(v.func.value, actuales)
        return nombre == "get" and bool(v.args) and isinstance(v.args[0], ast.Constant) or nombre.startswith(("fetch", "scalar", "first", "one"))
    return isinstance(v, ast.Attribute)


def _es_el_que_llega(e: ast.AST, sucias: set[str], actuales: set[str]) -> bool:
    """`e` es el estado nuevo tal como llega: `request.form["estado"]`, o una variable así (en `actuales` va con `+` delante)."""
    if isinstance(e, ast.Name):
        return "+" + e.id in actuales
    return _tal_cual(e, actuales) and _sucio(e, sucias) and bool(ESTADO_CLAVE.search(ast.unparse(e)))


def _solo_mira_si_cambia(c: ast.AST, sucias: set[str], actuales: set[str]) -> bool:
    """`nuevo != pedido["estado"]` o `if nuevo == actual: return` solo miran si cambia algo: entregado → listo → entregado sigue pasando."""
    if not (isinstance(c, ast.Compare) and len(c.ops) == 1 and isinstance(c.ops[0], (ast.Eq, ast.NotEq))):
        return False
    lados = (c.left, c.comparators[0])
    return any(_es_el_que_llega(a, sucias, actuales) and _tal_cual(b, actuales) and (_lee_estado(b, sucias, actuales) or _usa(b, actuales))
               for a, b in (lados, lados[::-1]))


def _vacio(v: ast.AST) -> bool:
    """Un valor de relleno: una constante, `[]` o `{}`."""
    return isinstance(v, ast.Constant) or isinstance(v, (ast.List, ast.Tuple, ast.Set)) and not v.elts or isinstance(v, ast.Dict) and not v.keys


def _apagado(v: ast.AST) -> bool:
    """Con lo que empieza un aviso o una bandera: `error = None`, `errores = []`, `permitido = True`."""
    if isinstance(v, ast.Constant):
        return v.value in (None, True, False, "")
    return _vacio(v) or isinstance(v, ast.Call) and getattr(v.func, "id", "") in ("list", "dict", "set") and not v.args


def _del_estado(v: ast.AST, actuales: set[str]) -> bool:
    """Lo devuelto es el estado que ya tiene o se contesta con él: una comparación, `SALTOS[actual]`, el aviso que depende de él.
    Una fila, un diccionario o un texto que solo lo llevan dentro, no."""
    if isinstance(v, (ast.Compare, ast.BoolOp, ast.UnaryOp)):
        return _estado_actual(v, set(), actuales)
    if isinstance(v, ast.IfExp):
        ramas = [x for x in (v.body, v.orelse) if not _vacio(x)]
        return all(_del_estado(x, actuales) for x in ramas) if ramas else _estado_actual(v.test, set(), actuales)
    if isinstance(v, ast.Name):
        return v.id in actuales or "?" + v.id in actuales
    if isinstance(v, ast.Subscript):
        dato = _consulta_de_estado(v)  # `db.execute("SELECT estado …").fetchone()[0]`
        return dato is not None and isinstance(v.slice, ast.Constant) and v.slice.value == dato[0] or _lee_estado(v, set(), actuales) or _usa(v, actuales)
    if isinstance(v, ast.Call):
        nombre = _llamado(v)
        if nombre in ("str", "list", "tuple", "set", "sorted") and v.args:
            return _del_estado(v.args[0], actuales)
        if isinstance(v.func, ast.Attribute) and nombre in ("strip", "lower", "upper", "casefold"):
            return _del_estado(v.func.value, actuales)
        if nombre == "get" and v.args:
            return _lee_estado(v, set(), actuales) or _usa(v.args[0], actuales)
        return _contesta_llamada(v, set(), actuales, set())
    return isinstance(v, ast.Attribute) and _lee_estado(v, set(), actuales)


def _habla_de_estados(g: ast.AST, conocidas: set[str]) -> bool:
    """Algo en `g` puede venir del estado. Sin esto no hace falta seguirle las variables (que es lo que cuesta)."""
    return any(_leido_de(n) is not None or _llamado(n) in conocidas or NOMBRA_ESTADOS.search(_llamado(n))
               or isinstance(n, ast.Constant) and isinstance(n.value, str) and (re.search(r"estado|status", n.value, re.IGNORECASE) or VALOR_ESTADO.fullmatch(n.value))
               for n in ast.walk(g))


def _contesta(g: ast.AST, marcas: set[str]) -> bool | None:
    """¿Todo lo que devuelve `g` sale del estado? None si no; si sí, True cuando es el propio estado y no un juicio sobre él."""
    vuelve = [n.value for n in ast.walk(g) if isinstance(n, ast.Return) and n.value is not None and not _vacio(n.value)]
    montado = (ast.Dict, ast.List, ast.Tuple, ast.Set, ast.JoinedStr, ast.DictComp, ast.ListComp)  # nunca es el estado: ver `_del_estado`
    if not vuelve or any(isinstance(v, montado) for v in vuelve) or not _habla_de_estados(g, {m[1:] for m in marcas if m[0] in "!%"}):
        return None
    actuales = _actuales(g, set(), marcas)
    montones = {t.id for n in ast.walk(g) if isinstance(n, ast.Assign) and isinstance(n.value, (ast.Dict, ast.List, ast.Tuple)) and not _vacio(n.value)
                for t in n.targets if isinstance(t, ast.Name)}
    if not all(_del_estado(v, actuales - montones) for v in vuelve):
        return None
    return all(_tal_cual(v, actuales) for v in vuelve)


def _marcas(arboles: dict[Path, ast.AST], homonimas: dict[str, list[ast.AST]], filas: set[str]) -> set[str]:
    """Lo que hay que saber de las funciones de casa. `=nombre`: devuelve filas. `!nombre`: método o propiedad del pedido que contesta
    con su estado. `%nombre`: función que contesta con el estado; `%nombre:0` (o `:pedido`), que lo lee de ese dato que recibe.
    `%=nombre`: lo que devuelve es el propio estado. `@nombre`: diccionario de casa cuyas claves son estados."""
    marcas = {"=" + n for n in filas}
    marcas |= {"@" + d.id for a in arboles.values() for n in getattr(a, "body", []) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict)
               and sum(isinstance(k, ast.Constant) and isinstance(k.value, str) and bool(VALOR_ESTADO.fullmatch(k.value)) for k in n.value.keys) >= 2
               for d in n.targets if isinstance(d, ast.Name)}  # `TRANS = {"pendiente": [...], "listo": [...]}`
    rutas = {id(r.funcion) for r in rutas_de(arboles)}
    metodos = [m for a in arboles.values() for c in ast.walk(a) if isinstance(c, ast.ClassDef) and TABLA_PEDIDO.search(c.name)
               for m in c.body if isinstance(m, Funcion) and [y.arg for y in m.args.args] == ["self"]]
    for _ in range(2):  # una puede apoyarse en otra: `pedido_cerrado` en `obtener_estado`
        for m in metodos:
            if (propio := _contesta(m, marcas)) is not None:
                marcas |= {"!" + m.name, *(["%=" + m.name] if propio else [])}
        for nombre, fs in homonimas.items():
            datos = [[y.arg for y in g.args.args if y.arg not in ("self", "cls")] for g in fs]
            if nombre in ("get", "pop", "setdefault") or nombre.startswith("__") or not all(datos) or any(id(g) in rutas for g in fs):
                continue
            como = [_contesta(g, marcas) for g in fs]
            if None in como:
                continue
            marcas |= {"%" + nombre, *(["%=" + nombre] if all(como) else [])}
            for g, params in zip(fs, datos):
                leidos = {b.id for n in ast.walk(g) if isinstance(b := _leido_de(n), ast.Name)}
                marcas |= {f"%{nombre}:{c}" for i, x in enumerate(params) if x in leidos for c in (i, x)}
    return marcas


def _pregunta_estado(e: ast.AST, sucias: set[str], actuales: set[str]) -> bool:
    """Llama a algo de casa que juzga según el estado (no a lo que solo lo devuelve)."""
    filas = {q[1:] for q in actuales if q.startswith("=")}
    return any(_contesta_llamada(n, sucias, actuales, filas) and "%=" + _llamado(n) not in actuales for n in ast.walk(e))


def _es_juicio(v: ast.AST, sucias: set[str], actuales: set[str]) -> bool:
    """El valor dice si el salto vale: una comparación con el estado actual, o una función que recibe el actual y el que llega."""
    if _pregunta_estado(v, sucias, actuales):
        return True
    if isinstance(v, ast.BoolOp):
        return any(_es_juicio(x, sucias, actuales) for x in v.values)
    if isinstance(v, ast.UnaryOp) and isinstance(v.op, ast.Not):
        return _es_juicio(v.operand, sucias, actuales)
    if isinstance(v, ast.Compare):
        return _estado_actual(v, sucias, actuales)
    if isinstance(v, ast.Call):
        args = [*v.args, *(k.value for k in v.keywords)]
        return (any(_usa(a, actuales) or _lee_estado(a, sucias, actuales) for a in args)
                and any({x.id for x in ast.walk(a) if isinstance(x, ast.Name)} & sucias for a in args))
    return False


def _actuales(f: ast.AST, sucias: set[str], semilla: set[str] = frozenset()) -> set[str]:
    """Las variables que salen del estado que ya tiene: `actual = orden["estado"]`, y de ahí `permitidos = SALTOS[actual]`.
    Con `?` delante van las que guardan el juicio: `permitido = nuevo in SALTOS[actual]`, y luego `if not permitido:`.
    También llevan `?` los avisos y banderas que se ponen dentro de un `if` que mira el estado.
    `semilla`: parámetros que reciben el estado, y las marcas `+`, `=`, `!` y `%`."""
    actuales: set[str] = set(semilla)
    asignaciones = [n for n in ast.walk(f) if isinstance(n, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and n.value is not None]
    consultas = _consultas(f, asignaciones)
    for _ in range(3):
        for n in asignaciones:
            destinos = n.targets if isinstance(n, ast.Assign) else [n.target]
            if (dato := consultas.get(id(n))) is not None:
                i, sola = dato
                for d in destinos:
                    if isinstance(d, (ast.Tuple, ast.List)):
                        actuales |= {x.id for e in d.elts[i:i + 1] for x in ast.walk(e) if isinstance(x, ast.Name)}
                    elif isinstance(d, ast.Name):
                        actuales.add(d.id if sola else f"{d.id}[{i}]")
            elif _lee_estado(n.value, sucias, actuales) or _usa(n.value, actuales):
                for d in destinos:
                    salen = {x.id for x in ast.walk(d) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)}
                    actuales |= salen
                    if not _tal_cual(n.value, actuales):
                        actuales |= {"*" + x for x in salen}
            # `actual = fila[3]` y `actual, total = fila`: el estado es el que luego se usa como tal
            actuales |= {x for d in destinos for de, x in _por_posicion(n.value, d, sucias)
                         if de in actuales or _como_estado(lambda y, x=x: isinstance(y, ast.Name) and y.id == x, f, semilla)}
            if _es_el_que_llega(n.value, sucias, actuales):
                actuales |= {"+" + d.id for d in destinos if isinstance(d, ast.Name)}
            if _es_juicio(n.value, sucias, actuales):
                actuales |= {"?" + x.id for d in destinos for x in ast.walk(d) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)}
    # `error = None` … `if pedido["estado"] in CERRADOS: error = "…"` … `if error:` también es mirar el estado
    apagadas = {d.id for n in asignaciones if isinstance(n, ast.Assign) and _apagado(n.value) for d in n.targets if isinstance(d, ast.Name)}
    for si in (x for x in ast.walk(f) if isinstance(x, ast.If) and _estado_actual(x.test, sucias, actuales)):
        for s in (y for b in _ramas(si) for y in ast.walk(b)):
            puestas = ({x for d in s.targets for x in _destino(d)} if isinstance(s, ast.Assign) and isinstance(s.value, (ast.Constant, ast.JoinedStr))
                       else _destino(s.func.value) if isinstance(s, ast.Call) and isinstance(s.func, ast.Attribute) and s.func.attr in ("append", "add") else set())
            actuales |= {"?" + x for x in puestas & apagadas}
    return actuales - sucias


# un estado escrito como tal («entregado», «cancelada»), no la acción que lo pide («cancelar»)
VALOR_ESTADO = re.compile(r"(?:en[ _])?(?:pendiente|pending|entregad[oa]|delivered|completad[oa]|completed|finalizad[oa]|cancelad[oa]|cancell?ed|anulad[oa]|"
                          r"voided|listo|ready|producci[oó]n|preparaci[oó]n)", re.IGNORECASE)
NOMBRA_ESTADOS = re.compile(r"cerrad|entregad|cancelad|finaliz|transic|salto|permitid|siguiente|flujo", re.IGNORECASE)


def _como_estado(es_el, donde: ast.AST, marcas: set[str] = frozenset()) -> bool:
    """En `donde`, lo que cumple `es_el` se compara con estados («entregado», CERRADOS) o es la clave de la tabla de saltos."""
    for n in ast.walk(donde):
        if isinstance(n, ast.Compare):
            lados = [n.left, *n.comparators]
            if any(es_el(x) for x in lados) and any(
                    isinstance(c, ast.Constant) and isinstance(c.value, str) and VALOR_ESTADO.fullmatch(c.value)
                    or isinstance(c, (ast.Name, ast.Attribute)) and NOMBRA_ESTADOS.search(_llamado(c)) for x in lados for c in ast.walk(x)):
                return True
        clave, tabla = ((n.slice, n.value) if isinstance(n, ast.Subscript)
                        else (n.args[0], n.func.value) if isinstance(n, ast.Call) and n.args and isinstance(n.func, ast.Attribute) and n.func.attr == "get"
                        else (None, None))
        if clave is not None and es_el(clave) and (NOMBRA_ESTADOS.search(t := ast.unparse(tabla)) or "@" + t in marcas):
            return True
    return False


def _compara_por_posicion(test: ast.AST, sucias: set[str], marcas: set[str] = frozenset()) -> bool:
    """`fila[3] == "entregado"`, `fila[3] in CERRADOS` o `SALTOS.get(fila[1])`: la columna del estado leída por su posición."""
    return _como_estado(lambda x: isinstance(x, ast.Subscript) and isinstance(x.slice, ast.Constant) and type(x.slice.value) is int and not _sucio(x.value, sucias), test, marcas)


def _por_posicion(v: ast.AST, d: ast.AST, sucias: set[str]) -> list[tuple[str, str]]:
    """(columna, nombre que la recibe) en `actual = fila[3]` o `actual, total = fila`."""
    if _sucio(v, sucias):
        return []
    if isinstance(v, ast.Name) and isinstance(d, (ast.Tuple, ast.List)):
        return [(f"{v.id}[{i}]", e.id) for i, e in enumerate(d.elts) if isinstance(e, ast.Name)]
    if isinstance(v, ast.Subscript) and isinstance(v.slice, ast.Constant) and type(v.slice.value) is int and isinstance(d, ast.Name):
        return [(ast.unparse(v), d.id)]
    return []


def _solo_mira_si_hay(test: ast.AST, actuales: set[str]) -> bool:
    """`if not obtener_estado(pid):` u `obtener_estado(pid) is None`: mira si el pedido existe, no en qué estado está."""
    if isinstance(test, ast.Compare) and all(isinstance(o, (ast.Is, ast.IsNot)) for o in test.ops):
        test = test.left
    return isinstance(test, ast.Call) and "%=" + _llamado(test) in actuales


def _estado_actual(test: ast.AST, sucias: set[str], actuales: set[str] = frozenset()) -> bool:
    """La condición mira el estado que ya tiene el pedido (no el que llega), directamente o por una variable que salió de él.
    La variable cuenta si se compara o se pasa a una función: `if not fila:` solo mira que el pedido exista."""
    if isinstance(test, ast.BoolOp):
        return any(_estado_actual(x, sucias, actuales) for x in test.values)
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return _estado_actual(test.operand, sucias, actuales)
    if _solo_mira_si_cambia(test, sucias, actuales):
        return False
    if _solo_mira_si_hay(test, actuales):
        return False
    if _lee_estado(test, sucias, actuales) or isinstance(test, ast.Name) and "?" + test.id in actuales:
        return True
    if isinstance(test, ast.Compare) and any(isinstance(x, ast.Name) and "?" + x.id in actuales for x in ast.walk(test.left)):
        return True  # `if error is not None:`, `if len(errores) > 0:`
    if _compara_por_posicion(test, sucias, actuales):
        return True
    usados = [c for n in ast.walk(test) if isinstance(n, ast.Call) for c in [*n.args, *(k.value for k in n.keywords)]]
    usados += [n for n in ast.walk(test) if isinstance(n, ast.Compare) and not all(isinstance(o, (ast.Is, ast.IsNot)) for o in n.ops)]
    return any(_usa(u, actuales) for u in usados)


def _decide_por_estado(n: ast.AST, sucias: set[str], actuales: set[str]) -> bool:
    """Un `if` que mira el estado que ya tiene el pedido, o un `match` sobre él."""
    if isinstance(n, ast.If):
        return _estado_actual(n.test, sucias, actuales)
    return isinstance(n, ast.Match) and (_estado_actual(n.subject, sucias, actuales) or _usa(n.subject, actuales))


def _ramas(n: ast.AST) -> list:
    """Las sentencias de un `if` (las dos ramas) o de todos los `case` de un `match`."""
    return [*n.body, *n.orelse] if isinstance(n, ast.If) else [s for c in n.cases for s in c.body]


def _solo_si_estado(f: ast.AST, nodo: ast.AST, sucias: set[str], actuales: set[str]) -> bool:
    """La escritura está dentro de un `if` que mira el estado que ya tiene: guardar solo si se permite, y avisar en el `else`."""
    return any(_decide_por_estado(n, sucias, actuales) and any(x is nodo for b in _ramas(n) for x in ast.walk(b)) for n in ast.walk(f))


DE_USUARIO = re.compile(r"(?<!\.)\bsession\b|current_user|\busuario|\buser", re.IGNORECASE)
LEE_PEDIDOS = re.compile(r"\b(?:FROM|JOIN)\s+\W*\w*(?:pedido|encargo|orden|order|venta|sale)|(?:pedido|encargo|orden|order|venta|sale)\w*\.(?:query|objects)\b"
                         r"|(?:\bget|get_or_404|query|select)\(\s*\w*(?:pedido|encargo|orden|order|venta|sale)", re.IGNORECASE)


def _va_del_pedido(c: ast.Call, h: ast.AST) -> bool:
    """La llamada puede hablar de este pedido: recibe (o es método de) algo que no es un texto fijo ni cosa del usuario, o la función
    lee los pedidos. `usuario_actual()` o `@requiere_rol("admin")` miran el estado de otra cosa."""
    dados = [*c.args, *(k.value for k in c.keywords), *([c.func.value] if isinstance(c.func, ast.Attribute) else [])]
    return any(not isinstance(a, ast.Constant) and not DE_USUARIO.search(ast.unparse(a)) for a in dados) or bool(LEE_PEDIDOS.search(ast.unparse(h)))


def _pares(h: ast.AST, c: ast.Call) -> list:
    """(parámetro, lo que se le pasa) en la llamada `c` a la función de casa `h`."""
    params = [x.arg for x in h.args.args if x.arg not in ("self", "cls")]
    return [*zip(params, c.args), *((k.arg, k.value) for k in c.keywords)]


def _lo_juzga_otra(f: ast.AST, nodo: ast.AST, homonimas: dict[str, list[ast.AST]], sucias: set[str], marcas: set[str] = frozenset()) -> bool:
    """Antes de guardar, la ruta llama a una función de casa que rechaza según el estado actual, o que lo compara con uno de sus
    parámetros: `validar_salto(pid, nuevo)`, `if not puede_cambiar(fila, nuevo):`, `validar_cambio(fila["estado"], nuevo)`."""
    en_la_ruta = _actuales(f, sucias, marcas)
    for c in ast.walk(f):
        if not isinstance(c, ast.Call) or c.lineno >= nodo.lineno:
            continue
        for h in homonimas.get(getattr(c.func, "attr", getattr(c.func, "id", "")), []):
            if h is f or not _va_del_pedido(c, h):
                continue
            params = [x.arg for x in h.args.args if x.arg not in ("self", "cls")]
            pares = _pares(h, c)
            llega = {q for q, a in pares if _sucio(a, sucias)}
            dado = {q for q, a in pares if q not in llega and (_lee_estado(a, sucias, en_la_ruta) or _usa(a, en_la_ruta))}
            semilla = marcas | {"+" + q for q, a in pares if _es_el_que_llega(a, sucias, en_la_ruta)}
            actuales = _actuales(h, llega, semilla | dado)
            # a quien solo recibe el estado actual hay que verlo lanzar: un valor devuelto lo tiene que mirar la ruta
            if _frena_estado(h, llega, semilla) or dado and _frena_estado(h, llega, semilla | dado, (ast.Raise,)):
                return True
            de_bucle = {x for n in ast.walk(h) if isinstance(n, (ast.For, ast.comprehension)) for x in _nombres(n.target)}
            for n in ast.walk(h):
                if isinstance(n, ast.Compare) and not _solo_mira_si_cambia(n, llega, actuales):
                    lados = [n.left, *n.comparators]
                    # el estado de cada fila de una lista no es el de este pedido: `[f for f in filas if f["estado"] == estado]`
                    del_estado = [x for x in lados if (_lee_estado(x, llega, actuales) or _usa(x, actuales)) and not _nombres(x) & de_bucle]
                    if del_estado and any(_nombres(x) & set(params) for x in lados if x not in del_estado):
                        return True
    return False


def _donde_con_estado(f: ast.AST) -> bool:
    """El WHERE de una consulta (o un `.where()`/`.filter()`) exige el estado: el `UPDATE` no cambia un pedido cerrado.
    Cada consulta por separado: el «WHERE id = ?» de un SELECT anterior no frena el «SET estado» de después."""
    for n in ast.walk(f):
        if isinstance(n, (ast.JoinedStr, ast.BinOp)) or (isinstance(n, ast.Constant) and isinstance(n.value, str)):
            # `unparse` escribe el salto de línea como «\n»: un WHERE sin sangría quedaba pegado a esa «n» y no se veía
            if re.search(r"\bWHERE\b[^;]*\b(?:estado|status)\b", re.sub(r"\\[ntr]", " ", ast.unparse(n)), re.IGNORECASE):
                return True
        elif (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("where", "filter", "filter_by")
              and re.search(r"\b(?:estado|status)\b", " ".join(ast.unparse(a) for a in [*n.args, *n.keywords]))):
            return True
    return False


def _homonimas(arboles: dict[Path, ast.AST]) -> dict[str, list[ast.AST]]:
    """Todas las funciones por nombre: la ruta y el método del modelo pueden llamarse igual."""
    homonimas: dict[str, list[ast.AST]] = {}
    for a in arboles.values():
        for x in ast.walk(a):
            if isinstance(x, Funcion):
                homonimas.setdefault(x.name, []).append(x)
    return homonimas


def _entregar_dos_veces(raiz: Path, arboles: dict[Path, ast.AST], funciones: dict[str, ast.AST], inf) -> None:
    """m4320: «cambiar estado» acepta cualquier estado y al pasar a «entregado» registra la venta: entregado → listo →
    entregado la cuenta dos veces, y un pedido cancelado se puede entregar."""
    homonimas = _homonimas(arboles)
    filas = _devuelven_filas(homonimas)
    marcas = _marcas(arboles, homonimas, filas)
    for p, a in arboles.items():
        for f in (x for x in ast.walk(a) if isinstance(x, Funcion)):
            if not re.search(r"\brequest\.|get_json", ast.unparse(f)):
                continue
            sucias, sitio, escritos = de_la_peticion(f, filas=filas, marcas=marcas), None, set()
            for n in ast.walk(f):
                if (isinstance(n, ast.Call) and len(n.args) > 1 and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)
                        and (m := ESTADO_LIBRE.search(n.args[0].value)) and isinstance(n.args[1], (ast.Tuple, ast.List))):
                    i = len(re.findall(r"\?|%s|:\w+", n.args[0].value[:m.end()])) - 1
                    if 0 <= i < len(n.args[1].elts) and _sucio(n.args[1].elts[i], sucias):
                        sitio = n
                elif isinstance(n, ast.Assign) and any(isinstance(d, ast.Attribute) and d.attr in ("estado", "status") for d in n.targets) and _sucio(n.value, sucias):
                    sitio = n
                    escritos |= {x for d in n.targets for x in _destino(d)}
            if not sitio:
                continue
            entrega = [n for n in ast.walk(f) if isinstance(n, ast.If) and any(
                isinstance(c, ast.Compare) and any(isinstance(x, ast.Constant) and isinstance(x.value, str) and re.match(r"entregad|deliver", x.value, re.IGNORECASE) for x in [c.left, *c.comparators])
                and _sucio(c, sucias | escritos) for c in ast.walk(n.test))]  # `if pedido.estado == "entregado"` tras guardarlo
            efecto = [n for n in entrega if VENTA_NUEVA.search(t := "\n".join([ast.unparse(x) for x in n.body] + [ast.unparse(funciones[k]) for k in
                      set(re.findall(r"\b(\w+)\(", "\n".join(ast.unparse(x) for x in n.body))) & set(funciones)])) or BAJA.search(t)]
            if not efecto:
                continue
            actuales = _actuales(f, sucias, marcas)
            if _solo_si_estado(f, sitio, sucias, actuales) or _lo_juzga_otra(f, sitio, homonimas, sucias, marcas):
                continue
            if any(_decide_por_estado(n, sucias, actuales) and any(isinstance(x, (ast.Return, ast.Raise)) or (isinstance(x, ast.Call) and getattr(x.func, "id", "") == "abort")
                                                                   for b in (n.body if isinstance(n, ast.If) else _ramas(n)) for x in ast.walk(b))
                   for n in ast.walk(f)) or any(isinstance(c, ast.Constant) and isinstance(c.value, str) and re.search(r"\bWHERE\b[^;]*\b(?:estado|status)\b", c.value, re.IGNORECASE) for c in ast.walk(f)):
                continue  # se mira el estado que ya tiene antes de cambiarlo
            inf.errores.append(f"{relativa(p, raiz)}:{sitio.lineno} — {f.name}() pone al pedido el estado que llegue en la petición y, al pasar a "
                               "«entregado», registra la venta o baja las existencias; pero no impide salir de «entregado» ni de «cancelado»: se puede "
                               "volver a «listo» y entregarlo otra vez (la venta se cuenta dos veces) o entregar un pedido cancelado. Antes de cambiar nada, "
                               "mira el estado que ya tiene: si está entregado o cancelado, no lo cambies y dilo con un mensaje claro; pruébalo entregando un "
                               "pedido, volviéndolo a «listo» y entregándolo otra vez, y entregando uno cancelado")


ESTADO_CLAVE = re.compile(r"['\"](?:estado|status)['\"]", re.IGNORECASE)
TABLA_PEDIDO = re.compile(r"pedido|encargo|orden|order|venta|sale", re.IGNORECASE)
BAJA_LLAMADA = re.compile(r"\bajustar\w*\(\s*-|\b(?:descontar|restar|bajar|quitar)\w*\(", re.IGNORECASE)
SUBE_LLAMADA = re.compile(r"\bajustar\w*\(\s*[^-\s)]|\b(?:sumar|devolver|reponer|restaurar|aumentar)\w*\(", re.IGNORECASE)


def _guarda_estado(f: ast.AST, homonimas: dict[str, list[ast.AST]], sucias: set[str]):
    """(nodo, función de casa o None) donde la ruta guarda tal cual el estado que llega en la petición:
    UPDATE ... SET estado = ?, `x.estado = nuevo` o `pedido.cambiar_estado(nuevo)` (m4323)."""
    nuevo = {t.id for n in ast.walk(f) if isinstance(n, ast.Assign) and ESTADO_CLAVE.search(v := ast.unparse(n.value))
             and (re.search(r"\brequest\.|get_json", v) or {x.id for x in ast.walk(n.value) if isinstance(x, ast.Name)} & sucias)
             for t in n.targets if isinstance(t, ast.Name)}
    if not nuevo:
        return None
    for n in ast.walk(f):
        if (isinstance(n, ast.Assign) and any(isinstance(d, ast.Attribute) and d.attr in ("estado", "status") for d in n.targets)
                and {x.id for x in ast.walk(n.value) if isinstance(x, ast.Name)} & nuevo):
            return n, None
        if not isinstance(n, ast.Call) or not any(isinstance(x, ast.Name) and x.id in nuevo for a in [*n.args, *(k.value for k in n.keywords)] for x in ast.walk(a)):
            continue
        if n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str) and ESTADO_LIBRE.search(n.args[0].value):
            return n, None
        for g in homonimas.get(getattr(n.func, "attr", getattr(n.func, "id", "")), []):
            if g is not f and (ESTADO_LIBRE.search(c := ast.unparse(g)) or re.search(r"\.(?:estado|status)\s*=", c)):
                return n, g  # la ruta y el método del modelo pueden llamarse igual
    return None


def _frena_estado(g: ast.AST, sucias: set[str], semilla: set[str] = frozenset(), corta: tuple = (ast.Return, ast.Raise)) -> bool:
    """Algún `if` mira el estado que ya tiene el pedido y rechaza (o solo deja pasar lo permitido)."""
    actuales = _actuales(g, sucias, semilla)
    return any(_decide_por_estado(n, sucias, actuales) and any(
        isinstance(x, corta) or (isinstance(x, ast.Call) and getattr(x.func, "id", getattr(x.func, "attr", "")) == "abort")
        for x in ast.walk(n)) for n in ast.walk(g))


def _guarda_solo_si_estado(g: ast.AST, semilla: set[str]) -> bool:
    """La función de casa escribe el estado dentro de un `if` que mira el que ya tiene, sin `return` ni `raise`:
    `if nuevo in SALTOS[self.estado]: self.estado = nuevo`. Todas sus escrituras deben estar así."""
    llega = {x.arg for x in g.args.args if x.arg not in ("self", "cls")}
    escrituras = [n for n in ast.walk(g)
                  if isinstance(n, ast.Assign) and any(isinstance(d, ast.Attribute) and d.attr in ("estado", "status") for d in n.targets)
                  or isinstance(n, ast.Call) and n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str) and ESTADO_LIBRE.search(n.args[0].value)]
    actuales = _actuales(g, llega, semilla)
    return bool(escrituras) and all(_solo_si_estado(g, n, llega, actuales) for n in escrituras)


def _estados_abiertos(raiz: Path, arboles: dict[Path, ast.AST], funciones: dict[str, ast.AST], esquema: str, inf) -> None:
    """m4323: «cambiar estado» guarda el estado que llegue (con tal de que esté en la lista) sin mirar el que ya tiene:
    entregado → cancelado → entregado → pendiente. Si el pedido descuenta el género al crearse, cancelarlo tampoco lo devuelve."""
    rutas = {id(r.funcion) for r in rutas_de(arboles)}
    homonimas = _homonimas(arboles)
    filas = _devuelven_filas(homonimas)
    marcas = _marcas(arboles, homonimas, filas)
    for p, a in arboles.items():
        for f in (x for x in ast.walk(a) if id(x) in rutas):
            if not re.search(r"\brequest\.|get_json", ast.unparse(f)) or f"{f.name}() pone al pedido el estado" in " ".join(inf.errores):
                continue
            sucias = de_la_peticion(f, filas=filas, marcas=marcas)
            if not (sitio := _guarda_estado(f, homonimas, sucias)):
                continue
            nodo, g = sitio
            propio = ast.unparse(f)
            texto = propio + ("\n" + ast.unparse(g) if g is not None else "")
            textos = ({c.value.lower() for c in ast.walk(f) if isinstance(c, ast.Constant) and isinstance(c.value, str)} | {esquema.lower()}
                      | {c.value.lower() for s in getattr(a, "body", []) if isinstance(s, ast.Assign)
                         for c in ast.walk(s.value) if isinstance(c, ast.Constant) and isinstance(c.value, str)})
            if not TABLA_PEDIDO.search(texto) or not any(CANCELADO.search(s) for s in textos) or not any(CERRADO.search(s) for s in textos):
                continue
            if _frena_estado(f, sucias, marcas) or _donde_con_estado(f) or (g is not None and _donde_con_estado(g)):
                continue
            actuales = _actuales(f, sucias, marcas)
            if g is not None:
                semilla = marcas | {"+" + q for q, x in _pares(g, nodo) if _es_el_que_llega(x, sucias, actuales)}
                if _frena_estado(g, {x.arg for x in g.args.args if x.arg not in ("self", "cls")}, semilla) or _guarda_solo_si_estado(g, semilla):
                    continue
            if _solo_si_estado(f, nodo, sucias, actuales) or _lo_juzga_otra(f, nodo, homonimas, sucias, marcas):
                continue
            inf.errores.append(f"{relativa(p, raiz)}:{nodo.lineno} — {f.name}() guarda el estado que llega en la petición sin mirar el que ya tiene (solo comprueba que "
                               "esté en la lista): un pedido entregado o cancelado se puede reabrir, volver a «pendiente» o entregar otra vez, y las cuentas del día "
                               "(ventas entregadas, existencias) cambian con cada vuelta. Define qué saltos se permiten (pendiente → en producción → listo → entregado, "
                               "y cancelar solo antes de entregar), y si el estado actual es entregado o cancelado no lo cambies y dilo con un mensaje claro; pruébalo "
                               "entregando un pedido, cancelándolo, entregándolo otra vez y volviéndolo a «pendiente»")
            if "Cancelar no devuelve las existencias" in " ".join(inf.errores) or SUBE.search(texto) or SUBE_LLAMADA.search(texto) or BAJA.search(texto):
                return
            crea = next((h for h in (x for b in arboles.values() for x in ast.walk(b) if id(x) in rutas and x is not f)
                         if (BAJA.search(t := _textos(h, funciones)) or BAJA_LLAMADA.search(t)) and re.search(r"INSERT\s+INTO\s+\w*(?:pedido|encargo|orden|order)|\.add_item\(|\bPedido\(", t, re.IGNORECASE)), None)
            if crea is not None:
                inf.errores.append(f"{relativa(p, raiz)}:{f.lineno} — Cancelar no devuelve las existencias: {crea.name}() descuenta los productos al crear el pedido y {f.name}() "
                                   "deja ponerlo «cancelado» sin sumarlos otra vez, así que lo cancelado desaparece del almacén. Al pasar a cancelado (y solo si antes no lo estaba), "
                                   "vuelve a sumar cada línea en la misma transacción; pruébalo: crear, cancelar, y las existencias quedan como al principio")
            return


PEDIDO_NUEVO = re.compile(r"\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+[\"'`]?\w*(?:pedido|encargo|orden|order)|\.add_item\(|\bPedido\(|\bEncargo\(|\bOrden\(", re.IGNORECASE)
TOPE = re.compile(r"\bMAX\w*|\bmax(?:imo|_\w+)|l[ií]mite|\blimit\b|stock|existencia|disponible|\ble=|NumberRange\(|\bmin\(", re.IGNORECASE)
TELEFONO_PEDIDO = re.compile(r"tel[eé]fono|\bphone\b|celular|m[oó]vil|whatsapp|\btel\b", re.IGNORECASE)
MIRA_TELEFONO = re.compile(r"isdigit|isnumeric|fullmatch|\bre\.(?:match|search|sub|compile)|phonenumbers|Regexp\(|\blen\(|valid|norm|limpi|clean|comprueb|check", re.IGNORECASE)
# Más estricto que MIRA_TELEFONO: que la función mire la forma, no solo el largo
FORMA_TELEFONO = re.compile(r"isdigit|isnumeric|fullmatch|\bre\.(?:match|search|sub|compile)|phonenumbers|Regexp\(", re.IGNORECASE)


def _mira_cero(f: ast.AST) -> bool:
    """Alguna comparación de una cantidad (cantidad, cant_f, qty…) contra 0 o 1."""
    return any(isinstance(n, ast.Compare) and CANT_AMPLIA.search(t := ast.unparse(n)) and A_CERO.search(t) for n in ast.walk(f))


def _tiene_tope(f: ast.AST, texto: str) -> bool:
    """¿Algún sitio compara la cantidad con algo mayor que 1 (un máximo, el stock) o la acota?"""
    if TOPE.search(texto):
        return True
    for n in ast.walk(f):
        if isinstance(n, ast.Compare):
            for op, izq, der in zip(n.ops, [n.left, *n.comparators], n.comparators):
                cantidad, otro = (izq, der) if isinstance(op, (ast.Gt, ast.GtE)) else (der, izq) if isinstance(op, (ast.Lt, ast.LtE)) else (None, None)
                if cantidad is not None and CANT_AMPLIA.search(ast.unparse(cantidad)) and not (isinstance(otro, ast.Constant) and isinstance(otro.value, (int, float)) and otro.value <= 1):
                    return True
    return False


def _telefono_sin_mirar(f: ast.AST, nombre: str, funciones: dict[str, ast.AST]) -> bool:
    """El teléfono llega y se guarda sin pasar por ninguna comprobación (ni aquí ni en una función de casa que lo reciba)."""
    for n in ast.walk(f):
        if isinstance(n, ast.Compare) and re.search(rf"\b{re.escape(nombre)}\b", ast.unparse(n)):
            return False
        if isinstance(n, ast.Call) and re.search(rf"\b{re.escape(nombre)}\b", ast.unparse(n)):
            llamada = getattr(n.func, "attr", getattr(n.func, "id", ""))
            if llamada in ("len", "isdigit", "isnumeric", "fullmatch", "match", "search", "sub") or re.search(r"valid|norm|limpi|clean|comprueb|check", llamada, re.IGNORECASE):
                return False
            if (g := funciones.get(llamada)) is not None and g is not f and MIRA_TELEFONO.search(ast.unparse(g)):
                return False
    return True


def _lee_telefono(n: ast.AST) -> bool:
    """`request.form["telefono"]` o `datos.get("telefono")`."""
    clave = n.slice if isinstance(n, ast.Subscript) else n.args[0] if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "get" and n.args else None
    return isinstance(clave, ast.Constant) and isinstance(clave.value, str) and bool(TELEFONO_PEDIDO.search(clave.value))


def _ya_comprobado(valor: ast.AST, funciones: dict[str, ast.AST]) -> bool:
    """Cada lectura del teléfono va metida en algo que lo comprueba: `telefono(request.form.get("telefono"))`."""
    leidas, comprobadas = set(), set()
    for n in ast.walk(valor):
        if _lee_telefono(n):
            leidas.add(id(n))
        if not isinstance(n, ast.Call):
            continue
        llamada = getattr(n.func, "attr", getattr(n.func, "id", ""))
        g = funciones.get(llamada)
        if (llamada in ("fullmatch", "match", "search", "sub") or re.search(r"valid|norm|limpi|clean|comprueb|check", llamada, re.IGNORECASE)
                or (g is not None and FORMA_TELEFONO.search(ast.unparse(g)))):
            comprobadas.update(id(x) for a in (*n.args, *(k.value for k in n.keywords)) for x in ast.walk(a) if _lee_telefono(x))
    return bool(leidas) and leidas <= comprobadas


def _pedido_y_telefono(raiz: Path, arboles: dict[Path, ast.AST], funciones: dict[str, ast.AST], inf) -> None:
    """Un pedido sin máximo en la cantidad (99999 pasa) y un teléfono guardado tal cual llega («abc» pasa) (m4323)."""
    rutas = {id(r.funcion) for r in rutas_de(arboles)}
    dicho_tope = dicho_tel = False
    for p, a in arboles.items():
        for f in (x for x in ast.walk(a) if id(x) in rutas):
            fuente = ast.unparse(f)
            if not re.search(r"\brequest\.|get_json", fuente) or not PEDIDO_NUEVO.search(texto := _textos(f, funciones)):
                continue
            if not dicho_tope and CLAVE_CANTIDAD.search(fuente) and _mira_cero(f) and not _tiene_tope(f, texto):
                dicho_tope = True
                inf.errores.append(f"{relativa(p, raiz)}:{f.lineno} — {f.name}() acepta cualquier cantidad grande en el pedido: comprueba que sea mayor que 0 pero no pone máximo "
                                   "ni mira las existencias, así que 99999 (o 1e308) pasa y deja un encargo imposible de preparar. Pon un máximo razonable (por ejemplo 1000 unidades por línea) "
                                   "y responde con un mensaje claro si se pasa; pruébalo con 99999")
            sucias = de_la_peticion(f)
            nombres = {n.targets[0].id for n in ast.walk(f) if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
                       and re.search(r"\brequest\.", v := ast.unparse(n.value)) and TELEFONO_PEDIDO.search(v) and not _ya_comprobado(n.value, funciones)} & sucias
            if not dicho_tel and any(GUARDA.search(texto) and _telefono_sin_mirar(f, nombre, funciones) for nombre in nombres):
                dicho_tel = True
                inf.errores.append(f"{relativa(p, raiz)}:{f.lineno} — {f.name}() guarda el teléfono del pedido tal como llega, sin comprobarlo: «abc» o «((((» quedan guardados. "
                                   "La pantalla puede tener un patrón, pero el servidor también tiene que mirarlo: quita lo que no sea cifra y exige al menos 7 cifras (o deja el campo vacío si es opcional); "
                                   "pruébalo con «abc»")


# m4332: «Cancelar» (jefe) anulaba la cuenta y la devolvía; el desplegable de estados ponía «cancelado» solo en la columna
DESHACE = re.compile(r"(?:anular|reembols|revertir|reintegr)\w*|(?:devolver|reponer|restaurar)_?(?:stock|existencias?|productos?|inventario|dinero|pagos?|anticipo|"
                     r"se[ñn]a|dep[oó]sito|cuenta|l[ií]neas?|material(?:es)?|repuestos?|insumos?|ingredientes?)\w*", re.IGNORECASE)
CONTRAPARTIDA = re.compile(r"devoluci[oó]n|reembolso|anulaci[oó]n|contrapartida", re.IGNORECASE)
# borrar lo cobrado, o cambiar la cuenta, también lo deshace (`quitar_cargos()` con su DELETE, sin nombre de «anular»)
BORRA_COBRO = re.compile(r"\bDELETE\s+FROM\s+(?:cuentas?|cargos?|pagos?|abonos?|cobros?|caja|ventas?|movimientos?)(?:_\w+)?\b"
                         r"|\bUPDATE\s+(?:cuentas?|cargos?|pagos?|abonos?|cobros?|caja)(?:_\w+)?\s+SET\b", re.IGNORECASE)


class _Casa:
    """Lo que cada función hace, mirado una sola vez: a quién llama, qué estados escribe y si deshace algo."""

    def __init__(self, homonimas: dict[str, list[ast.AST]]):
        self.homonimas, self._llama, self._escribe, self._deshace = homonimas, {}, {}, {}

    def llamadas(self, f: ast.AST) -> list[ast.AST]:
        if f in self._llama:
            return self._llama[f]
        self._llama[f] = [g for nombre in dict.fromkeys(_llamado(c) for c in ast.walk(f) if isinstance(c, ast.Call)) for g in self.homonimas.get(nombre, [])]
        return self._llama[f]

    def cierre(self, f: ast.AST) -> list[ast.AST]:
        """La función y las de casa a las que llama (todas las que se llamen así, tres niveles)."""
        vistas, tanda = dict.fromkeys([f]), [f]
        for _ in range(3):
            tanda = [g for h in tanda for g in self.llamadas(h) if g not in vistas]
            vistas.update(dict.fromkeys(tanda))
        return list(vistas)

    def escritos(self, f: ast.AST) -> list[tuple[str, str | None, ast.AST]]:
        if f not in self._escribe:
            self._escribe[f] = _estados_escritos(f)
        return self._escribe[f]

    def deshace(self, f: ast.AST) -> bool:
        for h in self.cierre(f):
            if h not in self._deshace:
                self._deshace[h] = _deshace(h)
            if self._deshace[h]:
                return True
        return False


def _deshace(f: ast.AST) -> bool:
    """Devuelve dinero o existencias: llama a `anular…`/`devolver_stock…`, apunta una «devolucion» o suma existencias."""
    for n in ast.walk(f):
        if isinstance(n, ast.Call):
            if DESHACE.fullmatch(_llamado(n)) or any(isinstance(c, ast.Constant) and isinstance(c.value, str) and CONTRAPARTIDA.fullmatch(c.value)
                                                     for a in (*n.args, *(k.value for k in n.keywords)) for c in ast.walk(a)):
                return True
        elif (isinstance(n, ast.Constant) and isinstance(n.value, str)
              and (BORRA_COBRO.search(n.value) or re.search(r"\bUPDATE\b", n.value, re.IGNORECASE) and SUBE.search(n.value))
              or isinstance(n, ast.AugAssign) and isinstance(n.op, ast.Add) and isinstance(n.target, ast.Attribute) and re.fullmatch(EXISTENCIAS, n.target.attr, re.IGNORECASE)):
            return True
    return False


def _estados_escritos(f: ast.AST) -> list[tuple[str, str | None, ast.AST]]:
    """(tabla, valor fijo o None si va en un parámetro, nodo) de cada `UPDATE <pedidos> SET estado = …` de la función."""
    res, con_datos = [], set()
    for n in ast.walk(f):
        sql = n.args[0] if isinstance(n, ast.Call) and n.args else n
        if not (isinstance(sql, ast.Constant) and isinstance(sql.value, str)) or id(sql) in con_datos:
            continue
        con_datos.add(id(sql))
        pone = re.split(r"\bWHERE\b", sql.value, flags=re.IGNORECASE)[0]  # `SET x = ? WHERE estado = 'cancelado'` no lo pone
        if m := PONE_ESTADO.search(pone):
            res.append((m[1].lower(), m[2].lower(), n))
        elif m := PONE_ESTADO_DADO.search(pone):
            i = len(re.findall(r"\?|%s|:\w+", pone[:m.end()])) - 1
            dado = n.args[1].elts if isinstance(n, ast.Call) and len(n.args) > 1 and isinstance(n.args[1], (ast.Tuple, ast.List)) else []
            v = dado[i] if 0 <= i < len(dado) else None
            res.append((m[1].lower(), v.value.lower() if isinstance(v, ast.Constant) and isinstance(v.value, str) else None, n))
    return res


def _anulaciones(arboles: dict[Path, ast.AST], casa: _Casa) -> dict[tuple[str, str], list[tuple[Path, ast.AST]]]:
    """(tabla, valor) → las funciones que, al ponerlo, deshacen el cobro o las existencias."""
    res: dict[tuple[str, str], list[tuple[Path, ast.AST]]] = {}
    for p, a in arboles.items():
        for f in (x for x in ast.walk(a) if isinstance(x, Funcion)):
            puestos = [x for h in casa.cierre(f) for x in casa.escritos(h)]
            if not puestos:
                continue
            claves = {(t, v) for t, v, _ in puestos if v and CANCELADO.search(v)}
            if claves and not casa.deshace(f):
                claves = set()
            for n in ast.walk(f):  # `if nuevo == "cancelado": cuentas.anular(…)` y después `SET estado = ?`
                if not (isinstance(n, ast.If) and isinstance(n.test, ast.Compare) and isinstance(n.test.ops[0], ast.Eq)):
                    continue
                lit = next((c.value.lower() for c in (n.test.left, *n.test.comparators) if isinstance(c, ast.Constant) and isinstance(c.value, str)), "")
                if CANCELADO.search(lit) and casa.deshace(ast.Module(body=n.body, type_ignores=[])):
                    claves |= {(t, lit) for t, v, _ in puestos if v is None}
            for k in claves:
                res.setdefault(k, []).append((p, f))
    return res


def _cadenas(e: ast.AST, nombres: dict[str, list[ast.AST]], vistos: tuple = ()) -> set[str] | None:
    """Las cadenas de una colección escrita en el código (`X`, `SALTOS.get(actual, ())`, `[c for c, _ in X]`), o None si no se sabe.
    Un nombre asignado varias veces: solo lo que está en todas."""
    if isinstance(e, ast.Name):
        if e.id in vistos or e.id not in nombres:
            return None
        todas = [_cadenas(v, nombres, (*vistos, e.id)) for v in nombres[e.id]]
        return None if None in todas else set.intersection(*todas)
    if isinstance(e, ast.Constant):
        return {e.value.lower()} if isinstance(e.value, str) else None
    if isinstance(e, (ast.Tuple, ast.List, ast.Set, ast.Dict)):
        elts = e.keys if isinstance(e, ast.Dict) else e.elts
        todas = [_cadenas(x, nombres, vistos) if isinstance(x, (ast.Constant, ast.Name)) else None for x in elts]
        return None if None in todas else set().union(*todas)
    if isinstance(e, ast.BinOp) and isinstance(e.op, (ast.Add, ast.BitOr)):
        a, b = _cadenas(e.left, nombres, vistos), _cadenas(e.right, nombres, vistos)
        return None if a is None or b is None else a | b
    if isinstance(e, ast.Subscript) or isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute) and e.func.attr == "get" and e.args:
        base = e.value if isinstance(e, ast.Subscript) else e.func.value
        while isinstance(base, ast.Name) and base.id not in vistos and len(nombres.get(base.id, [])) == 1:
            vistos, base = (*vistos, base.id), nombres[base.id][0]
        if not isinstance(base, ast.Dict):
            return None
        todas = [_cadenas(v, nombres, vistos) for v in (*base.values, *(e.args[1:] if isinstance(e, ast.Call) else []))]
        return None if None in todas else set().union(*todas)
    if isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id in ("list", "tuple", "set", "frozenset", "sorted") and len(e.args) == 1:
        return _cadenas(e.args[0], nombres, vistos)
    if isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute) and e.func.attr == "keys" and not e.args:
        return _cadenas(e.func.value, nombres, vistos)
    if isinstance(e, (ast.ListComp, ast.SetComp, ast.GeneratorExp)) and len(e.generators) == 1 and not e.generators[0].ifs:
        meta, de, elt = e.generators[0].target, e.generators[0].iter, e.elt
        if isinstance(meta, ast.Name) and isinstance(elt, ast.Name) and elt.id == meta.id:
            return _cadenas(de, nombres, vistos)
        primero = (isinstance(meta, ast.Tuple) and isinstance(elt, ast.Name) and isinstance(meta.elts[0], ast.Name) and elt.id == meta.elts[0].id
                   or isinstance(meta, ast.Name) and isinstance(elt, ast.Subscript) and ast.unparse(elt) == f"{meta.id}[0]")
        while isinstance(de, ast.Name) and de.id not in vistos and len(nombres.get(de.id, [])) == 1:
            vistos, de = (*vistos, de.id), nombres[de.id][0]
        if isinstance(de, ast.Call) and isinstance(de.func, ast.Attribute) and de.func.attr == "items":
            return _cadenas(de.func.value, nombres, vistos) if primero else None
        if primero and isinstance(de, (ast.Tuple, ast.List)) and all(isinstance(x, (ast.Tuple, ast.List)) and x.elts for x in de.elts):
            return _cadenas(ast.Tuple(elts=[x.elts[0] for x in de.elts]), nombres, vistos)
    return None


def _asignados(nodos: list[ast.AST]) -> dict[str, list[ast.AST]]:
    """Nombre → todo lo que se le asigna; lo que además se recorta (`.remove`, `-=`) queda como desconocido."""
    res: dict[str, list[ast.AST]] = {}
    for n in nodos:
        if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
            for t in n.targets if isinstance(n, ast.Assign) else [n.target]:
                if isinstance(t, ast.Name):
                    res.setdefault(t.id, []).append(n.value)
        elif isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name):
            res.setdefault(n.target.id, []).append(n)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("remove", "discard", "pop") and isinstance(n.func.value, ast.Name):
            res.setdefault(n.func.value.id, []).append(n)
    return res


def _restringe(g: ast.AST, modulo: dict[str, list[ast.AST]]) -> bool:
    """La función de casa compara lo que recibe con textos o colecciones escritos en el código: puede rechazar «cancelado»."""
    return any(isinstance(x, (ast.Tuple, ast.List, ast.Set, ast.Dict)) and (getattr(x, "elts", None) or getattr(x, "keys", None))
               or isinstance(x, ast.Constant) and isinstance(x.value, str) and x.value or isinstance(x, ast.Name) and x.id in modulo
               for n in ast.walk(g) if isinstance(n, ast.Compare) and any(isinstance(o, (ast.In, ast.NotIn, ast.Eq, ast.NotEq)) for o in n.ops)
               for x in (n.left, *n.comparators))


def _puede_valer(valor: str, f: ast.AST, nombres: set[str], escribe: ast.AST, modulo: dict[str, list[ast.AST]], homonimas: dict[str, list[ast.AST]]) -> bool:
    """El estado que llega puede ser `valor` cuando se guarda en `escribe`. Si algo lo trata aparte o no se sabe, False."""
    locales = {**modulo, **_asignados(list(ast.walk(f)))}

    def llega(e: ast.AST) -> bool:
        return bool(_nombres(e) & nombres) or bool(ESTADO_CLAVE.search(t := ast.unparse(e)) and re.search(r"\brequest\.|get_json", t))

    for n in ast.walk(f):
        if isinstance(n, ast.Match) and llega(n.subject):
            return False
        if isinstance(n, ast.Compare) and len(n.ops) == 1:
            op, izq, der = n.ops[0], n.left, n.comparators[0]
            si = next((x for x in ast.walk(f) if isinstance(x, (ast.If, ast.IfExp, ast.While)) and any(y is n for y in ast.walk(x.test))), None)
            cuerpo = si.body if isinstance(si, (ast.If, ast.While)) else [si.body] if si is not None else []
            dentro = any(y is escribe for b in cuerpo for y in ast.walk(b))
            if isinstance(op, (ast.Eq, ast.NotEq)) and (llega(izq) or llega(der)):
                otro = _cadenas(der if llega(izq) else izq, locales)
                if otro and (any(CANCELADO.search(x) for x in otro) or dentro):
                    return False
                if isinstance(op, ast.NotEq) and otro and valor not in otro and any(  # `if nuevo != SIGUIENTE.get(estado): abort(400)`
                        isinstance(x, (ast.Return, ast.Raise)) or isinstance(x, ast.Call) and _llamado(x) == "abort" for b in cuerpo for x in ast.walk(b)):
                    return False
            elif isinstance(op, (ast.In, ast.NotIn)) and isinstance(izq, (ast.Name, ast.Call, ast.Subscript)) and llega(izq):
                if (col := _cadenas(der, locales)) is None:
                    return False
                cierto = (valor in col) != isinstance(op, ast.NotIn)  # lo que da la condición con «cancelado»
                if dentro:
                    if not cierto:
                        return False
                elif any(isinstance(x, (ast.Return, ast.Raise)) or isinstance(x, ast.Call) and _llamado(x) == "abort" for b in cuerpo for x in ast.walk(b)):
                    if cierto:
                        return False
                elif (valor in col) != isinstance(op, ast.NotIn):
                    return False
        elif isinstance(n, ast.Call) and n is not escribe:
            args = [*n.args, *(k.value for k in n.keywords)]
            if not any(isinstance(a, (ast.Name, ast.Call, ast.Subscript)) and llega(a) for a in args):
                continue
            for a in args:  # `opcion(valor, "Estado", ESTADOS)`: la lista de los que valen
                if not llega(a) and not isinstance(a, ast.Constant) and (col := _cadenas(a, locales)) is not None and valor not in col:
                    return False
            if any(g is not f and _restringe(g, modulo) for g in homonimas.get(_llamado(n), [])):
                return False
    return True


def _cuelga_de(tabla: str, f: ast.AST, casa: _Casa) -> set[str]:
    """Las columnas `*_id` del registro que la anulación mira para saber qué deshacer."""
    claves = set()
    suyas = [f, *(h for h in casa.cierre(f) if h is not f and any(t == tabla and v for t, v, _ in casa.escritos(h)))]
    for n in (x for h in suyas for x in ast.walk(h)):
        if isinstance(n, ast.If) and casa.deshace(ast.Module(body=n.body, type_ignores=[])):
            usado = [n.test]
        elif isinstance(n, ast.Call) and DESHACE.fullmatch(_llamado(n)):
            usado = n.args
        else:
            continue
        claves |= {x.slice.value for u in usado for x in ast.walk(u) if isinstance(x, ast.Subscript) and isinstance(x.slice, ast.Constant)
                   and isinstance(x.slice.value, str) and x.slice.value.endswith("_id")}
    return claves


def _apunta(tabla: str, clave: str) -> str:
    """El SQL que guarda esa columna en la tabla."""
    k = re.escape(clave)
    return rf"\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+{tabla}\b\s*(?:\([^)]*\b{k}\b|VALUES)|\bUPDATE\s+{tabla}\s+SET\s+[^;]*?\b{k}\s*="


def _nace_con_el_registro(tabla: str, claves: set[str], arboles: dict[Path, ast.AST], casa: _Casa) -> bool:
    """False si la columna solo se guarda al cambiar de estado (la cuenta se abre al terminar, no al dar de alta): no se sabe si,
    cuando el estado llega a «cancelado», ya hay algo que deshacer."""
    patron = "|".join(_apunta(tabla, k) for k in claves)
    escriben = [f for a in arboles.values() for f in ast.walk(a) if claves and isinstance(f, Funcion)
                and any(isinstance(n, ast.Constant) and isinstance(n.value, str) and re.search(patron, n.value, re.IGNORECASE) for n in ast.walk(f))]
    return not escriben or any(not any(t == tabla for t, _, _ in casa.escritos(f))
                               or any(isinstance(n, ast.Constant) and isinstance(n.value, str) and re.search(rf"\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+{tabla}\b", n.value, re.IGNORECASE)
                                      for n in ast.walk(f)) for f in escriben)


def _se_planta_si_hay(f: ast.AST, claves: set[str]) -> bool:
    """`if orden["cuenta_id"]: abort(400)`: la ruta ya no cambia el estado cuando hay algo que deshacer."""
    def pide(e: ast.AST) -> bool:
        if isinstance(e, ast.BoolOp):
            return any(pide(v) for v in e.values)
        if isinstance(e, ast.UnaryOp) or isinstance(e, ast.Compare) and isinstance(e.ops[0], (ast.Is, ast.Eq)) and ast.unparse(e.comparators[0]) in ("None", "0"):
            return False
        return any(isinstance(x, ast.Constant) and x.value in claves or isinstance(x, ast.Attribute) and x.attr in claves for x in ast.walk(e))

    return any(isinstance(n, ast.If) and pide(n.test) and any(isinstance(x, (ast.Return, ast.Raise)) or isinstance(x, ast.Call) and _llamado(x) == "abort"
                                                              for b in n.body for x in ast.walk(b)) for n in ast.walk(f))


def _hay_que_deshacer(tabla: str, f: ast.AST, casa: _Casa, textos: str) -> bool:
    """False si lo que se deshace cuelga de una columna que nadie escribe (`if orden["cuenta_id"]:` y no se guarda nunca)."""
    return all(re.search(_apunta(tabla, k), textos, re.IGNORECASE) for k in _cuelga_de(tabla, f, casa))


def _cancelar_por_otro_camino(raiz: Path, arboles: dict[Path, ast.AST], sql: list[str], inf) -> None:
    """m4332: un camino pone «cancelado» y anula la cuenta; otro pone en la misma columna el estado que llega, «cancelado»
    incluido, y no deshace nada: lo cancelado sigue cobrado, con su seña y sus existencias."""
    homonimas = _homonimas(arboles)
    casa = _Casa(homonimas)
    if not (anulaciones := _anulaciones(arboles, casa)):
        return
    textos = "\n".join([*(n.value for a in arboles.values() for n in ast.walk(a) if isinstance(n, ast.Constant) and isinstance(n.value, str)), *sql])
    if re.search(r"CREATE\s+TRIGGER", textos, re.IGNORECASE):
        return
    rutas = {id(r.funcion) for r in rutas_de(arboles)}
    guardas = guardas_de(arboles)
    filas = _devuelven_filas(homonimas)
    marcas = _marcas(arboles, homonimas, filas)
    modulos = {p: _asignados(getattr(a, "body", [])) for p, a in arboles.items()}
    de_todos = {k: v for m in modulos.values() for k, v in m.items()}
    for p, a in arboles.items():
        for f in (x for x in ast.walk(a) if id(x) in rutas):
            if not re.search(r"\brequest\.|get_json", ast.unparse(f)) or casa.deshace(f):
                continue
            if not (sitio := _guarda_estado(f, homonimas, de_la_peticion(f, filas=filas, marcas=marcas))):
                continue
            nodo, g = sitio
            escrito = next(((t, n) for t, v, n in casa.escritos(g if g is not None else f) if v is None and (g is not None or n is nodo)), None)
            if escrito is None:
                continue
            tabla, escribe = escrito
            nuevos = {t.id for n in ast.walk(f) if isinstance(n, ast.Assign) and ESTADO_CLAVE.search(v := ast.unparse(n.value)) and re.search(r"\brequest\.|get_json", v)
                      for t in n.targets if isinstance(t, ast.Name)}
            modulo = {**de_todos, **modulos[p]}
            for (t, valor), quienes in sorted(anulaciones.items()):
                otras = [(q, h) for q, h in quienes if h is not f and _hay_que_deshacer(t, h, casa, textos)]
                if t != tabla or not otras or not _puede_valer(valor, f, nuevos, nodo, modulo, homonimas):
                    continue
                if g is not None:
                    suyos = {q for q, x in _pares(g, nodo) if _nombres(x) & nuevos}
                    donde = next((m for m, b in arboles.items() if any(x is g for x in ast.walk(b))), p)
                    if not suyos or not _puede_valer(valor, g, suyos, escribe, {**de_todos, **modulos[donde]}, homonimas):
                        continue
                # la que escribe ella misma el valor antes que la ruta que solo la llama
                q, otra = max(otras, key=lambda x: (any(v == valor for _, v, _ in casa.escritos(x[1])), id(x[1]) in rutas, -x[1].lineno))
                claves = _cuelga_de(t, otra, casa)
                if _se_planta_si_hay(f, claves):
                    continue
                if not _nace_con_el_registro(t, claves, arboles, casa):
                    inf.aviso_arriba(f"{relativa(p, raiz)}:{nodo.lineno} — {f.name}() deja poner «{valor}» cambiando solo la columna, y {otra.name}() ({relativa(q, raiz)}) "
                                     "además deshace el cobro o las existencias. Si aquí se puede cancelar algo que ya tiene cuenta, haz lo mismo que allí; si no, déjalo")
                    break
                abre, cierra = dejan_pasar(f, guardas, "POST"), dejan_pasar(otra, guardas, "POST") if id(otra) in rutas else None
                de_mas = sorted(abre - cierra) if abre is not None and cierra is not None else []
                quien = f"; además esta ruta la abre {', '.join(f'«{r}»' for r in de_mas)}, que no puede entrar en {otra.name}()" if de_mas else ""
                inf.errores.append(f"{relativa(p, raiz)}:{nodo.lineno} — {f.name}() deja poner «{valor}» tal como llega, cambiando solo la columna, pero {otra.name}() "
                                   f"({relativa(q, raiz)}), que es la que cancela de verdad, además anula la cuenta o devuelve el dinero o las existencias: por este camino "
                                   f"no se deshace nada{quien}. Si el estado nuevo es «{valor}», no lo guardes aquí: haz lo mismo que {otra.name}() (llama a la misma función) "
                                   "o recházalo con un mensaje claro y quítalo de las opciones; pruébalo cancelando con el cambio de estado y mirando la cuenta, la caja y las existencias")
                break


# m4333: lo que la app hace con las cuentas de la base sin contar con lo que la base ya hace por su cuenta.
def _fila_de(e: ast.AST | None, clave: str) -> str | None:
    """`x` en `x["clave"]`, también dentro de float(…) o abs(…)."""
    while isinstance(e, ast.Call) and _llamado(e) in ("float", "int", "abs", "round") and e.args:
        e = e.args[0]
    if isinstance(e, ast.Subscript) and isinstance(e.value, ast.Name) and isinstance(e.slice, ast.Constant) and e.slice.value == clave:
        return e.value.id
    return None


def _de_cargos(f: ast.AST) -> set[str]:
    """Las variables que salen de «cargos»: de su SELECT, de cuentas.cargos_de() o de recorrer cualquiera de los dos."""
    def pide(e: ast.AST) -> bool:
        return isinstance(e, ast.Call) and (ast.unparse(e.func) == "cuentas.cargos_de" or _llamado(e) in ("uno", "consultar", "fetchone", "fetchall")
                                            and any(isinstance(n, ast.Constant) and isinstance(n.value, str)
                                                    and re.match(r"(?is)\s*SELECT\b(?:(?!\bFROM\b).)*\bFROM\s+cargos\b", n.value) for n in ast.walk(e)))

    de = {t.id for n in ast.walk(f) if isinstance(n, ast.Assign) and pide(n.value) for t in n.targets if isinstance(t, ast.Name)}
    return de | {n.target.id for n in ast.walk(f) if isinstance(n, (ast.For, ast.comprehension)) and isinstance(n.target, ast.Name)
                 and (pide(n.iter) or isinstance(n.iter, ast.Name) and n.iter.id in de)}


def _nunca_juntos(f: ast.AST, a: ast.AST, b: ast.AST) -> bool:
    """Van en ramas distintas del mismo if, o uno está en una rama que sale antes de llegar al otro."""
    for n in ast.walk(f):
        if not isinstance(n, ast.If):
            continue
        si, no = ({id(x) for s in rama for x in ast.walk(s)} for rama in (n.body, n.orelse))
        for uno, otro in ((a, b), (b, a)):
            if id(uno) in si and id(otro) in no:
                return True
            if id(uno) in si and id(otro) not in si and otro.lineno > n.end_lineno and isinstance(n.body[-1], (ast.Return, ast.Raise, ast.Continue, ast.Break)):
                return True
    return False


def _devuelto_dos_veces(raiz: Path, arboles: dict[Path, ast.AST], inf) -> None:
    """«Quitar repuesto» sumaba las existencias con inventario.mover() y además llamaba a cuentas.quitar(), que ya las devuelve."""
    for p, a in arboles.items():
        for f in (x for x in ast.walk(a) if isinstance(x, Funcion)):
            llamadas = [n for n in ast.walk(f) if isinstance(n, ast.Call)]
            if not (quitan := [n for n in llamadas if ast.unparse(n.func) in ("cuentas.quitar", "cuentas.anular")]):
                continue
            cargos = _de_cargos(f)
            for n in llamadas:
                cantidad = next((k.value for k in n.keywords if k.arg == "cantidad"), n.args[2] if len(n.args) > 2 else None)
                if ast.unparse(n.func) != "inventario.mover" or _fila_de(cantidad, "cantidad") not in cargos:
                    continue
                if juntos := [q for q in quitan if not _nunca_juntos(f, n, q)]:
                    cual = ast.unparse(juntos[0].func)
                    inf.errores.append(f"{relativa(p, raiz)}:{n.lineno} — Las existencias se devuelven dos veces: {f.name}() llama a {cual}() "
                                       f"(línea {juntos[0].lineno}), que ya devuelve al almacén lo que había descontado el cargo, y además lo suma con "
                                       "inventario.mover(): cada vez que se usa aparecen productos que no existen. Borra esa llamada a inventario.mover() "
                                       f"y deja solo {cual}(); pruébalo: cargar, quitar, y las existencias quedan como al principio")
                    break


def _anular_a_medias(raiz: Path, arboles: dict[Path, ast.AST], inf) -> None:
    """Cancelar anulaba la cuenta solo si había algo pagado, y devolvía en efectivo lo que se cobró con tarjeta."""
    # La base de antes devolvía en efectivo si no se decía el medio; la de ahora, por donde se pagó.
    sin_medio = any(d.value == "efectivo" for p, a in arboles.items() if p.relative_to(raiz).parts == ("nucleo", "cuentas.py")
                    for f in a.body if isinstance(f, ast.FunctionDef) and f.name == "anular"
                    for d in (*f.args.defaults, *f.args.kw_defaults) if isinstance(d, ast.Constant))
    for p, a in arboles.items():
        for f in (x for x in ast.walk(a) if isinstance(x, Funcion)):
            if not (anulan := [n for n in ast.walk(f) if isinstance(n, ast.Call) and ast.unparse(n.func) == "cuentas.anular"]):
                continue
            suyo = ast.unparse(f)
            bajo = [s for s in ast.walk(f) if isinstance(s, ast.If) and not s.orelse and re.search(r"\b(?:pagado|saldo)\b", ast.unparse(s.test))]
            dentro = {id(x) for s in bajo for c in s.body for x in ast.walk(c)}
            if (all(id(n) in dentro for n in anulan) and CANCELADO.search(suyo)
                    and not re.search(r"cuentas\.quitar\(|anulada_en\s*=|DELETE\s+FROM\s+(?:cuentas|cargos)\b", suyo, re.IGNORECASE)):
                suyo_if = [s for s in bajo if any(x is anulan[0] for c in s.body for x in ast.walk(c))][-1]  # el más hondo
                inf.aviso_arriba(f"{relativa(p, raiz)}:{anulan[0].lineno} — {f.name}() anula la cuenta solo cuando «{ast.unparse(suyo_if.test)}»: "
                                 "en los demás casos el trabajo queda cancelado y su cuenta sigue viva, por cobrar. Si al cancelar la cuenta ya no vale, "
                                 "llama a cuentas.anular() sin mirar lo pagado (con devolver=True solo devuelve lo que se haya cobrado)")
            for n in anulan:
                devolver = next((k.value for k in n.keywords if k.arg == "devolver"), n.args[2] if len(n.args) > 2 else None)
                medio = next((k.value for k in n.keywords if k.arg == "medio"), n.args[3] if len(n.args) > 3 else None)
                if (isinstance(devolver, ast.Constant) and not devolver.value or any(k.arg is None for k in n.keywords)
                        or any(isinstance(x, ast.Starred) for x in n.args)):
                    continue
                fijo = isinstance(medio, ast.Constant) and medio.value == "efectivo"
                if fijo or medio is None and sin_medio:
                    remedio = ('Pide la forma de pago en ese formulario (un select name="medio", como en la pantalla de la cuenta) '
                               "y pásala como medio=" if sin_medio else
                               "Quita ese medio=: sin él, cuentas.anular devuelve cada monto por donde se pagó")
                    inf.aviso_arriba(f"{relativa(p, raiz)}:{n.lineno} — cuentas.anular() anota la devolución siempre en efectivo, aunque se haya cobrado "
                                     f"con tarjeta o transferencia: la caja queda descuadrada. {remedio}")


def pedidos_mal(raiz: Path, arboles: dict[Path, ast.AST], sql: list[str], inf) -> None:
    funciones = {f.name: f for a in arboles.values() for f in ast.walk(a) if isinstance(f, Funcion)}
    esquema = "\n".join([*(n.value for a in arboles.values() for n in ast.walk(a) if isinstance(n, ast.Constant) and isinstance(n.value, str) and "CREATE" in n.value.upper()),
                         *(ast.unparse(n) for a in arboles.values() for n in ast.walk(a) if isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) == "CheckConstraint"), *sql])
    _cantidad_sin_mirar(raiz, arboles, funciones, esquema, inf)
    _baja_sin_mirar(raiz, arboles, funciones, esquema, inf)
    _fecha_sin_mirar(raiz, arboles, funciones, inf)
    _cancelar_sin_devolver(raiz, arboles, funciones, esquema, inf)
    _entregar_dos_veces(raiz, arboles, funciones, inf)
    _estados_abiertos(raiz, arboles, funciones, esquema, inf)
    _cancelar_por_otro_camino(raiz, arboles, sql, inf)
    _pedido_y_telefono(raiz, arboles, funciones, inf)
    _devuelto_dos_veces(raiz, arboles, inf)
    _anular_a_medias(raiz, arboles, inf)
