# Mapa de la base

Este proyecto YA trae un sistema de negocio funcionando y probado (Flask + SQLite). No lo reescribas: léelo,
ajústalo y añade solo lo que el pedido necesita y aquí no está.

## Ya está hecho
Entrar y salir, roles (admin=dueño, gerente, cajero, operario=producción), sucursales, usuarios, productos e
insumos con receta, existencias y avisos de mínimo, compras, producción (gasta insumos), merma, ajuste de
conteo, venta en mostrador, anular venta, pedidos (local o a domicilio, con anticipo), cuentas de clientes
(facturar un trabajo o servicio: mano de obra, repuestos, anticipo, abonos, anular), caja diaria con cierre,
informes de ganancia por producto y sucursal.
Es a propósito que quien trabaja en una sucursal vea todos sus pedidos: los atienden entre varios.

## Cobrar un trabajo o hacer una factura
NO crees tablas de facturas ni de pagos: la cuenta de cliente ya es la factura, con sus pantallas hechas.
En tu pantalla del trabajo (orden, cita, reparación) abre la cuenta y enlaza a ella; no hace falta más:

```python
from nucleo import cuentas
cuenta_id = cuentas.abrir(sucursal_actual(), current_user.id, cliente, origen="orden", origen_id=orden_id)
return redirect(url_for("cuentas.detalle", cuenta_id=cuenta_id))
```
- Llamar `abrir` otra vez con el mismo trabajo devuelve la misma cuenta: no se factura dos veces.
- En esa pantalla ya se agregan repuestos y mano de obra, y se cobra el anticipo y el saldo. En la de un trabajo el
  cajero no quita nada: ofrece «Quitar» en tu pantalla (`cuentas.quitar`), y anúlala ahí al cancelar el trabajo.
- Abre la cuenta al crear el trabajo. Sus repuestos y su mano de obra van ahí, no en una tabla tuya (se
  descontarían dos veces): en tu pantalla muéstralos con `cuentas.cargos_de(cuenta_id)`.
- Si lo haces desde tu código: `cargar(cuenta_id, current_user.id, concepto, precio, cantidad)`,
  `cargar_producto(cuenta_id, current_user.id, producto_id, cantidad)`, `quitar(cargo_id, current_user.id)`,
  `abonar(cuenta_id, current_user.id, monto, medio)` (el anticipo es un abono) y
  `anular(cuenta_id, current_user.id, devolver)` al cancelar el trabajo.
- Las existencias ya van incluidas: `cargar_producto` descuenta, `quitar` y `anular` devuelven. Nunca llames además a
  `inventario.mover` (se contaría dos veces).
- El importe de un cargo es `cantidad * precio`, también en tus informes: `SUM(cantidad * precio)`.
- Cancelar un trabajo anula SIEMPRE su cuenta, haya pagado o no (sin `if pagado > 0`: seguiría por cobrar), junto con
  el estado:
  ```python
  cuenta = cuentas.de_origen("orden", orden_id)
  with datos.transaccion():
      datos.ejecutar("UPDATE ordenes SET estado = 'cancelado' WHERE id = ?", (orden_id,))
      if cuenta:
          cuentas.anular(cuenta["id"], current_user.id, devolver)
  ```
  No pases `medio`: cada pago se devuelve por donde entró (solo si la persona lo elige en un formulario).
- En un trabajo entregado o cancelado no se agrega ni se quita nada: compruébalo en tus rutas y lanza
  `ErrorDeUsuario`.
- `anular`, y `quitar` algo ya pagado, solo lo pueden el encargado o el dueño (con otro usuario lanzan
  `ErrorDeUsuario`).
- No guardes anticipo, total ni «pagado» en tu tabla: léelos con `cuentas.de_origen("orden", orden_id)`
  (`total`, `pagado`, `saldo`; None si aún no hay cuenta).

## Alquilar o prestar (lo que sale y vuelve)

