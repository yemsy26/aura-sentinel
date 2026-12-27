"""El pase de deshacer: Quitar, Anular y Cancelar. El recorrido nunca los pulsa (NO_TOCAR) y m4333 tenía detrás tres fallas
graves: «Quitar» devolvía las existencias dos veces (y otra más con la cuenta ya anulada) o daba 500, y cancelar una orden sin
pagos dejaba su cuenta por cobrar. Aquí se pulsan, sobre la copia del proyecto y dejando sus bases como estaban.

Nunca se pulsa si lo que se borre quizá no se pueda devolver: una app que usa o puede usar un servidor de base de datos, o sin
una base sqlite con las tablas de la base (existencias, cargos, cuentas). Y solo en lo que el propio pase acaba de dar de alta
(una fila nueva en esa base), jamás en bloque ni en lo que ya había. Se cuenta lo que consta: un 500, existencias que vuelven más
veces de las que salieron o que cambian al repetir, y la cuenta viva de un trabajo recién cancelado. Un rechazo (aviso, 403,
409) está bien."""

from __future__ import annotations

import ast
import re
import sqlite3
import time
import urllib.parse
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from .base_en_servidor import detectar as base_en_servidor
from .proyecto import archivos
from .sin_pantalla import rutas_de

RECORRIDO: list = []  # recorrido_web se apunta aquí al cargarse: él importa este módulo y no al revés

DESHACER = re.compile(r"(?i)(?<![a-z])(?:quit|anul|cancel|remov|void|devol|elimin|borr|delet)")
# Lo que no es deshacer un apunte, o deja sin sesión o sin permisos a quien prueba
NUNCA = re.compile(r"(?i)log-?out|salir|sesi|sign[-_ ]?out|usuario|user|empleado|sucursal|receta|ajuste|config|vaciar|reset|"
                   r"restablecer|desactiv")
EN_BLOQUE = re.compile(r"(?i)(?<![a-z])(?:tod[oa]s?|all|vaciar)(?![a-z])")  # «Borrar todo»: nunca
SOLO_LINEA = re.compile(r"(?i)(?<![a-z])(?:quit|remov|devol)")
ANULA = re.compile(r"(?i)(?<![a-z])(?:anul|cancel|void)")
PIEZA = re.compile(r"(?i)product|insumo|repuesto|material|art[ií]culo|pieza|item")
MUERTO = re.compile(r"(?i)^\s*(?:cancel|anul)")  # el estado (o la opción de la lista) de lo cancelado
MARCA = re.compile(r"(?i)^(?:anulad|cancelad|quitad|eliminad|borrad)")
# El número de la dirección o del envío es el de una línea y no el del registro
DE_LINEA = re.compile(r"(?i)quit|remov|devol|l[ií]nea|line|detalle|item|cargo|servicio|repuesto|producto|pieza|insumo|material|"
                      r"art[ií]culo")
TABLA_LINEA = re.compile(r"(?i)cargo|l[ií]nea|detalle|item")
CLAVE_ID = re.compile(r"(?i)^(?:id|(cargo|linea|line|item|detalle|venta|pedido|orden|cuenta|factura|registro)_?id)$")
DEVOLVER = re.compile(r"(?i)devol|reembols|reintegr|refund")
SI_NO = re.compile(r"(?i)^(?:s[ií]|no|1|0|true|false|yes|on|off)$")
ESQUEMA = {"existencias": {"producto_id", "cantidad"}, "cargos": {"id", "cuenta_id", "producto_id", "cantidad"},
           "cuentas": {"id", "origen", "origen_id", "anulada_en"}}
NO_LINEAS = {"existencias", "movimientos", "recetas", "productos"}  # con producto y cantidad, pero quitarlas no devuelve nada
CON_ANULADA, CON_CANCELADO = " con la cuenta ya anulada", " después de cancelarlo"
TRAS_QUITAR, ELIGIENDO = " después de quitar líneas", " eligiendo "
MAX_SEGUNDOS = 20
MAX_REGISTROS = 3  # clases de registro (orden, venta…) en las que se pulsa
BOTONES = "«Quitar», «Anular» y «Cancelar»"


