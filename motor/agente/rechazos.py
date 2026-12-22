"""Lo que quien usa la web sufre y el recorrido solo anotaba como «raro», sin que nadie lo leyera: un enlace que da 405 y un formulario que el
navegador envía y la web rechaza.

m4325: «Ajustar» (a12) era un <a href> a una ruta que solo acepta POST, y la caja (r13) un <form> normal contra una ruta que lee
request.get_json(): 415 en cada envío. No se cuenta un rechazo de validación (400/422 con la propia página y su mensaje: el recorrido rellena datos
inventados), ni los 401/403, ni lo que puede estar manejando el JavaScript (entonces el navegador no enviaría lo mismo que el recorrido)."""
import functools
import html.parser
import json
import re
import urllib.parse

SCRIPT = re.compile(r"(?is)<script\b([^>]*)>(.*?)</script\s*>")
SRC = re.compile(r"""(?i)\bsrc\s*=\s*["']?([^"'\s>]+)""")
# Librerías: sus selectores genéricos («form», «a») no dicen nada del proyecto; las que interceptan formularios se ven por sus atributos.
# Por el nombre entero del archivo: «momentos.js», «charts.js» o el «app.min.js» propio son del proyecto.
LIBRERIA_JS = re.compile(
    r"(?i)/(?:vendor|libs?|plugins|node_modules)/|/(?!(?:app|main|index|scripts?|custom|site|bundle)\.(?:min|bundle)\.js$)[^/]*\.(?:min|bundle)\.js$"
    r"|/(?:jquery(?:[.\-][^/]*)?|bootstrap(?:[.\-](?:bundle|min|esm|v?\d[\d.]*))*"
    r"|(?:popper|chart|moment|sweetalert2?|htmx|alpine(?:js)?|axios)(?:[.\-@](?:v?\d[\d.]*|min|bundle|umd|slim|esm|all|with-locales))*)\.js$")
INTERCEPTA = re.compile(r"preventDefault|return\s+false|onsubmit|\bfetch\s*\(|XMLHttpRequest|\$\.(?:ajax|post|get)|\baxios\b|\.submit\s*\(")
# JavaScript que trata a todos los formularios o botones de enviar (o a todos los enlaces) sin nombrar ninguno.
TODO_FORM = re.compile(
    r"""(?i)(?:querySelector(?:All)?|closest|matches|\$)\s*\(\s*(["'`])(?:(?!\1).)*?(?:(?<![\w.#-])(?:form|button)(?![\w-])|\[type\s*=\s*\\?["']?submit)(?:(?!\1).)*\1"""
    r"""|\.on\s*\(\s*["'`]click["'`]\s*,\s*["'`][^,\n]*?(?:(?<![\w.#-])button(?![\w-])|\[type\s*=\s*\\?["']?submit)"""
    r"""|getElementsByTagName\s*\(\s*["'`](?:form|button)|\bdocument\.forms\b"""
    r"""|(?:tagName|nodeName|localName)(?:\.to(?:lower|upper)case\(\))?\s*[!=]={1,2}\s*["'`](?:form|button)(?![\w-])"""
    r"""|(?:document|window|body|documentElement)\s*\.addEventListener\s*\(\s*["'`]submit|\.on\s*\(\s*["'`]submit|\.type\s*={2,3}\s*["'`]submit""")
TODO_ENLACE = re.compile(
    r"""(?:querySelector(?:All)?|closest|matches|\$)\s*\(\s*(["'`])(?:(?!\1).)*?(?<![\w.#-])a(?![\w-])(?:(?!\1).)*\1"""
    r"""|getElementsByTagName\s*\(\s*["'`]a["'`]|\bdocument\.links\b|\[\s*href"""
    r"""|(?:tagName|nodeName|localName)(?:\.to(?:Lower|Upper)Case\(\))?\s*[!=]={1,2}\s*["'`][Aa]["'`]"""
    r"""|\.on\s*\(\s*["'`]click["'`]\s*,\s*["'`][^,\n]*?(?<![\w.#-])a(?![\w-])|\.(?:attr|prop)\s*\(\s*["'`]href["'`]\s*\)"""
    r"""|(?:target|this|currentTarget)\.(?:href|pathname)\b|getAttribute\s*\(\s*["'`]href""")
