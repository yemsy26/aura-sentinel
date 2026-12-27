"""Lo que el programa sabe hacer y nadie puede pedirle: rutas que guardan, cambian o borran y que ninguna pantalla usa (m4313).

El caso: una panadería hecha de cero con sus rutas para dar de alta recetas y clientes y para aprobar el cierre de caja,
ninguna con botón. Las páginas abrían, las pruebas pasaban (llaman a la ruta) y el resumen decía «aprobación por encargado».
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

from .datos_sin_alta import tablas_y_altas
from .ganancias import GANANCIA, ROTULOS, SALE_EN_PANTALLA
from .proyecto import archivos, relativa

METODOS = {"post", "put", "patch", "delete"}
CORRIGE = re.compile(r"(?:^|[/_-])(?:editar|edit|modificar|actualizar)(?:$|[/_-])", re.IGNORECASE)
ESCRIBE = re.compile(r"\bINSERT\s+(?:OR\s+\w+\s+)?INTO\b|\bUPDATE\s+\S+\s+SET\b|\bDELETE\s+FROM\b|\.(?:commit|add|save|delete)\(", re.IGNORECASE)
# Las llama otro programa, o se entra en ellas de otra manera: que no tengan botón no es un descuido.
DE_OTROS = re.compile(r"webhook|callback|hook|cron|login|logout|salir|entrar|health|ping|token|sync|sincroniz|telemetr|metric|stripe|paypal"
                      r"|seed|semilla|reset|setup|instalar|debug|backup|respaldo|import|log(?:s|$)|csp|evento|event", re.IGNORECASE)
CON_LLAVE = re.compile(r"request\.headers|api_?key|\bjwt|token_req|require_token|HTTPBearer|APIKeyHeader|x-api", re.IGNORECASE)
# url_for(variable), action="{{ destino }}", `/${tabla}/${id}/editar` o fetch("/api/" + recurso): no se sabe a qué rutas llegan
OPACO = re.compile(r"""\burl_for\(\s*[^"'\s]|\burl_for\(\s*["'][\w.]*["']\s*[~+%]|\baction\s*=\s*["']?\{\{(?!\s*url_for)|/?\$\{[^}]+\}/\$\{[^}]+\}"""
                   r"""|[(=,:?]\s*["'`](?:\$\{[^}]+\})?/(?:api/)?(?:v\d+/)?(?:["']\s*\+|\$\{|\{\{)|\bf["']/(?:api/)?\{""")
# La parte «/api» la pone otro: axios con baseURL, fetch(`${API}/clientes`), fetch(BASE + ruta) o fetch("/api" + ruta)
BASE_APARTE = re.compile(r"""baseURL|fetch\(\s*(?:`\$\{|\w+\s*\+)|["'`](?:\$\{[^}]*\})?/api(?:/v\d+)?(?:["']\s*\+|\$\{)""")
INFORME = re.compile(r"report|inform|estad[ií]stic|stats|rentab|balance|" + GANANCIA.pattern, re.IGNORECASE)
DA_PAGINA = re.compile(r"\b(?:render_template\w*|TemplateResponse|HTMLResponse|redirect|RedirectResponse|send_file|FileResponse|Response|make_response)\(|<html", re.IGNORECASE)
AL_VUELO = re.compile(r"""\bname\s*=\s*["']?(?:\{\{|\$\{)""")  # <input name="{{ columna }}">: no se sabe qué manda
CONSTANTE_JS = re.compile(r"""\b(?:const|let|var)\s+(\w+)\s*=\s*(["'`])(/[^"'`$]*)\2""")
ESTADO = re.compile(r"\bUPDATE\s+(\w+)\s+SET\b[^;]*?\b(estado|status|aprobad\w*)\s*=", re.IGNORECASE)


@dataclass
class Ruta:
    donde: Path
    funcion: ast.AST
    regla: str  # con el prefijo de su blueprint, si se sabe
    de_la_app: bool  # la regla es la dirección entera: no le falta un prefijo
    nombre: str  # con qué nombre la pide url_for
    usada: bool = False


def _texto(n: ast.AST | None) -> str:
    return n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else ""


def _grupos(arbol: ast.AST) -> dict[str, tuple[str, str]]:
    """{variable: (nombre, prefijo)} de los Blueprint y APIRouter de un archivo."""
    res = {}
    for n in ast.walk(arbol):
        if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and isinstance(n.targets[0], ast.Name) \
                and re.search(r"\b(?:Blueprint|APIRouter)$", ast.unparse(n.value.func)):
            prefijo = next((_texto(k.value) for k in n.value.keywords if k.arg in ("url_prefix", "prefix")), "")
            res[n.targets[0].id] = (_texto(n.value.args[0]) if n.value.args else "", prefijo)
    return res


def rutas_de(arboles: dict[Path, ast.AST], lecturas: bool = False) -> list[Ruta]:
    """Las rutas de Flask o FastAPI que reciben algo que no es un GET; con `lecturas`, las que solo dan datos."""
    res = []
    for p, arbol in arboles.items():
        grupos = _grupos(arbol)
        for f in ast.walk(arbol):
            if not isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for d in f.decorator_list:
                if not (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.args):
                    continue
                metodos = {_texto(x).lower() for k in d.keywords if k.arg == "methods" and isinstance(k.value, (ast.List, ast.Tuple, ast.Set))
                           for x in k.value.elts} if d.func.attr in ("route", "api_route") else {d.func.attr}
                if lecturas and d.func.attr not in ("route", "api_route", "get") or lecturas == bool(metodos & METODOS) \
                        or not isinstance(d.args[0], ast.Constant) or not isinstance(d.args[0].value, str):
                    continue
                dueno = ast.unparse(d.func.value)
                grupo, prefijo = grupos.get(dueno, ("", ""))
                res.append(Ruta(p, f, prefijo + d.args[0].value, dueno not in grupos and dueno in ("app", "aplicacion", "application"),
                                f"{grupo}.{f.name}" if grupo else f.name))
    return res


def _en_codigo(arboles: dict[Path, ast.AST]) -> str:
    """Los textos del código Python (páginas escritas dentro, redirect("/x"), menús), sin los decoradores ni las explicaciones."""
    fuera: set[int] = set()
    for a in arboles.values():
        for n in ast.walk(a):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                fuera |= {id(x) for d in n.decorator_list for x in ast.walk(d)}
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant):
                fuera.add(id(n.value))
            if isinstance(n, ast.JoinedStr):
                fuera |= {id(x) for x in ast.walk(n) if x is not n}
    return "\n".join(ast.unparse(n) if isinstance(n, (ast.JoinedStr, ast.Call)) else f'"{n.value}"' for a in arboles.values() for n in ast.walk(a)
                     if id(n) not in fuera and (isinstance(n, ast.JoinedStr) or isinstance(n, ast.Constant) and isinstance(n.value, str)
                                                or isinstance(n, ast.Call) and ast.unparse(n.func).endswith("url_for")))


