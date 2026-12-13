"""Actualización sin intervención (GitHub Actions): descarga, verifica, analiza y genera el panel."""
import builtins
import getpass
import os
import runpy
import sys
import time

for v in ("LOGGER_USER", "LOGGER_PASS"):
    if not os.environ.get(v):
        sys.exit(f"Falta el secreto {v} (Settings > Secrets and variables > Actions).")

os.environ.setdefault("ZL_COPIA_1", "datos/originales")
os.environ.setdefault("ZL_COPIA_2", "")
os.environ.setdefault("ZL_PROCESADOS", "datos/procesados")
os.environ.setdefault("ZL_PANEL", "panel")


def falso_input(msg=""):
    m = msg.lower()
    if "descargar" in m:
        return "s"
    return os.environ["LOGGER_USER"] if "usuario" in m else ""


builtins.input = falso_input
getpass.getpass = lambda msg="": os.environ["LOGGER_PASS"]

t0 = time.time()
runpy.run_path("funcional3.py", run_name="__main__")

res = os.path.join(os.environ["ZL_PROCESADOS"], "resumen_diario.csv")
if not os.path.exists(res) or os.path.getmtime(res) < t0:
    sys.exit("ERROR: no se generó el resumen diario (mira el registro de arriba).")
alertas = os.path.join(os.environ["ZL_PROCESADOS"], "alertas.csv")
if os.path.exists(alertas) and ",COPIA," in open(alertas, encoding="utf-8").read():
    sys.exit("ERROR: hay alertas de COPIA (archivos que no coinciden); revisa el registro.")

sys.argv = ["generar_panel.py", "--archivo"]
runpy.run_path("generar_panel.py", run_name="__main__")
if not os.path.exists(os.path.join(os.environ["ZL_PANEL"], "index.html")):
    sys.exit("ERROR: no se generó el panel.")
print("\nActualización completada.")