def probar(sesiones: list, raiz: Path, parar=None, sin_probar: list | None = None, avisos: list | None = None) -> list[dict]:
    """Errores para el recorrido. sesiones: la del dueño primero (con sus fichas); las de otros roles, por lo que él no ve.
    parar: detiene el servidor antes de devolver las bases (con una escritura sin commit() las tiene bloqueadas)."""
    pase = _Pase(list({id(s): s for s in sesiones if s is not None}.values()), raiz, time.time() + MAX_SEGUNDOS)
    sin_probar, avisos = [] if sin_probar is None else sin_probar, [] if avisos is None else avisos
    if servidor := base_en_servidor(raiz):
        if any(DESHACER.search(f"{r.regla} {r.funcion.name}") for r in pase.mapa()):
            avisos.append(f"{BOTONES} no se pulsaron: la app usa o puede usar un servidor de base de datos ({servidor}) y lo que se "
                          "borre ahí no se puede devolver; pruébalos solo con datos de prueba")
        return []
    copias, bloqueadas = [], []
    try:
        for p in archivos(raiz, ".db", ".sqlite", ".sqlite3"):
            try:
                copias.append((p, *_abrir(p)))
            except (sqlite3.OperationalError, TimeoutError):
                bloqueadas.append(p.name)
            except sqlite3.Error:  # no es una base sqlite
                continue
        if bloqueadas:  # sin copia no hay vuelta atrás: no se pulsa nada
            sin_probar.append(f"{BOTONES}: no pude copiar {', '.join(bloqueadas)} porque la web la deja bloqueada (¿escribe sin "
                              "commit()?), así que no pulsé nada")
        elif pase.elegir_base([con for _, con, _ in copias]):
            pase.todo()
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc):
            sin_probar.append(f"{BOTONES}: la base quedó bloqueada a media prueba (¿alguna de esas rutas escribe sin commit()?)")
    except Exception:  # una web rara: queda lo que ya se vio
        pass
    finally:
        if pase.tocado and parar:
            parar()
        for p, con, copia in copias:
            if pase.tocado:
                try:
                    con.rollback()
                    _copiar(copia, con)  # como si no se hubiera pulsado nada: detrás van las otras pruebas
                except (sqlite3.Error, TimeoutError):
                    sin_probar.append(f"{BOTONES}: no pude devolver {p.name} a como estaba (quedó bloqueada), y lo que se probó "
                                      "después pudo ver datos cambiados por esta prueba")
            con.close()
            copia.close()
    return pase.errores


def _copiar(origen: sqlite3.Connection, destino: sqlite3.Connection, segundos: float = 8) -> None:
    """backup() con plazo: con el destino bloqueado reintentaba para siempre y colgaba verificar."""
    limite = time.time() + segundos

    def vigila(estado, quedan, total):
        if time.time() > limite:
            raise TimeoutError

    origen.backup(destino, pages=256, progress=vigila, sleep=0.05)


def _abrir(p: Path) -> tuple[sqlite3.Connection, sqlite3.Connection]:
    """(la base, su copia en memoria)."""
    con, copia = sqlite3.connect(p, timeout=2), sqlite3.connect(":memory:")
    try:
        _copiar(con, copia)
    except BaseException:
        con.close()
        copia.close()
        raise
    return con, copia


