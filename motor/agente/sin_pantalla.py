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
from .proyecto import relativa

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
