"""Lo que quien usa la web sufre y el recorrido solo anotaba como «raro», sin que nadie lo leyera: un enlace que da 405 y un formulario que el
navegador envía y la web rechaza.

m4325: «Ajustar» (a12) era un <a href> a una ruta que solo acepta POST, y la caja (r13) un <form> normal contra una ruta que lee
request.get_json(): 415 en cada envío. No se cuenta un rechazo de validación (400/422 con la propia página y su mensaje: el recorrido rellena datos
inventados), ni los 401/403, ni lo que puede estar manejando el JavaScript (entonces el navegador no enviaría lo mismo que el recorrido)."""
import functools
import html
import html.parser
import json
import re
import unicodedata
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
# onclick="return confirm('…')" solo pregunta: se envía lo mismo
SOLO_CONFIRMA = re.compile(r"""(?i)^\s*return\s+(?:window\.)?confirm\s*\(\s*(?:'[^'\\]*'|"[^"\\]*"|`[^`$\\]*`)\s*\)\s*;?\s*$""")
# Lo que a un botón sin campos no se le puede pedir: «Fecha: escribe una fecha válida.», «Falta Nota.», «Elige Mecánico.» (no «Falta el pago»)
PIDE_AL_BOTON = re.compile(r"[^:\d]{2,40}: (?i:escribe (?:un número|una fecha)(?: válida)?)\.?$"
                           r"|(?:Faltan?|Elige) (?!(?:el|la|los|las|un|una|unos|unas)\b)[A-ZÁÉÍÓÚÑ][^\d,.]{1,40}\.?$")
CREA_CAMPOS = re.compile(r"createElement\s*\(|innerHTML|insertAdjacentHTML|appendChild|cloneNode|\.(?:append|prepend)\s*\(|\.html\s*\(")
# m4331: el app.js de la base crea un buscador sin name; con eso ningún rechazo contaba en las apps hechas sobre ella.
NOMBRA_CAMPOS = re.compile(r"""(?i)\.name\s*=(?!=)|(?:setAttribute|attr|prop)\s*\(\s*["'`]name["'`]|\bname\s*=\s*\\?["'`$]|[{,]\s*["']?name["']?\s*:|cloneNode|formdata""")
CON_MARCA = re.compile(r"""(?i)(?<![\w.#-])(?:form|button)\[\s*(data-[\w-]+)[^\]]*\]""")  # form[data-venta] no son todos los formularios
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


def _sin_confirmar(atributos: dict) -> dict:
    return {k: v for k, v in atributos.items() if not (ATRIBUTO_JS.match(k) and SOLO_CONFIRMA.match(str(v)))}


