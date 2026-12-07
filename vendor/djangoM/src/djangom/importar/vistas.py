"""Vista genérica de importar: subir → vista previa con los errores marcados → confirmar.

    # urls.py del proyecto
    path("articulos/importar/", VistaImportar.as_view(importacion=ImportarArticulos, url_exito="/articulos/"))

Entre la vista previa y la confirmación el archivo validado se guarda en el storage por defecto con un nombre
aleatorio (no en la sesión: puede pesar megas). La sesión solo guarda qué token es de quién, a dónde apunta y cuándo
vence; un token ajeno, viejo o inventado no abre nada. Al confirmar se vuelve a validar (la base pudo cambiar) y se
aplica todo o nada. Los archivos vencidos se borran al subir otro.

Permisos: los pone el proyecto (LoginRequiredMiddleware, un mixin o un decorador sobre as_view()).

Ajustes (`DJANGOM`): IMPORTAR_CADUCIDAD_MIN (60), IMPORTAR_VISTA_FILAS (200 filas en la tabla de la vista previa),
IMPORTAR_PLANTILLA_BASE ("djangom/importar/base.html": la del proyecto, con un bloque `contenido`).
"""

import os
import re
import secrets
import time
from datetime import UTC, datetime, timedelta

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.shortcuts import redirect, render
from django.views import View

from djangom.conf import ajuste
from djangom.web.vistas import responder

from .importacion import DECLARADAS, ERROR, GENERAL, OMITIDA, ErrorAlAplicar, ImportacionInvalida, Resultado
from .lector import ErrorDeArchivo, leer_bytes

SESION = "djangom_importar"
CARPETA = "djangom_importar"
TOKEN = re.compile(r"[0-9a-f]{32}")
ESTADOS = {
    "nuevo": "Nuevo", "actualizado": "Actualiza", "sin_cambios": "Sin cambios", "error": "Con error",
    "omitida": "Omitida",
}  # fmt: skip
AVISO_VENCIDO = "La vista previa venció o ya se usó: vuelve a subir el archivo."


def _caducidad() -> int:
    return int(ajuste("IMPORTAR_CADUCIDAD_MIN", 60)) * 60


def limpiar_vencidos(ahora: datetime | None = None, storage=None) -> int:
    """Borra los archivos temporales más viejos que la caducidad (de cualquier sesión). Devuelve cuántos."""
    storage = storage or default_storage
    limite = (ahora or datetime.now(UTC)) - timedelta(seconds=_caducidad())
    borrados = 0
    try:
        _, archivos = storage.listdir(CARPETA)
    except (FileNotFoundError, NotImplementedError, OSError):
        return 0
    for nombre in archivos:
        ruta = f"{CARPETA}/{nombre}"
        try:
            modificado = storage.get_modified_time(ruta)
        except (FileNotFoundError, NotImplementedError, OSError):
            continue
        if modificado.tzinfo is None:
            modificado = modificado.replace(tzinfo=UTC)
        if modificado < limite:
            storage.delete(ruta)
            borrados += 1
    return borrados


def guardar_temporal(request, datos: bytes, nombre: str) -> str:
    """Guarda el archivo validado y devuelve el token que lo abre (solo en esta sesión)."""
    token = secrets.token_hex(16)
    ruta = default_storage.save(f"{CARPETA}/{token}.xlsx", ContentFile(datos))
    pendientes = request.session.get(SESION, {})
    pendientes[token] = {"ruta": ruta, "nombre": nombre, "vence": time.time() + _caducidad()}
    request.session[SESION] = pendientes
    return token


def leer_temporal(request, token: str):
    """(bytes, nombre original) del token de esta sesión, o None si no es suyo, venció o ya no está."""
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        return None
    entrada = request.session.get(SESION, {}).get(token)
    if not entrada or entrada.get("vence", 0) < time.time():
        borrar_temporal(request, token)
        return None
    try:
        with default_storage.open(entrada["ruta"], "rb") as archivo:
            return archivo.read(), entrada.get("nombre", "")
    except (FileNotFoundError, OSError):
        borrar_temporal(request, token)
        return None


def borrar_temporal(request, token: str):
    pendientes = request.session.get(SESION, {})
    entrada = pendientes.pop(token, None) if isinstance(token, str) else None
    if entrada:
        request.session[SESION] = pendientes
        try:
            default_storage.delete(entrada["ruta"])
        except (FileNotFoundError, OSError):
            pass


def _purgar_sesion(request):
    """Lo vencido de esta sesión: el archivo y su entrada."""
    for token, entrada in list(request.session.get(SESION, {}).items()):
        if entrada.get("vence", 0) < time.time():
            borrar_temporal(request, token)