def _con_constantes(pantallas: str) -> str:
    """`const API = "/api/recetas"; fetch(API + "/" + id)` o `${API}/…` con la dirección puesta en su sitio."""
    valores: dict[str, set[str]] = {}
    for m in CONSTANTE_JS.finditer(pantallas):
        valores.setdefault(m.group(1), set()).add(m.group(3))
    for nombre, (valor, *otros) in ((n, sorted(v)) for n, v in valores.items()):
        if not otros:
            pantallas = pantallas.replace("${" + nombre + "}", valor)
            pantallas = re.sub(rf"""(?<![\w.$]){re.escape(nombre)}\s*\+\s*(["'`])""", lambda m, v=valor: m.group(1) + v, pantallas)
    return pantallas


def direccion_de(regla: str, entera: bool) -> re.Pattern:
    """La dirección como puede aparecer en una pantalla: con cada dato cambiado por lo que sea (`' + id + '`, `{{ p.id }}`, `${id}`)."""
    trozos = [re.escape(t) for t in re.split(r"<[^>]+>|\{[^}]+\}", regla)]
    acaba_en_dato = not trozos[-1]
    cuerpo = r"[^\n]{1,60}?".join(t for t in trozos if t)
    return re.compile((r"(?:(?<![\w-])|(?<=:\d{4}))" if entera else "") + cuerpo + ("" if acaba_en_dato else r"(?![\w/-])"))


def paginas_de(ruta: Ruta, pantallas: dict[Path, str], arboles: dict[Path, ast.AST]) -> dict[Path, str]:
    """Las pantallas que mandan a esa dirección: las que la nombran y las que salen en ella misma (`<form method="post">` sin action)."""
    direccion = direccion_de(ruta.regla, ruta.de_la_app)
    por_nombre = re.compile(rf"""url_for\(\s*["']{re.escape(ruta.nombre)}["']""")
    suyas = {n.value for r in (*rutas_de(arboles), *rutas_de(arboles, lecturas=True)) if r.regla == ruta.regla
             for n in ast.walk(r.funcion) if isinstance(n, ast.Constant) and isinstance(n.value, str) and re.search(r"\.\w+$", n.value)}
    return {p: t for p, t in pantallas.items() if direccion.search(t) or por_nombre.search(t) or any(sale_en(p, s) for s in suyas)}


def sale_en(pagina: Path, texto: str) -> bool:
    """¿Ese texto del código (`render_template("inventario/nuevo.html")`) es esa página?"""
    return pagina.as_posix().lower().endswith("/" + texto.lower().lstrip("./"))


def nadie_la_manda(clave: str, ruta: Ruta | None, pantallas: dict[Path, str], codigo: str, arboles: dict[Path, ast.AST]) -> bool:
    """¿Ninguna pantalla manda ese dato a esa dirección? Con cualquier duda, no."""
    k = re.escape(clave)
    manda = re.compile(rf"""["'`]{k}["'`]|(?<![\w.$-]){k}\s*:|[{{,]\s*{k}\s*[,}}]|\.{k}\s*=(?!=)|[?&]{k}=|\bform\.{k}\b|\bname\s*=\s*{k}\b""")
    if any(AL_VUELO.search(t) for t in pantallas.values()) or re.search(rf"""\bname\s*=\s*\\?["']?{k}\b""", codigo):
        return False
    mandan = {p for p, t in pantallas.items() if manda.search(t)}
    if not mandan:
        return True
    if ruta is None or any(p.suffix in (".js", ".ts", ".jsx", ".tsx") for p in mandan):
        return False
    usan = paginas_de(ruta, pantallas, arboles)
    return bool(usan) and not any(p in usan or any(p.name in t for t in usan.values()) for p in mandan)


def _se_usa(r: Ruta, textos: str, base_aparte: bool) -> bool:
    nombre = re.escape(r.nombre)
    if re.search(rf"url_for\(\s*[\"']{nombre}[\"']", textos) or "." in r.nombre and re.search(
            rf"[\"'](?:{nombre}|\.{re.escape(r.funcion.name)})[\"']", textos):
        return True
    if not re.sub(r"<[^>]+>|\{[^}]+\}|/", "", r.regla):  # "/" o "/<id>" de un grupo sin prefijo conocido
        return True
    if direccion_de(r.regla, r.de_la_app).search(textos):
        return True
    corta = re.sub(r"^/api(?:/v\d+)?(?=/)", "", r.regla)
    return base_aparte and corta != r.regla and bool(direccion_de(corta, False).search(textos))


