import glob
import hashlib
import os
import time
import traceback
from datetime import datetime
from getpass import getpass

try:
    import numpy as np
    import pandas as pd
    import requests
    from requests.auth import HTTPBasicAuth
except ImportError as e:
    print("Falta una librería:", e)
    print("Instálala con: python -m pip install requests pandas numpy")
    input("\nPulsa ENTER para salir...")
    raise SystemExit

# ===================== CONFIGURACIÓN =====================
HOST = "http://casacebolo.mooo.com"
BASE_GDIR = f"{HOST}/maintenance/gdir.cgi"
COPIA_1 = os.environ.get("ZL_COPIA_1", r"F:\python\web zlogger3\originales")
COPIA_2 = os.environ.get("ZL_COPIA_2", r"D:\copia_zlogger3")          # "" para omitirla
PROCESADOS = os.environ.get("ZL_PROCESADOS", r"F:\python\web zlogger3\procesados")

PAUSA = 0.2                  # segundos entre descargas
REINTENTOS = 3

MAX_HUECO_S = 120            # huecos mayores no se integran en kWh
GRACIA_MIN = 5               # presencia en los primeros minutos tras la puerta = gente saliendo
MIN_VACIA = 15               # un tramo sin presencia solo es VACIA si dura al menos esto
FIRME_MIN = 120              # tramo VACIA "firme"
UMBRAL_CARGA_KW = 1.0        # carga alta (horno, freidora, lavadora...)
HUECO_EPISODIO_MIN = 5
BASE_ALERTA_KW = 0.09        # consumo base de la casa vacía por encima de esto = alerta
Z_NOCHE = 4.0
CAMBIO_PERSONAS = pd.Timestamp("2026-11-17")   # llega el hijo: 3 personas
DIAS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
# =========================================================


def sha256_bytes(datos):
    return hashlib.sha256(datos).hexdigest()


def sha256_archivo(ruta):
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for bloque in iter(lambda: f.read(65536), b""):
            h.update(bloque)
    return h.hexdigest()


def iso(dia):
    return f"{dia[:4]}-{dia[4:6]}-{dia[6:]}"


# ---------------------- Descarga ----------------------
def listar(s, ruta, sid="1234"):
    carpetas, archivos, idx = [], [], 0
    while idx <= 200:
        r = s.get(BASE_GDIR, params={"path": ruta, "idx": str(idx), "sid": sid}, timeout=20)
        r.raise_for_status()
        n = 0
        for linea in r.text.splitlines():
            if linea.startswith("2;"):
                nombre = linea[2:].strip()
                if nombre not in (".", ".."):
                    carpetas.append(nombre)
                    n += 1
            elif linea.startswith("3;"):
                archivos.append(linea[2:].strip())
                n += 1
        if n == 0:
            break
        idx += 1
    return carpetas, archivos


def descargar(s, url):
    ultimo = None
    for _ in range(REINTENTOS):
        try:
            r = s.get(url, timeout=60)
            r.raise_for_status()
            esperado = r.headers.get("Content-Length")
            if esperado is not None and int(esperado) != len(r.content):
                raise ValueError(f"tamaño {len(r.content)} != Content-Length {esperado}")
            return r.content
        except Exception as e:
            ultimo = e
            time.sleep(1)
    raise RuntimeError(f"falló tras {REINTENTOS} intentos: {ultimo}")


def completo(datos):
    """Un CSV horario está cerrado si tiene 60 filas y la última es en punto (mm:ss = 00:00)."""
    lineas = datos.decode("utf-8", errors="replace").splitlines()
    if len(lineas) != 61:
        return False
    try:
        t = datetime.strptime(lineas[-1].split(";")[2], "%d/%m/%Y %H:%M:%S")
    except Exception:
        return False
    return t.minute == 0 and t.second == 0


