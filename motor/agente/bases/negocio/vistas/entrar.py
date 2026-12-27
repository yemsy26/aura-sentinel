from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_user, logout_user
from nucleo import acceso
from nucleo.formulario import ErrorDeUsuario

bp = Blueprint("entrar", __name__)


@bp.route("/entrar", methods=["GET", "POST"])
def entrar():
    if current_user.is_authenticated:
        return redirect(url_for("inicio.ver"))
    if request.method == "POST":
        usuario = acceso.comprobar(request.form.get("usuario", "").strip(), request.form.get("clave", ""))
        if usuario:
            session.clear()
            login_user(usuario)
            acceso.csrf_token()  # token nuevo ya, sin esperar a que se pinte otra pantalla
            return redirect(url_for("inicio.ver"))
        flash("Usuario o contraseña incorrectos.", "error")
    return render_template("entrar.html")


@bp.route("/salir", methods=["POST"])
def salir():
    logout_user()
    session.clear()
    return redirect(url_for("entrar.entrar"))


@bp.route("/cambiar-clave", methods=["GET", "POST"])
@acceso.exige(*acceso.ROLES)
def clave():
    if request.method == "POST":
        nueva = request.form.get("nueva", "")
        if not acceso.comprobar(current_user.usuario, request.form.get("actual", "")):
            raise ErrorDeUsuario("La contraseña actual no es esa.")
        if nueva != request.form.get("repetir", ""):
            raise ErrorDeUsuario("Las dos contraseñas nuevas no son iguales.")
        acceso.poner_clave(current_user.id, nueva)
        flash("Contraseña cambiada.", "ok")
        return redirect(url_for("inicio.ver"))
    return render_template("clave.html")
