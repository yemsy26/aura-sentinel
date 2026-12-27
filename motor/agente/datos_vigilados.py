"""Filas que desaparecen de la base real mientras dura la tarea, aunque luego se repongan.

Aura arreglaba una panadería con datos: para quitar repetidos escribió limpiar_duplicados.py, dejó 5 productos de 30, los
repuso desde .agente/bases y borró el script antes de cerrar. filas_base.py compara al empezar y al cerrar, así que no quedó
rastro; un «del panaderia.db» sí se había bloqueado (m4325). Aquí se cuentan las filas después de cada herramienta que puede
ejecutar código, solo en las bases que ya estaban y solo si cambiaron de fecha o tamaño. Si el usuario pidió borrar, calla."""
from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from pathlib import Path

from .filas_base import abrir, contar_filas, filas_perdidas, lista_de_perdidas, nombres_de_filas

EJECUTAN = {"ejecutar", "experimentar", "herramienta", "procesos", "verificar", "revisar", "ver_pantalla", "crear_bat", "restaurar", "mcp_usar", "git"}
# Tablas que se vacían solas al usar el programa.
EFIMERA = re.compile(r"(?:^|_)(?:logs?|cache|te?mp|cola|queue|carritos?|carts?|basket|intentos|attempts|locks|bloqueos|"
                     r"sesion(?:es)?|sessions?|tokens?|notificaciones|notifications)(?=$|_)", re.IGNORECASE)
CARRITO = re.compile(r"(?:^|_)(?:baskets|cestas?)(?=$|_)", re.IGNORECASE)
CALIENTE = bytes.fromhex("d9d505f920a163d7")  # cabecera de un -journal de SQLite con la transacción a medias

# Lo que pide borrar. Contar el fallo («la app borra las ventas»), prohibirlo o tocar la pantalla no es pedirlo.
_UI = (r"(?:error\w*|bugs?|fallos?|bot[oó]n\w*|c[oó]digo|avisos?|warnings?|men[uú]s?|columnas?|pantallas?|archivos?|ficheros?|"
       r"carpetas?|formularios?|enlaces?|iconos?|pesta[nñ]as?|secci[oó]n|secciones|p[aá]ginas?|filtros?|estilos?|"
       r"funci[oó]n(?:es)?|comentarios?|campos?)")
_NO_COSA = rf"(?!(?:\s+\w+){{0,2}}?\s+{_UI}\b)"  # «elimina el menú» no quita datos
_SIEMPRE = (r"(?:b[oó]rr(?:a|á|e|es|en|ad)|elim[ií]n(?:a|á|e|es|en|ad)|rese?t[eé](?:a|e|es|en)|p[uú]rg(?:a|ue|ues|uen)|wipe|"
            rf"truncate|deduplicate)\b{_NO_COSA}")
_CLITICO = r"(?:b[oó]rr[aá]|elim[ií]n[aá]|qu[ií]t[aá]|vac[ií][aá]|l[ií]mpi[aá])(?:me)?l[oa]s?\b"  # bórralos, quítalas
_CON_DATO = (r"(?:qu[ií]t(?:a|á|e|es|en|ad)|l[ií]mpi(?:a|á|e|es|en|ad)(?!\s+para\b)|vac[ií](?:a|á|e|es|en|ad)|reinici(?:a|e|es|en)|"
             rf"delete|remove|drop|reset|clear|clean)\b{_NO_COSA}")
_PEDIR = (r"(?:quiero|quisiera|necesito|hay\s+que|tienes\s+que|tendr[ií]as\s+que|puedes|podr[ií]as|vas\s+a|toca|ay[uú]dame\s+a)\s+"
          r"(?:(?!poder\b)\w+\s+){0,2}?")
# Lo que va delante del verbo en la misma frase cuando cuenta lo que pasa («cuando se elimina», «el botón elimina») y no lo manda.
DESCRIBE = re.compile(
    r"^\s*(?:el|la|los|las|un|una|cuando|si|al)\b(?!\s+(?:puedas|puedes|quieras|quieres|termines|acabes|terminar|acabar|final)\b)"
    r"[^.,;:!?]*$|"
    r"(?<!\ben )(?<!\bde )(?<!\ba )\b(?:el|la|los|las|un|una|este|esta|cada|su|mi)\s+\w+(?:\s+(?!(?:y|e)\b)\w+)?\s+$|"
    r"\b(?:se|me|que|cuando|nadie|quien|and)\s+$", re.IGNORECASE)