ATRIBUTO_JS = re.compile(r"(?i)^(?:on|hx-|x-|v-|ng-|data-|wire:|@|:)")  # el formulario o el enlace lo toma una librería o un atributo on...
FICHA = re.compile(r"(?i)csrf|token|nonce")
CREA_CAMPOS = re.compile(r"createElement\s*\(|innerHTML|insertAdjacentHTML|appendChild|cloneNode|\.(?:append|prepend)\s*\(|\.html\s*\(")
POR_DEFECTO = "The browser (or proxy) sent a request that this server could not understand."
EVENTO = {e: re.compile(rf"""["'`]{e}["'`]|\bon{e}\s*=|\.{e}\s*\(\s*(?:async\b|function\b|\(|[\w$]+\s*=>)""") for e in ("submit", "click")}
FRENA = re.compile(r"preventDefault|return\s+false")
SIN_CIERRE = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"})


class _Envoltorios(html.parser.HTMLParser):
    """De cada <etiqueta> de la página, sus atributos y los elementos que la envuelven."""

    def __init__(self, etiqueta: str):
        super().__init__(convert_charrefs=True)
        self.etiqueta, self.abiertos, self.vistos = etiqueta, [], []

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == self.etiqueta:
            self.vistos.append((a, tuple(self.abiertos)))
        if tag not in SIN_CIERRE:
            self.abiertos.append((tag, a))

    def handle_endtag(self, tag):
        for i in range(len(self.abiertos) - 1, -1, -1):
            if self.abiertos[i][0] == tag:
                del self.abiertos[i:]
                break


@functools.lru_cache(maxsize=4)
def _envoltorios(texto: str, etiqueta: str) -> list:
    p = _Envoltorios(etiqueta)
    try:
        p.feed(texto)
    except Exception:  # HTML roto: lo leído hasta ahí vale
        pass
    return p.vistos


def _escucha_en(codigo: str, etiqueta: str, a: dict, evento: str) -> bool:
    """¿El código pone el listener de ese evento en este elemento: encadenado, por una variable o recorriendo la selección? Nombrarlo para otra
    cosa (querySelector('main').prepend(aviso)) no cuenta."""
    ids, clases = a.get("id", "").split(), a.get("class", "").split()
    tags = [] if etiqueta in ("html", "head", "body", "div", "span") else [etiqueta]
    nombres = [f"#{re.escape(i)}" for i in ids] + [rf"\.{re.escape(c)}" for c in clases] + [rf"(?<![\w.#-]){re.escape(t)}" for t in tags]
    sueltos = (("getElementById", ids), ("getElementsByClassName", clases), ("getElementsByTagName", tags))
    elige = [rf"""{f}\s*\(\s*["'`](?:{"|".join(map(re.escape, v))})["'`]""" for f, v in sueltos if v]
    if nombres:
        elige.append(rf"""(?:querySelector(?:All)?|\$|jQuery)\s*\(\s*["'`][^"'`\n]*?(?:{"|".join(nombres)})["'`]""")
    if not elige:
        return False
    elegido = rf"(?:{'|'.join(elige)})\s*\)(?:\[\d+\])?"
    pone = (rf"""\s*\??\.\s*(?:addEventListener\s*\(\s*["'`]{evento}["'`]|on{evento}\s*=|{evento}\s*\(\s*[^\s)]"""
            rf"""|on\s*\(\s*["'`]{evento}\b|forEach\s*\()""")
    variables = re.findall(rf"([\w$]+)\s*=\s*(?:document\s*\.\s*)?{elegido}", codigo)
    return any(re.search(p, codigo) for p in [elegido + pone, *(rf"(?<![\w$]){re.escape(v)}{pone}" for v in variables)])


def _lo_toma_un_contenedor(texto: str, etiqueta: str, buscados: list, codigo: str, evento: str) -> bool:
    """¿Escucha el submit o el click algo que envuelve al formulario o al enlace? (#lista.addEventListener('submit', ...)). Entonces el
    navegador no hace lo que hizo el recorrido."""
    escucha = bool(EVENTO[evento].search(codigo) and FRENA.search(codigo))
    atributo = rf"(?i)(?:@|x-on:|v-on:|\son){evento}\b"
    if not (escucha or re.search(atributo, texto)):
        return False
    for tag, a in (x for atributos, envuelven in _envoltorios(texto, etiqueta) if atributos in buscados for x in envuelven):
        if any(re.match(rf"(?i)(?:@|x-on:|v-on:|on){evento}\b", k) and (".prevent" in k or INTERCEPTA.search(f"{codigo}\n{v}")) for k, v in a.items()):
            return True
        if escucha and _escucha_en(codigo, tag, a, evento):
            return True
    return False


