"""Arranca el programa. Doble clic en ABRIR.bat, o: python app.py --abrir"""

import os
import secrets
import sqlite3
import sys
import threading
import webbrowser
from pathlib import Path

import negocio
import propio
import vistas
from flask import Flask, flash, redirect, render_template, request, url_for
from flask_login import current_user
from nucleo import acceso, datos, inventario
from nucleo.formulario import ErrorDeUsuario

RAIZ = Path(__file__).resolve().parent
VENDEN = ("admin", "gerente", "cajero")

# Texto, pantalla y quién lo ve.
MENU = [
    ("Vender", "ventas.nueva", VENDEN),
    ("Ventas", "ventas.lista", VENDEN),
    ("Caja", "caja.ver", VENDEN),
    ("Cuentas", "cuentas.lista", VENDEN),
    ("Pedidos", "pedidos.lista", ("admin", "gerente", "cajero", "operario")),
    ("Productos", "productos.lista", VENDEN),
    ("Inventario", "inventario.ver", ("admin", "gerente", "operario")),
    ("Informes", "informes.ver", ("admin", "gerente")),
    ("Usuarios", "usuarios.lista", ("admin",)),
    ("Sucursales", "sucursales.lista", ("admin",)),
]


def _clave_secreta(carpeta: Path) -> str:
    archivo = carpeta / "clave_secreta.txt"
    if not archivo.exists():
        archivo.write_text(secrets.token_hex(32), encoding="utf-8")
    return archivo.read_text(encoding="utf-8").strip()


def _primera_vez(ruta_db: Path) -> None:
    """Sin usuarios no se puede entrar: crea la primera sucursal y la cuenta del dueño."""
    con = datos.conectar(ruta_db)
    try:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("SELECT 1 FROM usuarios").fetchone() is None:
            con.execute("INSERT OR IGNORE INTO sucursales (id, nombre) VALUES (1, 'Sucursal principal')")
            con.execute("INSERT INTO usuarios (usuario, nombre, clave_hash, rol, sucursal_id, clave_de_fabrica) "
                        "VALUES ('dueno', 'Dueño', ?, 'admin', 1, 1)", (acceso.cifrar("dueno1234"),))
        con.execute("COMMIT")
    finally:
        con.close()


def _dinero(valor) -> str:
    return f"{negocio.MONEDA} {float(valor or 0):,.2f}"


def crear_app(ruta_db: Path | str | None = None) -> Flask:
    ruta_db = Path(ruta_db or RAIZ / "datos.db")
    app = Flask(__name__, template_folder="plantillas", static_folder="static")
    app.config.update(RUTA_DB=ruta_db, SECRET_KEY=_clave_secreta(ruta_db.parent), MENU=list(MENU),
                      SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True)
    datos.crear_tablas(ruta_db)
    _primera_vez(ruta_db)
    app.teardown_appcontext(datos.cerrar)
    acceso.manejador.init_app(app)
    app.before_request(acceso.proteger)
    vistas.registrar(app)
    propio.registrar(app)
    app.add_template_filter(_dinero, "dinero")
    app.add_template_filter(inventario.cant, "cant")
    app.add_template_global(acceso.puede, "puede")

    @app.context_processor
    def comunes():
        elegida, todas = None, []
        if current_user.is_authenticated:
            todas = vistas.sucursales_activas()
            elegida = vistas.sucursal_elegida(todas)
        puestos = {r: negocio.ROLES.get(r, r.capitalize()) for r in acceso.ROLES}  # con la clave del sistema
        return {"negocio": negocio, "puestos": puestos, "csrf_token": acceso.csrf_token, "sucursal": elegida, "sucursales": todas}

    @app.errorhandler(ErrorDeUsuario)
    def aviso(error):
        # El motivo queda también en la consola: en la pantalla se va al recargar.
        app.logger.warning("No se aceptó %s %s: %s", request.method, request.path, error)
        flash(str(error), "error")
        if request.method == "GET":
            return redirect(request.path if request.args else url_for("inicio.ver"))
        volver = request.referrer or ""
        return redirect(volver if volver.startswith(request.host_url) else url_for("inicio.ver"))

    @app.errorhandler(sqlite3.IntegrityError)
    def dato_que_no_cuadra(error):
        # Un mecánico o cliente inexistente no es un error 500. Un NOT NULL o un CHECK son fallos del programa: siguen saliendo.
        if not str(error).startswith(("FOREIGN KEY", "UNIQUE")):
            raise error
        app.logger.warning("Dato rechazado en %s: %s", request.path, error)
        return aviso(ErrorDeUsuario("No se pudo guardar: ese dato ya existe o elegiste algo que no está en la lista."))

    @app.errorhandler(OverflowError)
    def demasiado_grande(_error):
        return render_template("error.html", titulo="No existe", detalle="Esa dirección no lleva a nada."), 404

    textos = {400: ("Vuelve a intentarlo", "La página estaba abierta desde hace rato. Recárgala y repite."),
              403: ("Sin permiso", "Tu usuario no puede entrar aquí."),
              404: ("No existe", "Eso no está, o no es de tu sucursal.")}

    def pagina_de_error(error):
        titulo, detalle = textos[error.code]
        return render_template("error.html", titulo=titulo, detalle=detalle), error.code

    for codigo in textos:
        app.register_error_handler(codigo, pagina_de_error)
    return app


def main() -> None:
    puerto = int(os.environ.get("PUERTO", "5050"))
    app = crear_app()
    print(f"{negocio.NOMBRE}: http://127.0.0.1:{puerto}  (deja esta ventana abierta mientras trabajas)")
    if "--abrir" in sys.argv:
        threading.Timer(1.0, webbrowser.open, (f"http://127.0.0.1:{puerto}",)).start()
    app.run(host="127.0.0.1", port=puerto, debug=False)


if __name__ == "__main__":
    main()
