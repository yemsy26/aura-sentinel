"""Abrir «editar», no tocar nada y darle a Guardar no puede estropear lo que había (m4325, R3).

El caso: en la panadería, guardar sin cambios un producto, un ingrediente o un cliente lo daba de baja: el servidor hacía
`activo = 1 if request.form.get("activo") else 0` y el formulario no traía ese campo. Las pruebas pasaban y las páginas
abrían bien. Aquí se envía exactamente lo que enviaría el navegador y se compara la fila antes y después; la base se deja
como estaba. Ante la duda (campos que rellena o envía JavaScript, no se sabe qué fila es) no se dice nada.
"""
from __future__ import annotations

import contextlib
import json
import re
import sqlite3
import time
import urllib.parse
from collections import deque
from pathlib import Path

from .datos_sin_alta import es_prueba
from .proyecto import archivos, relativa
from .recorrido_web import LOGIN_RUTA, NO_TOCAR, SCRIPT_CUERPO, SCRIPT_SRC, Pagina, es_entrar, forma_de_ruta

EDITA = re.compile(r"(?i)(?:^|[/_-])(?:editar|edit|modificar|actualizar|update)(?=[/_?.-]|$)")
IDENT = re.compile(r"(?:/|[?&]id=)(\d+)(?=[/?&]|$)")
ACTIVO = re.compile(r"(?i)^(?:es_|esta_|is_)?(?:activ[oa]|active|habilitad[oa]|enabled|vigente|visible)$")
# Lo que cambia con razón al guardar: la fecha de modificación, los intentos fallidos, una aprobación que hay que repetir...
IGNORA = re.compile(r"(?i)modific|actualiz|updat|(?<!cr)edit(?!orial)|_at$|ultim|last(?!_?name)|token|csrf|sesion|session|intent|attempt|"
                    r"bloque|lock|reset|aprob|revis|rechaz|verific|confirm|publicad|elimin|delet|(?:^|_)baja|cache|version")
CLAVE = re.compile(r"(?i)^(?:password|passwd|contrase[nñ]a|clave|pass|pwd)(?:_?hash)?$|^(?:hash_?(?:password|clave)|pw_hash)$")
CIFRADA = re.compile(r"^(?:pbkdf2:|scrypt:|\$2[aby]\$|\$argon2|[0-9a-f]{32,}$)")
# JavaScript que pone valores o campos (lo que se ve no es lo del HTML) o que envía él el formulario
RELLENA = re.compile(r"\.(?:value|checked|selected|selectedIndex|defaultValue|valueAsDate|valueAsNumber)\s*=(?!=)|\.val\(\s*[^)\s]|"
                     r"""\.attr\(\s*["'](?:value|checked|selected)["']\s*,|\.prop\(|setAttribute\(|createElement\(|\.append(?:Child)?\(""")
# JavaScript que puede llenar un desplegable, o construir campos, sin tocar .value
LLENA_LISTAS = re.compile(r"\.innerHTML\s*\+?=|insertAdjacentHTML|new\s+Option\b|\.html\(\s*[^)\s]|\.replaceChildren\(|\.options\b|"
                          r"insertBefore\(|cloneNode\(")
SELECTOR = re.compile(r"""(?:querySelector(?:All)?|getElementsBy(?:ClassName|TagName)|\$|jQuery)\s*\(\s*(["'`])(.*?)\1""")
GENERICO = re.compile(r"(?<![\w.#-])(?:input|select|textarea)(?![\w-])|\[type\b")
# datos del servidor metidos en el JavaScript (o que él pide): las filas de detalle las puede pintar él
DATOS_JS = re.compile(r"""\[\s*[\[{]|JSON\.|\bfetch\s*\(|XMLHttpRequest|\$\.(?:get|getJSON|ajax|post)\b|\baxios\b|\b\w+\(\s*\d+\s*,\s*[\d"']""")
MARCA_JS = re.compile(r"""\.(?:checked|selected)\s*=(?!=)|\.(?:prop|attr)\(\s*["'](?:checked|selected)["']\s*,|\.val\(\s*\[""")
# filas que se borran solas al guardar con razón
PASAJERA = re.compile(r"(?i)sesion|session|token|(?:^|_)logs?(?:_|$)|cache|temp|tmp|intent|alert|aviso|notif|pendient|carrito|borrador|"
                      r"bloque|reset|verific")
