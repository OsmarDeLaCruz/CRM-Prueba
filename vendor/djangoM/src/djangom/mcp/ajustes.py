"""OAUTH2_PROVIDER recomendado para djangom.mcp. Sin modelos ni Django: se importa desde settings.py.

    from djangom.mcp.ajustes import oauth2_provider
    OAUTH2_PROVIDER = oauth2_provider()                      # o oauth2_provider(ACCESS_TOKEN_EXPIRE_SECONDS=1800)

Lo que fija y por qué (scout MCP, 2026-10-31): PKCE S256 obligatorio y sin «plain»; solo código de autorización y
refresh (sin implícito ni contraseña); refresh con rotación y protección contra reúso; `none` anunciado como método de
autenticación, porque Claude solo usa CIMD si lo ve; CIMD y DCR abiertos (DCR como respaldo, deprecado en la spec, con tope por IP: `dcr`);
`iss` en la respuesta (RFC 9207, ChatGPT lo usa para su callback fijo); loopback con cualquier puerto (Claude Code).
"""

SCOPE = "mcp"


def oauth2_provider(**cambios) -> dict:
    base = {
        "OAUTH2_VALIDATOR_CLASS": "djangom.mcp.validador.Validador",
        "SCOPES": {SCOPE: "Usar el CRM con tus permisos desde un agente de IA"},
        "DEFAULT_SCOPES": [SCOPE],
        "PKCE_REQUIRED": True,
        "COMPLIANT_BCP_RFC9700_PKCE_METHOD": True,
        "COMPLIANT_BCP_RFC9700_IMPLICIT_GRANT": True,
        "COMPLIANT_BCP_RFC9700_PASSWORD_GRANT": True,
        "COMPLIANT_BCP_RFC9700_AUTHZ_RESPONSE_ISS": True,
        "COMPLIANT_BCP_RFC9700_ACCESS_TOKEN_TRANSPORT": True,
        "ROTATE_REFRESH_TOKEN": True,
        "REFRESH_TOKEN_REUSE_PROTECTION": True,
        "ACCESS_TOKEN_EXPIRE_SECONDS": 3600,
        "REFRESH_TOKEN_EXPIRE_SECONDS": 30 * 24 * 3600,
        "AUTHORIZATION_CODE_EXPIRE_SECONDS": 60,
        "REQUEST_APPROVAL_PROMPT": "force",
        "ALLOW_LOCALHOST_LOOPBACK": True,
        # http solo para loopback: el validador rechaza http hacia cualquier otro host.
        "ALLOWED_REDIRECT_URI_SCHEMES": ["https", "http"],
        "OAUTH2_RESPONSE_TYPES_SUPPORTED": ["code"],
        "OAUTH2_GRANT_TYPES_SUPPORTED": ["authorization_code", "refresh_token"],
        "OAUTH2_TOKEN_ENDPOINT_AUTH_METHODS_SUPPORTED": ["none", "client_secret_post", "client_secret_basic"],
        "CIMD_ENABLED": True,
        "DCR_ENABLED": True,
        "DCR_REGISTRATION_PERMISSION_CLASSES": ("djangom.mcp.dcr.RegistroConTope",),  # abierto, con tope por IP
    }
    return {**base, **cambios}
