"""Las pantallas. Aquí se decide en qué sucursal trabaja cada uno."""

from flask import abort, session
from flask_login import current_user
from nucleo.datos import consultar


def sucursales_activas() -> list:
    return consultar("SELECT * FROM sucursales WHERE activo = 1 ORDER BY nombre")


def sucursal_elegida(activas: list):
    """La sucursal del usuario; el dueño la elige arriba. None si no tiene una abierta."""
    buscada = session.get("sucursal_id") if current_user.rol == "admin" else current_user.sucursal_id
    encontrada = next((s for s in activas if s["id"] == buscada), None)
    if encontrada is None and current_user.rol == "admin" and activas:
        return min(activas, key=lambda s: s["id"])  # la primera que se creó, no la primera por nombre
    return encontrada


def sucursal_actual() -> int:
    elegida = sucursal_elegida(sucursales_activas())
    if elegida is None:
        abort(403)
    return elegida["id"]


def de_mi_sucursal(registro):
    """El registro, si existe y es de mi sucursal (el dueño ve todas)."""
    if registro is None or (current_user.rol != "admin" and registro["sucursal_id"] != current_user.sucursal_id):
        abort(404)
    return registro


def registrar(app) -> None:
    from . import caja, cuentas, entrar, informes, inicio, inventario, pedidos, productos, sucursales, usuarios, ventas

    for modulo in (entrar, inicio, ventas, caja, cuentas, pedidos, productos, inventario, informes, usuarios, sucursales):
        app.register_blueprint(modulo.bp)
