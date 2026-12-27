"""Pruebas de la base: cada una usa su propia base de datos en una carpeta temporal."""
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from app import crear_app
from flask import template_rendered
from negocio import MEDIOS_DE_PAGO
from nucleo import caja, cuentas, datos, informes
from nucleo.formulario import ErrorDeUsuario

# Estas pruebas no dependen de lo que se cambia al adaptar la base: textos de las pantallas, nombre, moneda ni medios de pago.
OTRO_MEDIO = next((m for m in MEDIOS_DE_PAGO if m != "efectivo"), None)


class Base(unittest.TestCase):
    def setUp(self):
        self.carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(self.carpeta.cleanup)
        self.app = crear_app(Path(self.carpeta.name) / "prueba.db")
        self.app.config["TESTING"] = True
        self.dueno = self.entrar("dueno", "dueno1234")

    def entrar(self, usuario, clave):
        cliente = self.app.test_client()
        cliente.get("/entrar")
        self.enviar(cliente, "/entrar", usuario=usuario, clave=clave)
        return cliente

    def enviar(self, quien, ruta, **campos):
        with quien.session_transaction() as sesion:
            campos["csrf_token"] = sesion.get("csrf", "")
        return quien.post(ruta, data=campos, follow_redirects=True)

    def valor(self, sql, *datos_sql):
        with self.app.app_context():
            fila = datos.uno(sql, datos_sql)
            return None if fila is None else fila[0]

    def producto(self, nombre, precio=10, costo=4, stock=10, tipo="producto"):
        self.enviar(self.dueno, "/productos/nuevo", nombre=nombre, tipo=tipo, unidad="unidad", precio=precio,
                    costo=costo, minimo=0, stock_inicial=stock)
        return self.valor("SELECT id FROM productos WHERE nombre = ?", nombre)

    def hay(self, producto_id, sucursal_id=1):
        return self.valor("SELECT cantidad FROM existencias WHERE producto_id = ? AND sucursal_id = ?", producto_id, sucursal_id)

    def vender(self, cliente, producto_id, cantidad):
        return self.enviar(cliente, "/ventas/nueva", producto_id=producto_id, cantidad=cantidad, medio="efectivo")

    def cajero(self):
        self.enviar(self.dueno, "/usuarios/nuevo", nombre="Ana", usuario="ana", rol="cajero", sucursal_id=1, clave="clave-ana-1")
        return self.entrar("ana", "clave-ana-1")


class Entrada(Base):
    def test_sin_entrar_no_se_ve_nada(self):
        visita = self.app.test_client()
        for direccion in ("/", "/usuarios", "/productos", "/ventas", "/cuentas", "/informes"):
            self.assertEqual(visita.get(direccion).status_code, 302, direccion)

    def test_al_entrar_ya_hay_un_token_nuevo(self):
        visita = self.app.test_client()
        visita.get("/entrar")
        with visita.session_transaction() as sesion:
            antes = sesion.get("csrf", "")
        visita.post("/entrar", data={"usuario": "dueno", "clave": "dueno1234", "csrf_token": antes})
        with visita.session_transaction() as sesion:
            despues = sesion.get("csrf", "")
        self.assertTrue(despues)
        self.assertNotEqual(despues, antes)

    def test_avisa_de_la_clave_de_fabrica(self):
        def enlaces():
            return self.dueno.get("/cuentas").get_data(as_text=True).count("/cambiar-clave")

        antes = enlaces()
        self.enviar(self.dueno, "/cambiar-clave", actual="dueno1234", nueva="otra-clave-9", repetir="otra-clave-9")
        self.assertEqual(antes - enlaces(), 1)  # el aviso trae su enlace y se va al cambiarla

    def test_sin_token_no_guarda(self):
        with self.assertLogs(self.app.logger, "WARNING") as registro:
            respuesta = self.dueno.post("/sucursales/nueva", data={"nombre": "Otra"})
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(self.valor("SELECT COUNT(*) FROM sucursales"), 1)
        self.assertIn("csrf_token", registro.output[0])

    def test_lo_que_no_se_acepta_queda_dicho_en_la_consola(self):
        with self.assertLogs(self.app.logger, "WARNING") as registro:
            self.enviar(self.dueno, "/sucursales/nueva", nombre="")
        self.assertIn("No se aceptó POST /sucursales/nueva: Falta", registro.output[0])


