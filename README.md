Invernadero inteligente — Servidor de monitoreo y control
Sistema embebido de monitoreo y control automático para un invernadero mediante Raspberry Pi Pico W

Proyecto académico desarrollado para la asignatura MEC 458 – Microprocesadores y Microcontroladores, de la Facultad de Ingeniería de la Universidad Mayor de San Andrés (UMSA).
	
Microcontrolador	Raspberry Pi Pico W (RP2040)
Firmware	MicroPython
Comunicación	Wi-Fi y MQTT
Servidor	Python
Interfaz	Panel web HTML / HMI de supervisión
Almacenamiento	SQLite


1. Descripción del proyecto
El proyecto consiste en un prototipo de invernadero automatizado que monitorea las condiciones ambientales y del sustrato para controlar el riego, la ventilación y la calefacción, reduciendo la necesidad de intervención humana constante. Se utiliza la frutilla como cultivo experimental.

La Raspberry Pi Pico W ejecuta el control automático local. El servidor instalado en una computadora recibe la información mediante MQTT y proporciona una interfaz web para supervisar el estado del invernadero, consultar mediciones y enviar comandos al microcontrolador. El almacenamiento en SQLite permite conservar registros para su análisis posterior.

Este repositorio reúne los archivos del servidor y puede servir como punto de acceso a la documentación técnica, diagramas, firmware y evidencias del proyecto.
2. Funcionamiento general
```mermaid
flowchart TD
    S["Sensores: DHT22, humedad del suelo y nivel ultrasónico"] --> P["Raspberry Pi Pico W"]
    P --> R["Módulos de relé"]
    R --> A["2 ventiladores, bomba sumergible y foco calefactor"]
    A --> I["Ambiente y sustrato del invernadero"]
    I --> S
    H["OLED y joystick"] <--> P
    P <-->|Wi-Fi / MQTT| M["Broker Mosquitto"]
    M <--> B["Servidor Python: app.py"]
    B <--> D[("SQLite")]
    B <-->|HTTP| W["Panel web: index.html"]
    W <--> U["Usuario: computadora o celular"]
```
El microcontrolador adquiere los datos, aplica las referencias de control y acciona los relés. Los dos ventiladores funcionan simultáneamente: uno introduce aire fresco y el otro extrae aire caliente. La calefacción mediante un foco de 220 V está separada de las señales de control de baja tensión. La bomba de 5 V alimenta el sistema de riego por lluvia artificial.

El servidor es una capa de supervisión y control remoto, no un requisito para ejecutar la lógica automática del Pico W. En el firmware documentado, la conectividad se reintenta y el control local continúa ante la pérdida de red, aunque las operaciones de comunicación bloqueantes y la respuesta ante fallas deben validarse mediante pruebas prolongadas.
3. Funciones del servidor
- Recepción de telemetría ambiental y del estado de los actuadores mediante MQTT.
- Visualización de temperatura, humedad ambiental, humedad del suelo y nivel de agua.
- Supervisión de la bomba, los ventiladores y el foco calefactor.
- Envío de comandos de control y actualización de referencias de funcionamiento.
- Solicitud de riego manual y detención del riego, sujetas a las condiciones del firmware.
- Registro de información en una base de datos SQLite para su análisis.
- Acceso al panel desde dispositivos conectados a la misma red local.
La interfaz de supervisión se plantea como un sistema de tipo SCADA a escala de laboratorio. El detalle exacto de las pantallas, rutas HTTP, tablas de la base de datos y validación del PIN depende de la versión de app.py e index.html publicada en este repositorio.
4. Archivos del servidor
La estructura identificada en la carpeta de trabajo es la siguiente:
servidor/
├── app.py
├── config.env
├── index.html
├── invernadero.db
├── prueba.db
├── prueba.db-shm
├── prueba.db-wal
└── requirements.txt
Archivo	Función	¿Subir a Git?
app.py	Programa principal del servidor Python. Coordina el servicio web, la comunicación MQTT y la persistencia de información según su implementación.	Sí, sin secretos incrustados.
config.env	Archivo de configuración del entorno. Puede contener IP, credenciales, PIN del panel u otros parámetros de instalación.	No; publicar una plantilla sin secretos.
index.html	Interfaz gráfica que se abre en el navegador. Contiene la presentación del panel y sus controles; puede incluir CSS y JavaScript.	Sí.
invernadero.db	Base de datos SQLite identificada como la principal del proyecto. Contiene los datos persistidos según el esquema implementado.	No por defecto; usar una copia anonimizada si se necesita mostrar datos.
prueba.db	Base SQLite destinada presumiblemente a pruebas o desarrollo, por su nombre.	No por defecto.
prueba.db-shm	Archivo de memoria compartida empleado por SQLite en el modo WAL. Facilita la coordinación de conexiones y el acceso al registro WAL.	No.
prueba.db-wal	Registro de escritura anticipada (Write-Ahead Log) de SQLite. Puede contener transacciones confirmadas que todavía no se incorporaron al archivo principal .db.	No.
requirements.txt	Lista de dependencias de Python necesarias para instalar y ejecutar el servidor.	Sí.


