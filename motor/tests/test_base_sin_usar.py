"""Sobre la base de negocio: lo propio que cobra o gasta sin la caja y el inventario de la base se avisa (m4327)."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import base_negocio, verificacion
from agente.base_sin_usar import base_sin_usar, pantallas_de_la_base
from agente.proyecto import Informe
from agente.verificacion import informe_proyecto

COBRO = '''from nucleo import caja, cuentas
from nucleo.datos import ejecutar, transaccion


def cobrar(factura_id, monto):
    with transaccion():
        ejecutar("INSERT INTO factura_cobros (factura_id, monto, medio) "
                 "VALUES (?, ?, ?)", (factura_id, monto, "efectivo"))
        ejecutar("UPDATE facturas SET pagado = ? WHERE id = ?", (monto, factura_id))
'''
LINEA = '''from nucleo import inventario
from nucleo.datos import ejecutar, transaccion


def agregar(orden_id, producto_id, cantidad):
    with transaccion():
        ejecutar("INSERT INTO orden_lineas (orden_id, producto_id, cantidad) VALUES (?, ?, ?)",
                 (orden_id, producto_id, cantidad))
'''
ANOTA = '        cuentas.abonar(1, 1, monto)\n'
A_MANO = '        caja.anotar(1, "venta", monto, 1)\n'
ORDEN = '''from nucleo.datos import ejecutar


def nueva(cliente, anticipo):
    ejecutar("INSERT INTO ordenes (cliente, anticipo) VALUES (?, ?)", (cliente, anticipo))
'''
FACTURA = '''from nucleo import cuentas
from nucleo.datos import ejecutar


def facturar(orden_id, total):
    ejecutar("INSERT INTO facturas (orden_id, total) VALUES (?, ?)", (orden_id, total))
'''
MUEVE = '        inventario.mover(1, producto_id, -cantidad, "consumo", 1)\n'
# Un taller: el trabajo tiene cuenta y además una tabla propia con producto y cantidad.
TALLER = '''from nucleo import cuentas, inventario
from nucleo.datos import consultar, ejecutar, transaccion


def abrir(orden_id):
    return cuentas.abrir(1, 1, "Ana", "orden", orden_id)


def anotar(orden_id, producto_id, cantidad):
    ejecutar("INSERT INTO orden_materiales (orden_id, producto_id, cantidad) VALUES (?, ?, ?)",
             (orden_id, producto_id, cantidad))
'''
COBRAR_REPUESTO = '''

def repuesto(orden_id, producto_id, cantidad):
    cuentas.cargar_producto(abrir(orden_id), 1, producto_id, cantidad)
'''


class BaseSinUsar(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.raiz = Path(tmp.name)
        base_negocio.copiar(self.raiz)

    def informe(self, **archivos):
        for nombre, texto in archivos.items():
            (self.raiz / "propio" / f"{nombre}.py").write_text(texto, encoding="utf-8")
        inf = Informe()
        base_sin_usar(self.raiz, inf)
        return inf

    def propio(self, **archivos):
        return self.informe(**archivos).errores

    def otra_portada(self):
        portada = self.raiz / "plantillas" / "inicio.html"
        portada.write_text(portada.read_text(encoding="utf-8") + "<p>Órdenes de hoy</p>\n", encoding="utf-8")

    def test_la_base_recien_copiada_no_avisa(self):
        self.assertEqual(self.propio(), [])

    def test_cobro_sin_caja_y_portada_sin_cambiar(self):
        errores = self.propio(facturacion=COBRO)
        self.assertEqual(len(errores), 2)
        self.assertIn("facturacion.py:7 — El cobro no llega a la caja", errores[0])
        self.assertIn("cuentas.abrir", errores[0])
        self.assertIn("La portada sigue siendo la de la base", errores[1])

    def test_cobro_con_caja(self):
        self.otra_portada()
        self.assertEqual(self.propio(facturacion=COBRO + ANOTA), [])

    def test_cobro_con_caja_en_otra_funcion_y_con_otro_nombre(self):
        self.otra_portada()
        texto = COBRO + "    _a_caja(monto)\n\n\ndef _a_caja(monto):\n    apuntar(1, 1, monto)\n"
        self.assertEqual(self.propio(facturacion="from nucleo.cuentas import abonar as apuntar\n" + texto), [])

    def test_lo_que_paga_un_cliente_no_se_anota_a_mano(self):
        self.otra_portada()
        for texto in (COBRO + A_MANO, COBRO + A_MANO.replace("caja.anotar", "caja._anotar")):
            errores = self.propio(facturacion=texto)
            self.assertEqual(len(errores), 1, errores)
            self.assertIn("facturacion.py:10 — Lo que paga un cliente no se anota a mano", errores[0])

    def test_un_gasto_si_se_anota_en_la_caja(self):
        self.otra_portada()
        texto = COBRO.replace("factura_cobros", "pagos_proveedor") + A_MANO.replace('"venta", monto', '"gasto", -monto')
        self.assertEqual(self.propio(compras=texto), [])

    def test_el_anticipo_guardado_no_esta_en_la_caja(self):
        self.otra_portada()
        errores = self.propio(ordenes=ORDEN)
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("«ordenes»", errores[0])

    def test_factura_propia_sin_cuentas(self):
        errores = self.propio(facturacion=FACTURA)
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("La factura es la cuenta de cliente", errores[0])
        con = FACTURA + '    cuentas.cargar(1, 1, "Mano de obra", total)\n'
        self.assertEqual(self.propio(facturacion=con), [])
        self.assertEqual(self.propio(facturacion=FACTURA.replace("INTO facturas ", "INTO facturas_compra ")), [])

    def doble(self, texto):
        errores = self.propio(taller=texto)
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("«orden_materiales» y la cuenta del cliente guardan lo mismo", errores[0])

    def solo_aviso(self, texto):
        inf = self.informe(taller=texto)
        self.assertEqual(inf.errores, [])
        self.assertEqual(len(inf.avisos), 1, inf.avisos)
        self.assertIn("«orden_materiales» guarda producto y cantidad", inf.avisos[0])

    def test_la_misma_pieza_en_la_cuenta_y_movida_aparte(self):
        cargo = "    cuentas.cargar_producto(abrir(orden_id), 1, producto_id, cantidad)\n"
        mueve = '    inventario.mover(1, producto_id, -cantidad, "consumo", 1)\n'
        self.doble(TALLER + mueve + cargo)
        a_mano = '    producto = inventario.producto(producto_id)\n    cuentas.cargar(1, 1, producto["nombre"], producto["precio"])\n'
        self.doble(TALLER + mueve + a_mano)
        ayudante = "    _sacar(producto_id, cantidad)\n" + cargo
        self.doble(TALLER + ayudante + "\n\ndef _sacar(pid, n):\n    inventario.mover(1, pid, -n, 'consumo', 1)\n")

    def test_la_cuenta_cargada_desde_la_tabla(self):
        cobrar = '''

def cobrar(orden_id, cuenta_id):
    filas = consultar("SELECT * FROM orden_materiales WHERE orden_id = ?", (orden_id,))
    for fila in filas:
        cuentas.cargar_producto(cuenta_id, 1, fila["producto_id"], fila["cantidad"])
'''
        mueve = '    inventario.mover(1, producto_id, -cantidad, "consumo", 1)\n'
        self.doble(TALLER + mueve + cobrar)
        self.doble(TALLER + mueve + cobrar.replace("cargar_producto", "cargar").replace('["producto_id"]', '["nombre"]'))

    def test_sin_prueba_de_duplicado_es_aviso(self):
        mueve = '    inventario.mover(1, producto_id, -cantidad, "consumo", 1)\n'
        # Consumibles que no se cobran (se mueven) y, aparte, repuestos que van a la cuenta.
        self.solo_aviso(TALLER + mueve + COBRAR_REPUESTO)
        # La anotación del mecánico junto a cargar_producto, que ya descuenta.
        self.solo_aviso(TALLER + "    cuentas.cargar_producto(abrir(orden_id), 1, producto_id, cantidad)\n")
        # Ramas distintas: o se cobra o se gasta.
        self.solo_aviso(TALLER + "    if request.form.get('cobrar'):\n"
                        "        cuentas.cargar_producto(1, 1, producto_id, cantidad)\n"
                        "    else:\n    " + mueve)
        # Devolver una pieza a la vez que se carga otra cosa no es descontar dos veces.
        self.solo_aviso(TALLER + mueve.replace("-cantidad", "cantidad") + "    cuentas.cargar_producto(1, 1, producto_id, 1)\n")

    def test_las_pantallas_de_la_base_sin_tocar_no_se_discuten(self):
        direcciones = ["/pedidos", "/pedidos/2", "/cuentas", "/cuentas?ver=todas", "/cuentas/3"]
        self.assertEqual(pantallas_de_la_base(self.raiz, [*direcciones, "/no/existe"]), set(direcciones))
        vista = self.raiz / "vistas" / "pedidos.py"
        texto = vista.read_text(encoding="utf-8")
        vista.write_text(texto.replace("abiertos=not todos)", "abiertos=False)"), encoding="utf-8")
        self.assertEqual(pantallas_de_la_base(self.raiz, direcciones),
                         {"/pedidos/2", "/cuentas", "/cuentas?ver=todas", "/cuentas/3"})

    def test_verificar_no_avisa_de_ventas_ajenas_en_las_pantallas_de_la_base(self):
        ajenas = [{"ruta": "/pedidos", "motivo": "tabla", "filas": 1, "importe": "35.00"},
                  {"ruta": "/pedidos/2", "motivo": "detalle", "parecido": 1.0},
                  {"ruta": "/cuentas", "motivo": "vendedor", "vendedores": ["dueno"]},
                  {"ruta": "/mis_trabajos", "motivo": "filas"}]
        visto = {"errores": [], "plantillas": [], "rotos": [], "raros": [], "enviados": [], "paginas": 3, "formularios": 2,
                 "usuario": "admin", "sin_entrar": False, "entrar_js": False, "navegador": None, "lineas": None,
                 "sin_formulario": [], "registro": False, "entrar_get": False, "sin_permiso": [], "login_vacio": None,
                 "empleado": {"usuario": "empleado_aura", "entro": True, "producto": True, "costo": [], "abre": [],
                              "error": [], "ajenas": ajenas}}
        inf = Informe()
        with mock.patch.object(verificacion, "recorrer", return_value=visto):
            verificacion.probar_web(self.raiz, self.raiz / "app.py", sys.executable, inf)
        de_otros = [a for a in inf.avisos if "un empleado" in a]
        self.assertEqual(len(de_otros), 1, inf.avisos)
        self.assertIn("/mis_trabajos", de_otros[0])
        for ruta in ("/pedidos", "/cuentas"):
            self.assertNotIn(ruta, de_otros[0])

    def test_cancelar_sin_anular_la_cuenta(self):  # m4329
        orden = ('from nucleo import cuentas\nESTADOS = ("pendiente", "cancelado")\n\n\n'
                 'def abrir(orden_id):\n    return cuentas.abrir(1, 1, "Ana", "orden", orden_id)\n')
        errores = self.propio(taller=orden)
        self.assertEqual(len(errores), 1)
        self.assertIn("taller.py:2", errores[0])
        self.assertIn("cuentas.anular", errores[0])
        self.assertEqual(self.propio(taller=orden + "\n\ndef cancelar(c):\n    cuentas.anular(c, 1)\n"), [])
        self.assertEqual(self.propio(taller=orden.replace("cancelado", "listo")), [])

    def test_repuesto_escrito_a_mano_en_la_cuenta(self):  # m4329 (la corrida sin Stratum)
        servicio = ('from nucleo import cuentas\n\n\ndef agregar(cuenta_id, texto, precio):\n'
                    '    tipo = opcion(request.form.get("tipo"), ["mano_obra", "repuesto"])\n'
                    '    cuentas.cargar(cuenta_id, 1, texto, precio)\n')
        errores = self.propio(taller=servicio)
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("taller.py:5 — El repuesto no baja del inventario", errores[0])
        con = servicio + '    if tipo == "repuesto":\n        cuentas.cargar_producto(cuenta_id, 1, 3, 1)\n'
        self.assertEqual(self.propio(taller=con), [])
        self.assertEqual(self.propio(taller=servicio.replace('"repuesto"', '"otro"')), [])

    def test_repuesto_que_no_baja(self):
        errores = self.propio(ordenes=LINEA)
        self.assertEqual(len(errores), 1)
        self.assertIn("«orden_lineas»", errores[0])

    def test_repuesto_que_baja_aqui_o_al_entregar(self):
        self.assertEqual(self.propio(ordenes=LINEA + MUEVE), [])
        al_entregar = LINEA + '''

def entregar(orden_id):
    for linea in consultar("SELECT * FROM orden_lineas WHERE orden_id = ?", (orden_id,)):
        inventario.mover(1, linea["producto_id"], -linea["cantidad"], "consumo", 1)
'''
        self.assertEqual(self.propio(ordenes=al_entregar), [])

    def test_un_presupuesto_no_gasta(self):
        self.assertEqual(self.propio(ordenes=LINEA.replace("orden_lineas", "presupuesto_lineas")), [])

    def test_sin_la_base_no_se_mira(self):
        (self.raiz / "nucleo" / "caja.py").unlink()
        self.assertEqual(self.propio(facturacion=COBRO, ordenes=LINEA), [])

    def test_verificar_lo_cuenta(self):
        (self.raiz / "propio" / "ordenes.py").write_text(LINEA, encoding="utf-8")
        inf = informe_proyecto(self.raiz, sys.executable, ejecutar=False)
        self.assertTrue([e for e in inf.errores if "Las existencias no bajan" in e], inf.errores)


if __name__ == "__main__":
    unittest.main()