def sincronizar(s, destinos, hoy):
    problemas = []
    tot = {"nuevos": 0, "copiados": 0, "iguales": 0}
    dias, _ = listar(s, "/LOG/")
    for dia in sorted(dias):
        _, archivos = listar(s, f"/LOG/{dia}/")
        csvs = sorted(a for a in archivos if a.upper().endswith(".CSV"))
        ultimo_hoy = csvs[-1] if (dia == hoy and csvs) else None
        nuevos = copiados = 0
        for nombre in csvs:
            rutas = [os.path.join(d, dia, nombre) for d in destinos]
            existen = [r for r in rutas if os.path.exists(r)]
            if len(existen) == len(rutas):
                if len({sha256_archivo(r) for r in rutas}) == 1:
                    tot["iguales"] += 1
                else:
                    problemas.append(f"{dia}/{nombre}: las copias son DIFERENTES (no se toca nada)")
                continue
            try:
                if existen:
                    with open(existen[0], "rb") as f:
                        datos = f.read()
                    origen = "copiado"
                else:
                    datos = descargar(s, f"{HOST}/sdcard/LOG/{dia}/{nombre}")
                    origen = "nuevo"
                    time.sleep(PAUSA)
            except Exception as e:
                problemas.append(f"{dia}/{nombre}: {e}")
                continue
            if nombre == ultimo_hoy and not completo(datos):
                print(f"  {dia}/{nombre}: aún se está escribiendo, se recogerá en la próxima ejecución")
                continue
            h = sha256_bytes(datos)
            for r in rutas:
                if not os.path.exists(r):
                    os.makedirs(os.path.dirname(r), exist_ok=True)
                    with open(r, "xb") as f:
                        f.write(datos)
                if sha256_archivo(r) != h:
                    problemas.append(f"{dia}/{nombre}: hash distinto en {r}")
            if origen == "nuevo":
                nuevos += 1
            else:
                copiados += 1
        if nuevos or copiados:
            print(f"  {dia}: {nuevos} descargados, {copiados} copiados entre copias")
        tot["nuevos"] += nuevos
        tot["copiados"] += copiados
    return tot, problemas


def escribir_manifiestos(destinos):
    for base in destinos:
        for carpeta in sorted(glob.glob(os.path.join(base, "2*"))):
            csvs = sorted(glob.glob(os.path.join(carpeta, "*.CSV")))
            if not os.path.isdir(carpeta) or not csvs:
                continue
            dia = os.path.basename(carpeta)
            with open(os.path.join(carpeta, f"manifiesto_{dia}.sha256"), "w", encoding="utf-8") as f:
                for r in csvs:
                    f.write(f"{sha256_archivo(r)}  {os.path.basename(r)}\n")


# ---------------------- Análisis ----------------------
def consolidar(alerta, hoy_iso):
    ficheros = sorted(glob.glob(os.path.join(COPIA_1, "2*", "*.CSV")))
    if not ficheros:
        raise SystemExit("No hay CSV en la copia 1. Ejecuta primero la descarga.")
    trozos = [pd.read_csv(f, sep=";", decimal=",", encoding="utf-8").assign(ARCHIVO=os.path.basename(f))
              for f in ficheros]
    d = pd.concat(trozos, ignore_index=True)
    d["TIMESTAMP"] = pd.to_datetime(d["TIMESTAMP"], format="%d/%m/%Y %H:%M:%S")

    filas = d.groupby("ARCHIVO").agg(n=("INDEX", "size"), t=("TIMESTAMP", "min")).sort_values("t")
    for nombre, r in filas.iloc[1:].iterrows():          # el primer CSV puede ser parcial
        if r["n"] != 60:
            alerta(r["t"].strftime("%Y-%m-%d"), "DATOS", f"{nombre}: {int(r['n'])} filas (se esperaban 60)")
    dup = int(d.duplicated(subset="INDEX").sum())
    if dup:
        alerta(hoy_iso, "DATOS", f"{dup} filas duplicadas por INDEX (se descartan)")

    d = d.drop_duplicates(subset="INDEX").sort_values("TIMESTAMP").reset_index(drop=True)
    d["DT_S"] = d["TIMESTAMP"].diff().dt.total_seconds()
    saltos = int((d["INDEX"].diff().iloc[1:] != 1).sum())
    if saltos:
        alerta(hoy_iso, "DATOS", f"{saltos} saltos en INDEX (distinto de +1)")
    for _, r in d[d["DT_S"] > MAX_HUECO_S].iterrows():
        alerta(r["TIMESTAMP"].strftime("%Y-%m-%d"), "DATOS",
               f"hueco de {r['DT_S'] / 60:.0f} min que acaba en {r['TIMESTAMP']:%d/%m %H:%M}")

    dt_h = d["DT_S"].where(d["DT_S"] <= MAX_HUECO_S, 0).fillna(0) / 3600
    d["KWH"] = d["KW"] * dt_h
    d["PRESENCIA"] = ((d["SALON_Y_COCINA"] == 1) | (d["HABITACIONES"] == 1)).astype(int)
    return d