Importante: los archivos -shm y -wal son gestionados por SQLite. No deben editarse ni borrarse manualmente mientras se utiliza la base de datos. Para respaldar una base activa, utilizar el mecanismo de respaldo de SQLite o cerrar correctamente todas las conexiones y verificar el estado del respaldo antes de copiarlo.
5. Organización recomendada del repositorio
Si también se desea publicar el informe, los planos y el código del microcontrolador, se recomienda organizar el repositorio completo de la siguiente manera. Es una propuesta; no implica que todas estas carpetas existan actualmente.
invernadero-inteligente/
├── README.md
├── .gitignore
├── servidor/
│   ├── app.py
│   ├── index.html
│   ├── requirements.txt
│   └── config.env.example
├── firmware/
│   ├── main.py
│   ├── sh1106.py
│   └── umqtt/
│       └── simple.py
├── docs/
│   ├── informe.pdf
│   ├── latex/
│   ├── planos/
│   ├── diagramas/
│   ├── imagenes/
│   └── triptico.pdf
└── pruebas/
    └── registros_anonimizados/
- servidor/: aplicación de supervisión y archivos web.
- firmware/: programa de la Pico W y bibliotecas requeridas, siempre que sus licencias permitan redistribuirlas.
- docs/: informe, fuentes LaTeX, planos de la estructura, diagramas eléctricos, flujogramas, imágenes del montaje, HMI, SCADA y tríptico.
- pruebas/: evidencias y registros de validación que no contengan información sensible.
Si el repositorio solo contiene el servidor, se pueden mantener app.py, index.html y requirements.txt directamente en la raíz.
6. Requisitos de instalación
- Computadora con Python 3 y pip.
- Broker MQTT (Mosquitto), instalado y configurado para aceptar las conexiones autorizadas desde el Pico W y el servidor.
- Raspberry Pi Pico W con su firmware MicroPython y bibliotecas correspondientes, para el funcionamiento con el hardware real.
- Red Wi-Fi compartida entre la computadora, el microcontrolador y los dispositivos que accederán al panel.
- Navegador web.
7. Instalación y puesta en marcha (Windows)
7.1. Descargar el proyecto
Clonar el repositorio desde la opción Code de GitHub, o descargar el ZIP y descomprimirlo. Abrir una terminal en la carpeta que contiene app.py y requirements.txt.
7.2. Crear un entorno virtual e instalar dependencias
En CMD:
python -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements.txt
En PowerShell, la activación se realiza con .\.venv\Scripts\Activate.ps1 si la política de ejecución lo permite. Alternativamente, se puede usar .\.venv\Scripts\python.exe directamente para instalar dependencias y ejecutar el servidor.
7.3. Configurar la red y el broker MQTT
1. Encender el punto de acceso Wi-Fi de la computadora o conectar los dispositivos a una red común.
2. Consultar la dirección IPv4 de la computadora con ipconfig.
3. Iniciar el broker Mosquitto y comprobar que acepta las conexiones desde la red seleccionada.
4. Configurar el firmware del Pico W con el SSID, la contraseña Wi-Fi, la dirección del broker y las credenciales MQTT correspondientes.
5. Configurar las variables del servidor y el PIN del panel según lo requerido por app.py.
El firmware utilizado en el proyecto emplea MQTT en el puerto 1883. La dirección IP debe adaptarse a la instalación; no se debe asumir que una dirección de una prueba anterior seguirá siendo válida.

