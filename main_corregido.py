# INVERNADERO INTELIGENTE - Pico 2 W / MicroPython
# Basado en main (1).py. SH1106, DHT22, FC-28, HC-SR04, joystick, MQTT.
# Requiere sh1106.py y umqtt/simple.py. Cargas en COM/NO, reles activos LOW.
SIMULAR = False
from machine import Pin, ADC, I2C, time_pulse_us
import time, math, network, ujson
from umqtt.simple import MQTTClient
if not SIMULAR:
    import dht, sh1106

# ======================== CONFIGURACION ========================
TEMP_VENT_REF = 25
TEMP_FOCO_REF = 16
HUM_SUELO_REF = 40
ARCHIVO_CONFIG = 'config.json'
# PRUEBA: 30 segundos. Para uso normal cambiar 0.5 por 10 o 20.
INTERVALO_SUELO_MIN = 0.5
TIEMPO_ESTABILIZACION_SUELO_MS = 1000
MUESTRAS_SUELO = 10
SEPARACION_MUESTRAS_MS = 20
# Extremos PROVISIONALES: reproducen la conversion original; calibrar en tierra.
ADC_SUELO_SECO = 65535
ADC_SUELO_HUMEDO = 0
ADC_VREF = 3.3
DURACION_RIEGO_MS = 60*6*1000
PAUSA_ENTRE_RIEGOS_MIN = 25
MAX_RIEGOS_SEGUIDOS = 3
BLOQUEO_POR_LIMITE_MIN = 120
RIEGO_MANUAL_MAX_S = 30
TIMEOUT_MANUAL_MIN = 30
DISTANCIA_VACIO_CM = 30.0
DISTANCIA_LLENO_CM = 5.0
NIVEL_MIN_SEGURO = 20
RELE_ON = 0
RELE_OFF = 1
SUELO_EN_ACTIVO = 1
SUELO_EN_INACTIVO = 0
# Credenciales: rellenar con las de tu instalacion.
WIFI_SSID = "mone"
WIFI_PASSWORD = "1234monse"
MQTT_SERVER = "192.168.137.1"  # IP de la PC con Mosquitto y el servidor (SIN espacios)
MQTT_USER = b"pico"
MQTT_PASSWORD = b"INVERNADERO"
MQTT_TOPIC = b'invernadero/datos'
MQTT_TOPIC_CMD = b'invernadero/comandos'
MQTT_TOPIC_ESTADO = b'invernadero/estado'
MQTT_HABILITADO = True  # False para diagnosticar el hardware sin red
INTERVALO_MQTT_MS = 2000
REINTENTO_RED_MS = 10000
INTERVALO_CONSOLA_MS = 2000
LIMITES_REF = {'ref_vent': (0, 50), 'ref_foco': (0, 50), 'ref_suelo': (0, 100)}
if SIMULAR:
    INTERVALO_SUELO_MIN = 1
    PAUSA_ENTRE_RIEGOS_MIN = 3
    BLOQUEO_POR_LIMITE_MIN = 6
INTERVALO_SUELO_MS = int(INTERVALO_SUELO_MIN * 60000)

# ============================ PINES ============================
# Mismos GPIO que el archivo enviado: GP22 ventilador salida, GP20 foco.
# Si el cableado real es GP20 ventilador salida y GP22 foco, intercambiar aqui.
bomba = Pin(18, Pin.OUT, value=RELE_OFF)
ventilador_entrada = Pin(19, Pin.OUT, value=RELE_OFF)
ventilador_salida = Pin(20, Pin.OUT, value=RELE_OFF)
foco = Pin(22, Pin.OUT, value=RELE_OFF)
suelo_en = Pin(21, Pin.OUT, value=SUELO_EN_INACTIVO)
trig = Pin(6, Pin.OUT, value=0)
echo = Pin(7, Pin.IN)
led = Pin('LED', Pin.OUT)
led.off()
oled = None
if not SIMULAR:
    dht22 = dht.DHT22(Pin(15))
    adc_suelo = ADC(Pin(26))
    joy_x = ADC(Pin(27))
    joy_y = ADC(Pin(28))
    joy_sw = Pin(14, Pin.IN, Pin.PULL_UP)
    try:
        i2c = I2C(0, scl=Pin(17), sda=Pin(16), freq=400000)
        # Compatible con el controlador empleado en el archivo original.
        oled = sh1106.SH1106_I2C(128, 64, i2c, None, 0x3C)
        oled.sleep(False)
    except Exception as exc:
        oled = None
        print('Error OLED:', exc)

