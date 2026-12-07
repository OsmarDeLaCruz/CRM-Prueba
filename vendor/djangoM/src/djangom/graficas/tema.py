"""Paleta y tipografía de las gráficas: neutras por defecto, la marca la pone el proyecto.

Tres niveles, de menor a mayor precedencia:

1. `Tema()`: grises y un azul genérico. Toda barra a 3:1 o más sobre blanco (WCAG 1.4.11, objetos gráficos).
2. `DJANGOM["GRAFICAS_TEMA"]` en los settings: un `Tema` completo o un dict con solo los campos que cambian.
3. `tema=` en cada función de dibujo: para una gráfica que va distinta del resto.
"""

from dataclasses import dataclass, field, fields, replace

from djangom.conf import ajuste


@dataclass(frozen=True)
class EstadoSemaforo:
    """Un estado del semáforo: fondo, tinta y glifo (forma además de color: el color nunca va solo)."""

    fondo: str
    tinta: str
    glifo: str  # check | x | reloj | guion | "" (sin glifo)
    etiqueta: str
    borde: str = ""


def _semaforo() -> dict[str, EstadoSemaforo]:
    return {
        "cumplida": EstadoSemaforo("#e7f5ec", "#1f7a45", "check", "Cumplida"),
        "no_cumplida": EstadoSemaforo("#fbe9e7", "#b3261e", "x", "No cumplida"),
        "en_curso": EstadoSemaforo("#fdf3e1", "#8a5300", "reloj", "En curso", borde="#d97706"),
        "futuro": EstadoSemaforo("#f7f8fa", "#4b5563", "", "Por venir"),
        "sin_meta": EstadoSemaforo("#eef0f3", "#4b5563", "guion", "Sin meta"),
    }


@dataclass(frozen=True)
class Tema:
    """Colores y fuente de todas las gráficas.

    - `serie`: colores de las series en orden. El primero es la serie única (columnas, rieles); el segundo marca
      las columnas parciales y la serie de abajo de la divergente; la apilada y las barras con varios colores
      recorren la tupla.
    - `embudo`: un color por paso, del más oscuro al más claro (se repite si hay más pasos).
    - `rejilla` y `base`: líneas del eje y la del 0. `fondo`: la franja de lo que está por venir. `riel`: la pista
      gris de las barras horizontales.
    - `texto`: ejes y etiquetas chicas (4.5:1 o más). `tinta`: cifras y etiquetas fuertes.
    """

    serie: tuple[str, ...] = ("#2563eb", "#0891b2", "#64748b", "#1e3a8a", "#0d9488", "#7c3aed")
    embudo: tuple[str, ...] = ("#1e3a8a", "#1e40af", "#1d4ed8", "#2563eb", "#0284c7")
    rejilla: str = "#e5e7eb"
    base: str = "#d1d5db"
    fondo: str = "#f3f4f6"
    riel: str = "#eef0f3"
    texto: str = "#4b5563"
    tinta: str = "#111827"
    fuente: str = "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif"
    semaforo: dict[str, EstadoSemaforo] = field(default_factory=_semaforo)


_CAMPOS = {f.name for f in fields(Tema)}


def _de_dict(cambios: dict) -> Tema:
    """Un `Tema` con los campos de `cambios` sobre el neutro. Un campo que no existe truena (TypeError): una
    errata en los settings no debe pasar callada a una gráfica con los colores de fábrica."""
    desconocidos = set(cambios) - _CAMPOS
    if desconocidos:
        raise TypeError(f"GRAFICAS_TEMA trae campos que Tema no tiene: {', '.join(sorted(desconocidos))}")
    valores = dict(cambios)
    for nombre in ("serie", "embudo"):
        if nombre in valores:
            valores[nombre] = tuple(valores[nombre])
    if "semaforo" in valores:
        valores["semaforo"] = {**_semaforo(), **valores["semaforo"]}
    return replace(Tema(), **valores)


def tema_actual(tema: Tema | None = None) -> Tema:
    """El tema que manda: el del argumento, el de `DJANGOM["GRAFICAS_TEMA"]` o el neutro.

    Se lee en cada llamada, no al importar: así `override_settings` y un cambio de settings en pruebas aplican.
    """
    if tema is not None:
        return tema
    configurado = ajuste("GRAFICAS_TEMA", None)
    if configurado is None:
        return Tema()
    if isinstance(configurado, Tema):
        return configurado
    return _de_dict(configurado)
