"""Usa de verdad la web de un proyecto Python (Flask, FastAPI, http.server): la arranca sobre una copia, entra con los
usuarios que da el proyecto, abre sus páginas y envía cada formulario con datos válidos, como haría quien la usa.

Una misión de negocio entregó un sistema que daba error 500 al registrar una venta (db.get_or_404 con dos argumentos):
sus 12 tests pasaban, la revisión lo aprobó y verificar solo comprobaba que el servidor arrancaba. Aquí no juzga el
modelo: cuenta lo que responde el servidor (500, una traza, un formulario que va a una ruta que no existe)."""
import ast
import difflib
import html
import html.parser
import http.cookiejar
import json
import operator
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import date
from decimal import Decimal
from pathlib import Path

from . import mal_pintado, procesos, rechazos
from .barrido_hostil import avisos as avisos_del_barrido
from .barrido_hostil import probar as probar_valores_hostiles
from .bloques_tirados import bloques_tirados
from .campos_sin_dato import campos_sin_dato
from .cuentas_web import con_que_entrar, cuentas_de_la_base, nombres_de_la_base, parejas_con_etiqueta_fija
from .datos_malos import probar as probar_datos_malos
from .deshacer_web import RECORRIDO
from .deshacer_web import probar as probar_deshacer
from .proteccion import entorno_protegido
from .sin_enlace import sin_enlace
from .sin_pantalla import direcciones_propias

RECORRIDO[:] = [sys.modules[__name__]]  # deshacer_web no puede importar este módulo: se lo presta aquí
ARRANQUE = Path(__file__).resolve().parent / "sondas" / "web_arranque.py"
# Ni se siguen ni se envían: cerrarían la sesión o borrarían los datos con los que se prueba lo demás.
NO_TOCAR = re.compile(r"(?i)log-?out|salir|cerrar[-_ ]?sesi|sign[-_ ]?out|eliminar|borrar|delete|remove|quitar|vaciar|"
                      r"reset|restablecer|desactivar|anular|cancelar")
# Lo que abre el formulario de dar de alta algo.
ABRIR_FORM = re.compile(r"(?i)^\W*\+(?!\s*\d)|nuev[oa]|crear|agregar|añadir|registrar")  # «+10» ajusta el stock, no da de alta
# Una web con registro se puede usar sin los usuarios del proyecto: la primera cuenta se crea registrándose.
REGISTRO = re.compile(r"(?i)reg[ií]str(?:ar)?(?:se|te)\b|crear (?:una )?cuenta|sign[ -]?up|/regist(?:er|ro)\b")
ESTATICO = re.compile(r"(?i)\.(?:css|js|mjs|png|jpe?g|gif|svg|ico|webp|woff2?|ttf|map|pdf|xlsx?|csv|zip|txt)(?:\?|$)")
NUMERO = re.compile(r"(?i)precio|importe|cantidad|stock|monto|total|price|qty|amount|unidades|coste|costo|minimo|"
                    r"m[ií]nimo|edad|num|n[uú]mero|duraci|valor|saldo|pago|descuento|porcentaje|iva")
# value="{{ producto.nombre }}" sin producto pinta «None»: nadie lo enviaría así, lo cambiaría por un dato.
VACIO = re.compile(r"(?i)^\s*(?:none|null|undefined|nan)\s*$")
LIBRERIA = re.compile(r"[\\/](?:site-packages|Lib|lib[\\/]python[\d.]*)[\\/]|web_arranque\.py|File \"<")
# Números con sentido para el negocio: precio de venta mayor que el de compra, stock para poder vender después.
POR_NOMBRE = ((r"descuento|discount|iva|impuesto|tax|porcentaje|recargo", 0.0), (r"compra|coste|costo|cost", 10.0),
              (r"m[ií]nimo|min", 5.0), (r"stock|existencia|inventario", 20.0),
              (r"venta|pvp|sale|precio|price|importe|monto|amount|total|pago", 15.0))
CERO_VALE = re.compile(POR_NOMBRE[0][0])  # en un descuento, 0 es lo normal
# Campos de texto que piden número y no son una cantidad: un teléfono, un año, un documento
ES_TELEFONO = re.compile(r"(?i)(?<![a-z])tel(?![a-z])|tel[eé]f|m[oó]vil|celular|phone|whatsapp")
ES_ANIO = re.compile(r"(?i)(?<![a-z])(?:a[nñ]o|anio|year)(?![a-z])")
ES_DOCUMENTO = re.compile(r"(?i)(?<![a-z])(?:dni|c[eé]dula|documento|ci|nit|ruc|rfc|nif|cp|postal|zip|c[oó]digo|pin|tarjeta)(?![a-z])")
PIDE_NUMERO = re.compile(r"(?i)(?:escrib[ea]|introdu[cz]c?[ea]|ingres[ea]|pon|indi(?:ca|que)) (?:solo )?un n[uú]mero|"
                         r"(?:debe|tiene que) ser (?:un )?n[uú]mero|must be (?:a )?number")
MAX_PAGINAS, MAX_FORMULARIOS, MAX_SEGUNDOS, MAX_SEGUNDOS_REINTENTO, MAX_SEGUNDOS_LINEAS = 60, 25, 75, 15, 25
MAX_FORMULARIOS_PENDIENTES = 8  # m4330: de reserva para los que la primera vuelta aún no podía enviar
MAX_SEGUNDOS_ALTAS = 40  # el navegador para las altas por modal: neg3 dio sus dos 500 en 20 s
# Insistir con lo que no entró, con tiempo y tope aparte: m4332 no creó ni una orden de trabajo (al probar su alta aún no
# había vehículos) y nada de lo que cuelga de ella se miró.
MAX_SEGUNDOS_INSISTIR, MAX_FORMULARIOS_INSISTIR = 20, 25
MAX_ELECCIONES, MAX_FICHAS = 4, 5  # otras opciones para un alta rechazada; fichas nuevas a las que se les añade algo
CLAVE_ACTUAL = re.compile(r"(?i)actual|current|old|anterior|antigua")
YA_ESTABA = re.compile(r"(?i)\bya\b|\balready\b")  # «Ya existe un cliente con ese nombre»: el alta funciona, se repitió
# Volver a enviar lo ya enviado solo sirve si el rechazo dice que faltaba, sobraba o no casaba algo (al insistir puede que ya
# lo haya). Y nunca lo que sale de la app: repetirlo manda otro SMS o cobra otra vez.
PUEDE_CAMBIAR = re.compile(r"(?i)\b(?:primero|antes|first|no hay|no existen?|no se encontr\w+|no encontrad[oa]s?|not found|faltan?|"
                           r"missing|elige|elija|selecciona|seleccione|select|choose|ya|already|taken|duplicad[oa]|repetid[oa]|"
                           r"no pertenece|no corresponde|no es de|no quedan?|insuficientes?|no (?:est[aá] )?disponibles?|"
                           r"ocupad[oa]s?|agotad[oa]s?|sin (?:stock|existencias|cupo))\b")
SALE_DE_LA_APP = re.compile(r"(?i)(?<![a-z])(?:re)?(?:send|sms|whats ?app|e-?mail|mail|correo|env[ií]|notif|avis[ao]|cobr|pay|"
                            r"pag[ao]|charge|remind|recordatorio)")
# Con contraseña, o eligiendo un usuario, un rol o un estado, lo que se cambia es algo que ya existe: no se prueban otras opciones
SOBRE_LO_QUE_HAY = re.compile(r"(?i)usuario|user|estado|status|(?<![a-z])(?:rol(?:es?)?|activ[oae])(?![a-z])")
# Lo que deshace o apaga algo (en inglés también): ni se elige en una lista ni se manda a la ficha recién creada
DESHACE = re.compile(r"(?i)(?<![a-z])(?:quita|elimin|borr|delet|remov|void|cancel|close|cerra[rd]|deactivat|disable|desactiv|"
                     r"inactiv|bloque|block|refund|archiv|baja|anul|devol|vuelto)")
# Lo que a una ficha se le añade (un cargo, una línea). Lo demás ya enviado desde otra ficha no se repite en la nueva.
ANADE = re.compile(r"(?i)(?<![a-z])(?:agreg|a[nñ]ad|(?:add|nuev[oa]s?|new|carg[oa]r?s?|charges?|l[ií]neas?|lines?|items?|detalles?|"
                   r"conceptos?|productos?|products?|servicios?|services?|repuestos?|material(?:es)?|insumos?|consumos?|mano)(?![a-z]))")
# Una venta cuyas líneas arma JavaScript («+ Agregar Producto» añade un select y una cantidad): sin JavaScript, el recorrido
# solo enviaba el cliente y recibía «Agrega al menos un producto». La ruta de venta, la más importante del negocio, no se
# probaba, y una entrega salió con «'sqlite3.Connection' object has no attribute 'last_insert_rowid'» al vender.
AGREGAR_FILA = re.compile(r"(?i)(?:agregar|a[ñn]adir|add|nuev[oa]|\+)\W*(?:otro\s+|otra\s+|un[oa]?\s+)?"
                          r"(?:producto|art[ií]culo|[ií]tem|item|l[ií]nea|fila|servicio|concepto|row|line|product)")
# El administrador entró y la web no lo deja abrir su propia sección (una entrega pasaba mal el rol al construir el usuario:
# todos eran «True» y @permiso lo rechazaba todo con «No tienes permiso»). Un vendedor sin permiso es normal: solo se mira
# a quien se llama admin.
SIN_CODIGO = re.compile(r"(?is)<(script|style)\b.*?</\1>")
ES_ADMIN = re.compile(r"(?i)^(?:admin|administrador|root|owner|due[ñn]o)\b")
SIN_PERMISO = re.compile(r"(?i)[^<>\n]{0,40}(?:no tienes permisos?|sin permisos?|acceso denegado|no autorizad[oa]|not authori[sz]ed|"
                         r"permission denied|no tiene permisos|no puedes acceder|no est[aá]s autorizad[oa])[^<>\n]{0,60}")
SIN_STOCK = re.compile(r"(?i)\b(?:stock|existencias?|disp\w*)\s*:?\s*0\b|agotad|sin\s+stock")
# Un error de programación que la propia web enseña (la venta capturaba la excepción y la mostraba con un 200). Las
# restricciones de la base (UNIQUE, NOT NULL) no: pueden venir de datos repetidos.
ERROR_DE_PROGRAMA = re.compile(
    r"(?i)[^<>\n]{0,60}(?:object has no attribute|object is not (?:subscriptable|iterable|callable)|unsupported operand type|"
    r"can only concatenate|takes \d+ positional arguments? but|missing \d+ required (?:positional )?arguments?|"
    r"got an unexpected keyword argument|name '\w+' is not defined|no such (?:column|table)|has no column named|"
    r"list index out of range|not supported between instances|error binding parameter|incorrect number of bindings|"
    r"is not json serializable|nonetype|referenced before assignment|(?:not enough|too many) values to unpack|"
    r"string indices must be integers|unhashable type|argument of type '\w+' is not iterable)[^<>\n]{0,60}")
# Un dato que la ruta no pone y la base exige (m4314: el dueño, sin local, no podía vender). UNIQUE y CHECK no: pueden ser un rechazo con razón.
ERROR_DE_LA_BASE = re.compile(r"(?i)(?:NOT NULL|FOREIGN KEY) constraint failed(?::\s*[\w.]+)?|column '\w+' cannot be null|"
                              r"violates (?:not-null|foreign key) constraint")


# Un negocio con empleados («cada empleado solo debe ver lo que le corresponde»): tres entregas seguidas dejaban al empleado abrir
# /reportes con las ganancias, y otras le enseñaban el precio de compra en la lista de productos o en la API. Tras recorrer la web
# como administrador, se crea un empleado desde su propia pantalla de usuarios y se mira qué ve. Solo se actúa si se puede completar
# (pantalla de usuarios con rol, el empleado entra); si no, ni una palabra.
MAX_SEGUNDOS_EMPLEADO, MAX_SEGUNDOS_EXPLORAR = 20, 10
MAX_SEGUNDOS_HOSTILES = 50
EMPLEADO_USUARIO, EMPLEADO_CLAVE = "empleado_aura", "Empleado1234!"
COSTO_PRUEBA, VENTA_PRUEBA = "7.77", "21.31"  # números que ningún precio normal de la web repite
CAMPO_COSTO = re.compile(r"(?i)compra|coste|costo|cost")
CAMPO_VENTA = re.compile(r"(?i)venta|pvp|sale|precio|price")
CAMPO_ROL = re.compile(r"(?i)rol|role|perfil|permiso|nivel|cargo|tipo")
ROL_EMPLEADO = re.compile(r"(?i)emplead|vendedor|cajer|operador|staff|seller|clerk|worker|\buser\b|usuario")
ROL_JEFE = re.compile(r"(?i)admin|gerente|manager|due[ñn]o|owner|root|super")
ROL_ELIGE = re.compile(r"(?i)selecc|elij|elige|choose|select|^\W*$|--")  # «-- Seleccione un rol --» no es un rol
GESTION = re.compile(r"(?i)report|ganancia|utilidad|finanz|informe|margen|costos?\b|usuarios?\b|users?\b|empleados?\b|admin")
MARCA_COSTO = re.compile(r"(?<![\d.,])7[.,]77(?!\d)")
GANANCIAS = re.compile(r"(?i)\bganancias?\b|\butilidad(?:es)?\b|\bmargen(?:es)?\b|\bbeneficios?\b|precio de compra|costo total")
SIN_MENU = re.compile(r"(?is)<(nav|header|aside|footer)\b.*?</\1>")
# Un menú que pinta JavaScript (`{ href: '/productos', label: 'Productos' }` en static/js/nav.js): en el HTML no hay ni un <a>, y el recorrido sin
# navegador solo seguía enlaces. m4153c_neg1 visitó 4 de sus 17 rutas: nunca abrió /productos ni /usuarios, no dio de alta el producto de la
# prueba y /ventas/nueva con un producto (500) no se probó. Solo literales de ruta absoluta completa: «'/productos/editar/' + id» no es una página.
JS_HREF = re.compile(r"""(?<![\w-])["']?href["']?\s*[:=]\s*(["'])(/[^"'`\s{}$<>?#]*)\1""")
SCRIPT_SRC = re.compile(r"""(?is)<script\b[^>]*?\bsrc\s*=\s*["']([^"']+)["']""")
SCRIPT_CUERPO = re.compile(r"(?is)<script\b([^>]*)>(.*?)</script\s*>")
MAX_ENLACES_JS = 25
API_HABITUAL = ("/api/productos", "/api/products", "/api/ventas", "/api/sales", "/api/reportes", "/api/usuarios", "/api/inventario")
PARECIDO = 0.85
# Ventas y facturas: la comprobación del empleado no vende nada, así que cualquier fila o detalle que vea es de otro usuario (m4141: el
# empleado veía /factura/1 del administrador). Y un 500 solo del empleado es un fallo de programa (venta['vendedor_id'] sin esa columna).
VENTAS_RUTA = re.compile(r"(?i)(?:^|/)(?:ventas?|facturas?|invoices?|sales?|pedidos?|orders?|ordenes|recibos?|tickets?)(?:/|$|\?)")
CON_ID = re.compile(r"/\d+(?:/|$|\?)")
# Lo que el dueño abre primero: el informe de ganancias y las facturas. m4141: el informe por defecto salía en 0.00 con una venta de hoy
# (el mes o «hasta hoy» dejaban fuera las ventas con hora) y una web no guardaba las facturas (sin commit): las páginas daban 200.
INFORME_RUTA = re.compile(r"(?i)report|ganancia|utilidad|informe|finanz|estad[ií]stic|resumen")
FACTURA_RUTA = re.compile(r"(?i)(?:^|/)(?:facturas?|invoices?)(?:/|$|\?)")
IMPORTE = re.compile(r"(?<![\w.,/-])(?:RD\$|US\$|[$€])?\s?(\d{1,3}(?:[.,]\d{3})+[.,]\d{2}|\d+[.,]\d{2})(?!\d)")
FORMULARIO_RUTA = re.compile(r"(?i)/(?:nuev[ao]s?|new|crear|create|agregar|add|alta|editar|edit)(?:/|$|\?)")
GENERAR_FACTURA = re.compile(r"(?i)generar|emitir|crear\s+factura|nueva\s+factura|new\s+invoice|facturar|generate")
NUM_FACTURA = re.compile(r"(?i)\b(?:fac|fact|inv|f)[-_ ]?\d{2,}\b")
# Una tabla de ventas con columna de vendedor (el panel de inicio «Últimas ventas» de la ferretería: vendedor admin para el empleado, mientras
# /ventas e /historial ya filtraban). La cabecera fuerte basta con una de importe; la débil (usuario, empleado) pide además una de venta.
CAB_VENDEDOR = re.compile(r"(?i)\b(?:vendedor\w*|vendi[óo]|vendido\s+por|atendi[óo]|atendido\s+por|cajer[oa]s?|seller|sold\s+by|cashier|salesperson)\b")
CAB_VENDEDOR_DEBIL = re.compile(r"(?i)\b(?:usuario|empleado|user|employee|registrado\s+por|creado\s+por|responsable)\b")
CAB_IMPORTE = re.compile(r"(?i)\b(?:total|importe|monto|subtotal|amount)\b")
CAB_VENTA = re.compile(r"(?i)\b(?:cliente|customer|fecha|date|folio|factura|invoice|venta|sale)\b")
CAB_CLIENTE = re.compile(r"(?i)\b(?:cliente|customer)\b")
CAB_FOLIO = re.compile(r"(?i)\b(?:folio|factura|invoice|venta|sale|ticket|recibo)\b")
CAB_MOMENTO = re.compile(r"(?i)\b(?:fecha|date|hora|time)\b")
CAB_PRODUCTO = re.compile(r"(?i)\b(?:producto|art[ií]culo|item|cant\w*|qty|quantity)\b")
PROPIO = re.compile(r"(?i)\bempleado[ _]?aura\b")  # el empleado de la prueba (EMPLEADO_USUARIO, «Empleado Aura»)
SIN_VENDEDOR = re.compile(r"(?i)^\W*(?:n/?a|ning[uú]n[oa]?|none|null|sin\s+\w+)?\W*$|^\W*(?:sub)?total(?:es)?\b")


class _Pagina(html.parser.HTMLParser):
    """Enlaces (y su texto) y formularios (con sus campos y las opciones de cada select) de una página."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.enlaces, self.formularios, self.textos = [], [], {}
        self.anclas, self.texto = [], ""  # los <a> con sus atributos y el html leído (agente/rechazos.py)
        self.botones_sueltos: list[str] = []  # textos de los <button> que están fuera de todo formulario (un modal, fetch)
        self._form = self._select = self._opcion = self._enlace = self._boton = self._suelto = None

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "button" and self._form is None:
            self.botones_sueltos.append("")
            self._suelto = len(self.botones_sueltos) - 1
        if tag == "a" and a.get("href"):
            self.enlaces.append(a["href"])
            self.anclas.append(a)
            self._enlace = [a["href"], a.get("title", "")]
        elif tag == "form":
            self._form = {"accion": a.get("action", ""), "metodo": (a.get("method") or "get").lower(), "campos": [], "atributos": a}
            self.formularios.append(self._form)
        elif self._form is None:
            return
        elif tag in ("input", "textarea", "button"):
            tipo = a.get("type", "text" if tag == "input" else "submit" if tag == "button" else tag).lower()
            self._form["campos"].append({**a, "tipo": tipo, "elemento": tag})
            if tag == "button":
                self._boton = self._form["campos"][-1]
        elif tag == "select":
            self._select = {**a, "tipo": "select", "opciones": []}
            self._form["campos"].append(self._select)
        elif tag == "option" and self._select is not None:
            self._opcion = {"valor": a.get("value"), "texto": "", "desactivada": "disabled" in a, "seleccionada": "selected" in a}
            self._select["opciones"].append(self._opcion)

    def handle_data(self, data):
        if self._opcion is not None:
            self._opcion["texto"] += data
        if self._enlace is not None:
            self._enlace[1] += data
        if self._boton is not None:
            self._boton["texto"] = self._boton.get("texto", "") + data
        if self._suelto is not None:
            self.botones_sueltos[self._suelto] = " ".join(f"{self.botones_sueltos[self._suelto]} {data}".split())

    def handle_endtag(self, tag):
        if tag == "button":
            self._boton = self._suelto = None
        if tag == "a" and self._enlace is not None:
            self.textos.setdefault(self._enlace[0], " ".join(self._enlace[1].split())[:60])
            self._enlace = None
        elif tag == "form":
            self._form = None
        elif tag == "select":
            self._select = None
        elif tag == "option":
            self._opcion = None


class _Tablas(html.parser.HTMLParser):
    """Las tablas de una página como texto: [{"cabeceras": [...], "filas": [[celda, ...], ...]}]. La cabecera es la primera fila de <th>; las
    tablas anidadas se ignoran (cuenta la de fuera)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tablas: list[dict] = []
        self._tabla = self._fila = self._celda = None
        self._nivel = 0

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._nivel += 1
            if self._nivel == 1:
                self._tabla = {"cabeceras": [], "filas": []}
                self.tablas.append(self._tabla)
        elif self._tabla is None or self._nivel != 1:
            return
        elif tag == "tr":
            self._fila = []
        elif tag in ("th", "td") and self._fila is not None:
            self._celda = [tag, ""]

    def handle_data(self, data):
        if self._celda is not None:
            self._celda[1] += data

    def handle_endtag(self, tag):
        if tag == "table":
            self._nivel = max(0, self._nivel - 1)
            if self._nivel == 0:
                self._tabla = self._fila = self._celda = None
        elif self._tabla is None or self._nivel != 1:
            return
        elif tag in ("th", "td") and self._celda is not None and self._fila is not None:
            self._fila.append((self._celda[0], " ".join(self._celda[1].split())))
            self._celda = None
        elif tag == "tr" and self._fila is not None:
            if self._fila and all(k == "th" for k, _ in self._fila):
                if not self._tabla["cabeceras"]:
                    self._tabla["cabeceras"] = [t for _, t in self._fila]
            elif self._fila:
                self._tabla["filas"].append([t for _, t in self._fila])
            self._fila = None


def _vendedores_ajenos(texto: str) -> list[str]:
    """Los vendedores que enseña una tabla de ventas de esta página, sin contar a ningún empleado de la prueba (que no ha vendido nada): si el
    empleado las abre, son ventas de otro. Vacío si no hay tabla con columna de vendedor y de importe."""
    tablas = _Tablas()
    try:
        tablas.feed(texto)
        tablas.close()
    except Exception:  # un HTML roto no debe estropear nada
        return []
    otros: list[str] = []
    for t in tablas.tablas:
        cab = t["cabeceras"]
        if not any(CAB_IMPORTE.search(c) for c in cab):
            continue
        fuerte = next((i for i, c in enumerate(cab) if CAB_VENDEDOR.search(c)), None)
        debil = next((i for i, c in enumerate(cab) if CAB_VENDEDOR_DEBIL.search(c)), None) if any(CAB_VENTA.search(c) for c in cab) else None
        columna = fuerte if fuerte is not None else debil
        if columna is None:
            continue
        for fila in t["filas"]:
            valor = fila[columna] if len(fila) == len(cab) else ""
            if re.search(r"[^\W\d_]", valor) and not SIN_VENDEDOR.search(valor) and not PROPIO.search(valor) and valor not in otros:
                otros.append(valor)
    return otros


def _ventas_en_tabla(texto: str) -> tuple[int, str] | None:
    """Una tabla de ventas con filas y SIN columna de vendedor (esa la mira _vendedores_ajenos): (filas con importe, un importe de ejemplo).
    Es de ventas si tiene importe y un folio/factura/venta, o un cliente junto a una fecha, hora o producto; las listas de productos o de
    clientes con un «Total comprado» no lo son. Como el empleado de la prueba no ha vendido nada, una lista filtrada por vendedor sale vacía."""
    tablas = _Tablas()
    try:
        tablas.feed(texto)
        tablas.close()
    except Exception:
        return None
    for t in tablas.tablas:
        cab = t["cabeceras"]
        i = next((n for n, c in enumerate(cab) if CAB_IMPORTE.search(c)), None)
        if i is None or any(CAB_VENDEDOR.search(c) for c in cab):
            continue
        junta = " | ".join(cab)
        if not (CAB_FOLIO.search(junta) or (CAB_CLIENTE.search(junta) and (CAB_MOMENTO.search(junta) or CAB_PRODUCTO.search(junta)))):
            continue
        if CAB_VENDEDOR_DEBIL.search(junta) and CAB_VENTA.search(junta):
            continue  # con «usuario» o «empleado» como vendedor flojo: _vendedores_ajenos la juzga
        importes = []
        for fila in t["filas"]:
            if len(fila) != len(cab) or PROPIO.search(" ".join(fila)) or SIN_VENDEDOR.search(fila[0]) and fila[0].strip():
                continue  # fila de otra forma, del propio empleado o de totales
            if any(float(n.replace(",", ".")) for n in re.findall(r"\d+(?:[.,]\d+)?", fila[i])):
                importes.append(fila[i])
        if importes:
            return len(importes), importes[0]
    return None


def valor_de_campo(campo: dict, hoy: str) -> str | None:
    """Lo que escribiría alguien que usa bien la web; None si el campo no se envía."""
    tipo, nombre = campo["tipo"], (campo.get("name") or "").lower()
    if tipo in ("submit", "button", "image", "reset", "file"):
        return None
    if tipo == "select":
        opciones = [o for o in campo["opciones"] if not o["desactivada"]]
        # «-- Seleccione un cliente --» con value="0" no es un cliente: quien usa la web elige otra, si la hay
        opciones = [o for o in opciones if not rechazos.OPCION_PIDE.search(o["texto"])] or opciones
        valores = [_valor_opcion(o) for o in opciones]
        elegida = [v for o, v in zip(opciones, valores) if o.get("seleccionada") and v.strip()]
        # como el navegador: la que el formulario trae marcada (editar un usuario no le cambia el rol)
        return elegida[0] if elegida else next((v for v in valores if v.strip()), valores[0] if valores else "")
    if tipo in ("hidden", "checkbox", "radio"):
        return campo.get("value") or ("on" if tipo != "hidden" else "")
    # inputmode: el teclado numérico que pide la web ya dice que espera un número («Año», «Kilometraje»; m4333)
    teclado = tipo == "text" and (campo.get("inputmode") or "").lower() in ("numeric", "decimal")
    numerico = tipo in ("number", "range") or (tipo == "text" and NUMERO.search(nombre)) or teclado
    cero = numerico and re.fullmatch(r"\s*0+(?:[.,]0+)?\s*", campo.get("value", "")) and not CERO_VALE.search(nombre)
    if campo.get("value") and not VACIO.match(campo["value"]) and not cero:
        return campo["value"]  # formularios de editar: lo que ya tiene
    if teclado and not NUMERO.search(nombre):
        return _numero_suelto(nombre, hoy)
    if numerico:  # stock inicial value="0": quien da de alta un producto pone el que tiene
        valor = next((v for patron, v in POR_NOMBRE if re.search(patron, nombre)), 1.0)
        try:
            valor = max(valor, float(campo.get("min") or 0))
            valor = min(valor, float(campo["max"])) if campo.get("max") else valor
        except ValueError:
            pass
        return str(valor).removesuffix(".0")
    rellenos = {"date": campo.get("min") or hoy, "time": campo.get("min") or "10:00", "datetime-local": f"{hoy}T10:00",
                "month": hoy[:7], "week": f"{hoy[:4]}-W10", "email": "prueba@example.com", "tel": "600000000",
                "url": "http://example.com", "color": "#336699", "password": "Prueba1234!"}
    if tipo in rellenos:
        return rellenos[tipo]
    for patron, valor in ((r"fecha|date|dia\b|d[ií]a\b", hoy), (r"hora|time", "10:00"), (r"mail|correo", "prueba@example.com"),
                          (r"tel[eé]fono|phone|m[oó]vil|celular", "600000000")):
        if re.search(patron, nombre):
            return valor
    return "Prueba"


def _numero_suelto(nombre: str, hoy: str) -> str:
    """El número para un campo que no es una cantidad ni un precio."""
    if ES_TELEFONO.search(nombre):
        return "600000000"
    if ES_ANIO.search(nombre):
        return hoy[:4]
    return "12345678" if ES_DOCUMENTO.search(nombre) else "1"


def _con_numero(form: dict, datos: list, motivo: str, hoy: str) -> list | None:
    """Los mismos datos con un número en el campo de texto del que se quejó la web («Kilos: escribe un número»)."""
    def plano(texto: str) -> str:
        return unicodedata.normalize("NFKD", texto.lower()).encode("ascii", "ignore").decode().replace("_", " ")

    textos = {c.get("name") for c in form["campos"] if c["tipo"] == "text"}
    candidatos = [k for k, v in datos if k in textos and v == "Prueba"]
    if not candidatos:
        return None
    elegido = next((k for k in candidatos if plano(k) in plano(motivo)), candidatos[0])
    return [(k, _numero_suelto(k.lower(), hoy) if k == elegido else v) for k, v in datos]


def _valor_opcion(opcion: dict) -> str:
    return opcion["texto"].strip() if opcion["valor"] is None else opcion["valor"]


# Lo que pide el JavaScript de la página (m4330: los vehículos del cliente elegido): fetch, $.get, $.getJSON o axios.get con la
# dirección escrita, sola o sumada a variables.
_TROZO_JS = r"""(?:"[^"\n]*"|'[^'\n]*'|`[^`]*`|[\w$.]+(?:\([^()\n]*\))?(?:\.[\w$]+)*)"""
_SUMA_JS = rf"{_TROZO_JS}(?:\s*\+\s*{_TROZO_JS})*"
PIDE_JS = re.compile(rf"(?:\bfetch|\$\.(?:get|getJSON)|\baxios\.get)\s*\(\s*({_SUMA_JS})")


def _direccion(expresion: str, codigo: str, valor: str) -> str | None:
    """La dirección que pediría esa expresión de JavaScript con «valor» en el lugar de cada variable; None si no se sabe."""
    if re.fullmatch(r"[\w$]+", expresion):  # fetch(url), con «const url = ...» antes: la última escrita
        definida = re.findall(rf"(?:const|let|var)\s+{re.escape(expresion)}\s*=\s*({_SUMA_JS})", codigo)
        expresion = definida[-1] if definida else expresion
    trozos = re.findall(_TROZO_JS, expresion)
    if not trozos or trozos[0][0] not in "\"'`":
        return None
    valor = urllib.parse.quote(valor, safe="")
    return "".join(re.sub(r"\$\{[^}]*\}", lambda _: valor, t[1:-1]) if t[0] == "`" else t[1:-1] if t[0] in "\"'" else valor
                   for t in trozos)


def _valores_json(texto: str, nombre: str) -> list[str]:
    """Lo que ofrecería un <select> llenado con esa respuesta: el id (o value) de cada elemento de la lista JSON."""
    try:
        datos = json.loads(texto)
    except ValueError:
        return []
    if isinstance(datos, dict):
        datos = next((v for v in datos.values() if isinstance(v, list)), [])
    valores = []
    for e in datos if isinstance(datos, list) else []:
        if isinstance(e, dict):
            e = e.get("id", e.get("value", e.get("valor", e.get(nombre))))
        if isinstance(e, (int, str)) and not isinstance(e, bool) and str(e).strip():
            valores.append(str(e))
    return valores


def _menciona(codigo: str, campo: dict) -> bool:
    return any(re.search(rf"(?<![\w-]){re.escape(s)}(?![\w-])", codigo) for s in (campo.get("name"), campo.get("id")) if s)


# «const lista = document.getElementById('vehiculo_id')»: después el JavaScript la llama «lista»
DECLARA_ELEMENTO = re.compile(r"""(?:\b(?:const|let|var)\s|,)\s*([\w$]+)\s*=\s*(?:document\.(?:getElementById|querySelector)|\$)\s*\(\s*"""
                              r"""("[^"\n]*"|'[^'\n]*'|`[^`\n]*`)""")