Si el código carga un archivo config.env, crearlo localmente a partir de una plantilla con las variables que realmente utiliza el servidor. Python no carga automáticamente un archivo .env solo por existir. En una prueba anterior del servidor se solicitó definir la variable PANEL_PIN; en CMD puede establecerse antes de ejecutar la aplicación:
set PANEL_PIN=REEMPLAZAR_POR_PIN_PRIVADO
En PowerShell:
$env:PANEL_PIN = "REEMPLAZAR_POR_PIN_PRIVADO"
Reemplazar ese texto por un PIN propio compatible con la aplicación. No publicar el valor real.
7.4. Ejecutar el servidor
Desde la carpeta del servidor:
python app.py
En la configuración previamente utilizada por el proyecto, el panel web se aloja en el puerto 8000.

Desde la computadora:
http://localhost:8000
Desde un celular conectado a la misma red:
http://IP_DE_LA_COMPUTADORA:8000
Sustituir IP_DE_LA_COMPUTADORA por la IPv4 real. Para permitir acceso desde otros dispositivos, comprobar que la aplicación escucha en la interfaz de red correspondiente y que el firewall permite el puerto en redes privadas autorizadas. No exponer directamente los puertos a Internet.

Si la base de datos principal no está presente, comprobar si app.py crea automáticamente las tablas al iniciar. De no hacerlo, se debe incorporar al repositorio un script de inicialización o una base de ejemplo sin datos privados.
7.5. Encender el invernadero
Alimentar el Pico W y comprobar que establece comunicación con Mosquitto. Abrir el panel, verificar que llegan nuevas mediciones y comprobar las funciones de control con las protecciones del equipo activas.
8. Comunicación MQTT
Los siguientes tópicos corresponden al firmware del proyecto documentado:
Tópico	Dirección	Función
invernadero/datos	Pico W → servidor	Telemetría de sensores, actuadores, referencias y diagnósticos.
invernadero/comandos	Servidor → Pico W	Instrucciones de control y ajuste de referencias.
invernadero/estado	Pico W → servidor	Estado de conexión (online / offline).


Los datos y comandos de control utilizan JSON; el tópico de conexión utiliza mensajes de texto. Ejemplo ilustrativo de telemetría (no corresponde a una medición real):
{
  "temperatura": 23.5,
  "humedad_aire": 65.0,
  "humedad_suelo": 42,
  "nivel_tanque": 75,
  "bomba": false,
  "vent_entrada": false,
  "vent_salida": false,
  "foco": false
}
Ejemplo de comando de ajuste de referencia:
{"id": "ejemplo-01", "ref_vent": 25}
El firmware incluye campos adicionales de diagnóstico y confirmación de comandos (ack_id, ack_msg). El porcentaje de humedad del suelo es un valor relativo obtenido de la calibración del sensor, no una medición absoluta de agua en el sustrato.
9. Parámetros del firmware documentado
Parámetro	Valor predeterminado
Activación automática de ambos ventiladores	Temperatura > 25 °C
Activación automática del foco	Temperatura < 16 °C
Referencia de humedad del suelo	40 %
Duración del riego automático	6 minutos
Pausa entre riegos	25 minutos
Nivel mínimo de agua para autorizar riego	20 %
Duración máxima de una orden de riego manual	30 segundos
Histéresis térmica	1 °C


Estos son los valores del firmware compartido durante el desarrollo y pueden modificarse. La configuración persistente puede sustituir los valores iniciales. No se presentan como valores agronómicos óptimos universales.