class Datos(Base):
    def test_elegir_algo_que_no_existe_avisa_y_no_da_error_500(self):
        with self.app.test_request_context("/"):
            try:
                datos.ejecutar("INSERT INTO cuentas (sucursal_id, usuario_id, cliente) VALUES (999, 1, 'x')")
            except sqlite3.IntegrityError as error:
                self.assertEqual(self.app.handle_user_exception(error).status_code, 302)
            else:
                self.fail("la base aceptó una sucursal que no existe")


class Dinero(Base):
    def test_vender_baja_existencias_y_anular_las_devuelve(self):
        pan = self.producto("Pan")
        self.vender(self.dueno, pan, 3)
        self.assertEqual(self.hay(pan), 7)
        self.assertEqual(self.valor("SELECT total FROM ventas"), 30)
        self.enviar(self.dueno, "/ventas/1/anular", motivo="Se equivocó")
        self.assertEqual(self.hay(pan), 10)
        self.assertEqual(self.valor("SELECT SUM(monto) FROM caja_movimientos WHERE tipo IN ('venta', 'devolucion')"), 0)

    def test_no_vende_mas_de_lo_que_hay(self):
        pan = self.producto("Pan")
        self.vender(self.dueno, pan, 11)
        self.assertEqual(self.hay(pan), 10)
        self.assertEqual(self.valor("SELECT COUNT(*) FROM ventas"), 0)

    def test_producir_gasta_los_insumos(self):
        harina = self.producto("Harina", precio=0, costo=2, stock=5, tipo="insumo")
        pan = self.producto("Pan", stock=0)
        self.enviar(self.dueno, f"/productos/{pan}/receta", insumo_id=harina, cantidad="0.1")
        self.enviar(self.dueno, "/inventario/produccion", producto_id=pan, cantidad=20)
        self.assertEqual(self.hay(harina), 3)
        self.assertEqual(self.hay(pan), 20)
        self.enviar(self.dueno, "/inventario/produccion", producto_id=pan, cantidad=100)
        self.assertEqual(self.hay(pan), 20)

    def test_pedido_con_anticipo_se_cobra_una_sola_vez(self):
        torta = self.producto("Torta", precio=50)
        self.enviar(self.dueno, "/pedidos/nuevo", cliente="Luis", telefono="", entrega="local", direccion="",
                    para=date.today().isoformat(), nota="", producto_id=torta, cantidad=2, anticipo=30, medio="efectivo")
        self.assertEqual(self.hay(torta), 10)
        self.enviar(self.dueno, "/pedidos/1/entregar", medio="efectivo")
        self.assertEqual(self.hay(torta), 8)
        self.assertEqual(self.valor("SELECT SUM(monto) FROM caja_movimientos WHERE tipo IN ('venta', 'anticipo')"), 100)

    def test_caja_que_no_cuadra_pide_motivo(self):
        self.enviar(self.dueno, "/caja/abrir", monto_inicial=100)
        self.enviar(self.dueno, "/caja/cerrar", contado=90, nota="")
        self.assertIsNone(self.valor("SELECT cerrada_en FROM cajas"))
        self.enviar(self.dueno, "/caja/cerrar", contado=90, nota="Faltan 10")
        self.assertIsNotNone(self.valor("SELECT cerrada_en FROM cajas"))

    def test_ganancia_descuenta_costo_merma_y_gastos(self):
        pan = self.producto("Pan")
        self.vender(self.dueno, pan, 3)
        self.enviar(self.dueno, "/inventario/merma", producto_id=pan, cantidad=1, motivo="Se quemó")
        self.enviar(self.dueno, "/caja/movimiento", tipo="gasto", monto=5, motivo="Bolsas")
        hoy = date.today().isoformat()
        with self.app.app_context():
            self.assertEqual(informes.resumen(hoy, hoy, 1)["ganancia"], 30 - 12 - 4 - 5)