def _lo_que_sigue(codigo: str, inicio: int) -> str:
    """Lo que hace con su respuesta la petición que empieza en «inicio»: la llamada y sus .then(...); con await, el resto de su bloque."""
    espera, nivel, i = re.search(r"\bawait\s*$", codigo[:inicio]), 0, inicio
    while i < len(codigo):
        if codigo[i] in "([{":
            nivel += 1
        elif codigo[i] in ")]}":
            nivel -= 1
            if nivel < 0:
                break
            if nivel == 0 and codigo[i] == ")" and not espera and not re.match(r"\s*\.\s*[\w$]+\s*\(", codigo[i + 1:]):
                return codigo[inicio:i + 1]
        i += 1
    return codigo[inicio:i]


def _se_llama_como(direccion: str, lista: dict) -> bool:
    """El último tramo fijo de la dirección lleva el nombre de la lista: «/api/clientes/0/vehiculos» y «vehiculo_id»."""
    raiz = re.sub(r"(?i)^id_|_?id$", "", lista["name"]).lower()
    tramos = [t for t in direccion.split("?")[0].split("/") if t and t != "0"]
    return len(raiz) >= 3 and bool(tramos) and raiz in tramos[-1].lower()


def _peticiones_de(lista: dict, otras: list[dict], trozos: list[str]) -> list[tuple[str, int, str]]:
    """Las peticiones de ese JavaScript que llenan «lista»: (código, dónde empieza, dirección escrita). Con dos listas en la
    página, la de vehículos recibía los servicios, la primera en responder: con varias y sin saber cuál es la suya, ninguna."""
    todas = []  # (petición, su código nombra la lista, nombra otra, la dirección lleva su nombre)
    for codigo in trozos:
        for m in PIDE_JS.finditer(codigo):
            sigue = _lo_que_sigue(codigo, m.start())
            if re.search(r"""(?i)\bmethod\s*:\s*["'](?:post|put|patch|delete)""", sigue):
                continue  # guarda algo: no trae opciones
            variables = dict(DECLARA_ELEMENTO.findall(codigo[:m.start() + len(sigue)]))

            def nombra(campo: dict, sigue: str = sigue, variables: dict = variables) -> bool:
                return _menciona(sigue, campo) or any(re.search(rf"(?<![\w$.]){re.escape(v)}(?![\w$])", sigue)
                                                      for v, elemento in variables.items() if _menciona(elemento, campo))

            direccion = _direccion(m[1], codigo[:m.start()], "0")
            todas.append(((codigo, m.start(), m[1]), nombra(lista), any(map(nombra, otras)),
                          _se_llama_como(direccion or "", lista)))
    if len(todas) < 2:
        return [p for p, *_ in todas]
    nombran = [t for t in todas if t[1]]
    elegidas = ([t for t in nombran if t[3]] or [t for t in nombran if not t[2]] or (nombran if len(nombran) == 1 else [])
                if nombran else [t for t in todas if t[3]])
    return [p for p, *_ in elegidas]


def _rellenar(form: dict, hoy: str, usuario: str | None = None, clave: str | None = None) -> list[tuple[str, str]] | None:
    """Los datos que enviaría el navegador; None si no dejaría enviarlo (un campo obligatorio sin nada que poner, como un
    select de productos cuando aún no hay ninguno)."""
    datos, radios, boton = [], set(), None
    for c in form["campos"]:
        nombre = c.get("name")
        if not nombre or "disabled" in c:
            continue
        if c["tipo"] in ("submit", "image") and boton is None and c.get("value") is not None and not NO_TOCAR.search(
                f"{nombre} {c.get('value', '')}"):
            boton = (nombre, c.get("value", ""))
        if c["tipo"] == "radio":
            if nombre in radios:
                continue
            radios.add(nombre)
        valor = clave if (clave is not None and c["tipo"] == "password") else valor_de_campo(c, hoy)
        if usuario is not None and c["tipo"] in ("text", "email") and not any(d[1] == usuario for d in datos):
            valor = usuario
        if valor == "" and "required" in c and c["tipo"] != "hidden":
            return None
        if valor is not None:
            datos.append((nombre, valor))
    return datos + ([boton] if boton else [])


# m4323: activar/desactivar a un usuario con la cuenta con la que se está dentro la deja fuera de la web: el recorrido no lo envía
CERRAR_MI_CUENTA = re.compile(r"(?i)(?:usuario|user|cuenta|account|empleado|staff)\w*/[^?]*(?:toggle|desactiv|deactiv|bloque|suspend|baja)")
LOGIN_RUTA = re.compile(r"(?i)login|signin|sign-in|entrar|acceso|ingres|auth|iniciar")
# Un botón o enlace cuyo texto es el valor de una variable de Python (`{{ form.submit.data }}` pinta False): quien lo ve no sabe qué hace (m4153_neg4).
ETIQUETA_PYTHON = re.compile(r"^\W*(?:False|True|None)\W*$")


def _pagina_vacia(texto: str, pagina: "_Pagina") -> bool:
    """Una página que no enseña nada que usar: ni formularios, campos, botones, enlaces ni JavaScript que los pinte, y casi sin texto.
    Una página de entrar así (login.html no rellenaba el bloque de la plantilla) deja a todos fuera."""
    if pagina.formularios or pagina.botones_sueltos or pagina.enlaces:
        return False
    if re.search(r"(?i)<(?:input|button|select|textarea|script|iframe|canvas|form)\b", texto):
        return False
    visible = re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<head\b.*?</head>|<!--.*?-->|<(?:script|style)\b.*?</(?:script|style)>", "", texto))
    return len(" ".join(visible.split())) < 40


def _es_entrar(form: dict) -> bool:
    visibles = [c for c in form["campos"] if c["tipo"] not in ("hidden", "submit", "button", "image", "checkbox")]
    return any(c["tipo"] == "password" for c in visibles) and len(visibles) <= 3


def _forma(ruta: str) -> str:
    """/productos/7/editar?pagina=2 -> /productos/{n}/editar?pagina: las páginas de cada producto son la misma."""
    camino, _, consulta = ruta.partition("?")
    camino = re.sub(r"/\d+(?=/|$)", "/{n}", camino)
    return camino + ("?" + "&".join(sorted(k for k, _ in urllib.parse.parse_qsl(consulta))) if consulta else "")


Pagina, es_entrar, forma_de_ruta = _Pagina, _es_entrar, _forma  # los usa guardar_igual


def puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _traza(texto: str) -> str:
    """La última traza de Python del servidor: las líneas del proyecto (no las de las librerías) y el error."""
    i = texto.rfind("Traceback (most recent call last)")
    if i < 0:
        return ""
    lineas, marcos, final = texto[i:].splitlines()[1:], [], ""
    for j, linea in enumerate(lineas):
        if linea.startswith('  File "'):
            if not LIBRERIA.search(linea):
                siguiente = lineas[j + 1] if j + 1 < len(lineas) else ""
                marcos.append(linea.strip() + (f"\n      {siguiente.strip()}" if siguiente.startswith("    ") else ""))
        elif linea and not linea.startswith(" "):
            final = linea
            break
    return "\n".join([*marcos[-4:], final]).strip()


def _clave_de(form: dict, accion: str | None) -> tuple:
    return accion and _forma(accion), form["metodo"], tuple(sorted(c.get("name", "") for c in form["campos"]))


def _botones(form: dict) -> str:
    return " ".join(c.get("value", "") + " " + c.get("name", "") + " " + c.get("texto", "") for c in form["campos"]
                    if c["tipo"] in ("submit", "button", "image"))


class _Redirecciones(urllib.request.HTTPRedirectHandler):
    """Cuenta las redirecciones: un envío que contesta sin redirigir puede estar enseñando su propia pantalla de confirmación."""
    veces = 0

    def redirect_request(self, *args):
        nueva = super().redirect_request(*args)
        self.veces += nueva is not None
        return nueva


class _Recorrido:
    def __init__(self, base: str, log: Path, accesos: list[tuple[str, str]]):
        self.base, self.log, self.accesos, self.hoy = base, log, accesos, date.today().isoformat()
        self.redirecciones, self.redirigido = _Redirecciones(), False
        self.abridor = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                   urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), self.redirecciones)
        self.errores, self.rotos, self.raros, self.enviados = [], [], [], []
        self.hechos: list[tuple] = []  # (página, clave, datos, respuesta) de los formularios POST que funcionaron
        self.paginas = self.formularios = 0
        self.usuario: str | None = None
        self.clave: str | None = None
        self.filas_js: dict[str, str] = {}  # página -> acción de su formulario, que añade líneas con un botón (JavaScript)
        self.sin_permiso: list[dict] = []  # el administrador que entró y no puede abrir una de sus páginas
        self.altas_js = False  # un botón «Nuevo» suelto, fuera de todo formulario: el alta es un modal que guarda con fetch
        self.posts = 0  # formularios POST enviados (los de buscar y filtrar son GET)
        self.login_vacio: str | None = None  # la página de entrar a la que manda la web sale sin nada que rellenar
        self.etiquetas: list[dict] = []  # botones y enlaces cuyo texto es False, True o None
        self.intento_entrar = self.entrar_js = self.entrar_fallo = self.registro = self.entrar_get = False
        self.entrar_ruta: str | None = None  # la página con el formulario de entrar que usó el recorrido
        self.sin_empleado = ""  # por qué no se pudo probar con un empleado (para diagnosticar; no se enseña al modelo)
        self.aterrizaje: str | None = None  # la página a la que llegó al entrar
        # «+ Nuevo producto» llevaba a una ruta que, sin formulario, volvía a la lista: nadie podía dar de alta nada.
        self.abre: dict[str, tuple[str, str]] = {}  # destino -> (texto del enlace, página donde está)
        self.sin_formulario: dict[str, list[bool]] = {}  # destino -> en cada vuelta, ¿volvió sin formulario?
        self.js_leidos: dict[str, str] = {}  # script del mismo origen -> su texto (cada uno se pide una vez)
        self.tope = MAX_FORMULARIOS
        self.sin_llenar: dict = {}  # clave del formulario -> aviso: nunca se envió porque su lista la llena JavaScript
        self.propias: list[re.Pattern] | None = None  # direcciones que la app añade a su base; None: no está hecha sobre una
        self.insistiendo = False
        self.cargadas: set[str] = set()  # fichas y acciones a las que ya se les intentó añadir algo
        self.sin_enviar: dict[tuple, tuple] = {}  # clave -> (página, por qué no entró o None, acción, ¿es un alta?)
        self.logrados: set[tuple] = set()  # claves de los POST que la web aceptó
        self.fichas: list[tuple[str, str]] = []  # (página de lo recién dado de alta, /pedidos/3, y el formulario que lo creó)
        self.anadidos = 0  # lo que se añadió a esas fichas
        self.menus_repetidos: dict[str, tuple[str, str]] = {}  # texto de una entrada del menú -> las dos rutas a las que lleva
        self.menus_mirados: set[tuple[str, ...]] = set()  # las ya comprobadas: el menú se repite en cada página
        self.nones: dict[str, tuple[str, str]] = {}  # forma de la ruta -> (ruta, trozo de la pantalla que enseña «None»)
        self.caidas: list[tuple[str, int, str]] = []  # (página, estado, traza) de las que explorar() vio caer con un 5xx
        self.de_js: set[str] = set()  # rutas que solo conoce el JavaScript: si no existen (404, 405) no son un enlace roto, puede ser un trozo
        self.enlaces_sueltos: dict[str, tuple[str, str]] = {}  # ruta de un <a> corriente -> (su texto, la página donde está)

    def pedir(self, ruta: str, datos: list | None = None, metodo: str = "get", desde: str | None = None) -> tuple[int, str, str]:
        """(estado, url final, html). Cada petición deja su salida del servidor en self.salida. desde: la página del formulario que se
        envía; el navegador la manda en Referer y muchas apps vuelven a ella (redirect(request.referrer))."""
        antes = self.log.stat().st_size if self.log.exists() else 0
        # Un enlace con un espacio o una ñ sin codificar hacía saltar InvalidURL/UnicodeEncodeError, que ningún except de aquí
        # atrapa (m4174). «%» va en safe: lo ya codificado no se codifica otra vez.
        url = urllib.parse.quote(urllib.parse.urljoin(self.base, ruta), safe="%/:?=&#+;@,!$'()*[]")
        cuerpo = urllib.parse.urlencode(datos or []).encode() if metodo == "post" else None
        if metodo != "post" and datos:
            url = url.split("?")[0] + "?" + urllib.parse.urlencode(datos)
        cabeceras = {}
        if desde:
            pagina = urllib.parse.urldefrag(urllib.parse.urljoin(self.base, desde))[0]
            cabeceras["Referer"] = urllib.parse.quote(pagina, safe="%/:?=&#+;@,!$'()*[]")
        veces = self.redirecciones.veces
        try:
            with self.abridor.open(urllib.request.Request(url, data=cuerpo, headers=cabeceras), timeout=15) as r:
                estado, final, texto = r.status, r.geturl(), r.read(400_000).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            estado, final, texto = e.code, url, e.read(400_000).decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            estado, final, texto = 0, url, f"sin respuesta: {e}"
        self.redirigido = self.redirecciones.veces > veces
        time.sleep(0.05)  # el servidor escribe la traza después de responder
        with open(self.log, "rb") as f:
            f.seek(antes)
            self.salida = f.read().decode("utf-8", "replace")
        return estado, final, texto

    def mirar(self, que: str, estado: int, texto: str, datos: list | None = None) -> bool:
        """Apunta el fallo si lo hay; True si la respuesta es buena."""
        traza = _traza(self.salida) or _traza(texto)
        if estado >= 500 or estado == 0 or traza or (estado in (404, 405) and que.startswith("enviar")):
            enviado = ", ".join(f"{k}={v}" for k, v in (datos or [])[:8] if not re.search(r"(?i)csrf|token", k))
            if not any(e["traza"] == traza and (e["que"] == que or traza and e["que"].startswith(f"{que} después de "))
                       for e in self.errores):  # la 2.ª vuelta no lo repite
                self.errores.append({"que": que, "estado": estado, "traza": traza, "datos": enviado})
            return False
        if estado == 404 and que not in self.rotos:
            self.rotos.append(que)
        elif estado >= 400 and estado != 404 and f"{que} -> {estado}" not in self.raros:
            self.raros.append(f"{que} -> {estado}")
        return estado < 400

    def entrar(self, ruta: str, form: dict) -> None:
        if not any(c["tipo"] == "password" and c.get("name") for c in form["campos"]):
            self.entrar_js = True  # sin name, la envía JavaScript (fetch): este recorrido no la puede usar
            return
        self.intento_entrar, self.entrar_get, self.entrar_ruta = True, form["metodo"] == "get", ruta
        accion =self.dentro(form["accion"] or ruta, urllib.parse.urljoin(self.base, ruta)) or ruta
        for usuario, clave in self.accesos[:12]:
            datos = _rellenar(form, self.hoy, usuario, clave) or []
            estado, final, texto = self.pedir(accion, datos, form["metodo"], desde=ruta)
            if not self.mirar(f"entrar como {usuario}", estado, texto):
                self.entrar_fallo = True  # ese error ya lo dice todo
                return
            if not any(self._sigue_entrar(f, final, accion) for f in self._leer(texto).formularios):
                self.usuario, self.clave = usuario, clave
                self.aterrizaje = self.dentro(final, final)  # adonde lo lleva la web al entrar (algunas llevan «/» de vuelta a entrar)
                return

    def _sigue_entrar(self, form: dict, final: str, accion: str) -> bool:
        """¿Esta página de después de entrar sigue enseñando la pantalla de entrar? Un formulario con contraseña que envía a OTRA parte,
        a una ruta que no es de entrar (el alta de empleados de un panel: usuario, contraseña, nombre), no lo es (m4142)."""
        if not _es_entrar(form):
            return False
        if form["accion"]:
            destino = self.dentro(form["accion"], final)
            if destino and destino != accion and not LOGIN_RUTA.search(destino):
                return False
        return True

    def vivo(self) -> bool:
        partes = urllib.parse.urlsplit(self.base)
        try:
            socket.create_connection((partes.hostname, partes.port), timeout=2).close()
            return True
        except OSError:
            return False

    def _leer(self, texto: str) -> _Pagina:
        p = _Pagina()
        p.texto = texto
        try:
            p.feed(texto)
        except Exception:  # HTML roto: lo leído hasta ahí vale
            pass
        return p

    def _codigo_js(self, texto: str, final: str) -> list[str]:
        """El JavaScript de la página: sus scripts y los del mismo origen."""
        codigo = [c for atributos, c in SCRIPT_CUERPO.findall(texto)
                  if not re.search(r"""(?i)type\s*=\s*["']?(?:application/(?:ld\+)?json|text/template)""", atributos)]
        for src in SCRIPT_SRC.findall(texto):
            url = urllib.parse.urljoin(final, src.strip()).split("#")[0]
            if not url.startswith(self.base):
                continue
            if url not in self.js_leidos:
                try:
                    with self.abridor.open(urllib.request.Request(url), timeout=10) as r:
                        self.js_leidos[url] = r.read(400_000).decode("utf-8", "replace")
                except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
                    self.js_leidos[url] = ""
            codigo.append(self.js_leidos[url])
        return codigo

    def llenar_desde_js(self, form: dict, final: str, texto: str) -> str | None:
        """Un <select> obligatorio sin opciones que llena el JavaScript (m4330: los vehículos del cliente elegido; sin ellos no se
        creaba ninguna orden y el panel caído no se veía). Sin navegador, se pide lo mismo que pediría la página y se deja elegido
        lo primero que llegue. Devuelve el nombre de la lista que el JavaScript señala y no se pudo llenar, o None."""
        vacias = [c for c in form["campos"] if c["tipo"] == "select" and c.get("name") and "required" in c
                  and not any(_valor_opcion(o).strip() for o in c["opciones"] if not o["desactivada"])]
        if not vacias:
            return None
        codigo, sin_llenar = self._codigo_js(texto, final), None
        for lista in vacias:
            trozos = [c for c in codigo if _menciona(c, lista)]
            if not trozos:
                continue  # el JavaScript no la toca: está vacía porque aún no hay nada que elegir
            if valores := self._opciones_que_pide(form, lista, _peticiones_de(lista, [c for c in vacias if c is not lista], trozos), final):
                lista["opciones"] = [{"valor": v, "texto": v, "desactivada": False, "seleccionada": False} for v in valores]
                lista.pop("disabled", None)
            else:
                sin_llenar = lista["name"]
        return sin_llenar

    def _opciones_que_pide(self, form: dict, lista: dict, peticiones: list[tuple[str, int, str]], final: str) -> list[str]:
        """Pide esas direcciones con cada valor de la lista de la que depende; deja esa lista marcada."""
        for codigo, inicio, expresion in peticiones:
            antes = codigo[:inicio]
            selects = [c for c in form["campos"] if c["tipo"] == "select" and c is not lista]
            padres = [c for c in selects if _menciona(codigo, c)] or selects
            if _direccion(expresion, antes, "1") == _direccion(expresion, antes, "2"):
                padres = []  # no depende de otra lista: no se cambia lo elegido en ninguna
            for padre in padres or [None]:
                opciones = [o for o in padre["opciones"] if not o["desactivada"] and _valor_opcion(o).strip()] if padre else [None]
                for opcion in opciones[:5]:
                    direccion = _direccion(expresion, antes, _valor_opcion(opcion) if opcion else "")
                    ruta = self.dentro(direccion, final) if direccion else None
                    if not ruta:
                        continue
                    estado, _, respuesta = self.pedir(ruta)
                    if estado >= 500:
                        self.mirar(f"abrir {ruta}", estado, respuesta)
                        break
                    if estado < 400 and (valores := _valores_json(respuesta, lista["name"])):
                        for o in padre["opciones"] if padre else []:
                            o["seleccionada"] = o is opcion
                        return valores
        return []

    def enlaces_js(self, texto: str, final: str, html: list[str]) -> list[str]:
        """Las rutas a las que apunta el JavaScript de la página (un menú, un `location.href`): en sus scripts y en los del mismo origen. Las que
        ya enlaza el HTML no se repiten (y dejan de ser «solo de JavaScript»)."""
        for h in html:
            self.de_js.discard(self.dentro(h, final) or "")
        nuevas = []
        for c in self._codigo_js(texto, final):
            for _, ruta in JS_HREF.findall(c):
                if ruta == "/" or (ruta.endswith("/") and len(ruta) > 1):
                    continue  # la raíz ya se abre; una ruta que acaba en «/» es el principio de otra («'/productos/editar/' + id»)
                dentro = self.dentro(ruta, final)
                if dentro and dentro not in nuevas and ruta not in html and dentro not in {self.dentro(h, final) for h in html}:
                    nuevas.append(dentro)
        self.de_js.update(nuevas[:MAX_ENLACES_JS])
        return nuevas[:MAX_ENLACES_JS]

    def dentro(self, href: str, desde: str) -> str | None:
        url = urllib.parse.urljoin(desde, href.strip()).split("#")[0]
        if not url.startswith(self.base) or ESTATICO.search(url) or NO_TOCAR.search(url):
            return None
        return url[len(self.base) - 1:] or "/"

    def explorar(self, limite: float, maximo: int = 40) -> None:
        """Solo lee: entra con el primer formulario de entrar y abre las páginas que enlaza la web (nada se envía, nada se
        borra). Lo que abre queda en self.orden."""
        inicio = [self.aterrizaje, "/"] if self.usuario and self.aterrizaje else ["/"]  # ya dentro: por donde lo dejó la web
        self.orden, cola, vistas, formas = [], deque(inicio), set(), {}
        while cola and len(self.orden) < maximo and time.time() < limite:
            ruta = cola.popleft()
            if ruta in vistas or formas.get(_forma(ruta), 0) >= 2:  # dos páginas de la misma forma (/productos/7, /productos/8) bastan
                continue
            vistas.add(ruta)
            formas[_forma(ruta)] = formas.get(_forma(ruta), 0) + 1
            estado, final, texto = self.pedir(ruta)
            if estado >= 500:
                self.caidas.append((ruta, estado, _traza(self.salida) or _traza(texto)))
            if estado >= 400 or estado == 0:
                continue
            pagina = self._leer(texto)
            pagina.enlaces += self.enlaces_js(texto, final, pagina.enlaces)
            entrar = next((f for f in pagina.formularios if _es_entrar(f)), None)
            if entrar is not None and not (self.intento_entrar or self.entrar_js) and self.accesos:
                self.entrar(self.dentro(final, final) or ruta, entrar)
                if self.usuario:  # sin sesión (una entrada con JavaScript, o credenciales que no valen) no se vuelve a pedir en bucle
                    vistas.discard(ruta)
                    cola.appendleft(ruta)
                    if self.aterrizaje:
                        cola.appendleft(self.aterrizaje)
                    continue
            self.orden.append(ruta)
            for href in pagina.enlaces:
                nueva = self.dentro(href, final)
                if nueva and nueva not in vistas:
                    cola.append(nueva)

    def recorrer(self, limite: float) -> None:
        self.enviados_claves, self.orden = set(), []
        pendientes = self.vuelta(deque(["/"]), limite)
        self.tope += MAX_FORMULARIOS_PENDIENTES  # crean lo que rompe otras pantallas (una orden) y la primera vuelta gasta el tope en editar
        for ruta in pendientes:  # al final ya hay productos, clientes... que elegir
            if time.time() >= limite or self.formularios >= self.tope:
                break
            estado, final, texto = self.pedir(ruta)
            if self.mirar(f"abrir {ruta}", estado, texto):
                self.enviar_formularios(ruta, final, self._leer(texto), limite)
        # Segunda vuelta: lo que crearon los formularios cambia las páginas (la de vender, con productos que elegir) y
        # trae enlaces nuevos (la venta recién hecha). Una web abría bien «nueva venta» vacía y daba 500 con productos.
        self.vuelta(deque(self.orden), limite)
        self.insistir(time.time() + MAX_SEGUNDOS_INSISTIR)

    def insistir(self, limite: float) -> None:
        """Repite lo que no entró mientras alguna pasada avance, primero los formularios de la propia app: al principio puede no
        haber todavía qué elegir. A lo recién dado de alta se le añade algo y se vuelve a abrir lo ya visto."""
        self.tope, antes, self.insistiendo = self.formularios + MAX_FORMULARIOS_INSISTIR, None, True
        while time.time() < limite and antes != (len(self.logrados), self.anadidos):
            antes = len(self.logrados), self.anadidos
            self.cola = deque()
            pendientes = sorted(self.sin_enviar.items(), key=lambda x: (not self._es_propia(x[1][2]), not x[1][3]))
            for clave, (ruta, motivo, accion, alta, _) in pendientes:
                if time.time() >= limite or self.formularios >= self.tope:
                    break
                # lo que no cupo y es de editar en la base no se envía ahora (ver _vale_insistir)
                if motivo is None and not (alta or self._es_propia(accion)):
                    continue
                self._reintentar(clave, ruta, limite)
            self._cargar_fichas(limite)
            if antes != (len(self.logrados), self.anadidos):  # hay datos nuevos: lo que antes abría puede fallar ahora
                self.vuelta(deque([*self.cola, *self.orden]), limite)
        self.insistiendo = False

    def _es_propia(self, accion: str) -> bool:
        return self.propias is None or any(p.search(accion.split("?")[0]) for p in self.propias)

    def _reintentar(self, clave: tuple, ruta: str, limite: float) -> None:
        estado, final, texto = self.pedir(ruta)
        if not self.mirar(f"abrir {ruta}", estado, texto):
            return
        pagina = self._leer(texto)
        for form in pagina.formularios:
            accion = self.dentro(form["accion"] or final, final)
            if _clave_de(form, accion) != clave or not self._se_puede_enviar(form, accion):
                continue
            alta = _es_alta(form, accion)
            if not alta and any(c["tipo"] == "password" for c in form["campos"]):
                continue  # cambiar una contraseña dejaría sin entrar a lo que viene después
            datos, _ = self._datos(form, final, pagina)
            if datos is None:
                self._pendiente(clave, ruta, _lista_vacia(form, self.hoy), form, accion)
                return
            self.sin_llenar.pop(clave, None)
            for otros in [datos, *(_otras_elecciones(form, datos) if alta else ())]:
                if time.time() >= limite or self.formularios >= self.tope:
                    break
                if clave in self.enviados_claves and not self._vale_repetir(clave, form, accion):
                    break
                self.enviados_claves.add(clave)
                self._enviar(ruta, final, pagina, form, accion, clave, otros, juzgar=otros is datos)
                if clave not in self.sin_enviar:
                    break
            return

    def _vale_repetir(self, clave: tuple, form: dict, accion: str) -> bool:
        """El rechazo dice que faltaba, sobraba o no casaba algo (puede que ahora lo haya) y el envío no sale de la app."""
        motivo = self.sin_enviar[clave][1]
        return bool(motivo and PUEDE_CAMBIAR.search(motivo)) and not SALE_DE_LA_APP.search(f"{accion} {_botones(form)}")

    def _cargar_fichas(self, limite: float) -> None:
        """A cada ficha recién dada de alta se le añade algo con cantidad o precio (un cargo en su cuenta, una línea), solo con
        los formularios que la web ofrece en ella o en lo que enlaza, y se vuelve a abrir: vacía, una ficha que pinta una
        columna que no existe abre bien (m4332)."""
        for ficha, _ in sorted(self.fichas, key=lambda f: not self._es_propia(f[1])):
            if ficha in self.cargadas:
                continue
            if time.time() >= limite or len([c for c, _ in self.fichas if c in self.cargadas]) >= MAX_FICHAS:
                return
            self.cargadas.add(ficha)
            estado, final, texto = self.pedir(ficha)
            if not self.mirar(f"abrir {ficha}", estado, texto):
                continue
            vecinas = dict.fromkeys(r for h in self._leer(texto).enlaces
                                    if (r := self.dentro(h, final)) and r != ficha and re.search(r"/\d+$", r))
            self._anadir_a(ficha, [ficha, *list(vecinas)[:3]], limite)

    def _anadir_a(self, ficha: str, paginas: list[str], limite: float) -> None:
        for donde in paginas:
            estado, final, texto = self.pedir(donde)
            if not self.mirar(f"abrir {donde}", estado, texto):
                continue
            pagina = self._leer(texto)
            for form in pagina.formularios:
                accion = self.dentro(form["accion"] or final, final)
                if not (form["metodo"] == "post" and self._se_puede_enviar(form, accion) and accion.startswith(donde + "/")
                        and accion not in self.cargadas
                        and any(c["tipo"] in ("number", "text") and NUMERO.search(c.get("name") or "") for c in form["campos"])):
                    continue
                clave, resto = _clave_de(form, accion), accion[len(donde):]
                # anular o cerrar no se le hace a lo recién creado; y lo ya enviado solo se repite si le añade una línea
                if DESHACE.search(resto) or clave in self.enviados_claves and not ANADE.search(resto):
                    continue
                datos, _ = self._datos(form, final, pagina)
                if datos is None or time.time() >= limite or self.formularios >= self.tope:
                    continue
                self.cargadas.add(accion)
                self.enviados_claves.add(clave)
                if self._enviar(donde, final, pagina, form, accion, clave, datos):
                    self.anadidos += 1
                    estado, _, texto = self.pedir(ficha)
                    if not self.mirar(f"abrir {ficha} después de añadir algo en {donde}", estado, texto):
                        return

    def sin_probar(self) -> list[str]:
        """Las altas de la propia app que se intentaron y nunca entraron, cada una con el porqué."""
        return [f"enviar el formulario de {ruta} (POST {accion}): {motivo}"
                for clave, (ruta, motivo, accion, _, contar) in self.sin_enviar.items()
                if motivo and contar and clave not in self.logrados and clave not in self.sin_llenar and self._es_propia(accion)
                and not (YA_ESTABA.search(motivo) or rechazos.DE_FORMATO.search(motivo))][:3]

    def avisos_de_pantalla(self) -> list[str]:
        """Lo que _a_la_vista encontró, dicho para quien tiene que arreglarlo."""
        return [*(f"la pantalla {ruta} muestra «None» donde va un dato («{trozo}»): el valor está vacío y se pinta tal cual; en la "
                  "plantilla usa {{ valor or '' }} (o un 0 o un «—»)." for ruta, trozo in self.nones.values()),
                *(f"el menú tiene dos entradas «{texto}» que llevan a sitios distintos ({a} y {b}): quien lo usa no sabe cuál es "
                  "cuál; ponles nombres distintos o júntalas." for texto, (a, b) in self.menus_repetidos.items())]

    def vuelta(self, cola: deque, limite: float) -> list[str]:
        """Recorre desde cola: abre cada página, sigue sus enlaces y envía sus formularios nuevos. Devuelve las páginas
        con formularios que aún no se podían enviar."""
        self.cola, self.vistas = cola, set()
        vistas, formas, pendientes, paginas = self.vistas, {}, [], 0
        while cola and paginas < MAX_PAGINAS and time.time() < limite:
            if self.errores and self.errores[-1]["estado"] == 0 and not self.vivo():
                break  # el servidor se cayó: lo demás fallaría igual
            ruta = cola.popleft()
            if ruta in vistas or formas.get(_forma(ruta), 0) >= 2:
                continue
            vistas.add(ruta)
            formas[_forma(ruta)] = formas.get(_forma(ruta), 0) + 1
            if ruta not in self.orden:
                self.orden.append(ruta)
            estado, final, texto = self.pedir(ruta)
            self.paginas += 1
            paginas += 1
            self._sin_permiso(ruta, estado, final, texto)
            if ruta in self.de_js and estado in (404, 405):
                continue  # una ruta que solo conocía el JavaScript y no existe: no es un enlace roto
            if estado == 405 and ruta in self.enlaces_sueltos:
                rechazos.apuntar_enlace(self.errores, _forma(ruta), ruta, *self.enlaces_sueltos[ruta])
                continue
            if not self.mirar(f"abrir {ruta}", estado, texto):
                continue
            pagina = self._leer(texto)
            pagina.enlaces += self.enlaces_js(texto, final, pagina.enlaces)
            self._etiquetas_de_python(final, pagina)
            self._a_la_vista(ruta, final, texto)
            destino = self.dentro(final, final) or ""
            if ruta == "/" and destino.split("?")[0] != "/" and LOGIN_RUTA.search(destino) and _pagina_vacia(texto, pagina):
                self.login_vacio = destino  # el login.html no rellena el bloque de la plantilla base: ni formulario ni nada
            if (self.usuario or not self.intento_entrar) and any(
                    ABRIR_FORM.search(b) and not NO_TOCAR.search(b) for b in pagina.botones_sueltos):
                self.altas_js = True
            if ruta in self.abre:
                aqui = (self.dentro(final, final) or "").split("?")[0]
                self.sin_formulario.setdefault(ruta, []).append(
                    aqui == self.abre[ruta][1] and not any(f["metodo"] == "post" for f in pagina.formularios))
            entrar = next((f for f in pagina.formularios if _es_entrar(f)), None)
            if (entrar is None and not self.intento_entrar and re.search(r"""type\s*=\s*["']?password""", texto, re.IGNORECASE)
                    and not any(c["tipo"] == "password" and c.get("name") for f in pagina.formularios for c in f["campos"])):
                self.entrar_js = True  # una clave fuera de todo formulario con name: la envía JavaScript
            if entrar is not None and not (self.intento_entrar or self.entrar_js) and self.accesos:
                self.registro = any(REGISTRO.search(f"{h} {pagina.textos.get(h, '')}") for h in pagina.enlaces)
                self.entrar(self.dentro(final, final) or ruta, entrar)
                vistas.discard(ruta)
                cola.appendleft(ruta)
                continue
            aqui = (self.dentro(final, final) or "").split("?")[0]
            codigo = rechazos.codigo_de(texto, final, self.base, self.js_leidos)
            for href in pagina.enlaces:
                nueva = self.dentro(href, final)
                if nueva and rechazos.enlace_suelto(pagina.anclas, href, codigo, texto):
                    self.enlaces_sueltos.setdefault(nueva, (pagina.textos.get(href, ""), aqui))
                if nueva and (self.usuario or not self.intento_entrar) and ABRIR_FORM.search(pagina.textos.get(href, "")) and nueva.split("?")[0] != aqui:
                    self.abre.setdefault(nueva, (pagina.textos[href], aqui))
                if nueva and nueva not in vistas:
                    cola.append(nueva)
            if self.enviar_formularios(ruta, final, pagina, limite):
                pendientes.append(ruta)
        return pendientes

    def _etiquetas_de_python(self, final: str, pagina: _Pagina) -> None:
        """Botones (<button> y <input> de enviar) y enlaces de la página cuyo texto es solo False, True o None."""
        donde = (self.dentro(final, final) or "").split("?")[0]
        vistos = [("botón", c.get("texto", "") if c.get("elemento") == "button" else c.get("value", ""))
                  for f in pagina.formularios for c in f["campos"] if c["tipo"] in ("submit", "button", "reset")]
        vistos += [("botón", b) for b in pagina.botones_sueltos] + [("enlace", t) for t in pagina.textos.values()]
        for que, etiqueta in vistos:
            etiqueta = " ".join(etiqueta.split())
            if ETIQUETA_PYTHON.match(etiqueta) and len(self.etiquetas) < 8:
                nueva = {"pagina": donde, "texto": re.sub(r"\W", "", etiqueta), "que": que}
                if nueva not in self.etiquetas:
                    self.etiquetas.append(nueva)

    def _a_la_vista(self, ruta: str, final: str, texto: str) -> None:
        """Lo que se ve mal en una página que abre bien: un «None» donde va un dato y dos entradas del menú con el mismo nombre."""
        donde = (self.dentro(final, final) or ruta).split("?")[0]
        if len(self.nones) < 3 and _forma(donde) not in self.nones and (trozo := _none_a_la_vista(texto)):
            self.nones[_forma(donde)] = (donde, trozo)
        for etiqueta, *enlaces in _entradas_de_menu_repetidas(texto):
            destinos = list(dict.fromkeys(d.split("?")[0].rstrip("/") or "/" for h in enlaces if (d := self.dentro(h, final))))
            if len(destinos) > 1 and len(self.menus_repetidos) < 2 and (etiqueta, *destinos[:2]) not in self.menus_mirados:
                llegan = [self.pedir(d)[1:] for d in destinos[:2]]  # (dónde acaba, lo que pinta)
                distintos = len({f.split("?")[0].rstrip("/") for f, _ in llegan}) > 1  # «/» suele llevar a /panel
                if distintos and len({_visible(t) for _, t in llegan}) == 1:
                    continue  # dos rutas de una vista, o dos listas aún vacías: se vuelve a mirar cuando haya más datos
                self.menus_mirados.add((etiqueta, *destinos[:2]))
                if distintos:
                    self.menus_repetidos[etiqueta] = (destinos[0], destinos[1])

    def _sin_permiso(self, ruta: str, estado: int, final: str, texto: str) -> None:
        """Al administrador que acaba de entrar la web le cierra una página: un 403, o lo manda a otra con «No tienes permiso»."""
        # Solo antes de enviar ningún formulario POST: el recorrido edita usuarios (rellena el rol con la primera opción) y
        # podría quitarle el rol de administrador a quien acaba de entrar; lo que viniera después no sería un fallo de la web.
        if not (self.usuario and ES_ADMIN.match(self.usuario)) or len(self.sin_permiso) >= 3 or self.posts:
            return
        destino = (self.dentro(final, final) or "").split("?")[0]
        if any(s["ruta"] == ruta for s in self.sin_permiso):
            return
        if estado == 403:
            self.sin_permiso.append({"usuario": self.usuario, "ruta": ruta, "a": None, "frase": "403"})
        elif (estado < 400 and destino and destino != ruta.split("?")[0]
              and not re.search(r"""type\s*=\s*["']?password""", texto, re.IGNORECASE)
              and (m := SIN_PERMISO.search(SIN_CODIGO.sub("", texto)))):
            self.sin_permiso.append({"usuario": self.usuario, "ruta": ruta, "a": destino, "frase": " ".join(m[0].split())})

    def enviar_formularios(self, ruta: str, final: str, pagina: _Pagina, limite: float) -> bool:
        """Envía cada formulario nuevo de la página. True si alguno no se podía enviar todavía."""
        quedan = False
        for form in pagina.formularios:
            accion = self.dentro(form["accion"] or final, final)
            if form["metodo"] == "post" and any(c["tipo"] == "button" and AGREGAR_FILA.search(
                    f"{c.get('texto', '')} {c.get('value', '')}") for c in form["campos"]):
                self.filas_js.setdefault((self.dentro(final, final) or ruta).split("?")[0], accion or ruta)
            clave = _clave_de(form, accion)
            if clave in self.enviados_claves or not self._se_puede_enviar(form, accion):
                continue
            if self.insistiendo and not self._vale_insistir(form, accion):
                continue
            if self.formularios >= self.tope or time.time() >= limite:
                if form["metodo"] == "post" and clave not in self.sin_enviar:
                    self._pendiente(clave, ruta, None, form, accion)
                continue
            datos, lista = self._datos(form, final, pagina)
            if datos is None:
                quedan = True  # un select obligatorio sin opciones: quizá más tarde haya productos que elegir
                if lista:
                    self.sin_llenar[clave] = (f"enviar el formulario de {ruta} ({form['metodo'].upper()} {accion}): su lista "
                                              f"obligatoria «{lista}» quedó vacía y la usa su JavaScript: la prueba no consiguió qué elegir")
                if form["metodo"] == "post":
                    self._pendiente(clave, ruta, _lista_vacia(form, self.hoy), form, accion)
                continue
            self.sin_llenar.pop(clave, None)
            self.enviados_claves.add(clave)
            self._enviar(ruta, final, pagina, form, accion, clave, datos)
        return quedan

    def _se_puede_enviar(self, form: dict, accion: str | None) -> bool:
        # m4323: el texto de un <button>Desactivar</button> no está en value ni en name: sin él el recorrido se desactivaba
        # a sí mismo (POST /usuarios/1/toggle como admin) y todo lo que venía después —incluido el barrido— iba sin sesión.
        return not (accion is None or _es_entrar(form) or NO_TOCAR.search(_botones(form)) or CERRAR_MI_CUENTA.search(accion)
                    or any(c["tipo"] == "file" for c in form["campos"]))

    def _vale_insistir(self, form: dict, accion: str) -> bool:
        """Lo que se envía al insistir: las altas y lo que la app añade a su base. Editar de la base (un usuario, un ajuste) tan
        tarde puede dejar sin permisos a la cuenta con la que se está dentro."""
        return _es_alta(form, accion) or self._es_propia(accion)

    def _datos(self, form: dict, final: str, pagina: _Pagina) -> tuple[list | None, str | None]:
        """Los datos a enviar (None si aún no se puede) y el nombre de la lista que usa el JavaScript y quedó vacía."""
        datos, lista = _rellenar(form, self.hoy), None
        if datos is None:
            lista = self.llenar_desde_js(form, final, pagina.texto)
            datos = _rellenar(form, self.hoy)
        return datos, lista

    def _pendiente(self, clave: tuple, ruta: str, motivo: str | None, form: dict, accion: str) -> None:
        """Apunta un formulario que aún no entró. Solo se cuenta como SIN PROBAR un alta que no pida la contraseña actual."""
        alta = _es_alta(form, accion)
        pide_la_actual = any(c["tipo"] == "password" and CLAVE_ACTUAL.search(c.get("name") or "") for c in form["campos"])
        self.sin_enviar[clave] = (ruta, motivo, accion, alta, alta and not pide_la_actual)

    def _enviar(self, ruta: str, final: str, pagina: _Pagina, form: dict, accion: str, clave: tuple, datos: list,
                juzgar: bool = True) -> bool:
        """Envía el formulario y apunta lo que pase. True si la web lo aceptó. juzgar: False con datos que no son los de
        siempre (otra opción de una lista), de cuyo rechazo no se puede culpar a la web."""
        metodo = form["metodo"]
        estado, final_f, texto_f = self.pedir(accion, datos, metodo, desde=final)
        self.formularios += 1
        self.posts += metodo == "post"
        self.enviados.append(f"{metodo.upper()} {accion} -> {estado}")
        if estado == 404 and not juzgar:
            return False  # los datos los combinó el recorrido (un vehículo de otro cliente): el 404 es la web haciendo bien
        que = f"enviar el formulario de {ruta} ({metodo.upper()} {accion})"
        if juzgar and (malo := rechazos.de_formulario(self, que, ruta, final, accion, form, datos, pagina, estado, texto_f, final_f)):
            if not any(e["que"] == que and e["estado"] == estado for e in self.errores):
                self.errores.append(malo)
            self.sin_enviar.pop(clave, None)
            return False
        motivo = rechazos.rechazado(self, pagina.texto, estado, texto_f, final_f) if metodo == "post" else None
        # «escribe un número» en un campo que el nombre no delataba: otro intento con un número, un campo cada vez
        if estado < 500 and motivo and PIDE_NUMERO.search(motivo) and (otros := _con_numero(form, datos, motivo, self.hoy)):
            return self._enviar(ruta, final, pagina, form, accion, clave, otros, juzgar=False)
        if not self.mirar(que, estado, texto_f, datos):
            self.sin_enviar.pop(clave, None)  # ya se cuenta como error
            return False
        destino = (self.dentro(final_f, final_f) or "").split("?")[0]
        alta = _es_alta(form, accion)
        ficha = self._ficha_de(destino, final_f, texto_f) if alta and estado < 400 else None
        aceptado = estado < 400 and (not motivo or ficha is not None and ficha == destino != ruta.split("?")[0])
        if aceptado:
            self.sin_enviar.pop(clave, None)
            if metodo == "post":
                self.logrados.add(clave)
            if ficha and ficha not in [f for f, _ in self.fichas]:
                self.fichas.append((ficha, accion))
        elif metodo == "post":
            self._pendiente(clave, ruta, motivo and f"al enviarlo la web contestó «{motivo}»", form, accion)
        if metodo == "post" and (aceptado or not self.insistiendo):
            self.hechos.append((ruta, clave, datos, texto_f))
        for href in [*self._leer(texto_f).enlaces, *([ficha] if ficha and self.insistiendo else [])]:
            if (nueva := self.dentro(href, final_f)) and nueva not in self.vistas:
                self.cola.append(nueva)
        return aceptado

    def _ficha_de(self, destino: str, final: str, texto: str) -> str | None:
        """La página de lo recién dado de alta: a la que llevó el envío (/pedidos/3) o, si volvió a la lista, la de id más alto."""
        if re.search(r"/\d+$", destino):
            return destino
        patron = re.compile(re.escape(destino.rstrip("/")) + r"/(\d+)$")
        halladas = [(int(m[1]), r) for h in self._leer(texto).enlaces
                    if (r := self.dentro(h, final)) and (m := patron.match(r.split("?")[0]))]
        return max(halladas)[1] if destino and halladas else None


