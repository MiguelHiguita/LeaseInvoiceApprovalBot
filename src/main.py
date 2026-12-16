# ---IMPORTS-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------

import os
import sys
import time
import logging
from pathlib import Path
from typing import Literal
from typing import Optional
from dataclasses import dataclass

# ---CONFIGURACIONES---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------

if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

DESCARGAR_SAP = True
DESCARGAR_CASE = True
AUTORIZAR_FACTURAS = True
ENVIAR_CORREO = True

MAIL_SUBJECT = "REPORTE DE AUTORIZACIÓN DE FACTURAS – BOT AUTORIZACIÓN FACTURAS"
MAIL_TO = 'user@example.com'
MAIL_TO_SELF = True
MAIL_CC = 'finance-team@example.com; manager@example.com'
MAIL_DETALLE_MAX_FILAS = 15
OUTLOOK_TIMEOUT = 60

BASE_FOLDER_PATH = Path(__file__).resolve().parent.parent
LOGS_FOLDER_PATH = BASE_FOLDER_PATH / "logs"
CASE_INPUT_PATH = BASE_FOLDER_PATH / "input" / "CASE"
SAP_INPUT_PATH = BASE_FOLDER_PATH / "input" / "SAP"
MAPPING_INPUT_PATH = BASE_FOLDER_PATH / "input" / "MAPPING"
OUTPUT_FOLDER_PATH = BASE_FOLDER_PATH / "output"
OUTPUT_HISTORY_PATH = LOGS_FOLDER_PATH / "historico_output"

BROWSER_DATA_PATH = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "BotBrowser" / "navegador"

LOGGER_NAME = "Automatización Autorización Facturas"

config = None
logger = logging.getLogger(LOGGER_NAME)
execution_steps = []
case_http_session = None
cross_summary = {}
authorization = {"estado": None, "mensaje": "", "resultados": []}

BROWSER_PROFILE_MAX_MB = 300
CAPTCHA_TIMEOUT = 5 * 60
ATTACH_MODE = True
HUMAN_INPUT = True
WARM_PROFILE = True
CAPTCHA_DECISION_SECONDS = 30
LOGIN_WITHOUT_DRIVER = True
CAPTCHA_CLICK_METHOD = "os"
RECAPTCHA_ANCHOR_OFFSET = (26, 39)
LOGIN_TIMEOUT = 60
SAP_SCRIPTING_TIMEOUT = 120
SAP_EXPORT_WINDOW_TIMEOUT = 120
FILE_UNLOCK_TIMEOUT = 60
HTTP_TIMEOUT = 120

CASE_BASE_URL = os.getenv('CASE_SYSTEM_URL', 'https://cases.example.com')
CASE_EXPORT_ENDPOINT = "/bpmbandeja/ExportInbox"
CASE_DOWNLOAD_ENDPOINT = "/Common/DownloadExport"
CASE_PROCESO_CAUSACIONES_ID = "00000000-0000-0000-0000-000000000001"
CASE_EXPORT_ESTADO = 7

CASE_BANDEJA_ENDPOINT = "/bpmbandeja/GetInbox"
CASE_CHECKLIST_ENDPOINT = "/bpmbandeja/GetChecklist"
CASE_CHECKLIST_MARCAR_ENDPOINT = "/bpmbandeja/EditChecklistItem"
CASE_CHECKLIST_MARCADO = 3
CASE_APROBAR_ENDPOINT = "/bpmbandeja/ApproveItem"
CASE_DECISION_AUTORIZAR_ID = "00000000-0000-0000-0000-000000000002"
CASE_PAGINA = 500

CASE_COLUMNAS_CRUCE = ["Caso", "Orden_de_compra", "Nit_proveedor", "Nombre_proveedor", "Valor_bruto"]
SAP_COLUMNAS_CRUCE = ["Documento compras", "Clave referencia 1", "Valor de moneda de sociedad"]
MAPPING_HOJA = "2026"
MAPPING_COLUMNAS_CRUCE = ["NIT", "NIT MANDANTE"]
TOLERANCIA_VALOR_CRUCE = 5000

# ---CLASES/FUNCIONES--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------

@dataclass
class ElementLocator:
    by: Literal["id", "xpath", "text", "css"]
    value: str

@dataclass
class InteractionOptions:
    click: bool = False
    click_type: Literal["classic", "actionchains", "javascript"] = "actionchains"
    send_text: Optional[str] = None
    scroll: bool = True
    scroll_type: Literal["actionchains", "js_classic", "js_behaviour", "js_coords"] = "actionchains"
    clear: bool = False
    enter: bool = False
    paste: bool = False
    timeout: int = 30


class ResilientFileHandler(logging.FileHandler):
    '''
    FileHandler para la carpeta de red: si falla la escritura (p. ej. se cae la conexión en una ejecución larga), reabre
    el archivo y reintenta; si vuelve a fallar, escribe la línea en el log local de respaldo y no vuelve a intentar con
    la red durante RETRY_SECONDS (para no frenar el bot esperando timeouts de red). Nunca deja que un error del log
    detenga el bot.
    '''
    RETRY_SECONDS = 60

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.retry_after = 0
        self.fallback_lines = 0
        self.fallback_path = BROWSER_DATA_PATH.parent / "logs_respaldo" / LOGGER_NAME / os.path.basename(self.baseFilename)

    def emit(self, record):
        if time.monotonic() < self.retry_after:
            self.write_fallback(record)
            return
        try:
            super().emit(record)
        except Exception:
            self.handleError(record)

    def handleError(self, record):
        try:
            if self.stream is not None:
                try:
                    self.stream.close()
                except Exception:
                    pass
            self.stream = None
            self.stream = self._open()
            self.stream.write(self.format(record) + self.terminator)
            self.stream.flush()
        except Exception:
            self.stream = None
            self.retry_after = time.monotonic() + self.RETRY_SECONDS
            self.write_fallback(record)

    def write_fallback(self, record):
        try:
            self.fallback_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.fallback_path, "a", encoding="utf-8") as file:
                file.write(self.format(record) + self.terminator)
            self.fallback_lines += 1
        except Exception:
            pass

class UserFilter(logging.Filter):
    def __init__(self):
        import getpass
        super().__init__()
        try:
            self.username = getpass.getuser()
        except Exception:
            self.username = os.environ.get("USERNAME", "system")
    def filter(self, record):
        record.username = self.username
        return True

class TimelineFormatter(logging.Formatter):
    '''
    Formato del log de información: incluye advertencias y errores en una sola línea (sin traceback) para que ese log
    muestre la línea de tiempo completa de la ejecución; el traceback completo queda en el log de errores.
    '''
    def format(self, record):
        exc_info, exc_text, stack_info = record.exc_info, record.exc_text, record.stack_info
        record.exc_info, record.exc_text, record.stack_info = None, None, None
        try:
            text = " ".join(line.strip() for line in super().format(record).splitlines() if line.strip())
        finally:
            record.exc_info, record.exc_text, record.stack_info = exc_info, exc_text, stack_info
        if exc_info and exc_info[0] is not None:
            text += " (traceback en log_errores)"
        return text

class LevelCounter(logging.Handler):
    '''
    Cuenta las advertencias y errores registrados durante la ejecución para el resumen final.
    '''
    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.counts = {}
    def emit(self, record):
        self.counts[record.levelname] = self.counts.get(record.levelname, 0) + 1

class FloatingAlert:
    def __init__(self, window_title="⚠️ Atención requerida", message="Resuelve el CAPTCHA en el navegador y pulsa *Continuar*", position="bottom-left", width=420, height=120):
        import tkinter as tk
        from tkinter import ttk
        self.clicked = False
        self.width = width
        self.height = height
        self.position = position
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title(window_title)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        bg_color = "#fff8e1"
        self.border_color = "#ffa000"
        self.accent_color = "#ff6f00"
        self.frm = tk.Frame(self.root, bg=bg_color, bd=3, relief="solid", highlightbackground=self.border_color)
        self.frm.pack(fill="both", expand=True)
        lbl_title = tk.Label(self.frm, text=window_title, bg=bg_color, fg=self.accent_color, font=("Segoe UI", 14, "bold"), anchor="w")
        lbl_title.pack(fill="x", pady=(4, 0), padx=8)
        lbl_msg = tk.Label(self.frm, text=message, bg=bg_color, fg="#333", font=("Segoe UI", 11), justify="left", wraplength=width - 30)
        lbl_msg.pack(fill="x", padx=8, pady=(4, 6))
        style = ttk.Style()
        style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"), padding=6)
        self._position_window()
        self.root.update_idletasks()

    def _position_window(self):
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        margin = 20
        if self.position == "bottom-right":
            x = screen_w - self.width - margin - 18
            y = screen_h - self.height - margin - 40
        elif self.position == "bottom-left":
            x = margin
            y = screen_h - self.height - margin - 40
        elif self.position == "top-left":
            x = margin
            y = margin
        else:
            x = screen_w - self.width - margin
            y = margin
        self.root.geometry(f"{self.width}x{self.height}+{x}+{y}")

    def close(self):
        try:
            self.root.destroy()
        except Exception:
            pass

    def show(self, timeout=None, until=None):
        """Muestra la alerta y bloquea hasta que el usuario pulse Continuar, `until()` retorne True (p. ej. CAPTCHA ya
        resuelto) o se agote el timeout. Retorna True si se puede continuar."""
        self.root.deiconify()
        self.root.lift()
        self._blink_border(timeout, until)
        return self.clicked

    def _blink_border(self, timeout=None, until=None):
        colors = [self.border_color, self.accent_color]
        deadline = time.monotonic() + timeout if timeout else None
        i = 0
        while True:
            if deadline is not None and time.monotonic() > deadline:
                self.close()
                break
            if until is not None and i % 3 == 0:
                try:
                    if until():
                        self.clicked = True
                        self.close()
                        break
                except Exception:
                    self.close()
                    break
            try:
                self.frm.config(highlightbackground=colors[i % 2])
                self.root.update()
                i += 1
                time.sleep(0.3)
            except Exception:
                break

def clean_old_logs(logs_path, days=30):
    from datetime import datetime
    '''
    Limpia los archivos de las carpetas "execution_info", "execution_errors" y "historico_output" que tienen mas de 30 días
    '''
    now = datetime.now()
    for subfolder in ("execution_info", "execution_errors", "historico_output"):
        folder = os.path.join(logs_path, subfolder)
        if not os.path.isdir(folder):
            continue
        for filename in os.listdir(folder):
            filepath = os.path.join(folder, filename)
            if not os.path.isfile(filepath):
                continue
            try:
                modified_time = datetime.fromtimestamp(os.path.getmtime(filepath))
                age_days = (now - modified_time).days
                if age_days > days:
                    os.remove(filepath)
            except OSError:
                continue

def setup_logging(logs_path, name="app"):
    from datetime import datetime
    '''
    Configuración del logger
        -Crea los directorios donde se guardarán los logs
        -Limpia logs que tengan más de 30 días en la carpeta
        -log_info: línea de tiempo completa de la ejecución (todos los niveles, errores en una línea)
        -log_errores: solo errores, con traceback completo
        -Aplica formato personalizado a los logs con información útil
        -Configura todos los logs para también aparecer en la consola
        -Cuenta advertencias y errores para el resumen final
        -Si falla la escritura en la carpeta de red, reintenta y usa un log local de respaldo (ResilientFileHandler)
    '''
    logging.raiseExceptions = False
    LOG_DIR_INFO = os.path.join(logs_path, "execution_info")
    LOG_DIR_ERROR = os.path.join(logs_path, "execution_errors")
    os.makedirs(LOG_DIR_INFO, exist_ok=True)
    os.makedirs(LOG_DIR_ERROR, exist_ok=True)
    clean_old_logs(logs_path, days=30)
    timestamp = datetime.now().strftime("%d_%m_%Y_%H_%M_%S")
    logger = logging.getLogger(name)
    logger.propagate = False
    logger.setLevel(logging.INFO)
    if logger.hasHandlers():
        logger.handlers.clear()
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | USER = %(username)s | SYS = %(name)s | MOD = %(module)s | FUNC = %(funcName)s | LN = %(lineno)d | MSG = %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )
    user_filter = UserFilter()
    info_handler = ResilientFileHandler(
        os.path.join(LOG_DIR_INFO, f"log_info_{timestamp}.log"),
        encoding="utf-8"
    )
    info_handler.setLevel(logging.INFO)
    info_handler.setFormatter(TimelineFormatter(formatter._fmt, datefmt=formatter.datefmt))
    info_handler.addFilter(user_filter)
    error_handler = ResilientFileHandler(
        os.path.join(LOG_DIR_ERROR, f"log_errores_{timestamp}.log"),
        encoding="utf-8",
        delay=True
    )
    error_handler.setLevel(logging.ERROR)
    error_handler.setFormatter(formatter)
    error_handler.addFilter(user_filter)
    logger.addHandler(info_handler)
    logger.addHandler(error_handler)
    logger.addHandler(LevelCounter())
    if sys.stdout is not None:
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(formatter)
        console_handler.addFilter(user_filter)
        logger.addHandler(console_handler)
    return logger

def init_logger():
    '''
    Inicializa el logger global, en caso de error al configurar el logger, usa la configuración basica o de respaldo
    '''
    global logger
    try:
        logger = setup_logging(LOGS_FOLDER_PATH, name=LOGGER_NAME)
    except Exception as e:
        print(f"Ocurrió un error al inicializar el logger: {e}")
        fallback_path = BROWSER_DATA_PATH.parent / "logs_respaldo" / LOGGER_NAME
        try:
            logger = setup_logging(fallback_path, name=LOGGER_NAME)
            logger.warning(f"No fue posible escribir los logs en '{LOGS_FOLDER_PATH}' ({e}); se usan los logs de respaldo en: {fallback_path}")
        except Exception as e_respaldo:
            logging.basicConfig(level=logging.INFO)
            logger = logging.getLogger("fallback")
            logger.warning(f"Usando logger de respaldo (consola únicamente): {e} | {e_respaldo}")
    def log_uncaught_exception(exc_type, exc_value, exc_traceback):
        logger.critical("Excepción no controlada: la ejecución terminó de forma inesperada.", exc_info=(exc_type, exc_value, exc_traceback))
    sys.excepthook = log_uncaught_exception
    return logger

def start_execution():
    from datetime import datetime
    '''
    Registra y devuelve la hora a la que inicia el flujo
    '''
    import platform
    start_date = datetime.now()
    logger.info(f"Inicio de la ejecución: {start_date.strftime('%d/%m/%Y %I:%M %p')}")
    logger.info(f"Script: {Path(__file__).resolve()} | Equipo: {platform.node()} | Python {platform.python_version()} | PID {os.getpid()}")
    flags = ', '.join(f'{name}={value}' for name, value in globals().items() if name.isupper() and isinstance(value, bool))
    if flags:
        logger.info(f"Configuración: {flags}")
    return start_date

def format_elapsed(seconds):
    m, s = divmod(int(seconds), 60)
    return f"{m // 60:02}:{m % 60:02}:{s:02}"

