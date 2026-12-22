"""Se carga solo al arrancar un Python que tenga esta carpeta delante en PYTHONPATH (agente/proteccion.py): aplica
../bases_en_copia.py y después deja pasar el sitecustomize que ya hubiera en el entorno."""
import os
import sys


def _arrancar() -> None:
    import importlib.util
    from importlib.machinery import PathFinder

    aqui = os.path.dirname(os.path.abspath(__file__))
    copia = os.environ.get("AGENTE_SOLO_BASES")
    if copia:
        try:
            ficha = importlib.util.spec_from_file_location("_agente_bases", os.path.join(os.path.dirname(aqui), "bases_en_copia.py"))
            modulo = importlib.util.module_from_spec(ficha)
            ficha.loader.exec_module(modulo)
            modulo.redirigir(copia, os.environ.get("AGENTE_ORIGINAL", ""))
        except BaseException as e:  # sin protección no se ejecuta nada: escribiría en los datos del usuario
            sys.stderr.write(f"No pude proteger los datos del usuario; no ejecuto nada ({type(e).__name__}: {e})\n")
            sys.stderr.flush()
            os._exit(3)
    resto = [p for p in sys.path if p and os.path.normcase(os.path.abspath(p)) != os.path.normcase(aqui)]
    ficha = PathFinder.find_spec("sitecustomize", resto)
    if ficha and ficha.loader:  # el del usuario o el de su Python: sigue haciendo lo suyo
        modulo = importlib.util.module_from_spec(ficha)
        ficha.loader.exec_module(modulo)


_arrancar()
