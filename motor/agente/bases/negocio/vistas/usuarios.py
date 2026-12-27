from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user
from nucleo import personal
from nucleo.acceso import exige
from nucleo.formulario import identificador, texto

from . import sucursales_activas

bp = Blueprint("usuarios", __name__, url_prefix="/usuarios")


def _datos(usuario, nombre, rol, sucursal_id) -> dict:
    return {"usuario": texto(usuario, "Usuario", maximo=30), "nombre": texto(nombre, "Nombre"),
            "rol": rol, "sucursal_id": identificador(sucursal_id, "Sucursal") if sucursal_id else None}


def _formulario(persona):
    return render_template("usuario_formulario.html", persona=persona, abiertas=sucursales_activas())


@bp.route("")
@exige()
def lista():
    return render_template("usuarios.html", usuarios=personal.usuarios())


@bp.route("/nuevo", methods=["GET", "POST"])
@exige()
def nuevo():
    if request.method == "POST":
        datos = _datos(request.form.get("usuario"), request.form.get("nombre"), request.form.get("rol"),
                       request.form.get("sucursal_id"))
        personal.guardar_usuario(datos, clave=request.form.get("clave", ""))
        flash("Usuario creado.", "ok")
        return redirect(url_for("usuarios.lista"))
    return _formulario(None)


@bp.route("/<int:usuario_id>/editar", methods=["GET", "POST"])
@exige()
def editar(usuario_id: int):
    persona = personal.buscar_usuario(usuario_id)
    if request.method == "POST":
        # Lo propio: el rol no se cambia y la clave va por «Mi clave».
        propia = usuario_id == current_user.id
        rol = current_user.rol if propia else request.form.get("rol")
        datos = _datos(request.form.get("usuario"), request.form.get("nombre"), rol, request.form.get("sucursal_id"))
        clave = "" if propia else request.form.get("clave", "")
        personal.guardar_usuario(datos, usuario_id, clave)
        flash("Cambios guardados.", "ok")
        return redirect(url_for("usuarios.lista"))
    return _formulario(persona)


@bp.route("/<int:usuario_id>/desactivar", methods=["POST"])
@exige()
def desactivar(usuario_id: int):
    personal.activar_usuario(usuario_id, False, current_user.id)
    flash("Ese usuario ya no puede entrar.", "ok")
    return redirect(url_for("usuarios.lista"))


@bp.route("/<int:usuario_id>/activar", methods=["POST"])
@exige()
def activar(usuario_id: int):
    personal.activar_usuario(usuario_id, True, current_user.id)
    flash("Usuario activado.", "ok")
    return redirect(url_for("usuarios.lista"))
