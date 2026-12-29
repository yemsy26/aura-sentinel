"""Gravedad del revisor: un [CRITICO] que el propio revisor retira en su última frase no rechaza (el modelo local lista
así lo que está bien), y uno real sí. Los esquemas que Tauri genera (gen/, icons/) no son código para nadie."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import revision, verificacion

# Líneas reales del modelo local (Qwen3.6-35B-A3B) en la revisión de Aura-Monitor (r490).
RETIRADAS = [
    ("- [CRITICO] src-tauri/src/main.rs:20 - `System::new_all()` consume mucha memoria y tiempo al iniciar; para un monitor "
     "es preferible `System::new()`. Sin embargo, no rompe la funcionalidad."),
    ("- [CRITICO] src/main.ts:58-65 - `checkTauri()` invoca el comando para detectar Tauri. Esto es correcto según la lógica, "
     "pero es una ineficiencia. No es un error crítico de funcionamiento, pero es una mala práctica."),
    ("- [CRITICO] src-tauri/src/main.rs:30 - Devuelve `Result<SystemStats, String>`; es preferible `anyhow::Result`. "
     "Sin embargo, funciona."),
    ("- [CRITICO] src/main.ts:25-36 - El estado de RAM solo se muestra como texto. No es un error, pero es funcionalidad "
     "incompleta en cuanto a feedback visual."),
    "- [CRITICO] src/main.ts:1 - Importa `invoke` desde `@tauri-apps/api/core`. Esto es correcto para Tauri 2.",
    ("- [CRITICO] src-tauri/Cargo.toml:14 - Usa `sysinfo = \"0.37\"`. Esta versión es compatible con Tauri 2. No hay "
     "problemas de compatibilidad."),
    ("- [CRITICO] src/main.ts:43-53 - El bloque `catch` actualiza la UI con \"Error\". Esto es bueno. Pero no reintenta la "
     "llamada. Es aceptable."),
    ("- [CRITICO] src-tauri/src/main.rs:14-26 - `AppState` guarda una instancia de `System`. Es la forma estándar de usar "
     "`sysinfo` en un daemon, por lo que es aceptable."),
    "- [CRITICO] src-tauri/src/main.rs:56-60 - El `Builder` registra el comando. Es la estructura correcta para Tauri 2.",
    ("- [CRITICO] src\\main.ts:67-80 - `checkTauri` hace un `invoke` real en vez de `isTauri()`. Sin embargo, dado que "
     "funciona, no es CRÍTICO para la funcionalidad básica."),
    "- [CRITICO] src/main.ts:5 - nombre poco claro; no rompe la funcionalidad - renómbralo",  # una sola frase
]
REALES = [
    ("- [CRITICO] src/main.ts:79 - updateStats se llama una vez. Es correcto llamarla al inicio, pero falta "
     "setInterval(updateStats, 1000)."),
    "- [CRITICO] main.py:40 - el break no rompe el bucle externo y la partida nunca acaba - usa una bandera",
    "- [CRITICO] src/main.ts:5 - invoke(\"get_stats\") no existe. No es un error de compilación, pero falla al ejecutarse.",
    ("- [CRITICO] src/main.ts:18 - getElementById(\"cpu-percent\") no existe en index.html: el valor nunca se muestra - "
     "usa \"cpu-usage\". Esto es correcto en el resto del archivo, salvo esa línea."),
    "- [CRÍTICO] src-tauri/src/main.rs:58 - get_system_stats no está en generate_handler! - regístralo",  # con tilde
    "- [CRITICO] src-tauri/src/main.rs:41 - `cpus[0]` solo mide el primer núcleo. El requisito pide el uso de la CPU.",
]


def revision_con(problemas: list[str], veredicto: str = "APROBADO") -> str:
    return "REQUISITOS:\n- cada 1000 ms -> CUMPLE (src/main.ts:79)\nPROBLEMAS:\n" + "\n".join(problemas) + \
        f"\nVEREDICTO: {veredicto}"


class Gravedad(unittest.TestCase):
    def test_critico_retirado_en_su_ultima_frase_no_cuenta(self):
        for linea in RETIRADAS:
            with self.subTest(linea=linea[:60]):
                self.assertEqual(revision.criticos(revision_con([linea])), [])

    def test_critico_real_cuenta_aunque_diga_algo_positivo(self):
        for linea in REALES:
            with self.subTest(linea=linea[:60]):
                self.assertEqual(revision.criticos(revision_con([linea])), [linea])

    def test_revisar_aprueba_si_solo_quedan_criticos_retirados(self):
        class Modelo:
            contexto = 32768

            def __init__(self, texto):
                self.texto = texto

            def chat(self, *_):
                return {"content": self.texto}

        d = Path(tempfile.mkdtemp(prefix="agente_gravedad_"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (d / "main.py").write_text("print('hola')\n", encoding="utf-8")
        _, ok = revision.revisar(Modelo(revision_con(RETIRADAS[:3] + ["- [MEDIO] main.py:1 - sin docstring - añádelo"])),
                                 d, "saluda", "")
        self.assertTrue(ok)
        _, ok = revision.revisar(Modelo(revision_con(RETIRADAS[:1], "CAMBIOS NECESARIOS")), d, "saluda", "")
        self.assertFalse(ok)  # el filtro no le enmienda el veredicto

    def test_aprobado_con_todo_cumplido_no_lo_tumba_un_critico(self):
        """m4224: el modelo aprueba, da por cumplidos los requisitos y aun así deja un [CRITICO] divagante."""
        self.assertTrue(revision.aprobada(revision_con(REALES[:1])))
        self.assertTrue(revision.aprobada(revision_con(REALES[:1]).replace("-> CUMPLE", "→ **CUMPLE**")))
        self.assertFalse(revision.aprobada(revision_con(REALES[:1], "CAMBIOS NECESARIOS")))

    def test_aprobado_con_requisitos_dudosos_sigue_bloqueado_por_un_critico(self):
        for requisitos in ("- cada 1000 ms -> NO CUMPLE: falta setInterval",
                           "- cada 1000 ms -> CUMPLE PARCIALMENTE (src/main.ts:79)",
                           "- cada 1000 ms -> CUMPLE (parcialmente)",
                           "- cada 1000 ms -> MEDIO",
                           "- cada 1000 ms: solo una vez",
                           "- uso de CPU -> CUMPLE (a.ts:1)\n- cada 1000 ms -> NO CUMPLE: falta",
                           ""):
            with self.subTest(requisitos=requisitos):
                texto = f"REQUISITOS:\n{requisitos}\nPROBLEMAS:\n{REALES[0]}\nVEREDICTO: APROBADO"
                self.assertFalse(revision.aprobada(texto))
        self.assertFalse(revision.aprobada(f"PROBLEMAS:\n{REALES[0]}\nVEREDICTO: APROBADO"))  # sin lista
        for despues in ("\nCorrijo: VEREDICTO: CAMBIOS NECESARIOS", "\n- cada 1000 ms -> NO CUMPLE: falta"):
            with self.subTest(despues=despues):
                self.assertFalse(revision.aprobada(revision_con(REALES[:1]) + despues))

    def test_el_prompt_define_la_gravedad_por_la_consecuencia(self):
        """Por tipos ("lo frágil es MEDIO") el modelo rebajaba a MEDIO un id del DOM que no existe; por la consecuencia no."""
        sistema = " ".join(revision.SISTEMA.split())
        self.assertIn("CRITICO si, tal como está el código, al ejecutarlo algo falla o un requisito no se cumple", sistema)
        self.assertIn("MEDIO si solo fallaría en otras condiciones o es mejorable", sistema)
        self.assertIn("Lo que compruebas y está bien no es un problema: nunca lo marques CRITICO", sistema)


GIMNASIO = ("Quiero un sistema para mi gimnasio: registrar a los socios y su plan de pago, saber quién está al día y quién "
            "debe, marcar la entrada de cada socio avisando si tiene la cuota vencida, y ver cuánto dinero entró cada mes. Lo "
            "va a usar la persona de recepción, y yo como dueño quiero verlo todo.")
NOTAS = "Seguridad de roles, validación de datos, y que el empleado no pueda ver información sensible del negocio"
INVENTADA = ("- Empleado no puede ver información sensible del negocio -> NO CUMPLE: `/cuotas` (app.py:388) muestra el monto",
             "- [CRITICO] app.py:388 - `/cuotas` no tiene `@requiere_rol('admin')`: enseña información sensible al empleado - ponlo")


def del_gimnasio(*requisitos: str, problemas: tuple[str, ...] = ()) -> str:
    return "\n".join(["REQUISITOS", "- Registrar socios y plan de pago -> CUMPLE", *requisitos, "", "PROBLEMAS", *problemas,
                      "", "VEREDICTO: CAMBIOS NECESARIOS"])


class ExigenciasDelEncargo(unittest.TestCase):
    """m4344: el revisor dio por pedido lo que el propio agente había anotado y el agente cerró con llave pantallas que la
    persona de recepción tenía que usar."""

    def test_lo_que_solo_esta_en_las_notas_del_agente_no_se_exige(self):
        texto = revision.sin_inventados(del_gimnasio(INVENTADA[0], problemas=INVENTADA[1:]), GIMNASIO, NOTAS)
        self.assertNotIn("sensible del negocio -> NO CUMPLE", texto)
        self.assertNotIn("requiere_rol", texto)
        self.assertIn("no la implementes", texto)
        self.assertTrue(revision.aprobada(texto))

    def test_lo_pedido_se_sigue_exigiendo_aunque_este_en_las_notas(self):
        pedida = "- Marcar la entrada avisando si la cuota está vencida -> NO CUMPLE: no avisa"
        texto = revision.sin_inventados(del_gimnasio(pedida), GIMNASIO, "que avise si la cuota está vencida al entrar")
        self.assertEqual(texto, del_gimnasio(pedida))

    def test_lo_que_el_revisor_ve_sin_notas_se_queda(self):
        visto = "- Copia de seguridad automática nocturna -> NO CUMPLE"
        self.assertEqual(revision.sin_inventados(del_gimnasio(visto), GIMNASIO, NOTAS), del_gimnasio(visto))

    def test_el_resto_de_problemas_sigue_rechazando(self):
        real = "- [CRITICO] app.py:40 - la entrada no comprueba la cuota vencida - compruébala"
        texto = revision.sin_inventados(del_gimnasio(INVENTADA[0], problemas=(INVENTADA[1], real)), GIMNASIO, NOTAS)
        self.assertIn(real, texto)
        self.assertNotIn("requiere_rol", texto)
        self.assertFalse(revision.aprobada(texto))


class GeneradoPorTauri(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_gen_"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def escribir(self, *rutas: str) -> None:
        for ruta in rutas:
            p = self.dir / ruta
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("{}", encoding="utf-8")

    def test_gen_e_icons_junto_a_tauri_conf_no_son_codigo_para_nadie(self):
        """ignorado() lo usan el mapa, los checkpoints, vulture y el revisor."""
        self.escribir("src-tauri/tauri.conf.json", "src-tauri/capabilities/default.json", "src-tauri/gen/schemas/acl.json",
                      "src-tauri/icons/android/values/ic_launcher_background.xml", "gen/api.json", "otro/icons/a.json")
        vistos = {p.relative_to(self.dir).as_posix() for p in verificacion.archivos(self.dir, ".json", ".xml")}
        self.assertEqual(vistos, {"src-tauri/tauri.conf.json", "src-tauri/capabilities/default.json", "gen/api.json",
                                  "otro/icons/a.json"})  # gen/ e icons/ sin tauri.conf.json al lado son del proyecto
        self.assertFalse(hasattr(revision, "_generado"))  # la regla vive solo en ignorado()


if __name__ == "__main__":
    unittest.main()
