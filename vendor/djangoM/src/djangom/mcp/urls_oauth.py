"""Servidor de autorización (DOT) con la pantalla de consentimiento de djangom.mcp. Namespace `oauth2_provider`,
porque los metadatos de DOT arman sus URLs con él: `path("o/", include("djangom.mcp.urls_oauth"))`."""

from django.urls import path
from oauth2_provider import views

from .vistas_oauth import Autorizar

app_name = "oauth2_provider"

urlpatterns = [
    path("authorize/", Autorizar.as_view(), name="authorize"),
    path("token/", views.TokenView.as_view(), name="token"),
    path("revoke_token/", views.RevokeTokenView.as_view(), name="revoke-token"),
    path("register/", views.DynamicClientRegistrationView.as_view(), name="dcr-register"),
    path(
        "register/<str:client_id>/",
        views.DynamicClientRegistrationManagementView.as_view(),
        name="dcr-register-management",
    ),
]
