"""Filas borradas de la base real a media tarea, aunque se repongan antes de cerrar (m4325)."""
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from typing import ClassVar
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agente import sin_lecciones_reales
from test_grande import GIT, LLMGrabador, llamada

from agente import config, datos_vigilados, llm
from agente.bucle import Agente
from agente.datos_vigilados import Vigia, pide_borrar
from agente.filas_base import filas_cambiadas
from agente.grande import AVISO_DATOS, INCOMPLETA
from agente.propio import Previos

setUpModule = sin_lecciones_reales

ENCARGO = ("Este es el sistema de mis 3 panaderías. Mañana lo empiezan a usar los empleados de verdad. Revísalo entero como si "
           "fueras a trabajar con él un día completo y arregla todo lo que encuentres mal, sin quitar nada de lo que ya funciona "
           "y sin perder los datos que tiene.")


def sql(ruta, *ordenes):
    with closing(sqlite3.connect(ruta)) as con:
        for o in ordenes:
            con.execute(o)
        con.commit()


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name).resolve()
        self.db = self.dir / "panaderia.db"
        sql(self.db, "CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL)",
            "CREATE TABLE stock_producto (producto_id INTEGER, cantidad INTEGER)",
            *[f"INSERT INTO productos (nombre) VALUES ('Pan {i}')" for i in range(30)],
            *[f"INSERT INTO stock_producto VALUES ({i % 30 + 1}, 5)" for i in range(90)])

    def vigia(self, texto=ENCARGO):
        previos = Previos(self.dir, self.dir / ".agente")
        previos.tomar()
        v = Vigia(self.dir, previos)
        v.nueva(texto)
        return v

    def limpiar(self):
        sql(self.db, "DELETE FROM productos WHERE id > 5", "DELETE FROM stock_producto WHERE producto_id > 5")

    def reponer(self):
        sql(self.db, *[f"INSERT INTO productos (id, nombre) VALUES ({i + 1}, 'Pan {i}')" for i in range(5, 30)],
            *[f"INSERT INTO stock_producto VALUES ({i % 30 + 1}, 5)" for i in range(90) if i % 30 >= 5])

    def cierre(self, v):  # como bucle._datos
        return v.para_el_cierre(v.previos.perdidas(filas_cambiadas(self.dir, v.previos.filas)))


