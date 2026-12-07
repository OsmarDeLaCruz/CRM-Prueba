"""Catálogo de componentes de referencia: una página viva por componente en `/muestra/c/<nombre>/`.

Cada componente es un módulo de este paquete (`tests/componentes/<nombre>.py`) que se descubre solo: nadie edita una
lista central. Un nombre que empieza con «_» no es componente. El módulo define:

- `TITULO` (str) y `RESUMEN` (str, una oración): lo que muestra el índice `/muestra/c/`.
- `urlpatterns`: rutas relativas a `/muestra/c/<nombre>/`; la de `""` es la página del componente (obligatoria).
  Puede sumar las de su urlconf de pruebas (`*tablero_urls.urlpatterns`) para los endpoints que pide su JS.
- `RAIZ` (opcional): rutas que van en la raíz del sitio, para un JS o un service worker que pide rutas absolutas.
- Una o más clases de prueba sobre `Pagina` (abajo); `tests/test_componentes.py` las carga con `load_tests`.

Las vistas viven en el módulo; la plantilla, en `tests/templates/componentes/<nombre>.html` (extiende
`componentes/_base.html`). El contrato (doc por componente, secciones fijas, página que responde) lo revisa
`tests/test_componentes.py`. Detalle en docs/componentes/README.md.
"""

import importlib
import os
import pkgutil
from pathlib import Path
from types import ModuleType

from django.test import override_settings

from djangom.pruebas import navegador

URLCONF = "tests.componentes_urls"
PREFIJO = "/muestra/c/"
ANCHOS = (320, 390, 1200)


def nombres() -> list[str]:
    """Los componentes del catálogo, en orden alfabético: cada módulo de este paquete que no empieza con «_»."""
    return sorted(m.name for m in pkgutil.iter_modules(__path__) if not m.name.startswith("_") and not m.ispkg)


def modulos() -> dict[str, ModuleType]:
    return {nombre: importlib.import_module(f"{__name__}.{nombre}") for nombre in nombres()}


def ruta(nombre: str) -> str:
    return f"{PREFIJO}{nombre}/"


@override_settings(ROOT_URLCONF=URLCONF)
class Pagina(navegador.EnNavegador):
    """Prueba en Chromium de la página de un componente. La subclase da `componente` (el nombre del módulo)."""

    componente: str = ""

    def abrir_pagina(self, sufijo: str = "", usuario=None, pagina=None):
        return self.abrir(ruta(self.componente) + sufijo, usuario=usuario, pagina=pagina)

    def caja(self, selector: str, pagina=None) -> dict:
        """x, y, ancho y alto del primer elemento de `selector`, redondeados a 0.1 px (para comparar antes y después)."""
        caja = (pagina or self.pagina).locator(selector).first.bounding_box()
        return {k: round(v, 1) for k, v in caja.items()}

    def capturas(self, sufijo: str = "", alto: int = 900, preparar=None) -> list[Path]:
        """Con DJANGOM_CAPTURAS=<carpeta>, la página completa a 320, 390 y 1200 px en
        `<carpeta>/componentes/<nombre>-<ancho>.png`. `preparar(pagina)` corre tras cargar (abrir un diálogo, etc.).
        Sin la variable no hace nada y devuelve []."""
        carpeta = os.environ.get("DJANGOM_CAPTURAS")
        if not carpeta:
            return []
        destino = Path(carpeta) / "componentes"
        destino.mkdir(parents=True, exist_ok=True)
        hechas = []
        for ancho in ANCHOS:
            p = self.nueva_pagina()
            try:
                p.set_viewport_size({"width": ancho, "height": alto})
                self.abrir_pagina(sufijo, pagina=p)
                if preparar:
                    preparar(p)
                p.wait_for_timeout(300)  # transiciones de entrada y fuentes
                archivo = destino / f"{self.componente}{'-' + sufijo.strip('/?=&') if sufijo else ''}-{ancho}.png"
                p.screenshot(path=str(archivo), full_page=True)
                hechas.append(archivo)
            finally:
                p.close()
        return hechas