# =========================== VARIABLES =========================
temp_vent_ref = TEMP_VENT_REF
temp_foco_ref = TEMP_FOCO_REF
hum_suelo_ref = HUM_SUELO_REF
temperatura = humedad_aire = humedad_suelo = nivel_tanque = None
suelo_adc_raw = suelo_voltaje = None
sensor_suelo_ok = False
sensor_nivel_ok = nivel_habilitado = False
bomba_on = ventiladores_on = foco_on = False
modo_vent = modo_foco = modo_bomba = 'auto'
manual_vent_desde = manual_foco_desde = None
vent_auto = foco_auto = False
riego_pendiente = riego_manual = False
duracion_riego_ms = DURACION_RIEGO_MS
inicio_riego = fin_ultimo_riego = None
pausa_actual_ms = riegos_seguidos = ciclo_n = 0
motivo_bomba = 'ESPERA: primera lectura'
ack_id = None
ack_msg = ''
ultima_medicion_suelo = ultimo_dht = ultimo_debug = ultimo_mqtt = None
ultimo_intento_red = cliente_mqtt = None
wifi = network.WLAN(network.STA_IF)
wifi.active(MQTT_HABILITADO)
pagina = menu_indice = valor_edicion = 0
ultimo_render = None
JOYSTICK_MARGEN = 12000
JOYSTICK_CENTRO = 32768
joy_en_centro = True
sw_anterior = sw_estable = 1
sw_cambio = time.ticks_ms()

# ======================= SIMULACION =======================
sim_suelo = 35.0
sim_nivel = 90.0
sim_temp_fija = None
sim_efecto = 1.2
sim_t0 = sim_ultimo = time.ticks_ms()

def sim_dht():
    seg = time.ticks_diff(time.ticks_ms(), sim_t0) / 1000
    onda = math.sin(seg * 0.021)
    t = sim_temp_fija if sim_temp_fija is not None else 22 + 9 * onda
    return round(t, 1), round(65 - 15 * onda, 1)

def sim_actualizar():
    global sim_suelo, sim_nivel, sim_ultimo
    ahora = time.ticks_ms()
    dt = time.ticks_diff(ahora, sim_ultimo) / 1000
    sim_ultimo = ahora
    sim_suelo -= 0.03 * dt
    if bomba_on:
        sim_suelo += sim_efecto * dt
        sim_nivel -= 0.15 * dt
    sim_suelo = max(0.0, min(100.0, sim_suelo))
    sim_nivel = max(0.0, min(100.0, sim_nivel))

def sim_comando(clave, valor):
    global sim_suelo, sim_nivel, sim_temp_fija, sim_efecto
    if clave == 'sim_temp':
        sim_temp_fija = None if valor is None else float(valor)
    elif clave == 'sim_suelo':
        sim_suelo = max(0.0, min(100.0, float(valor)))
    elif clave == 'sim_nivel':
        sim_nivel = max(0.0, min(100.0, float(valor)))
    else:
        sim_efecto = max(0.0, min(5.0, float(valor)))
    return '{}={}'.format(clave, valor)

# ================== CONFIGURACION PERSISTENTE ==================
def guardar_config():
    try:
        with open(ARCHIVO_CONFIG, 'w') as f:
            ujson.dump({'ref_vent': temp_vent_ref, 'ref_foco': temp_foco_ref,
                        'ref_suelo': hum_suelo_ref, 'modo_bomba': modo_bomba}, f)
    except Exception as exc:
        print('No se pudo guardar config:', exc)

def cargar_config():
    global temp_vent_ref, temp_foco_ref, hum_suelo_ref, modo_bomba
    try:
        with open(ARCHIVO_CONFIG) as f:
            cfg = ujson.load(f)
        for clave in LIMITES_REF:
            lo, hi = LIMITES_REF[clave]
            if not lo <= int(cfg[clave]) <= hi:
                raise ValueError(clave)
        temp_vent_ref = int(cfg['ref_vent'])
        temp_foco_ref = int(cfg['ref_foco'])
        hum_suelo_ref = int(cfg['ref_suelo'])
        if cfg.get('modo_bomba') in ('auto', 'off'):
            modo_bomba = cfg['modo_bomba']
        print('Config cargada:', temp_vent_ref, temp_foco_ref, hum_suelo_ref, modo_bomba)
    except Exception as exc:
        print('Usando referencias por defecto:', exc)

cargar_config()

def joystick_evento():
    global joy_en_centro, sw_anterior, sw_cambio, sw_estable
    if SIMULAR:
        return None
    ahora = time.ticks_ms()
    lectura_sw = joy_sw.value()
    if lectura_sw != sw_anterior:
        sw_anterior = lectura_sw
        sw_cambio = ahora
    if lectura_sw != sw_estable and time.ticks_diff(ahora, sw_cambio) >= 40:
        sw_estable = lectura_sw
        if sw_estable == 0:
            return 'OK'
    x, y = joy_x.read_u16(), joy_y.read_u16()
    if x < JOYSTICK_CENTRO - JOYSTICK_MARGEN:
        gesto = 'LEFT'
    elif x > JOYSTICK_CENTRO + JOYSTICK_MARGEN:
        gesto = 'RIGHT'
    elif y < JOYSTICK_CENTRO - JOYSTICK_MARGEN:
        gesto = 'UP'
    elif y > JOYSTICK_CENTRO + JOYSTICK_MARGEN:
        gesto = 'DOWN'
    else:
        joy_en_centro = True
        return None
    if joy_en_centro:
        joy_en_centro = False
        return gesto
    return None