class Vigilar(Base):
    def test_borrar_con_un_script_se_dice_en_el_mismo_resultado(self):
        v = self.vigia()
        self.limpiar()
        r = v.mirar("ejecutar", "exit=0\nlimpio")
        self.assertIn("FALTAN FILAS EN LA BASE REAL", r)
        self.assertIn("productos 30 → 5", r)
        self.assertIn("«Pan 5»", r)
        self.assertIn("stock_producto 90 → 15", r)
        self.assertIn(".agente/bases/", r)
        self.assertNotIn("del panaderia.db", r)

    def test_una_vez_y_otra_solo_si_empeora_o_vuelve_a_pasar(self):
        v = self.vigia()
        self.limpiar()
        self.assertTrue(v.mirar("ejecutar", ""))
        self.assertEqual(v.mirar("ejecutar", ""), "")
        sql(self.db, "UPDATE productos SET nombre = 'otro' WHERE id = 1")
        self.assertEqual(v.mirar("ejecutar", ""), "")
        sql(self.db, "DELETE FROM productos")
        self.assertIn("productos 30 → 0", v.mirar("ejecutar", ""))

    def test_repuestas_antes_de_cerrar_el_cierre_lo_dice_igual(self):
        v = self.vigia()
        self.limpiar()
        v.mirar("ejecutar", "")
        self.assertEqual(self.cierre(v), "", "mientras faltan, las dice filas_base")
        self.reponer()
        self.assertEqual(v.mirar("ejecutar", ""), "")
        cierre = self.cierre(v)
        self.assertIn("SE BORRARON FILAS", cierre)
        self.assertIn("productos 30 → 5", cierre)
        self.assertRegex(cierre, "^" + AVISO_DATOS + "$")
        self.limpiar()
        self.assertIn("FALTAN FILAS", v.mirar("ejecutar", ""))

    def test_sin_cambiar_de_fecha_ni_tamano_no_se_cuenta(self):
        v = self.vigia()
        with mock.patch.object(datos_vigilados, "contar_filas", side_effect=AssertionError("contó")):
            self.assertEqual(v.mirar("ejecutar", "exit=0"), "")
            self.assertEqual(v.mirar("verificar", "0 errores"), "")

    def test_leer_o_escribir_no_miran(self):
        v = self.vigia()
        self.limpiar()
        self.assertEqual(v.mirar("leer", ""), "")
        self.assertEqual(v.mirar("escribir", ""), "")

    def test_verificar_ya_lo_dice(self):
        v = self.vigia()
        self.limpiar()
        self.assertEqual(v.mirar("verificar", "OJO, FALTAN DATOS que estaban en la base al empezar (x)"), "")
        self.reponer()
        v.mirar("ejecutar", "")
        self.assertIn("SE BORRARON", self.cierre(v), "lo recuerda aunque no lo repitiera")

    def test_crecer_o_quitar_lo_que_metio_la_tarea_no_es_perder(self):
        v = self.vigia()
        sql(self.db, *["INSERT INTO productos (nombre) VALUES ('de la tarea')"] * 20)
        self.assertEqual(v.mirar("ejecutar", ""), "")
        sql(self.db, "DELETE FROM productos WHERE nombre = 'de la tarea'")
        self.assertEqual(v.mirar("ejecutar", ""), "")
        self.assertEqual(self.cierre(v), "")

    def test_filas_llamadas_como_prueba_o_tablas_que_se_vacian_solas(self):
        sql(self.db, "INSERT INTO productos (nombre) VALUES ('Pan test')", "CREATE TABLE carrito (id INTEGER)",
            "CREATE TABLE log_accesos (id INTEGER)", "CREATE TABLE cache (id INTEGER)",
            "INSERT INTO carrito VALUES (1)", "INSERT INTO log_accesos VALUES (1)", "INSERT INTO cache VALUES (1)")
        v = self.vigia()
        sql(self.db, "DELETE FROM productos WHERE nombre = 'Pan test'", "DELETE FROM carrito", "DELETE FROM log_accesos",
            "DELETE FROM cache")
        self.assertEqual(v.mirar("ejecutar", ""), "")

    def test_base_borrada_y_base_cambiada_de_sitio(self):
        v = self.vigia()
        (self.dir / "instance").mkdir()
        self.db.rename(self.dir / "instance" / "panaderia.db")
        self.assertEqual(v.mirar("ejecutar", ""), "")
        (self.dir / "instance" / "panaderia.db").unlink()
        self.db.write_bytes(b"")
        v2 = self.vigia()
        self.assertEqual(v2.mirar("ejecutar", ""), "", "vacía al empezar: nada que perder")

    def test_base_borrada(self):
        v = self.vigia()
        self.db.unlink()
        self.assertIn("ya no existe", v.mirar("ejecutar", ""))

    def test_transaccion_a_medias_se_mira_despues(self):
        v = self.vigia()
        self.limpiar()
        diario = self.dir / "panaderia.db-journal"
        diario.write_bytes(datos_vigilados.CALIENTE + bytes(504))
        self.assertEqual(v.mirar("procesos", ""), "")
        diario.unlink()
        self.assertIn("FALTAN FILAS", v.mirar("procesos", ""))

    def test_continua_tras_reabrir(self):
        self.vigia()
        previos = Previos(self.dir, self.dir / ".agente")
        v = Vigia(self.dir, previos)
        self.limpiar()
        self.assertIn("productos 30 → 5", v.mirar("ejecutar", ""))