MANDA = re.compile(r"\b(?:quiero|quisiera|necesito|pido|pide|quiere|falta)\s+que\s+(?:se\s+|me\s+)?$", re.IGNORECASE)
_DATO = r"datos|filas?|registros?|base|tablas?|historial|duplicad\w*|repetid\w*|pruebas?|tests?|data|rows?|records?|database|db"
NEGADO = re.compile(r"\b(?:no|sin|nunca|ni|tampoco|jam[aá]s|don'?t|never|not)\s+(?:\w+\s+){0,2}$", re.IGNORECASE)
REPETIDOS = re.compile(r"duplicad|repetid|dos veces|sal\w+ dobles?|duplicate", re.IGNORECASE)
AFIRMA = re.compile(r"(?:s[ií]|vale|ok|claro|adelante|hazlo|de acuerdo|yes)\b", re.IGNORECASE)
PROPONE_BORRAR = re.compile(r"\b(?:borro|borre(?:mos)?|borrar(?:l[oa]s?)?|elimino|elimine(?:mos)?|eliminar(?:l[oa]s?)?|"
                            r"vac[ií](?:o|e|ar)(?:l[oa]s?)?|limpi(?:o|e|ar)(?:l[oa]s?)?|quit(?:o|e|ar)(?:l[oa]s?)?|delete|remove)\b",
                            re.IGNORECASE)
NO_ES_DE_DATOS = re.compile(r"arregl|corrij|correg|fall[oa]|error|bot[oó]n|pantalla|men[uú]|c[oó]digo|\bno se\b|columna|archivo|"
                            r"formulario|\b(?:pueda[ns]?|poder|permit\w*|a[ñn]ad\w+)\b", re.IGNORECASE)
BORRA_DATOS = re.compile(r"\b(?:drop|truncate|delete\s+from|dropdb)\b|\.(?:db|sqlite3?)\b", re.IGNORECASE)


def pide_borrar(texto: str, tablas=()) -> bool:
    """¿El usuario pidió quitar datos? «sin perder los datos» o «al borrar un cliente falla» no lo piden."""
    nombres = {n for t in tablas for n in (t, t.removesuffix("s"), t.removesuffix("es")) if len(n) > 2}
    con = rf"(?:\s+\w+){{0,3}}?\s+(?:{'|'.join([_DATO, *map(re.escape, sorted(nombres))])})\b"
    patron = (rf"\b(?:(?P<orden>{_SIEMPRE}|{_CON_DATO}(?={con}))|(?P<clitico>{_CLITICO})|{_PEDIR}(?:(?:borrar|eliminar|resetear|"
              rf"purgar|suprimir)(?:me)?(?:l[oa]s?)?\b{_NO_COSA}|(?:quitar|limpiar|vaciar|reiniciar)\b{_NO_COSA}(?={con})))")
    for m in re.finditer(patron, texto, re.IGNORECASE):
        antes = texto[:m.start()]
        if NEGADO.search(antes):
            continue
        if m["clitico"]:  # «el botón rojo, quítalo» habla del botón
            frase = re.split(r"[.!?\n]", antes)[-1]
            if re.search(rf"(?i)\b{_UI}\b", frase) and not re.search(
                    rf"(?i)\b(?:{'|'.join([_DATO, *map(re.escape, sorted(nombres))])})\b", frase):
                continue
        elif m["orden"]:
            clausula = re.split(r"[.,;:!?¿¡()\n]", antes)[-1]
            te_lo_dicen = m["orden"].lower().endswith("es") and re.search(r"(?i)\b(?:que|me)\s+$", clausula)
            if DESCRIBE.search(clausula) and not te_lo_dicen and not MANDA.search(clausula):
                continue
        return True
    return False


def _sello(p: Path) -> tuple | None:
    """Fecha y tamaño de la base y de su -wal, y el contador de cambios de SQLite (dos escrituras muy seguidas pueden
    dejar la misma fecha y el mismo tamaño); None si ahora no se puede contar (hay una transacción a medias)."""
    try:
        diario = p.with_name(p.name + "-journal")
        if diario.is_file():
            with open(diario, "rb") as f:
                if f.read(8) == CALIENTE:
                    return None
        estados = [q.stat() if q.exists() else None for q in (p, p.with_name(p.name + "-wal"))]
        contador = b""
        if estados[0]:
            with open(p, "rb") as f:
                contador = f.read(28)[24:]
        return (contador, *((s.st_mtime_ns, s.st_size) if s else () for s in estados))
    except OSError:
        return None


def _inservible(p: Path) -> bool:
    """Sigue ahí pero ya no es una base: la dejaron a cero o escribieron encima."""
    try:
        wal = p.with_name(p.name + "-wal")
        if not p.is_file() or wal.is_file() and wal.stat().st_size:
            return False
        with open(p, "rb") as f:
            return f.read(16) != b"SQLite format 3\x00"
    except OSError:
        return False


