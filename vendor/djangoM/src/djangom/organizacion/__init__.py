"""Varias razones sociales en un mismo CRM: cada documento pertenece a una; con cero o una, nada cambia a la vista.

Estado: en incubación (ver docs/dominio.md). Origen: coebsa (`nucleo.RazonSocial`, `nucleo.empresa`, `nucleo.folios`:
empresa activa en sesión, «Todas» no filtra, una serie por razón social) y cimejal (`crm/permisos.py`: alcance por
organización y contención, nadie da lo que no tiene).

App de Django (`djangom.organizacion`, label `djangom_organizacion`). `ventas`, `compras` y `pagos` la exigen.

    INSTALLED_APPS = [..., "djangom.organizacion", "djangom.ventas", ...]
    MIDDLEWARE = [..., "django.contrib.auth.middleware.AuthenticationMiddleware",
                  "djangom.organizacion.middleware.OrganizacionMiddleware", ...]
    DJANGOM = {"DOCUMENTOS_EMISOR_DE": "djangom.organizacion.emisor_de"}    # cada PDF con los datos de la suya
    path("organizaciones/", include("djangom.organizacion.urls"))

    class Remision(PorOrganizacion, models.Model): ...      # alcance por fila incluido
    remisiones = de_organizacion(permisos.visibles(usuario, Remision))      # la activa; sin activa, sin tocar
    organizacion = para_alta(usuario)                       # la que lleva un documento nuevo
    cache.get_or_set(clave_con_alcance(usuario, "gestoras", version), calcular)   # nunca una llave global

    {% load djangom_organizacion %}{% selector_organizacion %}              # no pinta nada con menos de dos opciones

Reglas:

- **Alcance por fila**: quien no es administrador ve lo de sus membresías. Con una sola organización activa no hace falta
  membresía. Un documento sin organización (el de antes de crearla) lo ve quien vea el módulo, en cualquier organización,
  hasta que `organizacion.asignar_huerfanos` le ponga una. Lo ajeno da 404, también por vía de agente.
- **Activa**: se elige por sesión; sin elegir, «Todas» no filtra (como coebsa). La da `contexto.usar(organizacion=pk)`; la
  pone el middleware en la web y `acciones.ejecutar` en una vía de agente, que la elige por credencial con
  `organizacion.elegir`. Quien solo tiene una trabaja con ella sin elegir. Cambiar la activa exige `organizacion.ver`.
- **Alta**: un documento nuevo lleva la activa. Sin activa, la única posible; con varias, es un error que pide elegir, no
  la primera en silencio: es un documento fiscal y dinero.
- **Dinero**: un cobro no reparte entre documentos de distinta organización ni un anticipo se aplica a otra.
- **Folios**: `prefijo_folios` vacío deja la serie de siempre; con prefijo, serie propia (`cotizaciones-coe`).
- **Compartidos**: contactos y catálogo no llevan organización.

Ajustes (`DJANGOM`): ORGANIZACION_NOMBRE («Organizaciones»), ORGANIZACION_LOGO_MAX_KB (512).
"""

_PEREZOSOS = {
    "PorOrganizacion": "mixin",
    "activa": "activa",
    "clave_con_alcance": "activa",
    "de_organizacion": "activa",
    "emisor_de": "emisor",
    "opciones_de": "activa",
    "organizacion_comun": "activa",
    "para_alta": "activa",
}

__all__ = sorted(_PEREZOSOS)


def __getattr__(nombre: str):
    modulo = _PEREZOSOS.get(nombre)
    if modulo is None:
        raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
    from importlib import import_module

    return getattr(import_module(f".{modulo}", __name__), nombre)
