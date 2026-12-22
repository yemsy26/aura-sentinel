"""Guardar sin cambiar nada no puede estropear lo guardado (m4325: daba de baja productos, ingredientes y clientes)."""
import hashlib
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import recorrido_web
from agente.guardar_igual import _Formularios, lo_que_envia, probar

CLAVE = "pbkdf2:" + "a" * 40
INICIAL = (1, "Pan de agua", 25.0, "Hecho cada mañana", 1, "2026-01-01 08:00:00", "unidad", CLAVE)
CAMPOS = ('<input type="hidden" name="csrf_token" value="x">'
          '<input name="nombre" value="{nombre}" required>'
          '<input type="number" step="0.01" name="precio" value="{precio}">'
          '<textarea name="descripcion">\n{descripcion}</textarea>'
          '<select name="unidad"><option value="kg">Kilo</option><option value="unidad" selected>Unidad</option></select>')
CASILLA = '<input type="checkbox" name="activo" checked>'


def guarda(**cambios):
    """Un POST que escribe lo que llega, como una app normal; `cambios`: columna -> función de lo enviado."""
    def hace(con, datos):
        nuevo = {"nombre": datos.get("nombre", ""), "precio": float(datos.get("precio") or 0),
                 "descripcion": datos.get("descripcion", ""), "activo": 1 if datos.get("activo") else 0,
                 "unidad": datos.get("unidad", "unidad"), "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        nuevo.update({k: f(datos) for k, f in cambios.items()})
        con.execute(f"UPDATE productos SET {', '.join(f'{k}=?' for k in nuevo)} WHERE id=1", list(nuevo.values()))
    return hace


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.raiz = Path(self._t.name)
        self.db = self.raiz / "tienda.db"
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT, precio REAL, descripcion TEXT, activo INTEGER, "
                    "updated_at TEXT, unidad TEXT, password_hash TEXT)")
        con.execute("INSERT INTO productos VALUES (?,?,?,?,?,?,?,?)", INICIAL)
        con.commit()
        con.close()

    def tearDown(self):
        self._t.cleanup()

    def fila(self):
        con = sqlite3.connect(self.db)
        try:
            return con.execute("SELECT * FROM productos WHERE id=1").fetchone()
        finally:
            con.close()

    def correr(self, formulario=CAMPOS + CASILLA, al_guardar=None, pie="", estado=302, ruta="/productos/1/editar"):
        al_guardar, raiz_db, envios = al_guardar or guarda(), self.db, []
        self.envios = envios

        class Web(BaseHTTPRequestHandler):
            def responder(self, codigo, cuerpo, cabeceras=()):
                self.send_response(codigo)
                for k, v in cabeceras:
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(cuerpo.encode())

            def do_GET(self):
                if self.path == "/":
                    return self.responder(200, '<a href="/productos">Productos</a>')
                if self.path == "/productos":
                    return self.responder(200, f'<a href="{ruta}">Editar</a>')
                if self.path != ruta:
                    return self.responder(404, "no está")
                con = sqlite3.connect(raiz_db)
                con.row_factory = sqlite3.Row
                fila = dict(con.execute("SELECT * FROM productos WHERE id=1").fetchone())
                con.close()
                self.responder(200, f'<form method="post">{formulario.format(**fila)}<button>Guardar</button></form>{pie}')

            def do_POST(self):
                datos = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode(),
                                                    keep_blank_values=True))
                envios.append(datos)
                if estado < 400:
                    con = sqlite3.connect(raiz_db)
                    al_guardar(con, datos)
                    con.commit()
                    con.close()
                self.responder(estado, "", [("Location", "/productos")])

            def log_message(self, *a):
                pass

        servidor = HTTPServer(("127.0.0.1", 0), Web)
        hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
        hilo.start()
        try:
            log = self.raiz / "web.log"
            log.write_text("", encoding="utf-8")
            previo = self.previo = recorrido_web._Recorrido(f"http://127.0.0.1:{servidor.server_port}/", log, [])
            previo.explorar(time.time() + 20)
            return probar(previo, self.raiz)
        finally:
            servidor.shutdown()
            servidor.server_close()