def codigo_de(texto: str, final: str, base: str, leidos: dict) -> str | None:
    """El JavaScript del proyecto en esta página (el escrito en ella y el del mismo origen, sin librerías). None si parte no se puede saber:
    un módulo, un import o un script propio que no se pudo leer."""
    trozos = []
    for atributos, cuerpo in SCRIPT.findall(texto):
        if re.search(r"""(?i)type\s*=\s*["']?(?:application/(?:ld\+)?json|text/template)""", atributos):
            continue
        if re.search(r"""(?i)type\s*=\s*["']?module""", atributos):
            return None
        src = SRC.search(atributos)
        if not src:
            trozos.append(cuerpo)
            continue
        url = urllib.parse.urljoin(final, src.group(1).strip()).split("#")[0]
        if not url.startswith(base) or LIBRERIA_JS.search(url.split("?")[0]):
            continue
        if not leidos.get(url):
            return None
        trozos.append(leidos[url])
    codigo = "\n".join(trozos)
    return None if re.search(r"""(?m)^\s*import\s+[\w{*"']""", codigo) else codigo


def _nombra(codigo: str, ids, clases) -> bool:
    """¿El JavaScript señala algún elemento con uno de esos id o clases?"""
    patrones = [rf"""["'`]#?{re.escape(i)}["'`]|#{re.escape(i)}(?![\w-])""" for i in ids if i]
    patrones += [rf"""["'`][^"'`\n]*\.{re.escape(c)}(?![\w-])|(?:getElementsByClassName|classList\.contains)\s*\(\s*["'`]{re.escape(c)}["'`]"""
                 for c in clases if c]
    return any(re.search(p, codigo) for p in patrones)


def enlace_suelto(anclas: list[dict], href: str, codigo: str | None, texto: str = "") -> bool:
    """¿Es un <a> corriente, que al pulsarlo abre su dirección con GET? False si algún JavaScript puede cambiar lo que hace."""
    suyas = [a for a in anclas if a.get("href") == href]
    if not suyas or codigo is None or TODO_ENLACE.search(codigo) or _lo_toma_un_contenedor(texto, "a", suyas, codigo, "click"):
        return False
    return not any(any(ATRIBUTO_JS.match(k) for k in a) or _nombra(codigo, [a.get("id", "")], a.get("class", "").split()) for a in suyas)


def apuntar_enlace(errores: list, forma: str, ruta: str, texto: str, desde: str) -> None:
    """Un enlace que responde 405, una vez por forma de ruta (/x?id=1 y /x?id=2 son el mismo botón)."""
    if any(e.get("enlace") == forma for e in errores):
        return
    errores.append({"que": f"pulsar el enlace «{texto}» de {desde} ({ruta})" if texto else f"pulsar el enlace a {ruta} de {desde}",
                    "estado": 405, "traza": "", "datos": "", "enlace": forma,
                    "pista": "la web responde 405: un enlace se abre con GET y esa ruta no lo acepta (solo POST, por ejemplo), así que ese botón nunca "
                             "funciona. Cambia el enlace por un <form method=\"post\" action=\"...\"> con su botón, o haz que la ruta acepte también GET "
                             "y muestre su formulario"})


def _error_en_json(estado: int, texto: str) -> str | None:
    """El JSON de error que el navegador dejaría en la pantalla, o None."""
    if not texto.lstrip().startswith("{"):
        return None
    try:
        d = json.loads(texto)
    except ValueError:
        return None
    if not isinstance(d, dict):
        return None
    falta = estado >= 400 and isinstance(d.get("detail"), list) and any(  # FastAPI: el formulario no manda un campo que la ruta exige
        isinstance(x, dict) and "missing" in str(x.get("type", "")) for x in d["detail"])
    if falta or d.get("error") or d.get("errors") or d.get("errores") or any(d.get(k) is False for k in ("success", "ok", "exito", "éxito")):
        return " ".join(texto.split())[:120]
    return None


def _pide_json(texto: str) -> bool:
    """El 422 de FastAPI cuando la ruta espera en el cuerpo un modelo de Pydantic y le llega un formulario: el fallo es de todo el cuerpo."""
    try:
        return any(x["loc"] == ["body"] and x["type"] in ("model_attributes_type", "dict_type", "model_type", "type_error.dict")
                   for x in json.loads(texto)["detail"])
    except (ValueError, KeyError, TypeError):
        return False