class _Pase:
    def __init__(self, sesiones: list, raiz: Path, limite: float):
        self.web, self.sesiones, self.dueno = RECORRIDO[0], sesiones, sesiones[0]
        self.raiz, self.limite, self.con, self.rutas, self.yo, self.sucursales = raiz, limite, None, None, None, []
        self.errores: list[dict] = []
        self.vistos: set[tuple] = set()
        self.tocado, self.serie = False, 1  # ¿se escribió algo que haya que devolver?

    def elegir_base(self, conexiones: list) -> bool:
        """La base con las tablas esperadas. Sin ella no se sabe qué tocó cada botón ni qué es nuevo: no se pulsa."""
        mejor = -1
        for con in conexiones:
            try:
                if all(cols <= {c[1] for c in con.execute(f"PRAGMA table_info({t})")} for t, cols in ESQUEMA.items()):
                    if (n := con.execute("SELECT COUNT(*) FROM cuentas").fetchone()[0]) > mejor:
                        mejor, self.con = n, con
            except sqlite3.Error:
                continue
        if self.con is None:
            return False
        try:
            self.yo = self.con.execute("SELECT rol, sucursal_id FROM usuarios WHERE usuario = ?", (self.dueno.usuario,)).fetchone()
            self.sucursales = [f[0] for f in self.con.execute("SELECT id FROM sucursales WHERE activo = 1 ORDER BY nombre LIMIT 4")]
        except sqlite3.Error:
            pass
        self.tocado = True
        # que no falten existencias para añadir líneas
        for orden in ("INSERT OR IGNORE INTO existencias (sucursal_id, producto_id, cantidad) "
                      "SELECT s.id, p.id, 0 FROM sucursales s, productos p", "UPDATE existencias SET cantidad = cantidad + 20"):
            try:
                with self.con:
                    self.con.execute(orden)
            except sqlite3.Error:
                pass
        return True

    def foto(self) -> tuple[dict, dict]:
        """(existencias por producto, {tabla: {rowid: fila}})."""
        tablas = {}
        stock = dict(self.con.execute("SELECT producto_id, SUM(cantidad) FROM existencias GROUP BY producto_id"))
        for (t,) in self.con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite%'").fetchall():
            try:
                cur = self.con.execute(f'SELECT rowid, * FROM "{t}" ORDER BY rowid DESC LIMIT 2000')
            except sqlite3.Error:
                continue
            nombres = [d[0] for d in cur.description][1:]
            tablas[t] = {f[0]: dict(zip(nombres, f[1:])) for f in cur}
        return stock, tablas

    @contextmanager
    def como(self, rol: tuple | None):
        """El dueño, un momento, con otro (rol, sucursal): la plantilla le esconde botones que su ruta sí le deja pulsar (m4333:
        «Quitar» solo lo veían gerente y cajero, y esa base no tenía ninguno)."""
        if not rol:
            yield
            return
        poner = "UPDATE usuarios SET rol = ?, sucursal_id = ? WHERE usuario = ?"
        with self.con:
            self.con.execute(poner, (*rol, self.dueno.usuario))
        try:
            yield
        finally:
            with self.con:
                self.con.execute(poner, (*self.yo, self.dueno.usuario))

    def formularios(self, s, ruta: str) -> tuple:
        """(página, [(formulario POST que se puede mandar, su dirección, con qué rol)])."""
        pagina, res = self.ver(s, ruta, None)
        if s is self.dueno and self.yo and self.yo[0] == "admin":  # más lo que solo pinta para el gerente
            vistas = {self.web._forma(a) for _, a, _ in res}
            for sucursal in self.sucursales:  # la del registro: un gerente solo ve la suya
                try:
                    como_gerente, suyos = self.ver(s, ruta, ("gerente", sucursal))
                except sqlite3.Error as exc:
                    if "locked" in str(exc):
                        raise
                    break  # esa web no tiene ese rol
                if como_gerente is not None:
                    res += [x for x in suyos if self.web._forma(x[1]) not in vistas]
                    break
        return pagina, res

    def ver(self, s, ruta: str, rol: tuple | None) -> tuple:
        with self.como(rol):
            estado, final, texto = s.pedir(ruta)
        if estado != 200 or rol and urllib.parse.urlsplit(final).path != ruta.split("?")[0]:  # a ese rol lo manda a otro sitio
            return None, []
        pagina, res = s._leer(texto), []
        for f in pagina.formularios:
            url = urllib.parse.urldefrag(urllib.parse.urljoin(final, f["accion"]))[0]
            if f["metodo"] != "post" or not url.startswith(s.base) or self.web._es_entrar(f) or any(c["tipo"] == "file" for c in f["campos"]):
                continue
            accion = url[len(s.base) - 1:]
            if not NUNCA.search(f"{accion} {self.web._botones(f)}") and not self.web.CERRAR_MI_CUENTA.search(accion):
                res.append((f, accion, rol))
        return pagina, res

    def botones(self, ruta: str, rid: int | None = None) -> list[tuple]:
        """(sesión, página, dirección, datos, texto, rol, la otra respuesta a «devolver») de cada Quitar, Anular o Cancelar: los
        del dueño y los que solo ve otra cuenta."""
        res, formas = [], set()
        for s in self.sesiones:
            nuevas = set()
            for f, accion, rol in self.formularios(s, ruta)[1]:
                if rid and not re.search(rf"/{rid}(?=/|\?|$)", accion) or self.web._forma(accion) in formas:
                    continue
                if b := _boton(self.web, f, accion):
                    nuevas.add(self.web._forma(accion))
                    res.append((s, ruta, accion, *b, rol, _otra_opcion(self.web, f, b[0])))
            formas |= nuevas
        return res

    def botones_de(self, ficha: str) -> list[tuple]:
        """Los de su página; si no tiene, los de la lista que hablan de él."""
        return self.botones(ficha) or self.botones(ficha.rsplit("/", 1)[0], _id(ficha))

    def cuenta_de(self, ficha: str) -> str | None:
        pagina = self.formularios(self.dueno, ficha)[0]
        for href in pagina.enlaces if pagina else []:
            camino = urllib.parse.urlsplit(urllib.parse.urljoin(urllib.parse.urljoin(self.dueno.base, ficha), href)).path
            if re.search(r"(?i)cuentas?\w*/\d+$", camino):
                return camino
        return None

    def sacado(self, reg: dict, antes: tuple) -> bool:
        """Apunta lo que salió del almacén desde la foto de antes."""
        bajas = {p: antes[0].get(p, 0) - q for p, q in self.foto()[0].items() if antes[0].get(p, 0) > q}
        for p, q in bajas.items():
            reg["tomado"][p] = reg["tomado"].get(p, 0) + q
        return bool(bajas)

    def anadir(self, reg: dict) -> None:
        """Una línea por cada formulario de añadir de su página (el repuesto, el servicio…)."""
        ficha, web = reg["ficha"], self.web
        formularios = [(f, a, rol) for f, a, rol in self.formularios(self.dueno, ficha)[1]
                       if a.startswith(ficha + "/") and not DESHACER.search(f"{a} {web._botones(f)}")
                       and any(c.get("name") and (c["tipo"] in ("number", "text") and web.NUMERO.search(c["name"])
                                                  or c["tipo"] == "select" and PIEZA.search(c["name"])) for c in f["campos"])]
        for f, accion, rol in formularios[:4]:
            datos = web._rellenar(f, date.today().isoformat())
            if datos is None:
                continue
            lista = next((c for c in f["campos"] if c["tipo"] == "select" and PIEZA.search(c.get("name") or "")), None)
            opciones = [v for o in lista["opciones"] if not o["desactivada"]
                        and (v := web._valor_opcion(o)).strip() not in ("", "0")][:4] if lista else [None]
            for opcion in opciones:  # hasta que una saque algo del almacén
                antes = self.foto()
                with self.como(rol):
                    self.dueno.pedir(accion, [(k, opcion if lista and k == lista.get("name") else v) for k, v in datos], "post",
                                     desde=ficha)
                if self.sacado(reg, antes):
                    break

    def nuevo(self, ficha: str, accion: str) -> dict | None:
        """Un registro recién dado de alta (repitiendo el alta que funcionó) con sus líneas. None si no se logra: en los que ya
        había no se pulsa nada."""
        hecho = next((h for h in self.dueno.hechos if h[1][0] == self.web._forma(accion)), None)
        if hecho is None or time.time() >= self.limite:
            return None
        ruta, _, datos, _ = hecho
        antes = self.foto()
        ocultos = {c["name"]: c.get("value", "") for f, a, _ in self.formularios(self.dueno, ruta)[1] if a == accion
                   for c in f["campos"] if c["tipo"] == "hidden" and c.get("name")}
        for intento in range(2):
            if intento:  # quizá un campo que no se puede repetir: otro relleno
                self.serie += 1
            estado, final, texto = self.dueno.pedir(
                accion, [(k, ocultos.get(k, _otro(v, self.serie) if intento else v)) for k, v in datos], "post", desde=ruta)
            destino = (self.dueno.dentro(final, final) or "").split("?")[0]
            otra = self.dueno._ficha_de(destino, final, texto) if estado < 400 else None
            if otra and self.web._forma(otra) == self.web._forma(ficha) and _id(otra) > _id(ficha) and _creado(antes[1], self.foto()[1], otra):
                break
        else:
            return None
        reg = {"ficha": otra, "inicio": antes[1], "tomado": {}, "devuelto": {}}
        self.sacado(reg, antes)
        self.anadir(reg)
        tablas = self.foto()[1]
        reg["nuevas"] = _nuevas(antes[1], tablas)
        reg["lineas"] = set().union(*(ids for t, ids in reg["nuevas"].items() if ids and t.lower() not in NO_LINEAS and (
            TABLA_LINEA.search(t) or {"producto_id", "cantidad"} <= next(iter(tablas[t].values())).keys())))
        reg["colgadas"] = _colgadas(reg["nuevas"], tablas)
        return reg

    def propio(self, reg: dict, boton: tuple) -> bool:
        """¿Lleva el id de algo que esta prueba acaba de crear? En lo que ya había, o en bloque («Borrar todo»), no se pulsa."""
        accion, datos, texto = boton[2], boton[3], boton[4]
        if EN_BLOQUE.search(f"{accion} {texto}"):
            return False
        url = urllib.parse.urlsplit(accion)
        partes = url.path.split("/")
        numeros = [(partes[i - 1].lower(), int(p)) for i, p in enumerate(partes) if p.isdigit()]
        numeros += [((m[1] or "").lower(), int(v)) for k, v in [*urllib.parse.parse_qsl(url.query), *datos]
                    if v.isdigit() and (m := CLAVE_ID.match(k))]
        for i, (seg, n) in enumerate(numeros):
            tablas = _tablas_de(seg, reg["nuevas"])
            directas = set().union(*(reg["nuevas"][t] for t in tablas))
            # «…/quitar_servicio/7»: la línea está en orden_servicios, sin producto ni «línea» en el nombre
            if not directas and (i or DESHACER.search(seg)) and any(
                    n in ids and _nombra(seg, t) for t, ids in reg.get("colgadas", {}).items()):
                continue
            if tablas:
                suyo = n in directas
            elif i or DE_LINEA.search(seg):
                suyo = n in reg["lineas"]
            else:
                suyo = n == _id(reg["ficha"])
            if not suyo:
                return False
        return bool(numeros)

    def pulsar(self, reg: dict, boton: tuple, cuando: str = "", primera: tuple | None = None) -> tuple | None:
        """Pulsa y apunta lo que conste. Devuelve las fotos de antes y después; None si no se pulsó. primera: las fotos de cuando
        se pulsó, si esto es repetirlo."""
        if time.time() >= self.limite or not self.propio(reg, boton):
            return None
        s, ruta, accion, datos, texto, rol = boton[:6]
        antes = self.foto()
        with self.como(rol):
            estado, _, html = s.pedir(accion, datos, "post", desde=ruta)
        traza = (self.web._traza(s.salida) or self.web._traza(html)) if estado >= 500 else ""
        ahora = self.foto()
        forma = self.web._forma(accion)
        que = (f"{'volver a ' if primera else ''}pulsar «{texto[:30]}» en {ruta}{f' como {rol[0]}' if rol else ''}{cuando} "
               f"(POST {accion}{self.donde(accion)})")
        if estado >= 500:
            self.apuntar((forma, "500"), que, estado, traza)
        ajeno = _ajeno(reg["inicio"], ahora[1])
        nombres = {f.get("id"): f.get("nombre") for f in ahora[1].get("productos", {}).values()}
        for p, q in ahora[0].items():
            sube = q - antes[0].get(p, 0)
            devuelto = reg["devuelto"][p] = reg["devuelto"].get(p, 0) + sube
            tomado = reg["tomado"].get(p, 0) + ajeno.get(p, 0)
            if sube <= 1e-9 or devuelto <= tomado + 1e-6:
                continue
            if cuando.startswith((CON_CANCELADO, ELIGIENDO)) and (forma, "stock", "") in self.vistos:  # el mismo fallo de antes
                continue
            if cuando == TRAS_QUITAR and devuelto - sube > tomado + 1e-6:  # ya sobraba al quitar: eso ya se dijo
                continue
            self.apuntar((forma, "stock", cuando), que, pista=(
                f"las existencias de «{nombres.get(p, p)}» suben de más: han vuelto {devuelto:g} y solo habían salido {tomado:g}. Cada "
                "línea se devuelve una sola vez: cuentas.quitar y cuentas.anular ya lo hacen (no llames además a inventario.mover), "
                "y no muevas existencias antes de que acepten"))
        if primera and not any(k[:2] == (forma, "stock") for k in self.vistos) and _una_vez(accion, texto, primera):
            for p, q in ahora[0].items():
                if abs(q - antes[0].get(p, 0)) > 1e-6:
                    self.apuntar((forma, "stock", cuando), que, pista=(
                        f"las existencias de «{nombres.get(p, p)}» vuelven a cambiar al repetirlo (de {antes[0].get(p, 0):g} a {q:g}): "
                        "anular, cancelar o quitar se hace una sola vez; comprueba que no esté ya hecho antes de mover existencias"))
        if viva := _cuenta_viva(antes[1], ahora[1], _id(reg["ficha"])):
            self.apuntar((forma, "cuenta"), que, pista=(
                f"queda cancelado pero su cuenta n.º {viva[0]} sigue viva con {viva[1]} cargo(s) por cobrar: al cancelar hay que "
                "anular la cuenta siempre (cuentas.anular), haya o no pagos"))
        return antes, ahora

    def apuntar(self, clave: tuple, que: str, estado: int = 200, traza: str = "", pista: str | None = None) -> None:
        if clave not in self.vistos:
            self.vistos.add(clave)
            self.errores.append({"que": que, "estado": estado, "traza": traza, "datos": "", **({"pista": pista} if pista else {})})

    def mapa(self) -> list:
        """Las rutas que no son GET, de la regla más larga a la más corta."""
        if self.rutas is None:
            arboles = {}
            for p in archivos(self.raiz, ".py"):
                try:
                    arboles[p] = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
                except (OSError, SyntaxError, ValueError):
                    continue
            self.rutas = sorted(rutas_de(arboles), key=lambda r: -len(r.regla))
        return self.rutas

    def donde(self, accion: str) -> str:
        """«; propio/taller.py:12, quitar» de la ruta que atiende esa dirección."""
        for r in self.mapa():
            patron = "[^/]+".join(map(re.escape, re.split(r"<[^>]+>|\{[^}]+\}", r.regla.rstrip("/"))))
            if patron and re.search(patron + "/?$", accion.split("?")[0]):
                return f"; {r.donde.relative_to(self.raiz).as_posix()}:{r.funcion.lineno}, {r.funcion.name}"
        return ""

    def todo(self) -> None:
        fichas: dict[str, tuple] = {}  # una de cada forma, las de la app primero
        for ficha, accion in sorted(self.dueno.fichas, key=lambda f: not self.dueno._es_propia(f[1])):
            if not NUNCA.search(f"{ficha} {accion}"):
                fichas.setdefault(self.web._forma(ficha), (ficha.split("?")[0], accion))
        con_algo = []
        for ficha, accion in fichas.values():
            lineas = any(a.startswith(ficha + "/") for _, a, _ in self.formularios(self.dueno, ficha)[1])
            if lineas or self.botones_de(ficha):
                con_algo.append((not lineas, ficha, accion))
        for _, ficha, accion in sorted(con_algo, key=lambda x: x[0])[:MAX_REGISTROS]:
            if time.time() < self.limite:
                self.registro(ficha, accion)

    def registro(self, ficha: str, accion: str) -> None:
        # 1. quitar sus líneas, reenviar lo mismo (doble clic, volver atrás) y después anularlo o cancelarlo
        if not (reg := self.nuevo(ficha, accion)):
            return
        quitados = False
        for b in [b for b in self.botones_de(reg["ficha"]) if _es_linea(b[2], b[4], _id(reg["ficha"]))][-4:]:
            if fotos := self.pulsar(reg, b):
                quitados = True
                self.pulsar(reg, b, primera=fotos)
        if quitados:
            if finales := _anulan(self.botones_de(reg["ficha"]), reg["ficha"]):
                self.pulsar(reg, finales[0], TRAS_QUITAR)
            elif (cuenta := self.cuenta_de(reg["ficha"])) and (anular := _anulan(self.botones(cuenta), cuenta)):
                self.pulsar(reg, anular[0], TRAS_QUITAR)
        # 2. anular su cuenta y pulsar después los «Quitar» que ya estaban en pantalla
        if (reg := self.nuevo(ficha, accion)) and (cuenta := self.cuenta_de(reg["ficha"])):
            de_cuenta = self.botones(cuenta)
            lineas = [b for b in [*de_cuenta, *self.botones_de(reg["ficha"])] if _es_linea(b[2], b[4], _id(b[1]))]
            if (anular := _anulan(de_cuenta, cuenta)) and (fotos := self.pulsar(reg, anular[0])):
                self.pulsar(reg, anular[0], primera=fotos)
                if any(t == "cuentas" for t, _ in _muertas(fotos[0][1], fotos[1][1])):
                    for b in lineas[-4:]:
                        self.pulsar(reg, b, CON_ANULADA)
                self.otra_respuesta(ficha, accion, anular[0], de_cuenta=True)
        # 3. anularlo o cancelarlo a él
        if not (reg := self.nuevo(ficha, accion)):
            return
        botones = self.botones_de(reg["ficha"])
        lineas = [b for b in botones if _es_linea(b[2], b[4], _id(reg["ficha"]))]
        finales = sorted((b for b in botones if b not in lineas), key=lambda b: not ANULA.search(f"{b[2]} {b[4]}"))
        if finales and (fotos := self.pulsar(reg, finales[0])):
            self.pulsar(reg, finales[0], primera=fotos)
            if _muertas(fotos[0][1], fotos[1][1]):
                for b in lineas[-4:]:
                    self.pulsar(reg, b, CON_CANCELADO)
            self.otra_respuesta(ficha, accion, finales[0])

    def otra_respuesta(self, ficha: str, accion: str, boton: tuple, de_cuenta: bool = False) -> None:
        """Lo mismo, con la otra respuesta a «¿devolver lo cobrado?», en otro registro nuevo."""
        if not boton[6] or not (reg := self.nuevo(ficha, accion)):
            return
        ruta = self.cuenta_de(reg["ficha"]) if de_cuenta else reg["ficha"]
        botones = [] if not ruta else self.botones(ruta) if de_cuenta else self.botones_de(ruta)
        if b := next((b for b in botones if b[6] and self.web._forma(b[2]) == self.web._forma(boton[2])), None):
            self.pulsar(reg, (*b[:3], b[6][0], *b[4:6], None), ELIGIENDO + b[6][1])


