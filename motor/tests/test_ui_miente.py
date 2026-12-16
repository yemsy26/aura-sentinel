"""Propuesta 6 (m4306): funciones «enviar_*» que no envían y tablas que se escriben y nadie lee."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agente.proyecto import Informe
from agente.ui_miente import funciones_que_no_envian, tablas_sin_leer, ui_que_miente


def _proyecto(d: str, **archivos: str) -> tuple[Path, list[Path]]:
    raiz = Path(d)
    pys = []
    for nombre, texto in archivos.items():
        p = raiz / f"{nombre}.py"
        p.write_text(texto, encoding="utf-8")
        pys.append(p)
    return raiz, pys


class FuncionesQueNoEnvian(unittest.TestCase):
    def _marcadas(self, codigo: str) -> list[str]:
        with tempfile.TemporaryDirectory() as d:
            raiz, pys = _proyecto(d, app=codigo)
            return [n for _a, _l, n in funciones_que_no_envian(raiz, pys)]

    def test_solo_base_de_datos(self):
        self.assertEqual(self._marcadas(
            'def enviar_aviso(conn, i):\n    """Registra un aviso."""\n'
            '    conn.execute("INSERT INTO avisos VALUES (?)", (i,))\n    conn.commit()\n    return True\n'), ["enviar_aviso"])

    def test_no_hace_nada(self):
        self.assertEqual(self._marcadas("def notificar_cliente(x):\n    return True\n"), ["notificar_cliente"])

    def test_envio_real_no_se_marca(self):
        self.assertEqual(self._marcadas(
            "import smtplib\ndef enviar_correo(a):\n    s = smtplib.SMTP('x')\n    s.sendmail('a', a, 'hola')\n"), [])

    def test_llamada_desconocida_no_se_marca(self):
        self.assertEqual(self._marcadas("def enviar(x):\n    requests.post('http://x', json=x)\n"), [])

    def test_docstring_honesto(self):
        self.assertEqual(self._marcadas('def enviar_sms(x):\n    """Simula el envío."""\n    return True\n'), [])

    def test_otro_nombre_no_se_mira(self):
        self.assertEqual(self._marcadas("def guardar(x):\n    return True\n"), [])

    def test_delega_en_funcion_local_que_envia(self):
        self.assertEqual(self._marcadas(
            "def _smtp(x):\n    server.send(x)\ndef enviar_aviso(x):\n    _smtp(x)\n"), [])


class TablasSinLeer(unittest.TestCase):
    def _tablas(self, **archivos: str) -> list[str]:
        with tempfile.TemporaryDirectory() as d:
            raiz, pys = _proyecto(d, **archivos)
            return [t for _a, _l, t in tablas_sin_leer(raiz, pys)]

    def test_escrita_y_nunca_leida(self):
        self.assertEqual(self._tablas(app='c.execute("INSERT INTO detalle VALUES (1)")\n'), ["detalle"])

    def test_leida_con_select(self):
        self.assertEqual(self._tablas(
            app='c.execute("INSERT INTO detalle VALUES (1)")\nc.execute("SELECT * FROM detalle")\n'), [])

    def test_leida_con_join(self):
        self.assertEqual(self._tablas(
            app='c.execute("INSERT INTO detalle VALUES (1)")\nc.execute("SELECT * FROM a JOIN detalle d ON 1")\n'), [])

    def test_delete_no_cuenta_como_lectura(self):
        self.assertEqual(self._tablas(
            app='c.execute("INSERT INTO detalle VALUES (1)")\nc.execute("DELETE FROM detalle")\n'), ["detalle"])

    def test_tablas_de_registro(self):
        self.assertEqual(self._tablas(app='c.execute("INSERT INTO audit_log VALUES (1)")\n'), [])

    def test_orm_no_se_mira(self):
        self.assertEqual(self._tablas(app="from sqlalchemy import Column\nc.execute('INSERT INTO t VALUES (1)')\n"), [])

    def test_nombre_dinamico_no_se_mira(self):
        self.assertEqual(self._tablas(app='c.execute(f"INSERT INTO {t} VALUES (1)")\n'), [])

    def test_lectura_en_sql_suelto(self):
        with tempfile.TemporaryDirectory() as d:
            raiz, pys = _proyecto(d, app='c.execute("INSERT INTO detalle VALUES (1)")\n')
            (raiz / "vistas.sql").write_text("CREATE VIEW v AS SELECT * FROM detalle;", encoding="utf-8")
            self.assertEqual(tablas_sin_leer(raiz, pys), [])


class EnElInforme(unittest.TestCase):
    def test_avisa_arriba(self):
        with tempfile.TemporaryDirectory() as d:
            raiz, pys = _proyecto(d, app="def enviar_aviso(x):\n    return True\n")
            inf = Informe()
            ui_que_miente(raiz, pys, inf)
            self.assertEqual(len(inf.arriba), 1)
            self.assertIn("enviar_aviso", next(iter(inf.arriba)))

    def test_senala_la_plantilla_que_lo_dice(self):
        with tempfile.TemporaryDirectory() as d:
            raiz, pys = _proyecto(d, app="def enviar_aviso(x):\n    return True\n")
            (raiz / "templates").mkdir()
            (raiz / "templates" / "o.html").write_text("<p>ok</p>\n<span>✓ Cliente notificado</span>\n", encoding="utf-8")
            inf = Informe()
            ui_que_miente(raiz, pys, inf)
            self.assertIn("templates/o.html:2", next(iter(inf.arriba)))

    def test_limite(self):
        with tempfile.TemporaryDirectory() as d:
            codigo = "".join(f"def enviar_{i}(x):\n    return True\n" for i in range(9))
            raiz, pys = _proyecto(d, app=codigo)
            inf = Informe()
            ui_que_miente(raiz, pys, inf)
            self.assertEqual(len(inf.arriba), 5)


if __name__ == "__main__":
    unittest.main()
