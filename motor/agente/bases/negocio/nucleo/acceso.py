"""Quién entra y qué puede hacer. Todo está cerrado salvo la pantalla de entrar.

En una vista:  @exige("gerente", "cajero")  — el dueño (admin) siempre puede.
En un formulario:  <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
"""

import secrets
from functools import wraps

from flask import abort, current_app, redirect, request, session, url_for
from flask_login import LoginManager, UserMixin, current_user
from werkzeug.security import check_password_hash, generate_password_hash

from .datos import ejecutar, uno
from .formulario import ErrorDeUsuario

ROLES = ("admin", "gerente", "cajero", "operario")
CLAVE_MINIMA = 8
LIBRES = {"entrar.entrar", "static"}

manejador = LoginManager()


class Usuario(UserMixin):
    def __init__(self, fila):
        self.id = fila["id"]
        self.usuario = fila["usuario"]
        self.nombre = fila["nombre"]
        self.rol = fila["rol"]
        self.sucursal_id = fila["sucursal_id"]
        self.activo = bool(fila["activo"])
        self.clave_de_fabrica = bool(fila["clave_de_fabrica"])

    @property
    def is_active(self):
        return self.activo


@manejador.user_loader
def cargar(id_):
    if not str(id_).isdigit():
        return None
    fila = uno("SELECT * FROM usuarios WHERE id = ? AND activo = 1", (int(id_),))
    return Usuario(fila) if fila else None


def comprobar(usuario: str, clave: str) -> Usuario | None:
    fila = uno("SELECT * FROM usuarios WHERE usuario = ? AND activo = 1", (usuario.strip(),))
    return Usuario(fila) if fila and check_password_hash(fila["clave_hash"], clave) else None


def cifrar(clave: str) -> str:
    if len(clave) < CLAVE_MINIMA:
        raise ErrorDeUsuario(f"La contraseña debe tener al menos {CLAVE_MINIMA} caracteres.")
    return generate_password_hash(clave)


def poner_clave(usuario_id: int, clave: str, de_fabrica: bool = False) -> None:
    ejecutar("UPDATE usuarios SET clave_hash = ?, clave_de_fabrica = ? WHERE id = ?", (cifrar(clave), int(de_fabrica), usuario_id))


def exige(*roles):
    """Solo estos roles (y el admin) pueden usar la vista; los demás reciben 403."""
    def decorar(vista):
        @wraps(vista)
        def protegida(*args, **kwargs):
            if current_user.rol != "admin" and current_user.rol not in roles:
                abort(403)
            return vista(*args, **kwargs)
        return protegida
    return decorar


def puede(*roles) -> bool:
    """En plantillas: {% if puede('gerente') %}. El dueño siempre puede, igual que en `exige`."""
    return current_user.is_authenticated and (current_user.rol == "admin" or current_user.rol in roles)


def autorizar(usuario_id: int, *roles, que: str = "anular") -> None:
    """Lo mismo que `exige`, pero para el código: anular vale lo mismo se llame desde la pantalla que se llame."""
    fila = uno("SELECT rol FROM usuarios WHERE id = ? AND activo = 1", (usuario_id,))
    if fila is None or fila["rol"] not in ("admin", *roles):
        raise ErrorDeUsuario(f"Tu usuario no puede {que}: pídeselo al encargado.")


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def proteger():
    """Antes de cada petición: sin entrar no se ve nada, y sin el token del formulario no se guarda nada."""
    if request.endpoint not in LIBRES and not current_user.is_authenticated:
        return redirect(url_for("entrar.entrar"))
    if request.method == "POST":
        enviado = request.form.get("csrf_token") or request.headers.get("X-CSRFToken", "")
        if not enviado or not secrets.compare_digest(enviado.encode(), session.get("csrf", "").encode()):
            current_app.logger.warning("No se aceptó POST %s: falta el campo csrf_token del formulario o no es el de esta sesión", request.path)
            abort(400, description="El formulario caducó. Vuelve atrás, recarga la página y envíalo otra vez.")
    return None