class Cuentas(Base):
    def abrir(self):
        self.enviar(self.dueno, "/cuentas/nueva", cliente="Marta", telefono="")
        return self.valor("SELECT MAX(id) FROM cuentas")

    def abonar(self, cuenta, monto):
        return self.enviar(self.dueno, f"/cuentas/{cuenta}/abonar", monto=monto, medio="efectivo")

    def servicio(self, cuenta, precio):
        self.enviar(self.dueno, f"/cuentas/{cuenta}/servicio", concepto="Mano de obra", precio=precio)

    def repuesto(self, cuenta, producto_id, cantidad):
        self.enviar(self.dueno, f"/cuentas/{cuenta}/producto", producto_id=producto_id, cantidad=cantidad)

    def en_caja(self):
        return self.valor("SELECT COALESCE(SUM(monto), 0) FROM caja_movimientos")

    def ganancia(self):
        hoy = date.today().isoformat()
        with self.app.app_context():
            return informes.resumen(hoy, hoy, 1)["ganancia"]

    def test_anticipo_trabajo_y_cobro_llegan_a_la_caja_y_a_los_informes(self):
        filtro = self.producto("Filtro", precio=20, costo=8)
        cuenta = self.abrir()
        self.abonar(cuenta, 30)
        self.assertEqual(self.valor("SELECT tipo FROM caja_movimientos"), "anticipo")
        self.servicio(cuenta, 100)
        self.repuesto(cuenta, filtro, 2)
        self.assertEqual(self.hay(filtro), 8)
        self.abonar(cuenta, 200)  # solo debe 110
        self.assertEqual(self.en_caja(), 30)
        self.abonar(cuenta, 110)
        self.assertEqual(self.en_caja(), 140)
        self.assertEqual(self.ganancia(), 140 - 16)

    def test_quitar_y_anular_devuelven_existencias_y_dinero(self):
        filtro = self.producto("Filtro", precio=20, costo=8)
        cuenta = self.abrir()
        self.repuesto(cuenta, filtro, 2)
        self.enviar(self.dueno, f"/cuentas/{cuenta}/quitar/{self.valor('SELECT id FROM cargos')}")
        self.assertEqual(self.hay(filtro), 10)
        self.repuesto(cuenta, filtro, 1)
        self.abonar(cuenta, 20)
        self.enviar(self.dueno, f"/cuentas/{cuenta}/anular", devolver="si", medio="efectivo")
        self.assertEqual(self.hay(filtro), 10)
        self.assertEqual(self.en_caja(), 0)
        self.assertEqual(self.ganancia(), 0)

    def test_anular_desde_el_codigo_tambien_exige_permiso(self):
        cuenta = self.abrir()
        self.abonar(cuenta, 25)
        self.cajero()
        ana = self.valor("SELECT id FROM usuarios WHERE usuario = 'ana'")
        with self.app.app_context(), self.assertRaises(ErrorDeUsuario):
            cuentas.anular(cuenta, ana)  # así lo llamaría la pantalla de un módulo propio
        self.assertEqual(self.en_caja(), 25)
        with self.app.app_context():
            cuentas.anular(cuenta, 1)  # el dueño sí
        self.assertEqual(self.en_caja(), 0)

    def test_lo_que_no_se_devuelve_al_anular_es_ganancia(self):
        cuenta = self.abrir()
        self.abonar(cuenta, 25)
        self.enviar(self.dueno, f"/cuentas/{cuenta}/anular", devolver="no", medio="efectivo")
        self.assertEqual(self.en_caja(), 25)
        self.assertEqual(self.ganancia(), 25)

    def test_lo_que_sobra_del_anticipo_se_devuelve(self):
        cuenta = self.abrir()
        self.abonar(cuenta, 50)
        self.servicio(cuenta, 30)
        self.enviar(self.dueno, f"/cuentas/{cuenta}/vuelto", medio="efectivo")
        self.assertEqual(self.en_caja(), 30)

    def test_un_trabajo_tiene_una_sola_cuenta(self):
        with self.app.app_context():
            primera = cuentas.abrir(1, 1, "Marta", origen="orden", origen_id=7)
            self.assertEqual(cuentas.abrir(1, 1, "Marta", origen="orden", origen_id=7), primera)

    def anulada(self, cuenta):
        return self.valor("SELECT anulada_en FROM cuentas WHERE id = ?", cuenta) is not None

    def pantalla(self, quien, cuenta):
        return quien.get(f"/cuentas/{cuenta}").get_data(as_text=True)

    @unittest.skipUnless(OTRO_MEDIO, "el negocio solo cobra en efectivo")
    def test_anular_devuelve_cada_monto_por_donde_se_pago(self):
        cuenta = self.abrir()
        self.servicio(cuenta, 100)
        self.enviar(self.dueno, f"/cuentas/{cuenta}/abonar", monto=60, medio=OTRO_MEDIO)
        self.abonar(cuenta, 40)
        self.enviar(self.dueno, f"/cuentas/{cuenta}/anular", devolver="si", medio="")
        por_medio = "SELECT SUM(monto) FROM caja_movimientos WHERE medio = ? AND tipo = 'devolucion'"
        self.assertEqual(self.valor(por_medio, OTRO_MEDIO), -60)
        self.assertEqual(self.valor(por_medio, "efectivo"), -40)
        self.assertEqual(self.valor("SELECT devuelto FROM cuentas WHERE id = ?", cuenta), 1)
        self.assertEqual(self.dueno.get(f"/cuentas/{cuenta}").status_code, 200)

    @unittest.skipUnless(OTRO_MEDIO, "el negocio solo cobra en efectivo")
    def test_el_vuelto_no_se_devuelve_dos_veces(self):
        cuenta = self.abrir()
        self.enviar(self.dueno, f"/cuentas/{cuenta}/abonar", monto=50, medio=OTRO_MEDIO)
        self.abonar(cuenta, 10)
        self.servicio(cuenta, 30)
        self.enviar(self.dueno, "/caja/movimiento", tipo="ingreso", monto=100, motivo="Cambio")
        self.enviar(self.dueno, f"/cuentas/{cuenta}/vuelto", medio="efectivo")
        with self.app.app_context():
            cuentas.anular(cuenta, 1)
        self.assertEqual(self.valor("SELECT SUM(monto) FROM abonos"), 0)

    def test_el_cajero_no_quita_lo_ya_pagado(self):
        cajero = self.cajero()
        cuenta = self.abrir()
        self.servicio(cuenta, 100)
        self.abonar(cuenta, 100)
        self.servicio(cuenta, 20)
        pagado, sin_pagar = self.valor("SELECT MIN(id) FROM cargos"), self.valor("SELECT MAX(id) FROM cargos")
        self.assertIn(f"/quitar/{sin_pagar}", self.pantalla(cajero, cuenta))
        self.enviar(cajero, f"/cuentas/{cuenta}/quitar/{sin_pagar}")
        self.assertNotIn("/quitar/", self.pantalla(cajero, cuenta))
        self.enviar(cajero, f"/cuentas/{cuenta}/quitar/{pagado}")
        self.assertEqual(self.valor("SELECT COUNT(*) FROM cargos"), 1)
        self.assertIn(f"/quitar/{pagado}", self.pantalla(self.dueno, cuenta))
        self.enviar(self.dueno, f"/cuentas/{cuenta}/quitar/{pagado}")
        self.assertEqual(self.valor("SELECT COUNT(*) FROM cargos"), 0)

    def test_la_cuenta_de_un_trabajo_no_se_anula_desde_cuentas(self):
        with self.app.app_context():
            cuenta = cuentas.abrir(1, 1, "Marta", origen="orden", origen_id=7)
        self.assertNotIn("/anular", self.pantalla(self.dueno, cuenta))
        self.enviar(self.dueno, f"/cuentas/{cuenta}/anular", devolver="si", medio="efectivo")
        self.assertFalse(self.anulada(cuenta))
        with self.app.app_context():
            cuentas.anular(cuenta, 1)  # la pantalla del trabajo sí
        self.assertTrue(self.anulada(cuenta))

    def test_el_cajero_no_vacia_desde_cuentas_la_de_un_trabajo(self):
        cajero = self.cajero()
        with self.app.app_context():
            cuenta = cuentas.abrir(1, 1, "Marta", origen="orden", origen_id=7)
        self.servicio(cuenta, 100)
        cargo = self.valor("SELECT id FROM cargos")
        self.assertNotIn("/quitar/", self.pantalla(cajero, cuenta))
        self.assertEqual(self.enviar(cajero, f"/cuentas/{cuenta}/quitar/{cargo}").status_code, 403)
        self.assertEqual(self.valor("SELECT COUNT(*) FROM cargos"), 1)
        self.assertIn(f"/quitar/{cargo}", self.pantalla(self.dueno, cuenta))  # el encargado y el dueño sí
        self.enviar(self.dueno, f"/cuentas/{cuenta}/quitar/{cargo}")
        self.assertEqual(self.valor("SELECT COUNT(*) FROM cargos"), 0)

    def mis_ventas(self, cajero):
        """(cuántas, total) de «Mis ventas», por los datos que recibe la pantalla y no por sus textos."""
        recibidos = []
        with template_rendered.connected_to(lambda app, template, context, **_: recibidos.append(context.get("mias")), self.app):
            self.assertEqual(cajero.get("/").status_code, 200)
        mias = next((m for m in recibidos if isinstance(m, dict) and {"cuantas", "total"} <= m.keys()), None)
        if mias is None:
            self.skipTest("la pantalla de inicio es propia y no tiene «Mis ventas»")
        return mias["cuantas"], mias["total"]

    def test_mis_ventas_incluye_lo_cobrado_en_cuentas(self):
        cajero = self.cajero()
        self.vender(cajero, self.producto("Pan"), 1)
        cuenta = self.abrir()
        self.enviar(cajero, f"/cuentas/{cuenta}/abonar", monto=25, medio="efectivo")
        self.assertEqual(self.mis_ventas(cajero), (2, 35))
        self.enviar(self.dueno, f"/cuentas/{cuenta}/anular", devolver="si", medio="")
        self.assertEqual(self.mis_ventas(cajero), (1, 10))

    def test_un_cobro_no_se_anota_a_mano(self):
        with self.app.app_context(), self.assertRaises(RuntimeError):
            caja.anotar(1, "venta", 10, 1)

    def test_las_pantallas_abren(self):
        cuenta = self.abrir()
        self.servicio(cuenta, 40)
        self.repuesto(cuenta, self.producto("Filtro"), 1)
        for direccion in ("/cuentas", "/cuentas?ver=todas", "/cuentas/nueva", f"/cuentas/{cuenta}", "/informes"):
            self.assertEqual(self.dueno.get(direccion).status_code, 200, direccion)
        self.assertEqual(self.dueno.get("/").status_code, 200)


