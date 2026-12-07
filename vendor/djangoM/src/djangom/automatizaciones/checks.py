from django.core import checks
from django.db import DatabaseError, connections


def revisar_bots_sin_alcance(app_configs=None, databases=None, **kwargs):
    """W001: un bot activo sin alcance no usa ninguna acción del CRM (negación por defecto, ver `chatbot`).
    Consulta la base, así que solo corre cuando el comando la nombra (`migrate`, `check --database`)."""
    from .models import Bot

    avisos = []
    for alias in databases or ():
        try:
            nombres = [b.nombre for b in Bot.objects.using(alias).filter(activo=True) if not b.alcance]
        except DatabaseError:  # tabla aún sin migrar
            connections[alias].close_if_unusable_or_obsolete()
            continue
        if nombres:
            avisos.append(checks.Warning(
                f"Bots activos sin alcance: {', '.join(sorted(nombres))}. Sin alcance un bot no usa acciones del CRM.",
                hint='Dale a cada uno un alcance explícito ({"ver": [...], "mover": [...]}) o déjalo así a propósito.',
                id="djangom_automatizaciones.W001",
            ))  # fmt: skip
    return avisos