El programa comprueba el nivel del tanque antes de autorizar el riego, limita su duración e inhibe la calefacción cuando la ventilación está activa. La medición periódica del nivel se difiere durante el riego en esta versión, por lo que se propone añadir una protección continua e independiente contra el funcionamiento en seco.
10. Seguridad y archivos excluidos de Git
Crear un archivo .gitignore en la raíz del repositorio con el contenido siguiente:
# Configuración privada y credenciales
.env
.env.*
!.env.example
config.env
config.json
secrets.py

# Bases de datos y archivos temporales SQLite
*.db
*.db-shm
*.db-wal
*.db-journal
*.sqlite
*.sqlite-shm
*.sqlite-wal
*.sqlite-journal
*.sqlite3
*.sqlite3-shm
*.sqlite3-wal
*.sqlite3-journal

# Python
.venv/
venv/
__pycache__/
*.py[cod]
.pytest_cache/

# Archivos temporales
*.log
.DS_Store
Thumbs.db
Antes de publicar, revisar también app.py, main.py, capturas y documentos para eliminar contraseñas Wi-Fi, contraseñas MQTT, PIN y otros secretos. Un archivo ignorado por Git que ya esté versionado seguirá en el historial; si se publicó una credencial, cambiarla y gestionar su eliminación del historial.

La conexión MQTT y HTTP local no debe exponerse directamente a Internet. Para una futura implementación global se recomienda autenticación, autorización, cifrado TLS y acceso mediante una VPN o arquitectura segura equivalente.

La etapa de control utiliza señales de baja tensión, mientras que la etapa de potencia incluye una carga de 220 V. La separación, protección eléctrica y montaje seguro deben ser verificados por personal competente; nunca manipular el circuito energizado ni asumir que un módulo relé garantiza por sí solo el aislamiento necesario.
11. Solución de problemas
Problema	Comprobación recomendada
El servidor no inicia	Revisar Python, las dependencias instaladas y los mensajes de la terminal.
El panel no abre	Comprobar que app.py está en ejecución y revisar IP, puerto, red y firewall.
El panel abre pero no recibe datos	Verificar el broker MQTT, la conexión Wi-Fi del Pico W, sus credenciales y los tópicos.
PIN incorrecto	Revisar el valor que realmente carga el proceso del servidor y reiniciarlo tras modificar la configuración.
No se activa la bomba	Revisar el nivel medido, la pausa de riego, el estado del sensor y el mensaje de diagnóstico. No desactivar las protecciones sin verificar el hardware.
Error en la base de datos	Revisar permisos de escritura, ruta, esquema y conexiones SQLite. No borrar los archivos WAL/SHM de una base en uso.


12. Mejoras futuras
- Acceso IoT global seguro y modo de acceso local de respaldo cuando no esté disponible la red principal.
- Incorporación de inteligencia artificial para análisis de históricos y recomendaciones de control bajo límites de seguridad.
- Alimentación fotovoltaica, almacenamiento de energía y gestión inteligente del consumo.
- Captación, almacenamiento y administración eficiente del agua.
- Escalamiento a un invernadero real con múltiples zonas, sensores y cultivos gestionados por un controlador central.
- Mejora de la uniformidad del riego por lluvia artificial.
- Protección de sensores, conexiones y electrónica frente a humedad, condensación e intemperie.
- Pruebas prolongadas de autonomía, reconexión, fallas de sensores y seguridad de actuadores.
Estas funciones son propuestas de evolución y no se presentan como capacidades ya implementadas.
13. Autores
Universidad Mayor de San Andrés — Facultad de Ingeniería
Ingeniería Mecánica y Electromecánica
MEC 458 – Microprocesadores y Microcontroladores
- Alcon Hidalgo Monserrat Cecilia
- Gutierrez Polo Daniel Andres
Docente: Ing. Juan Carlos Mamani Colque
Gestión: 2026 — La Paz, Bolivia
Ingeniería al servicio de la agricultura inteligente y sostenible
