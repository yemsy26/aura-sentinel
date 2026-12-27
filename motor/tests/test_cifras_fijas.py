"""Cifras de pantalla escritas a mano: «Cobros de hoy» siempre 0 y «Stock bajo» que no sale nunca (taller m4336)."""
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

from agente.cifras_fijas import cifras_fijas

RAIZ = Path("C:/proyecto")
RUTA = '''
def index():
    ventas = total_de_hoy()
    cobros_hoy = 0
    bajos = []
    return render_template("inicio.html", ventas=ventas, cobros_hoy=cobros_hoy, bajos=bajos)
'''
PAGINA = '''
<strong>{{ ventas }}</strong>
<strong>{{ '%.2f'|format(cobros_hoy or 0) }} {{ moneda }}</strong>
{% if bajos %}<h2>Stock bajo ({{ bajos|length }})</h2>{% for p in bajos %}{{ p.nombre }}{% endfor %}{% endif %}
'''


def errores(codigo: str, pagina: str = PAGINA, **otras: str) -> list[str]:
    inf = SimpleNamespace(errores=[], avisos=[])
    pantallas = {RAIZ / "templates" / "inicio.html": pagina} | {RAIZ / "templates" / f"{n}.html": t for n, t in otras.items()}
    cifras_fijas(RAIZ, {RAIZ / "app.py": ast.parse(codigo)}, pantallas, inf)
    return inf.errores


class CifrasFijas(unittest.TestCase):
    def test_cifra_y_apartado_escritos_a_mano(self):
        e = errores(RUTA)
        self.assertEqual(len(e), 1)
        self.assertIn("inicio.html: «cobros_hoy» siempre 0 (app.py:4)", e[0])
        self.assertIn("inicio.html: «bajos» siempre vacío (app.py:5)", e[0])
        self.assertNotIn("«ventas»", e[0])

    def test_escrito_directamente_en_la_llamada(self):
        e = errores('def index():\n    return render_template("inicio.html", cobros_hoy=0.0)\n')
        self.assertEqual(len(e), 1)
        self.assertIn("«cobros_hoy»", e[0])

    def test_contexto_en_diccionario(self):
        e = errores('def index(request):\n    return render(request, "inicio.html", {"cobros_hoy": Decimal("0")})\n')
        self.assertIn("«cobros_hoy»", e[0])

    def test_lo_que_se_calcula_despues_no_cuenta(self):
        for cambio in ("    for c in cobros():\n        cobros_hoy += c\n        bajos.append(c)\n",
                       "    if caja:\n        cobros_hoy = cobrado()\n        bajos = faltan()\n",
                       "    llenar(bajos)\n    cobros_hoy = sum(x for x in bajos)\n"):
            self.assertEqual(errores(RUTA.replace("    return", cambio + "    return")), [], cambio)

    def test_otra_ruta_de_la_misma_pagina_le_da_un_valor_de_verdad(self):
        otra = RUTA + '\ndef vacio():\n    return render_template("inicio.html", cobros_hoy=cobrado(), bajos=faltan())\n'
        self.assertEqual(errores(otra), [])

    def test_no_se_sabe_todo_lo_que_recibe(self):
        self.assertEqual(errores(RUTA.replace("bajos=bajos)", "bajos=bajos, **extra)")), [])

    def test_valor_por_defecto_de_un_formulario(self):
        pagina = ('<form method="post"><input name="c" value="{{ cobros_hoy }}">'
                  '<tbody>{% for p in bajos %}<tr></tr>{% endfor %}</tbody></form>')
        self.assertEqual(errores(RUTA, pagina), [])

    def test_lo_cambia_el_javascript(self):
        pagina = '<b id="total">{{ cobros_hoy }}</b><script>document.getElementById("total").textContent = suma()</script>'
        self.assertEqual(errores(RUTA, pagina), [])

    def test_no_se_pinta_o_va_en_una_cuenta(self):
        self.assertEqual(errores(RUTA, "<p>{{ ventas - cobros_hoy }}</p><script>let b = {{ bajos|tojson }};</script>"), [])

    def test_errores_vacios_al_abrir_la_pantalla(self):
        codigo = 'def index():\n    return render_template("inicio.html", errores=[], pagina=0)\n'
        self.assertEqual(errores(codigo, "{% if errores %}<ul></ul>{% endif %}<p>{{ pagina }}</p>"), [])

    def test_en_lo_que_la_pagina_incluye(self):
        e = errores(RUTA, '{% include "cifras.html" %}', cifras="<p>{{ cobros_hoy }}</p>")
        self.assertIn("«cobros_hoy»", e[0])


if __name__ == "__main__":
    unittest.main()