def _lista_vacia(form: dict, hoy: str) -> str | None:
    """Por qué no se puede enviar: la primera lista obligatoria sin nada que elegir."""
    for c in form["campos"]:
        if c["tipo"] == "select" and c.get("name") and "required" in c and "disabled" not in c and valor_de_campo(c, hoy) == "":
            return f"su lista obligatoria «{c['name']}» no tiene nada que elegir"
    return None


def _otras_elecciones(form: dict, datos: list) -> list[list]:
    """Los mismos datos con otra opción en sus listas: primero las parejas en las que una nombra a la otra (el vehículo «ABC123
    (Ana Pérez)» con el cliente «Ana Pérez»: con lo primero de cada lista la web contesta que no es suyo).
    Ninguna si el formulario cambia algo que ya existe (ver SOBRE_LO_QUE_HAY), y nunca una opción que apague o anule."""
    if any(c["tipo"] == "password" or c["tipo"] == "select" and SOBRE_LO_QUE_HAY.search(c.get("name") or "") for c in form["campos"]):
        return []
    listas = {}
    for c in form["campos"]:
        if c["tipo"] == "select" and c.get("name") and "disabled" not in c:
            listas[c["name"]] = [(v, " ".join(o["texto"].split())) for o in c["opciones"]
                                 if not o["desactivada"] and not rechazos.OPCION_PIDE.search(o["texto"])
                                 and not DESHACE.search(o["texto"]) and (v := _valor_opcion(o)).strip()]
    parejas = []
    for a, unas in listas.items():
        for b, otras in listas.items():
            if a != b:
                parejas += [(len(t), {a: v, b: w}) for v, t in unas[:30] if len(t) >= 3 for w, u in otras[:60]
                            if t != u and re.search(rf"(?i)(?<!\w){re.escape(t)}(?!\w)", u)]
    cambios = [c for _, c in sorted(parejas, key=lambda x: -x[0])]
    cambios += [{nombre: opciones[i][0]} for i in (1, 2) for nombre, opciones in listas.items() if i < len(opciones)]
    salida = []
    for cambio in cambios:
        nuevos = [(k, cambio.get(k, v)) for k, v in datos]
        if nuevos != datos and nuevos not in salida:
            salida.append(nuevos)
    return salida[:MAX_ELECCIONES]


# «None» donde va un dato: un trozo de texto que empieza o acaba por él, o que lo pone tras «:», «$», un guion... o junto a un número
NONE_A_LA_VISTA = re.compile(r"^None(?![\w-])|(?<![\w-])None[.,;:!?)]?$|[:$€·|(–—/=-]\s*None(?![\w-])|(?<![\w-])None\s*[%€·|)/]"
                             r"|\d\s+None(?![\w-])|(?<![\w-])None\s+\d")
NO_ES_DATO = re.compile(r"(?is)<!--.*?-->|<head\b.*?</head>|<(script|style|code|pre|kbd|samp|var|template|option|label|legend)"
                        r"\b[^>]*>.*?</\1\s*>")


def _none_a_la_vista(texto: str) -> str:
    """El trozo de pantalla (en español) que enseña «None» donde va un dato, o ''."""
    if not texto.lstrip().startswith("<") or "None" not in texto:
        return ""
    idioma = re.search(r"""(?i)<html\b[^>]*\slang\s*=\s*["']?([a-z]+)""", texto)
    if not idioma or idioma[1].lower() != "es":
        return ""  # en una pantalla en inglés «None» es una palabra, y sin lang no se sabe (un «Café» no la hace española)
    limpio = NO_ES_DATO.sub(" ", texto)
    trozos = [" ".join(html.unescape(x).split()) for x in re.split(r"<[^<>]*>", limpio)]
    for trozo in trozos:
        if NONE_A_LA_VISTA.search(trozo):
            return trozo[:60]
    for campo in re.findall(r"(?is)<input\b[^>]*>", limpio):
        if re.search(r"""\svalue\s*=\s*["']None["']""", campo) and not re.search(
                r"""(?i)\stype\s*=\s*["']?(?:hidden|radio|checkbox|submit|button|image|reset)""", campo):
            return "un campo ya escrito con None"
    return "un campo ya escrito con None" if re.search(r"(?i:<textarea\b)[^>]*>\s*None\s*</", limpio) else ""


MENU_CON_NIVELES = re.compile(r"(?i)<(?:nav|h[1-6]|summary|details)\b|dropdown|sub-?menu|breadcrumb|pagination")
MARCA_DEL_SITIO = re.compile(r"""(?i)\bclass\s*=\s*["'][^"']*(?<![a-z])(?:marca|brand|logo)(?![a-z])""")
GENERICAS = frozenset({"nuevo", "nueva", "ver", "editar", "agregar", "añadir", "crear", "lista", "listado", "todos", "todas",
                       "historial", "reporte", "configuración", "ver todos", "ver todas", "ver más", "más", "volver"})


def _entradas_de_menu_repetidas(texto: str) -> list[list[str]]:
    """[texto, dirección, dirección...] de las entradas con el mismo nombre dentro de un mismo <nav> sin niveles."""
    salida = []
    limpio = re.sub(r"(?is)<!--.*?-->|<(script|template)\b.*?</\1\s*>", " ", texto)
    for atributos, cuerpo in re.findall(r"(?is)<nav\b([^>]*)>(.*?)</nav\s*>", limpio):
        if MENU_CON_NIVELES.search(atributos) or MENU_CON_NIVELES.search(cuerpo) or len(re.findall(r"(?i)<[uo]l\b", cuerpo)) > 1:
            continue  # con secciones, el mismo nombre en dos de ellas no confunde
        entradas: dict[str, list[str]] = {}
        for atributos, dentro in re.findall(r"(?is)<a\b([^>]*)>(.*?)</a\s*>", cuerpo):
            href = re.search(r"""(?i)\shref\s*=\s*["']([^"'#]+)""", atributos)
            # el nombre del negocio arriba del menú (la marca, que lleva al inicio) no es una entrada de él
            if not href or href[1] == "/" or MARCA_DEL_SITIO.search(atributos):
                continue
            etiqueta = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", dentro)).split())
            if len(re.findall(r"[^\W\d_]", etiqueta)) >= 3 and etiqueta.lower() not in GENERICAS:
                entradas.setdefault(etiqueta.lower(), [etiqueta]).append(href[1])
        salida += [e for e in entradas.values() if len(e) > 2]
    return salida


def _visible(texto: str) -> str:
    sin = re.sub(r"(?is)<head\b.*?</head>|<!--.*?-->|<(?:script|style)\b.*?</(?:script|style)>", " ", texto)
    return " ".join(re.sub(r"<[^>]+>", " ", sin).split())


def _es_alta(form: dict, accion: str | None) -> bool:
    """Un formulario POST que da de alta algo: ni id en la acción ni campo oculto de id (los de editar), ni archivos."""
    if accion is None or form["metodo"] != "post" or re.search(r"/\d", accion) or LOGIN_RUTA.search(accion):
        return False  # (no _es_entrar: un alta de usuario con usuario, clave y rol también tiene tres campos y una contraseña)
    return not any(c["tipo"] == "file" or (c["tipo"] == "hidden" and c.get("value") and re.fullmatch(
        r"(?i)id|\w*_id|uid|pk", c.get("name") or "") is not None) for c in form["campos"])


def _rol_de_empleado(campo: dict) -> str | None:
    """El rol con el que se da de alta al empleado de la prueba: uno que se llame empleado, vendedor... y, si ninguno se llama así (recepcion,
    veterinario: la veterinaria del usuario, 4.13.8, se saltaba la prueba), el primero que no sea de jefe. Nunca el «elige un rol» ni uno desactivado."""
    candidatos = []
    for o in campo["opciones"]:
        valor = o["texto"].strip() if o["valor"] is None else o["valor"]
        etiqueta = f"{valor} {o['texto']}"
        if not o["desactivada"] and valor.strip() and not ROL_JEFE.search(etiqueta) and not ROL_ELIGE.search(etiqueta):
            candidatos.append((valor, etiqueta))
    return next((v for v, e in candidatos if ROL_EMPLEADO.search(e)), candidatos[0][0] if candidatos else None)


def _empleado(r: _Recorrido, limite: float) -> dict | None:
    """Con la sesión del administrador: da de alta un producto con costo 7.77 y un usuario con rol de empleado desde los formularios
    de la propia web, entra como ese empleado y lee (solo GET) lo que abrió el administrador. None si no se puede completar.
    {"usuario", "entro", "producto", "costo": [rutas donde el empleado ve 7.77], "abre": [páginas de gestión que ve igual que el admin]}"""
    paginas = []
    for ruta in r.orden[:MAX_PAGINAS]:
        if time.time() >= limite:
            r.sin_empleado = "sin tiempo para releer las páginas"
            return None
        estado, final, texto = r.pedir(ruta)
        if estado < 400:
            paginas.append((ruta, final, r._leer(texto)))
    usuario = producto = None
    for _, final, pagina in paginas:
        for form in pagina.formularios:
            accion = r.dentro(form["accion"] or final, final)
            if not _es_alta(form, accion):
                continue
            nombres = [c.get("name") or "" for c in form["campos"]]
            con_clave = any(c["tipo"] == "password" for c in form["campos"])
            if usuario is None and con_clave and any(CAMPO_ROL.search(n) for n in nombres):
                usuario = (accion, form, final)
            elif producto is None and not con_clave and any(CAMPO_COSTO.search(n) for n in nombres):
                producto = (accion, form, final)
    if usuario is None:
        r.sin_empleado = "ninguna página tiene un formulario de alta de usuarios con contraseña y rol"
        return None
    accion, form, pantalla = usuario
    campos = {c["name"]: c for c in form["campos"] if c.get("name")}
    datos = _rellenar(form, r.hoy)
    if datos is None:
        r.sin_empleado = "el formulario de alta de usuarios tiene un campo obligatorio que no se puede rellenar"
        return None
    # Sin otro campo de usuario ni de correo, `nombre` («Nombre de usuario») es con lo que se entra: el recorrido lo creaba como «Empleado Aura»
    # y luego entraba como «empleado_aura» (m4153c_neg1, m4141_neg1, m4153_neg3, m4153b_neg1: la prueba del empleado no corría).
    nombre_es_usuario = not any(c.get("tipo") == "email" or (c.get("tipo") == "text" and re.search(
        r"user|usuario|login|cuenta|mail|correo", (c.get("name") or "").lower())) for c in form["campos"])
    nuevo, con_rol = [], False
    for nombre, valor in datos:
        c, n = campos.get(nombre, {}), nombre.lower()
        if c.get("tipo") == "password":
            valor = EMPLEADO_CLAVE
        elif c.get("tipo") == "select" and CAMPO_ROL.search(n):
            valor, con_rol = _rol_de_empleado(c), True
            if valor is None:
                r.sin_empleado = "el campo de rol no tiene una opción de empleado (solo admin o similares)"
                return None
        elif c.get("tipo") == "text" and CAMPO_ROL.search(n):
            valor, con_rol = "empleado", True
        elif c.get("tipo") == "radio" and CAMPO_ROL.search(n):
            r.sin_empleado = "el rol es un grupo de botones de radio"
            return None
        elif c.get("tipo") == "email" or re.search(r"mail|correo", n):
            valor = f"{EMPLEADO_USUARIO}@example.com"
        elif c.get("tipo") == "text" and re.search(r"user|usuario|login|cuenta", n):
            valor = EMPLEADO_USUARIO
        elif c.get("tipo") == "text" and re.search(r"nombre|name", n):
            valor = EMPLEADO_USUARIO if nombre_es_usuario else "Empleado Aura"
        elif valor == "Prueba":
            valor = "Aura"
        nuevo.append((nombre, valor))
    if not con_rol:
        r.sin_empleado = "el formulario de usuarios no tiene un campo de rol que se pueda rellenar"
        return None
    producto_ok = False
    if producto is not None:
        paccion, pform, pantalla_producto = producto
        pcampos = {c["name"]: c for c in pform["campos"] if c.get("name")}
        pdatos = _rellenar(pform, r.hoy)
        if pdatos is not None:
            ajustados = []
            for nombre, valor in pdatos:
                if pcampos.get(nombre, {}).get("tipo") in ("number", "text"):
                    valor = COSTO_PRUEBA if CAMPO_COSTO.search(nombre) else VENTA_PRUEBA if CAMPO_VENTA.search(nombre) else valor
                if valor == "Prueba":  # el recorrido de después crea el suyo con «Prueba»: si choca (código único), da un 500 falso
                    valor = "Producto Aura"
                ajustados.append((nombre, valor))
            estado, _, _ = r.pedir(paccion, ajustados, "post", desde=pantalla_producto)
            producto_ok = estado < 400
    estado, _, _ = r.pedir(accion, nuevo, "post", desde=pantalla)
    if estado >= 400:
        r.sin_empleado = f"el alta del empleado respondió {estado} (CSRF, permiso o validación)"
        return None
    e = _Recorrido(r.base, r.log, [(EMPLEADO_USUARIO, EMPLEADO_CLAVE), (f"{EMPLEADO_USUARIO}@example.com", EMPLEADO_CLAVE)])
    estado, final, texto = e.pedir(r.entrar_ruta)
    entrar = next((f for f in e._leer(texto).formularios if _es_entrar(f)), None)
    if entrar is None:
        r.sin_empleado = "la pantalla de entrar no se vuelve a ver con una sesión nueva"
        return None
    e.entrar(e.dentro(final, final) or r.entrar_ruta, entrar)  # con una pantalla de entrar nueva: su CSRF es el de esta sesión
    resultado = {"usuario": EMPLEADO_USUARIO, "entro": bool(e.usuario), "producto": producto_ok, "costo": [], "abre": [],
                 "error": [], "ajenas": [], "cerradas": [], "fase2": False}
    if not e.usuario:
        return resultado
    del_admin = {p[0]: (r.dentro(p[1], p[1]) or "").split("?")[0] for p in paginas}  # dónde acaba cada página para el administrador
    rutas = list(dict.fromkeys(["/", *[p[0] for p in paginas], *API_HABITUAL]))
    for ruta in rutas[:MAX_PAGINAS + len(API_HABITUAL)]:
        if time.time() >= limite:
            break
        estado, final, texto = e.pedir(ruta)
        destino = (e.dentro(final, final) or "").split("?")[0]
        if estado >= 500 and ruta in del_admin:  # un 500 solo del empleado, confirmado, donde el administrador la abre bien
            if e.pedir(ruta)[0] >= 500 and 0 < r.pedir(ruta)[0] < 400:
                resultado["error"].append(ruta)
            continue
        camino = ruta.split("?")[0]
        if ruta != "/" and ruta in del_admin and del_admin[ruta] == camino and (
                estado in (401, 403) or (estado < 400 and destino and destino != camino and not LOGIN_RUTA.search(destino))):
            resultado["cerradas"].append(ruta)  # cerrada al empleado por su rol: el canario de la segunda lectura
        if estado >= 400 or estado == 0 or destino == r.entrar_ruta.split("?")[0] or LOGIN_RUTA.search(destino):
            continue  # lo mandó a entrar (no con _es_entrar: un alta de usuarios con clave y rol lo parece)
        if MARCA_COSTO.search(texto):
            resultado["costo"].append(ruta)
        camino = ruta.split("?")[0]
        if GESTION.search(camino) and destino == camino:
            suyo = _visible(texto)
            if SIN_PERMISO.search(suyo):
                continue  # la página dice que no tiene permiso: cerrada con un 200
            cuerpo = _visible(SIN_MENU.sub(" ", texto))  # sin menús: un enlace «Reportes» o «Ganancias» lo ve todo el mundo
            con_clave = any(c["tipo"] == "password" for f in e._leer(texto).formularios for c in f["campos"])
            if GANANCIAS.search(cuerpo):
                resultado["abre"].append({"ruta": ruta, "motivo": "ganancias"})
            elif con_clave and any(CAMPO_ROL.search(c.get("name") or "") for f in e._leer(texto).formularios for c in f["campos"]):
                resultado["abre"].append({"ruta": ruta, "motivo": "alta de usuarios"})
            else:
                ajeno = _visible(r.pedir(ruta)[2])
                parecido = difflib.SequenceMatcher(None, ajeno[:3000], suyo[:3000]).ratio() if len(suyo) >= 80 else 0.0
                if parecido >= PARECIDO:
                    resultado["abre"].append({"ruta": ruta, "motivo": "igual", "parecido": round(parecido, 2)})
    return resultado


def _anotar_vendedores(emp: dict, ruta: str, texto: str) -> None:
    """Si la página del empleado tiene una tabla de ventas con vendedores que no son él (no ha vendido nada), la apunta en emp["ajenas"]."""
    otros = _vendedores_ajenos(texto)
    if otros and not any(a["ruta"] == ruta and a["motivo"] == "vendedor" for a in emp["ajenas"]):
        emp["ajenas"].append({"ruta": ruta, "motivo": "vendedor", "vendedores": otros[:3]})
    tabla = _ventas_en_tabla(texto)
    if tabla and not any(a["ruta"] == ruta and a["motivo"] == "tabla" for a in emp["ajenas"]):
        emp["ajenas"].append({"ruta": ruta, "motivo": "tabla", "filas": tabla[0], "importe": tabla[1]})


def _empleado_despues(r: _Recorrido, previo: _Recorrido, emp: dict | None, limite: float) -> None:
    """Segunda lectura, DESPUÉS del recorrido de siempre (que ya vendió con los formularios de la web): el empleado vuelve a entrar y
    abre lo que el administrador abrió. Un 500 solo suyo, o las ventas y facturas de otros (él no ha vendido nada), se anotan en emp.
    Solo si sigue siendo empleado: ese recorrido edita usuarios y puede haberlo hecho administrador; el canario son las páginas que en
    la primera lectura se le cerraron, que tienen que seguir cerradas (si no hubo ninguna, no hay forma de saberlo y no se mira)."""
    if not emp or not emp.get("entro") or not emp.get("cerradas") or not previo.entrar_ruta:
        return
    accesos = [(u, c) for c in (EMPLEADO_CLAVE, "Prueba1234!") for u in (EMPLEADO_USUARIO, f"{EMPLEADO_USUARIO}@example.com")]
    e = _Recorrido(r.base, r.log, accesos)
    estado, final, texto = e.pedir(previo.entrar_ruta)
    entrar = next((f for f in e._leer(texto).formularios if _es_entrar(f)), None)
    if entrar is None:
        return
    e.entrar(e.dentro(final, final) or previo.entrar_ruta, entrar)
    if not e.usuario:
        return
    for ruta in emp["cerradas"]:
        estado, final, _ = e.pedir(ruta)
        if estado < 400 and (e.dentro(final, final) or "").split("?")[0] == ruta.split("?")[0]:
            return  # una página que le estaba cerrada se le abre: el recorrido pudo ascenderlo, no se le culpa a la web
    emp["fase2"] = True
    rutas = list(dict.fromkeys(r.orden))[:30]
    # Las ventas que armó el navegador con JavaScript no están en lo que abrió el recorrido: se buscan en los enlaces de sus listas.
    for lista in [x for x in rutas if VENTAS_RUTA.search(x.split("?")[0]) and not CON_ID.search(x.split("?")[0])][:3]:
        estado_a, final_a, texto_a = r.pedir(lista)
        if not 0 < estado_a < 400:
            continue
        for href in r._leer(texto_a).enlaces:
            nueva = r.dentro(href, final_a)
            if (nueva and len(rutas) < 36 and nueva not in rutas and VENTAS_RUTA.search(nueva.split("?")[0])
                    and CON_ID.search(nueva.split("?")[0])):
                rutas.append(nueva)
    for ruta in rutas:
        if time.time() >= limite:
            break
        camino = ruta.split("?")[0]
        estado, final, texto = e.pedir(ruta)
        if estado >= 500:
            if e.pedir(ruta)[0] >= 500 and 0 < r.pedir(ruta)[0] < 400 and ruta not in emp["error"]:
                emp["error"].append(ruta)
            continue
        destino = (e.dentro(final, final) or "").split("?")[0]
        if estado < 400 and destino == camino:
            _anotar_vendedores(emp, ruta, texto)
        if estado >= 400 or destino != camino or not VENTAS_RUTA.search(camino):
            continue
        estado_a, _, ajeno = r.pedir(ruta)
        if not 0 < estado_a < 400:
            continue  # el administrador ya no la abre: nada con qué comparar
        suyo = _visible(texto)
        if CON_ID.search(camino):
            parecido = difflib.SequenceMatcher(None, _visible(ajeno)[:3000], suyo[:3000]).ratio() if len(suyo) >= 80 else 0.0
            if parecido >= PARECIDO:
                emp["ajenas"].append({"ruta": ruta, "motivo": "detalle", "parecido": round(parecido, 2)})
        elif any(CON_ID.search(h) and VENTAS_RUTA.search(h.split("?")[0]) for h in e._leer(texto).enlaces):
            emp["ajenas"].append({"ruta": ruta, "motivo": "filas"})
    if "/" not in rutas and time.time() < limite:  # el panel de inicio: «Últimas ventas» de todos aunque /ventas ya filtre (ferretería 18)
        estado, final, texto = e.pedir("/")
        if estado < 400 and (e.dentro(final, final) or "").split("?")[0] == "/":
            _anotar_vendedores(emp, "/", texto)
    otras = {a["ruta"] for a in emp["ajenas"] if a["motivo"] != "tabla"}  # una ruta ya avisada por «filas», «detalle» o «vendedor» no se repite
    emp["ajenas"] = [a for a in emp["ajenas"] if a["motivo"] != "tabla" or a["ruta"] not in otras]