class Avisa(Base):
    def test_un_fallo_de_la_prueba_en_un_formulario_no_borra_lo_visto_en_otro(self):
        dos = ('<input name="nombre" value="{nombre}"></form><form method="post" action="/productos/1/editar/precio">'
               '<input name="precio" value="{precio}">')
        with mock.patch("agente.guardar_igual._prueba", side_effect=["rompe el nombre", KeyError("precio")]):
            self.assertEqual(self.correr(dos), ["rompe el nombre"])
        self.assertEqual(self.previo.sin_guardar, ["/productos/1/editar/precio (KeyError)"])

    def test_la_baja_por_un_campo_que_el_formulario_no_tiene(self):
        [frase] = self.correr(CAMPOS)
        self.assertIn("«activo» pasa de 1 a 0", frase)
        self.assertIn("el formulario no envía «activo»", frase)
        self.assertIn("/productos/1/editar", frase)
        self.assertEqual(self.fila(), INICIAL, "la base tiene que quedar como estaba")

    def test_casilla_que_no_sale_marcada(self):
        [frase] = self.correr(CAMPOS + '<input type="checkbox" name="activo">')
        self.assertIn("la casilla «activo» no sale marcada", frase)

    def test_texto_que_no_sale_relleno(self):
        [frase] = self.correr(CAMPOS.replace("\n{descripcion}", "") + CASILLA)
        self.assertIn("«descripcion» tenía «Hecho cada mañana» y queda vacío", frase)

    def test_contrasena_vacia_que_se_guarda(self):
        cifra = guarda(password_hash=lambda d: "pbkdf2:" + hashlib.sha256(d.get("password", "").encode()).hexdigest())
        [frase] = self.correr(CAMPOS + CASILLA + '<input type="password" name="password">', cifra)
        self.assertIn("la contraseña («password_hash») cambia", frase)
        self.assertEqual(self.fila(), INICIAL)

    def test_dice_el_archivo_que_guarda(self):
        (self.raiz / "productos.py").write_text("SQL = 'UPDATE productos SET activo=?'\n", encoding="utf-8")
        [frase] = self.correr(CAMPOS)
        self.assertIn("Arréglalo en productos.py", frase)

    def test_un_script_que_solo_toca_filas_nuevas_no_tapa_el_campo_que_falta(self):
        pie = "<script>function agregarFila() { const i = document.createElement('input'); i.value = '1'; }</script>"
        [frase] = self.correr(CAMPOS, pie=pie)
        self.assertIn("«activo» pasa de 1 a 0", frase)


