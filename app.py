"""Servidor IoT del invernadero.

- Se conecta al broker Mosquitto, recibe la telemetria del Pico y la guarda en SQLite.
- Entrega el panel web (index.html) y empuja datos en tiempo real por WebSocket.
- Recibe ordenes del panel (protegidas con PIN) y las publica como comandos MQTT.
- Calcula resumenes y exporta CSV para estudiar el funcionamiento del invernadero.

Ejecutar:  python app.py      (luego abrir http://IP_DE_LA_PC:8000 en el celular)
"""
import asyncio
import csv
import hmac
import io
import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

import paho.mqtt.client as mqtt
import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response

BASE = Path(__file__).parent

# ======================== CONFIGURACION ========================
# Se pueden cambiar aqui o con variables de entorno.
MQTT_HOST = os.getenv("MQTT_HOST", "127.0.0.1")        # Mosquitto corre en esta misma PC
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_USER = os.getenv("MQTT_USER", "pico")
MQTT_PASS = os.getenv("MQTT_PASS", "INVERNADERO")
PANEL_PIN = os.getenv("PANEL_PIN", "1234")             # CAMBIAR: protege los comandos
HTTP_PORT = int(os.getenv("HTTP_PORT", "8000"))
DB_PATH = os.getenv("DB_PATH", str(BASE / "invernadero.db"))

GUARDAR_CADA_S = 10      # Una fila de lecturas cada 10 s (y otra en cada cambio de actuador)
SIN_DATOS_S = 15         # Pasado este tiempo sin telemetria se considera desconectado

# Rangos considerados "buenos" para la planta. AJUSTAR segun tu cultivo.
RANGOS_IDEALES = {
    "temperatura": (18.0, 28.0),     # °C
    "humedad_aire": (50.0, 80.0),    # %
    "humedad_suelo": (40.0, 70.0),   # %
}

TOPIC_DATOS = "invernadero/datos"
TOPIC_CMD = "invernadero/comandos"
TOPIC_ESTADO = "invernadero/estado"

COMANDOS_PERMITIDOS = {"ref_vent", "ref_foco", "ref_suelo", "modo_vent",
                       "modo_foco", "modo_bomba", "regar", "parar_riego"}

