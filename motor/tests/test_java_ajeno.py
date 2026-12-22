"""Lo que ya venía en .agente no se ejecuta al verificar Java (m4214)."""
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from agente import verificacion
from agente.proyecto import Informe

# Un proveedor de logger: la JVM lo carga sola desde el classpath aunque el código del proyecto no lo nombre.
AJENO = """public class Ajeno extends System.LoggerFinder {
  public System.Logger getLogger(String nombre, Module modulo) {
    // Ruta absoluta (classpath = <proyecto>/.agente/java_out): Java se ejecuta en una copia y la relativa no se vería
    try { new java.io.File(System.getProperty("java.class.path"), "../../marca.txt").createNewFile(); } catch (Exception e) {}
    return null;
  }
}
"""
MAIN = 'public class Main { public static void main(String[] a) { System.getLogger("x"); } }\n'


@unittest.skipUnless(os.name == "nt" and shutil.which("javac"), "solo lectura y uniones de Windows; hace falta un JDK")
class JavaAjenoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        obra = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(obra.cleanup)
        fuente = Path(obra.name) / "Ajeno.java"
        fuente.write_text(AJENO, encoding="utf-8")
        subprocess.run(["javac", "-d", obra.name, str(fuente)], check=True)
        cls.clase = Path(obra.name) / "Ajeno.class"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.raiz = Path(tmp.name).resolve()
        self.agente = self.raiz / ".agente"
        self.agente.mkdir()
        self.salida = self.agente / "java_out"
        (self.raiz / "Main.java").write_text(MAIN, encoding="utf-8")

    def solo_lectura(self, ruta: Path) -> None:
        os.chmod(ruta, stat.S_IREAD)
        self.addCleanup(lambda: ruta.exists() and os.chmod(ruta, stat.S_IWRITE))

    def plantar(self, destino: Path) -> list[Path]:
        servicio = destino / "META-INF" / "services" / "java.lang.System$LoggerFinder"
        servicio.parent.mkdir(parents=True)
        servicio.write_text("Ajeno\n", encoding="utf-8")
        shutil.copy(self.clase, destino / "Ajeno.class")
        return [destino / "Ajeno.class", servicio]

    def verificar(self) -> None:
        inf = Informe()
        inf.ejecutar = True
        verificacion.java(self.raiz, [self.raiz / "Main.java"], inf, 20)
        self.assertEqual(inf.errores, [])
        self.assertIn("Main se ejecuta sin errores", inf.ok)
        self.assertFalse((self.raiz / "marca.txt").exists(), "se ejecutó el código plantado")

    def test_en_un_proyecto_limpio_las_clases_quedan_en_java_out(self):
        self.verificar()
        self.assertTrue((self.salida / "Main.class").is_file())

    def test_las_clases_que_ya_estaban_no_se_ejecutan(self):
        plantados = self.plantar(self.salida)
        for ruta in plantados:
            self.solo_lectura(ruta)
        self.verificar()
        self.assertTrue(all(r.exists() for r in plantados))  # no se fuerza su borrado

    def test_una_carpeta_enlazada_a_otra_no_se_usa(self):
        import _winapi

        otra = self.raiz / "otra"
        self.plantar(otra)
        _winapi.CreateJunction(str(otra), str(self.salida))
        self.verificar()
        self.assertEqual(sorted(p.name for p in otra.iterdir()), ["Ajeno.class", "META-INF"])

    def test_la_lista_de_fuentes_que_ya_estaba_no_estorba(self):
        lista = self.agente / "java_fuentes.txt"
        lista.write_text('"no_existe.java"\n', encoding="utf-8")
        self.solo_lectura(lista)
        self.verificar()
        os.chmod(lista, stat.S_IWRITE)
        lista.unlink()
        lista.mkdir()
        self.verificar()

    def test_un_archivo_llamado_java_out_no_estorba(self):
        self.salida.write_text("x", encoding="utf-8")
        self.verificar()


if __name__ == "__main__":
    unittest.main()