PIDE = re.compile(r"\bfetch\s*\(|XMLHttpRequest|\$\.(?:ajax|post)\b|new\s+FormData|\baxios\b")
FRENA = re.compile(r"preventDefault|onsubmit|return\s+false")
DE_OTROS = re.compile(r"(?i)\.min\.js|vendor|bootstrap|jquery|chart|htmx|alpine")
OTRO_ENVIO = re.compile(r"""(?i)\s(?:hx-(?:post|put|patch)|x-model|v-model|ng-model|x-bind:|:value|:checked|form\s*=\s*["'])|"""
                        r"""<fieldset[^>]*\bdisabled|<template\b""")
MANEJADOR = re.compile(r"""(?is)\son\w+\s*=\s*(?:"([^"]*)"|'([^']*)')""")
SEGUNDOS = 30
# Lo que el navegador deja en blanco si el value no tiene la forma que pide el tipo
FORMA = {"date": r"\d{4}-\d\d-\d\d", "month": r"\d{4}-\d\d", "week": r"\d{4}-W\d\d", "time": r"\d\d:\d\d(:\d\d(\.\d+)?)?",
         "datetime-local": r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d(\.\d+)?)?", "number": r"-?(\d+(\.\d+)?|\.\d+)([eE][-+]?\d+)?"}
BASES = (".db", ".sqlite", ".sqlite3")


class _Formularios(Pagina):
    """Como Pagina, y además lo que lleva escrito dentro cada <textarea>."""

    def __init__(self):
        super().__init__()
        self._area = None

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag == "textarea" and self._form is not None:
            self._area = self._form["campos"][-1]

    def handle_data(self, data):
        super().handle_data(data)
        if self._area is not None:
            self._area["texto"] = self._area.get("texto", "") + data

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == "textarea":
            self._area = None
        elif tag == "select":  # <option> sin cerrar: lo que venga detrás no es suyo
            self._opcion = None


def lo_que_envia(form: dict) -> list[tuple[str, str]] | None:
    """Exactamente lo que manda el navegador al darle a Guardar sin tocar nada; None si no dejaría enviarlo."""
    datos, botones, radios, marcados = [], [], set(), set()
    for c in form["campos"]:
        tipo, nombre = c["tipo"], c.get("name")
        if "disabled" in c or tipo in ("button", "reset"):
            continue
        if tipo in ("submit", "image"):
            botones.append(c)
            continue
        if not nombre:
            continue
        if tipo == "file":
            if "required" in c:
                return None
            continue  # sin elegir archivo el servidor no recibe ninguno: un editar con foto no se probaba nunca
        if tipo in ("checkbox", "radio"):
            if tipo == "radio" and "required" in c:
                radios.add(nombre)
            if "checked" not in c:
                if tipo == "checkbox" and "required" in c:
                    return None
                continue
            marcados.add(nombre)
            valores = [c.get("value", "on")]
        elif tipo == "select":
            puestas = [o for o in c["opciones"] if o["seleccionada"]]
            if "multiple" not in c:  # sin ninguna marcada, el navegador enseña y envía la primera
                puestas = puestas[-1:] or [o for o in c["opciones"] if not o["desactivada"]][:1]
            valores = [" ".join(o["texto"].split()) if o["valor"] is None else o["valor"] for o in puestas if not o["desactivada"]]
        elif tipo == "textarea":
            valores = [re.sub(r"\r?\n", "\r\n", re.sub(r"^\r?\n", "", c.get("texto", "")))]
        else:
            valor = re.sub(r"[\r\n]", "", c.get("value", ""))
            valores = [valor if tipo not in FORMA or re.fullmatch(FORMA[tipo], valor) else ""]
        if "required" in c and tipo != "hidden" and not any(valores):
            return None
        datos += [(nombre, v) for v in valores]
    if radios - marcados or not botones:  # sin botón de enviar lo manda JavaScript
        return None
    boton = next((b for b in botones if re.search(r"(?i)guardar|save|actualizar|update|grabar", f"{b.get('texto', '')} {b.get('value', '')}")),
                 botones[0])
    if "formaction" in boton or NO_TOCAR.search(f"{boton.get('name', '')} {boton.get('value', '')} {boton.get('texto', '')}"):
        return None
    return datos + ([(boton["name"], boton.get("value", ""))] if boton.get("name") else [])


