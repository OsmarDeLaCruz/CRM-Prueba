"""La cuenta propia como servicio: mis datos (nombre, apellidos, correo y usuario) y cambiar mi contraseña.

Origen: cimejal 23a5e1f («Mi cuenta») y 3151533 (correo opcional; la contraseña solo se pide si cambia el acceso).
Las pantallas son `djangom.web.vistas_cuenta`; rol, organización, estado y permisos no se tocan desde aquí.

- Cambiar el correo o el usuario (con lo que se entra y se recupera la cuenta) pide la contraseña actual; el nombre no.
- La contraseña actual tiene límite de intentos: WEB_CUENTA_INTENTOS fallos seguidos (por defecto AXES_FAILURE_LIMIT o
  5) bloquean la comprobación WEB_CUENTA_PAUSA_MINUTOS (por defecto AXES_COOLOFF_TIME o 15) desde el último. axes no ve
  estos intentos (check_password no pasa por los backends): el contador es propio, por cuenta y en la caché, y lo
  comparten las dos pantallas. Acertar antes del bloqueo lo reinicia. Pide una caché compartida entre procesos
  (check djangom_web.W001 con DummyCache o LocMemCache).
- Usuario y correo únicos sin distinguir mayúsculas («Ana» y «ana» son el mismo). El correo que la cuenta ya tenía pasa
  aunque otra lo repita, para no trabar cuentas anteriores a la regla; vacío no choca con nadie.
- Carrera: auth.User no tiene índice único en minúsculas ni en el correo; el candado de `unicidad` (el mismo de
  `permisos.crear_usuario`) forma a dos cambios al mismo valor y la revisión de unicidad corre ya con él. El índice único de `username`
  que sí trae Django queda como última red: su IntegrityError sale como error del campo.

Ajustes (`DJANGOM`): WEB_CUENTA_INTENTOS, WEB_CUENTA_PAUSA_MINUTOS.
"""

from django.conf import settings
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, router, transaction

from djangom.conf import ajuste

from . import unicidad
from .contrasena_temporal import quitar_contrasena_temporal

CONTRASENA_INCORRECTA = "La contraseña actual no es correcta."
PIDE_CONTRASENA = "Escribe tu contraseña actual para cambiar el correo o el usuario."


def _limite() -> int:
    return int(ajuste("WEB_CUENTA_INTENTOS", getattr(settings, "AXES_FAILURE_LIMIT", None) or 5))


def _pausa_segundos() -> int:
    minutos = ajuste("WEB_CUENTA_PAUSA_MINUTOS", None)
    if minutos is None:
        axes = getattr(settings, "AXES_COOLOFF_TIME", None)
        return int(axes.total_seconds()) if hasattr(axes, "total_seconds") else 15 * 60
    return int(minutos) * 60


def _clave_fallos(cuenta) -> str:
    return f"djangom:web:contrasena_actual:{cuenta.pk}"


def comprobar_contrasena_actual(cuenta, contrasena: str) -> None:
    """ValidationError en `contrasena_actual` si no es la de la cuenta o si ya agotó los intentos. Durante el
    bloqueo ni se comprueba: acertarla en ese rato no lo levanta.

    El intento se cuenta antes de comprobar, con `cache.add` + `cache.incr` (atómicos en Redis, Memcached y la caché
    de base): N intentos a la vez reciben 1..N y solo los primeros WEB_CUENTA_INTENTOS llegan a check_password. Con
    get y set, N POST en paralelo probaban N contraseñas y el contador quedaba en 1 (revisión de seguridad 2b)."""
    clave = _clave_fallos(cuenta)
    pausa = _pausa_segundos()
    cache.add(clave, 0, timeout=pausa)
    try:
        intento = cache.incr(clave)
    except ValueError:  # la llave venció entre add e incr
        cache.add(clave, 0, timeout=pausa)
        intento = cache.incr(clave)
    cache.touch(clave, timeout=pausa)  # la pausa corre desde el último intento
    if intento > _limite():
        raise ValidationError(
            {
                "contrasena_actual": ValidationError(
                    f"Demasiados intentos con una contraseña actual incorrecta. Espera {max(1, round(pausa / 60))} "
                    "minutos e inténtalo de nuevo, o pide una contraseña temporal a quien administra el sistema.",
                    code="demasiados_intentos",
                )
            }
        )
    if not contrasena or not cuenta.check_password(contrasena):
        raise ValidationError({"contrasena_actual": ValidationError(CONTRASENA_INCORRECTA, code="password_incorrect")})
    cache.delete(clave)