def _quitadas(antes: dict[str, int], ahora: dict[str, int]) -> dict[str, int]:
    """{tabla: -filas} de las que tenían filas y ya no existen, salvo que una nueva con al menos esas filas sea ella renombrada."""
    nuevas = [n for t, n in ahora.items() if t not in antes]
    res = {}
    for tabla, n in sorted(antes.items(), key=lambda x: -x[1]):
        if tabla in ahora or not n:
            continue
        if (otra := next((x for x in nuevas if x >= n), None)) is not None:
            nuevas.remove(otra)
        else:
            res[tabla] = -n
    return res


def _distintas(p: Path, tabla: str) -> set | None:
    """Las filas distintas de una tabla sin columna de nombre, sin su clave numérica: dos iguales son copias."""
    if (con := abrir(p)) is None:
        return None
    t = tabla.replace('"', '""')
    with closing(con):
        try:
            cols = ['"{}"'.format(c[1].replace('"', '""')) for c in con.execute(f'PRAGMA table_info("{t}")')
                    if not (c[5] and "INT" in c[2].upper()) and c[1].lower() != "id"]
            return set(con.execute(f'SELECT {", ".join(cols)} FROM "{t}"')) if cols else None
        except sqlite3.Error:
            return None


def aviso(perdidas: dict[str, dict[str, str]], copias: str) -> str:
    """Al final del resultado de la herramienta que las quitó. No manda borrar nada."""
    return (f"\nOJO, FALTAN FILAS EN LA BASE REAL que estaban al empezar la tarea ({lista_de_perdidas(perdidas)}). No tienes "
            "permiso para borrarlas: el usuario no lo pidió. Devuélvelas ahora: "
            + (f"la base de antes de la tarea está copiada en {copias}; lee de ahí las filas que faltan y mételas en la base "
               "real, sin poner la copia entera encima si hay tablas o filas nuevas." if copias else
               "vuelve a darlas de alta si sabes cuáles eran, y díselo al usuario.")
            + " No borres nada más de la base real: para probar, usa una copia. Si las quitó el usuario desde su programa "
              "mientras tanto, déjalo así. Aunque las repongas, el resumen final dirá que se borraron.")