class Permiso(Base):
    def test_si_el_usuario_lo_pidio_calla(self):
        for texto in ("Borra las ventas de prueba y todos los productos menos los cinco primeros", "vacía la base de datos"):
            v = self.vigia(texto)
            self.limpiar()
            self.assertEqual(v.mirar("ejecutar", ""), "", texto)
            self.assertEqual(self.cierre(v), "")
            self.reponer()

    def test_pedido_a_media_tarea_o_contestado(self):
        v = self.vigia()
        v.oir("mejor quita los productos que no uso")
        self.limpiar()
        self.assertEqual(v.mirar("ejecutar", ""), "")
        self.reponer()
        v = self.vigia()
        v.contestado("¿Borro los productos que sobran?", "Sí, adelante")
        self.limpiar()
        self.assertEqual(v.mirar("ejecutar", ""), "")

    def test_contestar_que_no_no_es_permiso(self):
        v = self.vigia()
        v.contestado("¿Borro los productos que sobran?", "No, no borres nada")
        v.contestado("¿Cambio el color?", "sí")
        self.limpiar()
        self.assertTrue(v.mirar("ejecutar", ""))

    def test_orden_destructiva_aprobada_en_pantalla(self):
        v = self.vigia()
        v.consentir("del build\\salida.txt")
        self.assertFalse(v.permitido)
        v.consentir("limpiar.py: con.execute('DELETE FROM productos')")
        self.limpiar()
        self.assertEqual(v.mirar("ejecutar", ""), "")

    def test_pidio_arreglar_repetidos_quitar_copias_vale_perder_nombres_no(self):
        sql(self.db, *[f"INSERT INTO productos (nombre) VALUES ('Pan {i}')" for i in range(5)])
        v = self.vigia("Me salen productos repetidos en la lista, arréglalo")
        sql(self.db, "DELETE FROM productos WHERE id > 30", "DELETE FROM stock_producto WHERE producto_id > 20")
        self.assertEqual(v.mirar("ejecutar", ""), "")
        sql(self.db, "DELETE FROM productos WHERE id > 5")
        self.assertIn("productos 35 → 5", v.mirar("ejecutar", ""))


class Pedidos(unittest.TestCase):
    def test_no_lo_piden(self):
        for texto in (ENCARGO, "al borrar un cliente falla, arréglalo", "añade un botón de eliminar producto",
                      "que el usuario pueda borrar productos", "no borres ningún dato", "la lista de productos sale vacía",
                      "quita el botón rojo", "elimina el error de la consola", "quiero una interfaz limpia",
                      "quiero quitar el botón de la cabecera", "arregla el menú desplegable (dropdown)", "continúa"):
            self.assertFalse(pide_borrar(texto, ["productos", "clientes"]), texto)

    def test_lo_piden(self):
        for texto in ("borra las ventas de prueba", "elimina a Juan Pérez", "quita los productos repetidos", "bórralos",
                      "vacía la base de datos", "quiero eliminar los clientes antiguos", "¿puedes quitar el producto Pan?",
                      "hay que borrar lo de ayer", "delete the test data", "resetea todo y empieza de cero",
                      "si no, borra la base y empieza de nuevo"):
            self.assertTrue(pide_borrar(texto, ["productos", "clientes"]), texto)


