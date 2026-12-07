"""Acciones de la cuenta propia: mis datos y mi contraseña (servicio en `cuenta`), con permiso CUENTA_PROPIA.

Basta la sesión de la persona: no cuelgan de un módulo ni de un rol. Son `solo_personas`: un agente con el token de una
persona no puede cambiarle el usuario, el correo ni la contraseña, porque con eso se queda con su acceso. Las contraseñas
van como `Secreto` y no llegan a la bitácora. Solo se cargan con djangom.acciones instalado (lo pide «Mi cuenta»).
"""

from pydantic import Field

from djangom.acciones import CUENTA_PROPIA, Efecto, Entrada, Secreto, accion

from . import cuenta

ACCESO = "El acceso a una cuenta (usuario, correo, contraseña) lo cambia la persona en el CRM, no un agente."


class MisDatosIn(Entrada):
    nombre: str = Field(max_length=150)
    apellidos: str = Field(default="", max_length=150)
    correo: str = Field(default="", max_length=254)
    usuario: str = Field(max_length=150)
    contrasena_actual: Secreto = ""


class CambiarContrasenaIn(Entrada):
    actual: Secreto
    nueva: Secreto
    repite: Secreto  # no `confirmacion`: djangom.mcp reserva ese campo


@accion("web.guardar_mis_datos", permiso=CUENTA_PROPIA, efecto=Efecto.CONFIGURACION, entrada=MisDatosIn,
        evento="web.mis_datos_guardados", servicio=cuenta.guardar_mis_datos, solo_personas=ACCESO)  # fmt: skip
def guardar_mis_datos(usuario, datos):
    """Nombre, apellidos, correo y usuario de la cuenta propia; cambiar correo o usuario pide la contraseña actual."""
    cuenta.guardar_mis_datos(usuario, **datos.model_dump())
    return {"usuario": usuario.get_username(), "correo": getattr(usuario, usuario.get_email_field_name(), "") or ""}


@accion("web.cambiar_contrasena", permiso=CUENTA_PROPIA, efecto=Efecto.CONFIGURACION, entrada=CambiarContrasenaIn,
        evento="web.contrasena_cambiada", servicio=cuenta.cambiar_contrasena, solo_personas=ACCESO)  # fmt: skip
def cambiar_contrasena(usuario, datos):
    """Cambia la contraseña propia: pide la actual (con límite de intentos) y quita la marca de contraseña temporal.
    La vista renueva el hash de la sesión."""
    cuenta.cambiar_contrasena(usuario, actual=datos.actual, nueva=datos.nueva, confirmacion=datos.repite)
    return {"usuario": usuario.get_username()}


SIN_ACCION = {
    "comprobar_contrasena_actual": "interna: la llaman guardar_mis_datos y cambiar_contrasena",
    "quitar_contrasena_temporal": "interna: la llama cambiar_contrasena; la vista la repite para la marca de la sesión",
}
