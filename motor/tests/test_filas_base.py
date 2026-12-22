"""Las pruebas hechas sobre la base real del proyecto se dicen en el cierre (m4315)."""
import json
import os
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import test_grande as base

from agente.filas_base import (
    GUARDADAS,
    TOPE_BASES,
    bloque_de_datos,
    contar_filas,
    copiar_bases,
    es_base,
    filas_cambiadas,
)
from agente.grande import DELANTE, INCOMPLETA
from agente.propio import Previos


def sql(ruta, *ordenes):
    with closing(sqlite3.connect(ruta)) as con:
        for o in ordenes:
            con.execute(o)
        con.commit()


VENTAS = "CREATE TABLE ventas (id INTEGER PRIMARY KEY, total REAL)"


class Contar(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name).resolve()
        self.db = self.dir / "panaderia.db"
        sql(self.db, VENTAS, "CREATE TABLE sesiones (id INTEGER)", "INSERT INTO ventas (total) VALUES (10)")

    def previos(self):
        p = Previos(self.dir, self.dir / ".agente")
        p.tomar()
        return p

    def test_ventas_de_mas(self):
        p = self.previos()
        sql(self.db, "INSERT INTO ventas (total) VALUES (1), (2), (3)")
        self.assertEqual(filas_cambiadas(self.dir, p.filas), {"panaderia.db": {"ventas": 3}})

    def test_filas_de_menos_y_tabla_nueva_con_datos(self):
        p = self.previos()
        sql(self.db, "DELETE FROM ventas", "CREATE TABLE cierres (id INTEGER)", "INSERT INTO cierres VALUES (1)")
        self.assertEqual(filas_cambiadas(self.dir, p.filas), {"panaderia.db": {"ventas": -1, "cierres": 1}})

    def test_sin_cambios_una_sesion_o_una_tabla_vacia_no_dicen_nada(self):
        p = self.previos()
        sql(self.db, "INSERT INTO sesiones VALUES (1)", "CREATE TABLE mermas (id INTEGER)", "UPDATE ventas SET total = 5")
        self.assertEqual(filas_cambiadas(self.dir, p.filas), {})
        self.assertEqual(bloque_de_datos({}), "")

    def test_una_tabla_quitada_no_son_datos(self):
        p = self.previos()
        sql(self.db, "DROP TABLE ventas")
        self.assertEqual(filas_cambiadas(self.dir, p.filas), {})

    def test_base_creada_o_borrada_en_la_tarea(self):
        p = self.previos()
        sql(self.dir / "nueva.db", VENTAS, "INSERT INTO ventas (total) VALUES (1)")
        self.db.unlink()
        self.assertEqual(filas_cambiadas(self.dir, p.filas), {})

    def test_las_de_pruebas_y_las_copias_no_son_la_real(self):
        for n in ("test.db", "test_ventas.db", "tests/datos.db", "ventas_prueba.db", "copia/ventas.db", "ventas.bak.db", "tmp1.db"):
            self.assertFalse(es_base(n), n)
        for n in ("panaderia.db", "data/tienda.sqlite3", "instance/contestas.db", "templado.sqlite"):
            self.assertTrue(es_base(n), n)

    def test_lee_lo_que_aun_esta_en_el_wal(self):
        p = self.previos()
        con = sqlite3.connect(self.db)
        self.addCleanup(con.close)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("INSERT INTO ventas (total) VALUES (7)")
        con.commit()
        self.assertEqual(filas_cambiadas(self.dir, p.filas), {"panaderia.db": {"ventas": 1}})

    def test_no_cambia_la_base_ni_deja_archivos_al_lado(self):
        antes, nombres = self.db.read_bytes(), sorted(x.name for x in self.dir.iterdir())
        contar_filas(self.dir, ["panaderia.db"])
        self.assertEqual((self.db.read_bytes(), sorted(x.name for x in self.dir.iterdir())), (antes, nombres))

    def test_un_archivo_que_no_es_sqlite_y_nombres_raros(self):
        (self.dir / "thumbs.db").write_bytes(b"no es una base" * 100)
        sql(self.dir / "rara.db", 'CREATE TABLE "con ""comillas""" (id INTEGER)', 'INSERT INTO "con ""comillas""" VALUES (1)')
        self.assertEqual(contar_filas(self.dir, ["thumbs.db", "rara.db", "falta.db"]), {"rara.db": {'con "comillas"': 1}})

    def test_tope_de_bases(self):
        for i in range(TOPE_BASES + 3):
            sql(self.dir / f"b{i}.db", VENTAS)
        self.assertEqual(len(contar_filas(self.dir, [f"b{i}.db" for i in range(TOPE_BASES + 3)])), TOPE_BASES)

    def test_reabrir_aura_conserva_la_cuenta(self):
        self.previos()
        sql(self.db, "INSERT INTO ventas (total) VALUES (1)")
        otro = Previos(self.dir, self.dir / ".agente")
        otro.cargar()
        self.assertEqual(filas_cambiadas(self.dir, otro.filas), {"panaderia.db": {"ventas": 1}})

    def test_una_foto_de_una_version_anterior_sigue_valiendo(self):
        self.previos()
        f = self.dir / ".agente" / "previos.json"
        datos = json.loads(f.read_text(encoding="utf-8"))
        del datos["filas"]
        f.write_text(json.dumps(datos), encoding="utf-8")
        otro = Previos(self.dir, self.dir / ".agente")
        otro.cargar()
        self.assertEqual((otro.filas, "panaderia.db" in otro.rutas), ({}, True))