def que_paso(estado: int, texto: str) -> str | None:
    """"415", "400" (la página por defecto de Werkzeug: la web no manejó el caso), "json" (un error en JSON crudo) o None."""
    if estado in (401, 403, 404, 405) or estado >= 500 or estado == 0:  # permisos; y 404/405/5xx ya los cuenta el recorrido
        return None
    if estado == 415 or estado == 422 and _pide_json(texto):
        return "415"
    if _error_en_json(estado, texto):
        return "json"
    if estado == 400 and "<title>400 Bad Request</title>" in texto and "<h1>Bad Request</h1>" in texto and (
            POR_DEFECTO in texto or "CSRF" in texto):  # un abort(400, "Falta el nombre") trae su mensaje: es un rechazo, no un fallo
        return "400"
    return None


def puede_ser_de_javascript(motivo: str, form: dict, accion: str, texto: str, codigo: str | None, nombres_enviados: list) -> bool:
    """¿Puede ser que el navegador no envíe este formulario como lo envió el recorrido? Ante la duda, sí."""
    atributos, campos = form.get("atributos") or {}, form["campos"]
    if codigo is None or any(ATRIBUTO_JS.match(k) for k in atributos) or atributos.get("action", "").lower().startswith(("javascript:", "#")):
        return True
    if atributos.get("target", "").lower() not in ("", "_self", "_top", "_blank"):
        return True  # la respuesta va a un marco oculto: nadie la ve
    if motivo == "400" and CREA_CAMPOS.search(codigo):
        return True  # un script puede poner en la página el campo que la ruta echa en falta
    if re.search(r"(?i)\bhx-boost\b|\bdata-turbo|@hotwired|\bturbo(?:\.min)?\.js|\bunpoly", texto):
        return True
    limpio = re.sub(r"(?is)<!--.*?-->|<script\b.*?</script\s*>", " ", texto)
    if re.search(r"(?is)<template\b(?:(?!</template).)*<form\b|<form\b(?:(?!</form).)*<form\b", limpio):
        return True  # un formulario que copia un script, o anidado: el recorrido no lee lo mismo que el navegador
    envios = [c for c in campos if c["tipo"] in ("submit", "image")]
    if not envios or any(c["tipo"] == "image" for c in envios):
        return True  # sin botón de enviar lo envía un script
    if _lo_toma_un_contenedor(texto, "form", [atributos], codigo, "submit"):
        return True
    botones = [c for c in campos if c["tipo"] in ("submit", "button")]
    if any(k in ("formaction", "formmethod", "formenctype") or ATRIBUTO_JS.match(k) for c in botones for k in c):
        return True
    ident = atributos.get("id", "")
    if ident and re.search(rf"""(?i)\sform\s*=\s*["']?{re.escape(ident)}["'\s/>]""", texto):
        return True  # campos o botones fuera del formulario
    if motivo == "400" and any(c.get("name") and c.get("name") not in nombres_enviados for c in envios):
        return True  # el navegador manda el nombre del botón pulsado; el recorrido no lo mandó
    camino = re.sub(r"/\d+(?=/|$).*", "", urllib.parse.urlsplit(accion).path.rstrip("/"))
    ocultos = [c for c in campos if c["tipo"] == "hidden" or "readonly" in c or "disabled" in c]  # los que un script rellena antes de enviar
    nombre = atributos.get("name", "")
    lo_nombra = (TODO_FORM.search(codigo)
                 or _nombra(codigo, [ident] + [c.get("id", "") for c in botones + ocultos] + [c.get("name", "") for c in ocultos],
                            atributos.get("class", "").split() + [k for c in botones for k in c.get("class", "").split()])
                 or camino and re.search(rf"""["'`]{re.escape(camino)}(?![\w-])""", codigo)
                 or nombre and re.search(rf"""forms\s*(?:\.|\[\s*["'`]){re.escape(nombre)}|document\.{re.escape(nombre)}\b|name\s*=\s*\\?["']?{re.escape(nombre)}""",
                                         codigo))
    # un 415 es la codificación: solo lo cambia un script que intercepte el envío; un 400 puede evitarlo uno que solo rellene un campo
    return bool(lo_nombra) and (motivo != "415" or bool(INTERCEPTA.search(codigo)))


