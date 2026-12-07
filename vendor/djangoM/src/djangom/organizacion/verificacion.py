"""El system check de ventas, compras y pagos. Vive aparte de la app para poder correr justo cuando la app falta."""

from django.apps import apps
from django.core.checks import Error, Tags, register

QUIENES = ("djangom.ventas", "djangom.compras", "djangom.pagos")


def falta_la_app(app_configs, **kwargs) -> list[Error]:
    if apps.is_installed("djangom.organizacion"):
        return []
    quienes = ", ".join(q for q in QUIENES if apps.is_installed(q))
    return [
        Error(
            f"{quienes} exige djangom.organizacion en INSTALLED_APPS.",
            hint='Agrega "djangom.organizacion" a INSTALLED_APPS y corre migrate. Con cero o una organización nada '
            "cambia a la vista.",
            id="djangom_organizacion.E001",
        )
    ]


def exigir_app() -> None:
    """Lo llama el ready() de cada módulo que la exige; registrar la misma función dos veces no la repite."""
    register(falta_la_app, Tags.compatibility)
