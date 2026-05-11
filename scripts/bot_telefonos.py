import subprocess
import time
import os
import sys
import traceback
import re
from datetime import datetime

# Configuramos salida UTF-8
if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

# ============================================================
# CONFIGURACIÓN
# ============================================================
S3270_EXE = "s3270"
HOST = "192.168.5.25"
PUERTO = 992

LOG_DIR = "/app/logs"
MAX_LOG_FILES = 100
os.makedirs(LOG_DIR, exist_ok=True)

# Tiempos
TIMEOUT_COMANDO = 5
TIMEOUT_PANTALLA = 8
MAX_REINTENTOS_DESBLOQUEO = 3
DURACION_MONITOREO_ERRORES = 2
INTERVALO_LECTURA_L24 = 0.15

# Errores técnicos a ignorar (no son errores reales de pantalla)
ERRORES_IGNORAR = [
    "Ascii():", "Invalid argument", "ok", "error", "data:",
    "copyright", "Copyright", "U F U", "L F U", "connected"
]


def depurar_logs():
    """Mantiene solo los últimos MAX_LOG_FILES archivos en LOG_DIR."""
    try:
        archivos = [
            os.path.join(LOG_DIR, f)
            for f in os.listdir(LOG_DIR)
            if os.path.isfile(os.path.join(LOG_DIR, f))
        ]
        if len(archivos) <= MAX_LOG_FILES:
            return
        archivos.sort(key=os.path.getmtime)
        for f in archivos[:len(archivos) - MAX_LOG_FILES]:
            os.remove(f)
    except Exception:
        pass


def es_error_real(texto):
    """Verifica si es un error real del sistema."""
    if not texto or len(texto) < 4:
        return False
    if "COPYRIGHT" in texto.upper():
        return False
    if texto.startswith("F") and "=" in texto:
        return False
    for ignorar in ERRORES_IGNORAR:
        if ignorar.lower() in texto.lower():
            return False
    return True


# ============================================================
# CLASE S3270
# ============================================================