def segmentar(d):
    """Un tramo va de una activación de PUERTA a la siguiente. PUERTA_CASA no se usa."""
    p = d["PUERTA"] > 0
    onset = p & ~p.shift(fill_value=False)
    d = d.assign(SEG=onset.cumsum())
    filas = []
    for s, g in d[d["SEG"] > 0].groupby("SEG"):
        ini, fin = g["TIMESTAMP"].iloc[0], g["TIMESTAMP"].iloc[-1]
        pres = g[(g["PRESENCIA"] == 1) & (g["TIMESTAMP"] > ini + pd.Timedelta(minutes=GRACIA_MIN))]
        if len(pres):
            estado = "OCUPADA"
        elif len(g) >= MIN_VACIA:
            estado = "VACIA"
        else:
            estado = "OCUPADA"
        filas.append({"SEG": s, "INI": ini, "FIN": fin, "MIN": len(g), "ESTADO": estado,
                      "PRIMERA_PRES": pres["TIMESTAMP"].iloc[0] if len(pres) else pd.NaT,
                      "kW_medio": g["KW"].mean()})
    seg = pd.DataFrame(filas)
    seg["EN_CURSO"] = False
    seg.loc[seg.index[-1], "EN_CURSO"] = True            # el último tramo sigue abierto: provisional
    d["ESTADO"] = d["SEG"].map(seg.set_index("SEG")["ESTADO"]).fillna("DESCONOCIDO")
    return d, seg


def episodios(d):
    p = d["PUERTA"] > 0
    pulsos = d.loc[p & ~p.shift(fill_value=False), "TIMESTAMP"].to_numpy()

    def a_puertas(t):
        t64 = pd.Timestamp(t).to_datetime64()
        i = np.searchsorted(pulsos, t64, side="right")
        desde = (t64 - pulsos[i - 1]) / np.timedelta64(1, "m") if i > 0 else np.nan
        hasta = (pulsos[i] - t64) / np.timedelta64(1, "m") if i < len(pulsos) else np.nan
        return desde, hasta

    alta = d[d["KW"] >= UMBRAL_CARGA_KW].copy()
    gap = alta["TIMESTAMP"].diff()
    alta["EP"] = (gap.isna() | (gap > pd.Timedelta(minutes=HUECO_EPISODIO_MIN))).cumsum()
    ep = alta.groupby("EP").agg(INI=("TIMESTAMP", "min"), FIN=("TIMESTAMP", "max"),
                                MIN_ALTA=("KW", "size"), kW_medio=("KW", "mean"),
                                kW_max=("KW", "max"), kWh=("KWH", "sum"), COS_FI=("COS_FI", "mean"),
                                EN_VACIA=("ESTADO", lambda x: int((x == "VACIA").sum())))
    ep["DURACION_MIN"] = ((ep["FIN"] - ep["INI"]).dt.total_seconds() / 60 + 1).round(0)
    dh = [a_puertas(t) for t in ep["INI"]]
    ep["DESDE_PUERTA"] = [x[0] for x in dh]
    ep["HASTA_PUERTA"] = [x[1] for x in dh]
    return ep.reset_index(drop=True)


