"""Usuarios y sucursales: altas, cambios y bajas sin dejar el negocio sin dueño ni sin sucursal."""

import re

from .acceso import ROLES, cifrar, poner_clave
from .datos import consultar, ejecutar, transaccion, uno
from .formulario import ErrorDeUsuario


def buscar_usuario(usuario_id: int):
    u = uno("SELECT * FROM usuarios WHERE id = ?", (usuario_id,))
    if u is None:
        raise ErrorDeUsuario("Ese usuario no existe.")
    return u


def usuarios() -> list:
    return consultar("SELECT u.*, s.nombre AS sucursal FROM usuarios u LEFT JOIN sucursales s ON s.id = u.sucursal_id "
                     "ORDER BY u.activo DESC, u.usuario")


def _queda_otro_dueno(usuario_id: int) -> bool:
    return uno("SELECT 1 FROM usuarios WHERE rol = 'admin' AND activo = 1 AND id <> ?", (usuario_id,)) is not None


def guardar_usuario(datos: dict, usuario_id: int | None = None, clave: str = "") -> int:
    """`datos`: usuario, nombre, rol, sucursal_id. Al crear hace falta la clave; al editar, solo si se cambia."""
    usuario, rol, sucursal_id = datos["usuario"], datos["rol"], datos.get("sucursal_id")
    if not re.fullmatch(r"[\w.\-]{3,30}", usuario):
        raise ErrorDeUsuario("El usuario lleva de 3 a 30 letras o números, sin espacios.")
    if rol not in ROLES:
        raise ErrorDeUsuario("Elige un rol de la lista.")
    if sucursal_id is not None:
        buscar_sucursal(sucursal_id)
    elif rol != "admin":
        raise ErrorDeUsuario("Elige la sucursal donde trabaja.")
    with transaccion():
        if uno("SELECT 1 FROM usuarios WHERE usuario = ? AND id <> ?", (usuario, usuario_id or 0)):
            raise ErrorDeUsuario("Ya hay alguien con ese usuario.")
        if usuario_id is None:
            return ejecutar("INSERT INTO usuarios (usuario, nombre, clave_hash, rol, sucursal_id) VALUES (?, ?, ?, ?, ?)",
                            (usuario, datos["nombre"], cifrar(clave), rol, sucursal_id))
        anterior = buscar_usuario(usuario_id)
        if anterior["rol"] == "admin" and rol != "admin" and not _queda_otro_dueno(usuario_id):
            raise ErrorDeUsuario("Tiene que quedar al menos un dueño.")
        ejecutar("UPDATE usuarios SET usuario = ?, nombre = ?, rol = ?, sucursal_id = ? WHERE id = ?",
                 (usuario, datos["nombre"], rol, sucursal_id, usuario_id))
        if clave:
            poner_clave(usuario_id, clave)
        return usuario_id


def activar_usuario(usuario_id: int, activo: bool, quien: int) -> None:
    with transaccion():
        u = buscar_usuario(usuario_id)
        if not activo and usuario_id == quien:
            raise ErrorDeUsuario("No puedes darte de baja a ti mismo.")
        if not activo and u["rol"] == "admin" and not _queda_otro_dueno(usuario_id):
            raise ErrorDeUsuario("Tiene que quedar al menos un dueño.")
        ejecutar("UPDATE usuarios SET activo = ? WHERE id = ?", (int(activo), usuario_id))


def buscar_sucursal(sucursal_id: int):
    s = uno("SELECT * FROM sucursales WHERE id = ?", (sucursal_id,))
    if s is None:
        raise ErrorDeUsuario("Esa sucursal no existe.")
    return s


def sucursales() -> list:
    return consultar("SELECT * FROM sucursales ORDER BY activo DESC, nombre")


def guardar_sucursal(nombre: str, direccion: str, sucursal_id: int | None = None) -> int:
    with transaccion():
        if uno("SELECT 1 FROM sucursales WHERE nombre = ? AND id <> ?", (nombre, sucursal_id or 0)):
            raise ErrorDeUsuario("Ya hay una sucursal con ese nombre.")
        if sucursal_id is None:
            return ejecutar("INSERT INTO sucursales (nombre, direccion) VALUES (?, ?)", (nombre, direccion))
        buscar_sucursal(sucursal_id)
        ejecutar("UPDATE sucursales SET nombre = ?, direccion = ? WHERE id = ?", (nombre, direccion, sucursal_id))
        return sucursal_id


def activar_sucursal(sucursal_id: int, activo: bool) -> None:
    with transaccion():
        buscar_sucursal(sucursal_id)
        if not activo:
            if uno("SELECT 1 FROM sucursales WHERE activo = 1 AND id <> ?", (sucursal_id,)) is None:
                raise ErrorDeUsuario("Tiene que quedar al menos una sucursal abierta.")
            if uno("SELECT 1 FROM cajas WHERE sucursal_id = ? AND cerrada_en IS NULL", (sucursal_id,)):
                raise ErrorDeUsuario("Esa sucursal tiene la caja abierta: ciérrala primero.")
        ejecutar("UPDATE sucursales SET activo = ? WHERE id = ?", (int(activo), sucursal_id))
