import asyncio
import sys
import os
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))

from bot_telefonos import S3270, login_y_navegar_menu, ejecutar_consulta, recuperar_a_p4, detectar_pantalla


class SessionManager:
    """
    Gestiona una sesión 3270 persistente.

    - Una sola sesión activa para todas las peticiones.
    - asyncio.Lock garantiza acceso secuencial (una petición a la vez).
    - Las operaciones bloqueantes de s3270 corren en un ThreadPoolExecutor.
    - Si la sesión se cae, reconecta automáticamente con las últimas credenciales.
    """

    def __init__(self):
        self._emu: S3270 = None
        self._lock = asyncio.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1)
        self._credenciales = None   # (usuario, password) del último login
        self._inicializado = False

    # ----------------------------------------------------------
    # API pública (async)
    # ----------------------------------------------------------

    async def ejecutar(self, usuario: str, password: str, telefono: str) -> dict:
        """
        Punto de entrada principal. Garantiza acceso secuencial mediante Lock.
        Ejecuta la consulta en el ThreadPoolExecutor para no bloquear el event loop.
        """
        async with self._lock:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(
                self._executor,
                self._ejecutar_sync,
                usuario, password, telefono
            )

    def cerrar(self):
        """Cierra la sesión al apagar la aplicación."""
        if self._emu:
            try:
                self._emu.log("SessionManager: cerrando sesion...")
                self._emu.cerrar()
            except Exception:
                pass
        self._executor.shutdown(wait=False)

    # ----------------------------------------------------------
    # Lógica interna (sync, corre en ThreadPoolExecutor)
    # ----------------------------------------------------------

    def _ejecutar_sync(self, usuario: str, password: str, telefono: str) -> dict:
        """Verifica/restaura la sesión y ejecuta la consulta."""

        # 1. Verificar estado de la sesión
        if not self._inicializado or not self._sesion_viva():
            self._log("Sesion no disponible, iniciando reconexion...")
            exito, mensaje = self._reconectar(usuario, password)
            if not exito:
                return {
                    "status": "error",
                    "telefonos": [],
                    "mensaje": f"No se pudo conectar: {mensaje}"
                }
        else:
            # Sesión viva — verificar que estamos en P4
            if not self._en_pantalla4():
                self._log("Sesion activa pero no en P4, intentando recuperar...")
                exito, mensaje = recuperar_a_p4(self._emu)
                if not exito:
                    self._log(f"Recuperacion fallida: {mensaje}. Reconectando...")
                    exito, mensaje = self._reconectar(usuario, password)
                    if not exito:
                        return {
                            "status": "error",
                            "telefonos": [],
                            "mensaje": f"No se pudo recuperar sesion: {mensaje}"
                        }

        # 2. Ejecutar la consulta
        return ejecutar_consulta(self._emu, telefono)

    def _sesion_viva(self) -> bool:
        """Comprueba si el proceso s3270 sigue corriendo y respondiendo."""
        if not self._emu or not self._emu.process:
            return False
        try:
            # Verificar que el proceso no haya muerto
            if self._emu.process.poll() is not None:
                return False
            resp = self._emu.cmd("Query(Host)", timeout=3)
            return "error" not in resp.lower() and "timeout" not in resp.lower()
        except Exception:
            return False

    def _en_pantalla4(self) -> bool:
        """Verifica que el emulador está en P4 (Búsqueda)."""
        try:
            p = self._emu.pantalla()
            return detectar_pantalla(p) == "P4_BUSQUEDA"
        except Exception:
            return False

    def _reconectar(self, usuario: str, password: str):
        """
        Cierra la sesión anterior (si existe) y hace login completo.
        Deja el emulador en P4 (Búsqueda).
        Devuelve: (True, "ok") o (False, "mensaje de error")
        """
        # Cerrar sesión anterior
        if self._emu:
            try:
                self._emu.cerrar()
            except Exception:
                pass

        self._emu = S3270()
        self._inicializado = False

        if not self._emu.iniciar():
            return False, "No se pudo conectar al mainframe"

        exito, mensaje = login_y_navegar_menu(self._emu, usuario, password)
        if exito:
            self._credenciales = (usuario, password)
            self._inicializado = True
            self._emu.log("SessionManager: sesion lista en P4")

        return exito, mensaje

    def _log(self, msg: str):
        if self._emu:
            self._emu.log(f"[SessionManager] {msg}")
        else:
            print(f"[SessionManager] {msg}")


# Instancia global (singleton)
session_manager = SessionManager()