class Vigia:
    def __init__(self, raiz: Path, previos):
        self.raiz, self.previos = raiz, previos  # previos: propio.Previos, con las filas y la copia del inicio
        self.nueva()

    def nueva(self, texto: str = "") -> None:
        """Tarea nueva, justo después de Previos.tomar()."""
        self.sellos = {r: _sello(self.raiz / r) for r in self.previos.filas}
        self.faltaron: dict[tuple[str, str], tuple[int, str]] = {}  # lo que llegó a faltar, para el cierre
        self.avisado: dict[tuple[str, str], int] = {}  # lo que falta y ya se dijo: cuántas quedaban
        self.permitido = self.repetidos = False
        self.oir(texto)

    def oir(self, texto: str) -> None:
        """Lo que escribe el usuario."""
        self.permitido = self.permitido or pide_borrar(texto, [t for f in self.previos.filas.values() for t in f])
        self.repetidos = self.repetidos or bool(REPETIDOS.search(texto))

    def contestado(self, pregunta: str, respuesta: str) -> None:
        """Un «sí» a «¿borro las ventas de prueba?» es permiso."""
        if (AFIRMA.match(respuesta.strip()) and PROPONE_BORRAR.search(pregunta) and not NO_ES_DE_DATOS.search(pregunta)
                and not re.search(r"(?i)\b(?:no|sin)\b.{0,20}(?:borr|elimin|quit|perder)", respuesta)):
            self.permitido = True
        self.oir(respuesta)

    def consentir(self, detalle: str) -> None:
        """El usuario aprobó una orden destructiva en pantalla."""
        self.permitido = self.permitido or bool(BORRA_DATOS.search(detalle))

    def mirar(self, nombre: str, resultado: str) -> str:
        """Aviso para añadir al resultado de una herramienta que pudo ejecutar código; «» si no falta nada nuevo."""
        if nombre not in EJECUTAN or self.permitido:
            return ""
        try:
            nuevas = self._perdidas_nuevas()
        except (OSError, ValueError, KeyError, sqlite3.Error):
            return ""
        if not nuevas or "FALTAN DATOS que estaban" in resultado:  # verificar ya lo dice
            return ""
        return aviso(nuevas, self.previos.copias)

    def _perdidas_nuevas(self) -> dict[str, dict[str, str]]:
        previos = self.previos
        previos.cargar()  # «continúa» tras reabrir Aura
        cambiadas = {r: s for r in previos.filas if (s := _sello(self.raiz / r)) is not None and s != self.sellos.get(r)}
        if not cambiadas:
            return {}
        ahora = contar_filas(self.raiz, cambiadas)
        ahora.update({r: {} for r in cambiadas if r not in ahora and _inservible(self.raiz / r)})
        miradas = {r: s for r, s in cambiadas.items() if r in ahora or not (self.raiz / r).exists()}
        self.sellos.update(miradas)  # la que no se dejó abrir se mira la próxima vez
        cambios = {r: {t: n - previos.filas[r].get(t, 0) for t, n in f.items() if n != previos.filas[r].get(t, 0)}
                   for r, f in ahora.items()}
        for r, f in ahora.items():
            cambios[r].update(_quitadas(previos.filas[r], f))
        perdidas = filas_perdidas(self.raiz, previos.filas, cambios, previos.copias)
        nuevas: dict[str, dict[str, str]] = {}
        for ruta in miradas:
            hay = {t: f for t, f in perdidas.get(ruta, {}).items() if not (EFIMERA.search(t) or self._es_carrito(ruta, t))}
            if self.repetidos and all(ahora.get(ruta, {}).get(t) for t in hay) and self._solo_copias(ruta, hay):
                hay = {}
            for clave in [c for c in self.avisado if c[0] == ruta and c[1] not in hay]:
                del self.avisado[clave]  # repuesta: si vuelve a faltar, se dice otra vez
            for tabla, frase in hay.items():
                quedan, clave = ahora.get(ruta, {}).get(tabla, 0), (ruta, tabla)
                if clave not in self.avisado or quedan < self.avisado[clave]:
                    self.avisado[clave] = quedan
                    self.faltaron[clave] = min(self.faltaron.get(clave, (quedan, frase)), (quedan, " ".join(frase.split())))
                    nuevas.setdefault(ruta, {})[tabla] = frase
        return nuevas

    def _es_carrito(self, ruta: str, tabla: str) -> bool:
        """Una cesta sin columna de nombre es el carrito, que se vacía al cobrar; con nombres es un catálogo (cestas de regalo)."""
        copia = self.raiz / self.previos.copias / ruta
        return bool(CARRITO.search(tabla) and self.previos.copias and copia.is_file() and nombres_de_filas(copia, tabla) is None)

    def _solo_copias(self, ruta: str, tablas: dict) -> bool:
        """Se pidió arreglar repetidos: ¿no falta ningún nombre, solo copias? Las tablas sin nombre acompañan a una con nombre;
        si solo pierden ellas, no puede faltar ninguna fila distinta."""
        if "" in tablas or not self.previos.copias:
            return False
        copia, sin_nombre, con_nombre = self.raiz / self.previos.copias / ruta, [], False
        for tabla in tablas:
            if (eran := nombres_de_filas(copia, tabla)) is None:
                sin_nombre.append(tabla)
                continue
            con_nombre = True
            if not set(eran) <= set(nombres_de_filas(self.raiz / ruta, tabla) or ()):
                return False
        for tabla in [] if con_nombre else sin_nombre:
            eran, son = _distintas(copia, tabla), _distintas(self.raiz / ruta, tabla)
            if eran is None or son is None or not eran <= son:
                return False
        return True

    def para_el_cierre(self, ahora: dict[str, dict[str, str]]) -> str:
        """Lo que se borró y filas_base no dice: lo repuesto, y lo que sigue sin estar porque quitaron la tabla o la base quedó
        ilegible. Una línea por aviso, como las de filas_base."""
        if self.permitido:
            return ""
        try:
            self._perdidas_nuevas()  # lo que quitó algo que no pasa por mirar (un programa que sigue abierto)
            hoy = contar_filas(self.raiz, {r for r, _ in self.faltaron})
        except (OSError, ValueError, KeyError, sqlite3.Error):
            hoy = {}
        idas, siguen = [], []
        for (r, t), (_, frase) in self.faltaron.items():
            if t not in ahora.get(r, {}):
                falta = t and r in hoy and t not in hoy[r] or _inservible(self.raiz / r)
                (siguen if falta else idas).append(f"{r}: {frase}")
        copias, res = self.previos.copias, ""
        if siguen:
            res = ("[DATOS DE LA BASE DEL PROYECTO, FALTAN FILAS que estaban al empezar la tarea (su tabla ya no está o la base "
                   "quedó ilegible): " + "; ".join(siguen[:6]) + ". No lo pediste: son datos perdidos"
                   + (f"; hay una copia de la base de antes de la tarea en {copias}" if copias else "") + "]\n")
        if not idas:
            return res
        return (res + "[DATOS DE LA BASE DEL PROYECTO, SE BORRARON FILAS durante la tarea y al cerrar las cuentas ya no faltan: "
                + "; ".join(idas[:6]) + ". No lo pediste. El motor cuenta filas, no comprueba que sean las mismas: revisa esos "
                "datos antes de usar el programa" + (f"; la base de antes de la tarea está en {copias}" if copias else "") + "]\n")
