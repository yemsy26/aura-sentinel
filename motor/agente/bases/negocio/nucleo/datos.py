"""La base de datos (SQLite, sin ORM). Todo lo que se guarda pasa por aquí."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from flask import current_app, g

RAIZ = Path(__file__).resolve().parent.parent
ESQUEMAS = (RAIZ / "nucleo" / "esquema.sql", RAIZ / "propio" / "esquema.sql")


def conectar(ruta) -> sqlite3.Connection:
    con = sqlite3.connect(ruta, isolation_level=None, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def bd() -> sqlite3.Connection:
    if "bd" not in g:
        g.bd = conectar(current_app.config["RUTA_DB"])
    return g.bd


def cerrar(_error=None) -> None:
    con = g.pop("bd", None)
    if con is not None:
        con.close()


def consultar(sql: str, datos=()) -> list[sqlite3.Row]:
    return bd().execute(sql, datos).fetchall()


def uno(sql: str, datos=()) -> sqlite3.Row | None:
    return bd().execute(sql, datos).fetchone()


def ejecutar(sql: str, datos=()) -> int:
    """Ejecuta y devuelve el id de la fila insertada."""
    return bd().execute(sql, datos).lastrowid


@contextmanager
def transaccion():
    """Todo o nada: si algo falla, no se guarda nada. Si ya hay una abierta, se suma a ella."""
    con = bd()
    if con.in_transaction:
        yield con
        return
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")


def crear_tablas(ruta) -> None:
    con = conectar(ruta)
    try:
        for esquema in ESQUEMAS:
            if esquema.is_file():
                con.executescript(esquema.read_text(encoding="utf-8"))
    finally:
        con.close()
