from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user
from nucleo import inventario
from nucleo.acceso import exige
from nucleo.formulario import dinero, identificador, numero, positivo, texto

from . import sucursal_actual

bp = Blueprint("inventario", __name__, url_prefix="/inventario")


def _pantalla(operacion: str, tipo: str | None = None):
    return render_template("inventario_operacion.html", operacion=operacion,
                           productos=inventario.existencias(sucursal_actual(), tipo))


def _hecho(mensaje: str):
    flash(mensaje, "ok")
    return redirect(url_for("inventario.ver"))


@bp.route("")
@exige("gerente", "operario")
def ver():
    return render_template("inventario_existencias.html", productos=inventario.existencias(sucursal_actual()))


@bp.route("/compra", methods=["GET", "POST"])
@exige("gerente")
def compra():
    if request.method == "POST":
        producto = identificador(request.form.get("producto_id"), "Producto")
        cantidad = positivo(request.form.get("cantidad"), "Cantidad")
        pagado = dinero(request.form.get("pagado"), "Total pagado")
        inventario.comprar(sucursal_actual(), producto, cantidad, pagado, current_user.id)
        return _hecho("Compra registrada.")
    return _pantalla("compra")


@bp.route("/produccion", methods=["GET", "POST"])
@exige("gerente", "operario")
def produccion():
    if request.method == "POST":
        producto = identificador(request.form.get("producto_id"), "Producto")
        cantidad = positivo(request.form.get("cantidad"), "Cantidad")
        inventario.producir(sucursal_actual(), producto, cantidad, current_user.id)
        return _hecho("Producción registrada.")
    return _pantalla("produccion", "producto")


@bp.route("/merma", methods=["GET", "POST"])
@exige("gerente", "operario")
def merma():
    if request.method == "POST":
        producto = identificador(request.form.get("producto_id"), "Producto")
        cantidad = positivo(request.form.get("cantidad"), "Cantidad")
        motivo = texto(request.form.get("motivo"), "Motivo")
        inventario.merma(sucursal_actual(), producto, cantidad, motivo, current_user.id)
        return _hecho("Merma registrada.")
    return _pantalla("merma")


@bp.route("/ajuste", methods=["GET", "POST"])
@exige("gerente")
def ajuste():
    if request.method == "POST":
        producto = identificador(request.form.get("producto_id"), "Producto")
        contado = numero(request.form.get("contado"), "Cantidad contada")
        motivo = texto(request.form.get("motivo"), "Motivo")
        diferencia = inventario.ajustar(sucursal_actual(), producto, contado, motivo, current_user.id)
        return _hecho(f"Ajustado. Diferencia: {inventario.cant(diferencia)}.")
    return _pantalla("ajuste")


@bp.route("/movimientos")
@exige("gerente")
def movimientos():
    return render_template("inventario_movimientos.html", movimientos=inventario.movimientos(sucursal_actual()))
