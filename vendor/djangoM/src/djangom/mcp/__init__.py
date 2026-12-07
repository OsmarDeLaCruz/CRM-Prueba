"""Conector MCP remoto: Claude y ChatGPT operan el catálogo de acciones con OAuth 2.1 y los permisos del usuario.

App de Django (`djangom.mcp`, label `djangom_mcp`), extra `mcp` (django-oauth-toolkit, BSD). En el proyecto:

    INSTALLED_APPS += ["oauth2_provider", "djangom.mcp"]
    from djangom.mcp.ajustes import oauth2_provider
    OAUTH2_PROVIDER = oauth2_provider()
    path("", include("djangom.mcp.urls")); path("o/", include("djangom.mcp.urls_oauth"))
    path("agentes/", include("djangom.mcp.urls_crm"))

- `urls`: `POST /mcp` (JSON-RPC a mano, `protocolo`; spec 2026-07-28 sin sesión más `initialize` de 2025-11-25) y los
  .well-known (RFC 9728 en raíz y sub-ruta, RFC 8414).
- `urls_oauth`: authorize con consentimiento propio (`vistas_oauth`), token, revoke y DCR; CIMD por DOT.
- `concesiones`: la concesión guarda el alcance que la persona marcó y se liga a la familia de refresh tokens;
  cada llamada corre en `contexto.usar(via="mcp", token_id="oauth:<concesión>", alcance=...)`.
- `herramientas`: una herramienta por acción visible; `nombre_herramienta` es el único mapeo de nombres.

Ajustes (`DJANGOM`): MCP_RECURSO (URL pública del MCP detrás de un proxy), MCP_ORIGENES (Origin extra permitidos),
MCP_CUERPO_MAX (1_000_000 bytes), MCP_SEPARADOR ("__" de fábrica, o "."), MCP_NOMBRE, MCP_URL_CONFIRMACIONES.
"""