def log_step(step_name):
    '''
    Decorador para los pasos del flujo principal: registra inicio, fin, duración y resultado (OK / FALLÓ) de cada paso
    y lo agrega al resumen de la ejecución. Un paso FALLA si retorna False / None o si lanza una excepción.
    '''
    import functools
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            logger.info(f"========== INICIO PASO: {step_name} ==========", stacklevel=2)
            begin = time.monotonic()
            status = "FALLÓ"
            try:
                result = func(*args, **kwargs)
                status = "OK" if result is not None and result is not False else "FALLÓ"
                return result
            except Exception as e:
                status = f"FALLÓ ({type(e).__name__}: {e})"
                raise
            finally:
                elapsed = format_elapsed(time.monotonic() - begin)
                execution_steps.append((step_name, status, elapsed))
                if status == "OK":
                    logger.info(f"========== FIN PASO: {step_name} | {status} | {elapsed} ==========", stacklevel=2)
                else:
                    logger.error(f"========== FIN PASO: {step_name} | {status} | {elapsed} ==========", stacklevel=2)
        return wrapper
    return decorator

def skip_step(step_name, reason, is_error=False):
    '''
    Registra en el log y en el resumen un paso que no se ejecutó: OMITIDO si su bandera está desactivada,
    NO EJECUTADO (error) si estaba activo pero le faltó un insumo.
    '''
    if is_error:
        execution_steps.append((step_name, f"NO EJECUTADO ({reason})", "-"))
        logger.error(f"========== PASO NO EJECUTADO: {step_name} | {reason} ==========", stacklevel=2)
    else:
        execution_steps.append((step_name, f"OMITIDO ({reason})", "-"))
        logger.info(f"========== PASO OMITIDO: {step_name} | {reason} ==========", stacklevel=2)

@log_step("Carga de credenciales")
def load_credentials():
    '''
    Obtiene las credenciales de las variables de entorno y levanta un error si llega a faltar alguna credencial.
    '''
    data = {"BOT": {
        "CASE": {"USER": os.getenv("CASE_USER"), "PASSWORD": os.getenv("CASE_PASSWORD")},
        "SAP": {"USER": os.getenv("SAP_USER"), "PASSWORD": os.getenv("SAP_PASSWORD")},
    }}
    faltantes = [
        f"{sistema}_{campo}"
        for sistema in ("CASE", "SAP")
        for campo in ("USER", "PASSWORD")
        if not data["BOT"][sistema][campo]
    ]
    if faltantes:
        raise KeyError(f"Faltan variables de entorno: {', '.join(faltantes)}")
    return data

def clean_folder(folder_path):
    '''
    Crea la carpeta de la ruta proporcionada si no existe, si detecta archivos en la carpeta los elimina todos.
    '''
    try:
        os.makedirs(folder_path, exist_ok=True)
        files = [file for file in os.listdir(folder_path) if os.path.isfile(os.path.join(folder_path, file))]
        if files:
            logger.info(f"Limpiando carpeta {folder_path}: {len(files)} archivo(s) anterior(es) {files}")
            for file in files:
                try:
                    os.remove(os.path.join(folder_path, file))
                except OSError as e:
                    logger.warning(f"No se pudo eliminar '{file}' (¿está abierto?): {e}")
        else:
            logger.info(f"La carpeta {folder_path} ya estaba vacía.")
    except Exception as e:
        logger.error(f"Ocurrió un error al limpiar la carpeta {folder_path}:\n\n {str(e)} \n\n", exc_info=True)

def archive_output():
    '''
    Deja vacía la carpeta output al iniciar la ejecución: mueve los archivos anteriores a logs/.../historico_output, donde
    clean_old_logs borra los que tienen más de 30 días. Los "~$..." que crea Excel mientras un archivo está abierto se dejan.
    '''
    import shutil
    try:
        os.makedirs(OUTPUT_FOLDER_PATH, exist_ok=True)
        os.makedirs(OUTPUT_HISTORY_PATH, exist_ok=True)
        files = [file for file in os.listdir(OUTPUT_FOLDER_PATH) if os.path.isfile(os.path.join(OUTPUT_FOLDER_PATH, file)) and not file.startswith("~$")]
        moved = 0
        for file in files:
            try:
                shutil.move(os.path.join(OUTPUT_FOLDER_PATH, file), os.path.join(OUTPUT_HISTORY_PATH, file))
                moved += 1
            except OSError as e:
                logger.warning(f"No se pudo mover '{file}' al histórico (¿está abierto?): {e}")
        logger.info(f"Carpeta output limpia: {moved} archivo(s) movido(s) a {OUTPUT_HISTORY_PATH}")
    except Exception as e:
        logger.error(f"Ocurrió un error al mover los archivos de output al histórico:\n\n {str(e)} \n\n", exc_info=True)

def find_chrome():
    """
    Ubica chrome.exe buscandolo en el registro de windows y en la carpeta PROGRAMFILES, Devuelve la ubicación y la versión.
    """
    import winreg
    import win32api
    candidates = []
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe") as key:
                candidates.append(os.path.expandvars(winreg.QueryValue(key, None).strip('"')))
        except OSError:
            pass
    for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA")):
        if base:
            candidates.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
    for path in candidates:
        if os.path.isfile(path):
            info = win32api.GetFileVersionInfo(path, "\\")
            ms, ls = info["FileVersionMS"], info["FileVersionLS"]
            return path, f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
    raise FileNotFoundError("No se encontró Google Chrome instalado en este PC.")

def _download(url, timeout=60):
    """descarga un JSON público de Google ("Chrome for Testing") que dice dónde se descarga cada versión de Chrome y de chromedriver."""
    import ssl
    import urllib.error
    import urllib.request
    relaxed = ssl.create_default_context()
    relaxed.verify_flags &= ~ssl.VERIFY_X509_STRICT
    contexts = (ssl.create_default_context(), relaxed)
    for i, context in enumerate(contexts):
        try:
            with urllib.request.urlopen(url, context=context, timeout=timeout) as response:
                return response.read()
        except urllib.error.URLError as e:
            if not isinstance(e.reason, ssl.SSLCertVerificationError) or i == len(contexts) - 1:
                raise

def get_chromedriver(major, force=False):
    """
    Obtiene el chromedriver de acuerdo a la version (major) dada, si no lo encuentra, 
    lo descarga junto con su patcher (clase de undetected_chromedriver (uc) que modifica el ejecutable para que las páginas web lo detecten menos.)
    y además limpia las carpetas de versiones anteriores del chromedriver
    """
    import io
    import json
    import shutil
    import zipfile
    from undetected_chromedriver.patcher import Patcher

    CHROME_FOR_TESTING_URL = "https://googlechromelabs.github.io/chrome-for-testing/latest-versions-per-milestone-with-downloads.json"

    drivers_dir = BROWSER_DATA_PATH / "drivers"
    target = drivers_dir / str(major) / "chromedriver.exe"
    if target.is_file() and not force:
        return target
    drivers_dir.mkdir(parents=True, exist_ok=True)
    logger.info(f"Descargando chromedriver para Chrome {major} (solo ocurre cuando Chrome se actualiza)...")
    milestone = json.loads(_download(CHROME_FOR_TESTING_URL))["milestones"][str(major)]
    url = next(d["url"] for d in milestone["downloads"]["chromedriver"] if d["platform"] == "win32")
    with zipfile.ZipFile(io.BytesIO(_download(url))) as package:
        data = package.read(next(n for n in package.namelist() if n.endswith("chromedriver.exe")))
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_exe = target.with_name("chromedriver_tmp.exe")
    temp_exe.write_bytes(data)
    patcher = Patcher(executable_path=str(temp_exe), version_main=major)
    patcher.auto()
    if not patcher.is_binary_patched(str(temp_exe)):
        with open(temp_exe, "ab") as file:
            file.write(b"undetected chromedriver")
        logger.warning("uc no encontró qué parchear en este chromedriver; se usará sin parche.")
    os.replace(temp_exe, target)
    for old in drivers_dir.iterdir():
        if old.is_dir() and old.name != str(major):
            shutil.rmtree(old, ignore_errors=True)
    logger.info(f"chromedriver {major} listo en: {target}")
    return target

def _kill_profile_orphans(profile):
    """
    Cierra un Chrome que haya quedado abierto con este perfil (p. ej. de un script que murió antes de cerrarlo).
    """
    import psutil
    target = os.path.normcase(str(profile))
    orphans = []
    for proc in psutil.process_iter(["name", "cmdline"]):
        try:
            if (proc.info["name"] or "").lower() != "chrome.exe":
                continue
            for arg in proc.info["cmdline"] or []:
                if arg.startswith("--user-data-dir=") and os.path.normcase(arg.split("=", 1)[1].strip('"')) == target:
                    orphans.append(proc)
                    break
        except psutil.Error:
            continue
    for proc in orphans:
        try:
            proc.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(orphans, timeout=10)
    if orphans:
        logger.warning(f"Se cerraron {len(orphans)} procesos de Chrome huérfanos del perfil {profile.name}.")

def _merge_dict(base, extra):
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge_dict(base[key], value)
        else:
            base[key] = value
    return base


def _write_preferences(profile):
    import json
    """Fija las mismas preferencias en todos los PC y guarda el archivo en ASCII puro: uc lo relee como latin-1 en cada
    arranque, y en un perfil reutilizado cualquier tilde/ñ (p. ej. en una ruta) se corrompería más en cada ejecución."""
    prefs_path = profile / "Default" / "Preferences"
    prefs = {}
    if prefs_path.is_file():
        try:
            prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError):
            logger.warning(f"Preferencias del perfil {profile.name} dañadas; se regeneran.")
    downloads = str(Path.home() / "Downloads")
    os.makedirs(downloads, exist_ok=True)
    _merge_dict(prefs, {
        "download": {"default_directory": downloads, "prompt_for_download": False, "directory_upgrade": True},
        "savefile": {"default_directory": downloads},
        "credentials_enable_service": False,
        "autofill": {"profile_enabled": False, "credit_card_enabled": False},
        "translate": {"enabled": False},
        "profile": {
            "exited_cleanly": True,
            "password_manager_enabled": False,
            "password_manager_leak_detection": False,
            "default_content_setting_values": {"automatic_downloads": 1, "notifications": 2},
        },
    })
    prefs_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = prefs_path.with_name("Preferences.tmp")
    temp_path.write_text(json.dumps(prefs, ensure_ascii=True), encoding="ascii")
    os.replace(temp_path, prefs_path)

def _prepare_profile(profile):
    '''
    Elimina todos los archivos innecesarios del perfil que crecen con el uso, si perfil aun asi supera los el máximo de MB, 
    reinicia por completo el perfil, además configura las preferencias del navegador
    '''
    """Deja el perfil siempre en el mismo punto de partida y con tamaño acotado. Retorna su tamaño en MB."""
    import shutil

    BROWSER_PRUNE_ROOT = (
        "ShaderCache", "GrShaderCache", "GraphiteDawnCache", "GPUPersistentCache", "Crashpad", "BrowserMetrics",
        "CrashpadMetrics", "optimization_guide_model_store", "OptGuideOnDevice", "screen_ai", "component_crx_cache",
        "extensions_crx_cache", "Webstore Downloads", "segmentation_platform", "SwReporter", "Snapshots"
    )

    BROWSER_PRUNE_DEFAULT = (
        "Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache", "DawnCache",
        "Service Worker", "Sessions", "Session Storage", "History", "Visited Links", "Top Sites",
        "Favicons", "Shortcuts", "Network Action Predictor", "blob_storage", "Download Service",
        "optimization_guide", "Feature Engagement Tracker", "Segmentation Platform", "shared_proto_db",
        "commerce_subscription_db", "discounts_db", "parcel_tracking_db", "chrome_cart_db",
        "Site Characteristics Database", "BudgetDatabase", "heavy_ad_intervention_opt_out", "GCM Store"
    )

    try:
        (profile / "lockfile").unlink(missing_ok=True)
    except PermissionError:
        _kill_profile_orphans(profile)
    for base, prefixes in ((profile, BROWSER_PRUNE_ROOT), (profile / "Default", BROWSER_PRUNE_DEFAULT)):
        if not base.is_dir():
            continue
        for item in base.iterdir():
            if item.name.startswith(prefixes) or item.suffix == ".pma":
                try:
                    if item.is_dir():
                        shutil.rmtree(item)
                    else:
                        item.unlink()
                except OSError as e:
                    logger.warning(f"No se pudo limpiar {item}: {e}")
    size_mb = sum(f.stat().st_size for f in profile.rglob("*") if f.is_file()) / 2**20 if profile.is_dir() else 0
    _prepare_profile.was_reset = False
    if size_mb > BROWSER_PROFILE_MAX_MB:
        if WARM_PROFILE:
            logger.warning(f"El perfil {profile.name} ocupa {size_mb:.0f} MB (límite {BROWSER_PROFILE_MAX_MB} MB); se conserva para mantener las cookies de Google.")
        else:
            logger.warning(f"El perfil {profile.name} ocupa {size_mb:.0f} MB (límite {BROWSER_PROFILE_MAX_MB} MB); se reinicia.")
            shutil.rmtree(profile, ignore_errors=True)
            size_mb = 0
            _prepare_profile.was_reset = True
    _write_preferences(profile)
    return size_mb

BROWSER_ARGS = (
    "--lang=es-CO",
    "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
    "--disable-features=CalculateNativeWinOcclusion,IntensiveWakeUpThrottling,OptimizationGuideModelDownloading,OptimizationHintsFetching,OptimizationTargetPrediction,OptimizationHints",
    "--disable-component-update",
    "--disable-extensions",
    "--disable-default-apps",
    "--disk-cache-size=52428800",
    "--hide-crash-restore-bubble",
)

def _launch_browser(chrome_path, major, driver_path, profile, zoom_percentage):
    import undetected_chromedriver as uc

    options = uc.ChromeOptions()
    for arg in BROWSER_ARGS:
        options.add_argument(arg)
    options.add_argument(f"--force-device-scale-factor={zoom_percentage / 100.0}")
    options.add_argument("about:blank")
    return uc.Chrome(
        options=options, user_data_dir=str(profile), driver_executable_path=str(driver_path),
        browser_executable_path=chrome_path, version_main=major
    )

def _free_port():
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]

def _launch_plain_chrome(chrome_path, profile, port, zoom_percentage, start_url="about:blank", minimal_args=False):
    import subprocess
    if minimal_args:
        args = [
            chrome_path,
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            start_url,
        ]
    else:
        args = [
            chrome_path,
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            *BROWSER_ARGS,
            f"--force-device-scale-factor={zoom_percentage / 100.0}",
            start_url,
        ]
    return subprocess.Popen(args, close_fds=True)

def _connect_driver(driver_path, port, process):
    import time
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.chrome.service import Service
    options = Options()
    options.add_experimental_option("debuggerAddress", f"127.0.0.1:{port}")
    deadline = time.time() + 30
    last_error = None
    while time.time() < deadline:
        try:
            driver = webdriver.Chrome(service=Service(str(driver_path)), options=options)
            driver.browser_pid = process.pid
            return driver
        except Exception as e:
            last_error = e
            time.sleep(1)
    raise RuntimeError(f"No fue posible conectar con el navegador en el puerto {port}: {last_error}")

def _attach_driver(chrome_path, driver_path, profile, zoom_percentage):
    _kill_profile_orphans(profile)
    port = _free_port()
    process = _launch_plain_chrome(chrome_path, profile, port, zoom_percentage)
    try:
        return _connect_driver(driver_path, port, process)
    except RuntimeError:
        try:
            process.terminate()
        except Exception:
            pass
        _kill_profile_orphans(profile)
        raise