def _informes_y_facturas(r: _Recorrido, limite: float) -> dict:
    """Con la sesión del administrador y cuando ya hay ventas: ¿el informe por defecto enseña todo en 0 aunque hay ventas?, ¿la lista de
    facturas está vacía aunque hay ventas (se creó y no se guardó)? Solo con una venta con importe visible en la lista de ventas."""
    res: dict = {"ventas": None, "informe_cero": [], "facturas_vacias": [], "paginas_informe": 0, "paginas_facturas": 0}
    if not r.usuario or not ES_ADMIN.match(r.usuario):
        return res

    def leer(ruta: str) -> str | None:
        estado, final, texto = r.pedir(ruta)
        if not 0 < estado < 400 or (r.dentro(final, final) or "").split("?")[0] != ruta.split("?")[0]:
            return None
        return texto

    def importes(texto: str) -> list[str]:
        return IMPORTE.findall(_visible(SIN_MENU.sub(" ", texto)))

    sin_id = [x for x in dict.fromkeys(r.orden) if not CON_ID.search(x.split("?")[0])]
    crudo = ""
    for lista in [x for x in sin_id if VENTAS_RUTA.search(x.split("?")[0]) and not FACTURA_RUTA.search(x.split("?")[0])
                  and not FORMULARIO_RUTA.search(x.split("?")[0])][:3]:
        texto = leer(lista)
        if texto is None:
            continue
        crudo += texto
        positivos = [m for m in importes(texto) if re.search(r"[1-9]", m)]
        # Una venta de verdad: la lista tiene filas con enlace a su detalle (no el formulario de «nueva venta», que enseña precios).
        con_filas = any(CON_ID.search(h) and VENTAS_RUTA.search(h.split("?")[0]) for h in r._leer(texto).enlaces)
        if positivos and con_filas and res["ventas"] is None:
            res["ventas"] = (lista, positivos[0])
    if res["ventas"] is None or time.time() >= limite:
        return res
    for ruta in [x for x in sin_id if INFORME_RUTA.search(x.split("?")[0]) and not VENTAS_RUTA.search(x.split("?")[0])][:3]:
        texto = leer(ruta)
        if texto is None:
            continue
        cifras = importes(texto)
        res["paginas_informe"] += 1
        if len(cifras) >= 2 and not any(re.search(r"[1-9]", m) for m in cifras):
            res["informe_cero"].append(ruta)
    for ruta in [x for x in sin_id if FACTURA_RUTA.search(x.split("?")[0])][:2]:
        texto = leer(ruta)
        if texto is None:
            continue
        res["paginas_facturas"] += 1
        cuerpo = _visible(SIN_MENU.sub(" ", texto))
        con_filas = (any(CON_ID.search(h) for h in r._leer(texto).enlaces) or NUM_FACTURA.search(cuerpo)
                     or any(re.search(r"[1-9]", m) for m in importes(texto)))
        if not con_filas and not GENERAR_FACTURA.search(crudo + texto):
            res["facturas_vacias"].append(ruta)
    return res


# Webs que entran con JavaScript (fetch, campos sin name): se usan con un navegador oculto. Cada elemento visible que
# interesa se marca con data-aura-i para poder pulsarlo o rellenarlo después.
LISTAR = r"""(tipo) => {
  const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length) && getComputedStyle(e).visibility !== 'hidden';
  let n = Number(document.body.dataset.auraN || 0);
  // m4323: un «+ Agregar producto» que clona la fila copia también data-aura-i: dos elementos con la misma marca y Playwright
  // falla con «strict mode violation» al rellenar. La primera del documento conserva la suya; la copia recibe una nueva.
  const vistas = new Set();
  const marca = e => {
    if (!e.dataset.auraI || vistas.has(e.dataset.auraI)) e.dataset.auraI = String(++n);
    vistas.add(e.dataset.auraI);
    return e.dataset.auraI;
  };
  const texto = e => (e.innerText || e.value || e.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 40);
  let r;
  if (tipo === 'menu') {
    r = [...document.querySelectorAll('nav a, nav button, aside a, aside button, .sidebar a, .sidebar button, .nav-link, ' +
          '[data-section], [data-page], [data-view], [data-tab], [role=tab]')].filter(vis).map(e => ({i: marca(e), texto: texto(e)}));
  } else if (tipo === 'botones') {
    r = [...document.querySelectorAll('button, a.btn, input[type=submit], input[type=button]')].filter(vis)
          .map(e => ({i: marca(e), texto: texto(e), submit: e.type === 'submit', suelto: !e.form}));
  } else {
    r = [...document.querySelectorAll('input, select, textarea')].filter(vis)
          .filter(e => !['hidden', 'submit', 'button', 'image', 'reset', 'file', 'search'].includes(e.type))
          .map(e => ({i: marca(e), tipo: e.tagName === 'SELECT' ? 'select' : e.tagName === 'TEXTAREA' ? 'textarea' : (e.type || 'text'),
                      name: e.name || e.id || e.placeholder || '', clase: String(e.className || ''),
                      value: e.value || '', min: e.min || '', max: e.max || '',
                      opciones: e.tagName === 'SELECT' ? [...e.options].map(o => ({valor: o.value, texto: o.text, desactivada: o.disabled})) : []}));
  }
  document.body.dataset.auraN = String(n);
  return r;
}"""
# [¿cargó otra página?, texto que se ve fuera del menú]. Lo oculto no cuenta: en una web de una sola página, cada sección
# es un bloque que se enseña o se oculta. Una entrega llamaba desde el menú a secciones que no existían en la página: al
# pulsar «Productos» no cambiaba nada.
PANTALLA = r"""() => {
  const zona = document.querySelector('main, [role=main]') || document.body;
  let t = zona.innerText || '';
  if (zona === document.body)
    for (const e of document.querySelectorAll('nav, aside, header, .sidebar')) if (e.innerText) t = t.split(e.innerText).join('');
  const otra = window.__auraMarca !== 1;
  window.__auraMarca = 1;
  return [otra, t.replace(/\s+/g, ' ').trim().slice(0, 4000)];
}"""
# Hay una contraseña en la página, ninguna se ve y no se ve nada con lo que seguir (ni enlace, ni botón, ni campo, ni texto):
# la pantalla sale en blanco. Devuelve quién la oculta [etiqueta, id, clases, cómo]; None si algo se ve o no hay contraseña.
# Una entrega tenía <div class="page active"> y su CSS no daba display a .page.active: todo el formulario iba dentro de un
# bloque con display:none.
ENTRAR_OCULTO = r"""() => {
  const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length) && getComputedStyle(e).visibility !== 'hidden';
  const claves = [...document.querySelectorAll('input[type=password]')];
  if (!claves.length || claves.some(vis)) return null;
  if ([...document.querySelectorAll('a[href], button, input, select, textarea, [role=button]')].some(vis)) return null;
  if ((document.body.innerText || '').replace(/\s+/g, ' ').trim().length >= 20) return null;
  for (let e = claves[0]; e && e !== document.documentElement; e = e.parentElement) {
    const c = getComputedStyle(e);
    if (c.display === 'none' || c.visibility === 'hidden')
      return [e.tagName.toLowerCase(), e.id, String(e.className || ''), c.display === 'none' ? 'display:none' : 'visibility:hidden'];
  }
  return ['input', '', '', 'sin tamaño'];
}"""
BOTON_ENTRAR = re.compile(r"(?i)entrar|ingresar|acceder|iniciar|login|log in|sign in|continuar")
GUARDAR = re.compile(r"(?i)guardar|crear|registrar|finalizar|aceptar|agregar|añadir|enviar|confirmar|grabar|vender|cobrar")
BUSCADOR = re.compile(r"(?i)buscar|search|filtr")


def _con_navegador(base: str, log: Path, accesos: list[tuple[str, str]], abrir, limite: float) -> dict | None:
    """Entra, pulsa cada sección del menú, rellena y guarda el formulario de «Nuevo» de cada una, y da otra vuelta por
    las secciones. Errores: respuestas 500 del servidor (con su traza). None si no hay navegador."""
    from playwright.sync_api import sync_playwright

    r = {"errores": [], "avisos_js": [], "usuario": None, "sin_entrar": False, "secciones": 0, "formularios": 0,
         "menu_quieto": [], "nuevo_sin_campos": [], "registro": False, "otro_puerto": None, "clave_a_la_vista": False, "cambio_clave": False,
         "login_invisible": None, "sin_autorizacion": [], "cortado": ""}
    hoy, malas, js, desde, fallidas = date.today().isoformat(), [], [], [log.stat().st_size], []
    puerto = urllib.parse.urlsplit(base).port
    # Respuestas 401 (o 403 al administrador) a las lecturas que hace la pantalla con fetch desde que se pulsa «entrar»:
    # una entrega mandaba sus peticiones sin la cabecera Authorization y la API las rechazaba, con listas y panel vacíos.
    # Si ese intento de entrar no vale, se descartan: comprobar la sesión da 401 con normalidad.
    intento: dict = {"usuario": None, "vistas": []}

    def respuesta(resp) -> None:
        if resp.status >= 500:
            malas.append((resp.request.method, resp.url, resp.status))
        elif (resp.status in (401, 403) and intento["usuario"] and resp.request.method == "GET"
              and resp.request.resource_type in ("fetch", "xhr")
              and (resp.status == 401 or ES_ADMIN.match(intento["usuario"]))):
            intento["vistas"].append((resp.status, urllib.parse.urlsplit(resp.url).path))
    with sync_playwright() as p:
        nav = abrir(p)
        if nav is None:
            return None
        try:
            pag = nav.new_context(accept_downloads=False, viewport={"width": 1280, "height": 900}).new_page()
            pag.on("dialog", lambda d: d.dismiss())  # confirm() -> Cancelar: nunca confirma un borrado
            pag.on("response", respuesta)
            pag.on("pageerror", lambda e: js.append(str(e)[:160]))
            pag.on("requestfailed", lambda req: fallidas.append(req.url))

            def esperar():
                try:
                    pag.wait_for_load_state("networkidle", timeout=4000)
                except Exception:
                    pass
                pag.wait_for_timeout(200)

            def mirar(que: str, datos: str = "") -> None:
                with open(log, "rb") as f:
                    f.seek(desde[0])
                    traza = _traza(f.read().decode("utf-8", "replace"))
                desde[0] = log.stat().st_size
                for metodo, url, estado in malas:
                    error = {"que": f"{que} ({metodo} {url[len(base) - 1:] if url.startswith(base) else url})",
                             "estado": estado, "traza": traza, "datos": datos}
                    if not any(e["que"] == error["que"] and e["traza"] == traza for e in r["errores"]):
                        r["errores"].append(error)
                malas.clear()
                mal_pintado.ver(pag, que, r)
                r["avisos_js"] += [e for e in js if e not in r["avisos_js"]]
                js.clear()

            def clic(i: str) -> bool:
                try:
                    pag.locator(f"[data-aura-i='{i}']").first.click(timeout=3000)
                    return True
                except Exception:
                    return False

            def visible_clave() -> bool:
                return pag.locator("input[type=password]:visible").count() > 0

            def entrar_visible() -> bool:
                """Después de entrar: ¿sigue a la vista la pantalla de entrar? Una pantalla de «cambia tu contraseña» (primer
                acceso obligado) también tiene campos de contraseña, pero con 2 o más y sin campo de usuario: es haber entrado."""
                claves = pag.locator("input[type=password]:visible").count()
                if claves < 2:
                    return claves > 0
                return pag.locator("input[type=text]:visible, input[type=email]:visible").count() > 0

            def pantalla() -> list:
                try:
                    return pag.evaluate(PANTALLA)
                except Exception:  # cargando otra página
                    return [True, ""]

            pag.goto(base, wait_until="domcontentloaded", timeout=15000)
            esperar()
            mirar("abrir /")
            if not visible_clave():
                try:
                    r["login_invisible"] = pag.evaluate(ENTRAR_OCULTO)
                except Exception:  # cargando otra página
                    pass
            if visible_clave():
                r["registro"] = bool(REGISTRO.search(pag.content()))
                menu_antes = len(_listar(pag, "menu"))
                for usuario, clave in accesos[:12]:
                    campos = _listar(pag, "campos")
                    quien = next((c for c in campos if c["tipo"] in ("text", "email")), None)
                    secreto = next((c for c in campos if c["tipo"] == "password"), None)
                    if not (quien and secreto) or time.time() > limite:
                        break
                    pag.locator(f"[data-aura-i='{quien['i']}']").fill(usuario)
                    pag.locator(f"[data-aura-i='{secreto['i']}']").fill(clave)
                    intento["usuario"] = usuario
                    intento["vistas"].clear()
                    botones = _listar(pag, "botones")
                    boton = (next((b for b in botones if BOTON_ENTRAR.search(b["texto"])), None)
                             or next((b for b in botones if b["submit"]), None))
                    if not (boton and clic(boton["i"])):
                        pag.locator(f"[data-aura-i='{secreto['i']}']").press("Enter")
                    esperar()
                    errores = len(r["errores"])
                    mirar(f"entrar como {usuario}")
                    if len(r["errores"]) > errores:
                        break  # entrar da un 500: ese error ya lo dice todo
                    # Una entrega dejaba a la vista la pantalla de entrar (su CSS ganaba a .hidden) y la app salía debajo.
                    sigue = entrar_visible()
                    debajo = sigue and len(_listar(pag, "menu")) >= menu_antes + 3
                    if not sigue or debajo:
                        r["usuario"], r["clave_a_la_vista"] = usuario, debajo
                        r["cambio_clave"] = not sigue and visible_clave()
                        break
                    intento["usuario"] = None  # este intento no valió: lo que respondió la API ya no cuenta
                # La página llamaba a la API en http://127.0.0.1:5000 fijo y aquí la web escucha en otro puerto.
                r["otro_puerto"] = next((u for u in fallidas if re.match(r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0)", u)
                                         and urllib.parse.urlsplit(u).port != puerto), None)
                r["sin_entrar"] = r["usuario"] is None and not r["errores"]
            hechas, pulsadas, quietas, menu_entero = set(), 0, [], []
            for vuelta in range(2):  # la segunda vuelta ve las secciones ya con los datos creados
                textos = list(dict.fromkeys(m["texto"] for m in _listar(pag, "menu")
                                            if m["texto"] and not NO_TOCAR.search(m["texto"])))[:15]
                menu_entero += [t for t in textos if t not in menu_entero]
                for texto in textos:
                    menu = next((m for m in _listar(pag, "menu") if m["texto"] == texto), None)
                    antes = pantalla()
                    if time.time() > limite or not menu or not clic(menu["i"]):
                        continue
                    esperar()
                    despues = pantalla()
                    if vuelta == 0:
                        pulsadas += 1
                        if not despues[0] and despues[1] == antes[1]:
                            quietas.append(texto)
                    r["secciones"] += 1
                    mirar(f"abrir «{texto}»")
                    if texto in hechas:
                        continue
                    hechas.add(texto)
                    nuevo = next((b for b in _listar(pag, "botones")
                                  if ABRIR_FORM.search(b["texto"]) and not NO_TOCAR.search(b["texto"])), None)
                    if nuevo and clic(nuevo["i"]):
                        esperar()
                        if not any(not BUSCADOR.search(c["name"]) for c in _listar(pag, "campos")):
                            r["nuevo_sin_campos"].append({"texto": nuevo["texto"], "seccion": texto, "js": js[:1]})
                    datos = []
                    for c in _listar(pag, "campos"):
                        valor = None if BUSCADOR.search(c["name"]) else valor_de_campo(c, hoy)
                        if valor is None:
                            continue
                        campo = pag.locator(f"[data-aura-i='{c['i']}']")
                        try:
                            if c["tipo"] == "select":
                                campo.select_option(value=valor, timeout=2000)
                            elif c["tipo"] in ("checkbox", "radio"):
                                campo.check(timeout=2000)
                            else:
                                campo.fill(valor, timeout=2000)
                            datos.append(f"{c['name']}={valor}")
                        except Exception:
                            continue
                    guardar = [b for b in _listar(pag, "botones")
                               if GUARDAR.search(b["texto"]) and not NO_TOCAR.search(b["texto"])]
                    if datos and guardar and clic(guardar[-1]["i"]):  # el del formulario, que va detrás del de abrirlo
                        esperar()
                        r["formularios"] += 1
                        mirar(f"guardar el formulario de «{texto}»", ", ".join(datos[:8]))
                    pag.keyboard.press("Escape")
                if vuelta == 0 and len(quietas) >= 3 and 2 * len(quietas) >= pulsadas:
                    r["menu_quieto"] = quietas  # la sección en la que ya se estaba tampoco cambia: va en la lista
            # Se acababa el tiempo y las secciones que faltaban no se abrían, callado: «0 errores» con dos en 500 (m4320).
            if time.time() > limite:
                r["sin_tiempo"] = [t for t in menu_entero if t not in hechas]
            if r["usuario"]:
                vistas = list(dict.fromkeys(intento["vistas"]))  # una por ruta y estado, en el orden en que salieron
                r["sin_autorizacion"] = [{"estado": estado, "ruta": ruta, "usuario": r["usuario"]} for estado, ruta in vistas]
        except Exception as exc:  # una web rara no debe tirar la verificación: se queda lo visto y se dice que se cortó
            r["cortado"], r["sin_entrar"] = type(exc).__name__, False
        finally:
            nav.close()
    return r


def _esperar(pag) -> None:
    try:
        pag.wait_for_load_state("networkidle", timeout=4000)
    except Exception:
        pass
    pag.wait_for_timeout(200)


def _listar(pag, tipo: str) -> list[dict]:
    """LISTAR aguanta que la página cambie justo entonces (un menú que navega tarde): sin esto se perdía todo lo verificado (m4311)."""
    try:
        return pag.evaluate(LISTAR, tipo)
    except Exception:
        _esperar(pag)
        return pag.evaluate(LISTAR, tipo)


def _clic(pag, i: str) -> bool:
    try:
        pag.locator(f"[data-aura-i='{i}']").first.click(timeout=3000)
        return True
    except Exception:
        return False


def entrar_con_navegador(pag, base: str, usuario: str | None, clave: str | None) -> None:
    """Abre la web y, si pide contraseña, entra con el usuario dado."""
    pag.goto(base, wait_until="domcontentloaded", timeout=15000)
    _esperar(pag)
    if usuario is not None and pag.locator("input[type=password]:visible").count() > 0:
        campos = _listar(pag, "campos")
        quien = next((c for c in campos if c["tipo"] in ("text", "email")), None)
        secreto = next((c for c in campos if c["tipo"] == "password"), None)
        if quien and secreto:
            pag.locator(f"[data-aura-i='{quien['i']}']").fill(usuario)
            pag.locator(f"[data-aura-i='{secreto['i']}']").fill(clave or "")
            botones = _listar(pag, "botones")
            boton = (next((b for b in botones if BOTON_ENTRAR.search(b["texto"])), None)
                     or next((b for b in botones if b["submit"]), None))
            if not (boton and _clic(pag, boton["i"])):
                pag.locator(f"[data-aura-i='{secreto['i']}']").press("Enter")
            _esperar(pag)


def _lineas_con_navegador(base: str, log: Path, usuario: str | None, clave: str | None, abrir, limite: float,
                          paginas: list[str]) -> dict | None:
    """Hace lo que el recorrido sin JavaScript no puede: en cada página cuyo formulario añade líneas con un botón, entra,
    lo pulsa, elige un producto y una cantidad, guarda y mira si el servidor da 500, deja una traza o la página enseña un
    error de programa. None si no hay navegador."""
    from playwright.sync_api import sync_playwright

    r = {"errores": [], "guardados": 0}
    hoy, malas, desde = date.today().isoformat(), [], log.stat().st_size
    with sync_playwright() as p:
        nav = abrir(p)
        if nav is None:
            return None
        try:
            pag = nav.new_context(accept_downloads=False, viewport={"width": 1280, "height": 900}).new_page()
            pag.on("dialog", lambda d: d.dismiss())
            pag.on("response", lambda resp: malas.append((resp.request.method, resp.url, resp.status))
                   if resp.status >= 500 else None)

            def esperar():
                _esperar(pag)

            def clic(i: str) -> bool:
                return _clic(pag, i)

            entrar_con_navegador(pag, base, usuario, clave)
            for ruta in paginas:
                if time.time() > limite:
                    break
                pag.goto(urllib.parse.urljoin(base, ruta), wait_until="domcontentloaded", timeout=15000)
                esperar()
                anadir = next((b for b in _listar(pag, "botones") if AGREGAR_FILA.search(b["texto"])), None)
                if not (anadir and clic(anadir["i"])):
                    continue
                esperar()
                datos = []
                for c in _listar(pag, "campos"):
                    if c["tipo"] == "select":  # una línea con un producto sin stock no es lo que hace quien vende
                        c = {**c, "opciones": [o for o in c["opciones"] if not SIN_STOCK.search(o["texto"])]}
                    valor = None if BUSCADOR.search(c["name"]) else valor_de_campo(c, hoy)
                    if valor is None:
                        continue
                    campo = pag.locator(f"[data-aura-i='{c['i']}']")
                    try:
                        if c["tipo"] == "select":
                            campo.select_option(value=valor, timeout=2000)
                        elif c["tipo"] in ("checkbox", "radio"):
                            campo.check(timeout=2000)
                        else:
                            campo.fill(valor, timeout=2000)
                        datos.append(f"{c['name']}={valor}")
                    except Exception:
                        continue
                botones = _listar(pag, "botones")
                guardar = (next((b for b in botones if b["submit"] and not NO_TOCAR.search(b["texto"])), None)
                           or next((b for b in reversed(botones) if GUARDAR.search(b["texto"]) and not NO_TOCAR.search(b["texto"])
                                    and not AGREGAR_FILA.search(b["texto"])), None))
                if not (datos and guardar):
                    continue
                malas.clear()
                desde = log.stat().st_size
                if not clic(guardar["i"]):
                    continue
                esperar()
                r["guardados"] += 1
                with open(log, "rb") as f:
                    f.seek(desde)
                    traza = _traza(f.read().decode("utf-8", "replace"))
                try:
                    visible = pag.inner_text("body", timeout=3000)
                except Exception:
                    visible = ""
                fallo_visible = ERROR_DE_PROGRAMA.search(visible)
                que = f"guardar el formulario de {ruta} (tras «{anadir['texto']}»)"
                if malas or traza or fallo_visible:
                    estado = malas[0][2] if malas else 200
                    r["errores"].append({"que": que, "estado": estado, "datos": ", ".join(datos[:8]),
                                         "traza": traza or (f"«{' '.join(fallo_visible[0].split())}»" if fallo_visible else "")})
        finally:
            nav.close()
    return r


# La pantalla de «nueva venta» (m4141: dos entregas con una pantalla que no vendía y el servidor sin fallar: verificar daba la web por buena).
VENTA_ALTA = re.compile(r"(?i)(?:^|/)(?:ventas?|sales?|pedidos?|orders?)/(?:nuev[ao]|new|crear|create|agregar|add|alta|registrar)(?:/|$|\?)"
                        r"|(?:^|/)(?:nuev[ao][-_]venta|new[-_](?:sale|order)|registrar[-_]venta|pos|punto[-_]de[-_]venta)(?:/|$|\?)")
PRODUCTO_CAMPO = re.compile(r"(?i)prod|art[ií]culo|item|servicio")
# Una pantalla de venta sin desplegable: una tabla con un campo de cantidad por producto (id cant_0, valor 0), y los campos que llevan las líneas.
CANTIDAD_CAMPO = re.compile(r"(?i)cant|qty|quant|unid")
LINEAS_CAMPO = re.compile(r"(?i)detall|l[ií]nea|carrito|cart")
PRODUCTO_RUTA = re.compile(r"(?i)(?:^|/)(?:productos?|products?|inventario|art[ií]culos?)(?:/|$|\?)")
# Lo que dice un servidor cuando le llega una venta sin líneas.
VENTA_VACIA = re.compile(r"(?i)(?:al\s+menos|at\s+least)\s+(?:un|una|1|one)\s+(?:producto|art[ií]culo|[ií]tem|item|product|l[ií]nea|line)"
                         r"|(?:carrito|cesta|cart|basket)\s+(?:est[áa]\s+)?(?:vac[ií]o|empty)"
                         r"|(?:agrega|a[ñn]ade)\s+(?:primero\s+)?(?:un\s+)?productos?(?:\s+(?:al|a\s+la)\s+(?:carrito|venta))?[.!]"
                         r"|no\s+hay\s+(?:productos|art[ií]culos|[ií]tems|l[ií]neas)\s+v[áa]lid\w*|ning[úu]n\s+(?:producto|art[ií]culo)\s+v[áa]lido")
ANADIR_AL_CARRITO = re.compile(r"(?i)agregar|a[ñn]adir|add|incluir|^\+")  # «Agregar», «Añadir al carrito»: lo elegido pasa a la lista de la venta
# El botón de una tarjeta de producto, sin nada más: «Agregar», «+», «Añadir al carrito». No «Agregar cliente».
TARJETA_PRODUCTO = re.compile(r"(?i)^\W*(?:agregar|a[ñn]adir|add)(?:\s+(?:al?|to)\s+(?:la\s+|the\s+)?(?:carrito|venta|cesta|pedido|cart))?\W*$|^\s*\+\s*$")
# Los productos pintados como tarjetas que se pulsan enteras, sin botón dentro (m4315): se marcan como hace LISTAR. No valen la agotada, la fila
# de una tabla que no se pulsa, ni un «Editar» que lleva el precio para rellenar su ventana.
TARJETAS_PULSABLES = r"""() => {
  const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length) && getComputedStyle(e).visibility !== 'hidden';
  const texto = e => (e.innerText || '').trim().replace(/\s+/g, ' ');
  const pulsable = e => getComputedStyle(e).cursor === 'pointer' || e.hasAttribute('onclick') || e.getAttribute('role') === 'button';
  const agotada = e => /agotad|sin[-_ ]?stock|out[-_]?of|disabled|inactiv|no[-_ ]?disponible/i.test(String(e.className || '')) || e.disabled
        || e.getAttribute('aria-disabled') === 'true' || (e.dataset.stock !== undefined && !(parseFloat(e.dataset.stock) > 0))
        || getComputedStyle(e).pointerEvents === 'none';
  const no = ['OPTION', 'SELECT', 'INPUT', 'TEXTAREA', 'FORM', 'BODY', 'TABLE', 'TBODY'];
  const todas = [...document.querySelectorAll('[data-precio], [data-price], [class*=product], [class*=articulo], [class*=item], [onclick]')].filter(e => {
    if (no.includes(e.tagName) || !vis(e) || agotada(e) || !texto(e) || e.querySelector('button, input, select, textarea, a[href]')) return false;
    if (/^\W*(?:edit|elimin|borr|modific|quit|ver|detalle|desactiv|delete|remove|view)/i.test(texto(e))) return false;
    if (e.tagName === 'A' && !/^(?:#|javascript:|$)/i.test(e.getAttribute('href') || '')) return false;
    const precio = e.dataset.precio || e.dataset.price;
    return precio ? parseFloat(precio) > 0 && (e.tagName !== 'TR' || pulsable(e)) : pulsable(e) && /\d[.,]\d{2}(?!\d)/.test(texto(e));
  });
  let n = Number(document.body.dataset.auraN || 0);
  const r = todas.filter(e => !todas.some(o => o !== e && o.contains(e))).slice(0, 4)
                 .map(e => ({i: (e.dataset.auraI = e.dataset.auraI || String(++n)), texto: texto(e).slice(0, 40)}));
  document.body.dataset.auraN = String(n);
  return r;
}"""
# Lo mismo en el HTML de la página, o en el script que las pinta.
TARJETA_HTML = re.compile(r"(?is)<(?!option\b|input\b|button\b|a\b|tr\b)[a-z]\w*\b[^>]*\bdata-(?:precio|price)\b"
                          r"|\bonclick\s*=\s*[\"']\w*(?:agregar|a[ñn]adir|add)\w*(?:prod|art[ií]c|item|carrito|cart)\w*\(")
PRECIO_DATO = re.compile(r"(?i)<(?!button\b|a\b)[a-z]\w*\b[^>]*\bdata-(?:precio|price)\s*=\s*[\"']?[\d.,]*[1-9]")
OPCION_VACIA = re.compile(r"(?i)^\W*(?:selecc\w*|elig\w*|elij\w*|escog\w*|choose|select|ning[uú]n\w*)\b|^\W*$")
# Una librería de un CDN que no cargó (la prueba no tiene internet) no dice nada de la pantalla.
JS_LIBRERIA = re.compile(r"(?i)(?:^|\W)(?:\$|jQuery|bootstrap|axios|Chart|Vue|React|Swal|moment|Alpine|Toastify|flatpickr|"
                         r"Select2|DataTable)(?!\w).*(?:is not defined|is not a function|undefined)")
MAX_SEGUNDOS_VENTA = 25
MAX_SEGUNDOS_PRODUCTO = 5
# Errores de JavaScript que no dependen de los datos: una función o variable que no existe, un script que no se puede leer. Un «Cannot read properties
# of undefined» sin productos puede ser solo la lista vacía, y no se acusa.
JS_SIEMPRE = re.compile(r"(?i)\bis not defined\b|^(?:Unexpected (?:token|identifier|end of input|string|number)|Invalid or unexpected token|"
                        r"missing \) after|Unterminated|Identifier '[^']+' has already been declared)")


# Una pantalla de venta sin desplegable de productos pero con un buscador (m4133_neg4, m4134_neg2, m4135_neg1, m4136_neg2): se escribe unas letras del
# producto en un campo de texto y o sale una lista de sugerencias en la que se pulsa o la fila se rellena sola. Los productos que hay cuando se prueba la
# venta son los que dejó la prueba del empleado («Producto Aura») o los que trae la web («Producto Prueba»): se prueba con el principio de esos nombres,
# del más seguro al más general. El buscador de clientes no cuenta.
BUSCA_PRODUCTO = ("Aur", "Pro", "Pru")
CALCULADO = re.compile(r"(?i)precio|price|total|importe|monto|subtotal")  # lo calcula la pantalla (a menudo de solo lectura): la prueba no lo toca
BUSCADOR_CLIENTE = re.compile(r"(?i)client|customer")
# Lo que ya contiene el texto buscado antes de escribirlo (no puede ser una sugerencia).
PREVIOS = r"""(q) => {
  const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length) && getComputedStyle(e).visibility !== 'hidden';
  for (const e of document.querySelectorAll('body *')) if (vis(e) && (e.innerText || '').toLowerCase().includes(q)) e.dataset.auraPrevio = '1';
}"""
# La sugerencia: el elemento más pequeño que se ve, es nuevo y contiene lo buscado (si hace de botón, el clic sube hasta su onclick).
SUGERENCIA = r"""(q) => {
  const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length) && getComputedStyle(e).visibility !== 'hidden';
  const no = ['INPUT', 'SELECT', 'OPTION', 'TEXTAREA', 'SCRIPT', 'STYLE'];
  const nuevos = [...document.querySelectorAll('body *')].filter(e => vis(e) && !e.dataset.auraPrevio && !no.includes(e.tagName)
                                                                   && (e.innerText || '').toLowerCase().includes(q));
  const menor = nuevos.find(e => !nuevos.some(h => h !== e && e.contains(h)));
  if (!menor) return null;
  let n = Number(document.body.dataset.auraN || 0);
  menor.dataset.auraI = menor.dataset.auraI || String(++n);
  document.body.dataset.auraN = String(n);
  return menor.dataset.auraI;
}"""
# Los campos (también los ocultos, menos el buscador) y las filas de tabla: si cambian es que algo se armó.
FOTO_CAMPOS = r"""(i) => JSON.stringify([...document.querySelectorAll('input, select, textarea')].filter(e => e.dataset.auraI !== i)
                                          .map(e => (e.name || e.id || '') + '=' + e.value))"""