def _llamada_por(arboles: dict[Path, ast.AST]) -> dict[str, set[str]]:
    """{función: funciones que la llaman}, por nombre."""
    res: dict[str, set[str]] = {}
    for a in arboles.values():
        for f in ast.walk(a):
            if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for n in ast.walk(f):
                    if isinstance(n, ast.Call):
                        res.setdefault(n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", ""), set()).add(f.name)
    return res


def _solo_por(nombre: str, sueltas: set[str], llamada_por: dict[str, set[str]], visto: frozenset = frozenset()) -> bool:
    """¿A esta función solo se llega desde rutas sin pantalla?"""
    if nombre in sueltas:
        return True
    quienes = llamada_por.get(nombre, set()) - visto - {nombre}
    return bool(quienes) and all(_solo_por(q, sueltas, llamada_por, visto | {nombre}) for q in quienes)


def _funcion_de(arbol: ast.AST, linea: int) -> str:
    dentro = [f for f in ast.walk(arbol) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f.lineno <= linea <= (f.end_lineno or f.lineno)]
    return max(dentro, key=lambda f: f.lineno).name if dentro else ""


def _solo_otro_nombre(f: ast.AST, se_usan: set[str]) -> bool:
    """`return crear_local()`: la misma acción con otra dirección, y la otra sí la usa una pantalla."""
    cuerpo = [x for x in f.body if not (isinstance(x, ast.Expr) and isinstance(x.value, ast.Constant))]
    return len(cuerpo) == 1 and isinstance(cuerpo[0], ast.Return) and isinstance(cuerpo[0].value, ast.Call) \
        and getattr(cuerpo[0].value.func, "id", "") in se_usan


def _informes(raiz: Path, arboles: dict[Path, ast.AST], pantallas: str, textos: str, base_aparte: bool, api_de_casa: bool, inf) -> None:
    """Informes que se calculan y ninguna pantalla pide: el dueño no ve nunca esas cifras (panadería m4316: la ganancia)."""
    lecturas = rutas_de(arboles, lecturas=True)
    api_de_casa = api_de_casa or any(_se_usa(r, textos, base_aparte) for r in lecturas if r.regla.startswith("/api"))
    sueltos = []
    for r in lecturas:
        tramo = re.escape("/".join(r.regla.split("/")[-2:-1]))  # '/api/reportes/' + tipo: no se sabe cuáles pide
        if not INFORME.search(r.regla) or r.regla.startswith("/api") and not api_de_casa or DE_OTROS.search(r.regla) \
                or CON_LLAVE.search(ast.unparse(r.funcion)) or DA_PAGINA.search(ast.unparse(r.funcion)) or _se_usa(r, textos, base_aparte) \
                or tramo and re.search(rf"""{tramo}/?(?:["'`]\s*[+,]|\$\{{|\{{\{{)""", textos):
            continue
        sueltos.append(r)
    se_ve = SALE_EN_PANTALLA.search(ROTULOS.sub(" ", pantallas))
    ganancia = [r for r in sueltos if not se_ve and SALE_EN_PANTALLA.search(ast.unparse(r.funcion) + r.regla)]
    if ganancia:
        inf.errores.append("La ganancia se calcula y nadie puede verla: "
                           + "; ".join(f"{relativa(r.donde, raiz)}:{r.funcion.lineno} {r.funcion.name}() ({r.regla})" for r in ganancia[:3])
                           + ". Ninguna pantalla pide esos datos ni enseña cuánto se gana, así que para el dueño NO EXISTE. Enséñala en la página de "
                           "informes con su nombre (lo vendido menos lo que costaron esas unidades), por producto y en total, y compruébala en el navegador "
                           "con una venta y un coste conocidos")
    if otros := [r for r in sueltos if r not in ganancia]:
        inf.avisos.append("Informes que se calculan y ninguna pantalla enseña: "
                          + "; ".join(f"{relativa(r.donde, raiz)}:{r.funcion.lineno} ({r.regla})" for r in otros[:5])
                          + ". Enséñalos en la página de informes o, si sobran, quítalos")


def sin_pantalla(raiz: Path, base: Path, arboles: dict[Path, ast.AST], pantallas: str, inf) -> None:
    if not pantallas.strip():
        return  # una API: la usa otro programa
    codigo = _en_codigo(arboles)
    if OPACO.search(pantallas) or OPACO.search(codigo):
        return
    textos = _con_constantes(pantallas) + "\n" + codigo
    base_aparte = bool(BASE_APARTE.search(textos))
    rutas = rutas_de(arboles)
    for r in rutas:
        r.usada = _se_usa(r, textos, base_aparte)
    # una API aparte para otro programa (ninguna pantalla llama a nada de /api) no necesita botones
    api_de_casa = any(r.usada for r in rutas if r.regla.startswith("/api"))
    _informes(raiz, arboles, pantallas, textos, base_aparte, api_de_casa, inf)
    escriben = {f.name for a in arboles.values() for f in ast.walk(a)
                if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and ESCRIBE.search(ast.unparse(f))}
    sueltas, se_usan = [], {r.funcion.name for r in rutas if r.usada}
    for r in rutas:
        texto = ast.unparse(r.funcion)
        llama = {n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "") for n in ast.walk(r.funcion) if isinstance(n, ast.Call)}
        if r.usada or DE_OTROS.search(r.regla) or DE_OTROS.search(r.funcion.name) or CON_LLAVE.search(texto) \
                or r.regla.startswith("/api") and not api_de_casa \
                or _solo_otro_nombre(r.funcion, se_usan) \
                or not (CORRIGE.search(r.regla) or r.funcion.name in escriben or llama & escriben):
            continue
        sueltas.append(r)
    if not sueltas:
        return
    nombres, de_ruta = {r.funcion.name for r in sueltas}, {r.funcion.name for r in rutas}
    llamada_por = _llamada_por(arboles)
    graves: dict[str, str] = {}  # función -> qué no puede hacer nadie
    for t in (tablas_y_altas(raiz, base) or {}).values():
        quienes = {_funcion_de(arboles[p], linea) if p in arboles else "" for p, linea in t.altas}
        del_usuario = {q for q in quienes if _solo_por(q, de_ruta, llamada_por)}
        if t.leida and del_usuario and all(_solo_por(q, nombres, llamada_por) for q in del_usuario):
            for q in del_usuario & nombres:
                graves.setdefault(q, f"nadie puede añadir nada a «{t.nombre}»")
    cambian: dict[tuple[str, str], set[str]] = {}
    for a in arboles.values():
        for f in ast.walk(a):
            if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for m in ESTADO.finditer(ast.unparse(f)):
                    cambian.setdefault((m.group(1).lower(), m.group(2).lower()), set()).add(f.name)
    for (tabla, columna), quienes in cambian.items():
        if all(_solo_por(q, nombres, llamada_por) for q in quienes):
            for q in quienes & nombres:
                graves.setdefault(q, f"«{columna}» de «{tabla}» se queda para siempre como nació")
    arreglo = ("Pon el botón y su formulario en la pantalla donde toca (con permiso para el mismo rol que exige la ruta), que envíe a esa "
               "dirección, y pruébalo en el navegador. Que las pruebas llamen a la ruta no lo demuestra")
    if serias := [r for r in sueltas if r.funcion.name in graves]:
        inf.errores.append("Está programado, pero no se puede hacer desde la pantalla: "
                           + "; ".join(f"{relativa(r.donde, raiz)}:{r.funcion.lineno} ({r.regla}): {graves[r.funcion.name]}" for r in serias[:5])
                           + f". Ningún botón, formulario ni script lleva a esas rutas, así que para quien use el programa NO EXISTEN. {arreglo}")
    if otras := [r for r in sueltas if r.funcion.name not in graves]:
        inf.avisos.append("Se puede hacer, pero no desde la pantalla: "
                          + "; ".join(f"{relativa(r.donde, raiz)}:{r.funcion.lineno} ({r.regla})" for r in otras[:5])
                          + f". La ruta existe y ningún botón ni formulario lleva a ella. {arreglo}. Si esa ruta sobra, quítala")


