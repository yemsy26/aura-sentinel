"""Lo que el servidor acepta aunque la pantalla no lo deje (m4313): cantidades de -5 en el JSON de una venta, y el cajero de un
local vendiendo el producto de otro.

La pantalla solo enseña lo suyo y pone `min="1"`, así que a mano todo parecía correcto; la ruta se lo tragaba.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .ganancias import CREATE
from .pedido_web import CIFRAS, CORTOS, VALIDA_APARTE, datos_del_pedido, entre_parentesis, textos_de
from .proyecto import relativa

JSON = re.compile(r"request\.(?:get_json\(|json\b)")
GUARDA = re.compile(r"\b(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|UPDATE\s+\w+\s+SET)\b|\.commit\(|json\.dump", re.IGNORECASE)
PUEDE_SER_NEGATIVO = re.compile(r"ajust|movim|delta|diferenc|balance|saldo", re.IGNORECASE)
LOCAL = r"(?:panaderia|sucursal|local|tienda|sede|branch|store|almacen|taller|clinica|negocio|empresa|restaurante|tenant|farmacia)_id"
PERSONAS = re.compile(r"usuario|user|emplead|personal|vendedor", re.IGNORECASE)
VE_TODO = re.compile(r"due[nñ][oa]|admin|owner|propietari|gerente_general|super", re.IGNORECASE)
INSERTA = re.compile(r"\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+[\"'`\[]?(\w+)[\"'`\]]?\s*\(([^)]*)\)\s*VALUES\s*\(", re.IGNORECASE)
POR_ID = re.compile(r"\b(?:SELECT\b.*?\bFROM|UPDATE|DELETE\s+FROM)\s+(\w+)\b(?:\s+(?:AS\s+)?(?!WHERE|SET)\w+)?(?:\s+SET\b.*?)?\s+WHERE\s+(?:\w+\.)?id\s*=\s*(?:\?|%s|:\w+|\{)(.*)",
                    re.IGNORECASE | re.DOTALL)


def funciones_de(arboles: dict[Path, ast.AST]) -> list[tuple[Path, ast.FunctionDef]]:
    return [(p, f) for p, a in arboles.items() for f in ast.walk(a) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]


def nombre_llamado(n: ast.Call) -> str:
    return n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")


def _numero(n: ast.AST) -> bool:
    return isinstance(n, ast.Constant) and type(n.value) in (int, float) or isinstance(n, ast.UnaryOp) and _numero(n.operand)


def comparaciones_de(f: ast.AST) -> list[str]:
    """Lo que la función compara por orden con un número (`x <= 0`), o acota con max(0, x)."""
    res = []
    for n in ast.walk(f):
        if isinstance(n, ast.Compare) and any(isinstance(o, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for o in n.ops) and any(map(_numero, [n.left, *n.comparators])) \
                or isinstance(n, ast.Call) and nombre_llamado(n) == "max" and any(map(_numero, n.args)):
            res.append(ast.unparse(n).lower())
    return res


def argumentos_de(llamada: ast.Call, f: ast.FunctionDef) -> list[tuple[str, ast.AST]]:
    """[(parámetro de f, lo que se le pasa)]."""
    nombres = [a.arg for a in [*f.args.posonlyargs, *f.args.args]]
    if nombres[:1] in (["self"], ["cls"]):
        nombres = nombres[1:]
    return list(zip(nombres, llamada.args)) + [(k.arg, k.value) for k in llamada.keywords if k.arg]


def validadoras_de(funciones: list[tuple[Path, ast.FunctionDef]]) -> set[str]:
    """Las que comparan algo con un número, o le pasan un parámetro suyo a otra que lo hace."""
    res = {f.name for _, f in funciones if comparaciones_de(f)}
    for _ in range(2):
        for _, f in funciones:
            suyos = {a.arg for a in [*f.args.posonlyargs, *f.args.args, *f.args.kwonlyargs]}
            if f.name not in res and any(isinstance(n, ast.Call) and nombre_llamado(n) in res and suyos & {
                    x.id for a in [*n.args, *(k.value for k in n.keywords)] for x in ast.walk(a) if isinstance(x, ast.Name)} for n in ast.walk(f)):
                res.add(f.name)
    return res


def _json_sin_validar(raiz: Path, arboles: dict[Path, ast.AST], inf) -> None:
    funciones = funciones_de(arboles)
    validadoras = validadoras_de(funciones)
    veces = [f.name for _, f in funciones]
    propias = {f.name: (p, f) for p, f in funciones if veces.count(f.name) == 1}
    casos: dict[str, list[str]] = {}

    def del_json(n: ast.AST, pedido: dict[str, str]) -> str:
        """La expresión del JSON de la que sale `n`, o «»."""
        texto = ast.unparse(n)
        return texto if JSON.search(texto) else next((f"{texto} {pedido[x.id]}" for x in ast.walk(n)
                                                      if isinstance(x, ast.Name) and JSON.search(pedido.get(x.id, ""))), "")

    def revisar(p: Path, f: ast.FunctionDef, parametros: dict[str, str], ya_mirado: list[str], nivel: int) -> None:
        texto = ast.unparse(f)
        if not (parametros or JSON.search(texto)) or PUEDE_SER_NEGATIVO.search(f.name + " ".join(map(ast.unparse, f.decorator_list))):
            return
        pedido = datos_del_pedido(f, parametros)
        llamadas = [n for n in ast.walk(f) if isinstance(n, ast.Call)]
        # la ruta recibe el JSON y otra función, a veces en otro archivo, lo guarda (panadería de m4314: api_venta() → registrar_venta())
        siguen = [(propias[nombre_llamado(n)], llegan) for n in llamadas if nombre_llamado(n) in propias and propias[nombre_llamado(n)][1] is not f
                  and GUARDA.search(ast.unparse(propias[nombre_llamado(n)][1]))
                  and (llegan := {a: o for a, v in argumentos_de(n, propias[nombre_llamado(n)][1]) if (o := del_json(v, pedido))})]
        if not (GUARDA.search(texto) or siguen):
            return
        de_donde = {}  # variable → de qué sale: `n = item["cantidad"]` y luego `if n <= 0`
        for n in ast.walk(f):
            if isinstance(n, (ast.Assign, ast.AugAssign)):
                for t in n.targets if isinstance(n, ast.Assign) else [n.target]:
                    for x in ast.walk(t):
                        if isinstance(x, ast.Name):
                            de_donde[x.id.lower()] = de_donde.get(x.id.lower(), "") + " " + ast.unparse(n.value).lower()
        mira = ya_mirado + comparaciones_de(f)
        seguidas = {g.name for (_, g), _ in siguen}
        for n in llamadas:
            if nombre_llamado(n) in validadoras - {f.name}:
                mira.append(ast.unparse(n).lower())
                if nombre_llamado(n) not in seguidas and any(
                        isinstance(a, ast.Name) and JSON.search(pedido.get(a.id, "")) and not any(c in a.id.lower() for c in CIFRAS)
                        or JSON.search(ast.unparse(a)) for a in [*n.args, *(k.value for k in n.keywords)]):
                    return  # validar(data): no sé qué mira
        for _ in range(2):
            mira += [de_donde[v] for t in list(mira) for v in set(re.findall(r"\w+", t)) & set(de_donde) if de_donde[v] not in mira]
        for n in ast.walk(f):
            if isinstance(n, ast.Call) and nombre_llamado(n) == "get" and isinstance(n.func, ast.Attribute) and n.args:
                origen, clave = n.func.value, n.args[0]
            elif isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Load):
                origen, clave = n.value, n.slice
            else:
                continue
            if not (isinstance(clave, ast.Constant) and isinstance(clave.value, str)):
                continue
            sale = ast.unparse(origen)
            if not (JSON.search(sale) or isinstance(origen, ast.Name) and JSON.search(pedido.get(origen.id, ""))):
                continue
            nombre = clave.value.lower()
            cifra = next((c for c in CIFRAS if c in nombre), "")
            if not cifra or PUEDE_SER_NEGATIVO.search(nombre) or any(re.search(f"{cifra}|{CORTOS.get(cifra, cifra)}", t) for t in mira):
                continue
            lista = casos.setdefault(f"{relativa(p, raiz)}:{f.lineno} {f.name}()", [])
            if clave.value not in lista:
                lista.append(clave.value)
        if nivel < 2:
            for (q, g), llegan in siguen:
                revisar(q, g, llegan, mira, nivel + 1)

    for p, f in funciones:
        if JSON.search(ast.unparse(f)):
            revisar(p, f, {}, [], 0)
    if casos:
        inf.errores.append("El servidor guarda lo que llegue en el JSON sin comprobarlo: "
                           + "; ".join(f"{donde} no mira " + ", ".join(f"«{c}»" for c in campos) for donde, campos in list(casos.items())[:6])
                           + (f" (y {len(casos) - 6} más)" if len(casos) > 6 else "")
                           + ". El min= de la pantalla no protege: con -5 el stock sube y el total sale negativo, y con «abc» se guarda texto o da un "
                           "error 500. En cada una, ANTES de guardar: convierte con int()/float() dentro de try, y si falla o es negativo (o 0 si tiene "
                           "que haber algo) responde 400 con un mensaje claro. Compruébalo enviando -5, 0 y «abc» a la ruta")


def _campo_del_json(n: ast.AST, asignado: dict[str, list[ast.AST]], pedido: dict[str, str]) -> str:
    """La clave del JSON que es `n` tal cual llegó, o «»."""
    if isinstance(n, ast.Name) and len(asignado.get(n.id, [])) == 1:
        n = asignado[n.id][0]
    dueno, clave = (n.func.value, n.args[0]) if isinstance(n, ast.Call) and nombre_llamado(n) == "get" and isinstance(n.func, ast.Attribute) and n.args \
        else (n.value, n.slice) if isinstance(n, ast.Subscript) else (None, None)
    if dueno is None or not (isinstance(clave, ast.Constant) and isinstance(clave.value, str)):
        return ""
    return clave.value if JSON.search(ast.unparse(dueno)) or isinstance(dueno, ast.Name) and JSON.search(pedido.get(dueno.id, "")) else ""


def _compara_sin_convertir(raiz: Path, arboles: dict[Path, ast.AST], inf) -> None:
    """`cantidad = data.get("cantidad")` y luego `if cantidad <= 0`: con el campo vacío llega None o "" y la ruta da un error 500."""
    por_linea: dict[str, str] = {}  # una función dentro de create_app() se ve dos veces: queda la de dentro
    for p, f in funciones_de(arboles):
        texto = ast.unparse(f)
        if not JSON.search(texto):
            continue
        pedido = datos_del_pedido(f)
        a_salvo = {id(x) for t in ast.walk(f) if isinstance(t, ast.Try)
                   and any(h.type is None or re.search(r"\b(?:TypeError|Exception)\b", ast.unparse(h.type)) for h in t.handlers)
                   for hijo in t.body for x in ast.walk(hijo)}
        asignado: dict[str, list[ast.AST]] = {}
        for n in ast.walk(f):
            if isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.For)):
                for t in n.targets if isinstance(n, ast.Assign) else [n.target]:
                    for x in ast.walk(t):
                        if isinstance(x, ast.Name):
                            asignado.setdefault(x.id, []).append(getattr(n, "value", n))

        for n in ast.walk(f):
            if not isinstance(n, ast.Compare) or id(n) in a_salvo or not any(isinstance(o, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for o in n.ops):
                continue
            lados = [n.left, *n.comparators]
            clave = next((c for x in lados if any(map(_numero, lados)) and (c := _campo_del_json(x, asignado, pedido))), "")
            if clave and not re.search(rf"\bisinstance\([^)]*{re.escape(clave)}|\b(?:int|float|Decimal)\([^)]*{re.escape(clave)}|{re.escape(clave)}[^\n]*\.is(?:digit|numeric|decimal)\(", texto):
                por_linea[f"{relativa(p, raiz)}:{n.lineno}"] = f"{f.name}() `{ast.unparse(n)}`"
    casos = [f"{donde} {que}" for donde, que in por_linea.items()]
    if casos:
        inf.errores.append("El servidor compara con un número lo que llega en el JSON sin convertirlo antes: " + "; ".join(casos[:6])
                           + (f" (y {len(casos) - 6} más)" if len(casos) > 6 else "")
                           + ". Con el campo vacío o con «abc» da un error 500 (TypeError) y la pantalla no explica nada. Convierte primero con "
                           "int()/float() dentro de try/except (TypeError, ValueError) y responde 400 con un mensaje claro")


def _es_id_nuevo(v: ast.AST) -> bool:
    """`cur.lastrowid`, o lo que devuelve la ayuda a la que se le pasa un INSERT."""
    return isinstance(v, ast.Attribute) and v.attr == "lastrowid" or isinstance(v, ast.Call) and bool(v.args) \
        and any(t.lstrip().upper().startswith("INSERT") for t in textos_de(v.args[0]))


def _de_lo_recien_insertado(f: ast.AST) -> set[int]:
    """Las consultas de `f` cuyo «id = ?» recibe el número de la fila que ella misma acaba de insertar: nadie puede cambiarlo desde fuera."""
    nuevos = {t: None for n in ast.walk(f) if isinstance(n, ast.Assign) and _es_id_nuevo(n.value) for t in n.targets if isinstance(t, ast.Name)}
    de_otra_cosa = {n.id for n in ast.walk(f) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n not in nuevos}
    propios = {n.id for n in nuevos} - de_otra_cosa - {a.arg for a in ast.walk(f.args) if isinstance(a, ast.arg)}
    res = set()
    for c in ast.walk(f):
        if isinstance(c, ast.Call) and len(c.args) > 1 and isinstance(c.args[1], (ast.Tuple, ast.List)):
            m = POR_ID.match(" ".join(textos_de(c.args[0])).strip())
            if m and (antes := m.string[:m.start(2)]).endswith(("?", "%s")):
                k = antes.count("?") + antes.count("%s") - 1
                if k < len(c.args[1].elts) and (_es_id_nuevo(v := c.args[1].elts[k]) or isinstance(v, ast.Name) and v.id in propios):
                    res.add(id(c.args[0]))
    return res


def _de_otro_local(raiz: Path, arboles: dict[Path, ast.AST], sueltos: list[str], inf) -> None:
    """Quien trabaja en un local cambia o vende lo de otro poniendo su número: la fila se busca por id y nadie mira de qué local es."""
    columnas = {}
    for t in [t for a in arboles.values() for t in textos_de(a) if "CREATE" in t.upper()] + sueltos:
        for m in CREATE.finditer(t):
            if c := re.search(rf"^\s*({LOCAL})\b", entre_parentesis(t, m.end()), re.IGNORECASE | re.MULTILINE) or re.search(rf",\s*({LOCAL})\b", entre_parentesis(t, m.end()), re.IGNORECASE):
                columnas[m.group(1).lower()] = c.group(1).lower()
    if not any(PERSONAS.search(t) for t in columnas):  # si la gente no es de un local, todos ven todo
        return
    funciones = funciones_de(arboles)
    compara = {f.name for _, f in funciones for n in ast.walk(f) if isinstance(n, ast.Compare) and re.search(LOCAL, ast.unparse(n), re.IGNORECASE)}
    ayudantes: dict[str, set[str]] = {}  # `_abierta()` → `_orden()` → `de_mi_sucursal()`: la que compara puede estar varias llamadas abajo
    for _, f in funciones:
        if not f.decorator_list and f.name not in ("get", "pop", "setdefault", "add", "update", "append", "execute", "save"):  # no son solo de casa
            ayudantes.setdefault(f.name, set()).update(nombre_llamado(n) for n in ast.walk(f) if isinstance(n, ast.Call))
    while mas := {nombre for nombre, llama in ayudantes.items() if nombre not in compara and llama & compara}:
        compara |= mas
    sabe ={f.name for _, f in funciones if re.search(rf"\breturn\b[^\n]*{LOCAL}", ast.unparse(f), re.IGNORECASE)}
    casos = {}
    for p, f in funciones:
        puertas = " ".join(map(ast.unparse, f.decorator_list))
        if not re.search(r"POST|PUT|PATCH|DELETE|\.(?:post|put|patch|delete)\(", puertas):
            continue
        roles = [r for d in f.decorator_list if "route" not in ast.unparse(d) for r in (x.value for x in ast.walk(d) if isinstance(x, ast.Constant) and isinstance(x.value, str))]
        if (roles and all(VE_TODO.search(r) for r in roles)) or re.search(r"(?:solo|requiere|require|es|is)_?\w*(?:due[nñ]o|admin|owner)", puertas, re.IGNORECASE):
            continue
        llama = {nombre_llamado(n) for n in ast.walk(f) if isinstance(n, ast.Call)}
        if f.name in compara or llama & compara:
            continue
        cuerpo = "\n".join(ast.unparse(x) for x in f.body)
        if not (llama & sabe or re.search(rf"(?:current_user|session|g\.user|usuario|user)\b[^\n]{{0,30}}{LOCAL}", cuerpo, re.IGNORECASE)) or not GUARDA.search(cuerpo + "DELETE"):
            continue
        textos = textos_de(f)
        if not any(re.search(r"\b(?:INSERT|UPDATE|DELETE)\b", t) for t in textos):
            continue
        fuera = _de_lo_recien_insertado(f) | {id(x) for n in ast.walk(f) if isinstance(n, ast.JoinedStr) for x in ast.walk(n) if x is not n}
        for n in ast.walk(f):
            if id(n) in fuera or not isinstance(n, (ast.Constant, ast.JoinedStr)) or not (dicho := textos_de(n)):
                continue
            m = POR_ID.match(dicho[0].strip())
            if m and columnas.get(m.group(1).lower()) and not PERSONAS.search(m.group(1)) and not re.search(LOCAL, dicho[0], re.IGNORECASE):
                casos.setdefault((p, f.lineno), (f"{relativa(p, raiz)}:{n.lineno} {f.name}()", m.group(1), columnas[m.group(1).lower()]))
    if casos:
        _, tabla, columna = next(iter(casos.values()))
        inf.errores.append("Se puede tocar lo de otro local: " + "; ".join(f"{d} busca en «{t}» solo por id" for d, t, _ in list(casos.values())[:6])
                           + (f" (y {len(casos) - 6} más)" if len(casos) > 6 else "")
                           + f". La pantalla solo enseña lo suyo, pero enviando otro número el cajero de un local vende o cambia lo de otro. Añade "
                           f"`AND {columna} = ?` con el local de quien ha entrado (o compara `{tabla}['{columna}']` y responde 403) y compruébalo con "
                           "un usuario de otro local")


def _partes(texto: str) -> list[str]:
    """Lo separado por comas, sin partir lo que va entre paréntesis."""
    partes, hondo = [""], 0
    for c in texto:
        hondo += (c == "(") - (c == ")")
        if c == "," and not hondo:
            partes.append("")
        else:
            partes[-1] += c
    return [x.strip() for x in partes]


def _guarda_el_local(f: ast.AST, vale) -> list[tuple[str, str]]:
    """[(tabla, columna)] de los INSERT de `f` que ponen en la columna del local un dato que cumple `vale`."""
    res = []
    for n in ast.walk(f):
        if not (isinstance(n, ast.Call) and len(n.args) > 1 and isinstance(n.args[1], (ast.Tuple, ast.List))):
            continue
        m = INSERTA.search(" ".join(textos_de(n.args[0])))
        if not m:
            continue
        columnas, valores = _partes(m.group(2)), _partes(entre_parentesis(m.string, m.end()))
        for k, (columna, valor) in enumerate(zip(columnas, valores)):
            antes = sum(v.count("?") + v.count("%s") for v in valores[:k])
            if re.fullmatch(LOCAL, columna, re.IGNORECASE) and valor in ("?", "%s") and antes < len(n.args[1].elts) and vale(n.args[1].elts[antes]):
                res.append((m.group(1).lower(), columna.lower()))
    return res


def _mirado(f: ast.AST, vale) -> bool:
    """La función pregunta por ese dato en alguna condición: `if not local_id`, `local_id or elegido`."""
    return any(vale(x) for n in ast.walk(f) for t in ([n.test] if isinstance(n, (ast.If, ast.IfExp, ast.While, ast.Assert)) else
                                                     [n] if isinstance(n, (ast.BoolOp, ast.Compare)) else []) for x in ast.walk(t))


def _cuenta_sin_local(raiz: Path, arboles: dict[Path, ast.AST], sueltos: list[str], inf) -> None:
    """El dueño no es de ningún local, y la venta, la producción o el cierre exigen uno: a él le sale «NOT NULL constraint failed» (m4314)."""
    puede_faltar, exigen = set(), set()
    for t in [t for a in arboles.values() for t in textos_de(a) if "CREATE" in t.upper()] + sueltos:
        for m in CREATE.finditer(t):
            for c in _partes(re.sub(r"--[^\n]*", "", entre_parentesis(t, m.end()))):
                if col := re.match(rf"[\"'`\[]?({LOCAL})\b", c, re.IGNORECASE):
                    obliga = re.search(r"\bNOT\s+NULL\b", c, re.IGNORECASE) and not re.search(r"\bDEFAULT\b", c, re.IGNORECASE)
                    (exigen if obliga else puede_faltar).add((m.group(1).lower(), col.group(1).lower()))
    sin_local = any(isinstance(n, (ast.Tuple, ast.List)) and any(isinstance(x, ast.Constant) and x.value is None for x in n.elts)
                    and any(isinstance(x, ast.Constant) and isinstance(x.value, str) and re.fullmatch(rf"(?:{VE_TODO.pattern})\w*", x.value, re.IGNORECASE)
                            for x in n.elts) for a in arboles.values() for n in ast.walk(a)) \
        or any(re.search(rf"\bINSERT\b[^;]*\busuarios?\b[^;]*{LOCAL}[^;]*(?:{VE_TODO.pattern})[^;]*\bNULL\b", t, re.IGNORECASE)
               for t in [*sueltos, *(t for a in arboles.values() for t in textos_de(a))])
    if not exigen or not sin_local or not any(PERSONAS.search(t) for t, _ in puede_faltar) or any(PERSONAS.search(t) for t, _ in exigen):
        return
    funciones = funciones_de(arboles)
    veces = [f.name for _, f in funciones]
    propias = {f.name: f for _, f in funciones if veces.count(f.name) == 1}
    de_sesion = re.compile(rf"(?:flask\.)?(?:session|current_user|g(?:\.\w+)?)(?:\.get\(['\"]{LOCAL}['\"](?:, None)?\)|\[['\"]{LOCAL}['\"]\]|\.{LOCAL})", re.IGNORECASE)
    dan = set()  # get_local_id(): solo devuelve el de la sesión
    for nombre, f in propias.items():
        cuerpo = [x for x in f.body if not (isinstance(x, ast.Expr) and isinstance(x.value, ast.Constant))]
        if len(cuerpo) == 1 and isinstance(cuerpo[0], ast.Return) and cuerpo[0].value and de_sesion.fullmatch(ast.unparse(cuerpo[0].value)):
            dan.add(nombre)

    def sale(n: ast.AST) -> bool:
        return isinstance(n, ast.Call) and nombre_llamado(n) in dan or bool(de_sesion.fullmatch(ast.unparse(n)))

    preguntan = {f.name for _, f in funciones if _mirado(f, sale)}
    if any(re.search(r"before_request", " ".join(map(ast.unparse, f.decorator_list))) and f.name in preguntan for _, f in funciones):
        return
    casos: dict[str, str] = {}
    for p, f in funciones:
        puertas = " ".join(map(ast.unparse, f.decorator_list))
        if not re.search(r"POST|PUT|PATCH|\.(?:post|put|patch)\(", puertas) or any(re.search(rf"\b{x}\b", puertas) for x in preguntan):
            continue
        roles = [r for d in f.decorator_list if "route" not in ast.unparse(d) for r in (x.value for x in ast.walk(d) if isinstance(x, ast.Constant) and isinstance(x.value, str))]
        if roles and not any(VE_TODO.search(r) for r in roles):
            continue
        asignado: dict[str, list[ast.AST]] = {}
        for n in ast.walk(f):
            for t in n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, (ast.AugAssign, ast.AnnAssign, ast.For, ast.NamedExpr)) else []:
                for x in ast.walk(t):
                    if isinstance(x, ast.Name):
                        asignado.setdefault(x.id, []).append(getattr(n, "value", n))
        variables = {v for v, de in asignado.items() if len(de) == 1 and de[0] is not None and sale(de[0])}

        def es(n: ast.AST, variables: set[str] = variables) -> bool:
            return sale(n) or isinstance(n, ast.Name) and n.id in variables

        llamadas = [n for n in ast.walk(f) if isinstance(n, ast.Call)]
        if _mirado(f, es) or any(nombre_llamado(n) in preguntan for n in llamadas):
            continue
        guarda = _guarda_el_local(f, es)
        for n in llamadas:
            g = propias.get(nombre_llamado(n))
            for a in {a for a, v in argumentos_de(n, g) if es(v)} if g is not None and g is not f else ():
                def el_parametro(x: ast.AST, a: str = a) -> bool:
                    return isinstance(x, ast.Name) and x.id == a
                if not _mirado(g, el_parametro):
                    guarda += _guarda_el_local(g, el_parametro)
        if falla := next((c for c in guarda if c in exigen), None):
            casos[f"{relativa(p, raiz)}:{f.lineno} {f.name}()"] = ".".join(falla)
    if casos:
        inf.errores.append("Quien no es de ningún local (el dueño o el administrador) no puede hacer esto, porque se guarda con el local vacío y la base lo "
                           "exige: " + "; ".join(f"{d} → {c}" for d, c in list(casos.items())[:6]) + (f" (y {len(casos) - 6} más)" if len(casos) > 6 else "")
                           + ". Le sale «NOT NULL constraint failed». Si la cuenta no tiene local, enseña en esa pantalla una lista para elegirlo, envíalo con "
                           "lo demás y, si falta, responde 400 diciendo «elige el local». Compruébalo entrando como administrador")


def servidor_directo(raiz: Path, arboles: dict[Path, ast.AST], sql: list[str], inf) -> None:
    if not any(VALIDA_APARTE.search(t) for a in arboles.values() for t in (*textos_de(a), ast.unparse(a))) and not any(map(VALIDA_APARTE.search, sql)):
        _json_sin_validar(raiz, arboles, inf)
    _compara_sin_convertir(raiz, arboles, inf)
    _de_otro_local(raiz, arboles, sql, inf)
    _cuenta_sin_local(raiz, arboles, sql, inf)