def _id(ruta: str) -> int:
    m = re.search(r"/(\d+)$", ruta.split("?")[0])
    return int(m[1]) if m else 0


def _otro(valor: str, n: int) -> str:
    """El relleno del recorrido, distinto."""
    return {"Prueba": f"Prueba {n}", "prueba@example.com": f"prueba{n}@example.com", "600000000": f"6{n:08d}"}.get(valor, valor)


def _tablas_de(seg: str, tablas) -> list[str]:
    """Las tablas que guardan lo que va detrás de /seg/ en una dirección."""
    formas = {seg, seg + "s", seg + "es", seg.removesuffix("s"), seg.removesuffix("es")} if seg else set()
    return [t for t in tablas if t.lower() in formas]


def _nombra(seg: str, tabla: str) -> bool:
    """«quitar_servicio» habla de orden_servicios: coincide la última palabra de cada uno."""
    return bool(_tablas_de(re.split(r"[_-]", seg)[-1], [tabla.lower().split("_")[-1]]))


def _colgadas(nuevas: dict, tablas: dict) -> dict:
    """{tabla: ids} de las filas nuevas que cuelgan de otra nueva: su orden_id es el de la orden que se acaba de crear."""
    res = {}
    for t, ids in nuevas.items():
        if not ids or t.lower() in NO_LINEAS:
            continue
        for k, f in tablas[t].items():
            if (suyo := f.get("id", k)) in ids and any(
                    col.lower().endswith("_id") and any(v in nuevas[p] for p in _tablas_de(col[:-3].lower(), nuevas) if p != t)
                    for col, v in f.items()):
                res.setdefault(t, set()).add(suyo)
    return res