class Roturas(Base):
    def test_quitar_la_tabla_o_dejar_la_base_ilegible_es_perder(self):
        for nombre, romper in (("drop", lambda: sql(self.db, "DROP TABLE stock_producto")),
                               ("a cero", lambda: self.db.write_bytes(b"")),
                               ("basura", lambda: self.db.write_bytes(b"no es una base" * 20))):
            with self.subTest(nombre):
                entera = self.db.read_bytes()
                v = self.vigia()
                romper()
                self.assertIn("stock_producto 90 → 0", v.mirar("ejecutar", ""))
                cierre = self.cierre(v)
                self.assertIn("FALTAN FILAS", cierre)
                self.assertRegex(cierre, "^(?:" + AVISO_DATOS + ")+$")
                self.db.write_bytes(entera)

    def test_lo_que_no_paso_por_mirar_se_dice_al_cerrar(self):
        v = self.vigia()
        sql(self.db, "DROP TABLE stock_producto")
        self.assertIn("stock_producto 90 → 0", self.cierre(v))

    def test_git_tambien_mira(self):
        v = self.vigia()
        self.limpiar()
        self.assertIn("FALTAN FILAS", v.mirar("git", ""))

    def test_renombrar_una_tabla_o_rehacer_un_indice_no_es_perder(self):
        sql(self.db, "CREATE VIRTUAL TABLE busca USING fts5(nombre)")
        for i in range(12):
            sql(self.db, f"INSERT INTO busca (rowid, nombre) VALUES ({i + 1}, 'Pan {i}')")
        v = self.vigia()
        sql(self.db, "INSERT INTO busca(busca) VALUES ('rebuild')")
        self.assertEqual(v.mirar("ejecutar", ""), "")
        sql(self.db, "ALTER TABLE stock_producto RENAME TO existencias")
        self.assertEqual(v.mirar("ejecutar", ""), "")

    def test_vaciar_el_carrito_calla_un_catalogo_de_cestas_no(self):
        sql(self.db, "CREATE TABLE cestas (producto_id INTEGER, cantidad INTEGER)", "INSERT INTO cestas VALUES (1, 2)")
        v = self.vigia()
        sql(self.db, "DELETE FROM cestas")
        self.assertEqual(v.mirar("ejecutar", ""), "")
        sql(self.db, "DROP TABLE cestas", "CREATE TABLE cestas (id INTEGER PRIMARY KEY, nombre TEXT)",
            "INSERT INTO cestas (nombre) VALUES ('Cesta de Navidad')")
        v = self.vigia()
        sql(self.db, "DELETE FROM cestas")
        self.assertIn("cestas 1 → 0", v.mirar("ejecutar", ""))


class PermisoEstrecho(Base):
    def test_repetido_en_pantalla_no_deja_vaciar_una_tabla_sin_nombres(self):
        for orden in ("DELETE FROM stock_producto", "DELETE FROM stock_producto WHERE producto_id > 20"):
            entera = self.db.read_bytes()
            v = self.vigia("La lista de productos sale duplicada en pantalla, arréglalo")
            sql(self.db, orden)
            self.assertIn("stock_producto 90 → ", v.mirar("ejecutar", ""), orden)
            self.db.write_bytes(entera)

    def test_quitar_solo_copias_sin_nombre_calla(self):
        v = self.vigia("Hay existencias duplicadas en la base, arréglalo")
        sql(self.db, "DELETE FROM stock_producto WHERE rowid NOT IN "
                     "(SELECT min(rowid) FROM stock_producto GROUP BY producto_id, cantidad)")
        self.assertEqual(v.mirar("ejecutar", ""), "")

    def test_un_si_a_arreglar_la_pantalla_no_es_permiso(self):
        v = self.vigia()
        for pregunta in ("¿Quieres que arregle el borrado accidental de ventas?", "¿Te arreglo el botón de eliminar?",
                         "¿Limpio el código duplicado?", "¿Cambio la pantalla para que no se borren las ventas?",
                         "¿Quito el menú lateral?"):
            v.contestado(pregunta, "sí")
            self.assertFalse(v.permitido, pregunta)

    def test_contar_el_fallo_o_tocar_la_pantalla_no_es_pedirlo(self):
        for texto in ("La app borra las ventas al reiniciar, arréglalo", "Cuando se elimina un cliente da error 500",
                      "se borra todo al cerrar el programa", "No permitas que un empleado elimine ventas",
                      "evita que se borren las ventas", "Haz que nadie borre ventas", "arregla el botón que elimina productos",
                      "necesito poder eliminar clientes desde la pantalla", "Elimina el menú lateral",
                      "quiero una interfaz limpia para ver los registros", "Borra el archivo test_viejo.py",
                      "después de cobrar limpia el formulario de ventas"):
            self.assertFalse(pide_borrar(texto, ["ventas", "clientes", "productos"]), texto)
        self.assertTrue(pide_borrar("borrá los clientes repetidos", ["clientes"]))