def _kill_on_close_job(*pids):
    """Agrupa Chrome y chromedriver en un 'job' de Windows: si el script muere (error, Ctrl+C, cierran la consola),
    Windows los cierra también y no quedan navegadores huérfanos consumiendo memoria ni bloqueando el perfil."""
    import win32api
    import win32con
    import win32job
    job = win32job.CreateJobObject(None, "")
    info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
    for pid in pids:
        try:
            handle = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, pid)
            try:
                win32job.AssignProcessToJobObject(job, handle)
            finally:
                handle.Close()
        except Exception as e:
            logger.warning(f"No se pudo asociar el proceso {pid} al job del navegador: {e}")
    return job

def close_driver(driver):
    """Cierra Chrome de forma ordenada (así guarda en disco las cookies del CAPTCHA) y libera el perfil."""
    import psutil
    if driver is None:
        return
    processes = []
    try:
        browser = psutil.Process(driver.browser_pid)
        processes = [browser] + browser.children(recursive=True)
    except Exception:
        pass
    try:
        driver.execute_cdp_cmd("Browser.close", {})
    except Exception:
        pass
    _, alive = psutil.wait_procs(processes, timeout=10)
    driver.browser_pid = None
    try:
        driver.quit()
    except Exception as e:
        logger.warning(f"Error al cerrar el driver: {e}")
    if alive:
        logger.warning(f"{len(alive)} proceso(s) de Chrome no cerraron en 10s; se fuerza su cierre.")
    for proc in alive:
        try:
            proc.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(alive, timeout=5)
    job = getattr(driver, "_bot_job", None)
    if job is not None:
        import win32job
        try:
            win32job.TerminateJobObject(job, 0)
        except Exception:
            pass
        job.Close()
        driver._bot_job = None
    logger.info("Navegador cerrado.")

def open_driver(url, zoom_percentage=80):
    import shutil
    import selenium
    import undetected_chromedriver as uc
    '''
    Inicializa el driver de chrome
    '''
    driver = None
    try:
        logger.info(f"Iniciando navegador...")
        chrome_path, chrome_version = find_chrome()
        major = int(chrome_version.split(".")[0])
        driver_path = get_chromedriver(major)
        profile = BROWSER_DATA_PATH / "perfil"

        mode = "uc"
        profile_reset = False
        if ATTACH_MODE:
            try:
                size_mb = _prepare_profile(profile)
                profile_reset = profile_reset or _prepare_profile.was_reset
                driver = _attach_driver(chrome_path, driver_path, profile, zoom_percentage)
                mode = "attach"
            except Exception as e:
                logger.warning(f"No fue posible abrir Chrome en modo attach, se usa el modo uc: {str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__}")
                driver = None
        if driver is None:
            for attempt in range(1, 4):
                size_mb = _prepare_profile(profile)
                profile_reset = profile_reset or _prepare_profile.was_reset
                try:
                    driver = _launch_browser(chrome_path, major, driver_path, profile, zoom_percentage)
                    break
                except Exception as e:
                    if attempt == 3:
                        raise
                    logger.warning(f"Chrome no arrancó (intento {attempt}/3): {str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__}")
                    _kill_profile_orphans(profile)
                    if "only supports chrome version" in str(e).lower():
                        driver_path = get_chromedriver(major, force=True)
                    elif attempt == 2:
                        logger.warning(f"Se reinicia el perfil {profile.name} por posible daño.")
                        shutil.rmtree(profile, ignore_errors=True)
                        profile_reset = True
        driver._bot_job = _kill_on_close_job(driver.browser_pid, driver.service.process.pid)
        logger.info(f"Navegador listo | Chrome {chrome_version} | {chrome_path} | perfil {profile.name} ({size_mb:.0f} MB) | modo {mode} | uc {uc.__version__} | selenium {selenium.__version__}")
        for handle in driver.window_handles:
            if handle != driver.current_window_handle:
                driver.switch_to.window(handle)
                driver.close()
        driver.switch_to.window(driver.window_handles[0])
        driver.maximize_window()
        logger.info(f"Abriendo: {url}")
        driver.get(url)
        try:
            webdriver_flag = driver.execute_script("return navigator.webdriver")
        except Exception:
            webdriver_flag = None
        driver._bot_launch_info = {
            "mode": mode, "chrome": chrome_version, "profile_mb": size_mb,
            "profile_reset": profile_reset, "webdriver": webdriver_flag,
        }
        logger.info(f"Navegador en modo {mode} | webdriver {webdriver_flag}")
        return driver
    except Exception as e:
        logger.error(f"Ocurrió un error al iniciar el navegador:\n\n {str(e)} \n\n", exc_info=True)
        if driver is not None:
            close_driver(driver)

def _xpath_literal(value):
    """Escapa un texto para usarlo dentro de una expresión XPath (evita que comillas rompan/alteren el selector)."""
    if "'" not in value:
        return f"'{value}'"
    if '"' not in value:
        return f'"{value}"'
    parts = value.split("'")
    return "concat(" + ", \"'\", ".join(f"'{p}'" for p in parts) + ")"

def find_element(driver, locator: ElementLocator):
    '''
    Encuentra un elemento dentro del un driver usando un selector de cualquiera de los siguientes tipos: [ID, XPATH, CSS_SELECTOR]
    '''
    from selenium.webdriver.common.by import By
    if locator.by == "text":
        final_locator = (By.XPATH, f"//*[contains(text(), {_xpath_literal(locator.value)})]")
    else:
        by_map = {"id": By.ID, "xpath": By.XPATH, "css": By.CSS_SELECTOR}
        final_locator = (by_map[locator.by], locator.value)
    return driver.find_element(*final_locator)

def interact_with_element(driver, locator: ElementLocator, options: Optional[InteractionOptions] = None):
    from selenium.webdriver.common.keys import Keys
    from selenium.webdriver.common.action_chains import ActionChains
    from selenium.common.exceptions import WebDriverException, NoSuchWindowException, InvalidSessionIdException
    if driver is None:
        raise RuntimeError("El navegador no está disponible (driver = None).")
    options = options or InteractionOptions()
    deadline = time.monotonic() + options.timeout
    attempt = 0
    last_error = None
    while True:
        attempt += 1
        try:
            element = find_element(driver, locator)
            if options.scroll:
                if options.scroll_type == "actionchains":
                    ActionChains(driver).move_to_element(element).perform()
                elif options.scroll_type == "js_classic":
                    driver.execute_script("arguments[0].scrollIntoView(true);", element)
                elif options.scroll_type == "js_behaviour":
                    driver.execute_script("arguments[0].scrollIntoView({behavior: 'auto', block: 'center', inline: 'nearest'});", element)
                elif options.scroll_type == "js_coords":
                    y = element.location['y']
                    driver.execute_script("window.scrollTo(0, arguments[0]);", y - 200)
            if options.click:
                if options.click_type == "classic":
                    element.click()
                elif options.click_type == "actionchains":
                    ActionChains(driver).click(element).perform()
                elif options.click_type == "javascript":
                    driver.execute_script("arguments[0].click();", element)
            if options.paste:
                ActionChains(driver).click(element).key_down(Keys.CONTROL).send_keys('v').key_up(Keys.CONTROL).perform()
            if options.clear:
                element.clear()
            if options.send_text:
                element.send_keys(options.send_text)
            if options.enter:
                element.send_keys(Keys.RETURN)
            return element
        except (NoSuchWindowException, InvalidSessionIdException):
            # El navegador fue cerrado: no tiene sentido seguir reintentando
            raise
        except WebDriverException as e:
            last_error = e
        if time.monotonic() >= deadline:
            raise TimeoutError(f"No fue posible interactuar con el elemento '{locator.value}' después de {attempt} intentos ({options.timeout}s).") from last_error
        if attempt == 1 or attempt % 10 == 0:
            print(f"reintentando... {locator.value}...")
        time.sleep(0.5)

CAPTCHA_STATE_JS = """
const solved = Array.from(document.querySelectorAll('textarea[name="g-recaptcha-response"]')).some(t => t.value.length > 0);
if (solved) return 'solved';
const challenge = Array.from(document.querySelectorAll('iframe[src*="recaptcha"][src*="bframe"]'))
    .some(f => getComputedStyle(f).visibility === 'visible' && f.getBoundingClientRect().height > 0);
return challenge ? 'challenge' : 'pending';
"""

def captcha_state(driver):
    """'solved' si Google ya validó el CAPTCHA, 'challenge' si está mostrando el reto de imágenes, 'pending' si aún no decide."""
    from selenium.common.exceptions import WebDriverException, NoSuchWindowException, InvalidSessionIdException

    try:
        return driver.execute_script(CAPTCHA_STATE_JS)
    except (NoSuchWindowException, InvalidSessionIdException):
        raise
    except WebDriverException:
        return "pending"


def _human_type(driver, element, text):
    import time
    import random
    from selenium.webdriver.common.action_chains import ActionChains
    ActionChains(driver).click(element).perform()
    if element.get_attribute("value"):
        element.clear()
    for char in text:
        element.send_keys(char)
        time.sleep(random.uniform(0.06, 0.18))
        if random.random() < 0.08:
            time.sleep(random.uniform(0.3, 0.7))
    driver._bot_last_field = element

def _fill_login_field(driver, locator: ElementLocator, text):
    import time
    import random
    if not HUMAN_INPUT:
        interact_with_element(driver, locator, InteractionOptions(send_text=text))
        return
    element = interact_with_element(driver, locator)
    _human_type(driver, element, text)
    time.sleep(random.uniform(0.4, 1.0))

def _bezier_points(origin, target, view_w, view_h):
    import random
    def clamp(x, y):
        return int(round(min(max(x, 1), view_w - 1))), int(round(min(max(y, 1), view_h - 1)))
    dx, dy = target[0] - origin[0], target[1] - origin[1]
    c1 = (origin[0] + dx * random.uniform(0.15, 0.4) + random.uniform(-0.2, 0.2) * abs(dy), origin[1] + dy * random.uniform(0.0, 0.3) + random.uniform(-0.2, 0.2) * abs(dx))
    c2 = (origin[0] + dx * random.uniform(0.6, 0.9) + random.uniform(-0.1, 0.1) * abs(dy), origin[1] + dy * random.uniform(0.7, 1.0) + random.uniform(-0.1, 0.1) * abs(dx))
    steps = random.randint(25, 40)
    points = []
    for i in range(1, steps + 1):
        u = i / steps
        t = u * u * (3 - 2 * u)
        mt = 1 - t
        x = mt**3 * origin[0] + 3 * mt**2 * t * c1[0] + 3 * mt * t**2 * c2[0] + t**3 * target[0]
        y = mt**3 * origin[1] + 3 * mt**2 * t * c1[1] + 3 * mt * t**2 * c2[1] + t**3 * target[1]
        point = clamp(x, y)
        if i == steps:
            point = clamp(*target)
        points.append(point)
    return points

def _human_move_and_click(driver, iframe_element):
    import time
    import random
    from selenium.webdriver.common.actions.action_builder import ActionBuilder
    driver.switch_to.default_content()
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", iframe_element)
    time.sleep(random.uniform(0.2, 0.5))
    frame_left, frame_top = driver.execute_script("const r = arguments[0].getBoundingClientRect(); return [r.left, r.top];", iframe_element)
    view_w, view_h = driver.execute_script("return [window.innerWidth, window.innerHeight];")
    origin = None
    last_field = getattr(driver, "_bot_last_field", None)
    if last_field is not None:
        try:
            origin = driver.execute_script("const r = arguments[0].getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2];", last_field)
        except Exception:
            origin = None
    if origin is None:
        origin = [random.uniform(0.1, 0.9) * view_w, random.uniform(0.05, 0.5) * view_h]
    try:
        driver.switch_to.frame(iframe_element)
        anchor = interact_with_element(driver, ElementLocator("id", "recaptcha-anchor"), InteractionOptions(scroll=False))
        anchor_x, anchor_y = driver.execute_script("const r = arguments[0].getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2];", anchor)
    finally:
        driver.switch_to.default_content()
    target = (frame_left + anchor_x + random.uniform(-4, 4), frame_top + anchor_y + random.uniform(-4, 4))
    points = _bezier_points(origin, target, view_w, view_h)
    for point in points:
        builder = ActionBuilder(driver, duration=random.randint(8, 25))
        builder.pointer_action.move_to_location(*point)
        builder.perform()
    time.sleep(random.uniform(0.15, 0.45))
    builder = ActionBuilder(driver)
    builder.pointer_action.pointer_down()
    builder.perform()
    time.sleep(random.uniform(0.06, 0.14))
    builder = ActionBuilder(driver)
    builder.pointer_action.pointer_up()
    builder.perform()
    return points[-1]

def _captcha_result_line(driver, result, final, decision_s, user_s, entry="directa"):
    info = getattr(driver, "_bot_launch_info", None) or {}
    webdriver_flag = info.get("webdriver")
    profile_mb = info.get("profile_mb")
    profile_reset = info.get("profile_reset")
    return (
        f"CAPTCHA_RESULT | resultado={result} | final={final} | decision_s={decision_s:.1f} | "
        f"usuario_s={'-' if user_s is None else f'{user_s:.1f}'} | modo={info.get('mode', '?')} | entrada={entry} | "
        f"teclado={info.get('keyboard', '-')} | anchor={info.get('anchor', '-')} | "
        f"webdriver={'?' if webdriver_flag is None else str(bool(webdriver_flag)).lower()} | "
        f"chrome={info.get('chrome', '?')} | perfil_mb={'?' if profile_mb is None else f'{profile_mb:.0f}'} | "
        f"perfil_reiniciado={'?' if profile_reset is None else ('si' if profile_reset else 'no')} | "
        f"equipo={os.environ.get('COMPUTERNAME', '?')} | bot=autorizacion_facturas"
    )

def _captcha_decision_line(driver, result, decision_s, entry):
    info = getattr(driver, "_bot_launch_info", None) or {}
    profile_mb = info.get("profile_mb")
    profile_reset = info.get("profile_reset")
    return (
        f"CAPTCHA_DECISION | resultado={result} | decision_s={decision_s:.1f} | modo={info.get('mode', '?')} | entrada={entry} | "
        f"teclado={info.get('keyboard', '-')} | anchor={info.get('anchor', '-')} | "
        f"chrome={info.get('chrome', '?')} | perfil_mb={'?' if profile_mb is None else f'{profile_mb:.0f}'} | "
        f"perfil_reiniciado={'?' if profile_reset is None else ('si' if profile_reset else 'no')} | "
        f"equipo={os.environ.get('COMPUTERNAME', '?')} | bot=autorizacion_facturas"
    )

def _cdp_targets(port):
    import json
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))

def _xpath_expression(xpath):
    import json
    return f"document.evaluate({json.dumps(xpath)}, document, null, 9, null).singleNodeValue"