def puede_ser_de_javascript(motivo: str, form: dict, accion: str, texto: str, codigo: str | None, nombres_enviados: list) -> bool:
    """¿Puede ser que el navegador no envíe este formulario como lo envió el recorrido? Ante la duda, sí."""
    atributos, campos = _sin_confirmar(form.get("atributos") or {}), [_sin_confirmar(c) for c in form["campos"]]
    if codigo is None or any(ATRIBUTO_JS.match(k) for k in atributos) or atributos.get("action", "").lower().startswith(("javascript:", "#")):
        return True
    if atributos.get("target", "").lower() not in ("", "_self", "_top", "_blank"):
        return True  # la respuesta va a un marco oculto: nadie la ve
    if motivo == "400" and CREA_CAMPOS.search(codigo) and NOMBRA_CAMPOS.search(codigo):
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
    marcas = {k for c in [atributos, *botones] for k in c}
    lo_nombra = (TODO_FORM.search(CON_MARCA.sub(lambda m: m[0] if m[1].lower() in marcas else "_otro_", codigo))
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


# Un «Falta X» o «X es obligatorio» cuando la prueba rellenó todo el formulario: la ruta pide algo que la pantalla no envía. m4331: dar de alta un
# empleado respondía «Falta puesto» (el formulario no tenía ese campo), volvía con el aviso y se daba por bueno. Los demás rechazos (repetido, sin
# stock, una fecha que no vale) siguen sin contar: el recorrido rellena datos inventados.
PIDE = r"(?:debes?|deben|tienes que|hay que) (?:de )?"  # «Debes completar…», «Debe seleccionar…»
FALTA_DATO = re.compile(
    r"(?i)^(?:por favor,? *)?(?:faltan? [^\d]{2,60}"
    rf"|(?:elige|elija|selecciona|seleccione|{PIDE}(?:elegir|seleccionar)) [^\d]{{2,60}}"
    r"|[^\d]{0,60}\b(?:es|son) (?:un |unos )?(?:campos? )?(?:obligatori[oa]s?|requerid[oa]s?)\b[^\d]{0,40}"
    rf"|(?:completa|complete|rellena|rellene|llena|llene|{PIDE}(?:completar|rellenar|llenar)) (?:todos )?(?:los |este )?campos?\b[^\d]{{0,40}}"
    r"|[^\d]{2,60}(?:,| y\b)[^\d]{2,40}\b(?:obligatori[oa]s|requerid[oa]s)[.!]*"  # «Nombre y puesto obligatorios»
    r"|(?:campos?|datos) obligatorios?(?: (?:incompletos?|vac[ií]os?|faltantes|sin (?:completar|rellenar|llenar)))?[.!]*"
    r"|missing [^\d]{2,60}|[^\d]{0,60}\b(?:is|are) required\b[^\d]{0,40})$")
DE_NEGOCIO = re.compile(r"(?i)\b(?:(?:in)?suficientes?|en caja|por (?:pagar|cobrar)|para (?:pagar|completar)|en stock|con (?:stock|saldo|existencias)|"
                        r"disponibles?|libres?|otr[oa]s?|distint[oa]s?|diferentes?|posterior|anterior|futur[oa]|mayor|menor|m[aá]s|"
                        # «Este campo es obligatorio» sí habla del formulario
                        r"es[ea](?! (?:campo|dato)\b)|est[ea](?! (?:campo|dato|informaci[oó]n)\b)|ya existe|ya est[aá]|cambi\w+|more|not enough|insufficient"
                        # reglas de fechas, horas y cantidades: «Elige una fecha a partir de mañana», «Selecciona al menos un producto»
                        r"|a partir|dentro|fuera|entre|despu[eé]s|antes|desde (?:el|la|las|los)|hasta|al menos|como m[ií]nimo|como m[aá]ximo|hoy|"
                        r"ma[nñ]ana|pasad[oa]s?|sin reservas?|ocupad[oa]s?|reservad[oa]s?|after|before|between|future|at least)\b"
                        r"|^faltan? (?:abrir|cerrar|aprobar|confirmar|pagar|cobrar|registrar|asignar|entregar|recibir|guardar|crear|a[nñ]adir|"
                        r"agregar|hacer|terminar|completar|validar|revisar|autorizar|configurar|iniciar)\b"
                        # permisos y sesión: «Es obligatorio abrir la caja», «Login is required»
                        r"|^(?:por favor,? *)?(?:es|son) (?:obligatori[oa]s?|requerid[oa]s?) (?:tener|contar|disponer|haber|abrir|cerrar|iniciar|"
                        r"registrar|pagar|cobrar)\b|\biniciar sesi[oó]n\b"
                        r"|\b(?:authentication|authorization|log ?in|sign ?in|approval|permissions?|privileges|rights)\b[^.]{0,30}\b(?:is|are) required\b")
# Lo que se gasta o se cobra no es un campo: «Falta efectivo», «Faltan ingredientes para preparar el plato». Solo en «Falta» y «Elige»:
# «El saldo inicial es obligatorio» y «Las existencias son obligatorias» sí lo son.
DE_RECURSOS = re.compile(
    rf"(?i)^(?:por favor,? *)?(?:(?:elige|elija|selecciona|seleccione|{PIDE}(?:elegir|seleccionar))\b.*\b(?:existencias|saldo|stock de)\b"
    r"|faltan? .*\b(?:existencias|saldo|stock(?! (?:m[ií]nimo|m[aá]ximo|inicial|actual)\b)|ingredientes|materias? primas?|materiales|insumos|"
    r"mercader[ií]as?|mercanc[ií]as?|efectivo|dinero|plata|fondos)\b"
    r"|faltan? (?!.*\b(?:datos|campos?|informaci[oó]n|formulario)\b).*\b(?:para|en)\b)")
# «… (el DNI solo admite números)», «… y debe tener diez dígitos»: además dice una regla, y la prueba escribe datos inventados
DE_FORMATO = re.compile(
    r"(?i)\b(?:correct(?:[oa]s?|amente|ly)?|incorrect\w*|(?:in)?v[aá]lid(?:[oa]s?)?|num[eé]ric(?:[oa]s?)?|d[ií]gitos|digits|caracteres|characters|"
    r"letras|letters|integer|solo|s[oó]lo|solamente|[uú]nicamente|only|positiv\w+|negativ\w+|coincid\w+|longer|shorter|greater|less than|"
    r"(?:en|con) n[uú]meros|(?:en|con) (?:el |un )?formato|formato (?:dd|yyyy|aaaa|hh)\w*|in [\w/-]+ format|(?:not|n't) match|"
    r"(?:debe[sn]?|deber[aá]n?|tiene[sn]? que|no puede[n]?) (?:de )?(?:ser|tener|contener|incluir|empezar|comenzar|terminar|llevar|medir)|"
    r"must (?:be|have|contain|include|start|end))\b")
CLASE_AVISO = r"(?:aviso|flash|alert|error|danger|mensaje|message|msg)"
# La clase puede ir sin comillas: <ul class=flashes>
MARCA_AVISO = (rf"""(?:\bclass\s*=\s*(?:["'][^"']*?{CLASE_AVISO}[^"']*["']|[^\s"'>]*?{CLASE_AVISO})"""
               r"""|\brole\s*=\s*(?:["']alert["']|alert(?![\w-])))""")
AVISO = re.compile(rf"""(?is)<(p|div|li|span|strong|section|aside)\b([^>]*?{MARCA_AVISO}[^>]*)>(.*?)</\1\s*>""")
# El patrón de la documentación de Flask: la clase la lleva la lista (<ul class=flashes>), no cada <li>.
LISTA = re.compile(rf"""(?is)<(ul|ol)\b([^>]*?{MARCA_AVISO}[^>]*)>(.*?)</\1\s*>""")
ELEMENTO = re.compile(r"(?is)<li\b([^>]*)>(.*?)</li\s*>")
ESCONDIDO = re.compile(r"""(?i)\bhidden\b|display\s*:\s*none|\bd-none\b""")


def _con_atributos(texto: str) -> list[tuple[str, str]]:
    """(atributos, texto sin etiquetas) de los avisos que la página enseña (flash, alertas y mensajes de error)."""
    limpio = re.sub(r"(?is)<!--.*?-->|<(script|style|template|button)\b.*?</\1\s*>", " ", texto)
    dichos = []
    hallados = [(m[2], m[3]) for m in AVISO.finditer(limpio)]
    hallados += [(f"{m[2]} {li[1]}", li[2]) for m in LISTA.finditer(limpio) for li in ELEMENTO.finditer(m[3])]
    for atributos, cuerpo in hallados:
        if not ESCONDIDO.search(atributos):
            dicho = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", cuerpo)).split())
            dichos.append((atributos, re.sub(r"(?i)^(?:(?:error|atenci[oó]n|aviso) *: *|[^\w¿¡]+)+", "", dicho)))
    return dichos


def _avisos(texto: str) -> list[str]:
    return [dicho for _, dicho in _con_atributos(texto)]


CLASE_BIEN = re.compile(r"(?i)\b(?:ok|success|exito|éxito)\b")
CLASE_INFO = re.compile(r"(?i)\binfo\b")
# «-- Seleccione un cliente --», «Elige...», «---»: la opción que pide elegir no es un dato, tenga el value que tenga (0, -1 o ninguno)
OPCION_PIDE = re.compile(r"(?i)^\W*(?:(?:seleccion[ae]\w*|elige|elija|elijan|elegir|escoge\w*|escoja\w*|choose|select)\b|$)")
HECHO = re.compile(r"(?i)\b(?:guardad|registrad|cread|agregad|a[nñ]adid|actualizad)[oa]s?\b|\bcorrectamente\b|\bcon [eé]xito\b|\b(?:saved|created)\b")


def _dio_por_hecho(fijos: set, texto: str) -> bool:
    """¿La respuesta trae además un aviso nuevo de que salió bien? Entonces lo otro es una nota de esa pantalla y no un rechazo."""
    return any(dicho not in fijos and not FALTA_DATO.match(dicho)
               and (CLASE_BIEN.search(atributos) or HECHO.search(dicho) and not re.search(r"(?i)\b(?:no|sin)\b", dicho))
               for atributos, dicho in _con_atributos(texto))


CLASE_MAL = re.compile(r"(?i)(?<![a-z])(?:errors?|errores|danger|peligro|invalid)(?![a-z])")
# «text-danger», «bg-danger»… son un color (una cuota en rojo, un saldo vencido), no la web rechazando
DE_COLOR = re.compile(r"(?i)(?<![\w-])(?:text|bg|text-bg|border|btn|btn-outline|badge|table|link)-danger(?![\w-])")


def rechazado(r, antes: str, estado: int, texto: str, destino: str) -> str | None:
    """Con qué contestó la web si no aceptó un envío: el mensaje de un 400/409/422, o un aviso nuevo pintado como error.
    No es un fallo (el recorrido rellena datos inventados): sirve para volver a intentarlo y para decir qué quedó sin probar."""
    if estado in (400, 409, 422):
        return next(iter(_avisos(texto)), f"respondió {estado}")[:120]
    if estado >= 400 or not estado:
        return None
    vistos = set(_avisos(antes))
    for atributos, dicho in _con_atributos(texto):
        if not dicho or dicho in vistos or not CLASE_MAL.search(DE_COLOR.sub(" ", atributos)):
            continue
        salida = r.salida
        _, _, otra = r.pedir(_sin_el_aviso(destino, dicho))  # un texto fijo de la página («Errores: 0») vuelve a salir
        r.salida = salida
        fijos = vistos | set(_avisos(otra))
        if dicho not in fijos and not _dio_por_hecho(fijos, texto):
            return dicho[:120]
    return None


SIN_PESO = frozenset({
    "falta", "faltan", "elige", "elija", "selecciona", "seleccione", "favor", "debe", "debes", "obligatorio",
    "obligatoria", "obligatorios", "obligatorias", "requerido", "requerida", "requeridos", "requeridas", "missing",
    "required", "elegir", "seleccionar", "completar", "rellenar", "llenar", "llena", "llene"})


def _puede_ser_el_vacio(dicho: str, texto: str, vacios: list) -> bool:
    """¿Puede el aviso estar hablando de un campo que la prueba dejó vacío? Ante la duda, sí."""
    def llano(t: str) -> str:
        return unicodedata.normalize("NFD", t.lower()).encode("ascii", "ignore").decode()

    palabras = [p.rstrip("s") for p in re.findall(r"[a-z]{4,}", llano(dicho)) if p not in SIN_PESO]
    if not palabras or "campo" in palabras:
        return True
    for nombre in vacios:
        m = re.search(rf"""(?i)\bname\s*=\s*["']{re.escape(nombre)}["']""", texto)
        desde = texto.rfind("<label", max(0, m.start() - 400), m.start()) if m else -1
        if desde < 0:
            return True  # sin etiqueta no se sabe cómo se llama en la pantalla
        cerca = llano(nombre + " " + re.sub(r"<[^>]*>?", " ", texto[desde:m.end() + 200].split("</select>")[0].split("</label>")[0]))
        if any(p in cerca for p in palabras):
            return True
    return False


PARAMETRO_AVISO = re.compile(r"(?i)^(?:error(?:es)?|err|msg|mensaje|message|aviso|alerta|flash|warning)$")


def _sin_el_aviso(destino: str, dicho: str) -> str:
    """La dirección de llegada sin lo que trae el aviso (?error=Falta+puesto, ?error=1): si no, volvería a salir y pasaría por texto fijo."""
    partes = urllib.parse.urlsplit(destino)
    quedan = []
    for par in partes.query.split("&"):
        nombre, _, valor = par.partition("=")
        if not (PARAMETRO_AVISO.match(urllib.parse.unquote_plus(nombre)) or dicho in " ".join(urllib.parse.unquote_plus(valor).split())):
            quedan.append(par)
    return urllib.parse.urlunsplit(partes._replace(query="&".join(quedan)))


def _era_por_el_valor(r, falta: str, ruta: str, final: str, accion: str, form: dict, datos: list, pagina) -> bool:
    """«Completa todos los campos» tras un int("Prueba") fallido: si el aviso puede hablar de un campo escrito y con cifras en vez de texto ya
    no sale, era el dato inventado y no un campo que falte."""
    libres = {c.get("name") for c in form["campos"] if c["tipo"] in ("text", "search", "tel", "textarea")}
    escritos = [k for k, v in datos if k in libres and v]
    if not escritos or not _puede_ser_el_vacio(falta, pagina.texto, escritos):
        return False
    cifras = [(k, "1000000000" if k in escritos else v) for k, v in datos]
    salida = r.salida
    _, _, nueva = r.pedir(ruta)
    _, _, otra = r.pedir(accion, _con_fichas(cifras, nueva), form["metodo"], desde=final)
    r.salida = salida
    return falta not in _avisos(otra)


CONTROL = re.compile(r"""(?is)<(?:input|select|textarea)\b(?:"[^"]*"|'[^']*'|[^'">])*>""")


def _vuelve_a_pintar(texto: str, nombres: set) -> bool:
    """¿La respuesta trae otra vez alguno de esos campos a la vista? El paso 2 de un asistente arrastra los datos en campos ocultos."""
    for etiqueta in CONTROL.findall(texto):
        nombre = re.search(r"""(?i)\sname\s*=\s*["']?([^"'\s>]+)""", etiqueta)
        if nombre and nombre[1] in nombres and not re.search(r"""(?i)\stype\s*=\s*["']?hidden\b""", etiqueta):
            return True
    return False


def _dice_que_falta(r, form: dict, datos: list, pagina, destino: str, estado: int, texto: str) -> str | None:
    """El aviso de dato que falta con el que la web contestó a este envío, o None."""
    if form["metodo"] != "post" or estado in (401, 403, 404, 405) or estado >= 500 or estado == 0:
        return None
    tipos = {c.get("name"): c["tipo"] for c in form["campos"]}
    visibles = [(k, v.strip()) for k, v in datos if tipos.get(k) not in ("hidden", "submit", "button", "image", "reset")]
    # sin nada que rellenar (un botón de cambiar de estado), «falta el pago» es del negocio; con algo vacío, puede que falte eso.
    # m4334: pero «Fecha: escribe una fecha válida.» le pide al botón un dato que no tiene dónde escribirse: «Entregar» nunca funcionaba
    boton = not visibles and all(v for k, v in datos if tipos.get(k) == "hidden")  # un oculto vacío lo puede llenar un script
    if not boton and not any(v for _, v in visibles):
        return None
    # Sin redirigir y sin volver a pintar el formulario es otra pantalla (una confirmación con sus notas): repetirlo daría de alta dos veces
    pintado = _vuelve_a_pintar(texto, {k for k, _ in visibles})
    if not getattr(r, "redirigido", True) and not pintado:
        return None
    # un <select> que solo traía «Seleccione…» (aún no hay clientes) se envía con su value="0": eso es no haber elegido
    pide = {(c.get("name"), (o["texto"] if o["valor"] is None else o["valor"]).strip())
            for c in form["campos"] if c["tipo"] == "select" for o in c.get("opciones", ()) if OPCION_PIDE.search(o["texto"])}
    vacios = [k for k, v in visibles if not v or (k, v) in pide]
    antes = set(_avisos(pagina.texto))
    for atributos, dicho in _con_atributos(texto):
        descartan = (DE_NEGOCIO, DE_RECURSOS) if boton else (DE_NEGOCIO, DE_RECURSOS, DE_FORMATO)
        if dicho in antes or not (PIDE_AL_BOTON if boton else FALTA_DATO).match(dicho) or any(p.search(dicho) for p in descartan):
            continue
        # Pintado como éxito, o como información en una pantalla que ya no pide esos datos, es el paso siguiente («Selecciona los productos»)
        if CLASE_BIEN.search(atributos) or CLASE_INFO.search(atributos) and not pintado:
            continue
        if "<datalist" in pagina.texto and re.match(rf"(?i)(?:por favor,? *)?(?:{PIDE})?(?:eli|eleg|selec)", dicho):  # de una lista que no se lee
            continue
        if vacios and _puede_ser_el_vacio(dicho, pagina.texto, vacios):
            continue
        salida = r.salida
        _, _, otra_vez = r.pedir(_sin_el_aviso(destino, dicho))  # un aviso de un solo uso ya no está; un texto fijo de la página, sí
        r.salida = salida
        fijos = antes | set(_avisos(otra_vez))
        if dicho not in fijos:
            return None if _dio_por_hecho(fijos, texto) else dicho
    return None


def de_formulario(r, que: str, ruta: str, final: str, accion: str, form: dict, datos: list, pagina, estado: int, texto: str,
                  destino: str = "") -> dict | None:
    """El error que sufre quien envía este formulario como lo envía el navegador, o None. r es el recorrido (pedir, salida, base, js_leidos)."""
    motivo, falta = que_paso(estado, texto), None
    if not motivo and destino and (falta := _dice_que_falta(r, form, datos, pagina, destino, estado, texto)):
        motivo = "boton" if all(c["tipo"] in ("hidden", "submit", "button", "image", "reset") for c in form["campos"]) else "falta"
    if not motivo or "Traceback (most recent call last)" in r.salida:  # una traza ya la cuenta el recorrido
        return None
    if motivo != "415" and _no_lo_deja_enviar(form["campos"], datos):
        return None
    codigo = codigo_de(pagina.texto, final, r.base, r.js_leidos)
    # «falta» se mira como un 400: lo que falta también puede ponerlo un script antes de enviar
    if puede_ser_de_javascript("400" if falta else motivo, form, accion, pagina.texto, codigo, [k for k, _ in datos]):
        return None
    # Se repite con la página recién abierta: la ficha CSRF puede cambiar en cada carga, y un aviso puede ser de un envío anterior cuya
    # página no llegó a enseñarlo (m4330: tras un 500, «Elige Mecánico.» salía en el formulario siguiente).
    if falta or (motivo == "400" and any(FICHA.search(k) for k, _ in datos)):
        salida = r.salida
        _, _, nueva = r.pedir(ruta)
        de_nuevo, _, otra = r.pedir(accion, _con_fichas(datos, nueva), form["metodo"], desde=final)
        r.salida = salida
        if (falta not in _avisos(otra)) if falta else (que_paso(de_nuevo, otra) != "400"):
            return None
        if falta and _era_por_el_valor(r, falta, ruta, final, accion, form, datos, pagina):
            return None
    pistas = {
        "falta": f"la web no guarda nada y contesta «{falta}» aunque la prueba rellenó todos los campos del formulario: la ruta exige un dato "
                 "que este formulario no envía (o lo lee con otro name). Añade al formulario el campo, con el mismo name que lee la ruta, o deja de "
                 "exigirlo",
        "boton": f"el botón nunca funciona: la web no guarda nada y contesta «{falta}», y este formulario no tiene ningún campo donde escribir "
                 "eso. En la ruta no leas del formulario un dato que el botón no envía (calcúlalo ahí), o añade el campo al formulario con el "
                 "mismo name",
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
