"""Valores raros en cada ruta de la web (m4321, m4322): letras, vacío, negativos, enormes, fechas imposibles e ids que no existen.

El recorrido envía cada formulario con datos buenos y `datos_malos` solo cambia lo que se puede cambiar desde la pantalla. Una
persona (o el JavaScript de otra pantalla) puede mandar otra cosa: `/api/cierres` caía con «abc» en el total contado, `/recetas/crear`
con un ingrediente que no existe, `/productos/abc/editar` enseñaba un error 500 en vez de «no existe», y un stock mínimo de -5 se
guardaba sin protestar. Hypothesis (m4321) los encontró sin que nadie los escribiera: lo que cuenta es el método, y se reduce a esto.

La web avisa de sus rutas (`WEB_RUTAS`, de la sonda de arranque: solo Flask). Primero se vuelve a abrir cada página sin datos
(con los datos que dejó el recorrido, una lista que antes iba bien puede caer: m4322). A cada ruta se le manda una petición con
valores corrientes: con la primera cuenta que tenga permiso (el recorrido deja al administrador y a los demás roles dentro). Si
ya cae así, es un fallo; si no se sabe armar una petición buena, o tarda, se anota como «sin probar». Si funciona, se repite
cambiando UNA cosa cada vez: cada parte de la ruta (`<int:id>`), cada campo que el código de la ruta lee, y en las rutas que
reciben JSON un cuerpo que no es lo esperado (`[1]`, `[]`, `null`) y la misma línea repetida muchas veces. Se apunta lo que
responde con un error del servidor (5xx) o no responde, y al final lo que quedó guardado en la base con un valor negativo o
descomunal donde antes no había.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request

from .datos_sin_alta import bases_sqlite

VALORES = ("abc", "", "-1", "0", "nan", "1e999", "99999999999999999999", "2026-99-99", "'")
VALORES_RUTA = ("0", "-1", "999999999999", "abc", "'")
FORMAS = ([1], [{}], [], "abc", None, {})  # cuerpos JSON que el código no espera: lista de números, vacío, null...
RUTA_ARG = re.compile(r"<(?:[^<>:]+:)?([^<>]+)>")
DESTRUCTIVA = re.compile(r"(?i)elimin|borr|delet|remov|quitar|anul|cancel|vaciar|limpi")
SALIR = re.compile(r"(?i)logout|signout|sign_out|salir|cerrar|desconect|reset|reinici|shutdown|apagar|backup|restaur|restore")
# m4323: una sesión a la que la web echó al login (la cuenta se desactivó, la sesión caducó...) no probó nada: sus respuestas son la página de entrar
LOGIN_URL = re.compile(r"(?i)/(?:login|signin|sign-in|entrar|acceso|ingresar|iniciar[-_]?sesi\w*|auth)/?$")
CERRAR_CUENTA = re.compile(r"(?i)(?:usuario|user|cuenta|account|empleado|staff)\w*/[^?]*(?:toggle|desactiv|deactiv|bloque|suspend|baja)")
BLOQUEADA = re.compile(r"database is locked|database table is locked")
SIN_TOCAR = re.compile(r"(?i)csrf|token")
AUTORIDAD = re.compile(r"(?i)^(rol|role|roles)(_id)?$|pass|clave|contrase")  # tocarlos puede dejar a la sesión sin permisos
CAMPO = re.compile(r"(?i)stock|cantidad|existencia|total|precio|monto|efectivo|costo|importe|cant\b|unidades")
# lo que a propósito puede ser negativo: no es un fallo que se guarde así
PUEDE_SER_NEGATIVO = re.compile(r"(?i)ajuste|movimiento|delta|variaci|diferenc|saldo|descuento|egreso|retiro|devol|kardex|vuelto|cambio")
METODOS = ("GET", "POST", "PUT", "PATCH", "DELETE")
SEGUNDOS_RUTA = 4.0
SEGUNDOS_BASE = 1.5
SEGUNDOS_REVISITA = 10.0
MAX_CLAVES = 6
MAX_FALLOS_RUTA = 3
MAX_FALLOS = 40
LINEAS_REPETIDAS = 300  # más que el stock de cualquier producto de prueba: si cada línea se mira sola, el total se pasa


def _bueno(clave: str, es_json: bool):
    """Un valor corriente para ese campo: con él la ruta debería funcionar."""
    if re.search(r"(?i)fecha|date", clave):
        return "2026-01-15"
    if re.search(r"(?i)mail|correo", clave):
        return "a@b.co"
    if re.search(r"(?i)hora|time", clave):
        return "10:30"
    if re.search(r"(?i)pass|clave|contrase", clave):
        return ""  # vacío suele significar «no cambiarla»: así el barrido no cambia la clave de nadie
    if re.search(r"(?i)^(rol|role)(_id)?$", clave):
        return "admin"
    if re.search(r"(?i)tel|phone|celular|whats", clave):
        return "600000000"
    if re.search(r"(?i)nombre|name|descrip|direcci|motivo|nota|titulo|observ|comentario|detalle|concepto", clave):
        return "Prueba"
    return 1 if es_json else "1"


def _raro(valor: str, es_json: bool):
    """En JSON los números van como números: el servidor que hace int(x) con «abc» no es el mismo que con -1."""
    if es_json and re.fullmatch(r"-?\d+", valor):
        return int(valor)
    return valor


def _token(r) -> str:
    """El token CSRF de la sesión (si la web lo usa): sin él todo POST sería un 400 y no se probaría nada."""
    for ruta in ("/", "/login", "/entrar"):
        try:
            with r.abridor.open(urllib.request.Request(urllib.parse.urljoin(r.base, ruta)), timeout=8) as rp:
                html = rp.read(200_000).decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
            continue
        for etiqueta in re.findall(r"<(?:input|meta)\b[^>]*>", html):
            if re.search(r"(?i)csrf", etiqueta) and (m := re.search(r"""(?:value|content)\s*=\s*["']([^"']+)["']""", etiqueta)):
                return m.group(1)
    return ""


def _pedir(r, metodo: str, ruta: str, campos, es_json: bool, token: str, traza_de) -> tuple[int, str, float, bool]:
    """(estado, traza del servidor si cayó, segundos, base bloqueada). Más rápida que r.pedir: no espera tras cada petición."""
    antes = r.log.stat().st_size if r.log.exists() else 0
    url = urllib.parse.quote(urllib.parse.urljoin(r.base, ruta), safe="%/:?=&#+;@,!$'()*[]")
    cabeceras, cuerpo = {}, None
    if metodo == "GET":
        if campos:
            url += "?" + urllib.parse.urlencode(campos)
    elif es_json:
        cuerpo, cabeceras = json.dumps(campos).encode(), {"Content-Type": "application/json", **({"X-CSRFToken": token} if token else {})}
    else:
        cuerpo = urllib.parse.urlencode({**({"csrf_token": token} if token else {}), **campos}).encode()
    inicio = time.time()
    try:
        with r.abridor.open(urllib.request.Request(url, data=cuerpo, headers=cabeceras, method=metodo), timeout=5) as rp:
            estado, texto = rp.status, rp.read(200_000).decode("utf-8", "replace")
            destino = urllib.parse.urlsplit(rp.url).path
            if destino != urllib.parse.urlsplit(url).path and LOGIN_URL.search(destino):
                estado = 401  # lo echaron al login: no es una respuesta de la ruta
    except urllib.error.HTTPError as e:
        estado, texto = e.code, e.read(200_000).decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        estado, texto = 0, f"sin respuesta: {e}"
    segundos = time.time() - inicio
    salida = ""

    def leer() -> str:
        with open(r.log, "rb") as f:
            f.seek(antes)
            return f.read().decode("utf-8", "replace")

    if estado >= 500 or estado == 0:
        time.sleep(0.05)  # el servidor escribe la traza después de responder
        salida = leer()
        if estado == 0 and "timed out" in texto and not BLOQUEADA.search(salida):
            # m4323: el límite de espera de aquí (5 s) y el de sqlite (5 s) vencen a la vez: «database is locked» se escribe un poco después
            for _ in range(12):
                time.sleep(0.25)
                salida = leer()
                if BLOQUEADA.search(salida):
                    break
    traza = (traza_de(salida) or traza_de(texto)) if estado >= 500 or estado == 0 or "Traceback (most recent call last)" in texto else ""
    return estado, traza, segundos, bool(BLOQUEADA.search(salida + texto))


def _contar(raiz) -> dict[str, int]:
    """{«tabla.columna|negativo»: filas} de las columnas de cantidades y dinero con un valor negativo, infinito («enorme») o
    finito pero descomunal («gigante»: se dice como aviso, no como error, porque la web que rechaza lo demás está bien, m4325)."""
    cuenta: dict[str, int] = {}
    try:
        for con in bases_sqlite(raiz):
            try:
                tablas = [t for (t,) in con.execute("select name from sqlite_master where type = 'table' and name not like 'sqlite_%'")]
                for tabla in tablas:
                    if '"' in tabla:
                        continue
                    for fila in con.execute(f'pragma table_info("{tabla}")').fetchall():
                        col = fila[1]
                        if '"' in col or not CAMPO.search(col) or PUEDE_SER_NEGATIVO.search(f"{tabla}.{col}"):
                            continue
                        # 9e999 es el infinito de SQLite
                        negativos, infinitos, gigantes = con.execute(
                            f'select sum("{col}" < 0), sum("{col}" = 9e999 or "{col}" = -9e999), sum("{col}" > 1e15 and "{col}" < 9e999) '
                            f"from \"{tabla}\" where typeof(\"{col}\") in ('integer', 'real')").fetchone()
                        for que, n in (("negativo", negativos), ("enorme", infinitos), ("gigante", gigantes)):
                            cuenta[f"{tabla}.{col}|{que}"] = n or 0
            except sqlite3.Error:
                continue
    except Exception:  # una base rara no debe estropear el recorrido
        pass
    return cuenta


def _clave_grupo(traza: str, estado: int, nombre: str) -> str:
    """Un mismo error con otro valor (invalid literal for int(): 'abc' / 'nan') es un solo fallo, no tres (m4323)."""
    return re.sub(r"'[^'\n]*'", "'…'", traza) if traza else f"{estado} {nombre}"


def _claves(rt: dict) -> list[str]:
    return [k for k in rt.get("claves", []) if not SIN_TOCAR.search(k)][:MAX_CLAVES]


class _Barrido:
    def __init__(self, sesiones: list, raiz, traza_de, limite: float):
        self.sesiones, self.raiz, self.traza_de, self.limite = sesiones, raiz, traza_de, limite
        self.vistas = {e["traza"] for s in sesiones for e in getattr(s, "errores", []) if e["traza"]}  # lo que el recorrido ya contó no se repite
        self.tokens = {id(s): _token(s) for s in sesiones}
        self.ultima = sesiones[0]  # la cuenta que dio permiso la última vez: se prueba primero
        self.inicial = _contar(raiz)
        self.conocido = dict(self.inicial)
        self.t_invariantes = 0.0
        self.grupos: dict[str, dict] = {}
        self.invariantes: list[dict] = []
        self.descartadas: dict[str, list[str]] = {"sin permiso": [], "no se pudo armar": [], "sin tiempo": [], "base bloqueada": [],
                                                  "falló la prueba": []}
        self.contadores = {"rutas": 0, "peticiones": 0, "fallos": 0, "candidatas": 0}
        self.ceros = 0  # respuestas seguidas sin respuesta: el servidor se cayó
        self.parar = False
        self.bloqueo = False  # la base de datos quedó bloqueada: ya no se puede probar nada que guarde
        self.ultimo_500 = ""  # la última petición que acabó en error de servidor: casi siempre es la que dejó la base bloqueada

    def pedir(self, s, rt: dict, metodo: str, es_json: bool, args: dict, campos) -> tuple[str, tuple]:
        ruta = RUTA_ARG.sub(lambda m: urllib.parse.quote(str(args.get(m.group(1), "1")), safe=""), rt["regla"])
        self.contadores["peticiones"] += 1
        res = _pedir(s, metodo, ruta, campos, es_json, self.tokens[id(s)], self.traza_de)
        self.ceros = self.ceros + 1 if res[0] == 0 else 0
        if res[0] >= 500 and not res[3]:
            self.ultimo_500 = f"{metodo} {ruta}"
        return ruta, res

    def bloquear(self, metodo: str, ruta: str) -> None:
        """La base está bloqueada: con un 500 antes, es un fallo de la web (dejó la transacción abierta); se para el barrido (m4323)."""
        self.parar = self.bloqueo = True
        if self.ultimo_500:
            g = self.grupos.setdefault("bloqueo", {"traza": "", "estado": 0, "bloquea": True, "rutas": [], "ejemplo":
                                                   f"tras el error de {self.ultimo_500} la base de datos se queda bloqueada y {metodo} {ruta} ya no responde"})
            if f"{metodo} {ruta}" not in g["rutas"]:
                g["rutas"].append(f"{metodo} {ruta}")
            self.contadores["fallos"] += 1

    def con_permiso(self, rt: dict, metodo: str, es_json: bool, args: dict, campos):
        """(sesión, ruta, respuesta) de la primera cuenta a la que la ruta no le dice «sin permiso»; sesión None si a ninguna."""
        ruta = res = None
        for s in sorted(self.sesiones, key=lambda x: x is not self.ultima):
            ruta, res = self.pedir(s, rt, metodo, es_json, args, campos)
            if res[0] not in (401, 403):
                self.ultima = s
                return s, ruta, res
        return None, ruta, res

    def anotar(self, traza: str, estado: int, ejemplo: str, nombre: str) -> None:
        g = self.grupos.setdefault(_clave_grupo(traza, estado, nombre), {"traza": traza, "estado": estado, "ejemplo": ejemplo, "rutas": [], "bloquea": False})
        if nombre not in g["rutas"]:
            g["rutas"].append(nombre)

    def invariantes_de(self, como: str) -> None:
        if self.t_invariantes >= 6:
            return
        inicio = time.time()
        ahora = _contar(self.raiz)
        self.t_invariantes += time.time() - inicio
        for col, n in ahora.items():
            if n > self.conocido.get(col, 0) and self.inicial.get(col, 0) == 0:
                self.invariantes.append({"columna": col, "ejemplo": como})
        self.conocido = ahora

    def revisar_paginas(self, rutas: list[dict], tras: str = "el recorrido") -> None:
        """Abre otra vez cada página sin parámetros con cada cuenta: con los datos que dejó el recorrido puede caer (m4322)."""
        fin = min(self.limite, time.time() + SEGUNDOS_REVISITA)
        paginas = [rt for rt in rutas if "GET" in rt.get("metodos", []) and not RUTA_ARG.search(rt["regla"])
                   and not DESTRUCTIVA.search(rt["regla"]) and not SALIR.search(rt["regla"])]
        for s in self.sesiones:
            for rt in paginas:
                if time.time() > fin:
                    return
                try:
                    ruta, (estado, traza, _, bloqueada) = self.pedir(s, rt, "GET", False, {}, {})
                except Exception as exc:  # un fallo de la prueba en una página no borra lo hallado en las demás (m4325)
                    self.descartadas["falló la prueba"].append(f"GET {rt['regla']}: {type(exc).__name__}")
                    continue
                if bloqueada:
                    self.bloquear("GET", ruta)
                    return
                if (estado >= 500 or traza) and not (traza and traza in self.vistas):
                    if _clave_grupo(traza, estado, f"GET {rt['regla']}") not in self.grupos:
                        self.contadores["fallos"] += 1
                    self.anotar(traza, estado, f"GET {ruta} con los datos que dejó {tras}", f"GET {rt['regla']}")

    def probar_ruta(self, rt: dict, metodo: str) -> None:
        nombre = f"{metodo} {rt['regla']}"
        args, claves = RUTA_ARG.findall(rt["regla"]), _claves(rt)
        es_json = bool(rt.get("json")) and metodo != "GET"
        lista = es_json and bool(rt.get("lista"))  # el cuerpo es una lista de líneas, no un objeto
        dentro = rt.get("lineas") if es_json and not lista else None  # un objeto con las líneas dentro: {"items": [{...}]}
        campos = [c for c in (dentro or {}).get("campos", []) if not SIN_TOCAR.search(c)]
        claves = [k for k in claves if not dentro or k != dentro["clave"]]
        linea = {c: _bueno(c, True) for c in campos}

        def envolver(d: dict, una=None):
            if dentro:
                return {**d, dentro["clave"]: [linea if una is None else una]}
            return [d] if lista else d

        args_buenos = {a: "1" for a in args}
        buenos = {k: _bueno(k, es_json) for k in claves}
        s, ruta_b, (estado, traza, segundos, bloqueada) = self.con_permiso(rt, metodo, es_json, args_buenos, envolver(buenos))
        if s is None:
            self.descartadas["sin permiso"].append(nombre)
            return
        if bloqueada:
            self.bloquear(metodo, ruta_b)
            self.descartadas["base bloqueada"].append(nombre)
            return
        if estado >= 500 and (args or buenos):
            if not (traza and traza in self.vistas):  # ya cae con valores corrientes: es un fallo, y no hace falta seguir
                if _clave_grupo(traza, estado, nombre) not in self.grupos:
                    self.contadores["fallos"] += 1
                como = ", ".join(f"{k}={v}" for k, v in {**args_buenos, **buenos}.items())
                self.anotar(traza, estado, f"{metodo} {ruta_b} con valores corrientes ({como[:80]})", nombre)
            return
        if estado in (0, 404, 405) or estado >= 500 or traza or segundos > SEGUNDOS_BASE:
            self.descartadas["no se pudo armar"].append(nombre)  # no se sabe armar una petición buena (o es lenta: crear usuarios con clave)
            return
        self.contadores["rutas"] += 1
        casos: list[tuple[str, dict, object]] = []
        if es_json:
            if lista:
                casos.append((f"con la misma línea repetida {LINEAS_REPETIDAS} veces", args_buenos, [buenos] * LINEAS_REPETIDAS))
            if dentro:
                casos.append((f"con la misma línea repetida {LINEAS_REPETIDAS} veces", args_buenos, {**buenos, dentro["clave"]: [linea] * LINEAS_REPETIDAS}))
                casos += [(f"con {dentro['clave']}={json.dumps(f)}", args_buenos, {**buenos, dentro["clave"]: f}) for f in FORMAS[:4]]
            casos += [(f"con el cuerpo {json.dumps(f)}", args_buenos, f) for f in FORMAS]
        casos += [("", {**args_buenos, a: v}, envolver(buenos)) for a in args for v in VALORES_RUTA]
        casos += [(f"con {k}={v or 'vacío'}", args_buenos, envolver({**buenos, k: _raro(v, es_json)})) for k in claves for v in VALORES]
        casos += [(f"con {dentro['clave']}[0].{c}={v or 'vacío'}", args_buenos, envolver(buenos, {**linea, c: _raro(v, True)})) for c in campos for v in VALORES]
        fin, fallos_ruta, cayo = time.time() + SEGUNDOS_RUTA, 0, False
        for que, a_val, cuerpo in casos:
            if time.time() > min(self.limite, fin) or fallos_ruta >= MAX_FALLOS_RUTA:
                break
            ruta, (estado, traza, _, bloqueada) = self.pedir(s, rt, metodo, es_json, a_val, cuerpo)
            if bloqueada:
                self.bloquear(metodo, ruta)  # la base quedó bloqueada: seguir daría fallos que no son de las rutas
                return
            if self.ceros >= 3:
                break
            if estado == 0 and cayo:
                continue  # tras un 500 en esta ruta, sin respuesta suele ser la base aún bloqueada por el fallo: no es otro fallo
            como = f"{metodo} {ruta} {que}".strip()
            if estado >= 500 or estado == 0 or traza:
                if traza and traza in self.vistas:
                    continue
                _, (b_estado, b_traza, _, _) = self.pedir(s, rt, metodo, es_json, args_buenos, envolver(buenos))
                if b_estado in (0, 401, 403) or b_estado >= 500 or b_traza:
                    break  # la petición rara estropeó la sesión o los datos: lo que falle después no es de la ruta
                fallos_ruta += 1
                cayo = cayo or estado >= 500
                self.contadores["fallos"] += 1
                self.anotar(traza, estado, como, nombre)
            elif metodo != "GET" and estado < 400:
                self.invariantes_de(como)

    def correr(self, rutas: list[dict]) -> dict:
        self.revisar_paginas(rutas)
        tras_revisita = self.contadores["peticiones"]
        pares = [(rt, m) for rt in rutas for m in METODOS if m in rt.get("metodos", [])]
        # primero lo que solo mira; lo que cambia usuarios o claves y lo que borra, al final: no estropea el estado de las demás
        pares.sort(key=lambda p: (p[1] == "DELETE" or bool(DESTRUCTIVA.search(p[0]["regla"])) or bool(CERRAR_CUENTA.search(p[0]["regla"])),
                                  any(AUTORIDAD.search(k) for k in p[0].get("claves", [])), p[1] != "GET"))
        candidatas = [(rt, m) for rt, m in pares if (RUTA_ARG.search(rt["regla"]) or _claves(rt) or (rt.get("json") and m != "GET"))
                      and not (m == "GET" and SALIR.search(rt["regla"]))]
        self.contadores["candidatas"] = len(candidatas)
        for i, (rt, metodo) in enumerate(candidatas):
            if self.parar or time.time() > self.limite or self.contadores["fallos"] >= MAX_FALLOS or self.ceros >= 3:
                self.descartadas["base bloqueada" if self.bloqueo else "sin tiempo"] += [f"{m} {t['regla']}" for t, m in candidatas[i:]]
                break
            try:
                self.probar_ruta(rt, metodo)
            except Exception as exc:  # ídem, ruta por ruta
                self.descartadas["falló la prueba"].append(f"{metodo} {rt['regla']}: {type(exc).__name__}")
        if not self.parar and time.time() < self.limite and self.contadores["peticiones"] > tras_revisita:  # lo que creó el barrido también puede romper una página (m4322)
            self.revisar_paginas(rutas, "el barrido")
        if self.t_invariantes >= 6:  # sin tiempo para mirar tras cada petición: al menos una vez al final
            for col, n in _contar(self.raiz).items():
                if n > self.conocido.get(col, 0) and self.inicial.get(col, 0) == 0:
                    self.invariantes.append({"columna": col, "ejemplo": "alguna de las rutas probadas"})
        return _resultado(self.grupos, self.invariantes, self.contadores, self.descartadas)


def probar(sesiones, rutas: list[dict], raiz, traza_de, limite: float) -> dict:
    """{"fallos", "invariantes", "gigantes", "rutas", "peticiones", "candidatas", "descartadas"}. `rutas` viene de WEB_RUTAS.

    `sesiones`: las cuentas que entraron (una sola también vale): cada ruta se prueba con la primera que tenga permiso."""
    sesiones = list(sesiones) if isinstance(sesiones, (list, tuple)) else [sesiones]
    return _Barrido(sesiones, raiz, traza_de, limite).correr(rutas)


def _resultado(grupos: dict, invariantes: list, contadores: dict, descartadas: dict | None = None) -> dict:
    vistos, unicas = set(), []
    for i in invariantes:
        if i["columna"] not in vistos:
            vistos.add(i["columna"])
            unicas.append(i)
    descartadas = {k: list(dict.fromkeys(v)) for k, v in (descartadas or {}).items() if v}
    infinitas = {i["columna"].partition("|")[0] for i in unicas if i["columna"].endswith("|enorme")}
    gigantes = [i for i in unicas if i["columna"].endswith("|gigante") and i["columna"].partition("|")[0] not in infinitas]
    return {"fallos": list(grupos.values()), "invariantes": [i for i in unicas if not i["columna"].endswith("|gigante")], "gigantes": gigantes,
            "rutas": contadores["rutas"], "peticiones": contadores["peticiones"], "candidatas": contadores.get("candidatas", 0),
            "descartadas": descartadas}


def avisos(h: dict) -> list[str]:
    """Lo que se dice sin contarlo como error (m4325): un número finito descomunal que la web guardó y con el que no se rompió."""
    gigantes = h.get("gigantes") or []
    if not gigantes:
        return []
    columnas = [g["columna"].partition("|")[0] for g in gigantes]
    tambien = f" (lo mismo en {', '.join(columnas[1:])})" if columnas[1:] else ""  # todas: un recorte callaba campos
    aviso = (f"al probar valores raros, {gigantes[0]['ejemplo']}, la base de datos guarda un número descomunal en {columnas[0]}{tambien}. La web "
             "no se rompe, así que no es un error; en cantidades o dinero conviene rechazar lo que pase de un máximo razonable.")
    return [aviso]


def sin_probar(h: dict) -> str:
    """El aviso «SIN PROBAR» del informe: vacío si el barrido llegó a todo lo que se podía cambiar."""
    if h.get("roto"):
        return f"el barrido de valores raros en las rutas: la propia prueba falló ({h['roto']}) y no probó ninguna"
    d, candidatas, probadas = h.get("descartadas") or {}, h.get("candidatas", 0), h.get("rutas", 0)
    sin_tiempo, fallidas = d.get("sin tiempo", []), d.get("falló la prueba")
    if not (d.get("sin permiso") or d.get("base bloqueada") or fallidas or len(sin_tiempo) >= 3 or probadas * 2 < candidatas):
        return ""
    partes = []
    for motivo, que in (("sin permiso con ninguna de las cuentas que entraron", "sin permiso"), ("sin tiempo", "sin tiempo"),
                        ("sin probar porque la base de datos se quedó bloqueada", "base bloqueada"),
                        ("sin saber armarles una petición buena", "no se pudo armar"), ("en las que la propia prueba falló", "falló la prueba")):
        if d.get(que):
            partes.append(f"{len(d[que])} {motivo} ({', '.join(d[que][:5])}{'…' if len(d[que]) > 5 else ''})")
    cuanto = f"solo probó {probadas} de las {candidatas} rutas con algo que cambiar" if probadas < candidatas else "no pudo probarlo todo"
    return f"el barrido de valores raros {cuanto}" + (": " + "; ".join(partes) if partes else "")
