"""m4322: la prueba del recorrido degradaba al administrador. El formulario de editar usuarios trae `<option selected>admin</option>` y el
recorrido ignoraba `selected`: mandaba la primera opción (empleado), el admin quedaba sin permisos y el barrido de valores raros recibía
403 en 8 de las rutas de administración. Ahora se envía la opción que el formulario trae marcada, como haría un navegador."""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.cuentas_web import parejas_tabla_md
from agente.recorrido_web import _Pagina, valor_de_campo

EDITAR_USUARIO = """
<form method="post" action="/usuarios/1/editar">
  <input name="nombre" value="Ana">
  <select name="rol">
    <option value="empleado">Empleado</option>
    <option value="admin" selected>Administrador</option>
    <option value="cajero" disabled>Cajero</option>
  </select>
  <select name="local"><option value="">Elige un local</option><option value="2">Centro</option></select>
</form>
"""


def formulario(html: str) -> dict:
    p = _Pagina()
    p.feed(html)
    return p.formularios[0]


class OpcionMarcada(unittest.TestCase):
    def test_el_formulario_de_editar_marca_la_opcion_que_trae(self):
        rol = next(c for c in formulario(EDITAR_USUARIO)["campos"] if c.get("name") == "rol")
        self.assertEqual([o["seleccionada"] for o in rol["opciones"]], [False, True, False])

    def test_se_envia_la_opcion_marcada_y_no_la_primera(self):
        campos = {c["name"]: c for c in formulario(EDITAR_USUARIO)["campos"] if c.get("name")}
        self.assertEqual(valor_de_campo(campos["rol"], date.today().isoformat()), "admin")

    def test_sin_ninguna_marcada_sigue_siendo_la_primera_que_no_este_vacia(self):
        campos = {c["name"]: c for c in formulario(EDITAR_USUARIO)["campos"] if c.get("name")}
        self.assertEqual(valor_de_campo(campos["local"], date.today().isoformat()), "2")

    def test_una_marcada_en_blanco_o_desactivada_no_vale(self):
        campo = {"tipo": "select", "name": "x", "opciones": [
            {"valor": "", "texto": "Elige", "desactivada": False, "seleccionada": True},
            {"valor": "a", "texto": "A", "desactivada": True, "seleccionada": True},
            {"valor": "b", "texto": "B", "desactivada": False, "seleccionada": False}]}
        self.assertEqual(valor_de_campo(campo, "2026-01-01"), "b")

    def test_opciones_sin_la_clave_seleccionada_siguen_funcionando(self):
        campo = {"tipo": "select", "name": "rol", "opciones": [{"valor": "v", "texto": "V", "desactivada": False}]}
        self.assertEqual(valor_de_campo(campo, "2026-01-01"), "v")


TABLA = """| Usuario | Contraseña | Rol |
|---------|------------|-----|
| admin | admin123 | Administrador |
| cajero1 | cajero123 | Cajero |
"""


class CuentasDelReadme(unittest.TestCase):
    """«El sistema crea los siguientes usuarios» dice que existen: la tabla cuenta (m4322: panadero1 y cajero1 no se crearon)."""

    def test_si_el_sistema_las_crea_la_tabla_cuenta(self):
        for frase in ("El sistema crea los siguientes usuarios al iniciar por primera vez:", "Al arrancar se crean estos usuarios:",
                      "La aplicación crea automáticamente las cuentas:"):
            self.assertEqual(parejas_tabla_md(f"## Usuarios\n\n{frase}\n\n{TABLA}"), [("admin", "admin123"), ("cajero1", "cajero123")], frase)

    def test_si_te_dice_que_las_crees_no_cuenta(self):
        for frase in ("Puedes crear estas cuentas desde el panel:", "Crea los usuarios así:", "Agrega estos usuarios a mano:"):
            self.assertEqual(parejas_tabla_md(f"{frase}\n\n{TABLA}"), [], frase)


if __name__ == "__main__":
    unittest.main()
