"""Las cuentas con las que se entra a una web del proyecto: quién hay, con qué rol y con qué contraseña probar (m4311).

El caso: una entrega daba error 500 al encargado en su página de informes. Nadie lo vio porque la web solo se probaba entrando
como administrador. Los roles están escritos en la base de datos; las contraseñas, en el propio proyecto (README, datos de ejemplo).

Aquí solo se lee: entrar y abrir páginas es cosa de recorrido_web.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

CAMPO_USUARIO = re.compile(r"(?i)^(?:user|usuario|username|user_name|nombre_usuario|nombre_de_usuario|login|cuenta)$")
CAMPO_CORREO = re.compile(r"(?i)^(?:e?_?mail|correo(?:_electronico)?)$")
CAMPO_CLAVE = re.compile(r"(?i)pass|clave|contras")
CAMPO_ROL = re.compile(r"(?i)^(?:rol|role|perfil|cargo|tipo|tipo_usuario|user_type)(_id)?$")
CAMPO_JEFE = re.compile(r"(?i)^(?:es|is)_?admin(?:istrador)?$")
CAMPO_ACTIVO = re.compile(r"(?i)^(?:activo|active|is_active|habilitado|enabled)$")
SQLITE = (".db", ".sqlite", ".sqlite3")
FUERA = {".venv", "venv", "node_modules", ".git", "__pycache__", ".agente", "dist", "build", "target"}
MAX_USUARIOS = 200  # una base con clientes registrados no es una lista de cuentas de ejemplo
MAX_ROLES, MAX_POR_ROL, MAX_CLAVES = 4, 2, 3


def _roles(con: sqlite3.Connection, tablas: list[str]) -> dict[str, str]:
    """id -> nombre de la tabla de roles, si el rol se guarda como un número."""
    for tabla in tablas:
        if not re.fullmatch(r"(?i)rol|roles|role|perfil|perfiles|cargo|cargos", tabla):
            continue
        columnas = [c[1] for c in con.execute(f'PRAGMA table_info("{tabla}")')]
        nombre = next((c for c in columnas if re.fullmatch(r"(?i)nombre|name|rol|role|codigo|titulo", c)), None)
        if nombre and "id" in columnas:
            return {str(i): str(n) for i, n in con.execute(f'SELECT "id", "{nombre}" FROM "{tabla}"')}
    return {}


def _cuentas_de(con: sqlite3.Connection) -> list[dict]:
    tablas = [t for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'") if '"' not in t]
    for tabla in tablas:
        columnas = [c[1] for c in con.execute(f'PRAGMA table_info("{tabla}")')]
        usuario = next((c for c in columnas if CAMPO_USUARIO.match(c)), None)
        correo = next((c for c in columnas if CAMPO_CORREO.match(c)), None)
        rol = next((c for c in columnas if CAMPO_ROL.match(c)), None) or next((c for c in columnas if CAMPO_JEFE.match(c)), None)
        if not (usuario or correo) or not rol or not any(CAMPO_CLAVE.search(c) for c in columnas):
            continue
        activo = next((c for c in columnas if CAMPO_ACTIVO.match(c)), None)
        pedir = ", ".join(f'"{c}"' if c else "NULL" for c in (usuario, correo, rol, activo))
        filas = con.execute(f'SELECT {pedir} FROM "{tabla}" ORDER BY rowid LIMIT {MAX_USUARIOS + 1}').fetchall()
        if len(filas) > MAX_USUARIOS:
            return []
        nombres = _roles(con, tablas) if rol.lower().endswith("_id") or any(str(f[2]).isdigit() for f in filas) else {}
        cuentas = []
        for u, c, r, a in filas:
            if a is not None and str(a).lower() in ("0", "false", "no"):
                continue
            if CAMPO_JEFE.match(rol):
                r = "administrador" if str(r).lower() in ("1", "true") else "usuario sin permisos de administrador"
            else:
                r = nombres.get(str(r), r)
            if r is None or not str(r).strip() or str(r).isdigit():
                continue
            cuentas.append({"usuario": str(u or ""), "correo": str(c or ""), "rol": str(r).strip()})
        if cuentas:
            return cuentas
    return []


def cuentas_de_la_base(carpeta: Path) -> list[dict]:
    """[{"usuario", "correo", "rol"}] de las bases SQLite de la carpeta: cuentas activas con un rol conocido. Solo lee."""
    salida: list[dict] = []
    for p in sorted(carpeta.rglob("*")):
        if p.suffix.lower() not in SQLITE or FUERA & set(p.relative_to(carpeta).parts) or not p.is_file():
            continue
        try:
            con = sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro", uri=True, timeout=1)
            try:
                salida += [c for c in _cuentas_de(con) if c not in salida]
            finally:
                con.close()
        except sqlite3.Error:  # no es una base, está a medias o bloqueada
            continue
    return salida


def nombres_de_la_base(carpeta: Path) -> set[str]:
    """Usuarios y correos (en minúsculas) de todas las tablas de las bases SQLite de la carpeta que guardan una contraseña,
    activos o no. Solo lee."""
    nombres: set[str] = set()
    for p in sorted(carpeta.rglob("*")):
        if p.suffix.lower() not in SQLITE or FUERA & set(p.relative_to(carpeta).parts) or not p.is_file():
            continue
        try:
            con = sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro", uri=True, timeout=1)
            try:
                for (tabla,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
                    columnas = [c[1] for c in con.execute(f'PRAGMA table_info("{tabla}")')] if '"' not in tabla else []
                    if not any(CAMPO_CLAVE.search(c) for c in columnas):
                        continue
                    for c in [c for c in columnas if CAMPO_USUARIO.match(c) or CAMPO_CORREO.match(c)]:
                        nombres |= {str(v).lower() for (v,) in con.execute(f'SELECT "{c}" FROM "{tabla}" LIMIT 5000') if v}
            finally:
                con.close()
        except sqlite3.Error:
            continue
    return nombres


# Tabla de un README: «| Usuario | Contraseña | Rol |» y debajo una fila por cuenta (m4319: el README daba juan, maria y carlos,
# que nunca se crearon; el motor ni leía esas tablas).
CAB_USUARIO = re.compile(r"(?i)^(?:usuario|user(?:name)?|login|cuenta|correo|e-?mail)$")
CAB_CLAVE = re.compile(r"(?i)^(?:contrase[ñn]a|clave|password|pass|pwd)$")
SEPARADOR_MD = re.compile(r"\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*")
# «Puedes crear estas cuentas…»: no dice que existan, ante la duda no se cuentan.
PARA_CREAR = re.compile(r"(?i)\b(?:crea|cr[ée]alos|crear|cr[ée]alas|a[ñn]ade|agrega|registra|create|add)\b")
# «El sistema crea los siguientes usuarios al iniciar»: dice que existen (m4322: panadero1 y cajero1 no se crearon y nadie lo avisó).
LO_CREA_EL_SISTEMA = re.compile(r"(?i)\b(?:el sistema|la aplicaci[oó]n|la app|el programa|el servidor|se|the system|the app|it)\s+"
                                r"(?:\w+\s+){0,2}?(?:crea|crean|cre[oó]|a[ñn]ade|agrega|registra|creates?|adds?)\b")


def _celdas(linea: str) -> list[str]:
    return [c.strip().strip("*`").strip() for c in linea.strip().strip("|").split("|")]


def parejas_tabla_md(texto: str) -> list[tuple[str, str]]:
    """(usuario, contraseña) de las tablas Markdown con columnas de usuario y de contraseña."""
    lineas, pares = texto.splitlines(), []
    for i in range(len(lineas) - 1):
        if "|" not in lineas[i] or not SEPARADOR_MD.fullmatch(lineas[i + 1]):
            continue
        if any(PARA_CREAR.search(LO_CREA_EL_SISTEMA.sub("", x)) for x in lineas[max(0, i - 3):i]):
            continue
        cab = _celdas(lineas[i])
        iu = next((k for k, c in enumerate(cab) if CAB_USUARIO.match(c)), None)
        ic = next((k for k, c in enumerate(cab) if CAB_CLAVE.match(c)), None)
        if iu is None or ic is None:
            continue
        for fila in lineas[i + 2:]:
            if "|" not in fila:
                break
            celdas = _celdas(fila)
            if len(celdas) == len(cab) and re.fullmatch(r"[A-Za-z][\w.@-]{1,38}", celdas[iu]) \
                    and re.fullmatch(r"[^\s|]{3,39}", celdas[ic]):
                pares.append((celdas[iu], celdas[ic]))
    return pares


def con_que_entrar(cuentas: list[dict], accesos: list[tuple[str, str]], cubiertos: set[str]) -> dict[str, list[dict]]:
    """rol -> cuentas que probar, cada una con sus «pares» (usuario, contraseña), las más probables primero. Solo cuentas que el
    proyecto nombra con alguna contraseña: las de ejemplo, no las personas que ya usan el sistema. Sin los roles de «cubiertos»."""
    por_rol: dict[str, list[dict]] = {}
    for c in cuentas:
        if c["rol"].lower() in cubiertos:
            continue
        nombres = [n for n in (c["usuario"], c["correo"]) if n]
        pares = [(u, k) for u, k in accesos if u in nombres]
        if not pares or (c["rol"] not in por_rol and len(por_rol) >= MAX_ROLES) or len(por_rol.get(c["rol"], [])) >= MAX_POR_ROL:
            continue
        raices = {re.sub(r"[^a-z]+.*", "", n.lower()) for n in nombres} | {c["rol"].lower()}
        raices = {x for x in raices if len(x) >= 4}
        pares.sort(key=lambda par: not any(x in par[1].lower() for x in raices))  # cajero1 -> cajero123
        por_rol.setdefault(c["rol"], []).append({**c, "pares": pares[:MAX_CLAVES]})
    return por_rol


# Parejas (usuario, contraseña) que un texto da con su etiqueta. Las usan verificacion y recorrido_web; viven aquí porque
# verificacion importa recorrido_web y al revés sería un ciclo.
NO_ES_CLAVE = re.compile(r"^\.?[\w-]+\.\w{1,8}$|[/\\()=<>{}]|^[A-Z][A-Z0-9_]+$")  # archivo, ruta, llamada, variable
CAMPOS = {"usuario", "usuarios", "user", "users", "username", "nombre", "password", "contraseña", "clave", "rol", "role",
          "email", "correo"}
NO_ES_VALOR = {"str", "int", "bool", "float", "bytes", "dict", "list", "any", "none", "null", "true", "false", "string",
               "text", "optional", "self", "required"}  # def entrar(usuario: str, password: str)
# En un INSERT con lista de columnas cada valor va con su columna: (username, password) -> ('admin', 'admin123').
INSERT_SQL = re.compile(r"(?is)\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+[\w.`\"\[\]]+\s*\(([^()]*)\)\s*VALUES\s*\(([^()]*)\)")
COL_USUARIO = re.compile(r"(?i)^[`\"\[]?(?:user_?name|usuario|user|login|email|correo)[`\"\]]?$")
COL_CLAVE = re.compile(r"(?i)^[`\"\[]?(?:password|passwd|pass|pwd|contrase[ñn]a|clave)[`\"\]]?$")
ES_HASH = re.compile(r"(?i)^(?:\$2[aby]?\$|pbkdf2|scrypt|argon2|sha\d*\$)|^[0-9a-f]{32,}$")
# «Usuario por defecto: admin / admin123», «Credenciales: admin / 1234», «**Usuario administrador:** `admin` / `admin123`».
PAREJA_BARRA = re.compile(r"(?i)\b(?:usuario|user|login|credenciales|acceso)\b[^:\n]{0,25}:\s*\**\s*[`'\"]?"
                          r"([A-Za-z][\w.@-]{1,38})[`'\"]?\s*/\s*[`'\"]?([^\s`'\"*/<>()\[\]{},;|:]{3,39})(?![\w.]*\s*:)")
# «usuario: X / contraseña: Y», como lo escribe el README de la base.
PAREJA_ETIQUETAS = re.compile(r"(?i)\b(?:usuario|user|login)\b[^:\n]{0,25}:\s*[`'\"]?([A-Za-z][\w.@-]{1,38})[`'\"]?"
                              r"\s*(?:[/,|·—-]|\by\b)\s*(?:contrase[ñn]a|clave|password)\s*:\s*[`'\"]?([^\s`'\"*/<>()\[\]{},;|:]{3,39})")


def _valores_sql(texto: str) -> list[str]:
    """'a', 'b,c', ? -> ["'a'", "'b,c'", "?"]: separa por comas que no van entre comillas."""
    valores, actual, comilla = [], "", ""
    for ch in texto:
        if comilla:
            comilla = "" if ch == comilla else comilla
        elif ch in "'\"":
            comilla = ch
        elif ch == ",":
            valores.append(actual.strip())
            actual = ""
            continue
        actual += ch
    return [*valores, actual.strip()]


def valor_etiquetado(v: str) -> bool:
    """Un usuario o una contraseña de verdad, no un tipo, un campo ni un atributo (request.form)."""
    return (not NO_ES_CLAVE.search(v) and v.lower() not in CAMPOS and v.lower() not in NO_ES_VALOR
            and not (re.search(r"[A-Za-z_]\.[A-Za-z_]", v) and "@" not in v))


def parejas_con_etiqueta_fija(texto: str) -> list[tuple[str, str]]:
    """Parejas que el texto da con su etiqueta sin dudas: columnas de un INSERT y «Usuario …: X / Y»."""
    parejas = []
    for m in INSERT_SQL.finditer(texto):
        columnas, valores = [c.strip() for c in m[1].split(",")], _valores_sql(m[2])
        iu = next((i for i, c in enumerate(columnas) if COL_USUARIO.match(c)), None)
        ic = next((i for i, c in enumerate(columnas) if COL_CLAVE.match(c)), None)
        if iu is None or ic is None or len(columnas) != len(valores):
            continue
        u, c = valores[iu], valores[ic]
        if all(len(v) > 2 and v[0] == v[-1] and v[0] in "'\"" for v in (u, c)):
            parejas.append((u[1:-1], c[1:-1]))
    parejas += PAREJA_BARRA.findall(texto) + PAREJA_ETIQUETAS.findall(texto) + parejas_tabla_md(texto)
    return [(u, c) for u, c in parejas if u != c and len(c) >= 3 and not ES_HASH.search(c)
            and valor_etiquetado(u) and valor_etiquetado(c)]