CDP_KEY_CODES = {
    0x02: "Digit1", 0x03: "Digit2", 0x04: "Digit3", 0x05: "Digit4", 0x06: "Digit5", 0x07: "Digit6", 0x08: "Digit7",
    0x09: "Digit8", 0x0A: "Digit9", 0x0B: "Digit0", 0x0C: "Minus", 0x0D: "Equal",
    0x10: "KeyQ", 0x11: "KeyW", 0x12: "KeyE", 0x13: "KeyR", 0x14: "KeyT", 0x15: "KeyY", 0x16: "KeyU", 0x17: "KeyI",
    0x18: "KeyO", 0x19: "KeyP", 0x1A: "BracketLeft", 0x1B: "BracketRight",
    0x1E: "KeyA", 0x1F: "KeyS", 0x20: "KeyD", 0x21: "KeyF", 0x22: "KeyG", 0x23: "KeyH", 0x24: "KeyJ", 0x25: "KeyK",
    0x26: "KeyL", 0x27: "Semicolon", 0x28: "Quote", 0x29: "Backquote", 0x2B: "Backslash",
    0x2C: "KeyZ", 0x2D: "KeyX", 0x2E: "KeyC", 0x2F: "KeyV", 0x30: "KeyB", 0x31: "KeyN", 0x32: "KeyM",
    0x33: "Comma", 0x34: "Period", 0x35: "Slash", 0x39: "Space", 0x56: "IntlBackslash",
}

def _key_fields(char):
    import win32api
    result = win32api.VkKeyScan(char)
    if result == -1:
        return None
    vk = result & 0xFF
    state = (result >> 8) & 0xFF
    code = CDP_KEY_CODES.get(win32api.MapVirtualKey(vk, 0))
    if vk == 0xFF or code is None or state & 6:
        return None
    return {"vk": vk, "code": code, "shift": bool(state & 1)}

class CdpSession:
    def __init__(self, ws_url, pid=None):
        import websocket
        self.ws = websocket.create_connection(ws_url, timeout=15, suppress_origin=True, http_no_proxy=["127.0.0.1", "localhost"])
        self.call_id = 0
        self.context_id = None
        self.pid = pid
        self.last_point = None
        self.keyboard = "cdp_completo"

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass

    def send(self, method, params=None):
        import json
        self.call_id += 1
        call_id = self.call_id
        self.ws.send(json.dumps({"id": call_id, "method": method, "params": params or {}}))
        while True:
            message = json.loads(self.ws.recv())
            if message.get("id") != call_id:
                continue
            if "error" in message:
                raise RuntimeError(f"CDP {method}: {message['error'].get('message')}")
            return message.get("result", {})

    def evaluate(self, expression):
        last_error = None
        for attempt in range(3):
            try:
                if self.context_id is None:
                    frame_id = self.send("Page.getFrameTree")["frameTree"]["frame"]["id"]
                    self.context_id = self.send("Page.createIsolatedWorld", {"frameId": frame_id, "worldName": "bot_world"})["executionContextId"]
                result = self.send("Runtime.evaluate", {"expression": expression, "contextId": self.context_id, "returnByValue": True, "awaitPromise": True})
            except RuntimeError as e:
                last_error = e
                self.context_id = None
                time.sleep(0.5)
                continue
            if "exceptionDetails" in result:
                details = result["exceptionDetails"]
                raise RuntimeError(f"CDP Runtime.evaluate: {details.get('exception', {}).get('description') or details.get('text')}")
            return result["result"].get("value")
        raise last_error

    def wait_for(self, xpath, timeout=30):
        deadline = time.monotonic() + timeout
        while True:
            try:
                if self.evaluate(f"{_xpath_expression(xpath)} !== null"):
                    return
            except RuntimeError:
                pass
            if time.monotonic() > deadline:
                raise RuntimeError(f"No apareció el elemento '{xpath}' en {timeout}s.")
            time.sleep(0.5)

    def click_at(self, x, y, view_w, view_h):
        import random
        if CAPTCHA_CLICK_METHOD == "os":
            try:
                _os_move_click(self.pid, (x, y), view_w)
                self.last_point = (x, y)
                return "os"
            except Exception as e:
                logger.warning(f"No fue posible el clic con eventos del sistema, se usa el clic CDP: {str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__}")
        try:
            origin = self.last_point or (random.uniform(0.1, 0.9) * view_w, random.uniform(0.05, 0.5) * view_h)
            points = _bezier_points(origin, (x, y), view_w, view_h)
            _cdp_click(self, points)
            self.last_point = points[-1]
            return "cdp"
        except Exception as e:
            logger.warning(f"No fue posible el clic CDP: {str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__}")
        return None

    def select_all(self):
        key = {"key": "Control", "code": "ControlLeft", "windowsVirtualKeyCode": 17, "nativeVirtualKeyCode": 17}
        letter = {"key": "a", "code": "KeyA", "windowsVirtualKeyCode": 65, "nativeVirtualKeyCode": 65}
        self.send("Input.dispatchKeyEvent", {"type": "rawKeyDown", "modifiers": 2, **key})
        self.send("Input.dispatchKeyEvent", {"type": "rawKeyDown", "modifiers": 2, "commands": ["selectAll"], **letter})
        self.send("Input.dispatchKeyEvent", {"type": "keyUp", "modifiers": 2, **letter})
        self.send("Input.dispatchKeyEvent", {"type": "keyUp", "modifiers": 0, **key})

    def type_char(self, char):
        import random
        fields = _key_fields(char)
        base = {"key": char, "text": char, "unmodifiedText": char}
        shift = False
        if fields is None:
            self.keyboard = "cdp_simple"
        else:
            base.update({"code": fields["code"], "windowsVirtualKeyCode": fields["vk"], "nativeVirtualKeyCode": fields["vk"]})
            shift = fields["shift"]
        shift_key = {"key": "Shift", "code": "ShiftLeft", "windowsVirtualKeyCode": 16, "nativeVirtualKeyCode": 16}
        if shift:
            self.send("Input.dispatchKeyEvent", {"type": "rawKeyDown", "modifiers": 8, **shift_key})
            time.sleep(random.uniform(0.02, 0.06))
        modifiers = 8 if shift else 0
        self.send("Input.dispatchKeyEvent", {"type": "keyDown", "modifiers": modifiers, **base})
        up = {k: v for k, v in base.items() if k not in ("text", "unmodifiedText")}
        self.send("Input.dispatchKeyEvent", {"type": "keyUp", "modifiers": modifiers, **up})
        if shift:
            time.sleep(random.uniform(0.02, 0.06))
            self.send("Input.dispatchKeyEvent", {"type": "keyUp", "modifiers": 0, **shift_key})

    def type_text(self, xpath, text):
        import random
        self.wait_for(xpath)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and self.evaluate("document.readyState") != "complete":
            time.sleep(0.3)
        for attempt in range(1, 4):
            left, top, width, height, view_w, view_h, current = self.evaluate(
                "(() => { const el = " + _xpath_expression(xpath) + "; el.scrollIntoView({block: 'center'}); const r = el.getBoundingClientRect(); "
                "return [r.left, r.top, r.width, r.height, window.innerWidth, window.innerHeight, (el.value || '').length]; })()"
            )
            if self.click_at(left + width * random.uniform(0.3, 0.7), top + height * random.uniform(0.3, 0.7), view_w, view_h) is None:
                self.evaluate("(() => { const el = " + _xpath_expression(xpath) + "; el.focus(); })()")
            time.sleep(random.uniform(0.2, 0.5))
            if attempt > 1 or current:
                self.select_all()
            for char in text:
                self.type_char(char)
                time.sleep(random.uniform(0.06, 0.18))
                if random.random() < 0.08:
                    time.sleep(random.uniform(0.3, 0.7))
            typed = self.evaluate(_xpath_expression(xpath) + ".value") or ""
            if typed == text:
                break
            if attempt == 3:
                raise RuntimeError(f"El campo {xpath} no quedó con el valor esperado tras 3 intentos.")
            logger.warning(f"El campo {xpath} quedó con {len(typed)} de {len(text)} caracteres; se vuelve a escribir (intento {attempt}/3)")
        time.sleep(random.uniform(0.4, 1.0))

def _cdp_anchor_center(port):
    for target in _cdp_targets(port):
        url = target.get("url", "")
        if target.get("type") == "iframe" and "recaptcha" in url and "anchor" in url:
            session = CdpSession(target["webSocketDebuggerUrl"])
            try:
                return session.evaluate("(() => { const r = document.getElementById('recaptcha-anchor').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
            finally:
                session.close()
    return None

def _cdp_captcha_state(session):
    return session.evaluate("(() => {" + CAPTCHA_STATE_JS + "})()")

def _chrome_process_tree(pid):
    import psutil
    tree = {pid}
    try:
        tree.update(child.pid for child in psutil.Process(pid).children(recursive=True))
    except psutil.Error:
        pass
    return tree

def _find_chrome_render_window(tree):
    import win32gui
    import win32process
    windows = []
    def collect(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and win32gui.GetClassName(hwnd) == "Chrome_WidgetWin_1" and win32process.GetWindowThreadProcessId(hwnd)[1] in tree:
            windows.append(hwnd)
        return True
    win32gui.EnumWindows(collect, None)
    for window in windows:
        children = []
        def collect_child(hwnd, _):
            if win32gui.IsWindowVisible(hwnd) and win32gui.GetClassName(hwnd) == "Chrome_RenderWidgetHostHWND":
                children.append(hwnd)
            return True
        win32gui.EnumChildWindows(window, collect_child, None)
        if children:
            return window, children[0]
    raise RuntimeError("No se encontró la ventana visible de Chrome.")

def _focus_chrome_window(window):
    import win32api
    import win32con
    import win32gui
    if win32gui.IsIconic(window):
        win32gui.ShowWindow(window, win32con.SW_RESTORE)
    if win32gui.GetForegroundWindow() == window:
        return
    win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
    try:
        win32gui.SetForegroundWindow(window)
    except Exception:
        pass
    finally:
        win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
    time.sleep(0.4)

def _bring_chrome_to_front(pid):
    window, _ = _find_chrome_render_window(_chrome_process_tree(pid))
    _focus_chrome_window(window)

def _os_move_click(pid, target, view_w):
    import ctypes
    import random
    import win32api
    import win32con
    import win32gui
    import win32process
    user32 = ctypes.windll.user32
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    previous = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    try:
        window, render = _find_chrome_render_window(_chrome_process_tree(pid))
        _focus_chrome_window(window)
        left, top, right, _ = win32gui.GetWindowRect(render)
        scale = (right - left) / view_w
        screen_target = (left + target[0] * scale, top + target[1] * scale)
        origin = win32api.GetCursorPos()
        virtual_left = win32api.GetSystemMetrics(win32con.SM_XVIRTUALSCREEN)
        virtual_top = win32api.GetSystemMetrics(win32con.SM_YVIRTUALSCREEN)
        virtual_w = win32api.GetSystemMetrics(win32con.SM_CXVIRTUALSCREEN)
        virtual_h = win32api.GetSystemMetrics(win32con.SM_CYVIRTUALSCREEN)
        relative_points = _bezier_points(
            (origin[0] - virtual_left, origin[1] - virtual_top),
            (screen_target[0] - virtual_left, screen_target[1] - virtual_top),
            virtual_w, virtual_h
        )
        screen_points = [(x + virtual_left, y + virtual_top) for x, y in relative_points]
        hit = win32gui.WindowFromPoint(screen_points[-1])
        hit_pid = win32process.GetWindowThreadProcessId(hit)[1] if hit else None
        if hit_pid not in _chrome_process_tree(pid):
            raise RuntimeError(f"El punto de clic {screen_points[-1]} no pertenece a Chrome (proceso {hit_pid}).")
        for point in screen_points:
            win32api.SetCursorPos(point)
            time.sleep(random.uniform(0.008, 0.025))
        time.sleep(random.uniform(0.15, 0.45))
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(random.uniform(0.06, 0.14))
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    finally:
        if previous:
            user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(previous))

def _cdp_click(session, points):
    import random
    for x, y in points:
        session.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        time.sleep(random.uniform(0.008, 0.025))
    time.sleep(random.uniform(0.15, 0.45))
    x, y = points[-1]
    session.send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "buttons": 1, "clickCount": 1})
    time.sleep(random.uniform(0.06, 0.14))
    session.send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "buttons": 0, "clickCount": 1})

def _solve_captcha_without_driver(session, port, iframe_xpath, info, timeout=CAPTCHA_TIMEOUT):
    import random
    import types
    holder = types.SimpleNamespace(_bot_launch_info=info)
    session.wait_for(iframe_xpath)
    time.sleep(random.uniform(0.8, 1.6))
    session.evaluate("(() => { const el = " + _xpath_expression(iframe_xpath) + "; el.scrollIntoView({block: 'center'}); })()")
    time.sleep(0.4)
    view_w, view_h, frame_left, frame_top = session.evaluate(
        "(() => { const r = " + _xpath_expression(iframe_xpath) + ".getBoundingClientRect(); return [window.innerWidth, window.innerHeight, r.left, r.top]; })()"
    )
    anchor = None
    try:
        anchor = _cdp_anchor_center(port)
    except Exception as e:
        logger.warning(f"No fue posible leer la posición de la casilla del CAPTCHA, se usa el desplazamiento fijo: {str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__}")
    if anchor is None:
        anchor = RECAPTCHA_ANCHOR_OFFSET
        info["anchor"] = "fijo"
    else:
        info["anchor"] = f"leido {round(anchor[0])},{round(anchor[1])}"
    info["keyboard"] = session.keyboard
    entry = session.click_at(frame_left + anchor[0] + random.uniform(-4, 4), frame_top + anchor[1] + random.uniform(-4, 4), view_w, view_h)
    if entry is None:
        raise RuntimeError("No fue posible hacer clic en la casilla del CAPTCHA.")
    click_time = time.monotonic()
    deadline = click_time + CAPTCHA_DECISION_SECONDS
    state = "pending"
    while time.monotonic() < deadline:
        state = _cdp_captcha_state(session)
        if state != "pending":
            break
        time.sleep(0.5)
    decision_s = time.monotonic() - click_time
    result = "sin_reto" if state == "solved" else ("reto_imagenes" if state == "challenge" else "sin_decision")
    logger.info(_captcha_decision_line(holder, result, decision_s, entry))
    if state == "solved":
        logger.info("CAPTCHA aprobado sin reto.")
        logger.info(_captcha_result_line(holder, "sin_reto", "auto", decision_s, None, entry))
        return
    logger.warning(f"CAPTCHA no aprobado automáticamente (estado: {state}); esperando a que el usuario lo resuelva (máx. {timeout // 60} min)...")
    alert = FloatingAlert(message="Resuelve el CAPTCHA en el navegador. El proceso continuará solo al terminar.")
    alert_start = time.monotonic()
    wait_state = {"logged": alert_start}
    def is_solved():
        try:
            current = _cdp_captcha_state(session)
        except Exception:
            current = "error"
        now = time.monotonic()
        if now - wait_state["logged"] >= 60:
            wait_state["logged"] = now
            logger.info(f"CAPTCHA_ESPERA | s={now - alert_start:.0f} | estado={current}")
        return current == "solved"
    try:
        if not alert.show(timeout=timeout, until=is_solved):
            logger.error(_captcha_result_line(holder, result, "timeout", decision_s, time.monotonic() - alert_start, entry))
            raise TimeoutError(f"El CAPTCHA no fue resuelto en {timeout // 60} minutos.")
    finally:
        alert.close()
    user_s = time.monotonic() - alert_start
    logger.info("CAPTCHA resuelto por el usuario.")
    logger.info(_captcha_result_line(holder, result, "usuario", decision_s, user_s, entry))