class NoAvisa(Base):
    def test_formulario_bien_precargado(self):
        self.assertEqual(self.correr(), [])
        self.assertEqual(self.fila(), INICIAL)
        self.assertEqual(len(self.envios), 1)

    def test_casilla_que_ya_estaba_sin_marcar(self):
        con = sqlite3.connect(self.db)
        con.execute("UPDATE productos SET activo=0")
        con.commit()
        con.close()
        self.assertEqual(self.correr(CAMPOS + '<input type="checkbox" name="activo">'), [])
        self.assertEqual(len(self.envios), 1)

    def test_contrasena_vacia_que_conserva_la_anterior(self):
        conserva = guarda(password_hash=lambda d: "pbkdf2:" + "b" * 40 if d.get("password") else CLAVE)
        self.assertEqual(self.correr(CAMPOS + CASILLA + '<input type="password" name="password">', conserva), [])
        self.assertEqual(len(self.envios), 1)

    def test_contrasena_obligatoria_no_deja_enviar(self):
        borra = guarda(password_hash=lambda d: "")
        self.assertEqual(self.correr(CAMPOS + CASILLA + '<input type="password" name="password" required>', borra), [])
        self.assertEqual(len(self.envios), 0)

    def test_lo_que_el_javascript_rellena(self):
        pie = "<script>document.querySelector('[name=activo]').checked = true;</script>"
        self.assertEqual(self.correr(CAMPOS + '<input type="checkbox" name="activo">', pie=pie), [])
        self.assertEqual(len(self.envios), 1)

    def test_lo_que_envia_el_javascript(self):
        pie = "<script>f.onsubmit = e => { e.preventDefault(); fetch(location, {method: 'POST', body: x}); };</script>"
        self.assertEqual(self.correr(CAMPOS, pie=pie), [])
        self.assertEqual(len(self.envios), 0)

    def test_guardar_una_version_nueva_y_dar_de_baja_la_vieja(self):
        def versiona(con, datos):
            con.execute("INSERT INTO productos (nombre, precio, activo) VALUES (?,?,1)", (datos["nombre"], datos["precio"]))
            con.execute("UPDATE productos SET activo=0 WHERE id=1")
        self.assertEqual(self.correr(CAMPOS, versiona), [])
        self.assertEqual(self.fila(), INICIAL)
        self.assertEqual(len(self.envios), 1)

    def test_una_aprobacion_que_hay_que_repetir(self):
        con = sqlite3.connect(self.db)
        con.execute("ALTER TABLE productos ADD COLUMN aprobado INTEGER DEFAULT 1")
        con.commit()
        con.close()
        self.assertEqual(self.correr(al_guardar=guarda(aprobado=lambda d: 0)), [])
        self.assertEqual(len(self.envios), 1)

    def test_si_el_guardado_se_rechaza(self):
        self.assertEqual(self.correr(CAMPOS, estado=400), [])
        self.assertEqual(len(self.envios), 1)

    def test_formulario_vacio_que_no_se_sabe_de_que_fila_es(self):
        self.assertEqual(self.correr('<input name="nombre"><input name="precio">'), [])

        self.assertEqual(len(self.envios), 0)

def luego(*ordenes):
    """Guarda como siempre y además ejecuta esas órdenes."""
    def hace(con, datos):
        guarda()(con, datos)
        for orden in ordenes:
            con.execute(orden)
    return hace


class Preparada(Base):
    def sql(self, *ordenes):
        con = sqlite3.connect(self.db)
        for orden in ordenes:
            con.execute(orden)
        con.commit()
        con.close()

    def valor(self, orden):
        con = sqlite3.connect(self.db)
        try:
            return con.execute(orden).fetchone()[0]
        finally:
            con.close()

    def columna(self, nombre, tipo, valor):
        self.sql(f"ALTER TABLE productos ADD COLUMN {nombre} {tipo}", f"UPDATE productos SET {nombre}={valor}")

    def receta(self):
        self.sql("CREATE TABLE receta (id INTEGER PRIMARY KEY, producto_id INTEGER, ingrediente TEXT)",
                 "INSERT INTO receta VALUES (1,1,'Harina')", "INSERT INTO receta VALUES (2,1,'Sal')")


