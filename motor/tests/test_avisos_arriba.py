"""Avisos de la web que no deben quedar enterrados entre el ruido, y la entrada de un proyecto con blueprint (carpeta 33)."""
import shutil
import tempfile
import unittest
from pathlib import Path

from agente import verificacion
from agente.cierre_honesto import errores_del_informe
from agente.proyecto import Informe


class AvisosArriba(unittest.TestCase):
    def test_el_aviso_importante_sale_primero(self):
        inf = Informe()
        for i in range(12):
            inf.avisos.append(f"tests/t.py:{i} variable asignada y NUNCA usada")
        inf.aviso_arriba("1 archivo se carga de internet (cdn.jsdelivr.net): chart.js@4")
        lineas = [x for x in inf.texto(10000).splitlines() if x.startswith("- ")]
        self.assertIn("de internet", lineas[0])
        self.assertEqual(len(lineas), 13)

    def test_el_resto_conserva_su_orden(self):
        inf = Informe()
        inf.avisos += ["a", "b"]
        inf.aviso_arriba("z")
        inf.avisos.append("c")
        lineas = [x for x in inf.texto(1000).splitlines() if x.startswith("- ")]
        self.assertEqual(lineas, ["- z", "- a", "- b", "- c"])

    def test_cuenta_como_aviso(self):
        inf = Informe()
        inf.aviso_arriba("x")
        self.assertIn("1 AVISOS", inf.texto(1000))


class InformeQueNoCabe(unittest.TestCase):
    """m4325: con 18 errores el corte por el final se llevaba los de datos, los SIN PROBAR y los avisos."""

    def informe(self):
        inf = Informe()
        traza = "\n    Traceback (most recent call last):" + "\n    File \"app.py\", line 9, in vista\n      x = int(v)" * 6
        for i in range(15):
            inf.errores.append(f"app.py: al enviar POST /ruta{i}/guardar, la web responde error 500:{traza}\n    ValueError: cosa {i % 2}")
        inf.errores.append("app.py: el enlace «Nuevo» no abre ningún formulario: " + "explicación " * 60)
        inf.errores.append("app.py: abrir /productos/1/editar y darle a Guardar sin cambiar nada estropea la fila 1 de «productos»")
        inf.errores.append("app.py: al probar valores raros, POST /stock con cantidad=-1, la base de datos guarda un negativo en t.stock")
        inf.aviso_arriba("app.py: SIN PROBAR la venta: no hay productos. Esta prueba no sabe si funciona: compruébalo tú.")
        inf.aviso_arriba("app.py: SIN PROBAR las secciones «Caja». Esta prueba no sabe si funciona: compruébalo tú.")
        inf.avisos += [f"mod.py:{i} variable asignada y NUNCA usada" for i in range(30)]
        return inf

    def test_estan_todos_los_errores_y_los_sin_probar(self):
        txt = self.informe().texto(6000)
        self.assertLessEqual(len(txt), 6000)
        dichos = errores_del_informe(txt)
        self.assertEqual(len(dichos), 18, txt)
        for i in range(15):
            self.assertIn(f"POST /ruta{i}/guardar", txt)
        for trozo in ("SIN PROBAR la venta: no hay productos", "SIN PROBAR las secciones «Caja»", "AVISOS (revisa cada uno)",
                      "ValueError: cosa 0", "[... informe recortado]"):
            self.assertIn(trozo, txt)
        self.assertEqual(txt.count("Esta prueba no sabe si funciona"), 1)  # el consejo común, una vez

    def test_primero_los_que_estropean_datos(self):
        for maximo in (6000, 100000):
            primeras = [p for p, _ in errores_del_informe(self.informe().texto(maximo))]
            self.assertIn("estropea la fila", primeras[0])
            self.assertIn("guarda un negativo", primeras[1])

    def test_la_traza_repetida_se_dice_una_vez(self):
        inf = Informe()
        inf.errores = [f"error {i}:\n    File \"a.py\", line 1, in f\n    KeyError: 'x' " + "y" * 150 for i in range(20)]
        txt = inf.texto(3000)
        self.assertEqual(txt.count("KeyError"), 1, txt)
        self.assertIn("(misma traza que el error 1)", txt)
        self.assertEqual(len(errores_del_informe(txt)), 20)

    def test_si_cabe_no_se_toca(self):
        inf = Informe()
        inf.errores = ["a mal:\n    una traza", "b mal"]
        inf.aviso_arriba("app.py: SIN PROBAR x. Esta prueba no sabe si funciona.")
        self.assertIn("- a mal:\n    una traza\n- b mal", inf.texto(6000))
        self.assertIn("Esta prueba no sabe si funciona.", inf.texto(6000))


class EntradaConBlueprint(unittest.TestCase):
    def setUp(self):
        self.raiz = Path(tempfile.mkdtemp(prefix="agente_t_"))
        self.addCleanup(shutil.rmtree, self.raiz, ignore_errors=True)

    def test_main_sin_arranque_cede_ante_app(self):
        (self.raiz / "main.py").write_text("from flask import Blueprint\nmain_bp = Blueprint('main', __name__)\n")
        (self.raiz / "app.py").write_text("if __name__ == '__main__':\n    crear_app().run()\n")
        rutas = [self.raiz / "main.py", self.raiz / "app.py"]
        self.assertEqual(verificacion.entrada_python(self.raiz, rutas).name, "app.py")

    def test_main_con_arranque_sigue_ganando(self):
        (self.raiz / "main.py").write_text("if __name__ == '__main__':\n    pass\n")
        (self.raiz / "app.py").write_text("if __name__ == '__main__':\n    pass\n")
        rutas = [self.raiz / "main.py", self.raiz / "app.py"]
        self.assertEqual(verificacion.entrada_python(self.raiz, rutas).name, "main.py")

    def test_sin_ninguno_con_arranque_queda_como_antes(self):
        (self.raiz / "main.py").write_text("x = 1\n")
        self.assertEqual(verificacion.entrada_python(self.raiz, [self.raiz / "main.py"]).name, "main.py")


if __name__ == "__main__":
    unittest.main()