- No uses `cuentas.cargar_producto`: es una venta y gasta la existencia para siempre. Cobra con
  `cuentas.cargar(cuenta_id, current_user.id, concepto, precio, cantidad)`, que no toca el inventario.
- Disponible en unas fechas = `inventario.existencia(sucursal_id, producto_id)` menos lo comprometido en tus reservas que
  se cruzan con esas fechas y no están devueltas ni canceladas. Reservar no descuenta existencias.
- Entregar, devolver y cerrar son acciones con su ruta y su botón que cambian el estado del registro: cada estado que
  declares necesita algo en el programa que lo ponga (no solo la prueba).
- Lo que vuelve roto o no vuelve: `inventario.merma(sucursal_id, producto_id, cantidad, motivo, current_user.id)`.

## Adaptar al negocio
- Nombre, moneda, nombres de los roles y medios de pago: `negocio.py`.
- Color: `--marca` en `static/estilo.css`. Textos de las pantallas: `plantillas/`.
- README.md: ponle el nombre y las palabras de este negocio.

## Añadir algo nuevo
1. `propio/<tema>.py` con un Blueprint; regístralo en `registrar(app)` de `propio/__init__.py`.
2. Menú: `app.config["MENU"].append(("Texto", "tema.lista", ("admin", "gerente")))`.
3. Tabla: en `propio/esquema.sql` (CREATE TABLE IF NOT EXISTS).
4. Plantilla en `plantillas/` que empiece con `{% extends "base.html" %}` y use `{% block contenido %}`.
5. Prueba en `tests/test_<tema>.py`. No escribas tu propio inicio de sesión: hereda `Base`, que ya crea la app con
   una base de datos temporal y entra como dueño:
   ```python
   from tests.test_base import Base

   class Tema(Base):
       def test_alta(self):
           self.enviar(self.dueno, "/tema/nuevo", nombre="X")  # pone el csrf_token y sigue la redirección
           self.assertEqual(self.valor("SELECT COUNT(*) FROM temas"), 1)
   ```
   Otro usuario: `self.cajero()`, o créalo en `/usuarios/nuevo` y `self.entrar(usuario, clave)`. Si algo no se
   guarda, la consola dice «No se aceptó …» y por qué.

## Reglas que no se rompen
- Los roles son `admin`, `gerente`, `cajero` y `operario`. En `negocio.ROLES` se cambia el texto (p. ej.
  `"operario": "Mecánico"`), no la clave. Un rol nuevo de verdad va en `acceso.ROLES`, en el
  `CHECK (rol IN (...))` de `nucleo/esquema.sql` y en `negocio.ROLES`.
- Cada ruta lleva `@exige("gerente", "cajero")` (`from nucleo.acceso import exige`) (el dueño entra siempre; `exige()` = solo dueño).
- Cada formulario POST lleva `<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">`.
- Los campos se leen en la propia vista: `request.form.get("nombre")`, y se revisan con `nucleo.formulario`
  (texto, positivo, dinero, identificador, opcion, fecha, telefono, lineas). `texto` admite 120 caracteres salvo
  `maximo=`: pon el mismo número en el `maxlength` del campo.
- En las plantillas, lo que no es para todos va con `{% if puede('gerente') %}` (el dueño siempre puede): no compares
  `current_user.rol` con listas.
- Para rechazar algo con un aviso: `raise ErrorDeUsuario("...")`.
- La sucursal en uso: `sucursal_actual()` (`from vistas import sucursal_actual`); nunca la tomes de un
  campo del formulario.
- Dinero y existencias solo con las funciones de `nucleo/` (ventas, cuentas, caja, inventario, pedidos). Varias
  escrituras juntas: `with datos.transaccion():`.
- `caja.anotar` es solo para `"gasto"` o `"ingreso"` sueltos: lo que paga un cliente va por `cuentas.abonar`.

## Comprobar
`python -m unittest discover -s tests`