FOTO_FILAS = r"""() => document.querySelectorAll('tbody tr').length"""


def _es_buscador(c: dict) -> bool:
    """Un campo de texto en el que se busca un producto (su nombre, id, placeholder o clase dicen producto y buscar), no un cliente."""
    nombre = f"{c['name']} {c.get('clase', '')}"
    return c["tipo"] == "text" and bool(PRODUCTO_CAMPO.search(nombre) and BUSCADOR.search(nombre)) and not BUSCADOR_CLIENTE.search(nombre)


def _buscar_y_elegir(pag, buscador: dict) -> str | None:
    """Escribe unas letras del producto en el buscador y elige el resultado: pulsa la sugerencia que sale o deja que la fila se rellene sola.
    El texto con el que se armó algo (un campo, un oculto o una fila cambiaron aparte del propio buscador); None si ninguno sirvió."""
    campo = pag.locator(f"[data-aura-i='{buscador['i']}']").first
    for texto in BUSCA_PRODUCTO:
        q = texto.lower()
        try:
            campo.fill("", timeout=2000)
            _esperar(pag)
            pag.evaluate("() => document.querySelectorAll('[data-aura-previo]').forEach(e => delete e.dataset.auraPrevio)")
            pag.evaluate(PREVIOS, q)
            campos_antes, filas_antes = pag.evaluate(FOTO_CAMPOS, buscador["i"]), pag.evaluate(FOTO_FILAS)
            campo.click(timeout=2000)
            campo.press_sequentially(texto, delay=60, timeout=3000)
            pag.wait_for_timeout(300)
            _esperar(pag)
            marca = pag.evaluate(SUGERENCIA, q)
            pulsada = bool(marca) and _clic(pag, marca)
            if pulsada:
                _esperar(pag)
            # una fila de más sin que cambie ningún campo solo cuenta si se pulsó una sugerencia (un filtro en vivo de una tabla no arma nada)
            if pag.evaluate(FOTO_CAMPOS, buscador["i"]) != campos_antes or (pulsada and pag.evaluate(FOTO_FILAS) != filas_antes):
                return texto
        except Exception:
            return None
    try:  # lo escrito filtra la pantalla: sin borrarlo, los botones de los productos quedan ocultos (m4311, tienda02)
        campo.fill("", timeout=2000)
        _esperar(pag)
    except Exception:
        pass
    return None


def _consola_propia(m, base: str) -> bool:
    """Un console.error del script de la propia web («Error parsing productos»), no un 404/500 de red ni algo de otro origen."""
    try:
        return m.type == "error" and not m.text.startswith("Failed to load resource") and (m.location.get("url") or "").startswith(base)
    except Exception:
        return False


# Lo que dice la web cuando no pudo guardar la venta («Error al registrar venta: (sqlite3.IntegrityError) NOT NULL constraint failed…»).
# Los rechazos que una prueba sin datos del negocio puede provocar con razón (falta un cliente, no hay stock, un dato inválido) no cuentan.
VENTA_RECHAZADA = re.compile(r"(?i)\berror\b|\bfall[oó]\b|no se pudo|\bfailed\b|excepci[oó]n|exception")
VENTA_RECHAZO_LEGITIMO = re.compile(r"(?i)requerid|obligatori|selecci|required|stock|existencia|insuficien|disponible|cliente|duplicad|ya existe|"
                                    r"inv[aá]lid|invalid|contrase|sesi[oó]n|permiso|csrf|token")
# La cuenta ve los productos y el botón de cobrar, y la web le dice que ella no puede vender (m4315: «Debes pertenecer a un local para registrar
# ventas»). No vale lo que falta hacer antes («Debes abrir la caja»): eso lo puede arreglar quien vende.
SIN_LOCAL = r"(?:local|sucursal|tienda|sede|punto\s+de\s+venta|rol|permisos?|autorizaci[oó]n)"
SIN_DERECHO = re.compile(rf"(?i)\b(?:debes?|tienes?\s+que|necesitas?|hay\s+que)\s+(?:pertenecer|estar\s+asignad[oa]|(?:tener\s+)?(?:un[ao]?\s+)?{SIN_LOCAL}\b)"
                         rf"|\bno\s+(?:tienes?|cuentas?\s+con|perteneces?\s+a)\s+(?:un[ao]?\s+|ning[uú]n[ao]?\s+)?{SIN_LOCAL}\b"
                         rf"|\b(?:usuario|cuenta)\s+sin\s+{SIN_LOCAL}\b|\bno\s+est[áa]s\s+(?:autorizad|asignad)[oa]|\b(?:usuario|cuenta)\s+no\s+(?:autorizad|asignad)[oa]"
                         r"|\b(?:permiso|acceso)\s+denegado|\bsin\s+(?:permisos?|autorizaci[oó]n)\b|\bno\s+puedes\s+(?:vender|registrar\s+ventas|cobrar)\b|\bnot\s+(?:allowed|authorized)\b")
PIDE_ALGO = re.compile(r"(?i)\b(?:debes?|tienes?\s+que|necesitas?|no\s+(?:puedes?|tienes?)|falta|denegad|primero)\b")
# La lista de ventas (ruta exacta, sin «nueva» ni id) y el botón que abre ahí el panel o modal de «nueva venta» (m4148_neg4: la venta
# se hace en la propia lista, y su ruta de alta solo acepta POST, así que el recorrido nunca la vio).
VENTA_LISTA = re.compile(r"(?i)^/?(?:ventas?|sales?|pedidos?|orders?)/?$")
# El botón que vende en una pantalla de venta que es la propia lista (m4167_*: «Finalizar Venta», «Procesar Venta», «Completar Venta»). No vale uno
# que busque, filtre o exporte la lista: ese no vende.
VENDER_BOTON = re.compile(r"(?i)venta|vender|cobrar|cobro|finaliz|procesar|completar|confirmar|pagar|pedido|orden|\bsale\b|\border\b|checkout")
NO_VENDER = re.compile(r"(?i)buscar|search|filtr|export|imprimir|print|descargar|download|report")
COBRAR_BOTON = re.compile(r"(?i)\b(?:ventas?|vender|cobrar|cobro|pagar|checkout|sale)\b")  # más estrecho que VENDER_BOTON: aquí nadie dijo que la página venda
BOTON_HTML = re.compile(r"(?is)<button\b[^>]*>(.*?)</button\s*>")
NUEVA_VENTA = re.compile(r"(?i)nuev[oa]\s+(?:venta|pedido|orden)|new\s+(?:sale|order)|registrar\s+(?:una\s+)?venta|"
                         r"(?:agregar|a[ñn]adir|crear)\s+(?:una\s+)?venta|^\W*\+\s*venta")


def _opcion_producto(campo: dict) -> str | None:
    """El valor que elegiría quien vende: la primera opción que es un producto (ni el «Selecciona…», ni uno desactivado o agotado)."""
    for o in campo["opciones"]:
        if o["desactivada"] or not (o["valor"] or "").strip() or OPCION_VACIA.search(o["texto"] or "") or SIN_STOCK.search(o["texto"] or ""):
            continue
        return o["valor"]
    return None


def _venta_en_pantalla(base: str, log: Path, usuario: str | None, clave: str | None, abrir, limite: float,
                       paginas: list[str], hay_productos: bool, listas: list[str] = (), paneles: list[str] = (),
                       mostrador: list[str] = ()) -> dict | None:
    """Vende desde la pantalla de «nueva venta» como lo haría una persona, con un navegador oculto. Tres fallos que el
    recorrido sin JavaScript no ve: el desplegable de productos queda vacío porque el script falla («vacio»; solo si hay
    productos creados), y se elige un producto y una cantidad, se guarda y la web contesta que falta al menos un producto
    («mensaje»: las líneas no llegan al servidor), o el servidor da 500 / deja una traza al guardar («servidor»), o no
    dice nada y no guarda («no_registrada»: la pantalla, la lista de ventas y las existencias quedan como estaban).
    «listas»: las páginas que cambian si la venta se guarda. «paneles»: listas de ventas con un botón que abre el formulario
    en la propia página (solo se prueban si ninguna ruta de alta dio una prueba). «mostrador»: páginas con una tarjeta por producto
    y un botón de cobrar; se prueban aunque un pedido (no una venta) ya haya dado una prueba. None si no hay navegador."""
    from playwright.sync_api import sync_playwright

    r = {"errores": [], "servidor": [], "probadas": 0, "guardadas": 0, "sin_desplegable": 0, "estados": [], "defecto": [], "dichos": {}}
    hoy, js, malas, envios, dialogos = date.today().isoformat(), [], [], [], []
    with sync_playwright() as p:
        nav = abrir(p)
        if nav is None:
            return None
        try:
            ctx = nav.new_context(accept_downloads=False, viewport={"width": 1280, "height": 900})
            pag = ctx.new_page()
            pag.on("dialog", lambda d: (dialogos.append(d.message), d.dismiss()))
            pag.on("pageerror", lambda e: js.append(" ".join(str(e).split())[:160]))
            pag.on("console", lambda m: js.append(" ".join(m.text.split())[:160]) if _consola_propia(m, base) else None)
            pag.on("response", lambda resp: malas.append((resp.request.method, resp.url, resp.status)) if resp.status >= 500 else None)
            pag.on("response", lambda resp: envios.append((resp.request.method, urllib.parse.urlsplit(resp.url).path, resp.status))
                   if resp.request.method != "GET" and resp.request.resource_type in ("document", "fetch", "xhr") else None)
            respuestas = []  # lo que contestó el servidor a lo enviado: se lee después, no dentro del aviso
            pag.on("response", lambda resp: respuestas.append(resp)
                   if resp.request.method != "GET" and resp.request.resource_type in ("document", "fetch", "xhr") else None)
            pendientes = set()  # lo enviado que aún no tiene respuesta
            pag.on("request", lambda q: pendientes.add(q) if q.method != "GET" and q.resource_type in ("document", "fetch", "xhr") else None)
            pag.on("requestfinished", lambda q: pendientes.discard(q))
            pag.on("requestfailed", lambda q: pendientes.discard(q))
            entrar_con_navegador(pag, base, usuario, clave)

            def texto() -> str:
                try:
                    return pag.inner_text("body", timeout=3000)
                except Exception:
                    return ""

            def instantanea() -> dict[str, str]:
                """El texto de las listas tal como las ve quien entró (con la sesión del navegador, sin moverlo de la pantalla)."""
                vistas = {}
                for lista in listas:
                    try:
                        resp = ctx.request.get(urllib.parse.urljoin(base, lista), timeout=5000)
                        if resp.status == 200 and urllib.parse.urlsplit(resp.url).path.rstrip("/") == lista.split("?")[0].rstrip("/"):
                            vistas[lista] = _visible(SIN_MENU.sub(" ", resp.text()))
                    except Exception:
                        continue
                return vistas

            def de_la_base(campos: set[str]) -> tuple[str, int]:
                """(el error de la base de datos que enseña la web, su estado): la ruta no puso un dato obligatorio. ("", 0) si el dato que
                falta es un campo del formulario: pudo dejarlo vacío esta prueba."""
                dichos = [(x, 200) for x in (*dialogos, texto())]
                for resp in respuestas:
                    try:
                        dichos.insert(0, (resp.text(), resp.status))
                    except Exception:
                        continue  # la página ya cambió: su respuesta no se puede leer
                for dicho, estado in dichos:
                    if (e := ERROR_DE_LA_BASE.search(dicho)) and not any(re.search(rf"(?i)\b{re.escape(c)}\b", e[0]) for c in campos if c):
                        return " ".join(e[0].split()), estado
                return "", 0

            def negativa(antes: str) -> str:
                """Por qué dice la web que no vendió: el motivo que contesta el servidor, un alert o una línea nueva en la pantalla. "" si no lo dice."""
                for resp in reversed(respuestas):
                    try:
                        dato = resp.json()
                    except Exception:
                        continue
                    if isinstance(dato, dict) and (resp.status >= 400 or dato.get("ok") is False or dato.get("success") is False or dato.get("exito") is False):
                        for k in ("error", "mensaje", "message", "msg", "detail", "detalle", "motivo"):
                            if isinstance(dato.get(k), str) and dato[k].strip():
                                return " ".join(dato[k].split())[:200]
                ya = set(antes.splitlines())
                nuevas = [*dialogos, *(x for x in texto().splitlines() if x.strip() and x not in ya)]
                return next((" ".join(x.split())[:200] for x in nuevas if VENTA_RECHAZADA.search(x) or SIN_DERECHO.search(x) or PIDE_ALGO.search(x)), "")

            def probar(ruta: str, anadir_antes: bool, panel: bool = False, por_defecto: bool = False) -> dict:
                """«anadir_antes»: pulsar «agregar línea» antes de rellenar (filas que se añaden) o después (se elige y se añade al carrito).
                «panel»: la lista de ventas lleva el formulario oculto tras un botón de «nueva venta»: se abre primero.
                «por_defecto» (m4168): los desplegables que no son de productos se dejan como vienen («Sin cliente»), que es lo que hace quien no los toca."""
                js.clear()
                pag.goto(urllib.parse.urljoin(base, ruta), wait_until="domcontentloaded", timeout=15000)
                _esperar(pag)
                en_ruta = lambda: urllib.parse.urlsplit(pag.url).path.rstrip("/") == ruta.split("?")[0].rstrip("/")
                if not en_ruta():
                    return {"estado": "fuera"}  # la mandó a otra parte (sin permiso, a la entrada)
                abierto = None
                directa = False  # la lista de ventas es ella misma la pantalla de venta (punto de venta): sin botón que abrir
                if panel:
                    abre = next((b for b in _listar(pag, "botones") if NUEVA_VENTA.search(b["texto"])
                                 and not NO_TOCAR.search(b["texto"])), None)
                    if abre and abre["submit"] and not abre["suelto"] and any(
                            (c["tipo"] == "number" and CANTIDAD_CAMPO.search(c["name"] or c.get("clase", "")))
                            or (c["tipo"] == "select" and PRODUCTO_CAMPO.search(f"{c['name']} {c.get('clase', '')}")) for c in _listar(pag, "campos")):
                        abre = None  # m4319: «Registrar venta» envía el formulario que ya está a la vista, no abre otro
                    if abre:
                        if not _clic(pag, abre["i"]):
                            return {"estado": "sin_boton"}
                        _esperar(pag)
                        if not en_ruta():
                            return {"estado": "sin_boton"}  # el botón era un enlace a otra pantalla: esa se prueba por su ruta
                        abierto = abre["i"]
                    else:
                        directa = True
                botones = _listar(pag, "botones")
                vender = next((b for b in botones if VENDER_BOTON.search(b["texto"]) and not NO_TOCAR.search(b["texto"])
                               and not NO_VENDER.search(b["texto"]) and not AGREGAR_FILA.search(b["texto"])), None)
                if directa and not vender:
                    return {"estado": "sin_boton"}  # una lista sin botón de vender no es una pantalla de venta
                anadir = next((b for b in botones if AGREGAR_FILA.search(b["texto"])), None)
                carrito = anadir or next((b for b in botones if (directa or not b["submit"] or b["suelto"]) and ANADIR_AL_CARRITO.search(b["texto"])
                                          and not NO_TOCAR.search(b["texto"]) and not (directa and b is vender)), None)
                es_producto = lambda c: c["tipo"] == "select" and PRODUCTO_CAMPO.search(f"{c['name']} {c.get('clase', '')}")
                inicial = any(es_producto(c) for c in _listar(pag, "campos"))
                if anadir_antes and anadir and _clic(pag, anadir["i"]):
                    _esperar(pag)
                campos = _listar(pag, "campos")
                productos = [c for c in campos if es_producto(c)]
                errores_js = [e for e in js if not JS_LIBRERIA.search(e)]
                res = {"estado": "sin_desplegable", "inicial": inicial, "carrito": carrito is not None, "js": errores_js[0] if errores_js else "",
                       "modulo": pag.query_selector("script[type=module]") is not None}
                cantidades = []
                if not productos and hay_productos and not any(c["tipo"] in ("checkbox", "radio") for c in campos):
                    cantidades = [c for c in campos if c["tipo"] == "number" and CANTIDAD_CAMPO.search(c["name"] or c.get("clase", ""))
                                  and (c["value"] or "0") in ("0", "") and c["max"] != "0"]  # m4319: una tabla con class="input-cant" sin name
                    if cantidades and not carrito:
                        res["inicial"] = True  # se escribe la cantidad en la tabla y el script arma las líneas al guardar
                if cantidades and carrito:  # cada producto tiene su «Agregar»: se escribe la cantidad y se pulsa el de ESA fila
                    res["inicial"] = True
                    fila = pag.locator(f"[data-aura-i='{cantidades[0]['i']}']").evaluate(
                        "e => [...(e.closest('tr, li') || e.parentElement).querySelectorAll('[data-aura-i]')].map(x => x.dataset.auraI)")
                    carrito = next((b for b in botones if b["i"] in fila and ANADIR_AL_CARRITO.search(b["texto"])), carrito)
                buscador = None
                if not productos and not cantidades:
                    buscador = next((c for c in campos if _es_buscador(c)), None) if hay_productos else None
                    escrito = _buscar_y_elegir(pag, buscador) if buscador else None
                    if not escrito:
                        tarjetas = [b for b in botones if TARJETA_PRODUCTO.search(b["texto"])][:4] if hay_productos else []
                        tarjetas = tarjetas or pag.evaluate(TARJETAS_PULSABLES)  # una con precio ya dice que hay productos
                        if not any(_clic(pag, b["i"]) for b in tarjetas):  # la primera que se deje: las agotadas salen desactivadas
                            return {"estado": "sin_boton"} if directa else res  # sin buscador, o no sale nada que elegir: puede ser otra forma de vender, no se acusa
                        _esperar(pag)
                        res["tarjetas"], carrito = True, None  # un botón por producto (m4311, tienda02): ya está en la lista de la venta
                    campos = _listar(pag, "campos")  # lo que elegir cambió: una fila con su cantidad, un campo relleno
                    if res.get("tarjetas"):
                        campos = [c for c in campos if not c["value"]]  # la cantidad que puso la tarjeta se deja como está
                if productos and not any(_opcion_producto(c) for c in productos):
                    errores = [e for e in js if not JS_LIBRERIA.search(e)]
                    # Están, pero a cero (r12): decir «no hay productos» era falso, y el modelo se puso a cambiar la siembra.
                    reales = [o["texto"] or "" for c in productos for o in c["opciones"]
                              if (o["valor"] or "").strip() and not OPCION_VACIA.search(o["texto"] or "")]
                    agotados = not errores and bool(reales) and all(map(SIN_STOCK.search, reales))
                    return {**res, "estado": "agotados" if agotados else "vacio", "js": errores[0] if errores else ""}
                datos, distintos = ["una tarjeta de producto"] if res.get("tarjetas") else [], []
                for c in campos:
                    valor = _opcion_producto(c) if es_producto(c) else None
                    if c in cantidades:  # tabla de cantidades: se pide una unidad del primero y se deja el resto a cero
                        if c is not cantidades[0]:
                            continue
                        valor = "1"
                    if valor is None:
                        if c["tipo"] == "select":
                            c = {**c, "opciones": [o for o in c["opciones"] if not SIN_STOCK.search(o["texto"])]}
                        valor = None if BUSCADOR.search(c["name"]) or (buscador and CALCULADO.search(c["name"])) else valor_de_campo(c, hoy)
                        if c["tipo"] == "select" and not es_producto(c) and valor is not None and valor != c["value"]:
                            defecto = next((o for o in c["opciones"] if o["valor"] == c["value"] and not o["desactivada"]), None)
                            if defecto is not None and not OPCION_VACIA.search(defecto["texto"] or ""):  # una opción de verdad («Sin cliente»), no «Selecciona…»
                                if por_defecto:
                                    continue  # se deja como viene
                                distintos.append(f"«{c['name']}» ({' '.join((defecto['texto'] or '').split())[:40]})")
                    if valor is None:
                        continue
                    campo = pag.locator(f"[data-aura-i='{c['i']}']")
                    try:
                        if c["tipo"] == "select":
                            campo.select_option(value=valor, timeout=2000)
                        elif c["tipo"] in ("checkbox", "radio"):
                            campo.check(timeout=2000)
                        else:
                            campo.fill(valor, timeout=2000)
                            if cantidades and c is cantidades[0]:
                                campo.dispatch_event("change")
                        datos.append(f"{c['name'] or c.get('clase', '').split(' ')[0]}={valor}")
                    except Exception:
                        continue
                res["defecto"] = distintos  # los desplegables cuyo valor por defecto es una opción de verdad y distinta de la elegida
                if buscador and escrito:
                    datos.append(f"{buscador['name']}={escrito}")
                if not anadir_antes and carrito and _clic(pag, carrito["i"]):
                    _esperar(pag)
                botones = _listar(pag, "botones")
                botones = [b for b in botones if b["i"] != abierto]  # el botón que abrió el panel no es el de guardar
                if cantidades:  # ni lo es el «Agregar» de cada producto, aunque el navegador le ponga tipo submit fuera de un formulario
                    botones = [b for b in botones if not (b["suelto"] and ANADIR_AL_CARRITO.search(b["texto"]) and not VENDER_BOTON.search(b["texto"]))]
                guardar = (next((b for b in botones if b["submit"] and not NO_TOCAR.search(b["texto"])), None)
                           or next((b for b in reversed(botones) if GUARDAR.search(b["texto"]) and not NO_TOCAR.search(b["texto"])
                                    and not AGREGAR_FILA.search(b["texto"])), None))
                if directa:  # el que vende, no el primer «submit» (el «✕» de quitar una fila, el «+ Agregar» del carrito)
                    guardar = next((b for b in botones if b["i"] == vender["i"]), None)
                if res.get("tarjetas") and not (directa and guardar):
                    guardar = next((b for b in reversed(botones) if VENDER_BOTON.search(b["texto"]) and not NO_TOCAR.search(b["texto"])
                                    and not NO_VENDER.search(b["texto"]) and not TARJETA_PRODUCTO.search(b["texto"])), None)
                if not (datos and guardar):
                    return {**res, "estado": "sin_guardar"}
                forma = None  # el formulario del botón: ¿envía por POST?, ¿qué campos lleva?
                try:
                    forma = pag.locator(f"[data-aura-i='{guardar['i']}']").evaluate(
                        "e => e.form ? {metodo: (e.form.getAttribute('method') || 'get').toLowerCase(), "
                        "nombres: [...e.form.elements].map(x => x.name).filter(Boolean)} : null", timeout=2000)
                except Exception:
                    pass
                consulta_antes = urllib.parse.urlsplit(pag.url).query
                antes = texto()
                listas_antes = instantanea()
                malas.clear()
                envios.clear()
                respuestas.clear()
                dialogos.clear()
                pendientes.clear()
                desde = log.stat().st_size
                if not _clic(pag, guardar["i"]):
                    return {**res, "estado": "sin_guardar"}
                _esperar(pag)
                # «networkidle» ya se había cumplido antes de pulsar: con el servidor lento, la respuesta aún no ha llegado.
                if pendientes:
                    tope = time.time() + 8
                    while pendientes and time.time() < tope:
                        pag.wait_for_timeout(100)
                    _esperar(pag)  # lo que la pantalla haga con la respuesta (recargar, avisar)
                with open(log, "rb") as f:
                    f.seek(desde)
                    traza = _traza(f.read().decode("utf-8", "replace"))
                despues = texto()
                fallo_visible = ERROR_DE_PROGRAMA.search(despues)
                if malas or traza or fallo_visible:
                    return {**res, "estado": "servidor", "datos": ", ".join(datos[:8]), "traza": traza or (
                        f"«{' '.join(fallo_visible[0].split())}»" if fallo_visible else ""), "http": malas[0][2] if malas else 200}
                # Con tarjetas nada más lo diría: los formularios enseñan el error y salen como «rechazada».
                falta, http = de_la_base({c["name"] for c in campos}) if res.get("tarjetas") else ("", 0)
                if falta:
                    return {**res, "estado": "servidor", "datos": ", ".join(datos[:8]), "traza": f"«{falta}»", "http": http, "quien": True}
                res["dicho"] = negativa(antes)
                # Sin ninguna petición que no sea GET y con la dirección llena de los campos del formulario (m4161_neg1: <form> sin method que un script
                # envía con this.submit()): el navegador lo mandó por GET y la ruta solo guarda con POST.
                consulta = urllib.parse.urlsplit(pag.url).query
                if (forma and forma["metodo"] != "post" and not envios and consulta and consulta != consulta_antes
                        and any(n in urllib.parse.parse_qs(consulta) for n in forma["nombres"])
                        and any(PRODUCTO_CAMPO.search(n) or LINEAS_CAMPO.search(n) for n in forma["nombres"])):
                    return {**res, "estado": "por_get", "url": urllib.parse.urlsplit(pag.url).path + "?" + consulta[:100]}
                dicho = VENTA_VACIA.search(despues)
                # Si ya estaba escrito antes de guardar, no es la respuesta del servidor; si las listas cambiaron, vendió y vació el carrito.
                if dicho and not VENTA_VACIA.search(antes) and not any(
                        listas_antes.get(k, v) != v for k, v in (instantanea() if listas_antes else {}).items()):
                    return {**res, "estado": "mensaje", "mensaje": " ".join(dicho.group(0).split())}
                if dicho := next(filter(None, map(VENTA_VACIA.search, dialogos)), None):  # un alert que dice lo mismo
                    return {**res, "estado": "mensaje", "mensaje": " ".join(dicho.group(0).split())}
                if por_defecto and (rechazo := next((" ".join(x.split())[:200] for x in dialogos if VENTA_RECHAZADA.search(x)
                                                     and not VENTA_RECHAZO_LEGITIMO.search(x)), None)):  # un alert con un error que no es un rechazo con razón
                    return {**res, "estado": "rechazada", "mensaje": rechazo, "envio": " ".join(f"{m} {u} -> {s}" for m, u, s in envios[-1:])}
                # No salió ninguna petición: no se envió nada (un carrito sin lo elegido, un campo que el navegador no deja pasar).
                if not envios:
                    return {**res, "estado": "sin_envio", "js": next((e for e in js if not JS_LIBRERIA.search(e)), "")}
                # Se envió y ni la lista de ventas ni las existencias cambiaron. Si la pantalla tampoco (ni mensaje, ni otra pantalla), la
                # web no hizo nada que se vea («no_registrada»); si dijo algo, no se sabe si lo que dijo es un rechazo («sin_confirmar»).
                if listas_antes:
                    ahora = instantanea()
                    comparadas = [k for k in listas_antes if k in ahora]
                    if comparadas and all(listas_antes[k] == ahora[k] for k in comparadas):
                        if despues == antes and en_ruta() and not (por_defecto and dialogos):  # un alert sin error no se acusa
                            return {**res, "estado": "no_registrada", "js": next((e for e in js if not JS_LIBRERIA.search(e)), ""),
                                    "envio": " ".join(f"{m} {u} -> {s}" for m, u, s in envios[-1:])}
                        ya = set(antes.splitlines())
                        dicho = next((" ".join(x.split())[:200] for x in despues.splitlines() if x.strip() and x not in ya
                                      and VENTA_RECHAZADA.search(x) and not VENTA_RECHAZO_LEGITIMO.search(x)), None)
                        if dicho:
                            return {**res, "estado": "rechazada", "mensaje": dicho,
                                    "envio": " ".join(f"{m} {u} -> {s}" for m, u, s in envios[-1:])}
                        return {**res, "estado": "sin_confirmar"}
                if envios and envios[-1][2] >= 400:  # sin ninguna lista que mirar, pero el servidor la rechazó
                    return {**res, "estado": "sin_confirmar"}
                return {**res, "estado": "guardada"}

            for ruta, panel in [(x, False) for x in paginas] + [(x, True) for x in paneles]:
                if time.time() > limite:
                    break
                if panel and r["probadas"] and ruta not in mostrador:
                    break  # las listas con panel solo si ninguna ruta de alta dio una prueba
                antes_usado = True
                v = probar(ruta, True, panel)
                # Una pantalla de «elegir y añadir al carrito» (el desplegable ya está y el botón añade lo elegido): se prueba también así.
                if v["estado"] in ("mensaje", "no_registrada", "sin_envio") and v.get("inicial") and v.get("carrito"):
                    v = probar(ruta, False, panel)
                    antes_usado = False
                if v["estado"] == "sin_boton":
                    continue  # la lista de ventas no abre nada: ni se anota
                # Con tarjetas la prueba va a ciegas (no sabe qué eligió): se cree una venta guardada o un fallo del servidor, lo demás no se acusa.
                tarjetas = v.get("tarjetas") and v["estado"] not in ("guardada", "servidor")
                if tarjetas:
                    v = {**v, "estado": "sin_desplegable"}
                r["estados"].append((ruta, "tarjetas" if tarjetas else v["estado"]))
                if (tarjetas or v["estado"] == "sin_confirmar") and v.get("dicho"):
                    r["dichos"][ruta] = v["dicho"]
                    if SIN_DERECHO.search(v["dicho"]):  # no es que falte algo: con esta cuenta no se puede, y la pantalla se lo ofrece
                        r["errores"].append({"pagina": ruta, "tipo": "sin_derecho", "js": "", "mensaje": v["dicho"], "usuario": usuario or ""})
                if v["estado"] == "sin_desplegable":
                    r["sin_desplegable"] += 1
                    if hay_productos and v.get("js"):  # hay productos y el script de la pantalla falla al cargar: no se puede vender
                        r["errores"].append({"pagina": ruta, "tipo": "sin_desplegable", "js": v["js"], "mensaje": "", "modulo": v["modulo"]})
                    elif v.get("js") and JS_SIEMPRE.search(v["js"]):  # sin productos que mostrar, pero el script no depende de ellos para fallar
                        r["errores"].append({"pagina": ruta, "tipo": "js_roto", "js": v["js"], "mensaje": "", "modulo": v["modulo"]})
                    continue
                if v["estado"] == "sin_envio" and hay_productos and v.get("js"):  # se eligió un producto, no salió nada y el script falla
                    r["errores"].append({"pagina": ruta, "tipo": "sin_envio", "js": v["js"], "mensaje": "", "modulo": v["modulo"]})
                if v["estado"] in ("fuera", "sin_guardar", "sin_envio"):
                    continue
                r["probadas"] += 1
                r["guardadas"] += v["estado"] == "guardada"
                if v["estado"] == "servidor":
                    quien = f" como {usuario}" if v.get("quien") and usuario else ""
                    r["servidor"].append({"que": f"guardar la venta desde la pantalla {ruta} (con el navegador){quien}", "estado": v["http"],
                                          "datos": v["datos"], "traza": v["traza"]})
                elif v["estado"] == "vacio" and v["js"] and hay_productos:
                    r["errores"].append({"pagina": ruta, "tipo": "vacio", "js": v["js"], "mensaje": ""})
                elif v["estado"] == "mensaje":
                    r["errores"].append({"pagina": ruta, "tipo": "mensaje", "js": "", "mensaje": v["mensaje"]})
                elif v["estado"] == "no_registrada":
                    r["errores"].append({"pagina": ruta, "tipo": "no_registrada", "js": v["js"], "mensaje": v["envio"]})
                elif v["estado"] == "rechazada":
                    r["errores"].append({"pagina": ruta, "tipo": "rechazada", "js": "", "mensaje": v["mensaje"]})
                elif v["estado"] == "por_get":
                    r["errores"].append({"pagina": ruta, "tipo": "por_get", "js": "", "mensaje": v["url"]})
                # Vendió bien con otra opción: ¿y dejando «Sin cliente» como viene, que es lo que hace quien no toca el desplegable?
                if v["estado"] == "guardada" and v.get("defecto") and time.time() < limite:
                    w = probar(ruta, antes_usado, panel, por_defecto=True)
                    r["defecto"].append((ruta, w["estado"]))
                    donde = ", ".join(v["defecto"])
                    if w["estado"] == "servidor":
                        r["servidor"].append({"que": f"guardar la venta desde la pantalla {ruta} (con el navegador) dejando {donde} como viene",
                                              "estado": w["http"], "datos": w["datos"], "traza": w["traza"]})
                    elif w["estado"] == "rechazada":
                        r["errores"].append({"pagina": ruta, "tipo": "defecto", "js": "", "mensaje": w["mensaje"], "defecto": donde})
                    elif w["estado"] == "no_registrada":
                        r["errores"].append({"pagina": ruta, "tipo": "defecto", "js": "", "mensaje": w["envio"], "defecto": donde})
        finally:
            nav.close()
    return r