def _nuevas(antes: dict, ahora: dict) -> dict:
    """{tabla: ids} de las filas que no estaban."""
    res = {}
    for t, filas in ahora.items():
        if (previas := antes.get(t)) is not None:
            tope = max(previas, default=0)
            res[t] = {f.get("id", k) for k, f in filas.items() if k > tope}
    return res


def _creado(antes: dict, ahora: dict, ficha: str) -> bool:
    """¿Esa ficha es de una fila que no estaba? Volver a una lista no es haber dado de alta: la del id más alto ya existía."""
    partes = ficha.split("?")[0].split("/")
    nuevas = _nuevas(antes, ahora)
    tablas = _tablas_de(partes[-2].lower() if len(partes) > 1 else "", nuevas) or [t for t in nuevas if t.lower() not in NO_LINEAS]
    return any(_id(ficha) in nuevas[t] for t in tablas)


def _es_linea(accion: str, texto: str, rid: int) -> bool:
    """Quita una línea (y no el registro entero): lo dice el botón o la dirección lleva otro número que el suyo."""
    return bool(SOLO_LINEA.search(f"{accion} {texto}")) or re.findall(r"/(\d+)(?=/|\?|$)", accion) != [str(rid)]


def _anulan(botones: list, ruta: str) -> list:
    """Los que anulan o cancelan lo de esa página entero."""
    return [b for b in botones if not _es_linea(b[2], b[4], _id(ruta)) and ANULA.search(f"{b[2]} {b[4]}")]


