"""Botones que mandan siempre un valor que la ruta rechaza (panadería m4315: estado=confirmado)."""
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

from agente.valores_fijos import valores_fijos

RAIZ = Path("C:/proyecto")
RUTA = '''
@app.route("/pedido/<int:pid>/estado", methods=["POST"])
def cambiar(pid):
    nuevo = request.form.get("estado", "")
    validos = ("pendiente", "listo", "entregado")
    if nuevo not in validos:
        flash("Estado inválido")
    else:
        guardar(pid, nuevo)
'''
FORM = '''<form method="POST" action="{{ url_for('cambiar', pid=p['id']) }}" class="x">
<input type="hidden" name="csrf" value="{{ t }}"><input type="hidden" name="estado" value="VALOR"><button>Seguir</button></form>'''


def errores(codigo: str, **paginas: str) -> list[str]:
    inf = SimpleNamespace(errores=[], avisos=[])
    valores_fijos(RAIZ, {RAIZ / "app.py": ast.parse(codigo)}, {RAIZ / "templates" / n.replace("_", "."): t for n, t in paginas.items()}, inf)
    return inf.errores


class ValoresFijos(unittest.TestCase):
    def test_valor_que_la_ruta_no_admite(self):
        e = errores(RUTA, pedidos_html=FORM.replace("VALOR", "confirmado"))
        self.assertEqual(len(e), 1)
        self.assertIn("«estado» = «confirmado»", e[0])
        self.assertIn("pedidos.html:2", e[0])

    def test_valor_admitido_o_que_viene_de_la_pagina(self):
        for v in ("listo", "{{ siguiente }}", ""):
            self.assertEqual(errores(RUTA, pedidos_html=FORM.replace("VALOR", v)), [], v)

    def test_otra_ruta_no_cuenta(self):
        self.assertEqual(errores(RUTA, pedidos_html=FORM.replace("VALOR", "confirmado").replace("'cambiar'", "'otra'")), [])

    def test_lista_para_elegir_y_direccion_escrita(self):
        pagina = ('<form method="post" action="/pedido/{{ p.id }}/estado"><select name="estado"><option value="">Elige</option>'
                  '<option value="listo">Listo</option>\n<option value="en_reparto">En reparto</option></select></form>')
        e = errores(RUTA, pedidos_html=pagina)
        self.assertEqual(len(e), 1)
        self.assertIn("pedidos.html:2 ", e[0])
        self.assertNotIn("«listo»", e[0])

    def test_desde_javascript(self):
        js = '''async function cambiarEstado(id, nuevo) {
  const r = await fetch('/pedido/' + id + '/estado', {method: 'POST', body: JSON.stringify({estado: nuevo})});
  if (!r.ok) { alert('no'); }
}'''
        botones = '<button onclick="cambiarEstado({{ p.id }}, \'confirmado\')">A</button><button onclick="cambiarEstado({{ p.id }}, \'listo\')">B</button>'
        codigo = RUTA.replace('request.form.get("estado", "")', '(request.get_json() or {}).get("estado")')
        e = errores(codigo, pedidos_html=botones + "<script>" + js + "</script>")
        self.assertEqual(len(e), 1)
        self.assertIn("«confirmado»", e[0])
        self.assertNotIn("«listo»", e[0])

    def test_lo_arregla_antes_de_comparar(self):
        codigo = RUTA.replace('.get("estado", "")', '.get("estado", "").strip().lower()')
        self.assertEqual(errores(codigo, pedidos_html=FORM.replace("VALOR", "Listo ")), [])

    def test_valor_tratado_aparte_o_cambiado_por_otro(self):
        aparte = RUTA.replace("    validos =", '    if nuevo == "confirmado":\n        return confirmar(pid)\n    validos =')
        self.assertEqual(errores(aparte, pedidos_html=FORM.replace("VALOR", "confirmado")), [])
        cambia = RUTA.replace('flash("Estado inválido")', 'nuevo = "pendiente"')
        self.assertEqual(errores(cambia, pedidos_html=FORM.replace("VALOR", "confirmado")), [])

    def test_lista_de_otro_archivo(self):
        codigo = 'ESTADOS = ["pendiente", "listo"]\n' + RUTA.replace('    validos = ("pendiente", "listo", "entregado")\n', "").replace("not in validos", "not in ESTADOS")
        self.assertEqual(len(errores(codigo, pedidos_html=FORM.replace("VALOR", "entregado"))), 1)
        self.assertEqual(errores(codigo, pedidos_html=FORM.replace("VALOR", "listo")), [])


if __name__ == "__main__":
    unittest.main()