def _producto_de_prueba(r: _Recorrido, limite: float) -> bool:
    """Da de alta un producto desde el formulario HTML de la propia web, con la sesión del recorrido (m4165: la prueba de venta solo corre con productos y
    los únicos que había eran los de la prueba del empleado, que se salta si no hay formulario de usuarios con rol o si no entró como administrador).
    «Producto Aura», costo 7.77 y precio 21.31 como en esa prueba. True si la web contestó sin error."""
    for ruta in dict.fromkeys(x for x in r.orden if PRODUCTO_RUTA.search(x.split("?")[0]) and not CON_ID.search(x.split("?")[0])):
        if time.time() >= limite:
            return False
        estado, final, texto = r.pedir(ruta)
        if not 0 < estado < 400:
            continue
        for form in r._leer(texto).formularios:
            accion = r.dentro(form["accion"] or final, final)
            nombres = [c.get("name") or "" for c in form["campos"]]
            if (not _es_alta(form, accion) or any(c["tipo"] == "password" for c in form["campos"])
                    or not any(CAMPO_COSTO.search(n) for n in nombres)):
                continue
            datos = _rellenar(form, r.hoy)
            if datos is None:
                continue
            campos = {c["name"]: c for c in form["campos"] if c.get("name")}
            ajustados = []
            for nombre, valor in datos:
                if campos.get(nombre, {}).get("tipo") in ("number", "text"):
                    valor = COSTO_PRUEBA if CAMPO_COSTO.search(nombre) else VENTA_PRUEBA if CAMPO_VENTA.search(nombre) else valor
                if valor == "Prueba":  # el recorrido de después crea el suyo con «Prueba»: si choca (código único), da un 500 falso
                    valor = "Producto Aura"
                ajustados.append((nombre, valor))
            estado, _, _ = r.pedir(accion, ajustados, "post", desde=final)
            return estado < 400
    return False


def _hay_productos(r: _Recorrido) -> bool:
    """¿Hay productos con precio a la vista en la lista de productos (el recorrido da de alta los suyos)?"""
    for ruta in [x for x in dict.fromkeys(r.orden) if PRODUCTO_RUTA.search(x.split("?")[0]) and not CON_ID.search(x.split("?")[0])
                 and not FORMULARIO_RUTA.search(x.split("?")[0])][:3]:
        estado, final, texto = r.pedir(ruta)
        if (0 < estado < 400 and (r.dentro(final, final) or "").split("?")[0] == ruta.split("?")[0]
                and any(re.search(r"[1-9]", m) for m in IMPORTE.findall(_visible(SIN_MENU.sub(" ", texto))))):
            return True
    return False


# Lo que NO es texto que lea la persona en una plantilla: lo que Jinja no emite, el código y las etiquetas.
PLANTILLA_NO_TEXTO = re.compile(r"(?is)\{%-?\s*raw\s*-?%\}.*?\{%-?\s*endraw\s*-?%\}|\{#.*?#\}|<script\b.*?</script\s*>|<style\b.*?</style\s*>"
                                r"|<template\b.*?</template\s*>|<!--.*?-->")
PLANTILLA_JINJA = re.compile(r"(?s)\{\{.*?\}\}|\{%.*?%\}")
PLANTILLA_ETIQUETA = re.compile(r"(?s)</?[A-Za-z][^<>]*>")
# `${total:.2f}` (un literal de JavaScript o un f-string de Python metido en HTML con Jinja) y `{total:.2f}` (un format de Python): Jinja los deja tal cual.
PLANTILLA_MARCADOR = re.compile(r"\$\{\s*[A-Za-z_][\w.]*\s*(?::[^}\s]{1,8})?\s*\}|(?<![{$\w])\{[A-Za-z_][\w.]*:[.,0-9]*[dfsxXeEg%]\}")


def plantillas_sin_sustituir(*carpetas: Path) -> list[dict]:
    """Marcadores de formato que quedan en el texto de las plantillas (`${venta_hoy_total:.2f}`) y que la persona verá escritos tal cual.
    Solo mira el texto: no el JavaScript, los estilos, `<template>`, `{% raw %}`, los comentarios ni los atributos de las etiquetas."""
    vistos, hallazgos = set(), []
    for base in carpetas:
        for sub in ("templates", "plantillas"):
            for f in sorted((base / sub).rglob("*")) if (base / sub).is_dir() else []:
                if f.suffix.lower() not in (".html", ".htm", ".jinja", ".j2") or f in vistos:
                    continue
                vistos.add(f)
                try:
                    texto = f.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                for patron, hueco in ((PLANTILLA_NO_TEXTO, ""), (PLANTILLA_JINJA, " X"), (PLANTILLA_ETIQUETA, "")):
                    texto = patron.sub(lambda m, h=hueco: h + "\n" * m.group(0).count("\n"), texto)
                for n, linea in enumerate(texto.splitlines(), 1):
                    m = PLANTILLA_MARCADOR.search(linea)
                    if m:
                        hallazgos.append({"plantilla": f.relative_to(base).as_posix(), "linea": n, "texto": m.group(0)})
    return hallazgos


# Bootstrap, Tailwind, jQuery o una tipografía cargados de internet (<link> o <script src> con https://): la ferretería (22) del usuario (4.13.17) cargaba
# Bootstrap de cdn.jsdelivr.net y su mandato era «que funcione en mi computadora con un doble clic»: sin conexión la web pierde el estilo y los menús, y
# verificar la abre con red y no lo nota. Solo se mira en webs con servidor (probar_web); un juego o una página 3D estática sí puede llevar su CDN.
EXTERNO_ETIQUETA = re.compile(r"(?is)<(link|script)\b([^<>]*)>")
EXTERNO_URL = re.compile(r"""(?is)\b(?:href|src)\s*=\s*["']?((?:https?:)?//[^"'\s>/][^"'\s>]*)""")
EXTERNO_NO_CODIGO = re.compile(r"""(?is)\brel\s*=\s*["']?(?:icon|shortcut|canonical|alternate|preconnect|dns-prefetch|author|license)""")
EXTERNO_CSS = re.compile(r"""(?i)@import\s+(?:url\(\s*)?["']?((?:https?:)?//[^"')\s;]+)""")
EXTERNO_LOCAL = re.compile(r"(?i)^(?:https?:)?//(?:localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)(?:[:/]|$)")
EXTERNO_SIN_CODIGO = re.compile(r"(?s)<!--.*?-->|\{#.*?#\}")
NECESITA_INTERNET = re.compile(r"(?i)\b(?:necesita|requiere)n?\s+(?:de\s+)?(?:una\s+)?(?:conexi[oó]n(?:\s+a\s+internet)?|internet)\b")


def recursos_externos(*carpetas: Path) -> list[dict]:
    """Lo que las plantillas y los CSS cargan de internet con <link> o <script src> (o @import en un CSS): [{"archivo", "host", "recurso"}].
    Vacío si el README de la raíz dice que la web necesita internet. No cuenta iconos, enlaces <a>, imágenes, comentarios, localhost, tests ni dependencias."""
    for base in carpetas:
        for _, f in _archivos([base], (".md", ".txt")):
            if f.parent == base and f.name.lower().startswith("readme"):
                try:
                    if NECESITA_INTERNET.search(f.read_text(encoding="utf-8", errors="replace")):
                        return []
                except OSError:
                    pass
    hallados, vistos = [], set()
    for base, f in _archivos(carpetas, (".html", ".htm", ".jinja", ".j2", ".css")):
        if {"tests", "test"} & set(f.relative_to(base).parts):
            continue
        try:
            texto = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if f.suffix.lower() == ".css":
            urls = EXTERNO_CSS.findall(texto)
        else:
            urls = []
            for m in EXTERNO_ETIQUETA.finditer(EXTERNO_SIN_CODIGO.sub(" ", texto)):
                u = EXTERNO_URL.search(m.group(2))
                if u and not EXTERNO_NO_CODIGO.search(m.group(2)):
                    urls.append(u.group(1))
        for url in urls:
            if EXTERNO_LOCAL.search(url) or (f, url) in vistos:
                continue
            vistos.add((f, url))
            host = re.sub(r"^(?:https?:)?//([^/:?#]+).*$", r"\1", url)
            hallados.append({"archivo": f.relative_to(base).as_posix(), "host": host, "recurso": url.split("?")[0].rstrip("/").rsplit("/", 1)[-1] or host})
    return hallados


# `url_for('nueva_vacuna')` en una plantilla cuando la ruta se llama `vacuna_nueva`: Flask da BuildError (500) en cuanto esa parte se pinta. En la veterinaria
# del usuario (4.13.8) los botones «Editar» y «💉 Vacuna» iban dentro de un `{% if can_edit %}` que nunca se cumplía: la página daba 200, verificar daba 0/0
# y no había forma de registrar una vacuna desde la web. Es estático: lee las rutas con `ast` y los `url_for` de las plantillas.
URL_FOR = re.compile(r"""\burl_for\(\s*(["'])([A-Za-z_][\w.]*)\1\s*[,)]""")  # no «'x' ~ n»: eso es un nombre armado en la plantilla
RUTA_METODOS = {"route", "get", "post", "put", "delete", "patch", "api_route"}
EXTENSIONES_CON_RUTAS = ("flask_restful", "flask_restx", "flask_restplus", "flask_admin", "flask_security", "flask_appbuilder", "flask_user",
                         "flask_dance", "flask_smorest", "apiflask", "connexion", "flask_openapi3", "flask_classful")
WEB_FRAMEWORK = re.compile(r"(?m)^\s*(?:from|import)\s+(?:flask|fastapi|starlette)\b")
FUERA_DE_AQUI = {".venv", "venv", "env", "node_modules", "__pycache__", "site-packages", "dist", "build", ".git", ".agente"}
JINJA_SIN_CODIGO = re.compile(r"(?s)\{#.*?#\}|\{%-?\s*raw\s*-?%\}.*?\{%-?\s*endraw\s*-?%\}")


def _literal(nodo) -> str | None:
    return nodo.value if isinstance(nodo, ast.Constant) and isinstance(nodo.value, str) else None


def _argumento(llamada: ast.Call, nombre: str):
    return next((k.value for k in llamada.keywords if k.arg == nombre), None)


def _archivos(bases, sufijos, solo_carpetas=()):
    """Archivos con esos sufijos bajo las carpetas dadas (sin entrar en entornos virtuales ni dependencias), cada uno una vez."""
    vistos = set()
    for base in bases:
        if not base.is_dir():
            continue
        for raiz, carpetas_, ficheros in os.walk(base):
            carpetas_[:] = sorted(c for c in carpetas_ if c not in FUERA_DE_AQUI)
            dentro = Path(raiz).relative_to(base).parts
            if solo_carpetas and not any(p in solo_carpetas for p in dentro):
                continue
            for nombre in sorted(ficheros):
                f = Path(raiz) / nombre
                if f.suffix.lower() in sufijos and f not in vistos:
                    vistos.add(f)
                    yield base, f


def rutas_de_la_web(*carpetas: Path) -> set[str] | None:
    """Los nombres con los que `url_for` puede llamar a una ruta (`vacuna_nueva`, `auth.login`, `static`). None si no es una web
    de la que se pueda estar seguro (sin Flask/FastAPI, sin rutas, con rutas registradas de forma dinámica o por una extensión)."""
    nombres, web, dinamico, rutas = {"static"}, False, False, 0
    for _, f in _archivos(carpetas, {".py"}):
        try:
            if f.stat().st_size > 400_000:
                continue
            texto = f.read_text(encoding="utf-8", errors="replace")
            arbol = ast.parse(texto)
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue
        web = web or bool(WEB_FRAMEWORK.search(texto))
        if any(re.search(rf"(?m)^\s*(?:from|import)\s+{e}\b", texto) for e in EXTENSIONES_CON_RUTAS):
            dinamico = True
        planos = {}
        definidas = {n.name for n in ast.walk(arbol) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        for n in ast.walk(arbol):
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and n.value.args:
                llamada = n.value.func
                if (llamada.attr if isinstance(llamada, ast.Attribute) else getattr(llamada, "id", "")) == "Blueprint" and _literal(n.value.args[0]):
                    planos.update({t.id: _literal(n.value.args[0]) for t in n.targets if isinstance(t, ast.Name)})
        for n in ast.walk(arbol):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for d in n.decorator_list:
                    if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in RUTA_METODOS:
                        nombre = _literal(_argumento(d, "endpoint")) or _literal(_argumento(d, "name")) or n.name
                        dueno = d.func.value.id if isinstance(d.func.value, ast.Name) else ""
                        nombres.add(nombre)
                        rutas += 1
                        if dueno in planos:
                            nombres.add(f"{planos[dueno]}.{nombre}")
            elif isinstance(n, ast.Call):
                llamada = n.func
                metodo = llamada.attr if isinstance(llamada, ast.Attribute) else getattr(llamada, "id", "")
                if metodo == "add_url_rule":
                    rutas += 1
                    vista = _argumento(n, "view_func") or (n.args[2] if len(n.args) > 2 else None)
                    nombre = _literal(_argumento(n, "endpoint")) or (_literal(n.args[1]) if len(n.args) > 1 else None)
                    if nombre is None and isinstance(vista, ast.Call) and getattr(vista.func, "attr", "") == "as_view" and vista.args:
                        nombre = _literal(vista.args[0])
                    if nombre is None and isinstance(vista, ast.Name) and vista.id in definidas:
                        nombre = vista.id  # una variable de un bucle no dice cómo se llama la ruta
                    if nombre:
                        nombres.add(nombre)
                    else:
                        dinamico = True
                elif metodo == "as_view" and n.args and _literal(n.args[0]):
                    nombres.add(_literal(n.args[0]))
                elif metodo == "Rule" and _argumento(n, "endpoint") is not None and not _literal(_argumento(n, "endpoint")):
                    dinamico = True
                elif metodo in ("mount", "Mount", "Route") and _literal(_argumento(n, "name")):
                    nombres.add(_literal(_argumento(n, "name")))
        if "view_functions" in texto or "url_map" in texto:
            dinamico = True
    return nombres if (web and rutas and not dinamico) else None


def url_for_sin_ruta(*carpetas: Path) -> list[dict]:
    """`url_for('nombre')` de las plantillas que no corresponde a ninguna ruta de la web: [{"plantilla", "linea", "endpoint", "sugerencia"}].
    Con nombre de Blueprint (`auth.login`) solo se mira el último trozo. Solo habla si está seguro de cuáles son las rutas (rutas_de_la_web)."""
    nombres = rutas_de_la_web(*carpetas)
    if nombres is None:
        return []
    sueltos = {n.rsplit(".", 1)[-1] for n in nombres}
    hallazgos, vistos = [], set()
    for base, f in _archivos(carpetas, {".html", ".htm", ".jinja", ".j2"}, ("templates", "plantillas")):
        try:
            texto = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        texto = JINJA_SIN_CODIGO.sub(lambda m: "\n" * m.group(0).count("\n"), texto)
        for m in URL_FOR.finditer(texto):
            endpoint = m.group(2)
            ultimo = endpoint.rsplit(".", 1)[-1]
            if endpoint in nombres or ultimo in sueltos or ultimo == "static" or (f.relative_to(base).as_posix(), endpoint) in vistos:
                continue
            vistos.add((f.relative_to(base).as_posix(), endpoint))
            palabras = frozenset(endpoint.split("_"))
            parecidas = [s for s in sorted(sueltos) if frozenset(s.split("_")) == palabras and s != endpoint]
            parecidas = parecidas or difflib.get_close_matches(endpoint, sorted(sueltos - {"static"}), n=1, cutoff=0.6)
            hallazgos.append({"plantilla": f.relative_to(base).as_posix(), "linea": texto.count("\n", 0, m.start()) + 1,
                              "endpoint": endpoint, "sugerencia": parecidas[0] if parecidas else ""})
    return hallazgos


# Una ruta que lee `request.form["nombre_completo"]` y un formulario que no trae ese campo: Flask da 400 Bad Request (KeyError) en cada envío. En la veterinaria
# del usuario (4.13.8) el administrador no podía crear usuarios: el formulario de /usuarios/nuevo solo tenía username, password, rol y activo. Es estático y solo
# habla si está seguro: la ruta exige el campo siempre (no dentro de un if, un bucle ni un try), el formulario va seguro a esa ruta, y no hay JavaScript ni
# nombres dinámicos que puedan añadir campos.
CAMPOS_FORM_ABRE = re.compile(r"(?i)<form\b([^>]*)>")
CAMPOS_FORM_METODO = re.compile(r"""(?i)\bmethod\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""")
CAMPOS_FORM_ACCION = re.compile(r"""(?i)\baction\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""")
CAMPOS_URL_FOR = re.compile(r"""\burl_for\(\s*(["'])([A-Za-z_][\w.]*)\1""")
CAMPOS_ETIQUETA_REF = re.compile(r"(?s)\{%-?\s*(extends|include|import|from)\b(.*?)-?%\}")
CAMPOS_NOMBRE_DINAMICO = re.compile(r"""(?i)\bname\s*=\s*["']?[^"'>\s]*\{[{%]""")
CAMPOS_JS_ARMA = re.compile(r"""FormData|\.append\(|preventDefault|createElement\(\s*["'](?:input|select|textarea)|insertAdjacentHTML|"""
                            r"""\.setAttribute\(\s*["']name|\.name\s*=""")
CAMPOS_COMENTARIO_JINJA = re.compile(r"(?s)\{#.*?#\}")
CAMPOS_WTF = re.compile(r"(?m)^\s*(?:from|import)\s+(?:flask_wtf|wtforms)\b")
CAMPOS_SCRIPT_LOCAL = re.compile(r"""(?is)<script\b[^>]*?\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)')""")
# Lo que en una plantilla es código y puede nombrar un campo: scripts, expresiones y etiquetas de Jinja y atributos on...= (el resto es HTML plano)
CAMPOS_CODIGO = re.compile(r"""(?is)<script\b[^>]*>.*?</script\s*>|\{\{.*?\}\}|\{%.*?%\}|\bon\w+\s*=\s*(?:"[^"]*"|'[^']*')""")
CAMPOS_NOMBRE_ATRIBUTO = re.compile(r"""(?i)\bname\s*=\s*["']?([\w.-]+)""")
# En Jinja, literales que no nombran un campo: claves (session['usuario'], .get('rol')), lo comparado o buscado y el endpoint de url_for
CAMPOS_JINJA_NO_ES_CAMPO = re.compile(r"""(?<=[\w)\]])\[\s*(["'])[^"'\]]*\1\s*\]|(?:\.get|\burl_for)\(\s*(["'])[^"']*\2"""
                                      r"""|[=!]=\s*(["'])[^"']*\3|(["'])[^"']*\4(?=\s*(?:[=!]=|(?:not\s+)?in\b))""")
CAMPOS_SI_POST = re.compile(r"""^(?:request\.method\s*==\s*["']POST["']|["']POST["']\s*==\s*request\.method)$""")
CAMPOS_BLOQUE_EN_FORM = re.compile(r"(?is)<form\b(?:(?!</form).)*?\{%-?\s*block\b")
# Lo que dice una rama que rechaza lo escrito (su aviso, su categoría), para no confundirla con una que termina bien
CAMPOS_RECHAZO = re.compile(r"(?i)\bfalta|ya (?:existe|est[aá])|no (?:se )?(?:pued|existe|encontr|hay|coincid|es v[aá]lid)|inv[aá]lid|\berror\b"
                            r"|\bdanger\b|\bwarning\b|obligatori|requerid|\bdebe|\belige\b|\bescribe\b|incorrect|insuficiente")


def _es_request_form(nodo) -> bool:
    return isinstance(nodo, ast.Attribute) and nodo.attr == "form" and isinstance(nodo.value, ast.Name) and nodo.value.id == "request"


def _nombre_llamado(llamada: ast.Call) -> str:
    return getattr(llamada.func, "id", getattr(llamada.func, "attr", ""))


# Llamadas con las que se busca algo: `existe = db.execute(..., request.form["codigo"]).fetchone()` no es el campo, es lo encontrado
CAMPOS_BUSCA = {"execute", "fetchone", "fetchall", "first", "one", "one_or_none", "scalar", "count", "exists", "filter", "filter_by"}
# Lo que delata a una rama que hace el trabajo antes de volver (guarda, borra, cambia la sesión) y no solo avisa
CAMPOS_SQL_ESCRIBE = re.compile(r"(?i)^\s*(?:insert\s+(?:or\s+\w+\s+)?into|update\s+\S+\s+set|delete\s+from|replace\s+into)\b")
CAMPOS_SOLO_AVISA = re.compile(r"(?i)(?:^|_)(?:flash|print|abort|close|rollback|debug|info|warn|warning|error|errores|exception|critical|"
                               r"log|logger|avis\w*|notif\w*|alert\w*|mensaje\w*|append|extend)(?:_|$)")


def _rama_guarda(sentencias) -> bool:
    for n in (x for s in sentencias for x in ast.walk(s)):
        if isinstance(n, ast.Call) and (_nombre_llamado(n) == "commit" or _nombre_llamado(n) == "flash" and "success" in map(_literal, n.args[1:])):
            return True
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and CAMPOS_SQL_ESCRIBE.match(n.value):
            return True
        if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call) and not CAMPOS_SOLO_AVISA.search(_nombre_llamado(n.value)):
            return True  # una llamada de la que no se usa el resultado: `borrar(pid)`
        if isinstance(n, (ast.Subscript, ast.Attribute)) and isinstance(n.ctx, (ast.Store, ast.Del)) and getattr(n.value, "id", "") == "session":
            return True
    return False


def _parametros_y_del_formulario(funcion) -> tuple[set[str], dict[str, bool]]:
    """Los argumentos de la ruta y las variables que salen de request.form (True: es lo que se encontró buscando con él)."""
    args = funcion.args
    parametros = {a.arg for a in args.posonlyargs + args.args + args.kwonlyargs}
    del_formulario = {}
    for n in ast.walk(funcion):
        if isinstance(n, ast.Assign) and any(_es_request_form(x) for x in ast.walk(n.value)):
            busca = any(isinstance(x, ast.Call) and _nombre_llamado(x) in CAMPOS_BUSCA for x in ast.walk(n.value))
            del_formulario.update({t.id: busca for t in n.targets if isinstance(t, ast.Name)})
    return parametros, del_formulario


def _vuelve(si: ast.If) -> bool:
    ultima = si.body[-1]
    return isinstance(ultima, ast.Return) and isinstance(ultima.value, ast.Call) and _nombre_llamado(ultima.value) in ("redirect", "jsonify")


def _clave_del_atajo(si: ast.If) -> tuple[str, str | None] | None:
    """`if "eliminar" in request.form:` (o `request.form["accion"] == "eliminar"`) que guarda y vuelve: la clave que lleva por esa rama y, si la
    compara, con qué valor."""
    test = si.test
    if not (isinstance(test, ast.Compare) and len(test.ops) == 1 and _vuelve(si) and _rama_guarda(si.body)):
        return None
    if isinstance(test.ops[0], ast.In) and _es_request_form(test.comparators[0]):
        return (_literal(test.left), None) if _literal(test.left) else None
    if isinstance(test.ops[0], ast.Eq) and isinstance(test.left, ast.Subscript) and _es_request_form(test.left.value):
        clave, valor = _literal(test.left.slice), _literal(test.comparators[0])
        return (clave, valor) if clave and valor else None
    return None


def _manda_siempre_otra_cosa(formulario: str, clave: str, valor: str) -> bool:
    """El alta con `<input type="hidden" name="accion" value="crear">` no va por `accion == "eliminar"`: todo lo que manda esa clave tiene un
    valor fijo y es otro."""
    etiquetas = re.findall(rf"""(?is)<(?:input|button)\b[^>]*?\bname\s*=\s*["']?{re.escape(clave)}(?![\w.-])[^>]*>""", formulario)
    fijos = [re.search(r"""(?i)\bvalue\s*=\s*["']([^"'{}]*)["']""", e) for e in etiquetas]
    return bool(fijos) and all(v and v.group(1) != valor for v in fijos)


def _sale_por_otro_camino(si: ast.If, parametros: set[str], del_formulario: dict[str, bool], atajos_paran: bool = False) -> bool:
    """`if pid: guardar(); return redirect(...)`: la misma ruta edita y da de alta, y lo que viene después solo se lee al dar de alta.
    Un atajo (`_clave_del_atajo`) solo aparta al formulario que manda su clave: para los demás se sigue leyendo (`atajos_paran`: para aquel)."""
    if not _vuelve(si):
        return False
    if _clave_del_atajo(si):
        return atajos_paran
    guarda = _rama_guarda(si.body)  # «Cliente eliminado» con la categoría «danger» ha borrado: no rechaza nada
    if not guarda and any(isinstance(c, ast.Constant) and isinstance(c.value, str) and CAMPOS_RECHAZO.search(c.value)
                          for s in si.body for c in ast.walk(s)):
        return False  # rechaza lo escrito y vuelve: no es otro camino
    test = si.test
    if guarda:  # `pid and pid.isdigit()`, `int(pid or 0) > 0`, `"eliminar" not in request.form`: basta con que pregunte por lo que llega
        return any(_es_request_form(n) or isinstance(n, ast.Name) and (n.id in parametros or n.id in del_formulario) for n in ast.walk(test))
    negado = isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not)
    if negado:
        test = test.operand
    if (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], (ast.Is, ast.IsNot, ast.Eq, ast.NotEq))
            and isinstance(test.comparators[0], ast.Constant)):
        if isinstance(test.ops[0], (ast.Is, ast.Eq)) and test.comparators[0].value in ("", None):
            negado = not negado  # `== ""` y `is None` preguntan si falta
        test = test.left
    if isinstance(test, ast.Name):
        return test.id in parametros or (not negado and test.id in del_formulario and not del_formulario[test.id])
    return not negado and _clave_del_get(test) is not None


def _form_exigidos(funcion, atajos_paran: bool = False) -> set[str]:
    """Campos `request.form["k"]` que la función lee siempre que se hace el POST (sin if, bucle, try ni expresión condicional de por medio)
    y que no se comprueban en ningún sitio de la función (`"k" in request.form`, `request.form.get("k")`)."""
    protegidos = set()
    for n in ast.walk(funcion):
        if isinstance(n, ast.Compare) and any(_es_request_form(c) for c in n.comparators) and _literal(n.left):
            protegidos.add(_literal(n.left))
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and _es_request_form(n.func.value) and n.args and _literal(n.args[0]):
            protegidos.add(_literal(n.args[0]))
    exigidos: set[str] = set()
    condicionales = (ast.IfExp, ast.BoolOp, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.NamedExpr)
    saltar = (ast.For, ast.AsyncFor, ast.While, ast.Try, getattr(ast, "TryStar", ast.Try), ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Match)

    def expresion(nodo) -> None:
        if isinstance(nodo, condicionales):
            return
        if isinstance(nodo, ast.Subscript) and _es_request_form(nodo.value) and _literal(nodo.slice):
            exigidos.add(_literal(nodo.slice))
        for hijo in ast.iter_child_nodes(nodo):
            expresion(hijo)

    parametros, del_formulario = _parametros_y_del_formulario(funcion)

    def cuerpo(sentencias) -> bool:  # True: desde aquí ya no se lee siempre
        for s in sentencias:
            if isinstance(s, ast.If):
                if CAMPOS_SI_POST.match(ast.unparse(s.test).strip()):
                    if cuerpo(s.body):
                        return True
                elif _sale_por_otro_camino(s, parametros, del_formulario, atajos_paran):
                    return True
            elif isinstance(s, ast.With):
                if cuerpo(s.body):
                    return True
            elif not isinstance(s, saltar):
                expresion(s)
        return False

    cuerpo(funcion.body)
    return exigidos - protegidos


def _clave_del_get(nodo) -> str | None:
    """`request.form.get("k")` (o con un valor por defecto vacío, y con .strip()/.lower()/.upper()/.title() encadenados): "k". Con un valor
    por defecto que no sea vacío el campo es opcional (`get("rol", "empleado")`): None."""
    while (isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Attribute) and nodo.func.attr in ("strip", "lower", "upper", "title")
           and not nodo.args):
        nodo = nodo.func.value
    if not (isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Attribute) and nodo.func.attr == "get"
            and _es_request_form(nodo.func.value) and nodo.args and not nodo.keywords and len(nodo.args) <= 2):
        return None
    if len(nodo.args) == 2 and not (isinstance(nodo.args[1], ast.Constant) and not nodo.args[1].value):
        return None
    return _literal(nodo.args[0])


# Las ayudas de un proyecto (el de la base: nucleo/formulario.py) que rechazan el campo vacío: `texto(request.form.get("puesto"), "puesto")`.
# Solo cuenta la que lanza por todos sus caminos cuando el valor llega vacío: se recorre su código con ese valor, sin ejecutarlo.
CAMPOS_AYUDAS = ("texto", "numero", "positivo", "dinero", "identificador", "opcion", "fecha")
_NO_SE = object()  # cualquier valor que no se puede saber sin ejecutar el proyecto
_METODOS_DE_TEXTO = ("strip", "lstrip", "rstrip", "lower", "upper", "title", "capitalize", "split", "replace", "join", "isdigit", "isdecimal",
                     "isnumeric", "startswith", "endswith")
_COMPARAR = {ast.Is: operator.is_, ast.IsNot: operator.is_not, ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
             ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge, ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}


class _Lanza(Exception):
    """Con el campo vacío, esa línea falla seguro."""


