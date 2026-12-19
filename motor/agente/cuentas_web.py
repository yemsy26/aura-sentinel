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