# ========================= SENSORES =========================
def medir_suelo():
    global suelo_adc_raw, suelo_voltaje, sensor_suelo_ok
    suelo_adc_raw = suelo_voltaje = None
    sensor_suelo_ok = False
    if SIMULAR:
        sensor_suelo_ok = True
        return int(sim_suelo)
    try:
        suelo_en.value(SUELO_EN_ACTIVO)
        time.sleep_ms(TIEMPO_ESTABILIZACION_SUELO_MS)
        # Descartar la primera conversion tras cambiar de canal ADC.
        adc_suelo.read_u16()
        lecturas = []
        for _ in range(MUESTRAS_SUELO):
            lecturas.append(adc_suelo.read_u16())
            time.sleep_ms(SEPARACION_MUESTRAS_MS)
        lecturas.sort()
        utiles = lecturas[1:-1]
        promedio = sum(utiles) / len(utiles)
        suelo_adc_raw = int(round(promedio))
        suelo_voltaje = round(promedio * ADC_VREF / 65535, 3)
        if ADC_SUELO_SECO == ADC_SUELO_HUMEDO:
            raise ValueError('Calibracion suelo: extremos iguales')
        porcentaje = (promedio - ADC_SUELO_SECO) * 100.0 / (ADC_SUELO_HUMEDO - ADC_SUELO_SECO)
        porcentaje = int(max(0, min(100, porcentaje)))
        # Una saturacion exacta no permite distinguir suelo extremo de un fallo.
        if promedio <= 0 or promedio >= 65535:
            print('AVISO: ADC suelo saturado; revisar alimentacion y AO')
            return None
        sensor_suelo_ok = True
        print('NUEVA MEDICION SUELO | ADC:', suelo_adc_raw,
              '| V:', suelo_voltaje, '| Humedad:', porcentaje, '%')
        return porcentaje
    except Exception as exc:
        print('Error leyendo suelo:', exc)
        return None
    finally:
        suelo_en.value(SUELO_EN_INACTIVO)

def medir_distancia_cm():
    trig.off()
    time.sleep_us(2)
    trig.on()
    time.sleep_us(10)
    trig.off()
    try:
        duracion = time_pulse_us(echo, 1, 30000)
    except OSError:
        return None
    if duracion <= 0:
        return None
    distancia = duracion * 0.0343 / 2
    return distancia if 2.0 <= distancia <= 400.0 else None

def leer_nivel():
    if SIMULAR:
        return int(sim_nivel)
    distancia = medir_distancia_cm()
    if distancia is None or DISTANCIA_VACIO_CM <= DISTANCIA_LLENO_CM:
        return None
    if distancia < DISTANCIA_LLENO_CM - 2 or distancia > DISTANCIA_VACIO_CM + 2:
        return None
    porcentaje = 100.0 * (DISTANCIA_VACIO_CM - distancia) / (DISTANCIA_VACIO_CM - DISTANCIA_LLENO_CM)
    return int(max(0, min(100, porcentaje)))

# ===================== CONTROL DE RIEGO ====================
def apagar_bomba():
    global bomba_on
    bomba_on = False
    bomba.value(RELE_OFF)

def en_pausa(ahora):
    global fin_ultimo_riego, riegos_seguidos
    if fin_ultimo_riego is None:
        return False
    if time.ticks_diff(ahora, fin_ultimo_riego) >= pausa_actual_ms:
        fin_ultimo_riego = None
        if riegos_seguidos >= MAX_RIEGOS_SEGUIDOS:
            riegos_seguidos = 0
        return False
    return True

def pausa_restante_ms(ahora):
    if fin_ultimo_riego is None:
        return 0
    return max(0, pausa_actual_ms - time.ticks_diff(ahora, fin_ultimo_riego))

def terminar_riego(ahora):
    global riego_pendiente, riego_manual, inicio_riego, fin_ultimo_riego
    global pausa_actual_ms, riegos_seguidos
    apagar_bomba()
    riego_pendiente = riego_manual = False
    inicio_riego = None
    riegos_seguidos += 1
    fin_ultimo_riego = ahora
    pausa_actual_ms = (BLOQUEO_POR_LIMITE_MIN if riegos_seguidos >= MAX_RIEGOS_SEGUIDOS else PAUSA_ENTRE_RIEGOS_MIN) * 60000