BASES = Path(__file__).parent / "bases"
SIN_PRUEBA = re.compile(r"login|logout|signin|signout|salir|entrar|webhook|callback|health", re.IGNORECASE)
NO_ES_CLIENTE = re.compile(r"(?:^|\.)(?:db|database|conn|cache|os|shutil)(?:$|\.)")  # db.session.delete(obj) no envía nada
DA_DIRECCION = ("url_for", "url_path_for")
ES_SESION = re.compile(r"(?:^|[._])(?:session|sesion)$", re.IGNORECASE)
EMPIEZA = re.compile(r"(?:(?:https?|\x00)://[^/]+|\x00)?/")  # así empieza una dirección
GUARDA = re.compile(ESCRIBE.pattern + r"|\bREPLACE\s+INTO\b|\.(?:add_all|merge|create|insert\w*|update_one|delete_one|bulk_\w+|executemany"
                    r"|executescript|write|write_text|write_bytes|dump)\(", re.IGNORECASE)
LEE = re.compile(r"\bSELECT\b.+?\bFROM\b|\.query\b|\.filter(?:_by)?\(|\bselect\(|\.fetch(?:one|all|many)\(|\.scalars?\(", re.IGNORECASE)
CAMBIA = re.compile(r"""\.(?:put|patch|delete)\(|["'](?:PUT|PATCH|DELETE)["']""")  # el verbo de la ruta ya dice que cambia algo
PREPARA = re.compile(r"_*(?:init|inicializ|setup|seed|sembrar|semilla|crear_tablas|migra)", re.IGNORECASE)


def _direccion(n: ast.AST) -> str:
    """El texto de una dirección escrita en una prueba, con \x00 donde va un dato: f"/ordenes/{oid}", "/x/" + str(i), "/x/%d" % i."""
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return re.sub(r"\{\w*\}|%[sdi]", "\x00", n.value)
    if isinstance(n, ast.JoinedStr):
        return "".join(_direccion(v) if isinstance(v, ast.Constant) else "\x00" for v in n.values)
    if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Mod)):
        return _direccion(n.left) + (_direccion(n.right) if isinstance(n.op, ast.Add) else "")
    return "\x00"


def _delante(n: ast.AST) -> str:
    """El nombre que va delante en f"{URL}/x" o BASE + "/x"; "" si la dirección no empieza por uno."""
    while isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
        n = n.left
    if isinstance(n, ast.JoinedStr) and n.values and isinstance(n.values[0], ast.FormattedValue):
        n = n.values[0].value
    return _nombre(n)


def _valen(arbol: ast.AST) -> dict[str, set[str]]:
    """Las direcciones que se guardan en un nombre: BASE = "/taller", url = f"/ordenes/{oid}"."""
    res: dict[str, set[str]] = {}
    for n in ast.walk(arbol):
        if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value and (v := _direccion(n.value)).startswith(("/", "http://", "https://")):
            for d in n.targets if isinstance(n, ast.Assign) else [n.target]:
                res.setdefault(_nombre(d), set()).add(v)
    return res


def _con_lo_de_delante(arboles: dict[Path, ast.AST], usados: set[int]) -> set[str]:
    """Las direcciones que además salen poniendo lo que vale el nombre de delante (el del mismo archivo, o el de otro si se importa)."""
    valen = {p: _valen(a) for p, a in arboles.items()}
    todos: dict[str, set[str]] = {}
    for propios in valen.values():
        for nombre, v in propios.items():
            todos.setdefault(nombre, set()).update(v)
    return {re.sub(r"(?<!:)//+", "/", v + d[1:])
            for p, a in arboles.items() for n in ast.walk(a) if id(n) in usados and (d := _direccion(n)).startswith("\x00/")
            for v in valen[p].get(_delante(n)) or todos.get(_delante(n), ())}


