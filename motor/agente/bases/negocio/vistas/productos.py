from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user
from nucleo import inventario
from nucleo.acceso import exige
from nucleo.formulario import dinero, identificador, numero, opcion, positivo, texto

from . import sucursal_actual

bp = Blueprint("productos", __name__, url_prefix="/productos")

TIPOS = ("producto", "insumo")


def _datos(nombre, tipo, unidad, precio, costo, minimo) -> dict:
    return {"nombre": texto(nombre, "Nombre"), "tipo": opcion(tipo, "Tipo", TIPOS),
            "unidad": texto(unidad, "Unidad", maximo=20),
            "precio": dinero(precio, "Precio de venta", vacio=0), "costo": dinero(costo, "Costo", vacio=0),
            "minimo": numero(minimo, "Mínimo", vacio=0)}


@bp.route("")
@exige("gerente", "cajero")
def lista():
    retirados = []
    if current_user.rol in ("admin", "gerente"):
        retirados = [p for p in inventario.productos(solo_activos=False) if not p["activo"]]
    return render_template("productos_lista.html", productos=inventario.existencias(sucursal_actual()),
                           retirados=retirados)


@bp.route("/nuevo", methods=["GET", "POST"])
@exige("gerente")
def nuevo():
    if request.method == "POST":
        datos = _datos(request.form.get("nombre"), request.form.get("tipo"), request.form.get("unidad"),
                       request.form.get("precio"), request.form.get("costo"), request.form.get("minimo"))
        inicial = numero(request.form.get("stock_inicial"), "Existencia inicial", vacio=0)
        inventario.crear_producto(datos, sucursal_actual(), inicial, current_user.id)
        flash("Producto guardado.", "ok")
        return redirect(url_for("productos.lista"))
    return render_template("productos_formulario.html", producto=None, tipos=TIPOS)


@bp.route("/<int:producto_id>/editar", methods=["GET", "POST"])
@exige("gerente")
def editar(producto_id: int):
    producto = inventario.producto(producto_id)
    if request.method == "POST":
        datos = _datos(request.form.get("nombre"), request.form.get("tipo"), request.form.get("unidad"),
                       request.form.get("precio"), request.form.get("costo"), request.form.get("minimo"))
        inventario.editar_producto(producto_id, datos)
        flash("Cambios guardados.", "ok")
        return redirect(url_for("productos.lista"))
    return render_template("productos_formulario.html", producto=producto, tipos=TIPOS)


@bp.route("/<int:producto_id>/desactivar", methods=["POST"])
@exige("gerente")
def desactivar(producto_id: int):
    inventario.activar(producto_id, False)
    flash("Ya no se ofrece. Su historial se conserva.", "ok")
    return redirect(url_for("productos.lista"))


@bp.route("/<int:producto_id>/activar", methods=["POST"])
@exige("gerente")
def activar(producto_id: int):
    inventario.activar(producto_id, True)
    flash("Vuelve a ofrecerse.", "ok")
    return redirect(url_for("productos.lista"))


@bp.route("/<int:producto_id>/receta", methods=["GET", "POST"])
@exige("gerente")
def receta(producto_id: int):
    producto = inventario.producto(producto_id)
    if request.method == "POST":
        insumo = identificador(request.form.get("insumo_id"), "Insumo")
        cantidad = positivo(request.form.get("cantidad"), "Cantidad")
        inventario.poner_en_receta(producto_id, insumo, cantidad)
        flash("Receta actualizada.", "ok")
        return redirect(url_for("productos.receta", producto_id=producto_id))
    return render_template("productos_receta.html", producto=producto, receta=inventario.receta(producto_id),
                           insumos=inventario.productos(tipo="insumo"))


@bp.route("/<int:producto_id>/receta/<int:insumo_id>/quitar", methods=["POST"])
@exige("gerente")
def quitar_insumo(producto_id: int, insumo_id: int):
    inventario.quitar_de_receta(producto_id, insumo_id)
    flash("Quitado de la receta.", "ok")
    return redirect(url_for("productos.receta", producto_id=producto_id))