def solve_captcha(driver, iframe_locator: ElementLocator, timeout=CAPTCHA_TIMEOUT):
    import time
    import random
    """Marca el checkbox del reCAPTCHA. Solo si Google muestra el reto de imágenes se avisa al usuario, y el proceso
    continúa solo apenas queda resuelto (ya no hace falta pulsar Continuar)."""
    captcha_iframe = interact_with_element(driver, iframe_locator)
    time.sleep(random.uniform(0.8, 1.6))
    entry = "directa"
    if HUMAN_INPUT:
        try:
            _human_move_and_click(driver, captcha_iframe)
            entry = "humana"
        except Exception as e:
            logger.warning(f"No fue posible el clic humano en el CAPTCHA, se usa el clic directo: {str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__}")
            driver.switch_to.default_content()
    if entry == "directa":
        driver.switch_to.frame(captcha_iframe)
        try:
            interact_with_element(driver, ElementLocator("id", "recaptcha-anchor"), InteractionOptions(click=True))
        finally:
            driver.switch_to.default_content()
    click_time = time.monotonic()
    deadline = click_time + CAPTCHA_DECISION_SECONDS
    state = "pending"
    while time.monotonic() < deadline:
        state = captcha_state(driver)
        if state != "pending":
            break
        time.sleep(0.5)
    decision_s = time.monotonic() - click_time
    decision_result = "sin_reto" if state == "solved" else ("reto_imagenes" if state == "challenge" else "sin_decision")
    logger.info(_captcha_decision_line(driver, decision_result, decision_s, entry))
    if state == "solved":
        logger.info("CAPTCHA aprobado sin reto.")
        logger.info(_captcha_result_line(driver, "sin_reto", "auto", decision_s, None, entry))
        return
    result = "reto_imagenes" if state == "challenge" else "sin_decision"
    logger.warning(f"CAPTCHA no aprobado automáticamente (estado: {state}); esperando a que el usuario lo resuelva (máx. {timeout // 60} min)...")
    alert = FloatingAlert(message="Resuelve el CAPTCHA en el navegador. El proceso continuará solo al terminar.")
    alert_start = time.monotonic()
    try:
        if not alert.show(timeout=timeout, until=lambda: captcha_state(driver) == "solved"):
            logger.error(_captcha_result_line(driver, result, "timeout", decision_s, time.monotonic() - alert_start, entry))
            raise TimeoutError(f"El CAPTCHA no fue resuelto en {timeout // 60} minutos.")
    finally:
        alert.close()
    user_s = time.monotonic() - alert_start
    logger.info("CAPTCHA resuelto por el usuario.")
    logger.info(_captcha_result_line(driver, result, "usuario", decision_s, user_s, entry))

def login_without_driver(url, profile, user_xpath, password_xpath, captcha_iframe_xpath, login_button_xpath, user, password, zoom_percentage=80):
    import selenium
    import undetected_chromedriver as uc
    driver = None
    sessions = []
    success = False
    try:
        logger.info("Iniciando navegador sin driver...")
        chrome_path, chrome_version = find_chrome()
        major = int(chrome_version.split(".")[0])
        driver_path = get_chromedriver(major)
        size_mb = _prepare_profile(profile)
        profile_reset = _prepare_profile.was_reset
        _kill_profile_orphans(profile)
        port = _free_port()
        process = _launch_plain_chrome(chrome_path, profile, port, zoom_percentage, url, minimal_args=True)
        logger.info(f"Abriendo: {url}")
        deadline = time.monotonic() + 30
        target = None
        while target is None:
            try:
                target = next((t for t in _cdp_targets(port) if t.get("type") == "page" and t.get("url", "").startswith("http") and t.get("webSocketDebuggerUrl")), None)
            except Exception:
                target = None
            if target is None:
                if time.monotonic() > deadline:
                    raise RuntimeError(f"No fue posible leer la pestaña de Chrome en el puerto {port}.")
                time.sleep(0.5)
        session = CdpSession(target["webSocketDebuggerUrl"], process.pid)
        sessions.append(session)
        logger.info("Ingresando credenciales del sistema de casos y resolviendo CAPTCHA sin driver...")
        time.sleep(2.5)
        if CAPTCHA_CLICK_METHOD == "os":
            try:
                _bring_chrome_to_front(process.pid)
            except Exception as e:
                logger.warning(f"No fue posible traer Chrome al frente: {str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__}")
        fingerprint = session.evaluate("[window.devicePixelRatio, screen.width, screen.height, window.innerWidth, window.innerHeight, navigator.language, navigator.languages.join(','), navigator.platform, navigator.hardwareConcurrency, navigator.webdriver]")
        logger.info(
            f"HUELLA_NAVEGADOR | dpr={fingerprint[0]} | pantalla={fingerprint[1]}x{fingerprint[2]} | ventana={fingerprint[3]}x{fingerprint[4]} | "
            f"idioma={fingerprint[5]} | idiomas={fingerprint[6]} | plataforma={fingerprint[7]} | nucleos={fingerprint[8]} | "
            f"webdriver={str(fingerprint[9]).lower()} | args=minimos"
        )
        session.type_text(user_xpath, user)
        session.type_text(password_xpath, password)
        info ={"mode": "sin_driver", "chrome": chrome_version, "profile_mb": size_mb, "profile_reset": profile_reset, "webdriver": None}
        _solve_captcha_without_driver(session, port, captcha_iframe_xpath, info)
        session.evaluate(_xpath_expression(login_button_xpath) + ".click()")
        deadline = time.monotonic() + LOGIN_TIMEOUT
        while True:
            current_url = next((t.get("url", "") for t in _cdp_targets(port) if t.get("id") == target["id"]), "")
            if current_url and "/account" not in current_url.lower():
                break
            if time.monotonic() > deadline:
                raise TimeoutError(f"El sistema de casos no completó el inicio de sesión en {LOGIN_TIMEOUT}s (¿credenciales o CAPTCHA inválidos?).")
            time.sleep(0.5)
        for opened in sessions:
            opened.close()
        sessions.clear()
        driver = _connect_driver(driver_path, port, process)
        driver._bot_job = _kill_on_close_job(driver.browser_pid, driver.service.process.pid)
        logger.info(f"Navegador listo | Chrome {chrome_version} | {chrome_path} | perfil {profile.name} ({size_mb:.0f} MB) | modo sin_driver | uc {uc.__version__} | selenium {selenium.__version__}")
        for handle in driver.window_handles:
            if handle != driver.current_window_handle:
                driver.switch_to.window(handle)
                driver.close()
        driver.switch_to.window(driver.window_handles[0])
        driver.maximize_window()
        try:
            webdriver_flag = driver.execute_script("return navigator.webdriver")
        except Exception:
            webdriver_flag = None
        driver._bot_launch_info = {
            "mode": "sin_driver", "chrome": chrome_version, "profile_mb": size_mb,
            "profile_reset": profile_reset, "webdriver": webdriver_flag,
        }
        logger.info(f"Navegador en modo sin_driver | webdriver {webdriver_flag}")
        success = True
        return driver
    finally:
        for opened in sessions:
            opened.close()
        if not success:
            if driver is not None:
                close_driver(driver)
            else:
                _kill_profile_orphans(profile)

def wait_for_login(driver, timeout=LOGIN_TIMEOUT):
    '''
    Espera a que el sistema de casos salga de la página de inicio de sesión (/account), que es cuando ya entregó las cookies de sesión.
    '''
    deadline = time.monotonic() + timeout
    while "/account" in driver.current_url.lower():
        if time.monotonic() > deadline:
            raise TimeoutError(f"El sistema de casos no completó el inicio de sesión en {timeout}s (¿credenciales o CAPTCHA inválidos?).")
        time.sleep(0.5)

def _watch_case_session(session, driver):
    '''
    Diagnóstico de por qué el sistema de casos cierra la sesión HTTP: registra en el log las cookies con las que nace la sesión, las
    cookies que el servidor envía o borra, y el detalle de la primera respuesta rechazada. Solo registra: nunca altera
    las peticiones ni las respuestas, y nunca escribe valores de cookies.
    '''
    from datetime import datetime
    from email.utils import parsedate_to_datetime
    from urllib.parse import urlsplit

    def format_expiry(epoch):
        if epoch is None:
            return "sesion"
        return f"{datetime.fromtimestamp(epoch).strftime('%Y-%m-%d %H:%M:%S')} en {round((epoch - time.time()) / 60)} min"

    def parse_set_cookie(header):
        parts = [p.strip() for p in header.split(";")]
        name, _, value = parts[0].partition("=")
        attrs = {}
        for part in parts[1:]:
            key, _, val = part.partition("=")
            attrs[key.strip().lower()] = val.strip()
        epoch = None
        deleted = value.strip() == ""
        if "max-age" in attrs:
            try:
                max_age = int(attrs["max-age"])
                epoch = time.time() + max_age
                deleted = deleted or max_age <= 0
            except ValueError:
                pass
        elif "expires" in attrs:
            try:
                epoch = parsedate_to_datetime(attrs["expires"]).timestamp()
                deleted = deleted or epoch < time.time()
            except Exception:
                pass
        return name.strip(), epoch, deleted

    def on_response(response, *args, **kwargs):
        try:
            diag = session._bot_diag
            diag["requests"] += 1
            elapsed = time.monotonic() - diag["created"]
            endpoint = urlsplit(response.url).path
            raw_headers = getattr(response.raw, "headers", None)
            if raw_headers is not None and hasattr(raw_headers, "getlist"):
                set_cookies = raw_headers.getlist("Set-Cookie")
            else:
                set_cookies = [response.headers["Set-Cookie"]] if "Set-Cookie" in response.headers else []
            for header in set_cookies:
                name, epoch, deleted = parse_set_cookie(header)
                entry = diag["server_cookies"].get(name)
                first_time = entry is None
                if first_time:
                    entry = diag["server_cookies"][name] = {"times": 0, "expiry": None, "deleted": False}
                entry["times"] += 1
                entry["expiry"] = epoch
                entry["deleted"] = deleted
                if first_time or deleted:
                    logger.info(f"SESION_CASE | cookie_servidor | s={elapsed:.1f} | peticion={diag['requests']} | endpoint={endpoint} | {name}: expira={format_expiry(epoch)}, borrada={'si' if deleted else 'no'}")
            if 200 <= response.status_code < 300:
                diag["last_ok"] = elapsed
            if not diag["rejected"] and (response.status_code in (401, 403, 429) or "/account" in response.url.lower()):
                diag["rejected"] = True
                headers = "; ".join(f"{k}={v}" for k, v in response.headers.items() if k.lower() != "set-cookie")
                if set_cookies:
                    headers += ("; " if headers else "") + "; ".join(f"Set-Cookie={parse_set_cookie(h)[0]}" for h in set_cookies)
                sent = [c.split("=")[0].strip() for c in (response.request.headers.get("Cookie") or "").split(";") if c.strip()]
                jar = [f"{c.name}({c.domain},{c.path})" for c in session.cookies]
                server = [f"{n} x{e['times']} (ultima expira={format_expiry(e['expiry'])}, borrada={'si' if e['deleted'] else 'no'})" for n, e in diag["server_cookies"].items()]
                body = " ".join(response.text.split())[:150]
                last_ok = f"{diag['last_ok']:.1f}" if diag["last_ok"] is not None else "-"
                logger.warning(f"SESION_CASE | rechazada | estado={response.status_code} | s_desde_creacion={elapsed:.1f} | peticiones={diag['requests']} | ultima_ok_s={last_ok} | endpoint={endpoint} | encabezados={headers} | cookies_enviadas={', '.join(sent)} | cookies_frasco={', '.join(jar)} | cookies_servidor={', '.join(server)} | cuerpo={body}")
        except Exception:
            pass

    try:
        session._bot_diag = {"created": time.monotonic(), "requests": 0, "last_ok": None, "server_cookies": {}, "rejected": False}
        session.hooks["response"].append(on_response)
        cookies = driver.get_cookies()
        details = ", ".join(
            f"{c['name']}(dominio={c.get('domain')}, ruta={c.get('path')}, expira={format_expiry(c.get('expiry'))}, httponly={'si' if c.get('httpOnly') else 'no'}, secure={'si' if c.get('secure') else 'no'})"
            for c in cookies
        )
        mode = (getattr(driver, "_bot_launch_info", None) or {}).get("mode", "?")
        logger.info(f"SESION_CASE | creada | modo={mode} | cookies={len(cookies)} | {details}")
    except Exception:
        pass

def build_http_session(driver):
    '''
    Crea una sesión de requests con las cookies y el User-Agent del navegador ya autenticado, para hacer las peticiones
    directamente sin seguir navegando por la página.
    '''
    import requests
    session = requests.Session()
    session.headers.update({
        "User-Agent": driver.execute_script("return navigator.userAgent"),
        "X-Requested-With": "XMLHttpRequest",
        "Referer": f"{CASE_BASE_URL}/Bpm/Inbox",
    })
    for cookie in driver.get_cookies():
        session.cookies.set(cookie["name"], cookie["value"], domain=cookie.get("domain"), path=cookie.get("path", "/"))
    _watch_case_session(session, driver)
    return session

def export_bandeja_case(session, destination_folder):
    '''
    Descarga el Excel de "Casos en bandeja" con las mismas dos peticiones que hace el botón Exportar:
        1. POST al endpoint de exportación: el servidor genera el Excel y responde {"FileId", "FileName"}
        2. GET a DownloadExport con ese FileId: devuelve el archivo (el FileId sirve una sola vez)
    '''
    payload = {"ID": CASE_PROCESO_CAUSACIONES_ID, "Estado": CASE_EXPORT_ESTADO, "FiltroMasivoCampo": "", "FiltroMasivoValores": "[]"}
    response = session.post(f"{CASE_BASE_URL}{CASE_EXPORT_ENDPOINT}", json=payload, timeout=HTTP_TIMEOUT)
    response.raise_for_status()
    try:
        data = response.json()
    except ValueError:
        raise RuntimeError(f"La exportación no respondió JSON (¿sesión vencida o cambió el endpoint?): {response.text[:200]!r}")
    file_id, file_name = data.get("FileId"), data.get("FileName")
    if not file_id or not file_name:
        raise RuntimeError(f"La exportación no devolvió el archivo: {data}")
    logger.info(f"El sistema de casos generó el informe '{file_name}' (FileId {file_id}); descargando...")
    response = session.get(f"{CASE_BASE_URL}{CASE_DOWNLOAD_ENDPOINT}", params={"fileGuid": file_id, "filename": file_name}, timeout=HTTP_TIMEOUT)
    response.raise_for_status()
    if not response.content.startswith(b"PK"):
        raise RuntimeError(f"La descarga no es un Excel válido ({response.headers.get('Content-Type')}, {len(response.content)} bytes).")
    os.makedirs(destination_folder, exist_ok=True)
    final_path = Path(destination_folder) / file_name
    final_path.write_bytes(response.content)
    logger.info(f"Informe guardado ({len(response.content) / 1024:.0f} KB) en: {final_path}")
    return final_path