def _guiones(s, texto: str, final: str) -> str:
    """El JavaScript propio de la página y sus onsubmit/onclick (el de las librerías no cuenta)."""
    trozos = [c for _, c in SCRIPT_CUERPO.findall(texto)] + [a or b for a, b in MANEJADOR.findall(texto)]
    for src in SCRIPT_SRC.findall(texto):
        url = urllib.parse.urljoin(final, src.strip())
        if url.startswith(s.base) and not DE_OTROS.search(url):
            estado, _, js = s.pedir(url)
            trozos.append(js if estado == 200 else "")
    return "\n".join(trozos)


def _nombrado(nombre: str, js: str) -> bool:
    return bool(nombre and re.search(rf"(?<![\w-]){re.escape(nombre.split('[')[0])}(?![\w-])", js))


def _copiar(de: sqlite3.Connection, a: sqlite3.Connection, espera: float = 5) -> None:
    """backup() con tope: si la app deja la base cerrada (una escritura sin confirmar, un cursor a medias) reintenta sin fin."""
    fin = time.time() + espera

    def seguir(*_):
        if time.time() > fin:
            raise sqlite3.OperationalError("la base sigue cerrada")

    de.backup(a, progress=seguir, sleep=0.1)


def _marca(con: sqlite3.Connection) -> int:
    """Cambia cuando otra conexión confirma algo: sin volcar la base entera, y vale aunque haya texto que no sea UTF-8."""
    return con.execute("PRAGMA data_version").fetchone()[0]


def _es_sqlite(ruta: Path) -> bool:
    try:
        with ruta.open("rb") as f:
            return f.read(16) == b"SQLite format 3\0"
    except OSError:
        return False


def _fila(con: sqlite3.Connection, tabla: str, ident: int) -> dict | None:
    clave = [c[1] for c in con.execute(f'PRAGMA table_info("{tabla}")') if c[5]]
    if len(clave) != 1:
        return None
    cur = con.execute(f'SELECT * FROM "{tabla}" WHERE "{clave[0]}" = ?', (ident,))
    fila = cur.fetchone()
    return dict(zip([d[0] for d in cur.description], fila)) if fila else None


