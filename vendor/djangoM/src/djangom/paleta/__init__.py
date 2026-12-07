"""Paleta de comandos (⌘K), búsqueda global y atajos de teclado para cualquier CRM server-rendered.

App de Django (`djangom.paleta`, label `djangom_paleta`).

    INSTALLED_APPS = [..., "djangom.paleta"]
    urlpatterns = [..., path("paleta/", include("djangom.paleta.urls"))]

    # en el ready() de una app del proyecto
    from djangom import paleta, permisos
    from djangom.texto import buscar

    @paleta.registrar_fuente("fianzas", "Fianzas", icono="shield", permiso="fianzas.ver")
    def fianzas(request, q):
        qs = buscar(permisos.visibles(request.user, Fianza.objects.all()), q, ["numero", "fiado__nombre"])
        for f in qs.select_related("fiado")[: paleta.limite()]:
            yield paleta.Resultado(f.numero, f.get_absolute_url(), detalle=f.fiado.nombre)

    {% load djangom_paleta %}
    {% paleta_disparador %}      en la barra superior: «Buscar o ejecutar… ⌘K»
    {% paleta %}                 una vez, al final del <body>: el <dialog>, su CSS y su JS

En el navegador la paleta junta tres grupos: «En esta página» (todo elemento con `data-dm-comando`; ↵ le hace clic),
lo que respondan las fuentes del servidor y «Ir a» (enlaces con `data-dm-ir`). `data-dm-atajo="c"` en cualquiera de
ellos lo deja a dos teclas: `g` y luego `c`. `?` lista los atajos. Contrato completo en el comentario de paleta.js.

Permisos: la paleta no decide qué ve cada quien. Lo de la página ya lo filtró la plantilla (el botón que el rol no ve
no está en el DOM); cada fuente filtra sus filas con `request` (`permisos.visibles`) y `permiso=` la oculta entera a
quien no tenga el módulo. Una fuente que lanza una excepción va al log `djangom.paleta` y no tumba a las demás.

Ajustes (`DJANGOM`): PALETA_MAX_POR_FUENTE (5), PALETA_MIN_CARACTERES (2).
"""

from ._registro import Fuente, Resultado, buscar, fuentes, limite, minimo, quitar_fuente, registrar_fuente

__all__ = ["Fuente", "Resultado", "buscar", "fuentes", "limite", "minimo", "quitar_fuente", "registrar_fuente"]