# ========================== BASE DE DATOS ========================
db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row
db_lock = threading.Lock()
with db_lock:
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS lecturas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL,
        temperatura REAL, humedad_aire REAL, humedad_suelo INTEGER, nivel_tanque INTEGER,
        bomba INTEGER, ventiladores INTEGER, foco INTEGER,
        ref_vent INTEGER, ref_foco INTEGER, ref_suelo INTEGER
    );
    CREATE INDEX IF NOT EXISTS idx_lecturas_ts ON lecturas(ts);
    CREATE TABLE IF NOT EXISTS ciclos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL,
        ciclo_n INTEGER, humedad_suelo INTEGER, nivel_tanque INTEGER,
        ref_suelo INTEGER, motivo TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_ciclos_ts ON ciclos(ts);
    CREATE TABLE IF NOT EXISTS eventos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL,
        tipo TEXT NOT NULL, detalle TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_eventos_ts ON eventos(ts);
    """)
    db.commit()


def sql(consulta, params=(), escribir=False):
    with db_lock:
        cur = db.execute(consulta, params)
        if escribir:
            db.commit()
            return cur.lastrowid
        return cur.fetchall()


def evento(tipo, detalle=""):
    sql("INSERT INTO eventos(ts, tipo, detalle) VALUES (?,?,?)",
        (time.time(), tipo, str(detalle)), escribir=True)


def r(valor, n=1):
    return None if valor is None else round(valor, n)


# =================== ESTADO EN VIVO / WEBSOCKET ==================
estado = {"datos": None, "ts": None, "ultimo_guardado": 0.0, "pico_online": None}
clientes = set()
loop = None
cliente_mqtt = None


def snapshot():
    ts = estado["ts"]
    edad = None if ts is None else round(time.time() - ts, 1)
    return {"datos": estado["datos"], "edad_s": edad,
            "conectado": edad is not None and edad < SIN_DATOS_S}


async def difundir():
    mensaje = json.dumps(snapshot())
    for ws in list(clientes):
        try:
            await ws.send_text(mensaje)
        except Exception:
            clientes.discard(ws)


def empujar():
    if loop is not None:
        asyncio.run_coroutine_threadsafe(difundir(), loop)


async def latido():
    while True:
        await asyncio.sleep(2)
        await difundir()


# ======================= PROCESO DE TELEMETRIA ====================
def procesar_datos(d):
    ahora = time.time()
    previo = estado["datos"]
    estado["datos"] = d
    estado["ts"] = ahora
    cambio_actuador = False

    if previo is not None:
        for clave, nombre in (("bomba", "bomba"), ("vent_entrada", "ventiladores"), ("foco", "foco")):
            if bool(d.get(clave)) != bool(previo.get(clave)):
                cambio_actuador = True
                encendido = bool(d.get(clave))
                if nombre == "bomba":
                    detalle = "suelo={}% nivel={}% {}".format(
                        d.get("humedad_suelo"), d.get("nivel_tanque"),
                        "manual" if d.get("riego_manual") else "automatico")
                else:
                    detalle = "T={}".format(d.get("temperatura"))
                evento("{}_{}".format(nombre, "on" if encendido else "off"), detalle)

        for clave in ("ref_ventilacion", "ref_foco", "ref_suelo",
                      "modo_vent", "modo_foco", "modo_bomba"):
            if d.get(clave) != previo.get(clave):
                evento("config", "{}: {} -> {}".format(clave, previo.get(clave), d.get(clave)))

        if d.get("ack_id") and d.get("ack_id") != previo.get("ack_id"):
            evento("ack", "{}: {}".format(d["ack_id"], d.get("ack_msg")))

        if d.get("ciclo_n") is not None and d.get("ciclo_n") != previo.get("ciclo_n"):
            sql("""INSERT INTO ciclos(ts, ciclo_n, humedad_suelo, nivel_tanque, ref_suelo, motivo)
                   VALUES (?,?,?,?,?,?)""",
                (ahora, d.get("ciclo_n"), d.get("humedad_suelo"), d.get("nivel_tanque"),
                 d.get("ref_suelo"), d.get("motivo_ciclo")), escribir=True)

    if cambio_actuador or ahora - estado["ultimo_guardado"] >= GUARDAR_CADA_S:
        estado["ultimo_guardado"] = ahora
        sql("""INSERT INTO lecturas(ts, temperatura, humedad_aire, humedad_suelo, nivel_tanque,
                                    bomba, ventiladores, foco, ref_vent, ref_foco, ref_suelo)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (ahora, d.get("temperatura"), d.get("humedad_aire"), d.get("humedad_suelo"),
             d.get("nivel_tanque"), int(bool(d.get("bomba"))), int(bool(d.get("vent_entrada"))),
             int(bool(d.get("foco"))), d.get("ref_ventilacion"), d.get("ref_foco"),
             d.get("ref_suelo")), escribir=True)


# ============================== MQTT ==============================
def on_connect(cli, userdata, flags, rc, *extra):
    if rc == 0 or str(rc) == "Success":
        print("MQTT conectado al broker", MQTT_HOST)
        cli.subscribe([(TOPIC_DATOS, 0), (TOPIC_ESTADO, 0)])
    else:
        print("MQTT: conexion rechazada:", rc)


def on_message(cli, userdata, msg):
    try:
        if msg.topic == TOPIC_DATOS:
            procesar_datos(json.loads(msg.payload))
            empujar()
        elif msg.topic == TOPIC_ESTADO:
            online = msg.payload.decode() == "online"
            if estado["pico_online"] is not None and online != estado["pico_online"]:
                evento("pico_online" if online else "pico_offline")
            estado["pico_online"] = online
            empujar()
    except Exception as exc:
        print("Error procesando", msg.topic, exc)