def _tablas(con: sqlite3.Connection) -> dict[str, int]:
    nombres = [n for (n,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    return {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in nombres}


def _igual(guardado, escrito: str) -> bool:
    if isinstance(guardado, (int, float)):
        try:
            return float(escrito) == guardado
        except ValueError:
            return False
    return guardado == escrito


def _que_fila(copias: dict, visibles: list, ident: int, accion: str) -> tuple | None:
    """(base, tabla, fila) que el formulario está editando: la del id cuyos textos salen ya escritos; None si no queda claro."""
    halladas = []
    for base, con in copias.items():
        for tabla in _tablas(con):
            fila = _fila(con, tabla, ident)
            if not fila:
                continue
            letras = sum(1 for _, v in visibles if len(v.strip()) > 1 and re.search(r"[^\W\d_]", v) and v in fila.values())
            if letras:
                puntos = letras + sum(1 for n, v in visibles if n in fila and _igual(fila[n], v))
                halladas.append((puntos + 2 * (tabla.lower().rstrip("s") in accion.lower()), base, tabla, fila))
    halladas.sort(key=lambda h: -h[0])
    if not halladas or (len(halladas) > 1 and halladas[0][0] == halladas[1][0]):
        return None
    return halladas[0][1:]


def _alcanza(form: dict, js: str) -> bool:
    """El JavaScript llega a los campos sin nombrarlos: por su clase, su data-*, su etiqueta o recorriendo el formulario."""
    marcas = {m for c in form["campos"] if c["tipo"] not in ("submit", "hidden")
              for m in [*(c.get("class") or "").split(), *(k for k in c if k.startswith("data-"))]}
    return ".elements" in js or any(GENERICO.search(s) or any(_nombrado(m, s) for m in marcas) for _, s in SELECTOR.findall(js))


def _de_javascript(col: str, campo: dict, form: dict, js: str) -> bool:
    """El JavaScript construye ese campo, o le pone las opciones (o el texto) sin tocar .value."""
    if re.search(rf"""<(?:input|select|textarea)\b[^<>]*?\bname=\\?["']?{re.escape(col)}(?![\w-])""", js):
        return True
    if campo.get("tipo") not in ("select", "textarea") or not LLENA_LISTAS.search(js):
        return False
    vacia = campo["tipo"] == "select" and not any(o["valor"] != "" for o in campo["opciones"])
    return vacia or _nombrado(campo.get("name"), js) or _nombrado(campo.get("id"), js) or _alcanza(form, js)


def _no_sale(form: dict, col: str, a, d, datos: list) -> bool:
    """El campo está pero no enseña lo guardado: va vacío, o no hay opción marcada siendo lo guardado una de ellas."""
    suyos = [c for c in form["campos"] if c.get("name") == col]
    campo, enviado = suyos[-1], [v for n, v in datos if n == col]
    if enviado == [""]:
        return a not in (None, "", 0)
    if campo["tipo"] == "radio":
        return not any("checked" in c for c in suyos) and any(_igual(a, c.get("value", "on")) for c in suyos)
    if campo["tipo"] != "select" or "multiple" in campo or any(o["seleccionada"] for o in campo["opciones"]):
        return False
    return bool(enviado) and _igual(d, enviado[0]) and any(
        _igual(a, " ".join(o["texto"].split()) if o["valor"] is None else o["valor"]) for o in campo["opciones"])


def _escritas(con: sqlite3.Connection, tabla: str, columna: str, ident: int, js: str) -> bool:
    """Cada una de esas filas tiene algún texto suyo escrito en el JavaScript: las pinta él."""
    filas = con.execute(f'SELECT * FROM "{tabla}" WHERE "{columna}" = ?', (ident,)).fetchall()
    return all(any(isinstance(v, str) and len(v) > 1 and (json.dumps(v) in js or f"'{v}'" in js or f'"{v}"' in js) for v in fila)
               for fila in filas)


def _hijas(copia: sqlite3.Connection, viva: sqlite3.Connection, tabla: str, ident: int, js: str) -> list[tuple]:
    """Filas de otras tablas que cuelgan de la editada (por su <tabla>_id) y que guardar borra."""
    nombres = {tabla.lower(), tabla.lower().removesuffix("s"), tabla.lower().removesuffix("es")}
    suyas = {f"{n}_id" for n in nombres} | {f"id_{n}" for n in nombres}
    borradas = []
    for otra in _tablas(copia):
        if otra == tabla or PASAJERA.search(otra):
            continue
        for columna in [c[1] for c in copia.execute(f'PRAGMA table_info("{otra}")') if c[1].lower() in suyas]:
            sql = f'SELECT COUNT(*) FROM "{otra}" WHERE "{columna}" = ?'
            antes, ahora = (con.execute(sql, (ident,)).fetchone()[0] for con in (copia, viva))
            if ahora < antes and not (js and _escritas(copia, otra, columna, ident, js)):
                borradas.append((otra, "hijas", antes, ahora))
    return borradas


def _cambios(antes: dict, despues: dict, form: dict, datos: list, js: str) -> tuple[list, list]:
    """(columnas estropeadas, otras que cambian sin que el formulario las tenga)."""
    campos = {c["name"]: c for c in form["campos"] if c.get("name")}
    claves = {c.get("name") for c in form["campos"] if c["tipo"] == "password"}
    escritas = [v for n, v in datos if n in claves and v]
    # si el JavaScript pone valores en este formulario, lo que se ve en el HTML puede no ser lo que se envía: solo cuentan
    # las columnas para las que no hay campo
    relleno = RELLENA.search(js) and ("submit" in js or _alcanza(form, js) or any(
        _nombrado(c.get("name"), js) or _nombrado(c.get("id"), js) for c in form["campos"] if c["tipo"] != "submit"))
    mal, otras = [], []
    for col, a in antes.items():
        d = despues.get(col)
        if (a == d or IGNORA.search(col) or (relleno and col in campos) or (RELLENA.search(js) and _nombrado(col, js))
                or _de_javascript(col, campos.get(col, {}), form, js)):
            continue
        vacio = a not in (None, "") and d in (None, "")
        if CLAVE.search(col) and (claves or CIFRADA.match(str(a))):
            # cambia sin que nadie escriba una (o la página trae la guardada y se vuelve a cifrar)
            if (not escritas and (vacio or CIFRADA.match(str(a)))) or a in escritas:
                mal.append((col, "clave", a, d))
        elif vacio:
            mal.append((col, "vacio", a, d))
        elif a in (1, "1") and d in (0, "0") and (ACTIVO.match(col) or campos.get(col, {}).get("tipo") == "checkbox"):
            mal.append((col, "falso", a, d))
        elif a is None and d == "None":
            mal.append((col, "none", a, d))
        elif col not in campos:
            otras.append((col, a, d))
        elif _no_sale(form, col, a, d, datos):
            mal.append((col, "cambia", a, d))
    return mal, otras


def _quien_guarda(raiz: Path, tabla: str) -> str:
    sql = re.compile(rf"(?i)\bUPDATE\s+[\"'`\[]?{re.escape(tabla)}\b")
    hay = [p for p in archivos(raiz, ".py") if not es_prueba(p, raiz) and sql.search(p.read_text(encoding="utf-8", errors="replace"))]
    return relativa(hay[0], raiz).replace("\\", "/") if len(hay) == 1 else "el código que guarda ese formulario"


def _corto(v) -> str:
    texto = " ".join(str(v).split())
    return f"«{texto[:30]}»" if isinstance(v, str) else texto


def _frase(raiz: Path, pagina: str, tabla: str, ident: int, form: dict, mal: list, otras: list) -> str:
    campos = {c["name"]: c["tipo"] for c in form["campos"] if c.get("name")}
    que, como = [], []
    for col, clase, a, d in mal[:3]:
        if clase == "hijas":
            que.append(f"se borran {a - d} de sus {a} filas en «{col}»")
            como.append(f"no borres las filas de «{col}» que el formulario no envía: muéstralas en él con lo guardado o no las toques")
            continue
        if clase == "clave":
            que.append(f"la contraseña («{col}») {'queda vacía' if d in (None, '') else 'cambia'} sin haber escrito ninguna")
            como.append("si la contraseña llega vacía no la cambies, y no pongas la guardada en el formulario")
            continue
        if clase == "none":
            que.append(f"«{col}» estaba vacío y queda con el texto «None»")
            como.append(f"no pongas None en el value de «{col}»: deja el campo vacío cuando no haya dato")
            continue
        que.append(f"«{col}» tenía {_corto(a)} y queda vacío" if clase == "vacio" else f"«{col}» pasa de {_corto(a)} a {_corto(d)}")
        tipo = campos.get(col)
        if tipo == "file" or (tipo is None and clase == "vacio" and "file" in campos.values()):
            como.append(f"«{col}»: si al editar no se elige archivo, conserva el que había")
        elif tipo is None:
            como.append(f"el formulario no envía «{col}»: añádelo a la plantilla de editar con lo guardado, o no escribas esa columna al guardar")
        elif tipo in ("checkbox", "radio"):
            como.append(f"la casilla «{col}» no sale marcada: ponle checked según lo guardado")
        elif tipo == "select":
            como.append(f"el desplegable «{col}» no sale con lo guardado: pon selected en su opción")
        else:
            como.append(f"el campo «{col}» no sale relleno o no se guarda: pon en su value lo guardado")
    ademas = "".join(f" También cambia «{col}» de {_corto(a)} a {_corto(d)}." for col, a, d in otras[:2])
    return (f"abrir {pagina} y darle a Guardar sin cambiar nada estropea la fila {ident} de «{tabla}»: {'; '.join(que)}. "
            f"Arréglalo en {_quien_guarda(raiz, tabla)} y en su plantilla: {'; '.join(dict.fromkeys(como))}.{ademas}")


def _sesion(previo):
    """Una sesión propia, con la cuenta con la que entró previo: editar la propia cuenta no debe estropearle la suya."""
    s = type(previo)(previo.base, previo.log, [(previo.usuario, previo.clave)] if previo.usuario else previo.accesos)
    if previo.usuario:
        _, final, texto = s.pedir(previo.entrar_ruta)
        entrar = next((f for f in s._leer(texto).formularios if es_entrar(f)), None)
        if entrar is None:
            return None
        s.entrar(s.dentro(final, final) or previo.entrar_ruta, entrar)
        if not s.usuario:
            return None
    return s


def _prueba(s, raiz: Path, rutas: list[Path], ruta: str, final: str, texto: str, form: dict, accion: str, js: str) -> str | None:
    """Envía un formulario de editar tal cual está y dice qué estropeó; la base queda como estaba."""
    ids = IDENT.findall(accion) or IDENT.findall(ruta)  # en una dirección anidada la fila es la del último
    datos = lo_que_envia(form)
    if datos is None or not ids or OTRO_ENVIO.search(texto) or (PIDE.search(js) and FRENA.search(js)):
        return None
    ident = int(ids[-1])
    ocultos = {c.get("name") for c in form["campos"] if c["tipo"] in ("hidden", "password", "submit")}
    vivas, copias = {}, {}
    try:
        for p in rutas:
            vivas[p] = sqlite3.connect(p, timeout=2)
            copias[p] = sqlite3.connect(":memory:")
            _copiar(vivas[p], copias[p])
        hallada = _que_fila(copias, [(n, v) for n, v in datos if n not in ocultos], ident, accion)
        if hallada is None:
            return None
        base, tabla, antes = hallada
        marcas = {p: _marca(vivas[p]) for p in rutas}
        try:
            estado, _, respuesta = s.pedir(accion, datos, "post")
            despues = _fila(vivas[base], tabla, ident)
            # una fila nueva en la misma tabla: guarda versiones y da de baja la anterior a propósito
            versiona = _tablas(vivas[base]).get(tabla, 0) > _tablas(copias[base])[tabla]
            if estado >= 400 or estado == 0 or "Traceback (most recent" in respuesta + s.salida or despues is None or versiona:
                return None
            mal, otras = _cambios(antes, despues, form, datos, js)
            construye = js if RELLENA.search(js) or LLENA_LISTAS.search(js) else ""
            if not (construye and ("submit" in js or DATOS_JS.search(js) or MARCA_JS.search(js))):
                mal = _hijas(copias[base], vivas[base], tabla, ident, construye) + mal
            # ¿lee el servidor un campo que el formulario no tiene? Se envía otra vez con lo guardado: si vuelve, es que falta
            for col, a, d in otras[:3]:
                if a is not None and not isinstance(a, bytes):
                    s.pedir(accion, [*datos, (col, str(a))], "post")
                    if (_fila(vivas[base], tabla, ident) or {}).get(col) == a:
                        mal.append((col, "falta", a, d))
        finally:  # la base se queda como estaba, para lo que se pruebe después
            for p in rutas:
                with contextlib.suppress(sqlite3.Error):  # si la app la tiene cerrada queda cambiada, pero lo visto vale
                    if _marca(vivas[p]) != marcas[p]:
                        _copiar(copias[p], vivas[p])
        otras = [o for o in otras if o[0] not in {m[0] for m in mal}]
        return _frase(raiz, ruta.split("?")[0], tabla, ident, form, mal, otras) if mal else None
    finally:
        for con in (*vivas.values(), *copias.values()):
            con.close()


def probar(previo, raiz: Path, maximo: int = 3) -> list[str]:
    """Recorre las páginas que vio previo, guarda sin cambios lo que se pueda editar y devuelve las frases de lo estropeado."""
    limite, rutas = time.time() + SEGUNDOS, [p for p in archivos(raiz, *BASES) if _es_sqlite(p)]  # Thumbs.db no lo es
    s = _sesion(previo) if rutas else None
    if s is None:
        return []
    cola, vistas, formas, fallos = deque(getattr(previo, "orden", [])), set(), {}, {}
    previo.sin_guardar = []  # formularios en los que falló la propia prueba: recorrido_web los da por SIN PROBAR
    while cola and time.time() < limite and len(fallos) < maximo:
        ruta = cola.popleft()
        edita = bool(EDITA.search(ruta.split("?")[0]) and IDENT.search(ruta))
        if ruta in vistas or (edita and formas.get(forma_de_ruta(ruta), 0) >= 4):
            continue
        vistas.add(ruta)
        formas[forma_de_ruta(ruta)] = formas.get(forma_de_ruta(ruta), 0) + edita
        estado, final, texto = s.pedir(ruta)
        if estado >= 400 or estado == 0:
            continue
        pagina = _Formularios()
        try:
            pagina.feed(texto)
        except Exception:  # HTML roto: lo leído hasta ahí vale
            pass
        enlazadas = [s.dentro(h, final) for h in pagina.enlaces]  # los «Editar» de esta lista, antes que lo demás y en su orden
        cola.extendleft(reversed([n for n in enlazadas if n and EDITA.search(n.split("?")[0]) and IDENT.search(n)]))
        js = None
        for form in pagina.formularios:
            accion = s.dentro(form["accion"] or final, final)
            if (form["metodo"] != "post" or accion is None or LOGIN_RUTA.search(accion) or forma_de_ruta(accion) in fallos
                    or not (edita or (EDITA.search(accion.split("?")[0]) and IDENT.search(accion)))):
                continue
            js = _guiones(s, texto, final) if js is None else js
            try:
                if frase := _prueba(s, raiz, rutas, ruta, final, texto, form, accion, js):
                    fallos[forma_de_ruta(accion)] = frase
            except sqlite3.Error:
                continue
            except Exception as exc:  # un formulario raro no borra lo ya visto en los demás (m4325)
                previo.sin_guardar.append(f"{accion} ({type(exc).__name__})")
    return list(fallos.values())