def _una_vez(accion: str, texto: str, primera: tuple) -> bool:
    """¿Repetirlo no puede cambiar nada? Anular o cancelar algo entero, o quitar una línea que ya quedó quitada (no un «quitar
    uno» de una línea que sigue)."""
    numeros = re.findall(r"/(\d+)(?=/|\?|$)", accion)
    todo = f"{accion} {texto}"
    if ANULA.search(todo) and not SOLO_LINEA.search(todo) and len(numeros) <= 1:
        return True
    antes, ahora = primera[0][1], primera[1][1]
    return bool(numeros) and any(f.get("id", k) == int(numeros[-1]) and (k not in ahora.get(t, {}) or _muerta(ahora[t][k]))
                                 for t, filas in antes.items() if t.lower() not in NO_LINEAS and TABLA_LINEA.search(t)
                                 for k, f in filas.items())


def _boton(web, f: dict, accion: str) -> tuple[list, str] | None:
    """(datos, texto) si ese formulario quita, anula o cancela: por una opción de su lista, por su botón o por su dirección."""
    datos = web._rellenar(f, date.today().isoformat())
    if datos is None:
        return None
    if re.search(r"/\d", accion):  # el estado de algo que ya existe: elegir «Cancelar» y guardar
        for c in f["campos"]:
            for o in c["opciones"] if c["tipo"] == "select" and c.get("name") else []:
                if MUERTO.search(o["texto"]) or MUERTO.search(web._valor_opcion(o)):
                    return [(k, web._valor_opcion(o) if k == c["name"] else v) for k, v in datos], " ".join(o["texto"].split())
    botones = [c for c in f["campos"] if c["tipo"] in ("submit", "image")]
    textos = [" ".join((c.get("texto") or c.get("value") or "").split()) for c in botones]
    for c, texto in zip(botones, textos):
        if DESHACER.search(f"{texto} {c.get('value', '')}"):
            nombre = c.get("name")
            return [d for d in datos if d[0] != nombre] + ([(nombre, c.get("value", ""))] if nombre else []), texto
    return (datos, next(iter(textos), "Quitar")) if DESHACER.search(accion) else None