def crear_mqtt():
    try:
        cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="servidor_invernadero")
    except AttributeError:          # paho-mqtt 1.x
        cli = mqtt.Client(client_id="servidor_invernadero")
    cli.username_pw_set(MQTT_USER, MQTT_PASS)
    cli.on_connect = on_connect
    cli.on_message = on_message
    cli.reconnect_delay_set(1, 30)
    cli.connect_async(MQTT_HOST, MQTT_PORT, 60)
    cli.loop_start()
    return cli


@asynccontextmanager
async def lifespan(app):
    global loop, cliente_mqtt
    loop = asyncio.get_running_loop()
    cliente_mqtt = crear_mqtt()
    tarea = asyncio.create_task(latido())
    yield
    tarea.cancel()
    cliente_mqtt.loop_stop()
    cliente_mqtt.disconnect()


app = FastAPI(title="Invernadero IoT", lifespan=lifespan)


# ============================= RUTAS ==============================
@app.get("/")
def raiz():
    return FileResponse(BASE / "index.html")


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    clientes.add(ws)
    try:
        await ws.send_text(json.dumps(snapshot()))
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        clientes.discard(ws)


fallos_pin = {}


@app.post("/api/comando")
async def comando(request: Request):
    ip = request.client.host if request.client else "?"
    ahora = time.time()
    intentos = [t for t in fallos_pin.get(ip, []) if ahora - t < 60]
    if len(intentos) >= 5:
        raise HTTPException(429, "Demasiados intentos de PIN; espera un minuto")
    pin = request.headers.get("x-pin", "")
    if not hmac.compare_digest(pin.encode(), PANEL_PIN.encode()):
        intentos.append(ahora)
        fallos_pin[ip] = intentos
        raise HTTPException(401, "PIN incorrecto")

    try:
        cuerpo = await request.json()
    except Exception:
        raise HTTPException(400, "JSON invalido")
    if not isinstance(cuerpo, dict) or not cuerpo:
        raise HTTPException(400, "Comando vacio")
    for clave in cuerpo:
        if clave not in COMANDOS_PERMITIDOS:
            raise HTTPException(400, "Comando no permitido: {}".format(clave))

    if cliente_mqtt is None or not cliente_mqtt.is_connected():
        raise HTTPException(503, "Sin conexion con el broker MQTT")
    cmd = dict(cuerpo)
    cmd["id"] = uuid.uuid4().hex[:8]
    cliente_mqtt.publish(TOPIC_CMD, json.dumps(cmd), qos=1)
    evento("comando", json.dumps(cuerpo))
    return {"id": cmd["id"]}


@app.get("/api/historial")
def historial(horas: float = 6):
    horas = max(0.1, min(horas, 24 * 30))
    desde = time.time() - horas * 3600
    paso = max(float(GUARDAR_CADA_S), horas * 3600 / 300)   # ~300 puntos por grafica
    filas = sql("""
        SELECT AVG(ts) AS t, AVG(temperatura) AS temperatura, AVG(humedad_aire) AS humedad_aire,
               AVG(humedad_suelo) AS humedad_suelo, AVG(nivel_tanque) AS nivel_tanque,
               MAX(bomba) AS bomba, MAX(ventiladores) AS ventiladores, MAX(foco) AS foco
        FROM lecturas WHERE ts >= ?
        GROUP BY CAST(ts / ? AS INTEGER) ORDER BY t""", (desde, paso))
    salida = {k: [] for k in ("t", "temperatura", "humedad_aire", "humedad_suelo",
                              "nivel_tanque", "bomba", "ventiladores", "foco")}
    for f in filas:
        for k in salida:
            salida[k].append(r(f[k], 1) if k != "t" else round(f[k]))
    return salida


@app.get("/api/eventos")
def eventos(limite: int = 30):
    limite = max(1, min(limite, 500))
    filas = sql("SELECT ts, tipo, detalle FROM eventos ORDER BY ts DESC LIMIT ?", (limite,))
    return [{"ts": f["ts"], "tipo": f["tipo"], "detalle": f["detalle"]} for f in filas]


