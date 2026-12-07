"""djangom.portal: un cliente externo entra a ver y pedir solo lo suyo. Estado: en incubación.

Origen: fina (`portal/`: invitación con enlace de un solo uso, contraseña, recuperación, revisión de documentos) y
coebsa (`comercial`: cuenta ligada a un contacto, solicitudes con estado). De ellos salen las reglas, no el modelo de
sesión: allá la cuenta es un usuario de Django con un rol «cliente» y aquí no es usuario de ninguna forma.

    INSTALLED_APPS += ["djangom.portal"]                # además: contactos, adjuntos, permisos, acciones, auditoria
    DJANGOM = {"PORTAL_URL_BASE": "https://portal.ejemplo.mx/portal",
               "PORTAL_RECURSOS": ("ventas", "estado_cuenta", "documentos", "solicitudes")}  # cada uno opcional
    path("portal/", include("djangom.portal.urls")),     # lo que ve el cliente
    path("crm/portal/", include("djangom.portal.urls_crm")),  # lo que usa el personal

Seguridad (la lee quien cambie algo aquí):

- Sesión aparte: `SesionPortal` y su propia cookie (`sesion.py`). Nunca toca `request.user` ni `django.contrib.auth`:
  una sesión del portal es anónima para el CRM y el admin, y una sesión del CRM es anónima para el portal.
- Negado por defecto: sin `registrar_recurso` no se ve nada. Lo ajeno da 404 con el mismo cuerpo que lo inexistente.
- Los campos que salen son los que el recurso nombró (`recursos.proyectar`); el objeto nunca llega a la plantilla.
- Tokens y sesiones se guardan como hash. La URL del correo sale de PORTAL_URL_BASE, nunca del encabezado Host.
- Límite de tasa por cuenta y por IP, contado sobre la bitácora `Acceso`; el correo se cuenta igual exista o no.
- Todo lo que entra del cliente corre en contexto contaminado y queda marcado (`contaminado`, `Adjunto.extra`).
- Lo que escribe un agente y lee el cliente (`portal.atender_solicitud`, `portal.revisar_documento`) no se aplica con el
  contexto contaminado, ni sobre un registro con `contaminado` por cualquier vía, sin confirmación de una persona. El CRM
  la declara; si no, la llamada se niega:
  `"ACCIONES_AGENTES": {..., "contaminado": {"confirmar": ["portal.atender_solicitud", "portal.revisar_documento"]}}`

Ajustes (DJANGOM): PORTAL_URL_BASE, PORTAL_RECURSOS, PORTAL_MARCA, PORTAL_PLANTILLA_BASE, PORTAL_COOKIE ("dm_portal"),
PORTAL_COOKIE_SEGURA (True), PORTAL_COOKIE_SAMESITE ("Strict"), PORTAL_CSP (dict como SECURE_CSP), PORTAL_SESION_HORAS
(12), PORTAL_SESION_INACTIVA_MIN (120), PORTAL_ENLACE_HORAS (72), PORTAL_RECUPERAR_HORAS (2), PORTAL_CONTRASENA_MIN
(10), PORTAL_TASA_VENTANA_MIN (15), PORTAL_TASA_POR_CUENTA (5), PORTAL_TASA_POR_IP (20), PORTAL_TASA_RECUPERAR (3),
PORTAL_ESCRITURAS_POR_HORA (30), PORTAL_CORREO_SEGUNDO_PLANO (True).
"""

__all__ = ["registrar_recurso"]


def __getattr__(nombre: str):
    if nombre == "registrar_recurso":
        from .recursos import registrar_recurso

        return registrar_recurso
    raise AttributeError(nombre)
