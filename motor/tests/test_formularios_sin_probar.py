import tempfile
import unittest
from pathlib import Path

from agente.sin_pantalla import BASES, formularios_sin_probar

APP = '''
from flask import Blueprint, Flask
app = Flask(__name__)
taller = Blueprint("taller", __name__, url_prefix="/taller")

@app.route("/login", methods=["POST"])
def login(): pass

@app.route("/clientes/nuevo", methods=["GET", "POST"])
def nuevo_cliente(): pass

@taller.route("/ordenes/nueva", methods=["POST"])
def crear_orden(): pass

@taller.route("/ordenes/<int:oid>/estado", methods=["POST"])
def cambiar_estado(oid): pass

app.register_blueprint(taller)
'''

CON_SQL = '''
def test_orden(cliente, db):
    cliente.post("/login", data={})
    db.execute("INSERT INTO ordenes VALUES (1)")
    assert cliente.get("/taller/ordenes/1").status_code == 200
'''


class SinProbar(unittest.TestCase):
    def aviso(self, prueba: str, app: str = APP, carpetas: dict[str, str] | None = None) -> str | None:
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d)
            archivos = {"app.py": app, "tests/test_app.py": prueba, **(carpetas or {})}
            for nombre, texto in archivos.items():
                (raiz / nombre).parent.mkdir(parents=True, exist_ok=True)
                (raiz / nombre).write_text(texto, encoding="utf-8")
            return formularios_sin_probar(raiz, [raiz / n for n in archivos], [raiz / "tests/test_app.py"])

    def test_los_datos_entran_por_sql(self):
        aviso = self.aviso(CON_SQL)
        self.assertIn("no envían 3 de los 3", aviso)
        self.assertIn("/taller/ordenes/nueva", aviso)

    def test_las_pruebas_envian_los_formularios(self):
        for envios in ('c.post("/clientes/nuevo"); c.post("/taller/ordenes/nueva")',
                       'c.post("/clientes/nuevo"); c.post(f"/taller/ordenes/{oid}/estado", data={})',
                       'c.post("/clientes/nuevo"); c.post("/taller/ordenes/%d/estado" % oid)',
                       'c.post("/clientes/nuevo"); c.post("/taller/ordenes/" + str(oid) + "/estado")',
                       'c.post(f"{BASE}/clientes/nuevo?x=1"); c.post("/taller/ordenes/7/estado")',
                       'c.post(url_for("nuevo_cliente")); c.post(url_for("taller.crear_orden"))'):
            with self.subTest(envios):
                self.assertIsNone(self.aviso(f"def test_a(c, oid, BASE):\n    {envios}\n"))

    def test_rutas_de_fastapi(self):
        app = '''
from fastapi import APIRouter, FastAPI
app = FastAPI()
r = APIRouter(prefix="/citas")

@app.post("/clientes")
def alta(): pass

@r.put("/{cita_id}")
def cambiar(cita_id): pass

app.include_router(r)
'''
        self.assertIsNone(self.aviso('def test_a(c):\n    c.post("/clientes")\n    c.put("/citas/3")\n', app=app))
        self.assertIn("2 de los 2", self.aviso(CON_SQL, app=app))

    def test_abrir_los_formularios_no_los_envia(self):
        for abrir in ('assert c.get("/clientes/nuevo"); assert c.get("/taller/ordenes/nueva")',
                      'for u in ["/clientes/nuevo", "/taller/ordenes/nueva"]:\n        assert c.get(u)',
                      'c.get(url_for("nuevo_cliente")); c.open("/taller/ordenes/nueva"); db.session.delete(o)'):
            with self.subTest(abrir):
                self.assertIn("no envían 3 de los 3", self.aviso(f"def test_a(c, db, o):\n    {abrir}\n"))

    def test_direcciones_que_llegan_a_un_envio_por_variable(self):
        for envios in ('for u in ["/clientes/nuevo", "/taller/ordenes/nueva"]:\n        c.post(u)',
                       'u = "/clientes/nuevo"\n    c.post(u); c.request("POST", "/taller/ordenes/nueva")',
                       'c.open("/clientes/nuevo", method="POST"); alta(c, "/taller/ordenes/nueva")\ndef alta(c, u):\n    c.post(u)'):
            with self.subTest(envios):
                self.assertIsNone(self.aviso(f"def test_a(c):\n    {envios}\n"))

    def test_un_envio_con_variable_no_destapa_las_demas_listas(self):
        paginas = 'PAGINAS = ["/clientes/nuevo", "/taller/ordenes/nueva"]\ndef test_p(c):\n    for p in PAGINAS:\n        assert c.get(p)\n'
        for envio in ('def test_a(c, oid):\n    url = f"/taller/ordenes/{oid}/estado"\n    c.post(url)\n',
                      'LOGIN_URL = "/login"\ndef test_a(c):\n    c.post(LOGIN_URL)\n',
                      'def test_a(mocker):\n    mocker.patch("app.enviar")\n',
                      'def test_a(db, o):\n    db_session = db.crear()\n    db_session.delete(o)\n',
                      'def test_a(session):\n    o = session.get(Orden, 1)\n    session.delete(o)\n'):
            with self.subTest(envio):
                self.assertIn("de los 3", self.aviso(paginas + envio) or "")

    def test_un_trozo_de_una_direccion_no_es_un_envio(self):
        app = APP + '\n@app.route("/clientes", methods=["POST"])\ndef alta(): pass\n'
        for envio in ('c.delete(f"/clientes/{cid}")', 'c.delete("/clientes/" + str(cid))', 'c.delete("/clientes/%d" % cid)'):
            with self.subTest(envio):
                self.assertIn("de los 4 formularios o acciones que guardan (/clientes,", self.aviso(f"def test_a(c, cid):\n    {envio}\n", app=app))

    def test_lo_que_se_sigue_hasta_el_envio_cuenta(self):
        lista = '["/clientes/nuevo", "/taller/ordenes/nueva"]'
        for prueba in (f'URLS = {lista}\ndef test_a(c):\n    for u, d in zip(URLS, [1, 2]):\n        c.post(u)\n',
                       f'import pytest\n@pytest.mark.parametrize("url", {lista})\ndef test_a(c, url):\n    c.post(url)\n',
                       f'import pytest\n@pytest.fixture(params={lista})\ndef url(request):\n    return request.param\ndef test_a(c, url):\n    c.post(url)\n',
                       f'class TestA:\n    def setup_method(self):\n        self.urls = {lista}\n    def test_a(self, c):\n        for u in self.urls:\n            c.post(u)\n',
                       'CASOS = [{"path": "/clientes/nuevo"}, {"path": "/taller/ordenes/nueva"}]\ndef test_a(c):\n    for k in CASOS:\n        c.post(**k)\n',
                       'def env(c, url):\n    c.post(url)\ndef test_a(c):\n    env(c, "/clientes/nuevo"); env(c, url="/taller/ordenes/nueva")\n',
                       'from conftest import URLS\ndef test_a(c):\n    for u in URLS:\n        c.post(u)\n'):
            with self.subTest(prueba):
                self.assertIsNone(self.aviso(prueba + 'def test_login(c):\n    c.post("/login")\n', carpetas={"conftest.py": f"URLS = {lista}\n"}))

    def test_la_ayuda_de_otro_archivo_puede_enviarlo(self):
        lista = '["/clientes/nuevo", "/taller/ordenes/nueva"]'
        ayuda = f'from utiles import enviar\ndef test_a(c):\n    for u in {lista}:\n        enviar(c, u)\n'
        for login in ("", 'LOGIN = "/login"\ndef test_l(c):\n    c.post(LOGIN)\n'):
            with self.subTest(login):
                self.assertIsNone(self.aviso(ayuda + login))
        # la lista que la ayuda no recibe sigue sin contar
        otra = f'from utiles import entrar\nP = {lista}\ndef test_a(c):\n    entrar(c)\n    for u in P:\n        assert c.get(u)\n'
        self.assertIn("de los 3", self.aviso(otra) or "")

    def test_si_no_se_sabe_de_donde_sale_cuenta_todo_lo_suelto(self):
        lista = 'P = ["/clientes/nuevo", "/taller/ordenes/nueva"]\n'
        for envio in ('from app import RUTAS\ndef test_a(c):\n    for u in RUTAS:\n        c.post(u)\n',
                      'from app import app\ndef test_a(c):\n    for r in app.url_map.iter_rules():\n        c.post(r.rule)\n',
                      'from utiles import url_de\ndef test_a(c):\n    c.post(url_de("alta"))\n',
                      'def test_a(c, destino):\n    c.post(destino)\n'):
            with self.subTest(envio):
                self.assertIsNone(self.aviso(lista + envio))

    def test_prefijo_declarado_en_otro_archivo(self):
        paquete = {"ordenes/__init__.py": 'from flask import Blueprint\nbp = Blueprint("ordenes", __name__, url_prefix="/ordenes")\n',
                   "ordenes/routes.py": 'from . import bp\n@bp.route("/nueva", methods=["POST"])\ndef nueva(): pass\n'
                                        '@bp.route("/<int:oid>/estado", methods=["POST"])\ndef estado(oid): pass\n'}
        for envios in ('c.post("/ordenes/nueva"); c.post("/ordenes/1/estado")',
                       'c.post(url_for("ordenes.nueva")); c.post(url_for("ordenes.estado", oid=1))'):
            with self.subTest(envios):
                self.assertIsNone(self.aviso(f"def test_a(c):\n    {envios}\n", app="", carpetas=paquete))
        self.assertIn("2 de los 2", self.aviso('def test_a(c):\n    c.post("/otra/cosa/nueva")\n', app="", carpetas=paquete))

    def test_ruta_raiz_de_un_prefijo_no_casa_con_cualquier_direccion(self):
        app = 'from fastapi import FastAPI\nimport a, b\napp = FastAPI()\napp.include_router(a.r, prefix="/clientes")\n' \
              'app.include_router(b.r, prefix="/ordenes")\n'
        otras = {n: 'from fastapi import APIRouter\nr = APIRouter()\n@r.post("/")\ndef alta_' + n[0] + '(): pass\n' for n in ("a.py", "b.py")}
        self.assertIn("2 de los 2", self.aviso('def test_a(c):\n    c.post("/docs")\n', app=app, carpetas=otras))
        for envios in ('c.post("/clientes/"); c.post("/ordenes/")',
                       'c.post(app.url_path_for("alta_a")); c.post(app.url_path_for("alta_b"))'):
            with self.subTest(envios):
                self.assertIsNone(self.aviso(f"def test_a(c, app):\n    {envios}\n", app=app, carpetas=otras))

    def test_los_envios_de_conftest_cuentan(self):
        conftest = 'def datos(c):\n    c.post("/clientes/nuevo"); c.post("/taller/ordenes/nueva")\n'
        self.assertIsNone(self.aviso("def test_a(datos):\n    assert datos\n", carpetas={"conftest.py": conftest}))

    def test_un_dato_tras_el_prefijo_no_es_otro_recurso(self):
        app = """
from flask import Blueprint, Flask
app = Flask(__name__)
cuentas = Blueprint("cuentas", __name__, url_prefix="/cuentas")
taller = Blueprint("taller", __name__)

@cuentas.route("/<int:c>/quitar/<int:i>", methods=["POST"])
def quitar(c, i): pass

@taller.route("/ordenes/<int:oid>/cancelar", methods=["POST"])
def cancelar(oid): pass

@taller.route("/repuestos/<int:rid>/desactivar", methods=["POST"])
def desactivar(rid): pass

app.register_blueprint(cuentas)
app.register_blueprint(taller)
"""
        self.assertIn("2 de los 3", self.aviso('def test_a(c, x, y):\n    c.post(f"/cuentas/{x}/quitar/{y}")\n', app=app))

    def test_buscar_o_sacar_un_informe_no_guarda_nada(self):
        app = """
from flask import Flask
app = Flask(__name__)

def db_lista():
    init_db()
    return db

def init_db():
    db.execute("INSERT INTO ajustes VALUES (1)")

@app.route("/productos/nuevo", methods=["POST"])
def nuevo_producto(): db.commit()

@app.route("/buscar", methods=["POST"])
def buscar():
    return db_lista().execute("SELECT * FROM productos").fetchall()

@app.route("/reportes", methods=["POST"])
def reportes():
    return Orden.query.filter_by(estado="lista").all()
"""
        envio = 'def test_a(c):\n    c.post("/productos/nuevo")\n'
        self.assertIsNone(self.aviso(envio, app=app))
        # las mismas dos apuntando lo que hacen, a través de dos ayudas: ya guardan
        guardan = app.replace("return db_lista()", "apunta(); return db_lista()").replace("return Orden", "apunta(); return Orden") \
            + '\ndef apunta():\n    anota("x")\n\ndef anota(t):\n    db.execute("INSERT INTO registro VALUES (?)", (t,))\n'
        self.assertIn("2 de los 3 formularios o acciones que guardan (/buscar, /reportes)", self.aviso(envio, app=guardan))
        # el verbo ya dice que cambia algo, aunque lo guarde en memoria
        memoria = 'from fastapi import FastAPI\napp = FastAPI()\n@app.put("/a/{i}")\ndef a(i): datos[i] = db.execute("SELECT n FROM t").fetchone()\n' \
                  '@app.route("/b", methods=["DELETE"])\ndef b(): datos.pop(Orden.query.first().id)\n'
        self.assertIn("2 de los 2", self.aviso(CON_SQL, app=memoria))

    CRUD = "from flask import Flask\napp = Flask(__name__)\n" + "".join(
        f'''
@app.route("/api/{t}", methods=["POST"])
def crear_{t}(): db.commit()

@app.route("/api/{t}/<int:i>", methods=["PUT"])
def editar_{t}(i): db.commit()

@app.route("/api/{t}/<int:i>", methods=["DELETE"])
def borrar_{t}(i): db.commit()
''' for t in ("clientes", "productos"))

    def test_la_base_de_la_direccion_llega_en_una_variable(self):
        bases = '("/api/clientes", "/api/productos")'
        todo = 'nid = c.post(base, json={"nombre": "Ana"}).get_json()["id"]\n    c.put(f"{base}/{nid}"); c.delete(base + "/" + str(nid))\n'
        solo_alta = 'nid = c.post(base, json={"nombre": "Ana"}).get_json()["id"]\n    c.get(f"{base}/{nid}")\n'
        for cuerpo, falta in ((todo, None), (solo_alta, "4 de los 6")):
            for prueba in (f'import pytest\n@pytest.mark.parametrize("base", {bases})\ndef test_a(c, base):\n    {cuerpo}',
                           f'def crud(c, base):\n    {cuerpo}def test_a(c):\n    for u in {bases}:\n        crud(c, u)\n',
                           f'def test_a(c):\n    for base in {bases}:\n        ' + cuerpo.replace("\n    ", "\n        ")):
                with self.subTest(prueba):
                    aviso = self.aviso(prueba, app=self.CRUD)
                    self.assertIsNone(aviso) if falta is None else self.assertIn(falta, aviso or "")

    def test_la_ruta_o_el_recurso_llegan_en_una_variable(self):
        nombres = ("clientes", "productos", "proveedores")
        directas = "from flask import Flask\napp = Flask(__name__)\n" + "".join(
            f'@app.route("/api/{t}", methods=["POST"])\ndef crear_{t}(): db.commit()\n' for t in nombres)
        # el /api puesto al registrar el Blueprint, en otro archivo
        registradas = directas.replace("@app.route(\"/api/", "@bp.route(\"/").replace("app = Flask(__name__)\n", "bp = Blueprint('api', __name__)\n")
        registro = 'from flask import Flask\nfrom app import bp\napp = Flask(__name__)\napp.register_blueprint(bp, url_prefix="/api")\n'
        for app, envio, lista in ((directas, 'c.post(API + x)', '"/clientes", "/productos"'), (directas, 'c.post(f"{API}{x}")', '"/clientes", "/productos"'),
                                  (registradas, 'c.post(f"/api/{x}")', '"clientes", "productos"'),
                                  (registradas, 'c.post("/api/" + x)', '"clientes", "productos"')):
            with self.subTest(envio):
                otros = {"main.py": registro} if app is registradas else None
                prueba = f'API = "/api"\ndef enviar(c, x):\n    {envio}\ndef test_a(c):\n    for r in [{lista}]:\n        enviar(c, r)\n'
                self.assertIsNone(self.aviso(prueba, app=app, carpetas=otros))
                # con una sola en la lista, las otras dos siguen sin enviarse
                una = prueba.replace(f"[{lista}]", f"[{lista.split(',')[0]}]")
                self.assertIn("2 de los 3", self.aviso(una, app=app, carpetas=otros) or "")

    def test_el_verbo_elegido_con_getattr(self):
        casos = 'CASOS = [("post", "/clientes/nuevo"), ("post", "/taller/ordenes/nueva")]\n'
        prueba = casos + 'def test_a(c):\n    for metodo, ruta in CASOS:\n        getattr(c, metodo)(ruta, data={})\n'
        self.assertIsNone(self.aviso(prueba))
        self.assertIn("3 de los 3", self.aviso(prueba.replace("getattr(c, metodo)", 'getattr(c, "get")')))

    def test_solo_uno_de_tres_no_basta(self):
        self.assertIn("2 de los 3", self.aviso('def test_a(c):\n    c.post("/clientes/nuevo")\n'))

    def test_nombrar_la_pagina_de_otro_no_cuenta(self):
        self.assertIn("3 de los 3", self.aviso('def test_a(c):\n    c.get("/taller/ordenes")\n    c.get("/taller")\n'))

    def test_la_direccion_armada_con_una_constante(self):
        for prueba in ('BASE = "/taller"\ndef test_a(c, oid):\n    c.post("/clientes/nuevo"); c.post(BASE + "/ordenes/nueva")\n',
                       'BASE = "/taller/ordenes"\ndef test_a(c, oid):\n    c.post(f"{BASE}/nueva"); c.post(f"{BASE}/{oid}/estado")\n',
                       'class T:\n    URL = "/taller/ordenes"\n    def test_a(self, c, oid):\n        c.post(self.URL + "/nueva"); c.post(f"{self.URL}/{oid}/estado")\n',
                       'def test_a(c, r):\n    url = r.headers["Location"]\n    c.post("/clientes/nuevo"); c.post(url + "/estado")\n'):
            with self.subTest(prueba):
                self.assertIsNone(self.aviso(prueba))

    def test_la_constante_no_da_por_enviado_lo_que_no_se_envia(self):
        for prueba in ('BASE = "/taller"\ndef test_a(c):\n    c.get(BASE + "/ordenes/nueva"); c.post(BASE + "/buscar")\n',
                       'BASE = "http://localhost:5050"\ndef test_a(c):\n    c.post(BASE + "/login"); c.post(f"{BASE}/buscar")\n'):
            with self.subTest(prueba):
                self.assertIn("3 de los 3", self.aviso(prueba))

    def test_los_envios_de_un_modulo_de_ayuda(self):
        prueba = "from helpers_prueba import crear_todo\ndef test_a(c):\n    crear_todo(c)\n"
        ayuda = 'def crear_todo(c):\n    c.post("/clientes/nuevo"); c.post("/taller/ordenes/nueva")\n'
        self.assertIsNone(self.aviso(prueba, carpetas={"helpers_prueba.py": ayuda}))
        # si la propia app lo usa no es un módulo de las pruebas
        self.assertIn("3 de los 3", self.aviso(prueba, app="import helpers_prueba\n" + APP, carpetas={"helpers_prueba.py": ayuda}))

    def test_una_sola_ruta_propia_no_avisa(self):
        app = APP.split("@taller.route")[0]
        self.assertIsNone(self.aviso(CON_SQL, app=app))

    def test_lo_que_trae_la_base_no_cuenta(self):
        base = next(b for b in BASES.iterdir() if (b / "vistas").is_dir())
        copiadas = {f"vistas/{f.name}": f.read_text(encoding="utf-8") for f in (base / "vistas").glob("*.py")}
        self.assertIsNone(self.aviso("def test_a():\n    assert True\n", app="", carpetas=copiadas))
        mia = copiadas | {"vistas/caja.py": copiadas["vistas/caja.py"] + '''

@bp.route("/arqueo", methods=["POST"])
def arqueo(): pass

@bp.route("/vale", methods=["POST"])
def vale(): pass
'''}
        self.assertIn("2 de los 2", self.aviso("def test_a():\n    assert True\n", app="", carpetas=mia))


if __name__ == "__main__":
    unittest.main()