class AvisaDeMas(Preparada):
    def test_la_app_deja_la_base_cerrada_y_no_se_cuelga(self):
        abiertas = []

        def deja_abierta(con, datos):
            guarda()(con, datos)
            con.commit()
            abiertas.append(sqlite3.connect(self.db, check_same_thread=False))
            abiertas[-1].execute("UPDATE productos SET nombre=nombre")  # sin commit

        try:
            [frase] = self.correr(CAMPOS, deja_abierta)
        finally:
            for c in abiertas:
                c.close()
        self.assertIn("«activo» pasa de 1 a 0", frase)

    def test_texto_que_no_es_utf8_en_otra_tabla(self):
        self.sql("CREATE TABLE notas (id INTEGER PRIMARY KEY, texto TEXT)", "INSERT INTO notas VALUES (99, CAST(x'C328' AS TEXT))")
        [frase] = self.correr(CAMPOS)
        self.assertIn("«activo» pasa de 1 a 0", frase)
        self.assertEqual(self.fila(), INICIAL)

    def test_un_thumbs_db_no_apaga_el_detector(self):
        (self.raiz / "Thumbs.db").write_bytes(b"\xd0\xcf\x11\xe0" * 100)
        self.assertEqual(len(self.correr(CAMPOS)), 1)

    def test_editar_con_campo_de_archivo(self):
        [frase] = self.correr(CAMPOS + '<input type="file" name="foto">')
        self.assertIn("«activo» pasa de 1 a 0", frase)

    def test_la_foto_que_se_pierde(self):
        self.columna("foto", "TEXT", "'pan.jpg'")
        [frase] = self.correr(CAMPOS + CASILLA + '<input type="file" name="foto">', guarda(foto=lambda d: d.get("foto", "")))
        self.assertIn("si al editar no se elige archivo, conserva el que había", frase)

    def test_campo_que_el_servidor_lee_con_un_valor_por_defecto(self):
        self.columna("stock", "INTEGER", "50")
        [frase] = self.correr(al_guardar=guarda(stock=lambda d: int(d.get("stock") or 0)))
        self.assertIn("«stock» pasa de 50 a 0", frase)
        self.assertIn("el formulario no envía «stock»", frase)
        self.assertEqual(self.valor("SELECT stock FROM productos"), 50)

    def test_desplegable_sin_selected(self):
        self.sql("UPDATE productos SET unidad='kg'")
        campos = CAMPOS.replace('<option value="kg">Kilo</option><option value="unidad" selected>Unidad</option>',
                                '<option value="unidad">Unidad</option><option value="kg">Kilo</option>')
        [frase] = self.correr(campos + CASILLA)
        self.assertIn("el desplegable «unidad» no sale con lo guardado", frase)

    def test_radios_sin_ninguno_marcado(self):
        self.sql("UPDATE productos SET unidad='kg'")
        radios = '<input type="radio" name="unidad" value="unidad"><input type="radio" name="unidad" value="kg">'
        [frase] = self.correr(CAMPOS[:CAMPOS.index("<select")] + radios + CASILLA)
        self.assertIn("la casilla «unidad» no sale marcada", frase)

    def test_vacio_que_se_guarda_como_none(self):
        self.columna("email", "TEXT", "NULL")
        [frase] = self.correr(CAMPOS + CASILLA + '<input name="email" value="{email}">', guarda(email=lambda d: d.get("email")))
        self.assertIn("«email» estaba vacío y queda con el texto «None»", frase)

    def test_numero_que_el_navegador_deja_en_blanco(self):
        [frase] = self.correr(CAMPOS.replace('value="{precio}"', 'value="1,250.00"') + CASILLA)
        self.assertIn("«precio» pasa de 25.0 a 0.0", frase)

    def test_apellido_que_se_llama_last_name(self):
        self.columna("last_name", "TEXT", "'Gomez'")
        [frase] = self.correr(CAMPOS + CASILLA, guarda(last_name=lambda d: d.get("last_name", "")))
        self.assertIn("«last_name» tenía «Gomez» y queda vacío", frase)

    def test_direccion_anidada_la_fila_es_la_del_final(self):
        [frase] = self.correr(CAMPOS, ruta="/clientes/3/productos/1/editar")
        self.assertIn("la fila 1 de «productos»", frase)

    def test_filas_de_detalle_que_se_borran(self):
        self.receta()
        [frase] = self.correr(al_guardar=luego("DELETE FROM receta WHERE producto_id=1"))
        self.assertIn("se borran 2 de sus 2 filas en «receta»", frase)
        self.assertEqual(self.valor("SELECT COUNT(*) FROM receta"), 2)


