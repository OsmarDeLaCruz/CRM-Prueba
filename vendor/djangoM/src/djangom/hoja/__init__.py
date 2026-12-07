"""Hoja tipo hoja de cálculo sobre cualquier modelo: edición celda por celda, cambio masivo, filtros y Excel.

Estado: en incubación (docs/dominio.md). Origen: gardenia (hoja de contactos: `crm/templates/crm/hoja.html`,
`_celda.html`, `views.celda`, `services.editar`, `filtros.py`, `app.js`), en uso diario; la pidió el cliente de
Creativo a la semana de usar su CRM («edición de contactos en línea y masiva», «gestión masiva de pedidos terminados»).

App de Django (`djangom.hoja`, label `djangom_hoja`) sin modelos, por su plantilla y sus estáticos. Usa djangom.ui
(marco y JS), djangom.periodo, djangom.exportar (extra `excel`) y, si están instaladas, djangom.permisos y
djangom.auditoria.

    INSTALLED_APPS = [..., "djangom.ui", "djangom.periodo", "djangom.hoja"]

    from djangom.hoja import Columna, Filtro, Hoja

    class HojaCuentas(Hoja):
        modelo = Cuenta
        titulo = "Cuentas"
        modulo = "cuentas"
        columnas = [Columna("nombre", ancho=24), Columna("saldo", editor="dinero"), Columna("estado"),
                    Columna("responsable", permiso="cuentas.administrar")]
        filtros = [Filtro("estado"), Filtro("responsable")]
        busqueda = ("nombre",)

        def puede_editar(self, usuario, objeto, campo):
            return objeto.estado != "cancelada" and super().puede_editar(usuario, objeto, campo)

    urlpatterns = [path("cuentas/", HojaCuentas.urls())]

Escritura: siempre por `Hoja.editar(objeto, campo, valor, usuario)` y `Hoja.editar_varios(objetos, cambios,
usuario)`; por defecto validan con el campo del modelo y su clean, guardan en una transacción y anotan en la bitácora.
El proyecto los reemplaza para llamar a su servicio (`servicios.cambiar_estado(...)`).

Interfaz (hoja.js y masivo.js, JS propio sobre djangom.ui y no htmx): la hoja guarda estado del lado del navegador
(celda activa, valor original para el conflicto, selección, guardados en vuelo) que htmx no modela, y djangom.ui ya
da `enviarJSON` con CSRF, sesión vencida y otra sesión, y `confirmar`. Con htmx la mitad del trabajo seguía en JS
(gardenia tenía app.js para Esc y focusout) y los 400 y 409 necesitaban configuración para pintarse.

Teléfono (640 px o menos): solo lectura, una tarjeta por fila con la columna «Abrir» si la hoja da `url_detalle`.
Editar celda por celda y elegir filas pide teclado y una pantalla ancha; en el teléfono se edita en la ficha.
"""

from .columnas import EDITORES, Columna, Filtro
from .hoja import ErrorMasivo, Estado, Hoja

__all__ = ["EDITORES", "Columna", "ErrorMasivo", "Estado", "Filtro", "Hoja"]