def open_case_session():
    '''
    Inicia sesión en el sistema de casos con el usuario del bot (usuario, contraseña y CAPTCHA), copia las cookies a una sesión
    HTTP y cierra el navegador. Retorna la sesión; lanza un error si no pudo iniciar sesión.
    '''
    URL = f"{CASE_BASE_URL}/account/index"

    USER_INPUT = '//*[@id="usuario"]'
    PASSWORD_INPUT = '//*[@id="clave"]'
    CAPTCHA_IFRAME = '//*[@id="contenedorCaptcha"]/div/div/div/iframe'
    LOGIN_BUTTON = '//*[@id="btnIngresar"]'

    profile = BROWSER_DATA_PATH / "perfil"

    driver = None
    try:
        if LOGIN_WITHOUT_DRIVER:
            try:
                driver = login_without_driver(
                    URL, profile, USER_INPUT, PASSWORD_INPUT, CAPTCHA_IFRAME, LOGIN_BUTTON,
                    config['BOT']['CASE']['USER'], config['BOT']['CASE']['PASSWORD']
                )
            except TimeoutError:
                raise
            except Exception as e:
                logger.warning(f"No fue posible iniciar sesión sin driver, se usa el flujo con driver: {str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__}")
                _kill_profile_orphans(profile)
                driver = None
        if driver is None:
            driver = open_driver(URL)
            if driver is None:
                raise RuntimeError("No fue posible abrir el navegador para el sistema de casos.")
            logger.info("Ingresando credenciales del sistema de casos y resolviendo CAPTCHA...")
            _fill_login_field(driver, ElementLocator("xpath", USER_INPUT), config['BOT']['CASE']['USER'])
            _fill_login_field(driver, ElementLocator("xpath", PASSWORD_INPUT), config['BOT']['CASE']['PASSWORD'])
            solve_captcha(driver, ElementLocator("xpath", CAPTCHA_IFRAME))
            interact_with_element(driver, ElementLocator('xpath', LOGIN_BUTTON), InteractionOptions(click=True))
        wait_for_login(driver)
        session = build_http_session(driver)
        logger.info("Inicio de sesión en el sistema de casos completo; se cierra el navegador y se sigue por HTTP.")
        return session
    finally:
        close_driver(driver)

@log_step("Descarga informe Case")
def download_case():
    '''
    Inicia sesión en el sistema de casos y exporta la bandeja completa a input/CASE. La sesión queda en case_http_session para
    reutilizarla en la autorización sin otro CAPTCHA. Retorna True si descargó la bandeja, False si no.
    '''
    global case_http_session
    try:
        logger.info(f"Iniciando descarga del informe de case...")
        clean_folder(CASE_INPUT_PATH)
        case_http_session = open_case_session()
        export_bandeja_case(case_http_session, CASE_INPUT_PATH)
        return True
    except Exception as e:
        logger.error(f"Ocurrió un error al descargar el informe de case:\n\n {str(e)} \n\n", exc_info=True)
        return False

def stablish_sap_connection():
    import time
    import win32com.client
    logger.info("Iniciando conexión con SAP...")
    SAP_LOGON_PATH = r"C:\Program Files\SAP\FrontEnd\SAPGUI\saplogon.exe"
    CONNECTION_NAMES = [
        "S4H-PRD",
        "S4P-PRD",
        "Sap – Productivo",
        "PRODUCTIVO",
        "Grupo de balanceo servidores APP",
        "Grupo de balanceo servidores App",
    ]
    os.startfile(SAP_LOGON_PATH)
    app = None
    deadline = time.monotonic() + SAP_SCRIPTING_TIMEOUT
    while app is None:
        try:
            sapgui = win32com.client.GetObject("SAPGUI")
            app = sapgui.GetScriptingEngine
        except Exception as e:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"SAP GUI Scripting no estuvo disponible en {SAP_SCRIPTING_TIMEOUT}s (¿SAP Logon abrió? ¿scripting habilitado?).") from e
            time.sleep(1)
    connection = None
    for name in CONNECTION_NAMES:
        try:
            connection = app.OpenConnection(name, True)
            if connection is not None:
                logger.info(f"Conexión establecida correctamente con: {name}.")
                break
        except Exception as e:
            logger.warning(f"No fue posible conectar con {name}: {e}")
    if connection is None:
        raise ConnectionError(f"No fue posible conectar con ninguna entrada de SAP Logon: {CONNECTION_NAMES}")
    return connection.Children(0)

def sap_status(session):
    '''
    Retorna la ventana activa y la barra de estado de SAP (tipo y mensaje) para dejar en el log el punto exacto donde quedó SAP.
    '''
    try:
        sbar = session.findById("wnd[0]/sbar")
        return f"ventana activa='{session.ActiveWindow.Text}' | barra de estado [{sbar.MessageType or '-'}]: '{sbar.Text}'"
    except Exception as e:
        return f"no fue posible leer el estado de SAP ({e})"

def verify_sap_login(session):
    '''
    Confirma el inicio de sesión en SAP: si SAP responde con error (clave incorrecta, usuario bloqueado...) lanza el error
    con el mensaje de SAP. Si aparece el aviso de inicio de sesión múltiple, continúa con una sesión nueva sin cerrar las
    demás (el usuario lo usan varias personas en otros equipos); cualquier otra ventana emergente la deja en el log.
    '''
    sbar = session.findById("wnd[0]/sbar")
    if sbar.MessageType in ("E", "A"):
        raise PermissionError(f"SAP rechazó el inicio de sesión: [{sbar.MessageType}] {sbar.Text}")
    try:
        popup = session.findById("wnd[1]", False)
        if popup is not None:
            multi_logon = session.findById("wnd[1]/usr/radMULTI_LOGON_OPT2", False)
            if multi_logon is not None:
                logger.info("SAP avisó que el usuario ya tiene otras sesiones abiertas (inicio de sesión múltiple); se continúa con una sesión nueva sin cerrar las demás.")
                multi_logon.Select()
                session.findById("wnd[1]").sendVKey(0)
            else:
                logger.warning(f"SAP mostró una ventana emergente después del inicio de sesión: '{popup.Text}'")
        info = session.Info
        if info.User:
            logger.info(f"Sesión SAP iniciada | usuario {info.User} | sistema {info.SystemName} | mandante {info.Client}")
        else:
            logger.warning(f"No se pudo confirmar el inicio de sesión en SAP | {sap_status(session)}")
    except Exception as e:
        logger.warning(f"No fue posible leer la información de la sesión SAP: {e}")

def get_window_by_title(window_title, exact_match=False, print_available_windows=True):
    import win32gui, win32con
    found_windows = []
    total_windows = []
    def enum_windows(window, _):
        title = win32gui.GetWindowText(window)
        total_windows.append((window, title))
        if exact_match:
            if title == window_title:
                found_windows.append((window, title))
        else:
            if window_title.lower() in title.lower():
                found_windows.append((window, title))
    win32gui.EnumWindows(enum_windows, None)
    if found_windows:
        print("Found windows:")
        for _, title in found_windows:
            print(f"{title}")
        window_handler = found_windows[0][0]
        title_text = found_windows[0][1]
        try:
            win32gui.ShowWindow(window_handler, win32con.SW_RESTORE)
            win32gui.MoveWindow(window_handler, 0, 0, 500, 500, True)
            win32gui.ShowWindow(window_handler, win32con.SW_MAXIMIZE)
        except Exception as e:
            logger.warning(f"No se pudo maximizar la ventana '{title_text}': {e}")
        return window_handler, title_text
    print(f"No window found with title: {window_title}")
    if print_available_windows:
        try:
            print("\nAvailable windows:")
            for _, title in total_windows:
                print(f"- {title}")
        except UnicodeEncodeError:
            print("Some window titles contain special characters")
    return None

def wait_for_window(window_title, timeout, exact_match=False):
    import time
    deadline = time.monotonic() + timeout
    while True:
        found = get_window_by_title(window_title, exact_match=exact_match, print_available_windows=False)
        if found:
            return found
        if time.monotonic() >= deadline:
            return None
        print("la ventana aún no ha sido encontrada, reintentando...")
        time.sleep(1)

@log_step("Descarga informe SAP (FAGLL03H)")
def download_sap():
    import win32gui
    import win32con
    from datetime import datetime
    timestamp = datetime.now().strftime("%d_%m_%Y_%H_%M_%S")
    today = datetime.now().strftime("%d.%m.%Y")
    session = None
    try:
        logger.info("Iniciando descarga del informe de SAP...")
        clean_folder(SAP_INPUT_PATH)
        session = stablish_sap_connection()
        session.findById("wnd[0]").Maximize()
        session.findById("wnd[0]/usr/txtRSYST-BNAME").Text = config['BOT']['SAP']['USER']
        session.findById("wnd[0]/usr/pwdRSYST-BCODE").Text = config['BOT']['SAP']['PASSWORD']
        session.findById("wnd[0]").SendVKey(0)
        verify_sap_login(session)
        logger.info(f"Ejecutando FAGLL03H con fecha {today}...")
        session.findById("wnd[0]/tbar[0]/okcd").Text = "/nFAGLL03H"
        session.findById("wnd[0]").SendVKey(0)
        session.findById("wnd[0]/tbar[1]/btn[17]").Press()
        session.findById("wnd[1]/usr/txtENAME-LOW").Text = os.getenv('SAP_USER')
        session.findById("wnd[1]/tbar[0]/btn[8]").Press()
        session.findById("wnd[0]/usr/ctxtP_KEYDO").Text = today
        session.findById("wnd[0]/usr/ctxtP_LAYOUT").Text = "/FACTARRNDMT"
        session.findById("wnd[0]/tbar[1]/btn[8]").Press()
        logger.info(f"FAGLL03H ejecutada | {sap_status(session)}")
        session.findById("wnd[0]/shellcont/shell").contextMenu()
        session.findById("wnd[0]/shellcont/shell").selectContextMenuItem("&XXL")
        session.findById("wnd[1]/usr/ssubSUB_CONFIGURATION:SAPLSALV_GUI_CUL_EXPORT_AS:0512/txtGS_EXPORT-FILE_NAME").Text = f"Informe cuentas {timestamp}"
        session.findById("wnd[1]/tbar[0]/btn[20]").Press()
        session.findById("wnd[1]/usr/ctxtDY_PATH").Text = str(SAP_INPUT_PATH)
        session.findById("wnd[1]/tbar[0]/btn[11]").Press()
        final_path = os.path.join(SAP_INPUT_PATH, f"Informe cuentas {timestamp}.xlsx")
        window_name, _ = os.path.splitext(final_path)
        found = wait_for_window(os.path.basename(window_name), timeout=SAP_EXPORT_WINDOW_TIMEOUT)
        if found:
            handler, _ = found
            try:
                win32gui.PostMessage(handler, win32con.WM_CLOSE, 0, 0)
                logger.info("Informe cerrado exitosamente.")
            except Exception as e:
                logger.error(f"Ocurrió un error al cerrar el informe descargado:\n\n {str(e)} \n\n", exc_info=True)
        else:
            logger.warning(f"No apareció la ventana de Excel del informe en {SAP_EXPORT_WINDOW_TIMEOUT}s; se continúa si el archivo existe.")
        if not os.path.isfile(final_path):
            raise FileNotFoundError(f"SAP no generó el archivo esperado: {final_path}")
        logger.info(f"Informe de SAP guardado: {final_path} ({os.path.getsize(final_path) / 1024:.0f} KB)")
        return True
    except Exception as e:
        logger.error(f"Ocurrió un error al descargar el informe de SAP:\n\n {str(e)} \n\n", exc_info=True)
        if session is not None:
            logger.error(f"Estado de SAP al fallar: {sap_status(session)}")
        return False
    finally:
        if session is not None:
            try:
                session.findById("wnd[0]/tbar[0]/okcd").Text = "/nex"
                session.findById("wnd[0]").sendVKey(0)
                logger.info("Sesión de SAP cerrada.")
            except Exception as e:
                logger.warning(f"No fue posible cerrar la sesión de SAP: {e}")

def latest_excel(folder):
    '''
    Retorna el Excel más reciente de la carpeta o lanza un error si no hay ninguno. Ignora los "~$..." que crea Excel
    mientras alguien tiene el archivo abierto.
    '''
    files = [path for path in Path(folder).glob("*.xlsx") if not path.name.startswith("~$")]
    if not files:
        raise FileNotFoundError(f"No hay ningún Excel en {folder}")
    return max(files, key=lambda path: path.stat().st_mtime)

def format_report(file_path):
    '''
    Da formato al informe como en el bot de claves: cada hoja queda como tabla de Excel (estilo TableStyleLight13, con
    filtros y filas en bandas) y el ancho de cada columna se ajusta a su contenido (entre 8 y 50). Además:
        - Congela la fila de títulos para que no se pierda al bajar.
        - Muestra con separador de miles y dos decimales los valores numéricos de las columnas que empiezan por "Valor".
        - Deja espacio en el título para la flecha del filtro.
    Las hojas sin filas de datos quedan sin tabla (Excel no las admite vacías). Si algo falla solo se advierte en el log
    y el informe queda como estaba, sin formato.
    '''
    import re
    from openpyxl import load_workbook
    from openpyxl.worksheet.table import Table, TableStyleInfo
    FORMATO_VALOR = "#,##0.00"
    try:
        wb = load_workbook(file_path)
        for ws in wb.worksheets:
            if ws.max_row < 1 or ws.max_column < 1:
                continue
            ws.freeze_panes = "A2"
            for col in ws.iter_cols(min_row=1, max_row=ws.max_row):
                header = str(col[0].value or "")
                es_valor = header.startswith("Valor")
                max_length = len(header) + 3
                for cell in col[1:]:
                    if cell.value is None:
                        continue
                    if es_valor and isinstance(cell.value, (int, float)):
                        cell.number_format = FORMATO_VALOR
                        texto = f"{cell.value:,.2f}"
                    else:
                        texto = str(cell.value)
                    max_length = max(max_length, len(texto))
                ws.column_dimensions[col[0].column_letter].width = max(8, min(50, max_length * 1.2))
            for name in list(ws.tables):
                del ws.tables[name]   # al volver a dar formato (p. ej. tras agregar una columna) la tabla se crea de nuevo con el rango completo
            if ws.max_row < 2:
                continue
            table = Table(displayName=f"Tabla_{re.sub(r'[^0-9A-Za-z_]', '_', ws.title)}", ref=ws.dimensions)
            table.tableStyleInfo = TableStyleInfo(name="TableStyleLight13", showFirstColumn=False, showLastColumn=False, showRowStripes=True, showColumnStripes=True)
            ws.add_table(table)
        wb.save(file_path)
    except Exception as e:
        logger.warning(f"No se pudo dar formato al informe; queda sin formato: {e}")

