"""Piezas de seguridad compartidas: IP real detrás del proxy y el validador de contraseña parecida a la cuenta.

django-axes es opcional (no es dependencia de djangoM). Para limitar los intentos de login, el proyecto lo instala y
lo configura así (lo probado en cimejal y Creativo):

    INSTALLED_APPS += ["axes"]
    MIDDLEWARE += ["axes.middleware.AxesMiddleware"]   # después de SesionRequeridaMiddleware
    AUTHENTICATION_BACKENDS = ["axes.backends.AxesStandaloneBackend", "django.contrib.auth.backends.ModelBackend"]
    AXES_FAILURE_LIMIT = 5
    AXES_COOLOFF_TIME = timedelta(minutes=15)
    AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
    AXES_RESET_ON_SUCCESS = True
    # Un intento durante el bloqueo no lo alarga: la página promete 15 minutos (el default de axes los reinicia).
    AXES_RESET_COOL_OFF_ON_FAILURE_DURING_LOCKOUT = False
    AXES_CLIENT_IP_CALLABLE = "djangom.web.seguridad.ip_cliente"
    AXES_ENABLED = not PRUEBAS   # en la suite, axes estorba a los logins de prueba

Con axes configurado, djangom.web.vistas.Entrar avisa el límite en la pantalla de login y
djangom.web.contrasena_temporal.marcar_contrasena_temporal quita el bloqueo de la cuenta.
"""

from django.conf import settings
from django.contrib.auth.password_validation import UserAttributeSimilarityValidator
from django.core.exceptions import ValidationError

from ..conf import ajuste


def _proxies_de_confianza() -> int:
    """`DJANGOM["WEB_PROXIES_DE_CONFIANZA"]`: cuántos proxies propios agregan X-Forwarded-For delante de Django.

    0 (el defecto sin proxy) no lee el encabezado. Si el proyecto no lo fija, se respeta el TRUST_X_FORWARDED_FOR
    que ya usaban cimejal y Creativo (True = 1 proxy, Traefik en Coolify).
    """
    return int(ajuste("WEB_PROXIES_DE_CONFIANZA", 1 if getattr(settings, "TRUST_X_FORWARDED_FOR", False) else 0))


def ip_cliente(request) -> str:
    """IP de quien hace la petición, para el límite de intentos de login (django-axes, AXES_CLIENT_IP_CALLABLE).

    Detrás de un proxy, REMOTE_ADDR es el proxy: la IP real es la que agregó el proxy de confianza más lejano, la
    n-ésima desde el final de X-Forwarded-For con n proxies. Solo se lee ese encabezado si hay proxies de confianza;
    si no, un cliente podría inventarlo para esquivar el bloqueo. Lo que el cliente puso antes se ignora.
    """
    proxies = _proxies_de_confianza()
    if proxies > 0:
        reenviado = request.META.get("HTTP_X_FORWARDED_FOR", "")
        ips = [ip.strip() for ip in reenviado.split(",") if ip.strip()]
        if ips:
            return ips[-min(proxies, len(ips))]
    return request.META.get("REMOTE_ADDR", "")


class ContrasenaParecidaALaCuenta(UserAttributeSimilarityValidator):
    """El validador de similitud de Django (AUTH_PASSWORD_VALIDATORS) con un texto que se lee bien.

        AUTH_PASSWORD_VALIDATORS = [{"NAME": "djangom.web.seguridad.ContrasenaParecidaALaCuenta"}, ...]

    El de Django en es-MX sale mal formado: «La contraseña es muy similar a  nombre de usuario.» (doble espacio,
    sin artículo) o «… a  Dirección de correo electrónico.» (cimejal r=15). Aquí se nombra el dato con su artículo.
    Dice «de la cuenta» y no «tu»: en un alta o un restablecimiento es otra persona quien escribe la contraseña.
    La regla es la de Django: cada dato se compara por separado, en el orden de `user_attributes`.
    """

    DATOS = {"username": "al usuario", "first_name": "al nombre", "last_name": "al apellido", "email": "al correo"}

    def validate(self, password, user=None):
        for atributo in self.user_attributes:
            try:
                UserAttributeSimilarityValidator((atributo,), self.max_similarity).validate(password, user)
            except ValidationError:
                raise ValidationError(
                    self.get_error_message(),
                    code="password_too_similar",
                    params={"dato": self.DATOS.get(atributo, "a los datos")},
                ) from None

    def get_error_message(self):
        return "Se parece demasiado %(dato)s de la cuenta; elige otra."

    def get_help_text(self):
        return "Que no se parezca al usuario, nombre, apellido ni correo de la cuenta."