class S3270:
    def __init__(self):
        self.process = None
        self.log_file = None
        self.errores_capturados = []
        self.ultima_pantalla = None
        self.pantalla_actual = "DESCONOCIDA"
        self.contador_capturas = 0

    def log(self, msg):
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        print(line)
        if self.log_file:
            with open(self.log_file, 'a', encoding='utf-8') as f:
                f.write(line + '\n')

    def iniciar(self):
        depurar_logs()
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.log_file = os.path.join(LOG_DIR, f"bot_{ts}.log")

        self.log("=" * 70)
        self.log("BOT TELEFONOS (s3270 - Linux/Docker)")
        self.log("=" * 70)

        try:
            self.process = subprocess.Popen(
                [S3270_EXE, "-noverifycert"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE
            )
            time.sleep(0.5)

            self.log(f"Conectando a {HOST}:{PUERTO}...")
            resp = self.cmd(f"Connect(L:{HOST}:{PUERTO})")

            if "error" in resp.lower():
                self.log(f"Error de conexion: {resp}")
                return False

            time.sleep(2)
            self.log("Conectado al mainframe")
            self.pantalla_actual = "LOGIN"
            self.log_pantalla("CONEXION_INICIAL")
            return True

        except Exception as e:
            self.log(f"Error de conexion: {e}")
            return False

    def cmd(self, comando, timeout=TIMEOUT_COMANDO):
        try:
            self.process.stdin.write(f"{comando}\n".encode())
            self.process.stdin.flush()

            resp_lines = []
            inicio = time.time()

            while True:
                if time.time() - inicio > timeout:
                    self.log(f"Timeout en comando: {comando}")
                    return "error: timeout"

                line = self.process.stdout.readline().decode('utf-8', errors='ignore')
                if not line:
                    break

                resp_lines.append(line)

                stripped = line.strip()
                if stripped == "ok" or stripped.startswith("error"):
                    break

            return ''.join(resp_lines)

        except Exception as e:
            self.log(f"Error en comando '{comando}': {e}")
            return f"error: {e}"

    def esperar_teclado_listo(self, max_intentos=MAX_REINTENTOS_DESBLOQUEO):
        for intento in range(1, max_intentos + 1):
            try:
                resp = self.cmd("Wait(10, InputField)", timeout=15)
                if "ok" in resp:
                    return True
                # Wait timed out: teclado bloqueado (X SYSTEM), intentar Reset
                self.log(f"  Teclado no listo (intento {intento}/{max_intentos}), Reset...")
                self.cmd("Reset()", timeout=5)
                time.sleep(1)
            except Exception as e:
                self.log(f"  Error en intento {intento}: {e}")
                time.sleep(1)

        self.log("  No se pudo desbloquear teclado")
        return False

    def pantalla(self):
        try:
            resp = self.cmd("Ascii()", timeout=10)
            if "data:" in resp and "error" not in resp.lower():
                lineas = []
                for linea in resp.split('\n'):
                    if linea.strip().startswith("data:"):
                        dato = linea.replace("data:", "", 1).strip()
                        lineas.append(dato)
                pantalla_actual = '\n'.join(lineas) if lineas else None
                self.ultima_pantalla = pantalla_actual
                return pantalla_actual
        except Exception as e:
            self.log(f"Error Ascii(): {e}")
        return None

    def log_pantalla(self, etiqueta=""):
        """Imprime el contenido de la pantalla actual en el log."""
        p = self.pantalla()
        if p:
            self.log(f"  --- PANTALLA [{etiqueta or self.pantalla_actual}] ---")
            for i, linea in enumerate(p.split('\n'), 1):
                self.log(f"  {i:2}| {linea}")
            self.log(f"  --- FIN PANTALLA ---")
        else:
            self.log(f"  --- No se pudo leer pantalla [{etiqueta or self.pantalla_actual}] ---")

    def guardar_captura_pantalla(self, contexto, motivo="ERROR"):
        try:
            self.contador_capturas += 1
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            nombre_archivo = f"captura_{motivo}_{contexto}_{ts}_{self.contador_capturas}.txt"
            ruta_archivo = os.path.join(LOG_DIR, nombre_archivo)

            pantalla = self.pantalla()
            if pantalla:
                with open(ruta_archivo, 'w', encoding='utf-8') as f:
                    f.write("=" * 70 + "\n")
                    f.write(f"CAPTURA DE PANTALLA - {motivo}\n")
                    f.write(f"Contexto: {contexto}\n")
                    f.write(f"Timestamp: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                    f.write("=" * 70 + "\n\n")
                    f.write(pantalla)
                    f.write("\n\n" + "=" * 70 + "\n")
                self.log(f"  Captura guardada: {nombre_archivo}")
                return ruta_archivo
            else:
                self.log(f"  No se pudo capturar pantalla")
                return None
        except Exception as e:
            self.log(f"  Error guardando captura: {e}")
            return None

    def verificar_cambio_pantalla(self, pantalla_anterior, timeout=TIMEOUT_PANTALLA):
        inicio = time.time()
        while time.time() - inicio < timeout:
            pantalla_actual = self.pantalla()
            if pantalla_actual and pantalla_actual != pantalla_anterior:
                self.log("  Pantalla cambio")
                return True
            time.sleep(0.5)
        self.log("  Pantalla no cambio (posible congelamiento)")
        return False

    def monitorear_errores_rapidos(self, contexto, duracion=DURACION_MONITOREO_ERRORES, intervalo=INTERVALO_LECTURA_L24):
        errores_vistos = set()
        errores_lista = []
        inicio = time.time()

        self.log(f"  Monitoreando errores en L24 durante {duracion}s...")

        while time.time() - inicio < duracion:
            try:
                p = self.pantalla()
                if p:
                    lineas = p.split('\n')
                    if len(lineas) >= 24:
                        error = lineas[23].strip()
                        if es_error_real(error) and error not in errores_vistos:
                            ts_ms = datetime.now().strftime("%H:%M:%S.%f")[:-3]
                            error_info = {
                                'timestamp': ts_ms,
                                'contexto': contexto,
                                'mensaje': error
                            }
                            self.errores_capturados.append(error_info)
                            errores_vistos.add(error)
                            errores_lista.append(error)
                            self.log(f"  ERROR [{ts_ms}] {error}")
                            self.guardar_captura_pantalla(contexto, motivo=f"ERROR_{len(errores_lista)}")

                time.sleep(intervalo)

            except Exception as e:
                self.log(f"  Error monitoreando L24: {e}")
                break

        if errores_lista:
            self.log(f"  Total errores capturados: {len(errores_lista)}")
        else:
            self.log(f"  No se detectaron errores")

        return errores_lista

    def ejecutar_accion(self, comando, descripcion, espera_cambio=True, duracion_monitor=2):
        """Ejecuta una acción con monitoreo de errores en L24."""
        self.log(f"-> {descripcion}")

        if not self.esperar_teclado_listo():
            return {"exito": False, "error": "No se pudo desbloquear teclado", "errores_capturados": []}

        pantalla_antes = self.pantalla()

        resp = self.cmd(comando)
        self.log(f"  s3270 resp [{comando}]: {resp.strip()}")

        if "timeout" in resp.lower():
            self.guardar_captura_pantalla(descripcion, motivo="TIMEOUT")
            return {"exito": False, "error": "Timeout en comando", "errores_capturados": []}

        time.sleep(0.5)
        errores = self.monitorear_errores_rapidos(descripcion, duracion=duracion_monitor)

        if espera_cambio:
            if not self.verificar_cambio_pantalla(pantalla_antes, TIMEOUT_PANTALLA):
                self.guardar_captura_pantalla(descripcion, motivo="NO_CAMBIO")
                return {"exito": False, "error": "Pantalla no cambio", "errores_capturados": errores}

        if errores:
            return {"exito": False, "error": errores[0], "errores_capturados": errores}

        self.log(f"  {descripcion} - OK")
        self.log_pantalla(descripcion)
        return {"exito": True, "errores_capturados": []}

    def guardar_resumen_errores(self):
        if self.errores_capturados:
            self.log("\n" + "=" * 70)
            self.log(f"RESUMEN DE ERRORES ({len(self.errores_capturados)} errores)")
            self.log("=" * 70)
            for i, err in enumerate(self.errores_capturados, 1):
                self.log(f"{i}. [{err['timestamp']}] {err['contexto']}: {err['mensaje']}")
            self.log("=" * 70)

    def cerrar(self):
        self.guardar_resumen_errores()
        try:
            if self.process:
                self.cmd("Quit()", timeout=3)
                self.process.wait(timeout=5)
        except Exception:
            pass
        try:
            if self.process:
                self.process.kill()
        except Exception:
            pass
        self.process = None
        self.log("Conexion cerrada")


# ============================================================
# DETECCIÓN DE PANTALLAS
# ============================================================

def detectar_pantalla(texto):
    """Identifica qué pantalla es basándose en el contenido."""
    if not texto:
        return "DESCONOCIDA"
    if "Usuario . . . ." in texto or ("Inicio de Sesi" in texto and "Usuario" in texto):
        return "P1_LOGIN"
    if "Información de inicio de sesión" in texto or "Pulse Intro para continuar" in texto:
        return "P2_INFO"
    if "SCABLE" in texto and "Menu Principal" in texto:
        return "P3_MENU"
    if "CTS000" in texto and "BUSQUEDA Y CONSULTA" in texto and "CTS000-16" not in texto:
        return "P4_BUSQUEDA"
    if "CTS000-16" in texto and "CONSULTA DE SUSCRIPTORES" in texto:
        return "P5_CONSULTA_SUS"
    if "CLG100I" in texto or "LOG DE LLAMADAS TELEFONICAS" in texto:
        return "P6_LOG_LLAMADAS"
    if "CLG110I" in texto or "Historia y Registro Llamadas" in texto:
        return "P7_HISTORIA"
    if "PQRV001I" in texto:
        return "P8_PQR_LIST"
    if "PQRV005I" in texto:
        return "P9_PQR_DETAIL"
    if "PQRV002I" in texto or "PQR: Call Management" in texto:
        return "P10_CALL_MGMT"
    # CON050I aparece como popup SOBRE CLG100I — detectarlo primero
    if "CON050I" in texto:
        return "CON050I_RAZONES"
    if ("Petici" in texto and "sistema" in texto.lower()) or "System Request" in texto:
        return "PETICION_SISTEMA"
    return "DESCONOCIDA"


# ============================================================
# VERIFICACIÓN DE DATOS EN PANTALLAS DE SELECCIÓN
# ============================================================

def tiene_datos_p8(texto):
    """Verifica si PQRV001I tiene filas de datos seleccionables."""
    if not texto or "PQRV001I" not in texto:
        return False
    lineas = texto.split('\n')
    encabezado_visto = False
    for linea in lineas:
        # "Sl PQR#" puede aparecer como "Sl PQR?" por encoding
        if "Sl PQR" in linea and "TYP/STS" in linea:
            encabezado_visto = True
            continue
        if encabezado_visto:
            if "Created By" in linea or "Inv" in linea and "Phone" in linea:
                continue
            l = linea.strip()
            if l and "Final" not in l and not l.startswith("F") and not l.startswith("(C)"):
                return True
    return False


def tiene_datos_p9(texto):
    """Verifica si PQRV005I tiene filas de datos seleccionables."""
    if not texto or "PQRV005I" not in texto:
        return False
    lineas = texto.split('\n')
    encabezado_visto = False
    for linea in lineas:
        if "Sl RZ" in linea or "Sl   RZ" in linea:
            encabezado_visto = True
            continue
        if encabezado_visto:
            # "Inv#" puede aparecer como "Inv?" por encoding
            if "Inv" in linea and "Phone" in linea:
                continue
            l = linea.strip()
            if l and "Final" not in l and not l.startswith("F") and not l.startswith("(C)"):
                return True
    return False


# ============================================================
# EXTRACCIÓN DE TELÉFONOS DE P10
# ============================================================

def extraer_telefonos_p10(pantalla_texto):
    """
    Extrae números de teléfono de la línea 'Commitment' en PQRV002I.
    Busca números de 7 a 11 dígitos en esa línea.
    """
    lineas = pantalla_texto.split('\n')
    for linea in lineas:
        if 'Commitment' in linea:
            telefonos = re.findall(r'\b\d{7,11}\b', linea)
            if telefonos:
                return telefonos
    return []


# ============================================================
# FLUJO DE LOGIN Y NAVEGACIÓN AL MENÚ
# ============================================================

def login_y_navegar_menu(emu, usuario, password):
    """
    Desde P1 (Login), hace login completo y navega hasta P4 (Búsqueda).
    Devuelve: (True, "ok") o (False, "mensaje de error")
    """
    emu.log("\n=== P1: LOGIN ===")
    emu.pantalla_actual = "P1_LOGIN"

    if not emu.esperar_teclado_listo():
        return False, "No se pudo desbloquear teclado en LOGIN"

    emu.cmd("Home()")
    time.sleep(0.2)
    emu.cmd(f"String({usuario})")
    time.sleep(0.2)
    emu.cmd("Tab()")
    time.sleep(0.2)
    emu.cmd(f"String({password})")
    time.sleep(0.2)

    res = emu.ejecutar_accion("Enter()", "Enter Login -> P2 o P3", espera_cambio=True, duracion_monitor=3)
    if not res["exito"]:
        return False, res["error"]

    # Verificar si llegamos a P2 (Info de sesión) o directo a P3
    p = emu.pantalla()
    pantalla = detectar_pantalla(p)
    emu.log(f"  Pantalla tras login: {pantalla}")

    if pantalla == "P2_INFO":
        emu.log("\n=== P2: INFO SESION ===")
        emu.pantalla_actual = "P2_INFO"
        res = emu.ejecutar_accion("Enter()", "Enter Info -> P3", espera_cambio=True, duracion_monitor=2)
        if not res["exito"]:
            return False, res["error"]

    # Navegar de P3 (Menú) a P4 (Búsqueda)
    return navegar_menu_a_p4(emu)


def navegar_menu_a_p4(emu):
    """
    Desde P3 (Menú Principal), selecciona opción 1 para ir a P4 (Búsqueda).
    Devuelve: (True, "ok") o (False, "mensaje de error")
    """
    emu.log("\n=== P3: MENU PRINCIPAL -> P4 ===")
    emu.pantalla_actual = "P3_MENU"

    if not emu.esperar_teclado_listo():
        return False, "No se pudo desbloquear teclado en MENU"

    emu.cmd("Home()")
    time.sleep(0.2)
    emu.cmd("EraseEOF()")
    time.sleep(0.1)
    emu.cmd("String(1)")
    time.sleep(0.2)

    res = emu.ejecutar_accion("Enter()", "Enter Menu (1) -> P4", espera_cambio=True, duracion_monitor=2)
    if not res["exito"]:
        return False, res["error"]

    emu.pantalla_actual = "P4_BUSQUEDA"
    emu.log("  En P4 (Busqueda) - Listo para consultas")
    return True, "ok"


# ============================================================
# RECUPERACIÓN: volver a P4 desde cualquier pantalla
# ============================================================

def _diagnostico_clg_buffer(emu):
    """Lee el buffer de pantalla para encontrar los campos editables del form CLG."""
    try:
        # ReadBuffer(Ebcdic) para ver SF() (field boundaries) y SA() (extended attrs)
        resp2 = emu.cmd("ReadBuffer(Ebcdic)", timeout=10)
        lineas2 = resp2.split('\n')
        emu.log("  --- ReadBuffer(Ebcdic) con SF ---")
        for i, linea in enumerate(lineas2, 0):
            # Mostrar filas que tengan SF() o SA() o datos no-cero
            if linea.strip() and ("SF(" in linea or "SA(" in linea or
                    any(c not in ('0', ' ', 'd', 'a', 't', ':') for c in linea[:20])):
                emu.log(f"  row{i:2}: {linea[:250]}")
        emu.log("  --- fin EBCDIC ---")
    except Exception as e:
        emu.log(f"  ReadBuffer error: {e}")



def _diagnostico_tab_clg(emu):
    """Mapea todos los campos del form CLG con Tab() para encontrar SF() boundaries."""
    emu.log("  --- Diagnóstico Tab() en CLG ---")
    posiciones = []
    for i in range(20):
        emu.cmd("Tab()", timeout=5)
        time.sleep(0.2)
        qc = emu.cmd("Query(Cursor)", timeout=5)
        # Extraer row,col de "data: R C"
        pos = qc.strip()
        emu.log(f"  Tab {i+1}: cursor={pos}")
        posiciones.append(pos)
        # Si volvimos a la primera posición, terminar
        if i > 0 and posiciones[0] == pos:
            emu.log("  Tab() cicló — se encontraron todos los campos")
            break
    emu.log("  --- fin Tab() diagnóstico ---")
    return posiciones


def _seleccionar_razon_con050i(emu):
    """
    Estando en el popup CON050I (RAZONES DE LLAMADA), selecciona la primera opción
    disponible en la lista usando el campo Sel.

    Flujo:
    - El popup ya está abierto (llegamos aquí después de PF(3) en CLG)
    - Tab() al primer campo Sel de la lista
    - Escribir "1" y Enter para seleccionar
    - El host llena el campo Razon llamada en CLG (MDT queda marcado correctamente)
    - De vuelta en CLG con campo lleno: Enter para enviar el formulario

    Devuelve: (True, pantalla_post) si salió del form CLG, (False, None) si falló.
    """
    emu.log("  CON050I — seleccionando primera razón de la lista...")
    emu.esperar_teclado_listo()

    # Log del cursor actual dentro del popup
    qc = emu.cmd("Query(Cursor)", timeout=5)
    emu.log(f"  Cursor en CON050I: {qc.strip()}")

    # Tab() para ir al primer campo Sel (desde Buscar Descripcion u otro campo activo)
    emu.cmd("Tab()", timeout=5)
    time.sleep(0.3)
    qc2 = emu.cmd("Query(Cursor)", timeout=5)
    emu.log(f"  Cursor tras Tab(): {qc2.strip()}")

    # Escribir "1" en el campo Sel para marcar la primera opción
    emu.cmd("String(1)", timeout=5)
    time.sleep(0.3)

    # Enter para confirmar la selección
    emu.cmd("Enter()", timeout=5)
    time.sleep(2.0)

    p = emu.pantalla()
    pantalla = detectar_pantalla(p)
    emu.log(f"  Pantalla tras selección CON050I: {pantalla}")
    emu.log(f"  Contenido: {p[:600]}")

    if pantalla == "CON050I_RAZONES":
        emu.log("  CON050I sigue abierto — Tab() no llegó al campo Sel o selección fallida")
        # Intentar con Tab() adicional (por si hay más campos antes de Sel)
        emu.esperar_teclado_listo()
        emu.cmd("Tab()", timeout=5)
        time.sleep(0.2)
        emu.cmd("String(1)", timeout=5)
        time.sleep(0.2)
        emu.cmd("Enter()", timeout=5)
        time.sleep(2.0)
        p = emu.pantalla()
        pantalla = detectar_pantalla(p)
        emu.log(f"  Pantalla tras 2do intento: {pantalla}")
        emu.log(f"  Contenido: {p[:600]}")
        if pantalla == "CON050I_RAZONES":
            return False, None

    if pantalla != "P6_LOG_LLAMADAS" or "Razon llamada" not in p:
        # Salimos del CLG form directamente (sin pasar por él)
        emu.log("  Selección CON050I nos sacó del CLG form directamente")
        return True, p

    # Volvimos al CLG form con Razon llamada llena por el host
    emu.log("  De vuelta en CLG con Razon llamada llena — enviando con Enter...")
    emu.esperar_teclado_listo()
    emu.cmd("Enter()", timeout=5)
    time.sleep(2.0)

    p2 = emu.pantalla()
    pantalla2 = detectar_pantalla(p2)
    emu.log(f"  Pantalla tras Enter en CLG: {pantalla2}")
    emu.log(f"  Contenido: {p2[:500]}")

    if pantalla2 != "P6_LOG_LLAMADAS" or "Razon llamada" not in p2:
        emu.log("  CLG form enviado correctamente")
        return True, p2

    for linea in p2.split('\n'):
        s = linea.strip()
        if s and any(x in s for x in ["ERR", "error", "permite", "blanco", "invalido", "invalida", "obligatorio"]):
            emu.log(f"  ERR_MSG: {s}")

    return False, None


def recuperar_a_p4(emu):
    """
    Vuelve a P4 desde cualquier pantalla.
    Ruta: P10→F12→P9→F12→P8→F12→P7→F12→P6(CLG form)→completar form→F3=Fin→P5→F12→P4
    Devuelve: (True, "ok") o (False, "mensaje de error")
    """
    emu.log("\n=== RECUPERACION -> P4 ===")
    try:
        p = emu.pantalla()
        pantalla = detectar_pantalla(p)
        emu.log(f"  Pantalla inicial: {pantalla}")

        clg_intentos = 0

        for intento in range(20):
            emu.log(f"  [{intento+1}] Pantalla: {pantalla}")

            if pantalla == "P4_BUSQUEDA":
                emu.pantalla_actual = "P4_BUSQUEDA"
                emu.log("  En P4 - OK")
                return True, "ok"

            if pantalla == "P3_MENU":
                return navegar_menu_a_p4(emu)

            if pantalla == "P5_CONSULTA_SUS":
                emu.log("  En P5 - F12 para volver a P4...")
                emu.esperar_teclado_listo()
                emu.cmd("PF(12)", timeout=5)
                time.sleep(1.5)
                p = emu.pantalla()
                pantalla = detectar_pantalla(p)
                continue

            emu.esperar_teclado_listo()

            if pantalla == "CON050I_RAZONES":
                # Popup de selección de razones ya está abierto sobre CLG
                emu.log("  CON050I_RAZONES detectado — seleccionando opción...")
                ok, p_post = _seleccionar_razon_con050i(emu)
                if ok and p_post is not None:
                    p = p_post
                    pantalla = detectar_pantalla(p_post)
                    continue
                # Si falló, cerrar el popup con F12 y reintentar
                emu.log("  Selección falló — cerrando popup con F12...")
                emu.esperar_teclado_listo()
                emu.cmd("PF(12)", timeout=5)
                time.sleep(1.5)
                p = emu.pantalla()
                pantalla = detectar_pantalla(p)
                continue

            if pantalla == "P6_LOG_LLAMADAS" and "Razon llamada" in p:
                # Formulario CLG100I IPQR sin popup.
                # PF(3) en CLG abre CON050I (lookup de razones) — no es Fin.
                # La clave es seleccionar desde el popup para que el host marque MDT.
                clg_intentos += 1
                if clg_intentos > 3:
                    emu.log("  FALLO: CLG form no se puede completar tras 3 intentos")
                    emu.guardar_captura_pantalla("CLG_FALLO", motivo="MAX_CLG")
                    return False, "No se pudo salir del formulario CLG"

                emu.log(f"  CLG form (intento {clg_intentos}) — completando con lookup CON050I...")
                emu.esperar_teclado_listo()

                # Abrir el lookup CON050I presionando PF(3) en el campo Razon llamada
                emu.cmd("MoveCursor(7, 21)", timeout=5)
                time.sleep(0.2)
                emu.cmd("PF(3)", timeout=5)
                time.sleep(2.0)
                p = emu.pantalla()
                pantalla = detectar_pantalla(p)
                emu.log(f"  Pantalla tras PF(3) en CLG: {pantalla}")
                emu.log(f"  Contenido: {p[:500]}")
                # Siguiente iteración maneja CON050I_RAZONES o la situación que aparezca
                continue

            elif pantalla == "PETICION_SISTEMA":
                # Pantalla de Petición del Sistema (resultado de Attn/SysReq)
                # Presionar F3 o Enter para regresar a la aplicación anterior
                emu.log("  Petición del sistema — presionando F3=Fin para volver...")
                emu.log(f"  Contenido: {p[:400]}")
                emu.cmd("PF(3)", timeout=5)
                time.sleep(2.0)
                p = emu.pantalla()
                pantalla = detectar_pantalla(p)
                emu.log(f"  Pantalla tras F3 en Peticion: {pantalla}")
                if pantalla == "PETICION_SISTEMA":
                    # F3 no salió — probar Enter
                    emu.cmd("Enter()", timeout=5)
                    time.sleep(2.0)
                    p = emu.pantalla()
                    pantalla = detectar_pantalla(p)
                    emu.log(f"  Pantalla tras Enter en Peticion: {pantalla}")
                continue

            elif pantalla == "P7_HISTORIA":
                # Desde P7: F12 regresa a P6 CLG (problematico).
                # Intentar F3=Exit que puede ir directamente a P5 o P4.
                emu.log("  En P7_HISTORIA — probando F3=Exit (evita CLG)...")
                emu.cmd("PF(3)", timeout=5)
                time.sleep(1.5)
                p = emu.pantalla()
                pantalla = detectar_pantalla(p)
                emu.log(f"  Pantalla tras F3 en P7: {pantalla}")
                emu.log(f"  Contenido: {p[:400]}")
                continue

            elif pantalla in ("P8_PQR_LIST", "P9_PQR_DETAIL", "P10_CALL_MGMT"):
                # Desde P8/P9/P10: usar F12 para volver un nivel hacia P7
                emu.log(f"  En {pantalla} — F12=Return...")
                emu.cmd("PF(12)", timeout=5)
                time.sleep(1.5)
                p = emu.pantalla()
                pantalla = detectar_pantalla(p)
                continue

            else:
                # Todos los demás (P6 lista, DESCONOCIDA): F12
                emu.log("  F12=Return...")
                emu.cmd("PF(12)", timeout=5)
                time.sleep(1.5)
                p = emu.pantalla()
                pantalla = detectar_pantalla(p)
                continue

        emu.log("  No se pudo regresar a P4 tras 20 intentos")
        emu.guardar_captura_pantalla("RECUPERACION", motivo="MAX_INTENTOS")
        return False, "No se pudo regresar a P4"

    except Exception as e:
        emu.log(f"  Error en recuperacion: {e}")
        return False, str(e)


# ============================================================
# EJECUCIÓN DE CONSULTA (por petición)
# ============================================================

def ejecutar_consulta(emu, telefono):
    """
    Ejecuta una consulta completa desde P4.
    Espera que el emulador esté en P4 (Búsqueda) al momento de llamar.

    Retorna: {"status": "ok"|"error", "telefonos": [...], "mensaje": "..."}
    """
    emu.log(f"\n{'='*70}")
    emu.log(f"CONSULTA - Telefono: {telefono}")
    emu.log(f"{'='*70}")

    try:
        # ---- P4: Ingresar teléfono y buscar ----
        emu.log("\n=== P4: BUSQUEDA ===")
        emu.pantalla_actual = "P4_BUSQUEDA"

        if not emu.esperar_teclado_listo():
            return {"status": "error", "telefonos": [], "mensaje": "Teclado bloqueado en P4"}

        # Navegar al campo Teléfono: Home + 17 Tabs
        emu.cmd("Home()")
        time.sleep(0.1)
        for _ in range(17):
            emu.cmd("Tab()")
            time.sleep(0.05)
        time.sleep(0.2)

        # Limpiar campo y escribir teléfono
        emu.cmd("EraseEOF()")
        time.sleep(0.1)
        emu.cmd(f'String("{telefono}")')
        time.sleep(0.3)
        emu.log_pantalla("P4_CON_TELEFONO")

        res = emu.ejecutar_accion("PF(14)", "PF14 Busqueda -> P5", espera_cambio=True, duracion_monitor=2)
        if not res["exito"]:
            recuperar_a_p4(emu)
            return {"status": "error", "telefonos": [], "mensaje": f"P4->P5: {res['error']}"}

        # Verificar que llegamos a P5
        p = emu.pantalla()
        if not p or "CTS000-16" not in p:
            emu.guardar_captura_pantalla("P5_CHECK", motivo="PANTALLA_INESPERADA")
            recuperar_a_p4(emu)
            return {"status": "error", "telefonos": [], "mensaje": "No se llego a P5 (Consulta Suscriptor)"}

        # ---- P5: Ir a Log de Llamadas ----
        # Pantalla display: esperar que cargue y enviar PF(22) directamente
        emu.log("\n=== P5: CONSULTA SUSCRIPTOR ===")
        emu.pantalla_actual = "P5_CONSULTA_SUS"
        emu.log_pantalla("P5_ANTES_PF22")

        time.sleep(1.5)
        pantalla_p5 = emu.pantalla()

        # Mover cursor al primer campo de entrada antes de PF(22)
        # (el cursor queda en campo protegido tras PF(14), lo que hace que el host rechace PF(22))
        emu.cmd("Home()")
        time.sleep(0.3)

        emu.log("-> PF(22) -> P6 (Log Llamadas)")
        resp = emu.cmd("PF(22)")
        emu.log(f"  PF(22) resp: {resp.strip()}")

        time.sleep(1.0)
        p_post = emu.pantalla()
        pantalla_post = detectar_pantalla(p_post) if p_post else "DESCONOCIDA"
        emu.log(f"  Pantalla tras PF(22): {pantalla_post}")

        # Si PF(22) deja cursor en Sub. Class (fila 19), necesita Enter para confirmar
        if pantalla_post == "P5_CONSULTA_SUS":
            emu.log("  PF(22) movio cursor a Sub. Class, enviando Enter para confirmar...")
            resp2 = emu.cmd("Enter()")
            emu.log(f"  Enter resp: {resp2.strip()}")
            time.sleep(2.0)
            p_post = emu.pantalla()
            pantalla_post = detectar_pantalla(p_post) if p_post else "DESCONOCIDA"
            emu.log(f"  Pantalla tras Enter: {pantalla_post}")
            emu.log_pantalla("P5_POST_ENTER")

        if pantalla_post != "P6_LOG_LLAMADAS":
            emu.guardar_captura_pantalla("P5_PF22", motivo="NO_CAMBIO")
            recuperar_a_p4(emu)
            return {"status": "error", "telefonos": [], "mensaje": f"P5->P6: No se llego a P6 (actual: {pantalla_post})"}

        # ---- P6: Ir a Historia ----
        emu.log("\n=== P6: LOG DE LLAMADAS ===")
        emu.pantalla_actual = "P6_LOG_LLAMADAS"

        res = emu.ejecutar_accion("PF(13)", "PF13 -> P7 (Historia)", espera_cambio=True, duracion_monitor=2)
        if not res["exito"]:
            recuperar_a_p4(emu)
            return {"status": "error", "telefonos": [], "mensaje": f"P6->P7: {res['error']}"}

        # ---- P7: Ir a PQR List ----
        emu.log("\n=== P7: HISTORIA Y REGISTRO ===")
        emu.pantalla_actual = "P7_HISTORIA"

        res = emu.ejecutar_accion("PF(16)", "PF16 -> P8 (PQR List)", espera_cambio=True, duracion_monitor=2)
        if not res["exito"]:
            recuperar_a_p4(emu)
            return {"status": "error", "telefonos": [], "mensaje": f"P7->P8: {res['error']}"}

        # ---- P8: Seleccionar primera fila ----
        emu.log("\n=== P8: PQR LIST ===")
        emu.pantalla_actual = "P8_PQR_LIST"

        p8 = emu.pantalla()
        if not p8 or "PQRV001I" not in p8:
            emu.guardar_captura_pantalla("P8_CHECK", motivo="PANTALLA_INESPERADA")
            recuperar_a_p4(emu)
            return {"status": "error", "telefonos": [], "mensaje": "No se llego a P8 (PQR List)"}

        if not tiene_datos_p8(p8):
            emu.log("  P8: Sin filas de datos disponibles")
            emu.guardar_captura_pantalla("P8_SIN_DATOS", motivo="SIN_DATOS")
            recuperar_a_p4(emu)
            return {"status": "error", "telefonos": [], "mensaje": "Sin registros PQR en P8"}

        # Seleccionar primera fila: Home -> "1" -> Enter
        if not emu.esperar_teclado_listo():
            recuperar_a_p4(emu)
            return {"status": "error", "telefonos": [], "mensaje": "Teclado bloqueado en P8"}

        emu.cmd("Home()")
        time.sleep(0.1)
        emu.cmd("String(1)")
        time.sleep(0.2)
        emu.log_pantalla("P8_SELECCION")

        res = emu.ejecutar_accion("Enter()", "Enter P8 -> P9", espera_cambio=True, duracion_monitor=2)
        if not res["exito"]:
            recuperar_a_p4(emu)
            return {"status": "error", "telefonos": [], "mensaje": f"P8->P9: {res['error']}"}

        # ---- P9: Seleccionar primera fila ----
        emu.log("\n=== P9: PQR DETAIL ===")
        emu.pantalla_actual = "P9_PQR_DETAIL"

        p9 = emu.pantalla()
        if not p9 or "PQRV005I" not in p9:
            emu.guardar_captura_pantalla("P9_CHECK", motivo="PANTALLA_INESPERADA")
            recuperar_a_p4(emu)
            return {"status": "error", "telefonos": [], "mensaje": "No se llego a P9 (PQR Detail)"}

        if not tiene_datos_p9(p9):
            emu.log("  P9: Sin filas de datos disponibles")
            emu.guardar_captura_pantalla("P9_SIN_DATOS", motivo="SIN_DATOS")
            recuperar_a_p4(emu)
            return {"status": "error", "telefonos": [], "mensaje": "Sin registros en P9"}

        # Seleccionar primera fila: Home -> "1" -> Enter
        if not emu.esperar_teclado_listo():
            recuperar_a_p4(emu)
            return {"status": "error", "telefonos": [], "mensaje": "Teclado bloqueado en P9"}

        emu.cmd("Home()")
        time.sleep(0.1)
        emu.cmd("String(1)")
        time.sleep(0.2)
        emu.log_pantalla("P9_SELECCION")

        res = emu.ejecutar_accion("Enter()", "Enter P9 -> P10", espera_cambio=True, duracion_monitor=2)
        if not res["exito"]:
            recuperar_a_p4(emu)
            return {"status": "error", "telefonos": [], "mensaje": f"P9->P10: {res['error']}"}

        # ---- P10: Extracción de teléfonos ----
        emu.log("\n=== P10: CALL MANAGEMENT - EXTRACCION ===")
        emu.pantalla_actual = "P10_CALL_MGMT"

        time.sleep(0.5)
        p10 = emu.pantalla()

        if not p10 or "PQRV002I" not in p10:
            emu.guardar_captura_pantalla("P10_CHECK", motivo="PANTALLA_INESPERADA")
            recuperar_a_p4(emu)
            return {"status": "error", "telefonos": [], "mensaje": "No se llego a P10 (Call Management)"}

        emu.log_pantalla("P10_EXTRACCION")

        # Extraer teléfonos de la línea que contiene "Commitment"
        telefonos = extraer_telefonos_p10(p10)
        emu.log(f"  Telefonos encontrados: {telefonos}")

        # ---- Retorno: SystemRequest -> P3 -> P4 ----
        emu.log("\n=== RETORNO: SystemRequest -> P3 -> P4 ===")
        exito_retorno, msg_retorno = recuperar_a_p4(emu)
        if not exito_retorno:
            emu.log(f"  Advertencia en retorno: {msg_retorno}")
            # La extracción fue exitosa aunque el retorno tuvo problemas.
            # El SessionManager detectará el estado en la siguiente petición.

        if telefonos:
            return {
                "status": "ok",
                "telefonos": telefonos,
                "mensaje": f"Se encontraron {len(telefonos)} telefono(s)"
            }
        else:
            return {
                "status": "ok",
                "telefonos": [],
                "mensaje": "No se encontraron telefonos en la linea Commitment de P10"
            }

    except Exception as e:
        emu.log(f"\nERROR CRITICO en consulta: {e}")
        emu.log(traceback.format_exc())
        emu.guardar_captura_pantalla("EXCEPTION", motivo="CRITICAL_ERROR")
        try:
            recuperar_a_p4(emu)
        except Exception:
            pass
        return {
            "status": "error",
            "telefonos": [],
            "mensaje": str(e)
        }


# ============================================================
# TEST: Búsqueda por cuenta en P4 + PF(7)
# ============================================================

def test_busqueda_cuenta(usuario, password, cuenta):
    emu = S3270()
    if not emu.iniciar():
        print("ERROR: No se pudo conectar")
        return

    try:
        ok, msg = login_y_navegar_menu(emu, usuario, password)
        if not ok:
            emu.log(f"ERROR login: {msg}")
            return

        emu.log("\n=== TEST: BUSQUEDA POR CUENTA ===")

        if not emu.esperar_teclado_listo():
            emu.log("ERROR: Teclado bloqueado en P4")
            return

        # Navegar al campo Cuenta del Suscriptor: Home + 18 Tabs
        emu.cmd("Home()")
        time.sleep(0.1)
        for _ in range(18):
            emu.cmd("Tab()")
            time.sleep(0.05)
        time.sleep(0.2)

        emu.cmd("EraseEOF()")
        time.sleep(0.1)
        emu.cmd(f'String("{cuenta}")')
        time.sleep(0.3)
        emu.log_pantalla("P4_CON_CUENTA")

        emu.log("-> PF(7) (F7=Cuenta) -> P5")
        resp = emu.cmd("PF(7)")
        emu.log(f"  PF(7) resp: {resp.strip()}")
        time.sleep(1.5)

        p = emu.pantalla()
        pantalla = detectar_pantalla(p)
        emu.log(f"  Pantalla tras PF(7): {pantalla}")
        emu.log_pantalla("P5")

        if pantalla != "P5_CONSULTA_SUS":
            lineas = p.split('\n') if p else []
            error_msg = lineas[23].strip() if len(lineas) >= 24 else "Error desconocido en P4"
            emu.log(f"  RESULTADO: ERROR — {error_msg}")
            emu.guardar_captura_pantalla("P4_PF7", motivo="ERROR")
            recuperar_a_p4(emu)
            return

        # ---- P5 -> P6 ----
        emu.log("\n=== P5 -> P6 (PF22) ===")
        emu.cmd("Home()")
        time.sleep(0.3)
        resp = emu.cmd("PF(22)")
        emu.log(f"  PF(22) resp: {resp.strip()}")
        time.sleep(1.0)

        p = emu.pantalla()
        pantalla = detectar_pantalla(p)
        emu.log(f"  Pantalla tras PF(22): {pantalla}")

        if pantalla == "P5_CONSULTA_SUS":
            emu.log("  Enviando Enter para confirmar...")
            emu.cmd("Enter()")
            time.sleep(2.0)
            p = emu.pantalla()
            pantalla = detectar_pantalla(p)
            emu.log(f"  Pantalla tras Enter: {pantalla}")

        emu.log_pantalla("P6")
        if pantalla != "P6_LOG_LLAMADAS":
            emu.log(f"  RESULTADO: ERROR — No se llego a P6 (actual: {pantalla})")
            recuperar_a_p4(emu)
            return

        # ---- P6 -> P7 ----
        emu.log("\n=== P6 -> P7 (PF13) ===")
        emu.esperar_teclado_listo()
        resp = emu.cmd("PF(13)")
        emu.log(f"  PF(13) resp: {resp.strip()}")
        time.sleep(2.0)
        p = emu.pantalla()
        pantalla = detectar_pantalla(p)
        emu.log(f"  Pantalla tras PF(13): {pantalla}")
        emu.log_pantalla("P7")

        if pantalla != "P7_HISTORIA":
            emu.log(f"  RESULTADO: ERROR — No se llego a P7 (actual: {pantalla})")
            recuperar_a_p4(emu)
            return

        # ---- P7 -> P8 ----
        emu.log("\n=== P7 -> P8 (PF16) ===")
        emu.esperar_teclado_listo()
        resp = emu.cmd("PF(16)")
        emu.log(f"  PF(16) resp: {resp.strip()}")
        time.sleep(2.0)
        p = emu.pantalla()
        pantalla = detectar_pantalla(p)
        emu.log(f"  Pantalla tras PF(16): {pantalla}")
        emu.log_pantalla("P8")

        if pantalla != "P8_PQR_LIST":
            emu.log(f"  RESULTADO: ERROR — No se llego a P8 (actual: {pantalla})")
            recuperar_a_p4(emu)
            return

        if not tiene_datos_p8(p):
            emu.log("  RESULTADO: ERROR — En la pantalla PQR Module no se encontraron PQR para continuar con la consulta")
            recuperar_a_p4(emu)
            return

        # ---- P8 -> P9 ----
        emu.log("\n=== P8 -> P9 (seleccion fila 1) ===")
        emu.esperar_teclado_listo()
        emu.cmd("Home()")
        time.sleep(0.1)
        emu.cmd("String(1)")
        time.sleep(0.2)
        emu.log_pantalla("P8_SELECCION")
        resp = emu.cmd("Enter()")
        emu.log(f"  Enter resp: {resp.strip()}")
        time.sleep(2.0)
        p = emu.pantalla()
        pantalla = detectar_pantalla(p)
        emu.log(f"  Pantalla tras Enter P8: {pantalla}")
        emu.log_pantalla("P9")

        if pantalla != "P9_PQR_DETAIL":
            emu.log(f"  RESULTADO: ERROR — No se llego a P9 (actual: {pantalla})")
            recuperar_a_p4(emu)
            return

        if not tiene_datos_p9(p):
            emu.log("  RESULTADO: ERROR — Sin registros en P9")
            recuperar_a_p4(emu)
            return

        # ---- P9 -> P10 ----
        emu.log("\n=== P9 -> P10 (seleccion fila 1) ===")
        emu.esperar_teclado_listo()
        emu.cmd("Home()")
        time.sleep(0.1)
        emu.cmd("String(1)")
        time.sleep(0.2)
        emu.log_pantalla("P9_SELECCION")
        resp = emu.cmd("Enter()")
        emu.log(f"  Enter resp: {resp.strip()}")
        time.sleep(2.0)
        p = emu.pantalla()
        pantalla = detectar_pantalla(p)
        emu.log(f"  Pantalla tras Enter P9: {pantalla}")
        emu.log_pantalla("P10")

        if pantalla != "P10_CALL_MGMT":
            emu.log(f"  RESULTADO: ERROR — No se llego a P10 (actual: {pantalla})")
            recuperar_a_p4(emu)
            return

        # ---- Extracción ----
        emu.log("\n=== P10: EXTRACCION TELEFONOS ===")
        telefonos = extraer_telefonos_p10(p)
        if telefonos:
            emu.log(f"  RESULTADO: OK — Telefonos: {telefonos}")
        else:
            emu.log("  RESULTADO: OK — No se encontraron telefonos en linea Commitment")
        emu.guardar_captura_pantalla("TEST_P10", motivo="TEST")
        recuperar_a_p4(emu)

    finally:
        emu.cerrar()


if __name__ == "__main__":
    test_busqueda_cuenta(
        usuario="C46415750",
        password="Norueg59*/",
        cuenta="34670181"
    )
