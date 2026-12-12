import json
import tempfile
import unittest
from pathlib import Path

from agente import extensiones, mcp_cliente, seleccion


def defs():
    return {
        "viejo": {"command": "x"},  # sin «cuando»: como siempre
        "docs": {"command": "x", "cuando": {"palabras": ["librería", "react"]}},
        "nav": {"command": "x", "cuando": {"palabras": ["navegador"]}},
        "git": {"command": "x", "cuando": {"palabras": ["commit"], "archivos": [".git"]}},
        "forzado": {"command": "x", "modo": "siempre", "cuando": {"palabras": ["zzz"]}},
    }


class Elegir(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.raiz = Path(self.t.name)

    def tearDown(self):
        self.t.cleanup()

    def test_sin_coincidencia_solo_los_fijos(self):
        elegidos, _ = seleccion.elegir(defs(), "haz una calculadora", self.raiz)
        self.assertEqual(sorted(elegidos), ["forzado", "viejo"])

    def test_palabra_con_acento_y_mayusculas(self):
        elegidos, razones = seleccion.elegir(defs(), "Usa la LIBRERIA requests", self.raiz)
        self.assertIn("docs", elegidos)
        self.assertNotIn("nav", elegidos)
        self.assertIn("librer", razones["docs"].lower())

    def test_palabra_solo_al_inicio_de_otra(self):
        # prefijo: «depura» sirve para «depurando»; pero no dentro de otra palabra («preact»)
        self.assertIn("docs", seleccion.elegir(defs(), "reactivar la libreria", self.raiz)[0])
        self.assertNotIn("docs", seleccion.elegir(defs(), "migrar de preact a otra cosa", self.raiz)[0])

    def test_palabra_corta_solo_entera_o_en_plural(self):
        d = {"v": {"command": "x", "cuando": {"palabras": ["vue"]}},
             "otro": {"command": "x", "cuando": {"palabras": ["url", "hora"]}}}
        for orden in ("vuelve a ejecutar las pruebas", "el horario de la tienda"):
            self.assertEqual(seleccion.elegir(d, orden, self.raiz)[0], [], orden)
        for orden, quien in (("una app en Vue.", "v"), ("revisa estas URLs", "otro"), ("a qué horas", "otro")):
            self.assertEqual(seleccion.elegir(d, orden, self.raiz)[0], [quien], orden)

    def test_nombrar_el_servidor_lo_activa(self):
        elegidos, razones = seleccion.elegir(defs(), "usa nav para mirar esto", self.raiz)
        self.assertIn("nav", elegidos)
        self.assertEqual(razones["nav"], "lo nombraste")

    def test_archivo_del_proyecto(self):
        (self.raiz / ".git").mkdir()
        elegidos, razones = seleccion.elegir(defs(), "arregla el bug", self.raiz)
        self.assertIn("git", elegidos)
        self.assertIn(".git", razones["git"])

    def test_tope_de_automaticos(self):
        d = {f"s{i}": {"command": "x", "cuando": {"palabras": ["tarea"]}} for i in range(6)}
        elegidos, _ = seleccion.elegir(d, "haz la tarea", self.raiz)
        self.assertEqual(len(elegidos), seleccion.MAX_AUTO)

    def test_excluir_los_ya_ofrecidos(self):
        elegidos, _ = seleccion.elegir(defs(), "abre el navegador", self.raiz, excluir={"nav", "viejo"})
        self.assertNotIn("nav", elegidos)
        self.assertNotIn("viejo", elegidos)

    def test_patron_absoluto_no_rompe(self):
        d = {"a": {"command": "x", "cuando": {"archivos": ["/abs/*", "C:\\x\\*"]}}}
        self.assertEqual(seleccion.elegir(d, "hola", self.raiz)[0], [])


class Integracion(unittest.TestCase):
    def test_gestor_ofrece_solo_los_nombrados_y_catalogo_hereda_cuando(self):
        with tempfile.TemporaryDirectory() as t:
            raiz = Path(t)
            extensiones.mcp_agregar({"nombre": "web", "command": "uvx", "args": ["mcp-server-fetch"]}, raiz)
            extensiones.mcp_agregar({"nombre": "mio", "command": "uvx", "args": ["otro"]}, raiz)
            datos = json.loads((raiz / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]
            self.assertIn("cuando", datos["web"])  # del catálogo
            self.assertNotIn("cuando", datos["mio"])  # propio: siempre
            lista = {m["nombre"]: m["modo"] for m in extensiones.listar(raiz)["mcp"]}
            self.assertEqual(lista, {"web": "auto", "mio": "siempre"})
            extensiones.mcp_modo("web", "siempre", raiz)
            self.assertEqual({m["nombre"]: m["modo"] for m in extensiones.listar(raiz)["mcp"]}["web"], "siempre")
            extensiones.mcp_modo("web", "auto", raiz)
            self.assertEqual({m["nombre"]: m["modo"] for m in extensiones.listar(raiz)["mcp"]}["web"], "auto")
            with self.assertRaises(ValueError):
                extensiones.mcp_modo("web", "nunca", raiz)
            g = mcp_cliente.Gestor(raiz, raiz / "mcp.json")
            elegidos, _ = seleccion.elegir(g.definiciones, "descarga esta url http://x", raiz)
            self.assertEqual(sorted(elegidos), ["mio", "web"])
            elegidos, _ = seleccion.elegir(g.definiciones, "escribe una calculadora", raiz)
            self.assertEqual(elegidos, ["mio"])

    def test_cuando_mal_formado_se_rechaza(self):
        with tempfile.TemporaryDirectory() as t, self.assertRaises(ValueError):
            extensiones.mcp_agregar({"nombre": "a", "command": "x", "cuando": {"palabras": "no-lista"}}, Path(t))

    def test_ofrecer_con_lista_vacia_no_arranca_nada(self):
        with tempfile.TemporaryDirectory() as t:
            raiz = Path(t)
            (raiz / "mcp.json").write_text('{"mcpServers": {"a": {"command": "no-existe-xyz"}}}', encoding="utf-8")
            g = mcp_cliente.Gestor(raiz, raiz / "mcp.json")
            self.assertEqual(g.ofrecer(1000, []), ([], []))
            self.assertEqual(g._abiertos, {})


if __name__ == "__main__":
    unittest.main()
