"""Lo que usa el personal, con sesión del CRM: `path("crm/portal/", include("djangom.portal.urls_crm"))`."""

from django.urls import path

from . import vistas_crm as v

app_name = "djangom_portal_crm"

urlpatterns = [
    path("", v.cuentas, name="cuentas"),
    path("invitar/", v.invitar, name="invitar"),
    path("cuentas/<int:pk>/", v.cuenta, name="cuenta"),
    path("cuentas/<int:pk>/reenviar/", v.reenviar, name="reenviar"),
    path("cuentas/<int:pk>/revocar/", v.revocar, name="revocar"),
    path("cuentas/<int:pk>/reactivar/", v.reactivar, name="reactivar"),
    path("adjuntos/<int:pk>/visible/", v.visible, name="visible"),
    path("documentos/", v.documentos, name="documentos"),
    path("documentos/<int:pk>/revisar/", v.revisar, name="revisar"),
    path("solicitudes/", v.solicitudes, name="solicitudes"),
    path("solicitudes/<int:pk>/", v.solicitud, name="solicitud"),
    path("solicitudes/<int:pk>/atender/", v.atender, name="atender"),
]