def _otra_opcion(web, f: dict, datos: list) -> tuple[list, str] | None:
    """(datos, «devolver=no») con la otra respuesta de un Sí/No sobre devolver lo cobrado."""
    for c in f["campos"]:
        nombre = c.get("name") or ""
        if c["tipo"] not in ("select", "radio") or not DEVOLVER.search(nombre):
            continue
        valores = ([web._valor_opcion(o) for o in c["opciones"] if not o["desactivada"]] if c["tipo"] == "select" else
                   [x.get("value") or "on" for x in f["campos"] if x["tipo"] == "radio" and x.get("name") == nombre])
        sino = [v for v in valores if SI_NO.match(v.strip())]
        if len(sino) > 1 and (actual := dict(datos).get(nombre)) in sino:
            otra = next((v for v in sino if v != actual), actual)
            return [(k, otra if k == nombre else v) for k, v in datos], f"{nombre}={otra}"
    return None


def _muerta(fila: dict) -> bool:
    return any(c in ("estado", "status") and bool(MUERTO.search(str(v))) or bool(MARCA.search(c)) and v not in (None, 0, "", "0")
               or c == "activo" and v == 0 for c, v in fila.items())


def _muertas(antes: dict, ahora: dict) -> list[tuple[str, dict]]:
    """(tabla, fila) de lo que entre las dos fotos quedó anulado, cancelado o dado de baja."""
    return [(t, f) for t, filas in ahora.items() for k, f in filas.items()
            if k in antes.get(t, {}) and _muerta(f) and not _muerta(antes[t][k])]