class Perdidas(unittest.TestCase):
    """Una tarea que deja la base con menos de lo que había: se dice qué falta y dónde está la copia (m4318)."""

    def setUp(self):
        Contar.setUp(self)
        sql(self.db, "CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT)", "INSERT INTO productos (nombre) VALUES ('Barra'), ('Croissant'), ('Pan Test')")

    previos = Contar.previos

    def faltan(self, p):
        return p.perdidas(filas_cambiadas(self.dir, p.filas))

    def test_dice_cuales_y_la_copia_los_tiene(self):
        p = self.previos()
        sql(self.db, "DELETE FROM productos", "INSERT INTO productos (nombre) VALUES ('Barra')")
        self.assertEqual(self.faltan(p), {"panaderia.db": {"productos": "productos 3 → 1 (faltan «Croissant», «Pan Test»)"}})
        with closing(sqlite3.connect(self.dir / p.copias / "panaderia.db")) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM productos").fetchone(), (3,))

    def test_quitar_filas_de_prueba_es_limpiar(self):
        p = self.previos()
        sql(self.db, "DELETE FROM productos WHERE nombre = 'Pan Test'")
        self.assertEqual(self.faltan(p), {})

    def test_una_tabla_sin_nombres(self):
        p = self.previos()
        sql(self.db, "DELETE FROM ventas")
        self.assertEqual(self.faltan(p), {"panaderia.db": {"ventas": "ventas 1 → 0"}})

    def test_base_borrada_o_cambiada_de_sitio(self):
        p = self.previos()
        (self.dir / "datos").mkdir()
        self.db.rename(self.dir / "datos" / "tienda.db")
        self.assertEqual(self.faltan(p), {})
        (self.dir / "datos" / "tienda.db").unlink()
        self.assertIn("ya no existe, y tenía", self.faltan(p)["panaderia.db"][""])

    def test_lo_perdido_sale_aparte_de_lo_que_se_sumo(self):
        p = self.previos()
        sql(self.db, "DELETE FROM productos WHERE nombre = 'Barra'", "INSERT INTO ventas (total) VALUES (3)")
        cambios = filas_cambiadas(self.dir, p.filas)
        falta, suma, fin = bloque_de_datos(cambios, p.perdidas(cambios), p.copias).split("\n")
        self.assertIn("productos 3 → 2 (falta «Barra»)", falta)
        self.assertIn(f"hay una copia de la base de antes de la tarea en {p.copias}]", falta)
        self.assertIn("ventas +1", suma)
        self.assertNotIn("productos", suma)
        self.assertEqual(fin, "")

    def test_la_copia_no_se_repite_si_nada_cambio(self):
        p, q = self.previos(), self.previos()
        self.assertTrue(p.copias.startswith(".agente/bases/"))
        self.assertEqual(p.copias, q.copias)
        self.assertEqual((self.dir / ".agente" / "bases" / ".gitignore").read_text("utf-8"), "*\n")
        self.assertEqual(list(contar_filas(self.dir, q.filas)), ["panaderia.db"])  # la copia no es otra base del proyecto

    def test_se_guardan_las_ultimas(self):
        casa = self.dir / ".agente" / "bases"
        for n in range(GUARDADAS + 2):
            (casa / f"20250101-00000{n}").mkdir(parents=True)
        nueva = self.previos().copias.rsplit("/", 1)[1]
        quedan = sorted(d.name for d in casa.iterdir() if d.is_dir())
        self.assertEqual((len(quedan), quedan[-1], quedan[0]), (GUARDADAS, nueva, "20250101-000003"))

    def test_cambiada_desde_la_ultima_copia_se_copia_otra_vez(self):
        p = self.previos()
        vieja = self.dir / p.copias
        vieja.rename(vieja.with_name("20250101-000000"))
        os.utime(self.dir / ".agente" / "bases" / "20250101-000000" / "panaderia.db", (1, 1))
        self.assertNotIn("20250101-000000", self.previos().copias)

    def test_sin_datos_no_hay_copia(self):
        sql(self.db, "DELETE FROM ventas", "DELETE FROM productos")
        self.assertEqual(copiar_bases(self.dir, contar_filas(self.dir, ["panaderia.db"]), self.dir / ".agente"), "")
        self.assertFalse((self.dir / ".agente" / "bases").exists())

    def test_continua_sigue_sabiendo_donde_esta_la_copia(self):
        p = self.previos()
        sql(self.db, "DELETE FROM productos WHERE nombre = 'Barra'")
        otro = Previos(self.dir, self.dir / ".agente")
        otro.cargar()
        self.assertEqual(otro.copias, p.copias)
        self.assertIn("«Barra»", self.faltan(otro)["panaderia.db"]["productos"])


