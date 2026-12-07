from django.apps import AppConfig
from django.conf import settings
from django.core import checks

MODULO = "portal"
# Lo que el personal administra; tokens y sesiones son credenciales del cliente, no registros con expediente.
_ADMINISTRA = ("CuentaPortal", "Acceso", "AdjuntoVisible", "RevisionDocumento", "Solicitud")


def _por_contacto(usuario, qs):
    """Un miembro del personal administra el portal solo de los contactos que puede ver."""
    from djangom import permisos
    from djangom.contactos.models import Contacto

    return qs.filter(contacto__in=permisos.visibles(usuario, Contacto))


def revisar_cookie(app_configs, **kwargs):
    """Con el mismo nombre que la cookie de sesión del CRM, una sesión pisaría a la otra."""
    from .sesion import nombre_cookie, samesite

    errores = []
    if nombre_cookie() in (settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME):
        errores.append(
            checks.Error("La cookie del portal no puede llamarse como la de sesión o CSRF.", id="djangom_portal.E001")
        )
    if samesite() not in ("Strict", "Lax"):
        errores.append(checks.Error("PORTAL_COOKIE_SAMESITE: usa Strict o Lax.", id="djangom_portal.E002"))
    return errores


def revisar_produccion(app_configs, **kwargs):
    from djangom.conf import ajuste

    avisos = []
    if not ajuste("PORTAL_COOKIE_SEGURA", True):
        avisos.append(checks.Warning("PORTAL_COOKIE_SEGURA está apagado.", id="djangom_portal.W001"))
    if not ajuste("PORTAL_URL_BASE", ""):
        avisos.append(checks.Warning("Sin PORTAL_URL_BASE no salen las invitaciones.", id="djangom_portal.W002"))
    if not settings.CSRF_COOKIE_SECURE:
        avisos.append(checks.Warning("El portal usa la cookie CSRF de Django: CSRF_COOKIE_SECURE=True.",
                                     id="djangom_portal.W003"))  # fmt: skip
    return avisos


class PortalConfig(AppConfig):
    name = "djangom.portal"
    label = "djangom_portal"
    verbose_name = "Portal de clientes"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.conf import ajuste

        from . import referencia

        # Módulo «portal», del personal: ver (cuentas, bitácora, bandejas) y editar (invitar, revocar, revisar, atender).
        # Ninguna cuenta del portal tiene rol: estos permisos nunca aplican a un cliente.
        permisos.registrar_modulo(MODULO, ajuste("PORTAL_NOMBRE", "Portal de clientes"),
                                  url="djangom_portal_crm:cuentas", modelos=[self.get_model(m) for m in _ADMINISTRA])  # fmt: skip
        for modelo in ("CuentaPortal", "RevisionDocumento", "Solicitud"):
            permisos.registrar_alcance(self.get_model(modelo), _por_contacto)
        checks.register(revisar_cookie, checks.Tags.security)
        checks.register(revisar_produccion, checks.Tags.security, deploy=True)
        referencia.activar(*ajuste("PORTAL_RECURSOS", ()))
