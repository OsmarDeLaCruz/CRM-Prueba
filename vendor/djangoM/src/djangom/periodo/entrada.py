"""El periodo como entrada de una acción. `PeriodoIn` vive en `djangom.acciones` (una sola definición); aquí queda la
forma en que una acción devuelve el periodo que aplicó.

    from djangom.acciones import PeriodoIn

    class ListaIn(PeriodoIn):
        q: str = ""
"""


def periodo_a_json(periodo) -> dict | None:
    return None if periodo is None else {"desde": periodo.desde, "hasta": periodo.hasta, "etiqueta": periodo.etiqueta}
