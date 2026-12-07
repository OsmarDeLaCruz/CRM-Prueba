"""Campos propios sobre cualquier modelo registrado, sin migración: los define un administrador y se guardan en el
`extra` JSON que trae el contrato de docs/dominio.md.

Estado: en incubación (docs/dominio.md). Sin proyecto de origen ni uso real todavía.

App de Django (`djangom.campos`, label `djangom_campos`). Depende de djangom.acciones, djangom.auditoria y
djangom.permisos; djangom.exportar y djangom.importar son opcionales. No trae pantallas: cada CRM hace la suya sobre
las acciones y el mixin de formulario.

    INSTALLED_APPS = [..., "djangom.campos"]

    class CrmConfig(AppConfig):
        def ready(self):
            from djangom import campos
            campos.registrar(Contacto)                     # módulo de permisos: «contactos» (la etiqueta sin djangom_)
            campos.registrar(Pedido, modulo="ventas")

Un modelo registrado sin `extra` JSON hace fallar el system check `djangom_campos.E001`; un módulo que no existe, el
`E002`. Lo no registrado no admite campos.

Definir (`servicios.definir`, `editar`, `desactivar`, `activar`): modelo destino, clave, etiqueta, tipo (texto, número
entero, decimal, fecha, booleano, opción, opción múltiple, usuario), opciones, requerido, orden, activo y ayuda. La
clave, el modelo y el tipo no cambian tras crearse. Desactivar y retirar una opción nunca borran valores: un registro
conserva su valor antiguo, pero nadie puede elegirlo de nuevo.

Valores, en `extra["campo_<clave>"]`. El prefijo evita chocar con otras llaves de `extra` (INVENTARIO_LLAVE_MINIMO, lo
del proyecto), y una llave por campo sobrevive a la fusión de contactos, que junta `extra` llave por llave. Son JSON
estable: el decimal como texto canónico («12.5»), la fecha ISO, el usuario por su pk, las opciones por su `valor`.

    campos.valores_de(objeto)                          # {clave: valor de Python}
    campos.escribir_valores(objeto, usuario, {"poliza": "A-1", "monto": "12.50"})   # con bitácora; error por clave
    campos.filtrar(Contacto.objects.all(), "ramo", "autos")   # igual en SQLite y Postgres; None: sin valor

    class ContactoForm(campos.CamposEnFormulario, forms.ModelForm):    # ContactoForm(request.POST, usuario=request.user)
        ...

    columnas = [Columna("nombre", "Nombre"), *columnas_exportar(Contacto)]     # djangom.campos.exportacion
    leer = lector_exportar(Contacto)
    filas = ({"nombre": c.nombre, **leer(c)} for c in qs)

    class ImportarContactos(ConCamposImportados, Importacion): ...    # djangom.campos.importacion

Acciones: `campos.modelos`, `campos.listar`, `campos.detalle` (`campos.ver`); `campos.definir`, `campos.editar`,
`campos.desactivar`, `campos.activar` (efecto configuracion, `campos.administrar`). Por cada modelo registrado,
`campos.valores.<app>.<modelo>` y `campos.escribir.<app>.<modelo>`, con el permiso ver y editar del módulo del registro
destino y su alcance por fila: quien edita el registro no necesita ningún nivel en «campos», y lo ajeno da no encontrado.

Ajustes (`DJANGOM`): CAMPOS_MODULO («campos»), CAMPOS_REGISTRAR_MODULO (True), CAMPOS_NOMBRE («Campos personalizados»).
"""

_API = {
    "activar": "servicios",
    "definiciones": "servicios",
    "definir": "servicios",
    "desactivar": "servicios",
    "editar": "servicios",
    "escribir_valores": "servicios",
    "ficha": "servicios",
    "filtrar": "servicios",
    "validar": "servicios",
    "valores_de": "servicios",
    "registrar": "registro",
    "admite": "registro",
    "CamposEnFormulario": "formularios",
    "CampoPersonalizado": "models",
    "Tipo": "models",
}

__all__ = sorted(_API)


def __getattr__(nombre: str):
    if nombre in _API:
        from importlib import import_module

        return getattr(import_module(f"{__name__}.{_API[nombre]}"), nombre)
    raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