@log_step("Cruce bandeja Case vs SAP")
def cross_invoices():
    '''
    Cruza las facturas de la bandeja del sistema de casos con el informe de SAP por orden de compra, proveedor (NIT) y valor antes
    de IVA, y guarda en output un informe con las mismas hojas que el Resultado.xlsx de causaciones:
        - SAP y CASE: las columnas de origen que se usan en el cruce.
        - NOVEDADES: facturas cuya OC no está en SAP o cuyo NIT o valor no coinciden (el detalle trae el dato de SAP).
        - CRUCE: facturas cuya OC está en SAP con el mismo NIT y el mismo valor.
    Las facturas del sistema de casos sin orden de compra se eliminan al leer la bandeja: no salen en ninguna hoja.
    Solo lee y reporta (la autorización en el sistema de casos es el paso siguiente). Deja los conteos en cross_summary para el correo.
    Retorna la ruta del informe o None si falló.
    '''
    import pandas as pd
    from datetime import datetime
    try:
        case_path = latest_excel(CASE_INPUT_PATH)
        sap_path = latest_excel(SAP_INPUT_PATH)
        mapping_path = latest_excel(MAPPING_INPUT_PATH)
        logger.info(f"Bandeja del sistema de casos: {case_path.name} | Informe SAP: {sap_path.name} | Maestra: {mapping_path.name}")
        case = pd.read_excel(case_path, usecols=CASE_COLUMNAS_CRUCE)
        sap = pd.read_excel(sap_path, usecols=SAP_COLUMNAS_CRUCE)
        mapping = pd.read_excel(mapping_path, sheet_name=MAPPING_HOJA, usecols=MAPPING_COLUMNAS_CRUCE)

        sin_oc = case["Orden_de_compra"].fillna("").astype(str).str.strip() == ""
        case = case.loc[~sin_oc].reset_index(drop=True)
        logger.info(f"Facturas del sistema de casos sin orden de compra eliminadas: {sin_oc.sum()} | Facturas que pasan al cruce: {len(case)}")
        # el sistema de casos exporta el valor como texto ("23.865.933,00"); se pasa a número desde la hoja CASE para que allí
        # también se pueda sumar y filtrar
        case["Valor_bruto"] = case["Valor_bruto"].str.replace(".", "", regex=False).str.replace(",", ".", regex=False).astype(float)

        facturas = case.copy()
        for column in ("Orden_de_compra", "Nit_proveedor"):
            facturas[column] = facturas[column].fillna("").astype(str).str.replace(r"\.0$", "", regex=True)

        for column in MAPPING_COLUMNAS_CRUCE:
            mapping[column] = mapping[column].fillna("").astype(str).str.replace(r"\.0$", "", regex=True).str.strip()
        mapping = mapping.loc[mapping["NIT MANDANTE"] != ""]
        mapping_pairs = set(zip(mapping["NIT"], mapping["NIT MANDANTE"]))

        entradas = sap.dropna(subset=["Documento compras"])
        entradas = pd.DataFrame({
            "Orden_de_compra": entradas["Documento compras"].astype("int64").astype(str),
            "NIT SAP": entradas["Clave referencia 1"].astype(str).str[:-1],
            "Valor SAP": -entradas["Valor de moneda de sociedad"],
        })

        cruce = facturas.merge(entradas, on="Orden_de_compra", how="left")
        cruce["NIT ok"] = cruce["NIT SAP"] == cruce["Nit_proveedor"]
        cruce["NIT maestra"] = ~cruce["NIT ok"] & pd.Series([pair in mapping_pairs for pair in zip(cruce["Nit_proveedor"], cruce["NIT SAP"])], index=cruce.index)
        cruce["Valor ok"] = (cruce["Valor SAP"] - cruce["Valor_bruto"]).abs() <= TOLERANCIA_VALOR_CRUCE
        cruce["Coincidencias"] = (cruce["NIT ok"] | cruce["NIT maestra"]).astype(int) + cruce["Valor ok"].astype(int)
        cruce = cruce.sort_values("Coincidencias", ascending=False).drop_duplicates("Caso").sort_values("Caso")

        def detail(row):
            if pd.isna(row["Valor SAP"]):
                return "La OC no está en SAP"
            novedades = []
            if not row["NIT ok"] and not row["NIT maestra"]:
                novedades.append(f"NIT en SAP: {row['NIT SAP']}")
            if not row["Valor ok"]:
                novedades.append(f"Valor en SAP: {row['Valor SAP']:,.0f}".replace(",", "."))
            return "; ".join(novedades)

        def observation(row):
            if row["NIT maestra"]:
                return f"NIT cruzado con NIT MANDANTE de la maestra (NIT SAP: {row['NIT SAP']})"
            return ""

        cruce["Detalle"] = cruce.apply(detail, axis=1)
        cruce["Observación"] = cruce.apply(observation, axis=1)
        sheets = {
            "SAP": sap,
            "CASE": case,
            "NOVEDADES": cruce.loc[cruce["Detalle"] != "", CASE_COLUMNAS_CRUCE + ["Detalle"]],
            "CRUCE": cruce.loc[cruce["Detalle"] == "", CASE_COLUMNAS_CRUCE + ["Observación"]],
        }

        os.makedirs(OUTPUT_FOLDER_PATH, exist_ok=True)
        report_path = OUTPUT_FOLDER_PATH / f"Cruce arrendamientos {datetime.now().strftime('%d_%m_%Y_%H_%M_%S')}.xlsx"
        with pd.ExcelWriter(report_path, engine="openpyxl") as writer:
            for sheet_name, df in sheets.items():
                df.to_excel(writer, sheet_name=sheet_name, index=False)
        format_report(report_path)
        logger.info(f"Hojas generadas (filas): {', '.join(f'{name}={len(df)}' for name, df in sheets.items())} | Cruzadas con la maestra: {int((sheets['CRUCE']['Observación'] != '').sum())}")
        logger.info(f"Informe del cruce guardado en: {report_path}")
        cross_summary.update({
            "bandeja": int(len(sin_oc)),
            "sin_oc": int(sin_oc.sum()),
            "novedades": len(sheets["NOVEDADES"]),
            "cruce": len(sheets["CRUCE"]),
            "maestra": int((sheets["CRUCE"]["Observación"] != "").sum()),
        })
        return report_path
    except Exception as e:
        logger.error(f"Ocurrió un error al cruzar la bandeja del sistema de casos con SAP:\n\n {str(e)} \n\n", exc_info=True)
        return None

def case_post(session, endpoint, data):
    '''
    Hace un POST de formulario al sistema de casos y devuelve la respuesta decodificada del JSON. Si el sistema de casos responde HTML (p. ej. la
    página de inicio de sesión porque la sesión venció) lanza un error claro.
    '''
    response = session.post(f"{CASE_BASE_URL}{endpoint}", data=data, timeout=HTTP_TIMEOUT)
    response.raise_for_status()
    try:
        return response.json()
    except ValueError:
        raise RuntimeError(f"El sistema de casos no respondió JSON en {endpoint} (¿sesión vencida o cambió el endpoint?): {response.text[:200]!r}")

def case_get(session, endpoint, params):
    '''
    Igual que case_post, pero para las consultas GET (lista de chequeo del caso y marcar sus ítems).
    '''
    response = session.get(f"{CASE_BASE_URL}{endpoint}", params=params, timeout=HTTP_TIMEOUT)
    response.raise_for_status()
    try:
        return response.json()
    except ValueError:
        raise RuntimeError(f"El sistema de casos no respondió JSON en {endpoint} (¿sesión vencida o cambió el endpoint?): {response.text[:200]!r}")

def case_session_alive(session):
    '''
    True si la sesión HTTP del sistema de casos sigue autenticada (la bandeja responde JSON). Se usa para reutilizar la sesión de la
    descarga de la bandeja y no resolver otro CAPTCHA si no hace falta.
    '''
    try:
        data = case_post(session, CASE_BANDEJA_ENDPOINT, {
            "id": CASE_PROCESO_CAUSACIONES_ID, "filtroMasivoCampo": "", "filtroMasivoValores": "[]",
            "take": 1, "skip": 0, "page": 1, "pageSize": 1,
        })
        return isinstance(data, dict) and "total" in data
    except Exception as e:
        logger.info(f"La sesión del sistema de casos anterior ya no es válida ({str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__}).")
        return False

def get_case_session():
    '''
    Sesión HTTP del sistema de casos para autorizar: reutiliza la de la descarga de la bandeja si sigue activa; si no, inicia sesión
    de nuevo (navegador + CAPTCHA).
    '''
    global case_http_session
    if case_http_session is not None and case_session_alive(case_http_session):
        logger.info("Se reutiliza la sesión del sistema de casos abierta en esta ejecución (sin nuevo CAPTCHA).")
        return case_http_session
    case_http_session = open_case_session()
    return case_http_session

def get_bandeja(session):
    '''
    Descarga todos los casos de la bandeja directamente del servidor (la misma consulta que llena la grilla), página por
    página hasta completar el total. El sistema de casos pagina con "skip" y "pageSize"; ignora "page" y "take".
    Retorna {número de caso: datos del caso}, donde viene el GUID interno (IDG) que piden las peticiones del caso.
    '''
    casos = {}
    recibidas = 0
    total = 0
    while True:
        data = case_post(session, CASE_BANDEJA_ENDPOINT, {
            "id": CASE_PROCESO_CAUSACIONES_ID, "filtroMasivoCampo": "", "filtroMasivoValores": "[]",
            "take": CASE_PAGINA, "skip": recibidas, "page": recibidas // CASE_PAGINA + 1, "pageSize": CASE_PAGINA,
        })
        if not isinstance(data, dict):
            raise RuntimeError(f"Respuesta inesperada al consultar la bandeja: {str(data)[:200]!r}")
        filas = data.get("data") or []
        total = int(data.get("total") or 0)
        recibidas += len(filas)
        for fila in filas:
            casos[int(fila["ID"])] = fila
        if not filas or recibidas >= total:
            break
    if len(casos) < total:
        raise RuntimeError(f"La bandeja reporta {total} casos pero solo se descargaron {len(casos)}; se detiene para no marcar casos como no encontrados por error.")
    return casos

def mark_checklist(session, idg):
    '''
    Marca los ítems pendientes de la lista de chequeo del caso como lo hace la página al hacer clic en cada uno
    ("Confirmar la recepción del servicio", "Verificar valores", "Relacionar orden de compra"):
        1. GetChecklist trae los ítems del caso (sus ID cambian en cada caso) con su Estado (1 = pendiente, 3 = marcado)
        2. EditChecklistItem marca cada ítem pendiente; el sistema de casos responde "" si lo marcó
    Los ítems que ya estaban marcados no se vuelven a enviar. Retorna None si quedaron marcados, o el motivo del fallo.
    '''
    items = case_get(session, CASE_CHECKLIST_ENDPOINT, {"id": idg})
    if not isinstance(items, list):
        return f"respuesta inesperada al consultar la lista de chequeo: {str(items)[:200]}"
    for item in items:
        if item.get("Estado") == CASE_CHECKLIST_MARCADO:
            continue
        respuesta = case_get(session, CASE_CHECKLIST_MARCAR_ENDPOINT, {"idg": idg, "id": item["ID"]})
        if respuesta != "":
            return f"El sistema de casos no marcó '{item.get('Nombre')}' de la lista de chequeo: {str(respuesta)[:200]}"
    return None

def approve_case(session, idg):
    '''
    Autoriza el caso como los botones "Aprobar" > "Aceptar" (decisión de la actividad "Aceptación del Servicio y/o
    Recepción de Mercancia"). El formulario del caso no tiene campos, por eso "d" va vacío igual que lo envía la página.
    el sistema de casos responde {"Item1": ""} si lo autorizó. Retorna None si quedó autorizado, o el motivo.
    '''
    import json
    ruta = json.dumps([{"IDAct": CASE_DECISION_AUTORIZAR_ID, "Decision": 1}], separators=(",", ":"))
    respuesta = case_post(session, CASE_APROBAR_ENDPOINT, {"id": idg, "d": "[]", "ruta": ruta})
    if not isinstance(respuesta, dict):
        return f"respuesta inesperada al autorizar: {str(respuesta)[:200]}"
    motivo = respuesta.get("Item1")
    if motivo == "":
        return None
    return "el caso no está disponible (el sistema de casos respondió 'na')" if motivo == "na" else str(motivo)

def add_authorization_to_report(report_path):
    '''
    Agrega a la hoja CRUCE del informe la columna "Resultado autorización" con lo que pasó con cada caso en el sistema de casos, para
    que el adjunto del correo traiga el detalle completo, y le vuelve a dar formato. Si falla solo se advierte en el log:
    el informe queda como estaba y el resultado sigue en el log.
    '''
    from openpyxl import load_workbook
    try:
        resultados = {int(r["Caso"]): r["Resultado"] for r in authorization["resultados"]}
        wb = load_workbook(report_path)
        ws = wb["CRUCE"]
        encabezados = [cell.value for cell in ws[1]]
        col_caso = encabezados.index("Caso") + 1
        col_resultado = len(encabezados) + 1
        ws.cell(row=1, column=col_resultado, value="Resultado autorización")
        for fila in range(2, ws.max_row + 1):
            caso = ws.cell(row=fila, column=col_caso).value
            ws.cell(row=fila, column=col_resultado, value=resultados.get(int(caso)) if caso is not None else None)
        wb.save(report_path)
        format_report(report_path)
    except Exception as e:
        logger.warning(f"No se pudo agregar el resultado de la autorización al informe: {e}")

@log_step("Autorización de facturas en el sistema de casos")
def authorize_invoices(report_path):
    '''
    Autoriza en el sistema de casos las facturas de la hoja CRUCE del informe, caso por caso, con las mismas peticiones que hace la
    página del caso: marca la lista de chequeo y luego Aprobar > Aceptar. Si no se pudo marcar la lista de chequeo, el
    caso no se autoriza. Cada caso se busca en la bandeja por su número para obtener el IDG.
    Deja el resultado de cada caso en authorization para el correo y en la columna "Resultado autorización" de la hoja
    CRUCE del informe. Retorna True si autorizó todas, False si no.
    '''
    global case_http_session
    import pandas as pd
    authorization.update({"estado": "ERROR", "mensaje": "", "resultados": []})
    try:
        cruce = pd.read_excel(report_path, sheet_name="CRUCE")
        if cruce.empty:
            logger.info("La hoja CRUCE no tiene facturas para autorizar.")
            authorization["estado"] = "OK"
            return True
        session = get_case_session()
        bandeja = get_bandeja(session)
        logger.info(f"Facturas a autorizar: {len(cruce)} | Casos en la bandeja: {len(bandeja)}")
        relogin_done = False
        for position, fila in enumerate(cruce.to_dict("records")):
            caso = int(fila["Caso"])
            while True:
                datos = bandeja.get(caso)
                try:
                    if datos is None:
                        motivo = "el caso no está en la bandeja"
                    else:
                        motivo = mark_checklist(session, datos["IDG"]) or approve_case(session, datos["IDG"])
                    break
                except Exception as e:
                    motivo = f"error: {str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__}"
                    if relogin_done or case_session_alive(session):
                        break
                    relogin_done = True
                    logger.warning(f"El sistema de casos cerró la sesión en el caso {caso}: quedan {len(cruce) - position} factura(s) por autorizar contando ese caso. Se inicia sesión de nuevo para retomar desde ese caso.")
                    try:
                        session = open_case_session()
                        case_http_session = session
                        bandeja = get_bandeja(session)
                    except Exception as e_login:
                        logger.error(f"No se pudo iniciar sesión de nuevo en el sistema de casos: {str(e_login).strip().splitlines()[0] if str(e_login).strip() else type(e_login).__name__}")
                        break
                    logger.info(f"Sesión del sistema de casos renovada, se retoma desde el caso {caso}.")
            authorization["resultados"].append({**fila, "Resultado": "Autorizada" if motivo is None else f"No autorizada: {motivo}"})
            if motivo is None:
                logger.info(f"Caso {caso} (OC {fila['Orden_de_compra']}, {fila['Nombre_proveedor']}): autorizado.")
            else:
                logger.error(f"Caso {caso} (OC {fila['Orden_de_compra']}, {fila['Nombre_proveedor']}): no se autorizó: {motivo}")
        add_authorization_to_report(report_path)
        autorizadas = sum(r["Resultado"] == "Autorizada" for r in authorization["resultados"])
        logger.info(f"Facturas autorizadas: {autorizadas} de {len(cruce)}")
        authorization["estado"] = "OK" if autorizadas == len(cruce) else "CON ERRORES"
        return autorizadas == len(cruce)
    except Exception as e:
        authorization["mensaje"] = f"No se pudo completar la autorización: {str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__}"
        logger.error(f"Ocurrió un error al autorizar las facturas en el sistema de casos:\n\n {str(e)} \n\n", exc_info=True)
        return False