def segundos_encendido(prefijo, desde, hasta):
    """Suma el tiempo entre eventos <prefijo>_on y <prefijo>_off dentro de la ventana."""
    on, off = prefijo + "_on", prefijo + "_off"
    total, inicio = 0.0, None
    previo = sql("SELECT tipo FROM eventos WHERE ts < ? AND tipo IN (?,?) ORDER BY ts DESC LIMIT 1",
                 (desde, on, off))
    if previo and previo[0]["tipo"] == on:
        inicio = desde
    for f in sql("SELECT ts, tipo FROM eventos WHERE ts >= ? AND tipo IN (?,?) ORDER BY ts",
                 (desde, on, off)):
        if f["tipo"] == on:
            if inicio is None:
                inicio = f["ts"]
        elif inicio is not None:
            total += f["ts"] - inicio
            inicio = None
    if inicio is not None:
        total += hasta - inicio
    return total


@app.get("/api/resumen")
def resumen(horas: float = 24):
    horas = max(0.1, min(horas, 24 * 30))
    ahora = time.time()
    desde = ahora - horas * 3600
    ti, ai, si = (RANGOS_IDEALES["temperatura"], RANGOS_IDEALES["humedad_aire"],
                  RANGOS_IDEALES["humedad_suelo"])

    L = sql("""SELECT COUNT(*) AS n, COUNT(temperatura) AS nt, MIN(temperatura) AS tmin,
                      MAX(temperatura) AS tmax, AVG(temperatura) AS tavg,
                      COUNT(humedad_aire) AS nh, AVG(humedad_aire) AS havg,
                      SUM(temperatura BETWEEN ? AND ?) AS t_ok,
                      SUM(humedad_aire BETWEEN ? AND ?) AS h_ok
               FROM lecturas WHERE ts >= ?""", (ti[0], ti[1], ai[0], ai[1], desde))[0]
    C = sql("""SELECT COUNT(*) AS total, COUNT(humedad_suelo) AS n, MIN(humedad_suelo) AS mn,
                      MAX(humedad_suelo) AS mx, AVG(humedad_suelo) AS av,
                      SUM(humedad_suelo BETWEEN ? AND ?) AS ok,
                      SUM(humedad_suelo < ref_suelo) AS bajo,
                      SUM(motivo LIKE 'BLOQUEADA%') AS bloq
               FROM ciclos WHERE ts >= ?""", (si[0], si[1], desde))[0]
    riegos = sql("SELECT COUNT(*) AS c FROM eventos WHERE ts >= ? AND tipo = 'bomba_on'",
                 (desde,))[0]["c"]

    def pct(parte, total):
        return round(100.0 * (parte or 0) / total, 1) if total else None

    res = {
        "horas": horas,
        "muestras": L["n"],
        "temperatura": {"min": r(L["tmin"]), "prom": r(L["tavg"]), "max": r(L["tmax"]),
                        "pct_ideal": pct(L["t_ok"], L["nt"]), "ideal": list(ti)},
        "humedad_aire": {"prom": r(L["havg"]), "pct_ideal": pct(L["h_ok"], L["nh"]),
                         "ideal": list(ai)},
        "humedad_suelo": {"ciclos": C["n"], "min": C["mn"], "prom": r(C["av"]), "max": C["mx"],
                          "pct_ideal": pct(C["ok"], C["n"]), "pct_bajo_ref": pct(C["bajo"], C["n"]),
                          "ideal": list(si)},
        "riego": {"riegos": riegos,
                  "segundos_bomba": round(segundos_encendido("bomba", desde, ahora)),
                  "ciclos_bloqueados": C["bloq"] or 0},
        "actuadores": {
            "horas_ventiladores": round(segundos_encendido("ventiladores", desde, ahora) / 3600, 2),
            "horas_foco": round(segundos_encendido("foco", desde, ahora) / 3600, 2)},
    }
    res["observaciones"] = observaciones(res)
    return res