def zrobusto(s):
    med = s.median()
    mad = (s - med).abs().median() * 1.4826
    return pd.Series(0.0, index=s.index) if mad == 0 else (s - med) / mad


def resumen_diario(d, seg):
    d = d.assign(FECHA=d["TIMESTAMP"].dt.normalize(), HORA=d["TIMESTAMP"].dt.hour)
    r = d.groupby("FECHA").agg(MINUTOS=("KW", "size"), kWh=("KWH", "sum"), kW_max=("KW", "max"),
                               T_INT_MEDIA=("T_INTERIOR", "mean"), T_EXT_MEDIA=("T_EXTERIOR", "mean"),
                               T_EXT_MIN=("T_EXTERIOR", "min"), T_EXT_MAX=("T_EXTERIOR", "max"))
    noche = d[(d["HORA"] >= 23) | (d["HORA"] < 7)]
    vac = d[d["ESTADO"] == "VACIA"]
    r["kWh_23a7"] = noche.groupby("FECHA")["KWH"].sum()
    r["h_VACIA"] = vac.groupby("FECHA").size() / 60
    r["kWh_VACIA"] = vac.groupby("FECHA")["KWH"].sum()
    r["kWh_cargas_altas"] = d[d["KW"] >= UMBRAL_CARGA_KW].groupby("FECHA")["KWH"].sum()
    r["h_PRESENCIA"] = d.groupby("FECHA")["PRESENCIA"].sum() / 60
    r["SALIDAS"] = seg[seg["ESTADO"] == "VACIA"].groupby(seg["INI"].dt.normalize()).size()
    cols = ["kWh_23a7", "h_VACIA", "kWh_VACIA", "kWh_cargas_altas", "SALIDAS"]
    r[cols] = r[cols].fillna(0)
    r["COMPLETO"] = r["MINUTOS"] == 1440
    r["PERSONAS"] = np.where(r.index >= CAMBIO_PERSONAS, 3, 2)
    r["DIA"] = [DIAS[i] for i in r.index.day_of_week]
    return r