def _partes(n: ast.AST) -> list[ast.AST]:
    """Los trozos con los que `_direccion` arma un texto: sueltos no son una dirección ("/clientes/" de f"/clientes/{cid}")."""
    if isinstance(n, ast.JoinedStr):
        return n.values
    if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Mod)):
        return [n.left, n.right] if isinstance(n.op, ast.Add) else [n.left]
    return []


def _falta(direccion: str) -> bool:
    """Lo escrito no dice a dónde va: "\x00", BASE + ruta, f"/api{ruta}". En f"/ordenes/{oid}" el dato no es otra dirección."""
    camino = re.split(r"[?#]", re.sub(r"^https?://", "", direccion), maxsplit=1)[0]
    return "/" not in camino or bool(re.search(r"[^/\x00]\x00", camino))


def _nombre(n: ast.AST) -> str:
    return n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else ""


def _sigue(arboles: dict[Path, ast.AST]):
    """Para seguir lo que recibe un envío hasta donde está escrito (una variable, un for, un parametrize, un fixture, lo que le pasan a
    una ayuda). La función devuelta da los nodos que pueden llegar, o None si viene de donde no se puede seguir."""
    funcion = (ast.FunctionDef, ast.AsyncFunctionDef)
    ambito, fuera = {}, {}  # en qué función o módulo está escrito cada nodo; qué envuelve a cada función
    ligan, atributos, devuelven, fixtures, importados, llamadas = {}, {}, {}, {}, {}, {}
    funciones, anexos = [], []  # anexos: lo que se le mete después a una lista o un diccionario
    for modulo in arboles.values():
        pila = [(modulo, modulo, [])]
        while pila:
            n, s, de_clase = pila.pop()
            ambito[id(n)] = s
            pares = [(d, n.value) for d in n.targets] if isinstance(n, ast.Assign) \
                else [(n.target, n.value)] if isinstance(n, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and n.value \
                else [(n.target, n.iter)] if isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)) else []
            for destino, valor in pares:
                for x in ast.walk(destino):
                    if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store):
                        ligan.setdefault(s, {}).setdefault(x.id, []).append(valor)
                    elif isinstance(x, ast.Attribute) and isinstance(x.ctx, ast.Store):
                        atributos.setdefault(x.attr, []).append(valor)
                    elif isinstance(x, ast.Subscript) and isinstance(x.value, ast.Name):
                        anexos.append((s, x.value.id, valor))
            if isinstance(n, ast.Call):
                llamadas.setdefault(_nombre(n.func), []).append(n)
                if _nombre(n.func) in ("append", "extend", "insert", "add", "update") and isinstance(n.func, ast.Attribute) \
                        and isinstance(n.func.value, ast.Name):
                    anexos += [(s, n.func.value.id, a) for a in n.args]
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                importados.setdefault(modulo, set()).update((a.asname or a.name).split(".")[0] for a in n.names)
            elif isinstance(n, ast.ClassDef):
                for x in (x for x in n.body if isinstance(x, ast.Assign)):
                    for d in x.targets:
                        atributos.setdefault(_nombre(d), []).append(x.value)
            elif isinstance(n, funcion):
                fuera[n] = s
                funciones.append((n, n.decorator_list + de_clase))
            hereda = n.decorator_list if isinstance(n, ast.ClassDef) else [] if isinstance(n, funcion) else de_clase
            pila += [(h, n if isinstance(n, funcion) and h in n.body else s, hereda) for h in ast.iter_child_nodes(n)]

    for f, _ in funciones:
        da = [r.value for r in ast.walk(f) if isinstance(r, (ast.Return, ast.Yield)) and r.value]
        devuelven.setdefault(f.name, []).extend(da)
        for d in f.decorator_list:
            if ast.unparse(d).split("(")[0].endswith("fixture"):
                fixtures.setdefault(f.name, []).extend(da)
                atributos.setdefault("param", []).extend(k.value for k in getattr(d, "keywords", []) if k.arg == "params")
    for f, decoradores in funciones:
        a = f.args
        pos = a.posonlyargs + a.args
        propios = ligan.setdefault(f, {})
        recibe = {x.arg: propios.setdefault(x.arg, []) for x in [*pos, *a.kwonlyargs, *filter(None, (a.vararg, a.kwarg))]}
        for x, v in [*zip(pos[::-1], a.defaults[::-1]), *zip(a.kwonlyargs, a.kw_defaults)]:
            if v:
                recibe[x.arg].append(v)
        for nombre, lista in recibe.items():
            lista += fixtures.get(nombre, [])
        for d in decoradores:
            if isinstance(d, ast.Call) and _nombre(d.func) == "parametrize":
                datos = [*d.args, *(k.value for k in d.keywords if k.arg in ("argnames", "argvalues"))]
                if len(datos) >= 2:
                    for nombre in _texto(datos[0]).split(",") if _texto(datos[0]) else map(_texto, getattr(datos[0], "elts", [])):
                        recibe.get(nombre.strip(), []).append(datos[1])
        for c in llamadas.get(f.name, []):
            salta = int(bool(pos) and pos[0].arg in ("self", "cls") and isinstance(c.func, ast.Attribute))
            for i, v in enumerate(c.args, salta):
                if i < len(pos):
                    recibe[pos[i].arg].append(v)
                elif a.vararg:
                    recibe[a.vararg.arg].append(v)
            for k in c.keywords:
                if k.arg in recibe or a.kwarg:
                    recibe[k.arg if k.arg in recibe else a.kwarg.arg].append(k.value)

    def donde(s: ast.AST, nombre: str) -> ast.AST:
        while nombre not in ligan.get(s, {}) and s in fuera:
            s = fuera[s]
        return s

    def modulo_de(n: ast.AST) -> ast.AST:
        s = ambito[id(n)]
        while s in fuera:
            s = fuera[s]
        return s

    for s, nombre, valor in anexos:
        ligan.setdefault(donde(s, nombre), {}).setdefault(nombre, []).append(valor)

    def valores(x: ast.Name) -> list[ast.AST] | None:
        """Lo que puede haber en ese nombre; [] si llega de fuera (un parámetro que nadie rellena, algo importado de la app)."""
        s = donde(ambito[id(x)], x.id)
        if x.id in ligan.get(s, {}):
            return ligan[s][x.id]
        if x.id in importados.get(s, ()):
            return [v for m in arboles.values() for v in ligan.get(m, {}).get(x.id, [])]
        return None

    def sigue(destino: ast.AST, pieza: bool = False) -> list[ast.AST] | None:
        """Con `pieza` (un trozo de una dirección: la base, la ruta, el recurso) da lo escrito que puede valer, aunque no se sepa todo."""
        cola, vistos, nodos, hallada = [(destino, False)], set(), [], False
        while cola:
            x, objeto = cola.pop()  # objeto: el de `x.algo(...)`; no saber de dónde sale no impide seguir la dirección
            if id(x) in vistos:
                continue
            vistos.add(id(x))
            nodos.append(x)
            if isinstance(x, ast.Call) and ast.unparse(x.func).endswith(DA_DIRECCION):
                hallada = True
                nodos += ast.walk(x)  # el nombre que va dentro
                cola += [(v, False) for v in x.args[:1] if not isinstance(v, ast.Constant)]  # url_for(endpoint)
                continue
            if isinstance(x, (ast.Constant, ast.JoinedStr, ast.BinOp)) and EMPIEZA.match(d := _direccion(x)):
                hallada = True
                if not _falta(d):
                    if d.startswith("\x00") and not isinstance(x, ast.Constant):  # f"{BASE}/x": lo de delante puede traer otra
                        delante = x.values[0] if isinstance(x, ast.JoinedStr) else x.left if isinstance(x.op, ast.Add) else x.right
                        cola.append((delante, False))
                    continue
            if isinstance(x, ast.Name):
                hay = valores(x)
                if hay == [] and not objeto and not pieza:
                    return None
                cola += [(v, False) for v in hay or []]
            elif isinstance(x, ast.Call):
                quien = _nombre(x.func)
                if pieza and isinstance(x.func, ast.Attribute) and quien in METODOS | {"get", "open", "request"}:
                    continue  # lo que responde la app (el id de lo creado) no es un trozo escrito
                if not pieza and isinstance(x.func, ast.Name) and quien not in devuelven and quien in importados.get(modulo_de(x), ()):
                    return None
                cola += [(v, False) for v in [*devuelven.get(quien, []), *x.args, *(k.value for k in x.keywords)]]
                if isinstance(x.func, ast.Attribute):
                    cola.append((x.func.value, True))  # PLANTILLA.format(oid), datos.items()
            elif isinstance(x, ast.Attribute):
                raiz = x
                while isinstance(raiz, ast.Attribute):
                    raiz = raiz.value
                if x.attr in atributos:
                    cola += [(v, False) for v in atributos[x.attr]]
                elif not objeto and not pieza and isinstance(raiz, ast.Name) and raiz.id in importados.get(modulo_de(x), ()):
                    return None  # rutas.NUEVA
                cola.append((x.value, True))
            else:
                cola += [(h, False) for h in ast.iter_child_nodes(x)]
        return nodos if hallada or pieza else None

    return sigue


