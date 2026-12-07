"""Por qué una venta pierde dinero (costo mayor al ingreso), sacado de lo que ya se registró: las partidas de la venta, el
costo con que cerraron, el costo real si ya se confirmó y, si la partida lleva acoplamiento, el peso de cada componente.

No adivina nada que no esté en los datos: cada motivo dice la partida, las cifras y la causa más probable para que quien
revisa sepa dónde mirar (un componente mal costeado, un costo real que superó al estimado, un costo de catálogo
desactualizado, un descuento global).
"""

from decimal import Decimal

from djangom.formato import dinero

from nucleo.montos import tipo_cambio_de

CERO = Decimal("0")
CENTAVO = Decimal("0.01")


def _unitario(partida) -> Decimal:
    """El costo por unidad que cuenta: el real si ya se confirmó; si no, con el que cerró la venta."""
    real = partida.costo_real_unitario
    return Decimal(real if real is not None else partida.costo_estimado_unitario or 0)


def _componentes_de(costo, partida):
    """Las piezas del acoplamiento de la partida de la cotización que corresponde a esta partida de costo, o []. Se
    empareja por posición y se confirma por descripción, para no atribuirle piezas de otra partida."""
    cotizacion = costo.cotizacion
    if cotizacion is None:
        return []
    originales = list(cotizacion.venta.partidas.order_by("orden", "pk").prefetch_related("componentes"))
    if not 1 <= partida.orden <= len(originales):
        return []
    original = originales[partida.orden - 1]
    if (original.descripcion or "").strip() != (partida.descripcion or "").strip():
        return []
    return list(original.componentes.all()), original


def _pesos(costo, partida):
    """[(pieza, su costo dentro de una unidad de la partida, en la moneda de la venta)] de mayor a menor, o []. Las
    piezas del acoplamiento ya son por unidad: no se dividen entre la cantidad de la partida."""
    encontrados = _componentes_de(costo, partida)
    if not encontrados:
        return []
    piezas, _ = encontrados
    destino = tipo_cambio_de(costo.moneda) or Decimal("1")
    pesos = []
    for c in piezas:
        en_pesos = c.cantidad * c.costo_unitario * (tipo_cambio_de(c.moneda) or CERO)
        pesos.append((c, (en_pesos / destino).quantize(CENTAVO)))
    return sorted(pesos, key=lambda par: par[1], reverse=True)


def _de_partida(costo, n, partida) -> dict | None:
    precio, unitario = Decimal(partida.precio_unitario or 0), _unitario(partida)
    moneda = costo.moneda
    nombre = (partida.descripcion or partida.codigo or "").strip().splitlines()[0][:48] if (
        partida.descripcion or partida.codigo) else "sin descripción"
    if precio <= 0 and unitario > 0:
        return {"clave": "sin_precio", "corto": f"Partida {n} sin precio",
                "texto": f"Partida {n} «{nombre}»: no tiene precio y cuesta {dinero(unitario, moneda)} por unidad."}
    if unitario <= precio:
        return None
    cifras = f"Partida {n} «{nombre}»: cuesta {dinero(unitario, moneda)} por unidad y se vende en {dinero(precio, moneda)}"
    estimado = Decimal(partida.costo_estimado_unitario or 0)
    if partida.costo_real_unitario is not None and unitario > estimado:
        return {"clave": "real_mayor", "corto": f"Partida {n}: el costo real superó al estimado",
                "texto": f"{cifras}. El costo real ({dinero(unitario, moneda)}) superó al estimado con que se cotizó "
                         f"({dinero(estimado, moneda)}): ¿la compra salió más cara o el costo capturado era bajo?"}
    pesos = _pesos(costo, partida)
    if pesos:
        pieza, peso = pesos[0]
        nombre_pieza = (pieza.descripcion or "componente").strip().splitlines()[0][:48]
        if peso > precio:
            return {"clave": "componente", "corto": f"Partida {n}: componente posiblemente mal costeado",
                    "texto": f"{cifras}. Su acoplamiento suma {dinero(unitario, moneda)}; el componente «{nombre_pieza}» "
                             f"por sí solo cuesta {dinero(peso, moneda)}: revisa si está bien costeado."}
        return {"clave": "acoplamiento", "corto": f"Partida {n}: el acoplamiento cuesta más que el precio",
                "texto": f"{cifras}. Su acoplamiento suma {dinero(unitario, moneda)} y el componente más caro es "
                         f"«{nombre_pieza}» ({dinero(peso, moneda)}): sube el precio o revisa los costos."}
    return {"clave": "costo_catalogo", "corto": f"Partida {n}: el costo del producto supera el precio",
            "texto": f"{cifras}. El costo del producto es mayor al precio cotizado: ¿el costo de catálogo está "
                     f"desactualizado o el precio quedó bajo?"}


def motivos(costo) -> list[dict]:
    """[{clave, corto, texto}] de por qué la venta tiene el costo por encima del ingreso; vacío si no está en pérdida.
    Uno por cada partida que cuesta más de lo que se vende y, si ninguna lo explica, la causa global."""
    ingreso = Decimal(costo.ingreso or 0)
    costo_total = costo.costo_real if costo.costo_real is not None else costo.costo_estimado
    if ingreso <= 0 or Decimal(costo_total or 0) <= ingreso:
        return []
    partidas = list(costo.partidas.all())
    salida = [m for n, p in enumerate(partidas, start=1) if (m := _de_partida(costo, n, p)) is not None]
    if salida:
        return salida
    bruto = sum((Decimal(p.cantidad) * Decimal(p.precio_unitario or 0) for p in partidas), CERO)
    moneda = costo.moneda
    if bruto > ingreso and bruto >= Decimal(costo_total or 0):
        descuento = bruto - ingreso
        return [{"clave": "descuento", "corto": "El descuento global deja el ingreso bajo el costo",
                 "texto": f"Ninguna partida pierde por sí sola, pero el descuento global ({dinero(descuento, moneda)}) deja "
                          f"el ingreso ({dinero(ingreso, moneda)}) por debajo del costo ({dinero(costo_total, moneda)})."}]
    return [{"clave": "total", "corto": "El costo total supera el ingreso",
             "texto": f"Ninguna partida pierde por sí sola, pero juntas cuestan {dinero(costo_total, moneda)} y el ingreso "
                      f"es de {dinero(ingreso, moneda)}: revisa las cantidades y el tipo de cambio."}]