def main():
    hoy = datetime.now().strftime("%Y%m%d")
    hoy_iso = iso(hoy)
    alertas = []

    def alerta(fecha, tipo, detalle):
        alertas.append({"FECHA": fecha, "TIPO": tipo, "DETALLE": detalle})

    destinos = [COPIA_1]
    if COPIA_2:
        if os.path.isdir(os.path.splitdrive(COPIA_2)[0] + "\\"):
            destinos.append(COPIA_2)
        else:
            print(f"AVISO: la unidad de {COPIA_2} no existe; solo se usará la copia 1.")

    resp = input("¿Descargar los CSV nuevos de la SD? (S/n): ").strip().lower()
    if resp != "n":
        usuario = input("Usuario: ")
        contrasena = getpass("Contraseña: ")
        s = requests.Session()
        s.auth = HTTPBasicAuth(usuario, contrasena)
        print("\nSincronizando (solo lectura en la SD)...")
        tot, problemas = sincronizar(s, destinos, hoy)
        escribir_manifiestos(destinos)
        print(f"Descargados: {tot['nuevos']} | copiados entre copias: {tot['copiados']} | "
              f"ya idénticos en ambas: {tot['iguales']}")
        for p in problemas:
            alerta(hoy_iso, "COPIA", p)
    else:
        print("Se omite la descarga: análisis con las copias locales.")

    # Días con menos de 24 CSV en la copia 1 (salvo el primero y hoy)
    carpetas = sorted(os.path.basename(c) for c in glob.glob(os.path.join(COPIA_1, "2*")) if os.path.isdir(c))
    for i, dia in enumerate(carpetas):
        if i == 0 or dia == hoy:
            continue
        n = len(glob.glob(os.path.join(COPIA_1, dia, "*.CSV")))
        if n != 24:
            alerta(iso(dia), "ARCHIVOS", f"{dia}: {n} CSV en la copia (se esperaban 24)")

    d = consolidar(alerta, hoy_iso)
    d, seg = segmentar(d)
    ep = episodios(d)
    res = resumen_diario(d, seg)

    # ---- Alertas de consumo ----
    for _, t in seg[(seg["ESTADO"] == "VACIA") & (seg["MIN"] >= FIRME_MIN) & (seg["kW_medio"] > BASE_ALERTA_KW)].iterrows():
        alerta(t["INI"].strftime("%Y-%m-%d"), "BASE_VACIA",
               f"casa vacía {t['INI']:%d/%m %H:%M} -> {t['FIN']:%H:%M}: {t['kW_medio']:.3f} kW de media")
    for _, e in ep[ep["EN_VACIA"] > 0].iterrows():
        alerta(e["INI"].strftime("%Y-%m-%d"), "CARGA_CON_CASA_VACIA",
               f"{e['INI']:%d/%m %H:%M}: {e['DURACION_MIN']:.0f} min, {e['kW_medio']:.2f} kW, "
               f"{e['EN_VACIA']} min con la casa vacía (¿freidora o lavadora?)")
    comp = res[res["COMPLETO"]]
    if len(comp) >= 10:
        z = zrobusto(comp["kWh_23a7"])
        for f, zz in z[z.abs() > Z_NOCHE].items():
            alerta(f.strftime("%Y-%m-%d"), "NOCHE",
                   f"consumo 23-7 h de {comp.loc[f, 'kWh_23a7']:.2f} kWh (z={zz:.1f})")

    # ---- Guardado ----
    os.makedirs(PROCESADOS, exist_ok=True)
    cols_base = [c for c in d.columns if c != "SEG"]
    d[cols_base].to_csv(os.path.join(PROCESADOS, "datos_consolidados.csv"), index=False, encoding="utf-8")
    d[cols_base].to_csv(os.path.join(PROCESADOS, "datos_con_ocupacion_final.csv"), index=False, encoding="utf-8")
    seg.to_csv(os.path.join(PROCESADOS, "segmentos_puerta.csv"), index=False, encoding="utf-8")
    ep.to_csv(os.path.join(PROCESADOS, "episodios_carga.csv"), index=False, encoding="utf-8")
    res.to_csv(os.path.join(PROCESADOS, "resumen_diario.csv"), encoding="utf-8")
    al = pd.DataFrame(alertas, columns=["FECHA", "TIPO", "DETALLE"]).sort_values("FECHA")
    al.to_csv(os.path.join(PROCESADOS, "alertas.csv"), index=False, encoding="utf-8")

    # ---- Informe en pantalla ----
    print(f"\nDatos: {d['TIMESTAMP'].min():%d/%m/%Y %H:%M} -> {d['TIMESTAMP'].max():%d/%m/%Y %H:%M} ({len(d)} minutos)")
    ult = seg.iloc[-1]
    print(f"Tramo actual (provisional): {ult['ESTADO']} desde {ult['INI']:%d/%m %H:%M}")
    print("\nÚltimos 10 días (FALTAN_MIN: minutos sin datos en días ya cerrados):")
    v = res.tail(10).copy()
    v["FECHA"] = v.index.strftime("%d/%m")
    v["FALTAN_MIN"] = (1440 - v["MINUTOS"]).where(v.index < pd.Timestamp(hoy_iso), 0)
    print(v[["FECHA", "DIA", "PERSONAS", "kWh", "kWh_23a7", "h_VACIA", "kWh_VACIA", "kWh_cargas_altas",
             "SALIDAS", "T_EXT_MEDIA", "FALTAN_MIN"]].round(2).to_string(index=False))
    print(f"\nAlertas: {len(al)}")
    if len(al):
        print(al["TIPO"].value_counts().to_string())
        print("\nÚltimas 15:")
        print(al.tail(15).to_string(index=False))
    print(f"\nArchivos guardados en {PROCESADOS}")


try:
    main()
except SystemExit as e:
    print(e)
except Exception:
    print("\n*** ERROR ***")
    traceback.print_exc()

input("\nPulsa ENTER para salir...")