class CallaConJavaScript(Preparada):
    def calla(self, **kw):
        self.assertEqual(self.correr(**kw), [])

    def test_desplegable_que_llena_el_javascript(self):
        self.sql("UPDATE productos SET unidad='kg'")
        vacio = CAMPOS[:CAMPOS.index("<select")] + '<select name="unidad" id="u"></select>' + CASILLA
        for guion in ("document.getElementById('u').innerHTML = '<option selected>kg</option>';",
                      "document.getElementById('u').add(new Option('Kilo', 'kg', true, true));"):
            self.calla(formulario=vacio, al_guardar=guarda(unidad=lambda d: d.get("unidad", "")), pie=f"<script>{guion}</script>")

    def test_casilla_marcada_por_clase_o_data(self):
        casilla = CAMPOS + '<input type="checkbox" name="activo" class="marca" data-on="1">'
        for guion in ("document.querySelectorAll('[data-on]').forEach(c => c.checked = true);",
                      "$('.marca').attr('checked', 'checked');"):
            self.calla(formulario=casilla, pie=f"<script>{guion}</script>")

    def test_casilla_que_construye_el_javascript(self):
        guion = """document.body.innerHTML += '<input type="checkbox" name="activo" checked>';"""
        self.calla(formulario=CAMPOS, pie=f"<script>{guion}</script>")

    def test_motivo_de_rechazo_que_se_limpia_al_corregir(self):
        self.columna("motivo_rechazo", "TEXT", "'mala foto'")
        self.calla(al_guardar=guarda(motivo_rechazo=lambda d: ""))

    def test_columna_que_calcula_el_servidor(self):
        self.columna("total", "INTEGER", "1")
        self.calla(al_guardar=guarda(total=lambda d: 999))
        self.assertEqual(len(self.envios), 2)

    def test_filas_que_pinta_el_javascript(self):
        self.receta()
        guion = ('function anadir(n) { const i = document.createElement("input"); i.name = "ingrediente"; i.value = n; } '
                 'anadir("Harina"); anadir("Sal");')
        self.calla(al_guardar=luego("DELETE FROM receta"), pie=f"<script>{guion}</script>")

    def test_casillas_de_muchos_a_muchos_marcadas_por_javascript(self):
        self.receta()
        guion = "const s = [1, 2]; document.querySelectorAll('input[name=r]').forEach(c => c.checked = s.includes(+c.value));"
        casillas = '<input type="checkbox" name="r" value="1"><input type="checkbox" name="r" value="2">'
        self.calla(formulario=CAMPOS + CASILLA + casillas, al_guardar=luego("DELETE FROM receta"), pie=f"<script>{guion}</script>")


class LoQueEnvia(unittest.TestCase):
    def envia(self, html):
        p = _Formularios()
        p.feed(f"<form method=post>{html}<button name=accion value=ok>Guardar</button></form>")
        return lo_que_envia(p.formularios[0])

    def test_como_el_navegador(self):
        self.assertEqual(self.envia(
            '<input name=a value="1"><input type=hidden name=h value=z><input name=no value=x disabled>'
            '<input type=checkbox name=c checked><input type=checkbox name=d><input type=radio name=r value=1>'
            '<input type=radio name=r value=2 checked><textarea name=t>\nhola\nadiós</textarea>'
            '<select name=s><option value="" disabled>Elige</option><option>Dos  palabras</option></select>'
            '<select name=m multiple><option value=1>1</option></select><input type=date name=f value="2026-01-02 10:00">'),
            [("a", "1"), ("h", "z"), ("c", "on"), ("r", "2"), ("t", "hola\r\nadiós"), ("s", "Dos palabras"), ("f", ""),
             ("accion", "ok")])

    def test_lo_que_el_navegador_no_deja_enviar(self):
        self.assertIsNone(self.envia('<input name=a required>'))
        self.assertIsNone(self.envia('<input type=radio name=r value=1 required>'))
        self.assertIsNone(self.envia('<input type=file name=foto required>'))
        self.assertEqual(self.envia('<input type=file name=foto>'), [("accion", "ok")])


if __name__ == "__main__":
    unittest.main()
