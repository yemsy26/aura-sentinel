from flask import Blueprint, flash, redirect, render_template, request, url_for
from nucleo import personal
from nucleo.acceso import exige
from nucleo.formulario import texto

bp = Blueprint("sucursales", __name__, url_prefix="/sucursales")


def _guardar(nombre, direccion, sucursal_id=None):
    personal.guardar_sucursal(texto(nombre, "Nombre", maximo=60),
                              texto(direccion, "Dirección", obligatorio=False, maximo=200), sucursal_id)
    flash("Sucursal guardada.", "ok")
    return redirect(url_for("sucursales.lista"))


@bp.route("")
@exige()
def lista():
    return render_template("sucursales.html", todas=personal.sucursales())


@bp.route("/nueva", methods=["GET", "POST"])
@exige()
def nueva():
    if request.method == "POST":
        return _guardar(request.form.get("nombre"), request.form.get("direccion"))
    return render_template("sucursal_formulario.html", local=None)


@bp.route("/<int:sucursal_id>/editar", methods=["GET", "POST"])
@exige()
def editar(sucursal_id: int):
    local = personal.buscar_sucursal(sucursal_id)
    if request.method == "POST":
        return _guardar(request.form.get("nombre"), request.form.get("direccion"), sucursal_id)
    return render_template("sucursal_formulario.html", local=local)


@bp.route("/<int:sucursal_id>/desactivar", methods=["POST"])
@exige()
def desactivar(sucursal_id: int):
    personal.activar_sucursal(sucursal_id, False)
    flash("Sucursal cerrada.", "ok")
    return redirect(url_for("sucursales.lista"))


@bp.route("/<int:sucursal_id>/activar", methods=["POST"])
@exige()
def activar(sucursal_id: int):
    personal.activar_sucursal(sucursal_id, True)
    flash("Sucursal abierta.", "ok")
    return redirect(url_for("sucursales.lista"))
