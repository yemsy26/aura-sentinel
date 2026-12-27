"""Un rol que el CHECK del esquema no admite no se puede guardar ni buscar. En m4336 el modelo cambió la clave
«operario» de ROLES por «produccion»: no se podía crear un mecánico y verificar no lo vio."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import base_negocio
from agente.proyecto import Informe
from agente.roles_mal import roles_mal

ESQUEMA = "CREATE TABLE usuarios (\n    rol TEXT NOT NULL CHECK (rol IN ('admin', 'cajero', 'operario'))\n);\n"


class Roles(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_roles_"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def errores(self, esquema: str = ESQUEMA, **ficheros: str) -> list[str]:
        for nombre, texto in {"esquema.sql": esquema, **{n.replace("__", "."): t for n, t in ficheros.items()}}.items():
            p = self.dir / nombre
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(texto, encoding="utf-8")
        inf = Informe()
        roles_mal(self.dir, inf)
        return inf.errores

    def test_clave_cambiada_en_el_diccionario_de_roles(self):
        errores = self.errores(negocio__py='ROLES = {"admin": "Dueño", "produccion": "Mecánico"}\n')
        self.assertEqual(len(errores), 1)
        self.assertIn("negocio.py:1", errores[0])
        self.assertIn("«produccion»", errores[0])
        self.assertIn("esquema.sql:2", errores[0])

    def test_un_rol_un_solo_error_con_todos_sus_sitios(self):
        errores = self.errores(a__py='def f(u):\n    return u.rol == "jefe"\n',
                               b__py='Q = "SELECT * FROM usuarios WHERE u.rol = \'jefe\'"\n')
        self.assertEqual(len(errores), 1)
        self.assertIn("a.py:2", errores[0])
        self.assertIn("también en b.py:1", errores[0])

    def test_consulta_plantilla_y_permiso(self):
        errores = self.errores(
            permisos__py='def exige(*roles):\n    pass\n\n\n@exige("admin", "uno")\ndef f():\n    pass\n',
            vista__html='{% if current_user.rol in ("dos",) %}{% endif %}\n<select name="rol">\n'
                        '<option value="tres">T</option></select>\n{% if exige("cuatro") %}{% endif %}\n',
            datos__sql="SELECT 1 FROM usuarios WHERE rol IN ('cajero', 'cinco');\n")
        for sitio, rol in (("permisos.py:5", "uno"), ("vista.html:1", "dos"), ("vista.html:3", "tres"),
                           ("vista.html:4", "cuatro"), ("datos.sql:1", "cinco")):
            self.assertTrue(any(e.startswith(sitio) and f"«{rol}»" in e for e in errores), f"{sitio} {rol}: {errores}")
        self.assertEqual(len(errores), 5)

    def test_los_admitidos_y_los_filtros_no_cuentan(self):
        self.assertEqual(self.errores(
            app__py='ROLES = ("admin", "cajero")\nQ = "SELECT 1 FROM u WHERE rol = \'operario\'"\n\n\n'
                    'def f(rol):\n    return rol in ("admin", "todos", "")\n',
            vista__html='<select name="rol"><option value="">Todos</option><option value="{{ r }}">r</option></select>\n'), [])

    def test_sin_check_no_se_juzga(self):
        self.assertEqual(self.errores(esquema="CREATE TABLE usuarios (rol TEXT NOT NULL);\n",
                                      a__py='def f(rol):\n    return rol == "jefe"\n'), [])

    def test_con_otra_columna_de_rol_sin_check_no_se_juzga(self):
        otra = "CREATE TABLE miembros (role VARCHAR(20));\n"
        self.assertEqual(self.errores(esquema=ESQUEMA + otra, a__py='def f(rol):\n    return rol == "jefe"\n'), [])

    def test_las_pruebas_del_proyecto_no_cuentan(self):
        self.assertEqual(self.errores(**{"tests/test_a__py": 'def f(rol):\n    return rol == "jefe"\n'}), [])

    def test_otra_lista_que_se_llama_roles_no_es_de_estos(self):
        self.assertEqual(self.errores(chat__py='ROLES = ("system", "assistant")\n'), [])

    def test_la_base_de_negocio_no_tiene_ninguno(self):
        base_negocio.copiar(self.dir)
        inf = Informe()
        roles_mal(self.dir, inf)
        self.assertEqual(inf.errores, [])


if __name__ == "__main__":
    unittest.main()
