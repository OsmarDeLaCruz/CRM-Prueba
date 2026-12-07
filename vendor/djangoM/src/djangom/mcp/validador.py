"""Validador de DOT para djangom.mcp: liga la concesión al código y a la familia de tokens, y no deja http fuera de
loopback. Va en OAUTH2_PROVIDER["OAUTH2_VALIDATOR_CLASS"] (ver `ajustes`)."""

from urllib.parse import urlsplit

from oauth2_provider.oauth2_validators import OAuth2Validator

from . import concesiones

LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class Validador(OAuth2Validator):
    def validate_redirect_uri(self, client_id, redirect_uri, request, *args, **kwargs):
        partes = urlsplit(redirect_uri or "")
        if partes.scheme == "http" and partes.hostname not in LOOPBACK:
            return False
        return super().validate_redirect_uri(client_id, redirect_uri, request, *args, **kwargs)

    def _create_authorization_code(self, request, code, expires=None):
        grant = super()._create_authorization_code(request, code, expires)
        pk = getattr(request, "djangom_concesion", None)
        concesiones.ligar_codigo(pk, request.user, request.client, code["code"])
        return grant

    def _save_bearer_token(self, token, request, *args, **kwargs):
        resultado = super()._save_bearer_token(token, request, *args, **kwargs)
        if request.grant_type == "authorization_code" and token.get("refresh_token") and request.code:
            concesiones.ligar_familia(request.code, request.client, token["refresh_token"])
        return resultado
