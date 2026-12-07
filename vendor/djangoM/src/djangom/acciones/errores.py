"""Errores del ejecutor. Cada uno dice con qué resultado queda en la bitácora de ejecuciones."""

from django.core.exceptions import ValidationError


class ErrorDeAccion(Exception):
    """`original` es la excepción del servicio que causó el error (un ValidationError, una excepción propia), para que
    la vista la lea sin depender de `__cause__`."""

    resultado = "error"

    def __init__(self, mensaje: str, *, errores: list[dict] | None = None, original: Exception | None = None):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.errores = errores or []
        self.original = original

    @property
    def validacion(self) -> ValidationError | None:
        """El ValidationError del servicio tal cual, con sus errores por campo y su código; None si no hubo."""
        return self.original if isinstance(self.original, ValidationError) else None


class AccionDesconocida(ErrorDeAccion):
    """El nombre no está en el catálogo: para un agente, la acción no existe."""

    resultado = "invalida"


class EntradaInvalida(ErrorDeAccion):
    """Los datos no cumplen el esquema; `errores` trae [{"campo": …, "mensaje": …}]."""

    resultado = "invalida"


class SinPermiso(ErrorDeAccion):
    """El rol del usuario no alcanza el permiso que declara la acción."""

    resultado = "negada"


class FueraDeAlcance(ErrorDeAccion):
    """El usuario tiene permiso, pero el alcance de agentes del CRM no deja esta acción por esta vía."""

    resultado = "negada"


class NoEncontrado(ErrorDeAccion):
    """El objeto no existe o es ajeno: igual que en la UI, no se dice cuál de las dos."""

    resultado = "no_encontrado"


class ReglaDeNegocio(ErrorDeAccion):
    """El servicio rechazó la operación (una transición inválida, un saldo que no alcanza)."""

    resultado = "rechazada"


class NoSimulable(ErrorDeAccion):
    """La acción tiene efectos fuera de la base (archivos, correo, PAC): revertir la transacción no los deshace."""

    resultado = "invalida"


class ClaveEnConflicto(ErrorDeAccion):
    """La clave de idempotencia ya se usó con otros datos: repetirla no puede devolver el resultado guardado."""

    resultado = "invalida"


class EnCurso(ErrorDeAccion):
    """Otra llamada con la misma clave de idempotencia sigue corriendo: esta no corre la acción, para que un efecto
    externo (correo, PAC) no salga dos veces. Reintentar en unos segundos devuelve el resultado de la primera."""

    resultado = "negada"


class TopeExcedido(ErrorDeAccion):
    """La llamada pasaría un tope del alcance (monto por operación o por día, operaciones por día)."""

    resultado = "negada"


class LimiteDeTasa(TopeExcedido):
    """Demasiadas llamadas en el último minuto para el tope `por_minuto`: reintentar en un minuto."""


class RequiereConfirmacion(ErrorDeAccion):
    """El alcance pide que una persona apruebe esta llamada. `confirmacion` es el id de la Confirmacion: cuando una
    persona la apruebe en el CRM, se reintenta la misma llamada, con los mismos datos, y `confirmacion=<id>`. Sin id
    (None) si la llamada no se puede confirmar así, como un paso dentro de un lote."""

    resultado = "confirmacion"

    def __init__(self, mensaje: str, *, confirmacion: int | None = None, errores: list[dict] | None = None):
        super().__init__(mensaje, errores=errores)
        self.confirmacion = confirmacion


class ConfirmacionInvalida(ErrorDeAccion):
    """La confirmación que se pasó ya se usó, se rechazó, caducó o es de otros datos: no ampara esta llamada."""

    resultado = "negada"


class TokenInvalido(ErrorDeAccion):
    """El token no existe, caducó, se revocó, es de otra vía o su usuario ya no está activo: no se dice cuál."""

    resultado = "negada"
