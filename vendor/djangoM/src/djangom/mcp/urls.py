"""El endpoint MCP y los documentos .well-known. Se monta en la RAÍZ del urls.py del proyecto (RFC 8414 y 9728 los
buscan ahí):

    path("", include("djangom.mcp.urls")),          # mcp, .well-known/oauth-*
    path("o/", include("djangom.mcp.urls_oauth")),  # authorize/, token/, revoke_token/, register/
    path("agentes/", include("djangom.mcp.urls_crm")),  # conexiones/
"""

from django.urls import path
from oauth2_provider.views import OAuthServerMetadataView

from . import vistas

app_name = "djangom_mcp"

urlpatterns = [
    path("mcp", vistas.mcp, name="mcp"),  # sin diagonal final: es la URL que la persona escribe en Claude o ChatGPT
    path(".well-known/oauth-protected-resource", vistas.RecursoProtegido.as_view(), name="prm"),
    path(".well-known/oauth-protected-resource/<path:ruta>", vistas.RecursoProtegido.as_view(), name="prm_ruta"),
    path(".well-known/oauth-authorization-server", OAuthServerMetadataView.as_view(), name="metadatos"),
]