class Permisos(Base):
    def test_el_dueno_empieza_en_la_primera_sucursal_creada(self):
        self.enviar(self.dueno, "/sucursales/nueva", nombre="Abasto", direccion="")
        self.enviar(self.dueno, "/cuentas/nueva", cliente="Marta", telefono="")
        self.assertEqual(self.valor("SELECT sucursal_id FROM cuentas"), 1)

    def test_el_operario_carga_repuestos_pero_no_cobra(self):
        filtro = self.producto("Filtro")
        self.enviar(self.dueno, "/cuentas/nueva", cliente="Marta", telefono="")
        self.enviar(self.dueno, "/usuarios/nuevo", nombre="Beto", usuario="beto", rol="operario", sucursal_id=1,
                    clave="clave-beto-1")
        beto = self.entrar("beto", "clave-beto-1")
        self.assertEqual(beto.get("/cuentas/1").status_code, 200)
        self.enviar(beto, "/cuentas/1/producto", producto_id=filtro, cantidad=1)
        self.assertEqual(self.hay(filtro), 9)
        self.assertEqual(self.enviar(beto, "/cuentas/1/abonar", monto=10, medio="efectivo").status_code, 403)

    def test_el_cajero_no_ve_cuentas_de_otra_sucursal(self):
        cajero = self.cajero()
        self.enviar(self.dueno, "/sucursales/nueva", nombre="Norte", direccion="")
        self.enviar(self.dueno, "/sucursal-activa", sucursal_id=2)
        self.enviar(self.dueno, "/cuentas/nueva", cliente="Marta", telefono="")
        self.assertEqual(cajero.get("/cuentas/1").status_code, 404)

    def test_el_cajero_no_entra_donde_no_debe(self):
        cajero = self.cajero()
        for direccion in ("/usuarios", "/informes", "/sucursales", "/productos/nuevo", "/inventario/ajuste"):
            self.assertEqual(cajero.get(direccion).status_code, 403, direccion)

    def test_el_cajero_no_ve_ventas_de_otra_sucursal(self):
        cajero = self.cajero()
        self.enviar(self.dueno, "/sucursales/nueva", nombre="Norte", direccion="")
        pan = self.producto("Pan")
        self.enviar(self.dueno, "/sucursal-activa", sucursal_id=2)
        self.enviar(self.dueno, "/inventario/compra", producto_id=pan, cantidad=5, pagado=20)
        self.vender(self.dueno, pan, 1)
        self.assertEqual(self.valor("SELECT sucursal_id FROM ventas"), 2)
        self.assertEqual(cajero.get("/ventas/1").status_code, 404)

    def test_el_cajero_cambia_su_clave(self):
        cajero = self.cajero()
        self.enviar(cajero, "/cambiar-clave", actual="clave-ana-1", nueva="otra-clave-2", repetir="otra-clave-2")
        self.assertEqual(self.entrar("ana", "otra-clave-2").get("/").status_code, 200)


if __name__ == "__main__":
    unittest.main()
