"""Pantallas que la app tiene y a las que nada lleva: abren escribiendo la dirección, pero desde el inicio no hay enlace.

m4335: recién instalada, no había forma de llegar a los clientes, las órdenes ni los servicios del taller, y verificar no lo vio.
No depende de los datos: solo se siguen enlaces sin número de ficha, que son los que ve quien estrena el programa. Ante la duda
(app demasiado grande, direcciones armadas en JavaScript) no se acusa a nadie."""
import ast
import re
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path

from .datos_sin_alta import es_prueba
from .proyecto import archivos
from .sin_pantalla import OPACO, Ruta, de_la_base, rutas_de

MAX_PAGINAS = 120
MAX_SEGUNDOS = 30
MAX_NOMBRADAS = 8
# No llevan enlace a propósito: se usan antes de tener sesión, o las llama otro programa.
A_PROPOSITO = re.compile(r"(?i)(?:^|/)(?:log-?in|entrar|log-?out|salir|registro|registrar(?:se)?|sign-?(?:up|in|out)|"
                         r"(?:recuperar|olvid|forgot|reset|restablecer)[\w-]*|api|health\w*|ping|static)(?=/|$)")
CON_NUMERO = re.compile(r"/\d+(?=/|$)")
EXTIENDE = re.compile(r"""\{%-?\s*extends\s+["']([^"']+)["']""")
INCLUYE = re.compile(r"""\{%-?\s*(?:include|import|from)\s+["']([^"']+)["']""")
POR_NOMBRE = re.compile(r"""\burl_for\(\s*["']([\w.]+)["']""")
ENTRE_COMILLAS = re.compile(r"""["'`](/[^"'`?#\s{}<>]*)(?=["'`?#])""")


def _sola(ruta: str) -> str:
    """La dirección sin consulta ni barra final: /clientes/?q=a y /clientes son la misma pantalla."""
    return ruta.split("?")[0].rstrip("/") or "/"


def _en_el_marco(raiz: Path) -> tuple[set[str], set[str]]:
    """(nombres, direcciones) que enlaza la plantilla de la que heredan las demás: es el menú, aunque a este rol no se lo enseñe."""
    textos = {p.as_posix(): p.read_text(encoding="utf-8", errors="replace") for p in archivos(raiz, ".html", ".jinja", ".j2")}

    def las_de(nombre: str) -> list[str]:
        return [ruta for ruta in textos if ruta.endswith("/" + nombre)]

    heredadas = {ruta for t in textos.values() for n in EXTIENDE.findall(t) for ruta in las_de(n)}
    cola, marco = deque(r for r in heredadas if not EXTIENDE.search(textos[r])), set()
    while cola:
        ruta = cola.popleft()
        if ruta not in marco:
            marco.add(ruta)
            cola.extend(r for n in INCLUYE.findall(textos[ruta]) for r in las_de(n))
    junto = "\n".join(textos[r] for r in sorted(marco))
    return set(POR_NOMBRE.findall(junto)), {_sola(r) for r in ENTRE_COMILLAS.findall(junto)}


def _en_menus(arboles: dict[Path, ast.AST]) -> set[str]:
    """Los textos que se meten en una lista o diccionario llamado MENU: el de cada rol sale de ahí."""
    res = set()
    for arbol in arboles.values():
        for n in ast.walk(arbol):
            if isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                destinos, valores = n.targets if isinstance(n, ast.Assign) else [n.target], [n.value]
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("append", "extend", "insert"):
                destinos, valores = [n.func.value], n.args
            else:
                continue
            if any("MENU" in ast.unparse(d).upper() for d in destinos):
                res |= {x.value for v in valores if v is not None for x in ast.walk(v) if isinstance(x, ast.Constant) and isinstance(x.value, str)}
    return res


def _adonde_vuelve(accion: str, envios: list[Ruta], direccion_de: dict[str, str]) -> list[str]:
    """Las direcciones a las que redirige la ruta que recibe este formulario («Guardado» -> la lista)."""
    res = []
    for r in envios:
        if _sola(r.regla) != accion:
            continue
        for n in ast.walk(r.funcion):
            if not (isinstance(n, ast.Call) and ast.unparse(n.func).lower().endswith(("redirect", "redirectresponse")) and (n.args or n.keywords)):
                continue
            destino = n.args[0] if n.args else n.keywords[0].value
            if isinstance(destino, ast.Constant) and isinstance(destino.value, str):
                res.append(destino.value)
            elif isinstance(destino, ast.Call) and ast.unparse(destino.func).endswith("url_for") and destino.args \
                    and isinstance(destino.args[0], ast.Constant) and isinstance(destino.args[0].value, str):
                nombre = destino.args[0].value
                if nombre.startswith(".") and "." in r.nombre:
                    nombre = r.nombre.rsplit(".", 1)[0] + nombre
                res += [direccion_de[nombre]] if nombre in direccion_de else []
    return res