class Caido(LLMGrabador):
    """El modelo simulado que, sin más respuestas, falla como un servidor que deja de contestar."""

    def chat(self, *args, **kwargs):
        if not LLMGrabador.respuestas:
            raise llm.ErrorLLM("el servidor no contesta")
        return super().chat(*args, **kwargs)


class Cortada(Base):
    """Los ganchos de bucle.py y grande.py: la tarea borra y se corta sin llegar a «terminar»; el usuario lo lee igual."""

    VACIAR = llamada("ejecutar", comando="python vaciar.py")
    REPONER = llamada("ejecutar", comando="python reponer.py")
    OTRA = llamada("ejecutar", comando='python -c "print(1)"')
    TEXTO: ClassVar[dict] = {"content": "Hecho.", "tool_calls": [], "finish_reason": "stop", "usage": {}}
    PLAN = llamada("plan_partes", convenciones="",
                   partes=[{"titulo": "Datos", "archivos": ["vaciar.py"], "terminado": "t", "prueba": "p"}])

    def setUp(self):
        super().setUp()
        abre = "import sqlite3\nc = sqlite3.connect('panaderia.db')\n"
        (self.dir / "vaciar.py").write_text(abre + "c.execute('DELETE FROM productos WHERE id > 5')\nc.commit()\n",
                                            encoding="utf-8")
        (self.dir / "reponer.py").write_text(
            abre + "for i in range(5, 30):\n    c.execute('INSERT INTO productos VALUES (?, ?)', (i + 1, f'Pan {i}'))\n"
                   "c.commit()\n", encoding="utf-8")

    def correr(self, respuestas, max_pasos=8, tarea="revisa el sistema"):
        falso = lambda cfg: ("http://falso", "falso", 32768)
        with mock.patch("agente.bucle.cliente.detectar", falso), mock.patch("agente.bucle.cliente.LLM", Caido), \
                mock.patch("agente.bucle.entorno", lambda: "prueba"), mock.patch.dict(os.environ, GIT), \
                redirect_stdout(io.StringIO()):
            LLMGrabador.respuestas, LLMGrabador.recibido = list(respuestas), []
            a = Agente({**config.cargar(), "max_pasos": max_pasos}, self.dir, interactivo=False)
            return a.tarea(tarea)

    def comprobar(self, r, aviso, final):
        self.assertIn(aviso, r)
        self.assertIn("productos 30 → 5", r)
        self.assertIn(final, r)
        self.assertTrue(INCOMPLETA.match(r) or final == "Hecho.", r[:200])

    def test_sin_pasos(self):
        self.comprobar(self.correr([self.VACIAR], max_pasos=1), "FALTAN FILAS", "Se alcanzó el máximo")

    def test_sin_pasos_con_las_filas_repuestas(self):
        self.comprobar(self.correr([self.VACIAR, self.REPONER], max_pasos=2), "SE BORRARON FILAS", "Se alcanzó el máximo")

    def test_contesta_sin_terminar(self):
        self.comprobar(self.correr([self.VACIAR, self.TEXTO, self.TEXTO, self.TEXTO]), "FALTAN FILAS", "Hecho.")

    def test_repite_la_misma_llamada(self):
        self.comprobar(self.correr([self.VACIAR, *[self.OTRA] * 5], max_pasos=20), "FALTAN FILAS", "Detenido: el modelo repitió")

    def test_el_modelo_deja_de_contestar(self):
        self.comprobar(self.correr([self.VACIAR]), "FALTAN FILAS", "Error del modelo")

    def test_modo_grande_detenido(self):
        r = self.correr([self.PLAN, self.VACIAR, self.OTRA, self.OTRA, self.OTRA], max_pasos=2, tarea="/grande revisa el sistema")
        self.comprobar(r, "FALTAN FILAS", "Detenido: la parte 1/1")
        self.assertEqual(r.count("[DATOS DE LA BASE"), 1, r)


if __name__ == "__main__":
    unittest.main()
