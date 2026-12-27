"""Lo propio de este negocio: pantallas y reglas que la base no trae.

Para añadir una pantalla: crea propio/<tema>.py con un Blueprint, su plantilla en plantillas/, su tabla en
propio/esquema.sql (si la necesita) y regístralo aquí abajo.
"""


def registrar(app) -> None:
    """Todavía no hay nada propio. Ejemplo:
    from . import reservas
    app.register_blueprint(reservas.bp)
    app.config["MENU"].append(("Reservas", "reservas.lista", ("gerente", "cajero")))
    """