class VistaImportar(View):
    """Subir, revisar y confirmar. Se configura con as_view(importacion=…, url_exito=…, titulo=…)."""

    importacion = None  # clase Importacion
    plantilla = "djangom/importar/importar.html"
    titulo = "Importar desde Excel"
    url_exito = None  # a dónde volver al terminar (por defecto, esta misma página)
    permitir_saltar_errores = False

    def crear_importacion(self):
        return self.importacion()

    def contexto(self, **extra) -> dict:
        importacion = extra.pop("importacion", None) or self.crear_importacion()
        return {
            "base": ajuste("IMPORTAR_PLANTILLA_BASE", "djangom/importar/base.html"),
            "titulo": self.titulo,
            "columnas_esperadas": importacion.columnas,
            "permitir_saltar": self.permitir_saltar_errores,
            "max_mb": ajuste("IMPORTAR_MAX_BYTES", 10 * 1024 * 1024) // (1024 * 1024),
            **extra,
        }

    def get(self, request, *args, **kwargs):
        return render(request, self.plantilla, self.contexto(paso="subir"))

    def post(self, request, *args, **kwargs):
        _purgar_sesion(request)
        accion = request.POST.get("accion", "revisar")
        token = request.POST.get("token", "")
        if accion == "cancelar":
            borrar_temporal(request, token)
            return redirect(request.path)
        if accion == "confirmar":
            return self.confirmar(request, token)
        return self.revisar(request)

    def revisar(self, request):
        archivo = request.FILES.get("archivo")
        if archivo is None:
            return self.error_de_subida(request, "Elige un archivo de Excel (.xlsx).")
        try:
            datos = leer_bytes(archivo)
        except ErrorDeArchivo as error:
            return self.error_de_subida(request, str(error))
        nombre = os.path.basename(archivo.name or "")[:120]
        importacion = self.crear_importacion()
        resultado = importacion.validar(datos, nombre=nombre)
        if resultado.errores:
            return self.error_de_subida(request, " ".join(resultado.errores), resultado=resultado)
        limpiar_vencidos()
        token = guardar_temporal(request, datos, nombre)
        return self.previa(request, importacion, resultado, token)

    def confirmar(self, request, token: str):
        guardado = leer_temporal(request, token)
        if guardado is None:
            return self.error_de_subida(request, AVISO_VENCIDO, status=410)
        datos, nombre = guardado
        importacion = self.crear_importacion()
        saltar = self.permitir_saltar_errores and request.POST.get("saltar") == "1"
        try:
            conteo, saltadas = self.aplicar(request, importacion, datos, nombre, saltar)
        except (ImportacionInvalida, ErrorAlAplicar) as error:
            resultado = error.resultado
            if resultado.errores:
                borrar_temporal(request, token)
                return self.error_de_subida(request, " ".join(resultado.errores))
            return self.previa(request, importacion, resultado, token, mensaje=str(error), status=422)
        borrar_temporal(request, token)
        texto = f"Importación terminada: {conteo['nuevos']} nuevos, {conteo['actualizados']} actualizados"
        if conteo["sin_cambios"]:
            texto += f", {conteo['sin_cambios']} sin cambios"
        if saltadas:
            texto += f"; se saltaron {saltadas} filas con error"
        return responder(request, self.url_exito or request.path, texto + ".")

    def aplicar(self, request, importacion, datos: bytes, nombre: str, saltar: bool) -> tuple[dict, int]:
        """(conteo, filas saltadas). Si la importación declara `permiso`, por el ejecutor: la misma revisión y bitácora
        que un agente. Lanza ImportacionInvalida o ErrorAlAplicar con `resultado`, para volver a la vista previa."""
        accion = DECLARADAS.nombre(type(importacion), "aplicar")
        if accion is None:
            resultado = importacion.validar(datos, nombre=nombre)
            try:
                conteo = importacion.aplicar(resultado, saltar_errores=saltar)
            except (ImportacionInvalida, ErrorAlAplicar) as error:
                error.resultado = resultado
                raise
            return conteo, len(resultado.con_error) if saltar else 0
        from djangom import acciones

        entrada = {"nombre": nombre, "archivo": datos, "instancia": importacion, "saltar_errores": saltar}
        try:
            hecho = acciones.ejecutar(accion, request.user, entrada)
        except acciones.ReglaDeNegocio as error:
            if isinstance(error.__cause__, ImportacionInvalida | ErrorAlAplicar):
                raise error.__cause__ from None
            raise
        return hecho.valor["conteo"], hecho.valor["saltadas"]

    def error_de_subida(self, request, mensaje: str, resultado: Resultado | None = None, status: int = 422):
        return render(
            request, self.plantilla, self.contexto(paso="subir", mensaje=mensaje, resultado=resultado), status=status
        )

    def previa(self, request, importacion, resultado: Resultado, token: str, mensaje: str = "", status: int = 200):
        mostrar, total = self.filas_para_vista(resultado)
        contexto = self.contexto(
            importacion=importacion, paso="previa", resultado=resultado, token=token, mensaje=mensaje,
            filas=mostrar, filas_total=total, conteo=resultado.conteo,
        )  # fmt: skip
        return render(request, self.plantilla, contexto, status=status)

    def filas_para_vista(self, resultado: Resultado) -> tuple[list[dict], int]:
        """Las filas que caben en la tabla: primero las que tienen error u omitidas, luego las demás, en orden."""
        limite = int(ajuste("IMPORTAR_VISTA_FILAS", 200))
        primero = [f for f in resultado.filas if f.estado in (ERROR, OMITIDA)][:limite]
        resto = [f for f in resultado.filas if f.estado not in (ERROR, OMITIDA)][: max(0, limite - len(primero))]
        filas = sorted(primero + resto, key=lambda f: f.numero)
        vista = []
        for fila in filas:
            celdas = [
                {
                    "etiqueta": c.nombre,
                    "texto": fila.celdas.get(c.campo, ""),
                    "errores": fila.errores.get(c.campo, []),
                    "cambia": c.campo in fila.cambios,
                }
                for c in resultado.columnas
            ]
            vista.append({
                "numero": fila.numero, "estado": fila.estado, "estado_texto": ESTADOS.get(fila.estado, fila.estado),
                "celdas": celdas, "generales": fila.errores.get(GENERAL, []), "avisos": fila.avisos,
            })  # fmt: skip
        return vista, len(resultado.filas)