def _ajeno(inicio: dict, ahora: dict) -> dict:
    """Por producto, lo que había en líneas de antes de las nuestras y ahora está quitado, rebajado o anulado: que vuelva es
    lo correcto. El máximo entre tablas, porque la misma pieza puede constar en dos."""
    muertas = [(t, f.get("id")) for t, f in _muertas(inicio, ahora)]
    res: dict = {}
    for t, filas in inicio.items():
        if t in NO_LINEAS or not filas or not {"producto_id", "cantidad"} <= next(iter(filas.values())).keys():
            continue
        de_tabla: dict = {}
        for k, v in filas.items():
            f = ahora.get(t, {}).get(k)
            padre = any(c.endswith("_id") and c not in ("producto_id", "sucursal_id", "usuario_id")
                        and any(i == v[c] and tp.startswith(c[:-3]) for tp, i in muertas) for c in v)
            fuera = f is None or padre or _muerta(f) and not _muerta(v)
            if (q := (v["cantidad"] or 0) - (0 if fuera else f["cantidad"] or 0)) > 0:
                de_tabla[v["producto_id"]] = de_tabla.get(v["producto_id"], 0) + q
        for p, q in de_tabla.items():
            res[p] = max(res.get(p, 0), q)
    return res


def _compartida(ahora: dict, tabla: str, rid: int, cuenta: int) -> bool:
    """¿Otro registro vivo usa también esa cuenta (dos pedidos de la misma mesa)? Entonces no hay que anularla entera."""
    return any(f.get("cuenta_id") == cuenta and not (t == tabla and f.get("id") == rid) and not _muerta(f)
               and (t == tabla or "estado" in f or "status" in f)
               for t, filas in ahora.items() if t not in ("cuentas", "cargos") for f in filas.values())


def _cuenta_viva(antes: dict, ahora: dict, rid: int) -> tuple[int, int] | None:
    """(cuenta, cargos) si el registro rid acaba de quedar cancelado y su cuenta, que es solo suya, sigue viva y con cargos."""
    for t, f in _muertas(antes, ahora):
        if t == "cuentas" or f.get("id") != rid or not any(MUERTO.search(str(f.get(c))) for c in ("estado", "status")):
            continue
        tabla = t.lower()
        for c in ahora.get("cuentas", {}).values():
            origen, de = str(c.get("origen") or "").lower(), c.get("origen_id")
            # suya: la cuenta dice que es de él, o él apunta a ella y ella no dice que es de otra cosa (la mesa 3)
            suya = (de == rid and tabla in (origen, origen + "s", origen + "es")
                    or c["id"] == f.get("cuenta_id") and (de in (None, "", 0) or de == rid and tabla.startswith(origen.split("_")[0])))
            cargos = sum(g["cuenta_id"] == c["id"] and (g["cantidad"] or 0) * (g.get("precio") or 0) > 0
                         for g in ahora.get("cargos", {}).values())
            if suya and not c.get("anulada_en") and cargos and not _compartida(ahora, t, rid, c["id"]):
                return c["id"], cargos
    return None