def observaciones(res):
    t, h, s, g = res["temperatura"], res["humedad_aire"], res["humedad_suelo"], res["riego"]
    if res["muestras"] < 30:
        return ["Aun no hay datos suficientes: deja el sistema funcionando varias horas."]
    obs = []
    if t["pct_ideal"] is not None:
        if t["pct_ideal"] >= 85:
            obs.append("Temperatura dentro del rango ideal ({}-{} °C) el {}% del tiempo."
                       .format(t["ideal"][0], t["ideal"][1], t["pct_ideal"]))
        else:
            obs.append("La temperatura solo estuvo en el rango ideal ({}-{} °C) el {}% del tiempo."
                       .format(t["ideal"][0], t["ideal"][1], t["pct_ideal"]))
            if t["max"] is not None and t["max"] > t["ideal"][1]:
                obs.append("Llego a {} °C: considera bajar la referencia de ventilacion o mejorar la extraccion."
                           .format(t["max"]))
            if t["min"] is not None and t["min"] < t["ideal"][0]:
                obs.append("Bajo hasta {} °C: considera subir la referencia del foco.".format(t["min"]))
    if h["pct_ideal"] is not None and h["pct_ideal"] < 70:
        obs.append("La humedad del aire (prom. {}%) estuvo fuera del rango {}-{}% gran parte del tiempo."
                   .format(h["prom"], h["ideal"][0], h["ideal"][1]))
    if s["ciclos"] >= 3:
        if s["pct_bajo_ref"] is not None and s["pct_bajo_ref"] > 50:
            obs.append("En {}% de las lecturas el suelo estaba bajo la referencia: el riego puede ser "
                       "insuficiente (aumenta la duracion del riego o revisa el caudal).".format(s["pct_bajo_ref"]))
        if s["max"] is not None and s["max"] > s["ideal"][1]:
            obs.append("El suelo llego a {}%: riesgo de exceso de agua, considera riegos mas cortos."
                       .format(s["max"]))
        if s["pct_ideal"] is not None and s["pct_ideal"] >= 70:
            obs.append("Humedad del suelo en rango ideal ({}-{}%) en el {}% de las lecturas."
                       .format(s["ideal"][0], s["ideal"][1], s["pct_ideal"]))
    else:
        obs.append("Pocas lecturas de suelo todavia (se miden cada 10 min).")
    if g["ciclos_bloqueados"]:
        obs.append("{} ciclos con riego bloqueado (nivel bajo o sensor sin lectura): revisa el tanque y el HC-SR04."
                   .format(g["ciclos_bloqueados"]))
    return obs


def columnas(tabla):
    with db_lock:
        return [c[0] for c in db.execute("SELECT * FROM {} LIMIT 0".format(tabla)).description]


@app.get("/api/exportar/{tabla}")
def exportar(tabla: str, horas: float = 24 * 30):
    if tabla not in ("lecturas", "ciclos", "eventos"):
        raise HTTPException(404, "Tabla desconocida")
    desde = time.time() - max(0.1, horas) * 3600
    cols = [c for c in columnas(tabla) if c != "id"]
    filas = sql("SELECT {} FROM {} WHERE ts >= ? ORDER BY ts".format(", ".join(cols), tabla), (desde,))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["fecha_hora"] + cols)
    for f in filas:
        fecha = datetime.fromtimestamp(f["ts"]).strftime("%Y-%m-%d %H:%M:%S")
        w.writerow([fecha] + [f[c] for c in cols])
    return Response(content=("\ufeff" + buf.getvalue()).encode("utf-8"),
                    media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="{}.csv"'.format(tabla)})


if __name__ == "__main__":
    if PANEL_PIN == "1234":
        print("AVISO: usa un PIN propio -> set PANEL_PIN=tu_pin (Windows) / export PANEL_PIN=tu_pin")
    print("Panel: http://IP_DE_ESTA_PC:{}  (abrelo desde el celular en la misma red)".format(HTTP_PORT))
    uvicorn.run(app, host="0.0.0.0", port=HTTP_PORT)