def _con_fichas(datos: list, pagina_nueva: str) -> list:
    """Los mismos datos con la ficha CSRF de la página recién abierta."""
    nuevas = []
    for k, v in datos:
        if FICHA.search(k):
            etiqueta = re.search(rf"""(?i)<input\b[^>]*\bname\s*=\s*["']{re.escape(k)}["'][^>]*>""", pagina_nueva)
            valor = etiqueta and re.search(r"""(?i)\bvalue\s*=\s*["']([^"']*)["']""", etiqueta[0])
            v = valor[1] if valor else v
        nuevas.append((k, v))
    return nuevas


def _no_lo_deja_enviar(campos: list, datos: list) -> bool:
    """¿Algún dato inventado incumple lo que el campo exige en el propio navegador (pattern, minlength, max)? Entonces no llega al servidor."""
    enviados = dict(datos)
    for c in campos:
        v = enviados.get(c.get("name"))
        if not v:
            continue
        if c["tipo"] in ("date", "time", "datetime-local", "month") and c.get("max") and v > c["max"]:
            return True
        if c["tipo"] not in ("text", "search", "url", "tel", "email", "password", "textarea"):
            continue
        largo = {k: int(c[k]) for k in ("minlength", "maxlength") if c.get(k, "").isdigit()}
        if not largo.get("minlength", 0) <= len(v) <= largo.get("maxlength", len(v)):
            return True
        if c["tipo"] != "textarea" and c.get("pattern"):
            try:
                if not re.fullmatch(c["pattern"], v):
                    return True
            except Exception:  # una expresión que solo entiende el navegador: no se sabe
                return True
    return False


def de_formulario(r, que: str, ruta: str, final: str, accion: str, form: dict, datos: list, pagina, estado: int, texto: str) -> dict | None:
    """El error que sufre quien envía este formulario como lo envía el navegador, o None. r es el recorrido (pedir, salida, base, js_leidos)."""
    motivo = que_paso(estado, texto)
    if not motivo or "Traceback (most recent call last)" in r.salida:  # una traza ya la cuenta el recorrido
        return None
    if motivo != "415" and _no_lo_deja_enviar(form["campos"], datos):
        return None
    codigo = codigo_de(pagina.texto, final, r.base, r.js_leidos)
    if puede_ser_de_javascript(motivo, form, accion, pagina.texto, codigo, [k for k, _ in datos]):
        return None
    if motivo == "400" and any(FICHA.search(k) for k, _ in datos):  # una ficha que cambia en cada carga: se repite con la página recién abierta
        salida = r.salida
        _, _, nueva = r.pedir(ruta)
        de_nuevo, _, otra = r.pedir(accion, _con_fichas(datos, nueva), form["metodo"])
        r.salida = salida
        if que_paso(de_nuevo, otra) != "400":
            return None
    pistas = {
        "422": "la web responde 422: la ruta espera JSON en el cuerpo (un modelo de Pydantic), pero este formulario envía campos normales, como hace "
               "el navegador, y nunca funciona. En la ruta recibe cada campo con Form(...) (o envía el formulario desde un script con fetch en JSON y "
               "preventDefault)",
        "415": "la web responde 415: la ruta lee JSON (request.get_json() o request.json), pero este formulario envía campos normales, como hace el "
               "navegador, y nunca funciona. En la ruta usa request.form (o envía el formulario desde un script con fetch en JSON y preventDefault)",
        "400": "la web responde 400 «Bad Request» con la página por defecto: la ruta exige algo que el formulario no envía (p. ej. request.form['x'] "
               "con otro name) o lo rechaza sin decir por qué. Usa en la ruta los mismos name del formulario y, si un dato no vale, vuelve a la "
               "pantalla con un mensaje",
        "json": f"en la pantalla queda el JSON de error «{_error_en_json(estado, texto)}»: el formulario se envía sin JavaScript y eso es lo que ve "
                "quien lo usa. La ruta debe volver a una página con el mensaje (flash y redirect, o render_template), o un script debe enviar el "
                "formulario con fetch y mostrarlo",
    }
    enviado = ", ".join(f"{k}={v}" for k, v in datos[:8] if not FICHA.search(k))
    return {"que": que, "estado": estado, "traza": "", "datos": enviado, "pista": pistas["422" if motivo == "415" and estado == 422 else motivo]}
