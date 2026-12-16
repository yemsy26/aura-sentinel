import tempfile
import unittest
from pathlib import Path

from agente.invariantes import documentos_sin_guardia
from agente.proyecto import Informe

BASE = '''from flask import Flask, request
app = Flask(__name__)
@app.route("/o/<int:oid>/facturar", methods=["POST"])
def facturar(oid):
    {facturar}
@app.route("/o/<int:oid>/item", methods=["POST"])
def agregar_item(oid):
    {item}
    conn.execute("INSERT INTO orden_items (orden_id, descripcion) VALUES (?, ?)", (oid, "x"))
@app.route("/f/<int:fid>/pago", methods=["POST"])
def pagar(fid):
    {pago}
    conn.execute("INSERT INTO pagos (factura_id, monto) VALUES (?, ?)", (fid, monto))
'''
FACTURAR = '''items = conn.execute("SELECT * FROM orden_items WHERE orden_id=?", (oid,)).fetchall()
    {vacio}
    conn.execute("INSERT INTO facturas (orden_id, total) VALUES (?, ?)", (oid, 1))
    conn.execute("UPDATE ordenes SET estado='facturado' WHERE id=?", (oid,))'''


def avisos(facturar="if not items: return", item="pass", pago="if monto > saldo: return", extra=None):
    with tempfile.TemporaryDirectory() as t:
        raiz = Path(t)
        fac = FACTURAR.format(vacio=facturar)
        (raiz / "app.py").write_text(BASE.format(facturar=fac, item=item, pago=pago), encoding="utf-8")
        rutas = [raiz / "app.py"]
        for nombre, texto in (extra or {}).items():
            (raiz / nombre).write_text(texto, encoding="utf-8")
            rutas.append(raiz / nombre)
        inf = Informe()
        documentos_sin_guardia(raiz, rutas, inf)
        return inf.avisos


class DocumentosSinGuardia(unittest.TestCase):
    def test_todo_guardado_no_marca(self):
        self.assertEqual(avisos(item="if o['estado'] == 'facturado': return"), [])

    def test_linea_en_documento_facturado(self):
        a = avisos()
        self.assertEqual(len(a), 1)
        self.assertIn("agregar_item", a[0])
        self.assertIn("«facturado»", a[0])

    def test_cualquier_mencion_del_estado_es_guardia(self):
        self.assertEqual(avisos(item="if o['estado'] not in ('abierta',): return"), [])

    def test_guardia_en_un_auxiliar(self):
        aux = "def editable(oid):\n    return get(oid)['estado'] != 'facturado'\n"
        self.assertEqual(avisos(item="if not editable(oid): return", extra={"aux.py": aux}), [])

    def test_pago_sin_saldo_y_con_saldo(self):
        a = avisos(item="if o['estado']=='facturado': return", pago="pass")
        self.assertEqual(len(a), 1)
        self.assertIn("saldo pendiente", a[0])

    def test_factura_vacia(self):
        a = avisos(item="if o['estado']=='facturado': return", facturar="pass")
        self.assertEqual(len(a), 1)
        self.assertIn("sin comprobar que tenga líneas", a[0])
        self.assertEqual(avisos(item="if o['estado']=='facturado': return", facturar="if total <= 0: return"), [])

    def test_sin_estado_de_cierre_no_marca(self):
        # nadie pasa un documento a «facturado»: no hay documento cerrado que proteger
        with tempfile.TemporaryDirectory() as t:
            raiz = Path(t)
            (raiz / "app.py").write_text(
                'from flask import Flask\napp = Flask(__name__)\n@app.route("/x", methods=["POST"])\ndef x():\n'
                '    conn.execute("INSERT INTO orden_items (orden_id) VALUES (1)")\n', encoding="utf-8")
            inf = Informe()
            documentos_sin_guardia(raiz, [raiz / "app.py"], inf)
            self.assertEqual(inf.avisos, [])

    def test_crear_el_documento_con_sus_lineas_no_marca(self):
        with tempfile.TemporaryDirectory() as t:
            raiz = Path(t)
            (raiz / "app.py").write_text(
                'from flask import Flask\napp = Flask(__name__)\n'
                '@app.route("/n", methods=["POST"])\ndef nueva():\n'
                '    conn.execute("INSERT INTO ordenes (cliente) VALUES (1)")\n'
                '    conn.execute("INSERT INTO orden_items (orden_id) VALUES (1)")\n'
                '@app.route("/c", methods=["POST"])\ndef cerrar():\n'
                '    conn.execute("UPDATE ordenes SET estado=\'facturado\' WHERE id=1")\n', encoding="utf-8")
            inf = Informe()
            documentos_sin_guardia(raiz, [raiz / "app.py"], inf)
            self.assertEqual(inf.avisos, [])

    def test_tablas_que_se_pueden_ampliar_no_marcan(self):
        # comentarios de un ticket cerrado: no son líneas del documento
        with tempfile.TemporaryDirectory() as t:
            raiz = Path(t)
            (raiz / "app.py").write_text(
                'from flask import Flask\napp = Flask(__name__)\n'
                '@app.route("/n", methods=["POST"])\ndef comentar():\n'
                '    conn.execute("INSERT INTO ticket_comentarios (ticket_id) VALUES (1)")\n'
                '@app.route("/c", methods=["POST"])\ndef cerrar():\n'
                '    conn.execute("UPDATE tickets SET estado=\'cerrado\' WHERE id=1")\n', encoding="utf-8")
            inf = Informe()
            documentos_sin_guardia(raiz, [raiz / "app.py"], inf)
            self.assertEqual(inf.avisos, [])

    def test_archivo_con_sintaxis_rota_no_marca_nada(self):
        self.assertEqual(avisos(extra={"roto.py": "def (:\n"}), [])


if __name__ == "__main__":
    unittest.main()