def kill_process(process):
    """Termina los procesos cuyo nombre sea EXACTAMENTE `process`."""
    import psutil
    found = False
    target = process.lower()
    for proc in psutil.process_iter(['pid', 'name']):
        try:
            name = proc.info.get('name') or ''
            if name.lower() == target:
                logger.info(f"Cerrando proceso: {name} (PID: {proc.pid})")
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except psutil.TimeoutExpired:
                    proc.kill()
                found = True
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return found

def verify_process_running(process_name):
    import psutil
    for process in psutil.process_iter(['name']):
        if process.info['name'] and process.info['name'].lower() == process_name.lower():
            return True
    return False

def open_app(exe_paths, subprocess_exe, window_title=None, maximize=True, timeout=10):
    import subprocess
    for exe_path in exe_paths:
        if not os.path.isfile(exe_path):
            continue
        try:
            print(f"Intentando abrir la aplicación desde: {exe_path}")
            subprocess.Popen([exe_path])
            start_time = time.time()
            while not verify_process_running(subprocess_exe):
                if time.time() - start_time >= timeout:
                    raise TimeoutError(f"La aplicación no inició en {timeout} segundos.")
                print("Waiting for the app to open...")
                time.sleep(0.5)
            logger.info(f"Aplicación iniciada correctamente: {exe_path}")
            if maximize and window_title:
                wait_for_window(window_title, timeout=timeout)
            return True
        except Exception as e:
            logger.warning(f"No se pudo iniciar la aplicación desde: {exe_path}: {e}")
    logger.error("No fue posible iniciar la aplicación con ninguna de las rutas.")
    return False

def get_outlook():
    '''
    Outlook por COM, igual que el bot de causaciones: usa la instancia abierta si responde; si no, la reinicia.
    '''
    import win32com.client
    OUTLOOK_PATHS = [
        r"C:\Program Files\Microsoft Office\root\Office16\OUTLOOK.EXE",
        r"C:\Program Files (x86)\Microsoft Office\root\Office16\OUTLOOK.EXE"
    ]
    if verify_process_running("OUTLOOK.EXE"):
        try:
            outlook = win32com.client.Dispatch("Outlook.Application")
            outlook.GetNamespace("MAPI")
            logger.info("Outlook ya estaba abierto y responde; se usa esa instancia (no se reinicia).")
            return outlook
        except Exception as e:
            logger.warning(f"Outlook está abierto pero no responde por COM ({e}); se reinicia.")
    kill_process("OUTLOOK.EXE")
    open_app(OUTLOOK_PATHS, "OUTLOOK.EXE", "Bandeja de entrada", timeout=30)
    deadline = time.monotonic() + OUTLOOK_TIMEOUT
    while True:
        try:
            outlook = win32com.client.Dispatch("Outlook.Application")
            namespace = outlook.GetNamespace("MAPI")
            namespace.GetDefaultFolder(6)
            if outlook.ActiveExplorer() is None:
                raise RuntimeError("La ventana principal de Outlook aún no está cargada.")
            logger.info("Outlook completamente desplegado y disponible por COM.")
            return outlook
        except Exception as e:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Outlook no quedó completamente desplegado en {OUTLOOK_TIMEOUT}s.") from e
            time.sleep(2)

def describe_authorization():
    '''
    Etiqueta, color y texto del resultado de la autorización para el correo.
    '''
    estado = authorization.get("estado")
    resultados = authorization.get("resultados") or []
    mensaje = authorization.get("mensaje", "")
    if estado in (None, "OMITIDO"):
        return "No incluido", "#57606a", mensaje or "La autorización no se incluyó en esta ejecución."
    if estado == "NO EJECUTADO":
        return "No se ejecutó", "#cf222e", mensaje
    if estado == "ERROR" and not resultados:
        return "Falló", "#cf222e", mensaje
    if not resultados:
        return "Exitoso", "#1a7f37", "La hoja CRUCE no tiene facturas para autorizar."
    autorizadas = sum(r["Resultado"] == "Autorizada" for r in resultados)
    texto = f"{autorizadas} de {len(resultados)} factura(s) del CRUCE autorizadas en el sistema de casos. {mensaje}".strip()
    if estado == "OK":
        return "Exitoso", "#1a7f37", texto
    return "Con errores", "#cf222e", texto

def build_mail_html():
    '''
    Cuerpo del correo: el mismo formato del de causaciones con el resumen del cruce, el resultado de la autorización y
    el detalle de cada factura del CRUCE. El detalle solo va en el correo si son MAIL_DETALLE_MAX_FILAS facturas o menos;
    si son más, el correo solo dice que el detalle está en la hoja CRUCE del adjunto, para que no se vuelva ilegible.
    Solo usa estilos en línea porque Outlook no respeta hojas de estilo.
    '''
    import pandas as pd
    from html import escape
    TD = 'style="border: 1px solid #d0d7de; padding: 6px 10px; vertical-align: top;"'
    TD_NUM = 'style="border: 1px solid #d0d7de; padding: 6px 10px; vertical-align: top; text-align: right;"'
    TH = 'style="border: 1px solid #d0d7de; padding: 6px 10px; background-color: #f3f4f6; text-align: left;"'
    TABLE = 'cellpadding="0" cellspacing="0" style="border-collapse: collapse; font-family: Calibri; font-size: 11pt;"'

    conteos = [
        ("Facturas en la bandeja del sistema de casos", cross_summary.get("bandeja")),
        ("Sin orden de compra (no se tienen en cuenta)", cross_summary.get("sin_oc")),
        ("Novedades (hoja NOVEDADES, no se autorizan)", cross_summary.get("novedades")),
        ("Cruzan con SAP (hoja CRUCE, se autorizan)", cross_summary.get("cruce")),
        ("De ellas, cruzaron con la maestra (NIT mandante)", cross_summary.get("maestra")),
    ]
    filas_conteo = "".join(f'<tr><td {TD}>{escape(nombre)}</td><td {TD_NUM}>{"—" if valor is None else valor}</td></tr>' for nombre, valor in conteos)
    etiqueta, color, texto = describe_authorization()
    html = (
        '<p style="margin-top: 18px;"><b>Resumen del cruce</b></p>'
        f'<table {TABLE}>{filas_conteo}</table>'
        '<p style="margin-top: 18px;"><b>Autorización en el sistema de casos</b></p>'
        f'<table {TABLE}><tr><th {TH}>Resultado</th><th {TH}>Detalle</th></tr>'
        f'<tr><td {TD}><span style="color: {color}; font-weight: bold;">&#9679;&nbsp;{escape(etiqueta)}</span></td><td {TD}>{escape(texto)}</td></tr></table>'
    )
    resultados = authorization.get("resultados") or []
    if len(resultados) > MAIL_DETALLE_MAX_FILAS:
        html += (
            f'<p style="margin-top: 14px;"> El detalle de las {len(resultados)} facturas del CRUCE, con el resultado de la '
            'autorización de cada una, está en la hoja <b>CRUCE</b> del archivo adjunto (columna <b>Resultado autorización</b>). </p>'
        )
    elif resultados:
        filas = []
        for r in resultados:
            color_fila = "#1a7f37" if r["Resultado"] == "Autorizada" else "#cf222e"
            valor = f"{float(r['Valor_bruto']):,.0f}".replace(",", ".") if pd.notna(r.get("Valor_bruto")) else ""
            observacion = str(r["Observación"]) if pd.notna(r.get("Observación")) else ""
            filas.append(
                f'<tr><td {TD}>{escape(str(r["Caso"]))}</td><td {TD}>{escape(str(r["Orden_de_compra"]))}</td>'
                f'<td {TD}>{escape(str(r["Nit_proveedor"]))}</td><td {TD}>{escape(str(r["Nombre_proveedor"]))}</td><td {TD}>{escape(observacion)}</td><td {TD_NUM}>{escape(valor)}</td>'
                f'<td {TD}><span style="color: {color_fila};">{escape(r["Resultado"])}</span></td></tr>'
            )
        html += (
            '<p style="margin-top: 14px;"><b>Detalle de las facturas del CRUCE</b></p>'
            f'<table {TABLE}><tr><th {TH}>Caso</th><th {TH}>Orden de compra</th><th {TH}>NIT proveedor</th><th {TH}>Razón social</th><th {TH}>Observación</th><th {TH}>Valor bruto</th><th {TH}>Resultado</th></tr>{"".join(filas)}</table>'
        )
    return f"""
            <html>
                <body style="font-family: Calibri; font-size: 12pt;">
                    <p> Buen día, </p>
                    <p> Adjunto encontrarán el informe del cruce de la bandeja del sistema de casos con SAP generado automáticamente por el Bot de Autorización de Facturas correspondiente a la ejecución del día de hoy. </p>
                    <p> El archivo contiene las facturas que cruzaron (hoja CRUCE) y las novedades identificadas para su validación (hoja NOVEDADES). </p>
                    {html}
                    <p style="margin-top: 18px;"> Por favor revisar la información y, en caso de requerir ajustes o correcciones, informar a la mayor brevedad posible para su gestión. </p>
                    <p> Este correo fue generado y enviado de manera automática por el Bot de Autorización de Facturas. </p>
                    <p> Quedo atento ante cualquier inquietud. </p>
                    <p> <strong>Analyst</strong><br> Analytics team </p>
                </body>
            </html>
        """

def own_mail_address(outlook):
    '''
    Dirección SMTP del buzón con que está abierto Outlook, para enviarse el correo a uno mismo cuando MAIL_TO_SELF = True.
    '''
    entry = outlook.Session.CurrentUser.AddressEntry
    exchange_user = entry.GetExchangeUser()
    return exchange_user.PrimarySmtpAddress if exchange_user is not None else entry.Address

@log_step("Envío de correo")
def send_mail(report_path):
    '''
    Envía por Outlook el correo con el resultado de la ejecución y el informe del cruce adjunto.
    '''
    try:
        logger.info("Enviando correo...")
        if not os.path.isfile(report_path):
            raise FileNotFoundError(f"No existe el adjunto: {report_path}")
        body = build_mail_html()
        outlook = get_outlook()
        mail_to = "; ".join(destinatario for destinatario in (MAIL_TO, own_mail_address(outlook) if MAIL_TO_SELF else "") if destinatario)
        if not mail_to:
            raise ValueError("No hay destinatarios: MAIL_TO está vacío y MAIL_TO_SELF=False.")
        mail = outlook.CreateItem(0)
        mail.Attachments.Add(str(report_path))
        mail.Subject = MAIL_SUBJECT
        mail.HTMLBody = body
        mail.To = mail_to
        if MAIL_CC:
            mail.CC = MAIL_CC
        mail.Send()
        logger.info(f"Correo enviado | Para: {mail_to} | CC: {MAIL_CC or '-'} | Adjunto: {Path(report_path).name}")
        return True
    except Exception as e:
        logger.error(f"Ocurrió un error al enviar el correo:\n\n {str(e)} \n\n", exc_info=True)
        return False

def end_execution(start, exit_code=None):
    '''
    Registra la hora a la que finaliza el flujo, su duración total y el resumen de la ejecución
    (resultado de cada paso, advertencias, errores y resultado final).
    '''
    from datetime import datetime
    try:
        end = datetime.now()
        logger.info(f"Fin de ejecución: {end.strftime('%d/%m/%Y %I:%M %p')}")
        if start is not None:
            duration = end - start
            h, r = divmod(duration.total_seconds(), 3600)
            m, s = divmod(r, 60)
            logger.info(f"Duración total: {int(h):02}:{int(m):02}:{int(s):02}")
        logger.info("---------- RESUMEN DE LA EJECUCIÓN ----------")
        for step_name, status, elapsed in execution_steps:
            logger.info(f"{step_name} | {status} | {elapsed}")
        for handler in logger.handlers:
            if isinstance(handler, ResilientFileHandler) and handler.fallback_lines:
                logger.warning(f"{handler.fallback_lines} línea(s) de este log no se pudieron escribir en la carpeta de red y quedaron en el respaldo local: {handler.fallback_path}")
        counter = next((handler for handler in logger.handlers if isinstance(handler, LevelCounter)), None)
        counts = counter.counts if counter is not None else {}
        warnings = counts.get("WARNING", 0)
        errors = counts.get("ERROR", 0) + counts.get("CRITICAL", 0)
        if exit_code == 0 and errors == 0:
            logger.info(f"RESULTADO: EXITOSA | exit code {exit_code} | líneas WARNING: {warnings} | líneas ERROR: {errors}")
        elif exit_code == 0:
            logger.error(f"RESULTADO: COMPLETADA CON ERRORES | exit code {exit_code} | líneas WARNING: {warnings} | líneas ERROR: {errors}")
        else:
            logger.error(f"RESULTADO: FALLIDA | exit code {exit_code} | líneas WARNING: {warnings} | líneas ERROR: {errors}")
    except Exception as e:
        logger.error(f"Ocurrió un error al registrar la hora de finalización de la ejecución del script:\n\n {str(e)} \n\n", exc_info=True)

# ---FLUJO PRINCIPAL---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------

def main():
    global config
    exit_code = 0
    init_logger()
    start = start_execution()
    try:
        try:
            config = load_credentials()
        except Exception as e:
            logger.critical(f"No fue posible cargar las credenciales desde las variables de entorno:\n\n {str(e)} \n\n", exc_info=True)
            exit_code = 1
            return exit_code

        archive_output()

        downloads_ok = True

        if DESCARGAR_SAP:
            downloads_ok &= download_sap()
        else:
            skip_step("Descarga informe SAP (FAGLL03H)", "DESCARGAR_SAP=False")

        if DESCARGAR_CASE:
            downloads_ok &= download_case()
        else:
            skip_step("Descarga informe Case", "DESCARGAR_CASE=False")

        report_path = None
        if downloads_ok:
            report_path = cross_invoices()
            if report_path is None:
                exit_code = 1
        else:
            skip_step("Cruce bandeja Case vs SAP", "falló la descarga de SAP o del sistema de casos", is_error=True)
            exit_code = 1

        if not AUTORIZAR_FACTURAS:
            authorization.update({"estado": "OMITIDO", "mensaje": "La autorización está desactivada (AUTORIZAR_FACTURAS=False)."})
            skip_step("Autorización de facturas en el sistema de casos", "AUTORIZAR_FACTURAS=False")
        elif report_path is None:
            authorization.update({"estado": "NO EJECUTADO", "mensaje": "No se autorizó nada porque no hay un informe de cruce válido."})
            skip_step("Autorización de facturas en el sistema de casos", "no hay un informe de cruce válido", is_error=True)
        elif not authorize_invoices(report_path):
            exit_code = 1

        if not ENVIAR_CORREO:
            skip_step("Envío de correo", "ENVIAR_CORREO=False")
        elif report_path is None:
            skip_step("Envío de correo", "no hay un informe de cruce válido", is_error=True)
        elif not send_mail(report_path):
            exit_code = 1

    except KeyboardInterrupt:
        logger.critical("Ejecución interrumpida manualmente (Ctrl+C).")
        exit_code = 1
    except Exception as e:
        logger.error(f"Ocurrió un error en el flujo principal:\n\n {str(e)} \n\n", exc_info=True)
        exit_code = 1
    finally:
        end_execution(start, exit_code)
    return exit_code

if __name__ == "__main__":
    sys.exit(main())