def sin_enlace(web, raiz: Path, es_entrar: Callable[[dict], bool]) -> str | None:
    """La frase del informe si hay pantallas propias a las que no se llega. web: el _Recorrido que ya entró como administrador."""
    raiz = raiz.resolve()
    arboles = {}
    for p in archivos(raiz, ".py"):
        if es_prueba(p, raiz):
            continue
        try:
            arboles[p] = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError, ValueError):
            continue
    envios, lecturas, leidas = rutas_de(arboles), rutas_de(arboles, lecturas=True), {}
    nombres, direcciones = _en_el_marco(raiz)
    del_menu = _en_menus(arboles)
    candidatas = {}
    for r in [*lecturas, *envios]:
        sola = _sola(r.regla)
        if not r.regla.startswith("/") or "<" in r.regla or "{" in r.regla or A_PROPOSITO.search(sola) or not web.dentro(sola, web.base):
            continue
        if r.nombre in nombres or sola in direcciones or r.nombre in del_menu or r.regla in del_menu or de_la_base(raiz, r, leidas):
            continue
        candidatas[sola] = r
    if not candidatas:
        return None
    direccion_de = {r.nombre: r.regla for r in [*lecturas, *envios] if "<" not in r.regla and "{" not in r.regla}

    cola, vistas, plazo = deque(["/", web.aterrizaje or "/"]), set(), time.time() + MAX_SEGUNDOS
    while cola:
        ruta = cola.popleft()
        if _sola(ruta) in vistas:
            continue
        if len(vistas) >= MAX_PAGINAS or time.time() > plazo:
            return None  # sin haberlo visto todo no se puede decir que algo no tiene enlace
        vistas.add(_sola(ruta))
        estado, final, texto = web.pedir(ruta)
        vistas.add(_sola(web.dentro(final, final) or ruta))
        if not 0 < estado < 400:
            continue
        pagina = web._leer(texto)
        todo = "\n".join([texto, *web._codigo_js(texto, final)])
        if OPACO.search(todo):
            return None  # direcciones armadas al vuelo: no se sabe a dónde llevan
        sigue = [*pagina.enlaces, *(r for r in ENTRE_COMILLAS.findall(todo) if _sola(r) in candidatas)]
        for f in pagina.formularios:
            accion = web.dentro(f["accion"] or final, final)
            if not accion:
                continue
            if f["metodo"] == "get":
                sigue.append(accion)
            else:
                sigue += _adonde_vuelve(_sola(accion), envios, direccion_de)
        for href in sigue:
            nueva = web.dentro(href, final)
            if nueva and _sola(nueva) not in vistas and not CON_NUMERO.search(_sola(nueva)):
                cola.append(nueva)

    sueltas = []
    for sola in sorted(set(candidatas) - vistas):
        estado, final, texto = web.pedir(sola)
        # que de verdad sea una pantalla que este usuario abre: no datos, ni un trozo suelto, ni la de entrar
        if estado == 200 and _sola(web.dentro(final, final) or "") == sola and re.search(r"(?i)<(?:!doctype|html|body|form|table)\b", texto) \
                and not any(es_entrar(f) for f in web._leer(texto).formularios):
            sueltas.append(sola)
    if not sueltas:
        return None
    de_mas = f" y {len(sueltas) - MAX_NOMBRADAS} más" if len(sueltas) > MAX_NOMBRADAS else ""
    como = (' (en esta app el menú sale de app.config["MENU"]: en registrar(app) añade '
            'app.config["MENU"].append(("Texto", "tema.lista", ("admin", "gerente"))))') if del_menu else ""
    return (f"desde el inicio, entrando como administrador, ningún enlace lleva a {', '.join(sueltas[:MAX_NOMBRADAS])}{de_mas}. "
            f"Solo abren escribiendo la dirección, así que quien use el programa no las encuentra: pon un enlace en el menú{como}")