class Cierre(base.Temporal):
    agente = base.TestFlujo.agente

    def tearDown(self):
        for p in getattr(self, "parches", []):
            p.stop()
        super().tearDown()

    def setUp(self):
        super().setUp()
        self.db = Path(self.dir) / "panaderia.db"
        sql(self.db, VENTAS)

    def test_sale_en_el_cierre_y_el_modo_grande_lo_reconoce(self):
        a = self.agente()
        a.h.nueva_tarea(0, "arregla la venta")
        self.assertEqual(a._datos(), "")
        sql(self.db, "INSERT INTO ventas (total) VALUES (1), (2)")
        b = a._cambios()
        self.assertIn("panaderia.db: ventas +2", b)
        self.assertNotIn("borra", a._datos().lower())
        self.assertEqual(re.sub(rf"\A{DELANTE}", "", b + "Hecho."), "Hecho.")
        self.assertTrue(INCOMPLETA.match(b + "Detenido por el usuario"))

    def test_verificar_lo_avisa_una_vez_por_tarea(self):
        a = self.agente()
        base.escribir(self.dir, "a.py", "x = 1\n")
        a.h.nueva_tarea(0, "arregla la venta")
        self.assertNotIn("COPIA de la base", a.h.verificar_cmd())
        sql(self.db, "INSERT INTO ventas (total) VALUES (1)")
        primero = a.h.verificar_cmd()
        self.assertIn("ventas +1", primero)
        self.assertIn("No borres filas por tu cuenta", primero)
        self.assertNotIn("COPIA de la base", a.h.verificar_cmd())

    def test_lo_perdido_se_avisa_una_vez_y_no_deja_dar_por_bueno_el_cierre(self):
        sql(self.db, "INSERT INTO ventas (total) VALUES (1), (2)")
        a = self.agente()
        base.escribir(self.dir, "a.py", "x = 1\n")
        a.h.nueva_tarea(0, "arregla la venta")
        a.ctx.tarea = "arregla la venta"
        sql(self.db, "DELETE FROM ventas")
        self.assertIn("OJO, FALTAN DATOS", a.h.verificar_cmd())
        self.assertNotIn("OJO, FALTAN DATOS", a.h.verificar_cmd())
        self.assertIn("faltan datos que estaban en la base al empezar: panaderia.db: ventas 2 → 0", a._estado_del_cierre("Hecho."))
        b = a._cambios()
        self.assertIn("FALTAN FILAS", b)
        self.assertEqual(re.sub(rf"\A{DELANTE}", "", b + "Hecho."), "Hecho.")
        a.ctx.tarea = "borra las ventas de prueba"
        self.assertNotIn("faltan datos", a._estado_del_cierre("Hecho."))

    def test_nombrar_el_borrado_no_es_pedirlo(self):
        """m4325: «arregla que al borrar un cliente falla» callaba que faltaban datos al cerrar."""
        sql(self.db, "INSERT INTO ventas (total) VALUES (1), (2)")
        a = self.agente()
        a.h.nueva_tarea(0, "arregla que al borrar un cliente falla")
        sql(self.db, "DELETE FROM ventas")
        for tarea in ("arregla que al borrar un cliente falla", "el botón de borrar no responde, arréglalo",
                      "limpia el código de la venta"):
            a.ctx.tarea = tarea
            self.assertIn("faltan datos que estaban en la base al empezar", a._estado_del_cierre("Hecho."), tarea)
        a.ctx.anadidos = ["y de paso vacía las ventas"]  # lo que añadió al pedir que siguiera
        self.assertNotIn("faltan datos", a._estado_del_cierre("Hecho."))
        a.ctx.anadidos = []
        a.h.vigia.contestado("¿Borro las ventas de prueba?", "sí")
        self.assertNotIn("faltan datos", a._estado_del_cierre("Hecho."))


if __name__ == "__main__":
    unittest.main()