def ciclo_riego():
    global humedad_suelo, nivel_tanque, sensor_nivel_ok, nivel_habilitado
    global riego_pendiente, riego_manual, inicio_riego, duracion_riego_ms
    global riegos_seguidos, motivo_bomba, ciclo_n, ultima_medicion_suelo
    apagar_bomba()
    riego_pendiente = riego_manual = False
    inicio_riego = None
    humedad_suelo = medir_suelo()
    # Registrar cada intento, exitoso o fallido; independiente de la pausa de riego.
    ultima_medicion_suelo = time.ticks_ms()
    nivel_tanque = leer_nivel()
    sensor_nivel_ok = nivel_tanque is not None
    nivel_habilitado = sensor_nivel_ok and nivel_tanque >= NIVEL_MIN_SEGURO
    ciclo_n += 1
    if humedad_suelo is None:
        motivo_bomba = 'BLOQUEADA: humedad del suelo sin lectura'
    elif humedad_suelo >= hum_suelo_ref:
        # Conservar el bloqueo por limite hasta el fin de su pausa.
        if not (en_pausa(time.ticks_ms()) and riegos_seguidos >= MAX_RIEGOS_SEGUIDOS):
            riegos_seguidos = 0
        motivo_bomba = 'APAGADA: suelo con humedad suficiente'
    elif modo_bomba == 'off':
        motivo_bomba = 'DESACTIVADA: riego automatico en OFF'
    elif en_pausa(time.ticks_ms()):
        motivo_bomba = 'PAUSA: reposo tras riego'
    elif not sensor_nivel_ok:
        motivo_bomba = 'BLOQUEADA: sensor ultrasonico sin lectura valida'
    elif not nivel_habilitado:
        motivo_bomba = 'BLOQUEADA: nivel del tanque bajo'
    else:
        duracion_riego_ms = DURACION_RIEGO_MS
        riego_pendiente = True
        motivo_bomba = 'REGANDO: suelo seco, tanque seguro'