def _piezas(n: ast.AST) -> list[ast.AST]:
    """f"{base}/{oid}" o BASE + "/ordenes/" + str(oid), trozo a trozo."""
    if isinstance(n, ast.JoinedStr):
        return [x for v in n.values for x in _piezas(v.value if isinstance(v, ast.FormattedValue) else v)]
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
        return _piezas(n.left) + _piezas(n.right)
    return [n]


def _armadas(arboles: dict[Path, ast.AST], usados: set[int], sigue) -> set[str]:
    """f"{base}/{oid}", API + ruta, f"/api/{recurso}": la dirección enviada con cada dato cambiado por lo escrito que puede valer.
    Entre barras vale una palabra ("clientes"); en cualquier sitio, un trozo que empiece como una dirección."""
    res: set[str] = set()
    for n in (n for a in arboles.values() for n in ast.walk(a)):
        if id(n) not in usados or not isinstance(n, (ast.JoinedStr, ast.BinOp)) or "\x00" not in _direccion(n):
            continue
        textos = [""]
        for p in _piezas(n):
            if isinstance(p, ast.Constant):
                textos = [t + _direccion(p) for t in textos]
                continue
            valen = sorted({_direccion(x) for x in sigue(p, pieza=True) if isinstance(x, (ast.Constant, ast.JoinedStr, ast.BinOp))})
            textos = [t + v for t in textos for v in [*(v for v in valen if v.startswith(("/", "http://", "https://"))
                                                       or t.endswith("/") and re.fullmatch(r"[\w.-]+", v)), "\x00"]][:200]
        res.update(re.sub(r"(?<!:)//+", "/", t) for t in textos)
    return res


