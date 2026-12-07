"""Context processor del marco: menú filtrado, marca del riel, empresa activa con su color y las empresas del selector.

Perezoso: un parcial de htmx que no pinta el marco no paga sus consultas.
"""

from functools import cached_property

from django.templatetags.static import static
from django.utils.html import format_html
from django.utils.safestring import SafeString
from djangom.ui.menu import Marca

from .color import FONDOS, declaraciones, declaraciones_oscuras, fondo
from .empresa import empresa_activa, empresas_de
from .marco import menu
from .models import RazonSocial
from .usuarios import ficha_de


def monograma(nombre: str) -> str:
    """Lo que se ve con el riel cerrado: el nombre corto si es de tres letras o menos (CDM, IFB), si no sus dos primeras."""
    nombre = "".join(nombre.split()).upper()
    return nombre if len(nombre) <= 3 else nombre[:2]


class Marco:
    def __init__(self, request):
        self.request = request

    @cached_property
    def menu(self) -> dict:
        return menu(self.request.user, self.request.path)

    @cached_property
    def empresa(self):
        return empresa_activa(self.request)

    @cached_property
    def marca(self) -> Marca:
        """La cabeza del riel: la empresa activa (su logo si lo tiene, si no su monograma), o el logo de COEBSA con
        «Todas las empresas»."""
        m = self.menu
        destino = m["inicio"] or m["portal"]
        nombre = self.empresa.nombre_corto if self.empresa else "COEBSA"
        detalle = None if self.empresa else "Todas las empresas"
        if self.empresa:
            imagen = self.empresa.logo.url if self.empresa.logo else None
        else:
            imagen = static("nucleo/marca/coebsa-logo.png")
        return Marca(monograma(nombre), nombre, detalle if m["inicio"] else None, destino.href if destino else "/",
                     imagen=imagen)

    @cached_property
    def tokens_color(self) -> str:
        """Los tokens --dm-* de la empresa activa, para el :root del marco; con «Todas», los de COEBSA, que da la marca
        del grupo. Vacío si no hay color."""
        if self.empresa:
            return declaraciones(self.empresa.color_primario)
        color = RazonSocial.objects.filter(prefijo_folios="COE").values_list("color_primario", flat=True).first()
        return declaraciones(color or "")

    @cached_property
    def ficha(self):
        return ficha_de(self.request.user)

    @cached_property
    def color_fondo(self) -> str:
        """El color base de fondo que la cuenta eligió; vacío es «según la empresa»."""
        return self.ficha.color_fondo if self.ficha else ""

    @cached_property
    def barra_fija(self) -> bool:
        """El riel abierto con rótulos desde 1200 px (nucleo.css); sin ficha, fija, como antes de poder soltarla."""
        return self.ficha.barra_fija if self.ficha else True

    @cached_property
    def tema_oscuro(self) -> bool:
        """El modo oscuro que la cuenta eligió (sin ficha, el claro de siempre)."""
        return self.ficha.tema_oscuro if self.ficha else False

    @cached_property
    def estilo(self) -> SafeString:
        """El :root del marco: tokens de la marca y el fondo (de la cuenta, de la empresa activa o el crema de «Todas»). En
        modo oscuro, la paleta oscura con la marca aclarada; el color de fondo que la cuenta eligió se contempla y el
        predeterminado («según la empresa») no."""
        color = self.empresa.color_primario if self.empresa else ""
        if self.tema_oscuro:
            marca = color or RazonSocial.objects.filter(prefijo_folios="COE").values_list("color_primario", flat=True).first()
            return declaraciones_oscuras(marca or "", self.color_fondo)
        return format_html("{} --dm-fondo: {};", self.tokens_color, fondo(color, self.color_fondo))

    @cached_property
    def fondos(self) -> list[tuple[str, str, str]]:
        """Las muestras del menú de cuenta: (nombre, color base, tono que se verá)."""
        return [(nombre, base, fondo("", base)) for _, nombre, base in FONDOS]

    @cached_property
    def empresas_asignadas(self) -> bool:
        """Con empresas asignadas a la cuenta el selector no ofrece «Todas»."""
        return empresas_de(self.request.user) is not None

    @cached_property
    def empresas(self) -> list:
        asignadas = empresas_de(self.request.user)
        return list(RazonSocial.objects.activas()) if asignadas is None else asignadas


def marco(request):
    usuario = getattr(request, "user", None)
    if usuario is None or not usuario.is_authenticated:
        return {}
    return {"marco": Marco(request)}