class _ConElVacio:
    """Recorre las ayudas de un proyecto con los valores que les llegan."""

    def __init__(self, funciones: dict):
        self.funciones, self.pasos, self.hondo = funciones, 400, 0

    def parametros(self, definicion: ast.FunctionDef, posiciones: list, nombrados: dict) -> dict:
        args = definicion.args
        posicionales = [a.arg for a in args.posonlyargs + args.args]
        sabidos = {a: _NO_SE for a in posicionales + [a.arg for a in args.kwonlyargs]}
        por_defecto = list(zip(posicionales[len(posicionales) - len(args.defaults):], args.defaults))
        for nombre, d in por_defecto + [(a.arg, d) for a, d in zip(args.kwonlyargs, args.kw_defaults) if d is not None]:
            sabidos[nombre] = self.valor(d, {})
        sabidos.update(zip(posicionales, posiciones))
        sabidos.update(nombrados)
        return sabidos

    def lanza_siempre(self, sentencias: list, env: dict) -> bool:
        """¿Todos los caminos acaban en error? Un `return`, o llegar al final, es un camino que acepta el vacío."""
        self.pasos -= 1
        if not sentencias or self.pasos < 0:
            return False
        s, resto = sentencias[0], list(sentencias[1:])
        try:
            if isinstance(s, ast.Raise):
                return True
            if isinstance(s, ast.Return):
                if s.value is not None:
                    self.valor(s.value, env)
                return False
            if isinstance(s, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                nuevo = _NO_SE if s.value is None else self.valor(s.value, env)
                env = dict(env)
                for destino in s.targets if isinstance(s, ast.Assign) else [s.target]:
                    for x in ast.walk(destino):
                        if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store):
                            env[x.id] = nuevo if x is destino and not isinstance(s, ast.AugAssign) else _NO_SE
            elif isinstance(s, ast.Expr):
                self.valor(s.value, env)
            elif isinstance(s, ast.If):
                cierto = self.verdad(s.test, env)
                if cierto is not None:
                    return self.lanza_siempre(list(s.body if cierto else s.orelse) + resto, env)
                return self.lanza_siempre(list(s.body) + resto, env) and self.lanza_siempre(list(s.orelse) + resto, env)
            elif isinstance(s, ast.Try):
                if self.lanza_siempre(s.body, env):  # el cuerpo falla seguro: deciden los except
                    return all(self.lanza_siempre(list(h.body) + s.finalbody + resto, env) for h in s.handlers)
                return self.lanza_siempre(list(s.body) + s.orelse + s.finalbody + resto, env)
            elif isinstance(s, ast.With):
                return self.lanza_siempre(list(s.body) + resto, env)
            elif not isinstance(s, (ast.Pass, ast.Import, ast.ImportFrom)):
                return False
        except _Lanza:
            return True
        return self.lanza_siempre(resto, env)

    def verdad(self, nodo, env: dict) -> bool | None:
        if isinstance(nodo, ast.BoolOp):
            es_o, duda = isinstance(nodo.op, ast.Or), False
            for v in nodo.values:
                try:
                    x = self.verdad(v, env)
                except _Lanza:
                    if not duda:
                        raise
                    x = None  # quizá ni se llega a evaluar
                if x is es_o:
                    return es_o
                duda = duda or x is None
            return None if duda else not es_o
        if isinstance(nodo, ast.UnaryOp) and isinstance(nodo.op, ast.Not):
            x = self.verdad(nodo.operand, env)
            return None if x is None else not x
        x = self.valor(nodo, env)
        return None if x is _NO_SE else bool(x)

    def valor(self, nodo, env: dict):
        if isinstance(nodo, ast.Constant):
            return nodo.value
        if isinstance(nodo, ast.Name):
            return env.get(nodo.id, _NO_SE)
        if isinstance(nodo, ast.BoolOp):
            x = _NO_SE
            for v in nodo.values:
                x = self.valor(v, env)
                if x is _NO_SE or bool(x) is isinstance(nodo.op, ast.Or):
                    return x
            return x
        if isinstance(nodo, ast.UnaryOp):
            x = self.valor(nodo.operand, env)
            if x is _NO_SE:
                return x
            if isinstance(nodo.op, ast.Not):
                return not x
            return -x if isinstance(nodo.op, ast.USub) and isinstance(x, (int, float)) else _NO_SE
        if isinstance(nodo, ast.Compare) and len(nodo.ops) == 1:
            return self.comparacion(self.valor(nodo.left, env), nodo.ops[0], self.valor(nodo.comparators[0], env))
        if isinstance(nodo, ast.IfExp):
            cierto = self.verdad(nodo.test, env)
            return _NO_SE if cierto is None else self.valor(nodo.body if cierto else nodo.orelse, env)
        if isinstance(nodo, (ast.Tuple, ast.List, ast.Set)):
            elementos = [self.valor(e, env) for e in nodo.elts]
            return _NO_SE if _NO_SE in elementos else tuple(elementos)
        return self.llamada(nodo, env) if isinstance(nodo, ast.Call) else _NO_SE

    def comparacion(self, a, op, b):
        if isinstance(op, (ast.In, ast.NotIn)) and b is _NO_SE and a in ("", None):
            return isinstance(op, ast.NotIn)  # una lista de opciones que no se ve aquí: el vacío no es una de ellas
        if a is _NO_SE or b is _NO_SE:
            sabido, mayor = (a, ast.Gt) if b is _NO_SE else (b, ast.Lt)
            return False if sabido == 0 and isinstance(op, mayor) else _NO_SE  # `len(vacío) > máximo`
        try:
            return _COMPARAR[type(op)](a, b)
        except TypeError:
            raise _Lanza from None

    def llamada(self, nodo: ast.Call, env: dict):
        args = [self.valor(a, env) for a in nodo.args]
        nombrados = {k.arg: self.valor(k.value, env) for k in nodo.keywords if k.arg}
        nombre = _nombre_llamado(nodo)
        if nombre == "abort":
            raise _Lanza
        if isinstance(nodo.func, ast.Attribute):
            base = self.valor(nodo.func.value, env)
            if nombre in _METODOS_DE_TEXTO and base is None:
                raise _Lanza  # None.strip()
            if nombre in _METODOS_DE_TEXTO and isinstance(base, str) and _NO_SE not in args and not nombrados:
                try:
                    return getattr(base, nombre)(*args)
                except (TypeError, ValueError):
                    return _NO_SE
            if nombre in ("fromisoformat", "strptime") and args[:1] == [""]:
                raise _Lanza
            if (getattr(nodo.func.value, "id", "") == "re" and nombre in ("match", "fullmatch", "search") and len(args) == 2
                    and all(isinstance(a, str) for a in args) and args[1] == ""):
                try:
                    return bool(getattr(re, nombre)(*args)) or None
                except re.error:
                    return _NO_SE
        if nombre == "str" and not nombrados and len(args) < 2:
            return "" if not args else _NO_SE if args[0] is _NO_SE else str(args[0])
        if nombre == "len" and len(args) == 1 and isinstance(args[0], (str, list, tuple)):
            return len(args[0])
        if nombre in ("int", "float", "Decimal") and args and args[0] is not _NO_SE:
            try:
                return {"int": int, "float": float, "Decimal": Decimal}[nombre](args[0])
            except (TypeError, ValueError, ArithmeticError):
                raise _Lanza from None
        # positivo() y dinero() llaman a numero(): se sigue con lo que le pasen
        if isinstance(nodo.func, ast.Name) and nombre in self.funciones and self.hondo < 3 and args and args[0] is not _NO_SE and not args[0]:
            self.hondo += 1
            try:
                if all(self.lanza_siempre(d.body, self.parametros(d, args, nombrados)) for d in self.funciones[nombre]):
                    raise _Lanza
            finally:
                self.hondo -= 1
        return _NO_SE


def _funciones_del_proyecto(arboles) -> dict[str, list[ast.FunctionDef]]:
    funciones: dict[str, list[ast.FunctionDef]] = {}
    for arbol in arboles:
        for n in arbol.body:
            if isinstance(n, ast.FunctionDef):
                funciones.setdefault(n.name, []).append(n)
    return funciones


def _ayuda_exige(llamada: ast.Call, vacio, funciones: dict) -> bool:
    """¿Esta llamada rechaza el campo vacío? `vacio=0`, `obligatorio=False`, `requerido=False`... hacen que la ayuda lo acepte. Con dos
    definiciones del mismo nombre, las dos tienen que rechazarlo."""
    definiciones = funciones.get(_nombre_llamado(llamada))
    if (not definiciones or _nombre_llamado(llamada) not in CAMPOS_AYUDAS or any(isinstance(a, ast.Starred) for a in llamada.args)
            or any(k.arg is None for k in llamada.keywords)):
        return False
    recorrido = _ConElVacio(funciones)
    try:
        posiciones = [vacio] + [recorrido.valor(a, {}) for a in llamada.args[1:]]
        nombrados = {k.arg: recorrido.valor(k.value, {}) for k in llamada.keywords}
        return all(recorrido.lanza_siempre(d.body, recorrido.parametros(d, posiciones, nombrados)) for d in definiciones)
    except (_Lanza, RecursionError):
        return False


def _vacio_del_get(nodo):
    """Lo que llega si el formulario no manda el campo: None, el valor por defecto de get(), o "" tras .strip() y compañía."""
    if nodo.func.attr != "get":
        return ""
    return nodo.args[1].value if len(nodo.args) == 2 else None


def _form_validados(funcion, funciones: dict | None = None, atajos_paran: bool = False) -> set[str]:
    """Campos que la función lee con `request.form.get("k")` en una variable y rechaza si vienen vacíos, siempre que se hace el POST:
    `if not v: ... return|raise|abort` o `if not v or not w: ...` (con `or` cada uno es obligatorio; con `and`, ninguno). La ferretería (18)
    leía `password` y el formulario enviaba `contrasena`: cada envío acababa en «usuario y contraseña son obligatorios».
    También los que pasa a una ayuda que rechaza el vacío (ver _ayuda_exige)."""
    funciones = funciones or {}
    variables: dict[str, tuple] = {}  # variable -> (campo, lo que vale si el formulario no lo manda)
    parametros, del_formulario = _parametros_y_del_formulario(funcion)
    validados: set[str] = set()

    def rechaza(sentencias) -> bool:
        return any(isinstance(s, (ast.Return, ast.Raise)) or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Call)
                                                              and getattr(s.value.func, "id", getattr(s.value.func, "attr", "")) == "abort")
                   for s in sentencias)

    def vacias(test) -> list[str]:
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) and isinstance(test.operand, ast.Name):
            return [test.operand.id]
        if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
            return [v for x in test.values for v in vacias(x)]
        return []

    def por_ayuda(nodo) -> None:  # solo lo que se evalúa siempre
        if isinstance(nodo, (ast.IfExp, ast.BoolOp, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            return
        if isinstance(nodo, ast.Call) and nodo.args:
            valor = nodo.args[0]
            if isinstance(valor, ast.Name):
                campo = variables.get(valor.id)
            else:
                clave = _clave_del_get(valor)
                campo = (clave, _vacio_del_get(valor)) if clave else None
            if campo and _ayuda_exige(nodo, campo[1], funciones):
                validados.add(campo[0])
        for hijo in ast.iter_child_nodes(nodo):
            por_ayuda(hijo)

    def olvida(sentencia) -> None:  # `if not cuando: cuando = hoy`: desde ahí la variable ya no es el campo del formulario
        for x in ast.walk(sentencia):
            if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store):
                variables.pop(x.id, None)

    def cuerpo(sentencias) -> bool:  # True: desde aquí ya no se hace siempre
        for s in sentencias:
            if isinstance(s, ast.If):
                if CAMPOS_SI_POST.match(ast.unparse(s.test).strip()):
                    if cuerpo(s.body):
                        return True
                    continue
                if rechaza(s.body) and not _rama_guarda(s.body):  # `if not pid: INSERT; return` es el alta, no un rechazo
                    validados.update(variables[v][0] for v in vacias(s.test) if v in variables)
                if _sale_por_otro_camino(s, parametros, del_formulario, atajos_paran):
                    return True
                olvida(s)
                continue
            if isinstance(s, ast.With):
                if cuerpo(s.body):
                    return True
                continue
            if isinstance(s, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Expr, ast.Return)):
                por_ayuda(s)
            olvida(s)
            if isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name):
                clave = _clave_del_get(s.value)
                if clave:
                    variables[s.targets[0].id] = (clave, _vacio_del_get(s.value))
        return False

    cuerpo(funcion.body)
    return validados


def _planos(arbol) -> dict[str, str]:
    """`bp = Blueprint("ventas", __name__)`: variable -> nombre del blueprint."""
    return {t.id: _literal(n.value.args[0]) for n in ast.walk(arbol)
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and _nombre_llamado(n.value) == "Blueprint"
            and n.value.args and _literal(n.value.args[0]) for t in n.targets if isinstance(t, ast.Name)}


def _plantillas_de_ayuda(nombre: str, locales: dict, vistas: set) -> set:
    """Lo que pinta una función del módulo, con las que ella llama (None: una plantilla que no es un literal)."""
    funcion = locales.get(nombre)
    if funcion is None or nombre in vistas:
        return set()
    vistas.add(nombre)
    salida = set()
    for c in ast.walk(funcion):
        if isinstance(c, ast.Call) and _nombre_llamado(c) == "render_template":
            salida.add(_literal(c.args[0]) if c.args else None)
        elif isinstance(c, ast.Call) and isinstance(c.func, ast.Name):
            salida |= _plantillas_de_ayuda(c.func.id, locales, vistas)
    return salida


def _vueltas(sentencias: list) -> list[str]:
    """Las funciones de `return ayuda(...)` en el cuerpo o bajo `if request.method`; no las de una guarda (la página de «sin permiso»)."""
    salida = []
    for s in sentencias:
        if isinstance(s, ast.Return):
            v = s.value.elts[0] if isinstance(s.value, ast.Tuple) and s.value.elts else s.value
            if isinstance(v, ast.Call) and isinstance(v.func, ast.Name):
                salida.append(v.func.id)
        elif isinstance(s, ast.If) and re.fullmatch(r"request\.method [=!]= '(?:GET|POST)'", ast.unparse(s.test)):
            salida += _vueltas(s.body) + _vueltas(s.orelse)
    return salida


def _rutas_con_exigidos(carpetas) -> tuple[list[dict], dict[str, int], dict[str, int]] | None:
    """Las rutas Flask que aceptan POST y leen campos con request.form["k"], y cuántas rutas hay por nombre de endpoint y por «blueprint.endpoint»
    (para saber si url_for es ambiguo).
    None si la web usa flask_wtf/wtforms (sus campos no se ven en la plantilla)."""
    rutas, por_endpoint, arboles = [], {}, []
    for _, f in _archivos(carpetas, {".py"}):
        try:
            if f.stat().st_size > 400_000:
                continue
            texto = f.read_text(encoding="utf-8", errors="replace")
            arbol = ast.parse(texto)
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue
        if CAMPOS_WTF.search(texto):
            return None
        arboles.append(arbol)
    funciones = _funciones_del_proyecto(arboles)
    fijas: set[str] = set()  # las reglas de app sin <> que reciben POST
    por_clave: dict[str, int] = {}
    importados: dict[str, set[str]] = {}  # el blueprint puede estar en otro archivo que sus rutas
    for arbol in arboles:
        for variable, nombre in _planos(arbol).items():
            importados.setdefault(variable, set()).add(nombre)
    for arbol in arboles:
        apps, planos = set(), _planos(arbol)
        por_url: dict[tuple[str, str], list] = {}  # (app o blueprint, regla) -> [(endpoint, plantillas)] de las funciones de esa URL
        del_archivo = []
        locales = {n.name: n for n in arbol.body if isinstance(n, ast.FunctionDef)
                   and not any(isinstance(d, ast.Call) and getattr(d.func, "attr", "") in RUTA_METODOS for d in n.decorator_list)}
        for n in ast.walk(arbol):
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call):
                llamada = n.value.func
                if (llamada.attr if isinstance(llamada, ast.Attribute) else getattr(llamada, "id", "")) == "Flask":
                    apps.update(t.id for t in n.targets if isinstance(t, ast.Name))
        for n in ast.walk(arbol):
            if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            reglas_post, endpoint, es_ruta, desconocida, urls, claves, sirve_get = [], n.name, False, False, [], set(), False
            for d in n.decorator_list:
                if not (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in RUTA_METODOS):
                    continue
                es_ruta = True
                endpoint = _literal(_argumento(d, "endpoint")) or _literal(_argumento(d, "name")) or endpoint
                dueno = getattr(d.func.value, "id", "")
                plano = planos.get(dueno) or (min(importados[dueno]) if len(importados.get(dueno, ())) == 1 else None)
                if plano and dueno not in apps:
                    claves.add(f"{plano}.{_literal(_argumento(d, 'endpoint')) or n.name}")
                regla = _literal(d.args[0]) if d.args else None
                if regla is not None:
                    urls.append((ast.unparse(d.func.value), regla))
                if d.func.attr == "route":
                    metodos = _argumento(d, "methods")
                    if metodos is None:
                        sirve_get = True
                        continue
                    if not isinstance(metodos, (ast.List, ast.Tuple, ast.Set)) or not all(_literal(e) for e in metodos.elts):
                        desconocida = True
                        continue
                    lleva_post = any(_literal(e).upper() == "POST" for e in metodos.elts)
                    sirve_get = sirve_get or any(_literal(e).upper() == "GET" for e in metodos.elts)
                else:
                    lleva_post = d.func.attr == "post"
                    sirve_get = sirve_get or d.func.attr == "get"
                if lleva_post and regla is not None:
                    reglas_post.append((regla, isinstance(d.func.value, ast.Name) and d.func.value.id in apps))
            if not es_ruta:
                continue
            por_endpoint[endpoint] = por_endpoint.get(endpoint, 0) + 1
            fijas.update(regla.rstrip("/") for regla, es_app in reglas_post if es_app and "<" not in regla)
            for clave in claves:
                por_clave[clave] = por_clave.get(clave, 0) + 1
            exigidos = _form_exigidos(n) if reglas_post and not desconocida else set()
            validados = _form_validados(n, funciones) - exigidos if reglas_post and not desconocida else set()
            dibuja = {_literal(c.args[0]) for c in ast.walk(n) if isinstance(c, ast.Call) and c.args and _literal(c.args[0])
                      and getattr(c.func, "id", getattr(c.func, "attr", "")) == "render_template"}
            for ayuda in _vueltas(n.body) if sirve_get else []:  # `return _pantalla("compra")`: solo si la ayuda pinta una sola plantilla
                suyas = _plantillas_de_ayuda(ayuda, locales, set())
                if len(suyas) == 1 and None not in suyas:
                    dibuja |= suyas
            for url in urls:
                por_url.setdefault(url, []).append((endpoint, dibuja, claves))
            if exigidos or validados:
                atajos = {_clave_del_atajo(s) for s in ast.walk(n) if isinstance(s, ast.If)} - {None}
                # al formulario que va por un atajo solo se le pide lo que se lee antes de él
                antes = _form_exigidos(n, True) | _form_validados(n, funciones, True) if atajos else set()
                del_archivo.append(({"funcion": n.name, "endpoint": endpoint, "reglas": reglas_post, "exigidos": exigidos,
                                     "validados": validados, "dibuja": set(dibuja), "fijas": fijas, "atajos": atajos, "antes": antes}, urls))
        # La base separa el GET que pinta el formulario (orden_nueva) del POST que lo recibe en la misma URL (crear_orden)
        for ruta, urls in del_archivo:
            vecinas = [v for url in urls for v in por_url[url]]
            ruta["dibuja"].update(*[d for _, d, _ in vecinas])
            ruta["alias"] = {e.rsplit(".", 1)[-1] for e, _, _ in vecinas}
            ruta["claves"] = {c for _, _, suyas in vecinas for c in suyas}
            rutas.append(ruta)
    return rutas, por_endpoint, por_clave


def _recibe(regla: str, literal: str, fijas: set[str]) -> bool:
    """¿Recibe esta regla lo enviado a esa dirección? Como Flask: `<int:id>` solo cifras (no «nuevo») y una regla sin <> gana a `<id>`."""
    if "<" in regla and literal.rstrip("/") in fijas:
        return False
    trozos = re.split(r"(<[^>]+>)", regla.rstrip("/"))  # los impares son los convertidores
    patron = "".join((r"\d+" if t.startswith("<int:") else "[^/]+") if i % 2 else re.escape(t) for i, t in enumerate(trozos))
    return bool(re.fullmatch(patron + "/?", literal))


def _va_a_otra_parte(atributos: str, r: dict) -> bool:
    """El formulario con estos atributos envía claramente a otro sitio que la ruta r: es GET, o su action lleva a otra ruta."""
    if "{%" in atributos or atributos.count("{{") != atributos.count("}}"):
        return False
    metodo = CAMPOS_FORM_METODO.search(atributos)
    metodo = next((g for g in metodo.groups() if g), "").strip().lower() if metodo else ""
    if metodo != "post":
        return "{" not in metodo
    accion = CAMPOS_FORM_ACCION.search(atributos)
    accion = next((g for g in accion.groups() if g is not None), "").strip() if accion else ""
    if not accion or " if " in accion:
        return False
    urls = CAMPOS_URL_FOR.findall(accion)
    if urls:
        return len(urls) == 1 and urls[0][1].rsplit(".", 1)[-1] not in {r["endpoint"].rsplit(".", 1)[-1], *r["alias"]}
    if not accion.startswith("/"):
        return False
    literal = re.sub(r"\{\{.*?\}\}", "0", accion.split("?")[0].split("#")[0])
    return all(es_app and not _recibe(regla, literal, r["fijas"]) for regla, es_app in r["reglas"])


def _sin_otros_formularios(texto: str, r: dict, propio: tuple[int, int] | None) -> str:
    """El texto sin los formularios que envían a otra parte: el name="precio" del modal de editar no es del alta. `propio`: tramo del que se mira."""
    guiones = [m.span() for m in re.finditer(r"(?is)<script\b[^>]*>.*?</script\s*>", texto)]
    trozos, desde = [], 0
    for m in CAMPOS_FORM_ABRE.finditer(texto):
        fin = texto.lower().find("</form", m.end())
        if (fin < 0 or m.start() < desde or "<form" in texto[m.end():fin].lower() or any(a <= m.start() < b for a, b in guiones)
                or (propio and m.start() <= propio[1] and fin >= propio[0]) or not _va_a_otra_parte(m.group(1), r)
                or re.search(r"(?i)\bform(?:action|method)\b", texto[m.start():fin])):
            continue
        trozos.append(texto[desde:m.start()])
        desde = fin
    return " ".join(trozos + [texto[desde:]])


def campos_sin_formulario(*carpetas: Path, motivos: dict | None = None) -> list[dict]:
    """Campos que una ruta exige con `request.form["k"]` y que el formulario que envía a esa ruta no tiene:
    [{"plantilla", "linea", "ruta", "funcion", "campo"}]. Solo habla si está seguro (ver el comentario de arriba).
    `motivos`, si se da, cuenta por qué se calló cada formulario (para medir el alcance)."""
    def nota(clave: str, n: int = 1) -> None:
        if motivos is not None:
            motivos[clave] = motivos.get(clave, 0) + n

    if rutas_de_la_web(*carpetas) is None:
        nota("web_no_segura")
        return []
    leidas = _rutas_con_exigidos(carpetas)
    if leidas is None:
        nota("wtforms")
        return []
    if not leidas[0]:
        nota("sin_rutas_con_exigidos")
        return []
    rutas, por_endpoint, por_clave = leidas
    nota("rutas_con_exigidos", len(rutas))
    plantillas, bases = _plantillas_por_clave(carpetas)
    textos: dict[Path, str] = {}

    def texto(f: Path) -> str:
        if f not in textos:
            try:
                textos[f] = CAMPOS_COMENTARIO_JINJA.sub(lambda m: "\n" * m.group(0).count("\n"), f.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                textos[f] = ""
        return textos[f]

    def cierre(f: Path, padres: bool, visto: set | None = None) -> list[Path] | None:
        """La plantilla y lo que lleva dentro (include, import, from y, si padres, extends). None si alguna referencia no se puede seguir."""
        visto = set() if visto is None else visto
        if f in visto:
            return []
        visto.add(f)
        salida = [f]
        for m in CAMPOS_ETIQUETA_REF.finditer(texto(f)):
            if m.group(1) == "extends" and not padres:
                continue
            ref = re.match(r"""\s*(["'])([^"']+)\1(.*)$""", m.group(2), re.DOTALL)
            if not ref or re.search(r"\b(?:if|else)\b|[~+\[]", ref.group(3)):
                return None
            destino = plantillas.get(ref.group(2))
            resto = cierre(destino, padres, visto) if destino is not None else None
            if resto is None:
                return None
            salida += resto
        return salida

    js_por_nombre: dict[str, list[Path]] = {}

    def js_de(archivos_: list[Path]) -> list[str]:
        """Los textos de los .js del proyecto que esas plantillas cargan con <script src=...> (m4148_neg4: static/js/ventas.js crea el campo
        oculto `items` al enviar y la plantilla no lo tiene)."""
        if not js_por_nombre:
            js_por_nombre["."] = []
            for _, j in _archivos(carpetas, {".js"}):
                js_por_nombre.setdefault(j.name, []).append(j)
        salida: list[str] = []
        for a in archivos_:
            for m in CAMPOS_SCRIPT_LOCAL.finditer(texto(a)):
                nombres = re.findall(r"([\w.-]+\.js)\b", m.group(1) if m.group(1) is not None else m.group(2))
                for j in js_por_nombre.get(nombres[-1], []) if nombres else []:
                    try:
                        if j.stat().st_size <= 400_000:
                            salida.append(j.read_text(encoding="utf-8", errors="replace"))
                    except OSError:
                        continue
        return salida

    def tiene(archivos_: list[Path], campo: str, vistas: list[str]) -> bool:
        c = re.escape(campo)  # el literal entre comillas solo cuenta en código: id="password", for=, placeholder= o type="password" no son el campo
        nombre, literal = rf"""(?i)\bname\s*=\s*["']?{c}(?![\w.-])""", rf"""["']{c}["']"""
        return (any(re.search(nombre, v) or re.search(literal, " ".join(  # en Jinja, ni una clave ni lo comparado
                    CAMPOS_JINJA_NO_ES_CAMPO.sub(" ", m.group(0)) if m.group(0).startswith("{") else m.group(0) for m in CAMPOS_CODIGO.finditer(v)))
                    for v in vistas)
                or any(re.search(nombre, t) or re.search(literal, t) for t in js_de(archivos_)))

    dibujadas: dict[int, set[Path]] = {}  # por ruta: los archivos que pinta su plantilla (ella y lo que incluye)
    for r in rutas:
        pintados = set()
        for nombre in r["dibuja"]:
            destino = plantillas.get(nombre)
            propios = cierre(destino, False) if destino is not None else None
            pintados |= set(propios or [])
        dibujadas[id(r)] = pintados

    extienden: dict[Path, list[Path]] = {}  # plantilla -> las que hacen extends de ella
    for f in bases:
        for m in CAMPOS_ETIQUETA_REF.finditer(texto(f)):
            ref = re.match(r"""\s*(["'])([^"']+)\1""", m.group(2)) if m.group(1) == "extends" else None
            if ref and plantillas.get(ref.group(2)) is not None:
                extienden.setdefault(plantillas[ref.group(2)], []).append(f)

    def descendientes(f: Path) -> list[Path]:
        salida, pendientes = [], [f]
        while pendientes:
            for hija in extienden.get(pendientes.pop(), []):
                if hija not in salida:
                    salida.append(hija)
                    pendientes.append(hija)
        return salida

    hallazgos, vistos = [], set()
    for f in sorted(bases):
        if "<form" not in texto(f).lower():
            continue
        propios, todos = cierre(f, False), cierre(f, True)
        if propios is None or todos is None:
            nota("plantilla_no_seguible")
            continue
        if CAMPOS_BLOQUE_EN_FORM.search(texto(f)):  # los campos de un formulario con {% block %} dentro pueden ponerlos las plantillas hijas
            hijas = [cierre(h, False) for h in descendientes(f)]
            if None in hijas:
                nota("plantilla_no_seguible")
                continue
            suyas = list(dict.fromkeys(a for h in hijas for a in h))
            propios, todos = propios + [a for a in suyas if a not in propios], todos + [a for a in suyas if a not in todos]
        if (any(CAMPOS_JS_ARMA.search(texto(a)) for a in propios) or any(CAMPOS_JS_ARMA.search(t) for t in js_de(propios))
                or any(CAMPOS_NOMBRE_DINAMICO.search(texto(a)) for a in todos)):
            nota("js_o_nombre_dinamico")
            continue
        rel = f.relative_to(bases[f]).as_posix()
        t = texto(f)
        for m in CAMPOS_FORM_ABRE.finditer(t):
            metodo = CAMPOS_FORM_METODO.search(m.group(1))
            if not metodo or next((g for g in metodo.groups() if g), "").strip().lower() != "post":
                nota("form_no_post")
                continue
            accion = CAMPOS_FORM_ACCION.search(m.group(1))
            accion = next((g for g in accion.groups() if g is not None), "").strip() if accion else ""
            uf = CAMPOS_URL_FOR.search(accion)
            if accion in ("", "#"):  # envía a la ruta que pinta esta plantilla
                destinos = [r for r in rutas if f in dibujadas[id(r)]]
            elif uf and uf.group(2) in por_clave:  # «ventas.anular»: el de ese blueprint, aunque compras tenga otro «anular»
                destinos = [r for r in rutas if uf.group(2) in r["claves"]] if por_clave[uf.group(2)] == 1 else []
            elif uf:
                ultimo = uf.group(2).rsplit(".", 1)[-1]
                hay = sum(v for e, v in por_endpoint.items() if e.rsplit(".", 1)[-1] == ultimo)
                destinos = [r for r in rutas if ultimo == r["endpoint"].rsplit(".", 1)[-1] or ultimo in r["alias"]] if hay == 1 else []
            elif accion.startswith("/"):
                literal = re.sub(r"\{\{.*?\}\}", "0", accion.split("?")[0].split("#")[0])
                destinos = [r for r in rutas if any(es_app and _recibe(regla, literal, r["fijas"]) for regla, es_app in r["reglas"])]
                destinos = destinos if len(destinos) == 1 else []
            else:
                destinos = []
            nota("form_post_con_ruta_exigente" if destinos else "form_post_sin_ruta_exigente")
            for r in destinos:
                aqui = todos + [a for a in dibujadas[id(r)] if a not in todos] if accion in ("", "#") else todos
                fin = t.lower().find("</form", m.end())
                suyos = list(dict.fromkeys(n for n in CAMPOS_NOMBRE_ATRIBUTO.findall(t[m.end(): fin if fin >= 0 else len(t)])
                                           if not re.search(r"(?i)csrf", n)))[:8]
                suelto = any(re.search(r"""(?i)(?<![\w.-])form\s*=\s*["'{]|\bhx-(?:include|vals)\b""", texto(a))  # entran campos de fuera
                             for a in aqui)
                vistas = [texto(a) if suelto else _sin_otros_formularios(texto(a), r, (m.start(), fin if fin >= 0 else len(t)) if a == f else None)
                          for a in aqui]
                tramo = t[m.start(): fin if fin >= 0 else len(t)]
                if suelto or re.search(r"\{%-?\s*(?:include|block|call)\b", tramo):
                    tramo = " ".join(vistas)
                por_atajo = any(tiene([], clave, [tramo]) and not (valor and _manda_siempre_otra_cosa(tramo, clave, valor))
                                for clave, valor in r["atajos"])
                for campo, tipo in sorted([(c, "indexa") for c in r["exigidos"]] + [(c, "valida") for c in r["validados"]]):
                    if por_atajo and campo not in r["antes"] or tiene(aqui, campo, vistas) or (rel, r["funcion"], campo) in vistos:
                        continue
                    vistos.add((rel, r["funcion"], campo))
                    hallazgos.append({"plantilla": rel, "linea": t.count("\n", 0, m.start()) + 1, "ruta": r["reglas"][0][0],
                                      "funcion": r["funcion"], "campo": campo, "tipo": tipo, "formulario": suyos})
    return hallazgos


# Una variable que la plantilla lee y que ninguna ruta le pasa: Jinja no da error, la lista sale vacía, el «if» es falso y el texto sale en blanco. En la
# veterinaria del usuario (4.13.8) los botones «Editar» y «💉 Vacuna» iban dentro de un `{% if can_edit %}` que nadie definía y el desplegable de vacunas
# iteraba `vacunas`, que la ruta no pasaba. La sonda (sondas/web_arranque.py, con el Python del proyecto) dice qué nombres de cada plantilla no define el
# entorno ni un procesador de contexto; aquí se mira, leyendo las render_template, si alguna ruta se los pasa.
RENDER_DINAMICO = re.compile(r"render_template_string|get_template\(|stream_template|select_template|\bTemplate\(|render_template\s+as\s")
IDENTIFICADOR = re.compile(r"[A-Za-z_]\w*")
JS_CARGA = re.compile(r"\bfetch\s*\(|XMLHttpRequest|\$\.(?:get|post|ajax|getJSON)\b|\baxios\b")  # una tabla que rellena JavaScript


def _plantillas_por_clave(carpetas) -> tuple[dict[str, Path | None], dict[Path, Path]]:
    """Las plantillas del proyecto por su nombre para render_template (la ruta después de la última carpeta templates; None si el nombre
    está repetido) y la carpeta base de cada archivo."""
    plantillas: dict[str, Path | None] = {}
    bases: dict[Path, Path] = {}
    for base, f in _archivos(carpetas, {".html", ".htm", ".jinja", ".j2"}, ("templates", "plantillas")):
        partes = f.relative_to(base).parts
        i = max(k for k, p in enumerate(partes[:-1]) if p in ("templates", "plantillas"))
        clave = "/".join(partes[i + 1:])
        plantillas[clave] = None if clave in plantillas else f
        bases[f] = base
    return plantillas, bases


def _lo_que_pasan_las_rutas(carpetas) -> tuple[dict[str, set[str]], set[str]] | None:
    """Por plantilla (literal de render_template): los nombres que alguna ruta le pasa, y las plantillas con `**` o argumentos de más
    (no se sabe qué reciben). None si alguna plantilla se pinta de forma que no se puede leer (nombre no literal, render_template_string...)."""
    pasan: dict[str, set[str]] = {}
    con_extra: set[str] = set()
    for _, f in _archivos(carpetas, {".py"}):
        try:
            if f.stat().st_size > 400_000:
                continue
            texto = f.read_text(encoding="utf-8", errors="replace")
            arbol = ast.parse(texto)
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue
        if RENDER_DINAMICO.search(texto):
            return None
        for n in ast.walk(arbol):
            if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) == "render_template":
                nombre = _literal(n.args[0]) if n.args else None
                if nombre is None:
                    return None
                pasan.setdefault(nombre, set())
                con_extra.update([nombre] if len(n.args) > 1 else [])
                for k in n.keywords:
                    if k.arg is None:
                        con_extra.add(nombre)
                    else:
                        pasan[nombre].add(k.arg)
    return pasan, con_extra