def guardar_mis_datos(cuenta, *, nombre: str, apellidos: str, correo: str, usuario: str, contrasena_actual: str = ""):
    """Guarda los datos de la cuenta propia y la devuelve. ValidationError por campo (usuario, correo,
    contrasena_actual) si el usuario o el correo ya son de otra cuenta, o si cambian sin la contraseña actual."""
    User = get_user_model()
    campo_usuario = User.USERNAME_FIELD
    campo_correo = User.get_email_field_name()
    usuario = User.normalize_username((usuario or "").strip())
    correo = User._default_manager.normalize_email((correo or "").strip())
    alias = router.db_for_write(User)
    with transaction.atomic(using=alias):
        actual = User._default_manager.using(alias).select_for_update().get(pk=cuenta.pk)
        usuario_antes = getattr(actual, campo_usuario)
        correo_antes = getattr(actual, campo_correo, "") or ""
        cambia_usuario = usuario != usuario_antes
        cambia_correo = correo.lower() != correo_antes.lower()
        if cambia_usuario or correo != correo_antes:
            if not contrasena_actual:
                raise ValidationError({"contrasena_actual": ValidationError(PIDE_CONTRASENA, code="requerida")})
            comprobar_contrasena_actual(actual, contrasena_actual)
        unicidad.formar(alias, usuario=usuario if cambia_usuario else "", correo=correo if cambia_correo else "")
        otras = User._default_manager.using(alias).exclude(pk=actual.pk)
        errores = {}
        if cambia_usuario and otras.filter(**{f"{campo_usuario}__iexact": usuario}).exists():
            errores["usuario"] = ValidationError("Ese usuario ya es de otra cuenta.", code="usuario_repetido")
        if cambia_correo and correo and otras.filter(**{f"{campo_correo}__iexact": correo}).exists():
            errores["correo"] = ValidationError("Otra cuenta ya usa ese correo.", code="correo_repetido")
        if errores:
            raise ValidationError(errores)
        cambios = {campo_usuario: usuario, campo_correo: correo, "first_name": nombre.strip(),
                   "last_name": apellidos.strip()}  # fmt: skip
        cambios = {campo: valor for campo, valor in cambios.items() if hasattr(actual, campo)}
        for campo, valor in cambios.items():
            setattr(actual, campo, valor)
        try:
            actual.full_clean(exclude=[c for c in ("password", "last_login") if hasattr(actual, c)],
                              validate_unique=False)  # fmt: skip
        except ValidationError as error:
            nombres = {campo_usuario: "usuario", campo_correo: "correo", "first_name": "nombre",
                       "last_name": "apellidos"}  # fmt: skip
            raise ValidationError(
                {nombres.get(campo, campo): mensajes for campo, mensajes in error.message_dict.items()}
            ) from None
        try:
            with transaction.atomic(using=alias):
                actual.save(update_fields=list(cambios))
        except IntegrityError:
            raise ValidationError(
                {"usuario": ValidationError("Ese usuario ya es de otra cuenta.", code="usuario_repetido")}
            ) from None
    # Sin tocar la contraseña, el hash de la sesión no cambia: la sesión sigue abierta con el usuario nuevo.
    for campo, valor in cambios.items():
        setattr(cuenta, campo, valor)
    return cuenta


def cambiar_contrasena(cuenta, *, actual: str, nueva: str, confirmacion: str, request=None):
    """Cambia la contraseña propia pidiendo la actual (con su límite de intentos) y los AUTH_PASSWORD_VALIDATORS.
    La nueva tiene que ser distinta: si no, la temporal que conoce quien administra seguiría sirviendo. Quita la marca
    de contraseña temporal y, con `request`, deja abierta esta sesión (las demás de la cuenta se cierran)."""
    comprobar_contrasena_actual(cuenta, actual)
    if nueva != confirmacion:
        raise ValidationError({"confirmacion": ValidationError("Las contraseñas no coinciden.", code="no_coinciden")})
    if nueva == actual:
        raise ValidationError({"nueva": ValidationError("Usa una contraseña distinta de la actual.", code="misma")})
    try:
        validate_password(nueva, cuenta)
    except ValidationError as error:
        raise ValidationError({"nueva": error.messages}) from None
    cuenta.set_password(nueva)
    cuenta.save(update_fields=["password"])
    quitar_contrasena_temporal(cuenta, request)
    if request is not None:
        update_session_auth_hash(request, cuenta)
    return cuenta