def _enviados(arboles: dict[Path, ast.AST]) -> set[str]:
    """Las direcciones y nombres de las pruebas que pueden llegar a un envío. Abrir la página (`c.get("/x")`) no la envía: lo demás
    escrito suelto (listas, variables) solo cuenta si puede acabar en la dirección de un envío que no la dice (`c.post(url)`). Si no
    se sabe de dónde la saca, cuenta todo lo suelto."""
    textos, en_envio, leidos, sueltos = [], set(), set(), []  # sueltos: (dirección que no está escrita, ¿quizá ni es un envío?)
    todos = [n for a in arboles.values() for n in ast.walk(a)]
    ayudas = {(x.asname or x.name) for n in todos if isinstance(n, ast.ImportFrom) for x in n.names} \
        - {n.name for n in todos if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for n in todos:
        if isinstance(n, (ast.Constant, ast.JoinedStr, ast.BinOp)):
            textos.append(n)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ayudas:
            sueltos += [(v, True) for v in [*n.args, *(k.value for k in n.keywords)]]  # `enviar(c, u)`: la ayuda de otro archivo puede enviarlo
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            quien, verbo = n.func.value, n.func.attr
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Call) and _nombre(n.func.func) == "getattr" and len(n.func.args) > 1:
            quien, verbo = n.func.args[0], _texto(n.func.args[1]) or "post"  # getattr(c, metodo)(ruta): puede ser un envío
        else:
            continue
        args = n.args
        metodo = next((k.value for k in n.keywords if k.arg == "method"), None)
        if verbo == "request" and args:
            metodo, args = args[0], args[1:]
        destino = args[0] if args else next((k.value for k in n.keywords if k.arg in ("url", "path")), None)
        if destino is None and verbo in METODOS | {"open", "request"} and not NO_ES_CLIENTE.search(ast.unparse(quien)):
            sueltos += [(k.value, False) for k in n.keywords if k.arg is None]  # `c.post(**caso)`: la dirección va dentro
        if destino is None or verbo not in METODOS | {"get", "head", "options", "open", "request"}:
            continue
        lee = verbo in ("get", "head", "options") or verbo == "open" and metodo is None \
            or verbo in ("open", "request") and _texto(metodo).upper() in ("GET", "HEAD", "OPTIONS")
        (leidos if lee else en_envio).update(map(id, ast.walk(destino)))
        cliente = ast.unparse(quien)
        # `mocker.patch("app.x")` no envía nada
        if not lee and not isinstance(destino, ast.Constant) and _falta(_direccion(destino)) and not NO_ES_CLIENTE.search(cliente) \
                and not any(isinstance(x, ast.Call) and ast.unparse(x.func).endswith(DA_DIRECCION) and x.args
                            and isinstance(x.args[0], ast.Constant) for x in ast.walk(destino)):
            # `session.delete(obj)` borra una fila: solo cuenta lo que se le pueda seguir hasta una dirección
            sueltos.append((destino, verbo == "delete" and not n.keywords and bool(ES_SESION.search(cliente))))
    sigue = _sigue(arboles)
    llegan = [(sigue(d), quiza) for d, quiza in sueltos]
    alcanzados = {id(x) for nodos, _ in llegan for x in nodos or ()}
    todo = any(nodos is None and not quiza for nodos, quiza in llegan)
    trozos = {id(p) for n in textos for p in _partes(n)}
    usados = {id(n) for n in textos if id(n) not in trozos and (id(n) in en_envio or id(n) not in leidos and (todo or id(n) in alcanzados))}
    return {_direccion(n) for n in textos if id(n) in usados} | _con_lo_de_delante(arboles, usados) | _armadas(arboles, usados, sigue)


def _prefijos(arboles: dict[Path, ast.AST]) -> set[str] | None:
    """Lo que la app pone delante al crear o registrar un Blueprint o APIRouter; None si alguno no está escrito tal cual."""
    res: set[str] = set()
    for n in (n for a in arboles.values() for n in ast.walk(a)):
        if isinstance(n, ast.Call) and ast.unparse(n.func).endswith(("Blueprint", "APIRouter", "register_blueprint", "include_router")):
            for k in n.keywords:
                if k.arg in ("url_prefix", "prefix"):
                    if not isinstance(k.value, ast.Constant):
                        return None
                    res.add(str(k.value.value or "").rstrip("/"))
    return res - {""}


def _es_prefijo(trozos: list[str], prefijos: set[str] | None) -> bool:
    if prefijos is None:
        return True
    return any(len(hace_falta := p.split("/")[1:]) == len(trozos)
               and all(x == y or y.startswith(("<", "{")) or "\x00" in x for x, y in zip(trozos, hace_falta))
               for p in (*prefijos, *(a + b for a in prefijos for b in prefijos)))


def _pide(texto: str, regla: str, prefijos: set[str] | None) -> bool:
    camino = re.sub(r"^(?:(?:https?|\x00)://[^/]+|\x00)(?=/)", "", re.split(r"[?#]", texto, maxsplit=1)[0])
    if not camino.startswith("/"):
        return False
    hay, hace_falta = camino.rstrip("/").split("/"), regla.rstrip("/").split("/")
    sobran = len(hay) - len(hace_falta)
    if sobran > 0 and _es_prefijo(hay[1:sobran + 1], prefijos):  # el prefijo que se pone en otro archivo
        hay = ["", *hay[sobran + 1:]]
        # tras el prefijo va el nombre del recurso, no un dato: /cuentas/{c}/quitar/{i} no es /ordenes/<id>/cancelar
        if hay[1:2] == ["\x00"] and not hace_falta[1].startswith(("<", "{")):
            return False
    if len(hay) == len(hace_falta) and _casan(hay, hace_falta):
        return True
    # lo de delante no se sabe (url = resp.headers["Location"]; url + "/entregar"): puede ser el principio de la dirección
    cola = camino.rstrip("/").split("/")[1:]
    return texto.startswith("\x00/") and any(x and "\x00" not in x for x in cola) and len(cola) < len(hace_falta) \
        and _casan(cola, hace_falta[-len(cola):])


def _casan(hay: list[str], hace_falta: list[str]) -> bool:
    return all(x == y or (y.startswith(("<", "{")) and x) or ("\x00" in x and re.fullmatch(".*".join(map(re.escape, x.split("\x00"))), y))
               for x, y in zip(hay, hace_falta))