def _definidos_en_plantillas(carpetas) -> set[str]:
    """Nombres que alguna plantilla define con set, for, with, macro, import o from (lo que un padre o un include puede dar a la hija)."""
    nombres: set[str] = set()
    for _, f in _archivos(carpetas, {".html", ".htm", ".jinja", ".j2"}, ("templates", "plantillas")):
        try:
            texto = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in re.finditer(r"(?s)\{%-?\s*(set|for|with|macro|import|from|call)\b(.*?)-?%\}", texto):
            tipo, resto = m.groups()
            if tipo == "set":
                nombres.update(IDENTIFICADOR.findall(resto.split("=", 1)[0]))
            elif tipo == "for":
                nombres.update(IDENTIFICADOR.findall(re.split(r"\bin\b", resto, maxsplit=1)[0]))
            elif tipo == "with":
                nombres.update(re.findall(r"(\w+)\s*=(?!=)", resto))
            else:
                nombres.update(IDENTIFICADOR.findall(resto))
    return nombres


def variables_sin_pasar(sonda: list[dict], *carpetas: Path) -> list[dict]:
    """Nombres de plantilla que ninguna ruta pasa (`sonda`: lo que dijo web_arranque, [{"plantilla", "nombres": {nombre: {"linea", "uso"}}}]):
    [{"plantilla", "nombre", "linea", "uso", "pasan", "sugerencia", "con_js"}]. Solo habla de plantillas que alguna render_template pinta con su nombre
    literal y sin `**`, y solo si la web no pinta plantillas de otra forma."""
    if not sonda:
        return []
    leidas = _lo_que_pasan_las_rutas(carpetas)
    if leidas is None:
        return []
    pasan, con_extra = leidas
    definidos = _definidos_en_plantillas(carpetas)
    archivos, _ = _plantillas_por_clave(carpetas)
    hallazgos = []
    for entrada in sonda:
        plantilla = entrada["plantilla"]
        if plantilla not in pasan or plantilla in con_extra:
            continue
        try:
            con_js = bool(archivos.get(plantilla) and JS_CARGA.search(archivos[plantilla].read_text(encoding="utf-8", errors="replace")))
        except OSError:
            con_js = False
        for nombre, info in entrada["nombres"].items():
            if nombre in pasan[plantilla] or nombre in definidos:
                continue
            parecidas = difflib.get_close_matches(nombre, sorted(pasan[plantilla]), n=1, cutoff=0.6)
            hallazgos.append({"plantilla": plantilla, "nombre": nombre, "linea": info["linea"], "uso": info["uso"],
                              "pasan": sorted(pasan[plantilla]), "sugerencia": parecidas[0] if parecidas else "", "con_js": con_js})
    return hallazgos


MOTIVO_VENTA = {"sin_desplegable": "la prueba no encontró en ella ningún producto que elegir",
                "tarjetas": "la prueba pulsó el botón de un producto y el de cobrar, pero no vio que la venta quedara registrada", "vacio": "no ofrece ningún producto que elegir",
                "agotados": "todos sus productos salen sin existencias (stock 0) para la cuenta con la que se probó",
                "fuera": "la web lleva a otra página en vez de abrirla", "sin_guardar": "no se encontró el botón de guardar",
                "sin_envio": "al guardar no se envió nada al servidor",
                "sin_confirmar": "se envió, pero ni la lista de ventas ni las existencias cambiaron"}


def _motivo_venta(venta: dict | None, hay_productos: bool) -> str:
    """Por qué la prueba de la pantalla de vender no dice nada, ni bueno ni malo. Vacío si sí lo dice (m4311: se callaba, y una
    panadería en la que no se podía vender se entregó como terminada)."""
    if venta is None:
        return "no hay navegador (Edge o Chrome) con el que probarla"
    if venta["guardadas"] or venta["errores"] or venta["servidor"]:
        return ""
    ruta, estado = next(((a, e) for a, e in venta["estados"] if e in MOTIVO_VENTA), ("", ""))
    if not estado:
        return "no se encontró el formulario de la venta, o no dio tiempo"
    sin = " (no hay productos, y la prueba no pudo dar de alta ninguno desde la web)" if not hay_productos and estado != "agotados" else ""
    dicho = (venta.get("dichos") or {}).get(ruta)
    if dicho:
        return f"la pantalla {ruta}: {MOTIVO_VENTA[estado]}; la web responde «{dicho}»"
    return f"la pantalla {ruta}: {MOTIVO_VENTA[estado]}{sin}"


def _mostradores(r: _Recorrido, vistas: list[str]) -> list[str]:
    """Las páginas que venden sin llamarse «ventas»: un «+» o «Agregar» por producto (o su tarjeta, que se pulsa entera) y un botón de cobrar (m4314: estaba en la portada, y la
    venta se daba por no encontrada). Las tarjetas puede pintarlas un script: se mira el HTML entero."""
    salen = []
    for x in vistas[:25]:
        estado, _, pagina = r.pedir(x)
        textos = [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", b)).split()) for b in BOTON_HTML.findall(pagina)] if estado == 200 else []
        if (any(map(TARJETA_PRODUCTO.search, textos)) or TARJETA_HTML.search(pagina)) and any(COBRAR_BOTON.search(t) and not NO_VENDER.search(t) and not NO_TOCAR.search(t)
                                                             and not TARJETA_PRODUCTO.search(t) for t in textos):
            salen.append(x)
    return salen[:2]


def _probar_venta(r: _Recorrido, abrir, con_alta: bool = True) -> tuple[dict | None, str]:
    """Vende en la pantalla con la sesión de r. (lo que pasó, por qué no quedó probado): (None, "") si esta cuenta no ve dónde vender."""
    vistas = [x for x in dict.fromkeys(r.orden) if not CON_ID.search(x.split("?")[0])]
    alta = [x for x in vistas if VENTA_ALTA.search(x.split("?")[0])][:3]
    ventas = [x for x in vistas if VENTA_LISTA.search(x.split("?")[0])][:1]
    productos = [x for x in vistas if PRODUCTO_RUTA.search(x.split("?")[0]) and not FORMULARIO_RUTA.search(x.split("?")[0])][:1]
    try:
        # La lista de ventas solo si dice «nueva venta» en algún sitio (sin lanzar el navegador para nada).
        paneles = [x for x in ventas if NUEVA_VENTA.search(_visible(r.pedir(x)[2]))]
        # Si lo único que se da de alta es un pedido, el mostrador se prueba igual: un pedido no es una venta.
        mostrador = _mostradores(r, [x for x in vistas if x not in alta + productos]) \
            if not any(re.search(r"(?i)ventas?|sales?", x) for x in alta) else []
        paneles = mostrador + [x for x in paneles if x not in mostrador]
        hay_productos = lambda: _hay_productos(r) or any(PRECIO_DATO.search(r.pedir(x)[2]) for x in (paneles + alta)[:3])
        if not alta and not paneles:
            return None, ""
        if con_alta and not hay_productos():  # sin productos no se prueba la venta: se da de alta uno desde el formulario de la web
            _producto_de_prueba(r, time.time() + MAX_SEGUNDOS_PRODUCTO)
        hay = hay_productos()
        venta = _venta_en_pantalla(r.base, r.log, r.usuario, r.clave, abrir, time.time() + MAX_SEGUNDOS_VENTA, alta, hay,
                                   list(dict.fromkeys(ventas + productos + mostrador)), paneles, mostrador)
    except Exception as exc:  # una web rara no debe estropear el recorrido
        return None, f"la prueba falló por dentro ({type(exc).__name__})"
    return venta, _motivo_venta(venta, hay)


def _venta_de_otra_cuenta(venta: dict | None, motivo: str, sesiones: list[_Recorrido], abrir) -> tuple[dict | None, str]:
    """Lo que el administrador no pudo vender (o no ve dónde, o la web no le deja) se intenta con la primera cuenta que sí ve la pantalla: el cajero. Solo cuenta
    que se guarde o que el servidor falle; si no, se dice y queda sin probar. A quien la web le contesta que no puede vender (y le enseña
    el botón) se le anota, y se sigue con la siguiente cuenta: alguna tiene que poder (m4315: el repartidor y la dueña no, la cajera sí)."""
    sin_derecho = [x for x in (venta or {}).get("errores", []) if x.get("tipo") == "sin_derecho"]
    for e in sesiones:
        otra, por_que = _probar_venta(e, abrir, con_alta=False)
        if otra is None and not por_que or otra and not otra["guardadas"] and {v for _, v in otra["estados"]} == {"fuera"}:
            continue  # esa cuenta no ve dónde vender, o no la dejan
        if otra and (otra["guardadas"] or otra["servidor"]):
            return {**otra, "errores": sin_derecho, "defecto": []}, ""
        if otra and otra["errores"] and {x.get("tipo") for x in otra["errores"]} == {"sin_derecho"}:
            sin_derecho += otra["errores"]
            venta = {**(venta or otra), "errores": [*(x for x in (venta or {}).get("errores", []) if x.get("tipo") != "sin_derecho"), *sin_derecho]}
            continue
        if otra and not por_que:
            dicho = next((x["mensaje"] for x in otra["errores"] if x["mensaje"]), "")
            por_que = f"la web responde «{dicho}»" if dicho else "la venta no quedó registrada"
        return venta, f"{motivo}; como {e.usuario}, {por_que}" if motivo else f"como {e.usuario}, {por_que}"
    return venta, motivo


CAMBIAR_CLAVE = re.compile(r"(?i)(?:cambi\w*|change|nueva|new|reset\w*)[-_/]?(?:mi[-_]|la[-_]|tu[-_])?(?:clave|contrase|password)"
                           r"|(?:clave|contrase\w*|password)[-_/](?:cambi|change|nueva|new|reset)")
FRENO_ENTRAR = re.compile(r"flask_limiter|slowapi|RATELIMIT|django_ratelimit|axes\.middleware")  # entrar mal varias veces dejaría fuera a todos
MAX_SEGUNDOS_CUENTAS = 15


def _cuentas_del_readme(carpeta: Path) -> list[tuple[str, str]]:
    """(usuario, contraseña) que dan los .md de la carpeta y de docs/: lo que lee quien va a usar el sistema."""
    pares: list[tuple[str, str]] = []
    for p in sorted(carpeta.glob("*.md")) + sorted(carpeta.glob("docs/*.md")):
        texto = p.read_text(encoding="utf-8", errors="ignore").replace("**", "")  # **admin** / **admin123** (m4334)
        pares += parejas_con_etiqueta_fija(texto)
    return list(dict.fromkeys(pares))


def _otras_cuentas(previo: _Recorrido, carpeta: Path, empleado: dict | None, limite: float) -> tuple[dict, list[_Recorrido]]:
    """Entra con una cuenta de ejemplo de cada rol y abre sus páginas (solo lee). Un informe daba 500 al encargado y nadie lo vio, porque la
    web solo se probaba como administrador (m4311). Devuelve lo visto y las sesiones que entraron."""
    visto, sesiones = {"entraron": [], "sin_entrar": [], "errores": []}, []
    if any(FRENO_ENTRAR.search(p.read_text(encoding="utf-8", errors="ignore")) for p in carpeta.rglob("*.py")):
        return visto, sesiones
    cuentas = cuentas_de_la_base(carpeta)
    mias = {c["rol"].lower() for c in cuentas if previo.usuario in (c["usuario"], c["correo"])}
    if not mias:  # el administrador con el que se entró no está en esa base: no es la que usa la web
        return visto, sesiones
    creado = {c["rol"].lower() for c in cuentas if empleado and empleado["entro"] and c["usuario"] == EMPLEADO_USUARIO}

    def sesion(pares: list[tuple[str, str]]) -> _Recorrido:
        e = _Recorrido(previo.base, previo.log, pares)
        _, final, texto = e.pedir(previo.entrar_ruta)
        entrar = next((f for f in e._leer(texto).formularios if _es_entrar(f)), None)
        if entrar is not None:
            e.entrar(e.dentro(final, final) or previo.entrar_ruta, entrar)
        return e

    # Cuentas que el README da y la base no tiene: quien siga el README no entra (m4319: juan, maria y carlos nunca se crearon).
    nombres = nombres_de_la_base(carpeta)
    faltan = [u for u, _ in _cuentas_del_readme(carpeta) if nombres and u.lower() not in nombres]
    if faltan and time.time() < limite:
        e = sesion([next(par for par in _cuentas_del_readme(carpeta) if par[0] == faltan[0])])
        if not e.usuario and not e.entrar_fallo:  # entrar con ella falla de verdad (no está en un diccionario del código)
            visto["no_existen"] = {"cuentas": list(dict.fromkeys(faltan))[:6], "hay": sorted(nombres - {EMPLEADO_USUARIO})[:6]}
        sesion([(previo.usuario, previo.clave)])

    for rol, candidatas in con_que_entrar(cuentas, previo.accesos, mias).items():
        motivo = ""
        for cuenta in candidatas:
            e = None
            for par in cuenta["pares"]:
                if time.time() >= limite:
                    return visto, sesiones
                e = sesion([par])
                if e.usuario or e.entrar_fallo:
                    break
                sesion([(previo.usuario, previo.clave)])  # entrar bien pone a cero la cuenta de intentos fallidos
            visto["errores"] += [{**x, "que": f"{x['que']} (rol {rol})"} for x in e.errores]
            if not e.usuario:
                motivo = motivo or "" if e.entrar_fallo else f"el rol «{rol}» (usuario {cuenta['usuario'] or cuenta['correo']}): no " \
                    "entra con las contraseñas que da el proyecto"
                continue
            if CAMBIAR_CLAVE.search(e.aterrizaje or ""):
                motivo = f"el rol «{rol}» (usuario {e.usuario}): pide cambiar la contraseña al entrar, y la prueba no la cambia"
                continue
            e.explorar(min(limite, time.time() + MAX_SEGUNDOS_CUENTAS / 3), 25)
            for ruta, _, _ in e.caidas:
                estado, _, texto = e.pedir(ruta)  # dos veces: un fallo suelto no es de la página
                if estado >= 500:
                    visto["errores"].append({"que": f"abrir {ruta} como {e.usuario} (rol {rol})", "estado": estado,
                                             "traza": _traza(e.salida) or _traza(texto), "datos": ""})
            visto["entraron"].append((e.usuario, rol))
            sesiones.append(e)
            motivo = ""
            break
        if motivo and rol.lower() not in creado:  # con ese rol ya se entró con el empleado de prueba
            visto["sin_entrar"].append(motivo)
    return visto, sesiones


def _volver_a_entrar(s: _Recorrido) -> None:
    """Tras reiniciar la web, que puede estrenar clave de sesión en cada arranque, esa cuenta vuelve a entrar."""
    if not (s.usuario and s.entrar_ruta):
        return
    _, _, texto = s.pedir(s.entrar_ruta)
    if form := next((f for f in s._leer(texto).formularios if _es_entrar(f)), None):
        accion = s.dentro(form["accion"] or s.entrar_ruta, urllib.parse.urljoin(s.base, s.entrar_ruta)) or s.entrar_ruta
        s.pedir(accion, _rellenar(form, s.hoy, s.usuario, s.clave) or [], form["metodo"], desde=s.entrar_ruta)


def _entorno_de(env: dict | None, raiz: Path | None) -> dict:
    """El entorno con el que se arranca la web de una copia."""
    entorno = dict(env or os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    if raiz:  # es una copia: el programa nunca abre la base del usuario (sondas/bases_en_copia.py)
        entorno["AGENTE_SOLO_BASES"] = str(raiz)
        if original := entorno.get("AGENTE_ORIGINAL"):  # ni él ni lo que él arranque; solo el servidor, no el navegador ni el motor
            entorno = entorno_protegido(str(raiz), original, entorno)
    return entorno


def _lanzar(entrada: Path, python: str, puerto: int, entorno: dict, destino, modo: str) -> tuple:
    with open(destino, modo) as salida:
        return procesos.lanzar([python, str(ARRANQUE), str(entrada), str(puerto)], cwd=entrada.parent,
                               env=entorno, stdin=subprocess.DEVNULL, stdout=salida, stderr=subprocess.STDOUT,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _escucha(proc, puerto: int) -> bool:
    listo = time.time() + 25
    while time.time() < listo and proc.poll() is None:
        try:
            socket.create_connection(("127.0.0.1", puerto), timeout=1).close()
            return True
        except OSError:
            time.sleep(0.3)
    return False


def entradas_que_valen(entrada: Path, python: str, pares: list[tuple[str, str]], raiz: Path,
                       env: dict | None = None) -> dict[tuple[str, str], bool]:
    """Arranca entrada (en una copia) y prueba a entrar con cada pareja, cada una con su sesión. Solo entra y lee. Las parejas
    que no se pudieron juzgar (no escucha, no hay pantalla de entrar, va con JavaScript, error del servidor) no salen."""
    puerto = puerto_libre()
    descriptor, nombre = tempfile.mkstemp(prefix="agente_web_", suffix=".log")
    log = Path(nombre)
    proc, trabajo = _lanzar(entrada, python, puerto, _entorno_de(env, raiz), descriptor, "wb")
    valen: dict[tuple[str, str], bool] = {}
    try:
        if not _escucha(proc, puerto):
            return valen
        for par in pares:
            sesion = _Recorrido(f"http://127.0.0.1:{puerto}/", log, [par])
            sesion.explorar(time.time() + 20, maximo=8)
            if not sesion.intento_entrar:
                break
            if sesion.usuario:
                valen[par] = True
            # con un 500 o con «demasiados intentos» no se sabe si la contraseña valía; un 401 o un 403 sí es un no
            elif not sesion.errores and not any(x.endswith("-> 429") for x in sesion.raros):
                valen[par] = False
        return valen
    finally:
        procesos.detener(proc, trabajo)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        try:
            log.unlink()
        except OSError:
            pass


def recorrer(entrada: Path, python: str, accesos: list[tuple[str, str]], env: dict | None = None,
             abrir_navegador=None, raiz: Path | None = None, al_explorar=None) -> dict | None:
    """Arranca entrada (en una copia del proyecto que el llamador borra después) y la recorre. None si no llegó a
    escuchar (no es un servidor, falta algo o tarda): entonces se prueba como un programa cualquiera."""
    puerto = puerto_libre()
    descriptor, nombre = tempfile.mkstemp(prefix="agente_web_", suffix=".log")
    log = Path(nombre)
    entorno = _entorno_de(env, raiz)
    # el de mkstemp: abierto, Windows no deja borrar el registro al acabar
    proc, trabajo = _lanzar(entrada, python, puerto, entorno, descriptor, "wb")
    try:
        if not _escucha(proc, puerto):
            return None
        base = f"http://127.0.0.1:{puerto}/"
        # El empleado se prueba ANTES del recorrido de siempre y con una sesión propia: ese recorrido envía todos los formularios,
        # también el de editar usuarios (rol y «activo» con la primera opción), y puede dejar al administrador sin permisos.
        previo = _Recorrido(base, log, accesos)
        empleado = None
        try:
            previo.explorar(time.time() + MAX_SEGUNDOS_EXPLORAR)
            if previo.usuario and ES_ADMIN.match(previo.usuario) and not previo.entrar_js and previo.entrar_ruta:
                empleado = _empleado(previo, time.time() + MAX_SEGUNDOS_EMPLEADO)
            else:
                previo.sin_empleado = ("el recorrido sin JavaScript no entró como administrador"
                                       if not (previo.usuario and ES_ADMIN.match(previo.usuario)) else "la entrada usa JavaScript")
        except Exception as exc:  # una web rara no debe estropear el recorrido
            empleado, previo.sin_empleado = None, f"excepción {type(exc).__name__}: {exc}"
        sueltas = None  # pantallas a las que nada lleva: se mira con la base como está, antes de enviar ningún formulario
        if previo.usuario and ES_ADMIN.match(previo.usuario) and not previo.entrar_js:
            try:
                sueltas = sin_enlace(previo, raiz or entrada.parent, _es_entrar)
            except Exception:  # una web rara no debe estropear el recorrido
                sueltas = None
        al_guardar, sin_mirar = [], []  # al_explorar (guardar_igual): «editar» y Guardar sin tocar nada, con la base todavía como estaba
        if al_explorar and not previo.entrar_js:
            try:
                al_guardar = al_explorar(previo, raiz or entrada.parent)
            except Exception as exc:  # no estropea el recorrido, pero se dice: callado parecía que no había nada (m4325)
                sin_mirar.append(f"guardar sin cambiar nada en las pantallas de editar: la propia prueba falló ({type(exc).__name__})")
            if rotos := getattr(previo, "sin_guardar", []):
                sin_mirar.append(f"guardar sin cambiar nada: la propia prueba falló en {'; '.join(rotos[:3])}")
        # La pantalla de venta también va antes del recorrido de siempre, por lo mismo: ese recorrido puede cambiar la contraseña
        # del administrador (el formulario de editar usuarios) y el navegador ya no entraría. Los productos que tiene son los del empleado.
        venta, sin_vender, cuentas, sesiones = None, "", {"entraron": [], "sin_entrar": [], "errores": []}, []
        vende = abrir_navegador is not None and not previo.entrar_js and bool(previo.usuario or not previo.intento_entrar)
        if vende:
            venta, sin_vender = _probar_venta(previo, abrir_navegador)
        if previo.usuario and previo.entrar_ruta and not previo.entrar_js:
            try:
                cuentas, sesiones = _otras_cuentas(previo, raiz or entrada.parent, empleado, time.time() + MAX_SEGUNDOS_CUENTAS)
            except Exception:  # una web rara no debe estropear el recorrido
                pass
        no_le_deja = venta and not venta["guardadas"] and {e.get("tipo") for e in venta["errores"]} == {"sin_derecho"}
        if vende and sesiones and (sin_vender or venta is None or no_le_deja):
            venta, sin_vender = _venta_de_otra_cuenta(venta, sin_vender, sesiones, abrir_navegador)
        r = _Recorrido(base, log, accesos)
        try:
            r.propias = direcciones_propias(raiz or entrada.parent)
        except Exception:  # un proyecto que no se puede leer: se insiste con todo por igual
            pass
        r.recorrer(time.time() + MAX_SEGUNDOS)
        lineas = None
        if abrir_navegador is not None and r.filas_js and not r.entrar_js and (r.usuario or not r.intento_entrar):
            lineas = _lineas_con_navegador(r.base, log, r.usuario, r.clave, abrir_navegador,
                                           time.time() + MAX_SEGUNDOS_LINEAS, list(r.filas_js)[:3])
            if lineas:
                r.errores += [e for e in lineas["errores"] if e not in r.errores]
        if venta:  # el mismo fallo que ya dio otro paso (con la misma traza) no se cuenta dos veces
            r.errores += [e for e in venta.pop("servidor") if e not in r.errores
                          and not any(e["traza"] and e["traza"] == x["traza"] and e["estado"] == x["estado"] for x in r.errores)]
        for e in cuentas["errores"]:  # lo que también falla al administrador, o en otra cuenta con la misma traza, una vez
            if e not in r.errores and not any(x["estado"] == e["estado"] and (
                    e["traza"] == x["traza"] if e["traza"] else e["que"].split(" como ")[0] == x["que"].split(" como ")[0])
                    for x in r.errores):
                r.errores.append(e)
        try:  # cuando ya hay ventas (las de los formularios y las que el navegador armó con JavaScript)
            _empleado_despues(r, previo, empleado, time.time() + MAX_SEGUNDOS_EMPLEADO)
        except Exception:  # una web rara no debe estropear el recorrido
            pass
        negocio = {}
        try:
            negocio = _informes_y_facturas(r, time.time() + MAX_SEGUNDOS_EMPLEADO)
        except Exception:
            pass
        navegador = None
        # Lo de dentro solo se ve con un navegador si la entrada es JavaScript. También se prueba con él si no se pudo
        # entrar: un formulario con name que JavaScript enviaba como JSON no dejaba entrar al recorrido, y a una persona sí.
        # También cuando las altas son un modal que guarda con fetch (un botón «Nuevo» fuera de todo formulario) y el recorrido
        # sin JavaScript no pudo enviar ningún formulario: no habría creado nada ni visto las páginas que fallan con datos.
        solo_altas = r.altas_js and r.posts == 0 and not r.entrar_js and bool(r.usuario or not r.intento_entrar)
        if abrir_navegador is not None and (r.entrar_js or solo_altas or (r.intento_entrar and not r.usuario and not r.entrar_fallo)):
            # Si solo es para ver si se puede entrar, con poco tiempo: una web así tardaba 30 s en recorrerse entera.
            plazo = MAX_SEGUNDOS if r.entrar_js else MAX_SEGUNDOS_ALTAS if solo_altas else MAX_SEGUNDOS_REINTENTO
            navegador = _con_navegador(r.base, log, accesos, abrir_navegador, time.time() + plazo)
            if navegador:
                r.errores += [e for e in navegador.pop("errores") if e not in r.errores]
                if solo_altas:  # ya se entró sin JavaScript: que el navegador no lo consiga no es «nadie puede entrar»
                    navegador["sin_entrar"] = False
                r.usuario = navegador["usuario"] or r.usuario
        pintado = (navegador or {}).get("mal_pintado")
        if abrir_navegador is not None and not r.entrar_js and (r.usuario or not r.intento_entrar):
            try:
                pintado = mal_pintado.abrir_paginas([r, *sesiones], abrir_navegador, time.time() + mal_pintado.MAX_SEGUNDOS)
            except Exception:  # una web rara no debe estropear el recorrido
                pass
        texto = log.read_text(encoding="utf-8", errors="replace")
        plantillas = [json.loads(m) for m in re.findall(r"^WEB_PLANTILLA (\{.*\})\s*$", texto, re.MULTILINE)]
        variables = [json.loads(m) for m in re.findall(r"^WEB_VARIABLE (\{.*\})\s*$", texto, re.MULTILINE)]
        if plantillas:  # el 500 de una página por esa plantilla ya va en su error de plantilla
            r.errores = [e for e in r.errores if "TemplateSyntaxError" not in e["traza"]
                         and "TemplateAssertionError" not in e["traza"]]
        # Solo si volvió sin formulario cada vez, también en la segunda vuelta: sin productos, «nueva venta» puede
        # devolver a la lista con un aviso, y eso está bien.
        sin_formulario = [{"texto": r.abre[a][0], "desde": r.abre[a][1], "a": a}
                          for a, veces in r.sin_formulario.items() if len(veces) >= 2 and all(veces)]
        de_deshacer, parada, sin_web = [], [], False
        if not r.entrar_js:
            def parar() -> None:  # con la web en marcha, una escritura sin commit() tiene la base bloqueada
                parada.append(True)
                procesos.detener(proc, trabajo)

            try:  # Quitar, Anular y Cancelar, que el recorrido nunca pulsa: deja las bases de la copia como estaban
                r.errores += probar_deshacer([r, previo, *sesiones], raiz or entrada.parent, parar, sin_mirar, de_deshacer)
            except Exception:  # una web rara no debe estropear el recorrido
                pass
        if parada:  # las pruebas que quedan necesitan la web otra vez, y cada cuenta dentro
            proc, trabajo = _lanzar(entrada, python, puerto, entorno, log, "ab")
            if sin_web := not _escucha(proc, puerto):
                sin_mirar.append("los datos raros en formularios y rutas: la web no volvió a arrancar después de probar «Quitar», "
                                 "«Anular» y «Cancelar» (¿falla al arrancar con la base ya creada?)")
            else:
                for s in {id(s): s for s in [r, previo, *sesiones] if s is not None}.values():
                    try:
                        _volver_a_entrar(s)
                    except Exception:  # una web rara no debe estropear el recorrido
                        pass
        malos, imposibles = [], []
        try:  # lo último: crea filas raras y puede dejar la base bloqueada
            if not r.entrar_js and not sin_web:
                malos, imposibles = probar_datos_malos(r, _rellenar, _clave_de, lambda n: NUMERO.search(n), _traza, _visible,
                                                       time.time() + MAX_SEGUNDOS_EMPLEADO)
        except Exception:  # una web rara no debe estropear el recorrido
            pass
        hostiles = {"fallos": [], "invariantes": [], "rutas": 0, "peticiones": 0, "candidatas": 0, "descartadas": {}}
        try:  # y después de eso, lo que ninguna pantalla manda: valores raros en cada ruta (solo si la web avisó de sus rutas)
            rutas = re.search(r"^WEB_RUTAS (\{.*\})\s*$", texto, re.MULTILINE)
            if rutas and not r.entrar_js and not sin_web and os.environ.get("AURA_BARRIDO_HOSTIL") != "0":
                # con cada cuenta que entró (administrador incluido): una ruta de administrador con la cuenta de un cajero da 403 y no se probaría
                cuentas_dentro = list({id(s): s for s in [r, previo, *sesiones] if s is not None}.values())
                hostiles = probar_valores_hostiles(cuentas_dentro, json.loads(rutas.group(1))["rutas"], raiz or entrada.parent, _traza,
                                                   time.time() + MAX_SEGUNDOS_HOSTILES)
        except Exception as exc:  # el barrido ya sigue ruta por ruta: esto es que no pudo ni empezar
            hostiles["roto"] = type(exc).__name__
        sin_mirar += [*r.sin_llenar.values(), *r.sin_probar()]
        cuentas["sin_entrar"] += sin_mirar  # verificacion.py lo escribe como SIN PROBAR
        # los avisos que no tienen su propio canal en verificacion.py viajan con los de los bloques (bloques_tirados.avisar)
        sueltos = [{"aviso": a} for a in [*avisos_del_barrido(hostiles), *r.avisos_de_pantalla(), *de_deshacer]]
        return {"malos": malos, "imposibles": imposibles, "hostiles": hostiles, "errores": r.errores, "plantillas": plantillas, "rotos": r.rotos, "raros": r.raros,
                "bloques_tirados": bloques_tirados(texto) + sueltos,
                "enviados": r.enviados, "paginas": r.paginas, "formularios": r.formularios, "usuario": r.usuario,
                "sin_entrar": r.intento_entrar and not r.usuario and not previo.usuario and not r.entrar_fallo,
                "entrar_js": r.entrar_js, "venta_motivo": sin_vender, "cuentas": cuentas,
                "navegador": navegador, "lineas": lineas, "sin_formulario": sin_formulario, "registro": r.registro,
                "entrar_get": r.entrar_get, "sin_permiso": r.sin_permiso, "login_vacio": r.login_vacio, "empleado": empleado,
                "empleado_motivo": previo.sin_empleado, "negocio": negocio, "venta": venta, "variables": variables,
                "etiquetas": r.etiquetas, "mal_pintado": pintado, "guardar_igual": al_guardar,
                "sin_enlace": sueltas, "campos_sin_dato": campos_sin_dato(texto)}
    finally:
        procesos.detener(proc, trabajo)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        try:
            log.unlink()
        except OSError:
            pass