def pedir_riego_manual(segundos):
    global riego_pendiente, riego_manual, inicio_riego, duracion_riego_ms
    global nivel_tanque, sensor_nivel_ok, nivel_habilitado
    if segundos < 1 or segundos > RIEGO_MANUAL_MAX_S:
        return 'RECHAZADO: duracion 1-{} s'.format(RIEGO_MANUAL_MAX_S)
    if bomba_on or riego_pendiente:
        return 'RECHAZADO: ya hay un riego en curso'
    ahora = time.ticks_ms()
    if en_pausa(ahora):
        return 'RECHAZADO: pausa de riego, faltan {} min'.format((pausa_restante_ms(ahora) + 59999) // 60000)
    nivel_tanque = leer_nivel()
    sensor_nivel_ok = nivel_tanque is not None
    nivel_habilitado = sensor_nivel_ok and nivel_tanque >= NIVEL_MIN_SEGURO
    if not sensor_nivel_ok:
        return 'RECHAZADO: ultrasonico sin lectura valida'
    if not nivel_habilitado:
        return 'RECHAZADO: nivel del tanque bajo ({} %)'.format(nivel_tanque)
    duracion_riego_ms = segundos * 1000
    riego_pendiente = riego_manual = True
    inicio_riego = None
    return 'RIEGO MANUAL {} s autorizado'.format(segundos)

def diagnostico_bomba(ahora):
    if bomba_on:
        return 'REGANDO (manual)' if riego_manual else 'REGANDO: suelo seco, tanque seguro'
    if fin_ultimo_riego is not None:
        minutos = (pausa_restante_ms(ahora) + 59999) // 60000
        if riegos_seguidos >= MAX_RIEGOS_SEGUIDOS:
            return 'BLOQUEADA: {} riegos sin llegar a ref.; reintento en {} min'.format(riegos_seguidos, minutos)
        return 'PAUSA: reposo tras riego, {} min restantes'.format(minutos)
    return motivo_bomba

# ===================== COMANDOS REMOTOS ======================
def procesar_comando(topic, msg):
    # JSON original: ref_vent/ref_foco/ref_suelo, modo_vent/modo_foco/modo_bomba,
    # regar, parar_riego e id opcional. Se conservan los temas y confirmaciones.
    global temp_vent_ref, temp_foco_ref, hum_suelo_ref
    global modo_vent, modo_foco, modo_bomba, manual_vent_desde, manual_foco_desde
    global ack_id, ack_msg, ultimo_mqtt, ultimo_render
    try:
        cmd = ujson.loads(msg)
    except Exception:
        return
    if not isinstance(cmd, dict):
        return
    ack_id = cmd.get('id')
    ahora = time.ticks_ms()
    resultados = []
    guardar = False
    for clave, valor in cmd.items():
        if clave == 'id':
            continue
        try:
            if clave in LIMITES_REF:
                v = int(valor)
                lo, hi = LIMITES_REF[clave]
                if not lo <= v <= hi:
                    resultados.append('RECHAZADO {}: rango {}-{}'.format(clave, lo, hi))
                    continue
                if clave == 'ref_vent':
                    temp_vent_ref = v
                elif clave == 'ref_foco':
                    temp_foco_ref = v
                else:
                    hum_suelo_ref = v
                guardar = True
                resultados.append('{}={}'.format(clave, v))
            elif clave == 'modo_vent' and valor in ('auto', 'on', 'off'):
                modo_vent = valor
                manual_vent_desde = None if valor == 'auto' else ahora
                resultados.append('modo_vent=' + valor)
            elif clave == 'modo_foco' and valor in ('auto', 'on', 'off'):
                modo_foco = valor
                manual_foco_desde = None if valor == 'auto' else ahora
                resultados.append('modo_foco=' + valor)
            elif clave == 'modo_bomba' and valor in ('auto', 'off'):
                modo_bomba = valor
                if valor == 'off' and not riego_manual and (bomba_on or riego_pendiente):
                    terminar_riego(ahora)
                guardar = True
                resultados.append('modo_bomba=' + valor)
            elif clave == 'regar':
                resultados.append(pedir_riego_manual(int(valor)))
            elif clave == 'parar_riego' and valor is True:
                if bomba_on or riego_pendiente:
                    terminar_riego(ahora)
                    resultados.append('riego detenido')
                else:
                    resultados.append('no hay riego en curso')
            elif SIMULAR and clave in ('sim_suelo', 'sim_nivel', 'sim_temp', 'sim_efecto'):
                resultados.append(sim_comando(clave, valor))
            else:
                resultados.append('IGNORADO ' + str(clave))
        except Exception as exc:
            resultados.append('ERROR en ' + str(clave))
    if guardar:
        guardar_config()
    ack_msg = '; '.join(resultados)[:120]
    print('CMD:', ack_msg)
    ultimo_mqtt = ultimo_render = None

def cerrar_mqtt():
    global cliente_mqtt
    c = cliente_mqtt
    cliente_mqtt = None
    if c is not None:
        try:
            # Cerrar socket sin otro envio que pueda bloquear.
            c.sock.close()
        except Exception:
            pass

def revisar_comandos():
    if not MQTT_HABILITADO or cliente_mqtt is None:
        return
    try:
        cliente_mqtt.check_msg()
    except Exception as exc:
        print('MQTT recepcion fallida:', exc)
        cerrar_mqtt()

def manual_restante_min(desde, ahora):
    if desde is None:
        return 0
    restante = TIMEOUT_MANUAL_MIN * 60000 - time.ticks_diff(ahora, desde)
    return max(0, (restante + 59999) // 60000)

# ============================ PANTALLA ==========================
def mostrar(lineas):
    global ultimo_render, oled
    if SIMULAR or oled is None:
        return
    lineas = tuple(str(linea)[:16] for linea in lineas)
    if lineas == ultimo_render:
        return
    try:
        oled.fill(0)
        for i, linea in enumerate(lineas[:6]):
            oled.text(linea, 0, i * 10)
        oled.show()
        ultimo_render = lineas
    except Exception as exc:
        print('Error OLED:', exc)
        oled = None

def formatear_estado(activo):
    return 'ON' if activo else 'OFF'

def actualizar_pantalla():
    if pagina == 0:
        if not sensor_suelo_ok:
            titulo = 'ERROR SUELO'
        elif not sensor_nivel_ok:
            titulo = 'ERROR NIVEL'
        elif not nivel_habilitado:
            titulo = 'NIVEL BAJO'
        elif modo_vent != 'auto' or modo_foco != 'auto':
            titulo = 'MANUAL REMOTO'
        else:
            titulo = 'INVERNADERO'
        t = '--' if temperatura is None else '{:.1f}'.format(temperatura)
        h = '--' if humedad_suelo is None else str(humedad_suelo)
        n = 'ERR' if nivel_tanque is None else str(nivel_tanque) + '%'
        mostrar([titulo, 'T:{}C H:{}%'.format(t, h),
                 'REF V:{} F:{}'.format(temp_vent_ref, temp_foco_ref),
                 'TANQUE:' + n,
                 'B{} VI{} VE{} F{}'.format(int(bomba_on), int(ventiladores_on), int(ventiladores_on), int(foco_on)),
                 'OK:MENU >:TANQ'])
    elif pagina == 1:
        estado = 'SEGURO' if nivel_habilitado and sensor_nivel_ok else 'NO SEGURO'
        ha = '--' if humedad_aire is None else '{:.1f}'.format(humedad_aire)
        n = 'ERROR' if nivel_tanque is None else '{}%'.format(nivel_tanque)
        h = '--' if humedad_suelo is None else '{}%'.format(humedad_suelo)
        mostrar(['TANQUE Y SUELO', 'NIVEL:' + n, 'AGUA:' + estado, 'SUELO:' + h,
                 'H AIRE:' + ha + '%', '<:VOLVER OK:MENU'])
    elif pagina == 2:
        opciones = ('TEMP VENT', 'HUM SUELO', 'TEMP FOCO')
        mostrar(['MENU REFERENCIAS'] + [('> ' if menu_indice == i else '  ') + opciones[i] for i in range(3)] + ['OK:EDITAR', '<:SALIR'])
    else:
        nombres = ('TEMP VENT', 'HUM SUELO', 'TEMP FOCO')
        unidades = ('C', '%', 'C')
        mostrar(['AJUSTAR', nombres[menu_indice], '', '< {} {} >'.format(valor_edicion, unidades[menu_indice]), 'OK:GUARDAR', 'IZQ/DER CAMBIAR'])

def manejar_boton(tecla):
    global pagina, menu_indice, valor_edicion
    global temp_vent_ref, hum_suelo_ref, temp_foco_ref, ultimo_render
    if tecla is None:
        return
    if pagina in (0, 1):
        if tecla == 'OK':
            pagina = 2
        elif tecla in ('LEFT', 'RIGHT', 'UP', 'DOWN'):
            pagina = 1 - pagina
    elif pagina == 2:
        if tecla == 'UP':
            menu_indice = max(0, menu_indice - 1)
        elif tecla == 'DOWN':
            menu_indice = min(2, menu_indice + 1)
        elif tecla == 'LEFT':
            pagina = 0
        elif tecla == 'OK':
            valor_edicion = (temp_vent_ref, hum_suelo_ref, temp_foco_ref)[menu_indice]
            pagina = 3
    else:
        if tecla in ('LEFT', 'DOWN'):
            valor_edicion -= 1
        elif tecla in ('RIGHT', 'UP'):
            valor_edicion += 1
        elif tecla == 'OK':
            if menu_indice == 0:
                temp_vent_ref = valor_edicion
            elif menu_indice == 1:
                hum_suelo_ref = valor_edicion
            else:
                temp_foco_ref = valor_edicion
            guardar_config()
            pagina = 2
        valor_edicion = max(0, min(100 if menu_indice == 1 else 50, valor_edicion))
    ultimo_render = None

# ====================== CONSOLA =====================
def valor_texto(valor, formato='{}', unidad=''):
    return 'SIN LECTURA' if valor is None else formato.format(valor) + unidad

def tiempos_suelo(ahora):
    if ultima_medicion_suelo is None:
        return None, 0
    edad = max(0, time.ticks_diff(ahora, ultima_medicion_suelo))
    return edad // 1000, max(0, INTERVALO_SUELO_MS - edad + 999) // 1000

def imprimir_diagnostico(ahora):
    edad, restante = tiempos_suelo(ahora)
    print('\n' + '=' * 52)
    print('       INVERNADERO - DIAGNOSTICO PICO 2 W')
    print('=' * 52)
    print('[AMBIENTE / DHT22]')
    print(' Temperatura        :', valor_texto(temperatura, '{:.1f}', ' C'))
    print(' Humedad aire       :', valor_texto(humedad_aire, '{:.1f}', ' %'))
    print(' Ref. ventiladores  : {} C'.format(temp_vent_ref))
    print(' Ref. foco          : {} C'.format(temp_foco_ref))
    print('[SUELO / GP26]')
    print(' ADC promedio       :', valor_texto(suelo_adc_raw))
    print(' Voltaje aproximado :', valor_texto(suelo_voltaje, '{:.3f}', ' V'))
    print(' Humedad suelo      :', valor_texto(humedad_suelo, '{}', ' %'))
    print(' Sensor suelo       :', 'OK' if sensor_suelo_ok else 'ERROR')
    print(' Referencia         : {} %'.format(hum_suelo_ref))
    print(' Ciclo medicion     :', ciclo_n)
    print(' Ultima medicion    :', valor_texto(edad, '{}', ' s (intento)'))
    print(' Proxima medicion   : {} s'.format(restante))
    print(' Alimentacion suelo :', 'ON' if suelo_en.value() == SUELO_EN_ACTIVO else 'OFF')
    print('[TANQUE / HC-SR04 - 1 medicion por ciclo]')
    print(' Nivel (ult. medic.):', valor_texto(nivel_tanque, '{}', ' %'))
    print(' Sensor ultrasonico :', 'OK' if sensor_nivel_ok else 'ERROR')
    print(' Uso de bomba       :', 'SEGURO' if nivel_habilitado else 'NO SEGURO')
    print(' Nivel minimo seguro: {} %'.format(NIVEL_MIN_SEGURO))
    print('[ACTUADORES / RELES ACTIVOS EN LOW]')
    print(' Bomba GP18         :', formatear_estado(bomba_on))
    print(' Vent. entrada GP19 :', formatear_estado(ventiladores_on))
    print(' Vent. salida  GP22 :', formatear_estado(ventiladores_on))
    print(' Foco GP20          :', formatear_estado(foco_on))
    print(' Modos vent/foco/bomba:', modo_vent, modo_foco, modo_bomba)
    if bomba_on and inicio_riego is not None:
        print(' Tiempo riego rest. : {:.1f} s'.format(max(0, duracion_riego_ms - time.ticks_diff(ahora, inicio_riego)) / 1000))
    print('[PROTECCION ANTI-INUNDACION]')
    print(' Riegos seguidos    : {} / {}'.format(riegos_seguidos, MAX_RIEGOS_SEGUIDOS))
    pausa = pausa_restante_ms(ahora)
    print(' Pausa restante     : {} min {:02d} s'.format(pausa // 60000, (pausa % 60000) // 1000))
    print(' Estado de bomba    :', diagnostico_bomba(ahora))
    print(' Pantalla OLED      :', ('PRINCIPAL', 'TANQUE/SUELO', 'MENU', 'EDICION')[pagina])
    print(' WiFi / MQTT        :', wifi.isconnected(), cliente_mqtt is not None)
    print('=' * 52)

# ======================= TELEMETRIA MQTT ========================
def enviar_mqtt(ahora):
    global cliente_mqtt, ultimo_intento_red, ultimo_mqtt
    if not MQTT_HABILITADO:
        return
    if ultimo_mqtt is not None and time.ticks_diff(ahora, ultimo_mqtt) < INTERVALO_MQTT_MS:
        return
    ultimo_mqtt = ahora
    if cliente_mqtt is None:
        if bomba_on or riego_pendiente:
            return
        if ultimo_intento_red is not None and time.ticks_diff(ahora, ultimo_intento_red) < REINTENTO_RED_MS:
            return
        ultimo_intento_red = ahora
        try:
            if not wifi.isconnected():
                if wifi.status() != network.STAT_CONNECTING:
                    wifi.connect(WIFI_SSID, WIFI_PASSWORD)
                return
            cliente_mqtt = MQTTClient(client_id=b'pico2w_invernadero', server=MQTT_SERVER,
                                      port=1883, user=MQTT_USER, password=MQTT_PASSWORD, keepalive=60)
            cliente_mqtt.set_callback(procesar_comando)
            cliente_mqtt.set_last_will(MQTT_TOPIC_ESTADO, b'offline', retain=True)
            cliente_mqtt.connect()
            cliente_mqtt.subscribe(MQTT_TOPIC_CMD)
            cliente_mqtt.publish(MQTT_TOPIC_ESTADO, b'online', retain=True)
            print('MQTT CONECTADO:', MQTT_SERVER, 'IP Pico:', wifi.ifconfig()[0])
        except Exception as exc:
            print('MQTT sin conexion:', exc)
            cerrar_mqtt()
            return
    edad, restante = tiempos_suelo(ahora)
    datos = {
        'temperatura': temperatura, 'humedad_aire': humedad_aire,
        'humedad_suelo': humedad_suelo, 'nivel_tanque': nivel_tanque,
        'bomba': bomba_on, 'vent_entrada': ventiladores_on, 'vent_salida': ventiladores_on, 'foco': foco_on,
        'nivel_seguro': bool(sensor_nivel_ok and nivel_habilitado), 'sensor_nivel_ok': sensor_nivel_ok,
        'ref_ventilacion': temp_vent_ref, 'ref_foco': temp_foco_ref, 'ref_suelo': hum_suelo_ref,
        'modo_vent': modo_vent, 'modo_foco': modo_foco, 'modo_bomba': modo_bomba,
        'manual_vent_min': manual_restante_min(manual_vent_desde, ahora),
        'manual_foco_min': manual_restante_min(manual_foco_desde, ahora),
        'riego_manual': bool(bomba_on and riego_manual), 'riegos_seguidos': riegos_seguidos,
        'pausa_riego_s': pausa_restante_ms(ahora) // 1000, 'ciclo_n': ciclo_n,
        'motivo_ciclo': motivo_bomba, 'motivo_bomba': diagnostico_bomba(ahora),
        'ack_id': ack_id, 'ack_msg': ack_msg, 'simulacion': SIMULAR,
        # Nuevos campos: no cambian el contrato de telemetria existente.
        'suelo_adc': suelo_adc_raw, 'suelo_voltaje': suelo_voltaje,
        'sensor_suelo_ok': sensor_suelo_ok, 'suelo_edad_s': edad,
        'suelo_proxima_s': restante, 'sensor_dht_ok': temperatura is not None
    }
    try:
        cliente_mqtt.publish(MQTT_TOPIC, ujson.dumps(datos).encode(), qos=0)
    except Exception as exc:
        print('MQTT envio fallido:', exc)
        cerrar_mqtt()

# ======================= PROGRAMA PRINCIPAL =====================
print('Invernadero iniciado. Intervalo suelo:', INTERVALO_SUELO_MS // 1000, 's')
try:
    while True:
        ahora = time.ticks_ms()
        # Comprobar primero el vencimiento antes de tareas de red/pantalla.
        if bomba_on and inicio_riego is not None and time.ticks_diff(ahora, inicio_riego) >= duracion_riego_ms:
            terminar_riego(ahora)
        manejar_boton(joystick_evento())
        revisar_comandos()
        ahora = time.ticks_ms()
        en_pausa(ahora)
        if SIMULAR:
            sim_actualizar()
        if modo_vent != 'auto' and manual_vent_desde is not None and time.ticks_diff(ahora, manual_vent_desde) >= TIMEOUT_MANUAL_MIN * 60000:
            modo_vent = 'auto'
            manual_vent_desde = None
        if modo_foco != 'auto' and manual_foco_desde is not None and time.ticks_diff(ahora, manual_foco_desde) >= TIMEOUT_MANUAL_MIN * 60000:
            modo_foco = 'auto'
            manual_foco_desde = None
        if ultimo_dht is None or time.ticks_diff(ahora, ultimo_dht) >= 2500:
            ultimo_dht = ahora
            try:
                if SIMULAR:
                    temperatura, humedad_aire = sim_dht()
                else:
                    dht22.measure()
                    temperatura, humedad_aire = dht22.temperature(), dht22.humidity()
                    if not (-40 <= temperatura <= 80 and 0 <= humedad_aire <= 100):
                        raise ValueError('DHT22 fuera de rango')
            except Exception as exc:
                temperatura = humedad_aire = None
                print('DHT22 sin lectura:', exc)
        ahora = time.ticks_ms()
        # Medicion periodica incluso durante la pausa de 25 min; solo se difiere
        # mientras hay un riego activo o autorizado, para no interrumpirlo.
        if ((ultima_medicion_suelo is None or time.ticks_diff(ahora, ultima_medicion_suelo) >= INTERVALO_SUELO_MS)
                and not bomba_on and not riego_pendiente):
            ciclo_riego()
            ahora = time.ticks_ms()
        if temperatura is None:
            vent_auto = foco_auto = False
        else:
            if temperatura > temp_vent_ref:
                vent_auto = True
            elif temperatura <= temp_vent_ref - 1:
                vent_auto = False
            if temperatura < temp_foco_ref:
                foco_auto = True
            elif temperatura >= temp_foco_ref + 1:
                foco_auto = False
        ventiladores_on = modo_vent == 'on' or (modo_vent == 'auto' and vent_auto)
        foco_on = (modo_foco == 'on' or (modo_foco == 'auto' and foco_auto)) and not ventiladores_on and temperatura is not None
        if not SIMULAR:
            ventilador_entrada.value(RELE_ON if ventiladores_on else RELE_OFF)
            ventilador_salida.value(RELE_ON if ventiladores_on else RELE_OFF)
            foco.value(RELE_ON if foco_on else RELE_OFF)
        ahora = time.ticks_ms()
        if riego_pendiente:
            if inicio_riego is None:
                inicio_riego = ahora
            if time.ticks_diff(ahora, inicio_riego) < duracion_riego_ms:
                bomba_on = True
            else:
                terminar_riego(ahora)
        else:
            bomba_on = False
        bomba.value(RELE_ON if bomba_on and not SIMULAR else RELE_OFF)
        actualizar_pantalla()
        if SIMULAR:
            led.value(int(bomba_on or ventiladores_on or foco_on))
        enviar_mqtt(time.ticks_ms())
        ahora = time.ticks_ms()
        if ultimo_debug is None or time.ticks_diff(ahora, ultimo_debug) >= INTERVALO_CONSOLA_MS:
            ultimo_debug = ahora
            imprimir_diagnostico(ahora)
        time.sleep_ms(20)
finally:
    bomba.value(RELE_OFF)
    ventilador_entrada.value(RELE_OFF)
    ventilador_salida.value(RELE_OFF)
    foco.value(RELE_OFF)
    suelo_en.value(SUELO_EN_INACTIVO)
    led.off()
    cerrar_mqtt()