def _ayudas_de_prueba(arboles: dict[Path, ast.AST], de_prueba: dict[Path, ast.AST]) -> dict[Path, ast.AST]:
    """Los módulos sueltos que solo importan las pruebas y envían algo (helpers_prueba.py): sus envíos también cuentan."""
    def importa(cuales) -> set[str]:
        return {parte for a in cuales for n in ast.walk(a) if isinstance(n, (ast.Import, ast.ImportFrom))
                for nombre in (getattr(n, "module", None) or "", *(x.name for x in n.names)) for parte in nombre.split(".")}
    solo_pruebas = importa(de_prueba.values()) - importa(a for p, a in arboles.items() if p not in de_prueba)
    return {p: a for p, a in arboles.items() if p not in de_prueba and p.stem in solo_pruebas and not rutas_de({p: a})
            and any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in METODOS for n in ast.walk(a))}


def de_la_base(raiz: Path, r: Ruta, leidas: dict[Path, set[str]]) -> bool:
    """La ruta es, letra por letra, la que trae una base ya probada."""
    partes = Path(relativa(r.donde, raiz)).parts
    for base in (b for b in BASES.iterdir() if b.is_dir()) if BASES.is_dir() else ():
        for i in range(len(partes)):
            original = base.joinpath(*partes[i:])
            if original.is_file():
                if original not in leidas:
                    leidas[original] = {ast.unparse(f) for f in ast.walk(ast.parse(original.read_text(encoding="utf-8")))
                                        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
                if ast.unparse(r.funcion) in leidas[original]:
                    return True
    return False


def direcciones_propias(raiz: Path) -> list[re.Pattern] | None:
    """Las direcciones que reciben envíos y que la app añadió a su base (el recorrido insiste antes con ellas).
    None si no está hecha sobre una base: entonces todas son suyas."""
    raiz, arboles, leidas = raiz.resolve(), {}, {}
    for p in archivos(raiz, ".py"):
        try:
            arboles[p] = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError, ValueError):
            continue
    todas = rutas_de(arboles)
    propias = [r for r in todas if not de_la_base(raiz, r, leidas)]
    if len(propias) == len(todas):
        return None
    patrones = []
    for r in propias:
        trozos = [re.escape(t) for t in re.split(r"<[^>]+>|\{[^}]+\}", r.regla.rstrip("/"))]
        cuerpo = "[^/]+".join(trozos)
        if r.de_la_app:
            patrones.append(re.compile(rf"^{cuerpo}/?$"))
        elif any(c.isalpha() for c in "".join(trozos)):  # sin saber lo de delante basta con cómo acaba
            patrones.append(re.compile(rf"(?<![\w-]){cuerpo}/?$"))
    return patrones


def _solo_consultan(arboles: dict[Path, ast.AST]) -> set[str]:
    """Las funciones que consultan la base y no escriben, ellas ni las que llaman: buscar o sacar un informe.
    Lo que haga preparar la base (init_db) no cuenta para quien la llama."""
    llamada_por = _llamada_por(arboles)

    def hacen(patron: re.Pattern) -> set[str]:
        res = {f.name for a in arboles.values() for f in ast.walk(a) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
               and patron.search(ast.unparse(f).replace("\\n", " "))}
        cola = list(res)
        while cola:
            nombre = cola.pop()
            nuevas = set() if PREPARA.match(nombre) else llamada_por.get(nombre, set()) - res
            res |= nuevas
            cola += nuevas
        return res

    return hacen(LEE) - hacen(GUARDA)


def formularios_sin_probar(raiz: Path, rutas: list[Path], pruebas: list[Path]) -> str | None:
    """m4331: 29 pruebas en verde y ninguna enviaba un formulario del taller (metían las órdenes con SQL), así que no se
    enteraron de que desde la pantalla no se podía crear una orden, un empleado ni un repuesto."""
    arboles: dict[Path, ast.AST] = {}
    for p in rutas:
        try:
            arboles[p] = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError, ValueError):
            continue
    de_prueba = {p: a for p, a in arboles.items() if p in pruebas or p.name == "conftest.py"}  # sus fixtures también envían
    programa = {p: a for p, a in arboles.items() if p not in de_prueba}
    leidas: dict[Path, set[str]] = {}
    solo_consultan = _solo_consultan(programa)  # buscar o sacar un informe por POST no guarda nada
    propias = [r for r in rutas_de(programa) if not SIN_PRUEBA.search(r.regla) and not de_la_base(raiz, r, leidas)
               and (r.funcion.name not in solo_consultan or CAMBIA.search(" ".join(map(ast.unparse, r.funcion.decorator_list))))]
    if not de_prueba or len(propias) < 2:
        return None
    envian = de_prueba | _ayudas_de_prueba(arboles, de_prueba)
    textos, prefijos = _enviados(envian), _prefijos(programa)
    con_url_for = any(isinstance(n, ast.Call) and ast.unparse(n.func).endswith(DA_DIRECCION) for a in envian.values() for n in ast.walk(a))
    sin = [r for r in propias
           # sin el nombre de su blueprint (declarado en otro archivo) basta con que acabe en el de la función
           if not (con_url_for and any(x == r.nombre or not r.de_la_app and "." not in r.nombre and x.endswith("." + r.nombre) for x in textos))
           and not any(_pide(x, r.regla, set() if r.de_la_app else prefijos) for x in textos)]
    if len(sin) < 2 or len(sin) * 2 <= len(propias):
        return None
    reglas = sorted({r.regla for r in sin})
    return (f"Las pruebas no envían {len(sin)} de los {len(propias)} formularios o acciones que guardan ({', '.join(reglas[:6])}"
            f"{f' y {len(reglas) - 6} más' if len(reglas) > 6 else ''}): pueden pasar todas aunque desde la pantalla no se guarde nada. "
            "Escribe para cada uno una prueba que lo envíe con el cliente de pruebas (en Flask, app.test_client()), con los mismos campos que "
            "tiene el formulario, y compruebe que quedó guardado; no metas esos datos con SQL.")
