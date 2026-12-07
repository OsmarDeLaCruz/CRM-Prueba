"""Comisiones: reglas con vigencia, cálculo por mes con cierre, reversas, ajustes con motivo y reportes, sin giro.

Estado: en incubación (docs/dominio.md). Saca lo común a dos CRM en uso: regla o esquema con vigencia, gana la más
específica, base y porcentaje congelados al calcular, recalcular sin duplicar y mes como unidad contable. Cierre y marcar
pagada vienen del segundo; vigencia sin solapes, del primero.

App de Django (`djangom.comisiones`, label `djangom_comisiones`). Depende de djangom.organizacion, djangom.permisos,
djangom.auditoria, djangom.acciones, djangom.periodo, djangom.exportar (extra `excel`), djangom.web, djangom.ui y
djangom.pagos (y por él djangom.ventas): lo pagado es una fila ahí.

    INSTALLED_APPS = [..., "djangom.organizacion", "djangom.ventas", "djangom.pagos", "djangom.comisiones"]
    urlpatterns = [..., path("comisiones/", include("djangom.comisiones.urls"))]

    from djangom import acciones
    from djangom.comisiones.fuentes import Base, registrar_fuente

    registrar_fuente("polizas", "Pólizas pagadas", bases=mis_bases, revertidas=mis_revertidas)   # en el ready() del CRM
    acciones.ejecutar("comisiones.calcular", usuario, {"mes": "2026-10"})
    acciones.ejecutar("comisiones.cerrar_periodo", usuario, {"mes": "2026-10"})
    acciones.ejecutar("comisiones.marcar_pagadas", usuario, {"ids": [1, 2], "referencia": "PAG-000123"})

Quien escriba desde Python usa acciones: `servicios.py` no publica los eventos que publica el ejecutor.

Fuente: lo único que sabe de un giro. `bases(desde, hasta, organizacion)` da una `Base` por cada cosa que comisiona (clave
estable, fecha, monto, comisionista, categoria); `revertidas(claves)` dice cuáles se revirtieron y cuándo. Referencia:
`fuente_cobros`, los cobros de `djangom.pagos` sobre ventas, sin impuestos y en moneda base, para el vendedor de la venta;
un reverso de pagos revierte su comisión. Toma solo lo de la organización que se calcula: un cobro sin organización entra
hasta que `organizacion.asignar_huerfanos` le ponga una, y mientras tanto `comisiones.calcular` los cuenta en
`sin_organizacion`, sin que cambie ningún monto.

Regla: a quién (comisionista o general), de qué fuente y categoría, porcentaje o monto fijo, y de cuándo a cuándo. Cuál
gana: `calculo.Reglas`. El cálculo de dinero vive solo en `calculo.monto_de`.

Comisión: tabla de filas que no se reescriben ni se borran (`models`). Una corrección es otra fila: `reversa` con el monto
contrario y `revierte` apuntando a la original. Recalcular un mes abierto compara cada base contra su fila vigente: si
igual, nada; si cambió (monto, regla, persona), reversa y fila nueva; si desapareció o se revirtió, reversa. La reversa
cae en el mes que se recalcula, que siempre está abierto; por eso un mes cerrado no recibe filas y sus números no cambian.
Una base revertida después del cierre se descuenta al recalcular un mes abierto posterior.

Periodo: un mes por organización, abierto hasta que se cierra. Solo cierra un mes terminado, y no recalcula: correr
`comisiones.calcular` antes. Reabrir pide motivo. El cierre no borra ni cambia filas; lo pagado sigue pagado.

Ajuste: fila de tipo `ajuste`, con motivo y bitácora, en un mes abierto. Se corrige con `comisiones.revertir_ajuste`.

Pagada: `marcar_pagadas` crea en su transacción una fila de `djangom.pagos` por persona y organización, por su neto, y la
liga en `Comision.pago`; ese dinero aparece en la caja. Solo se paga lo de un mes cerrado. Una fila revertida sin pagar y su
reversa no se pagan: se anulan entre sí. La reversa de una fila ya pagada sí, y se descuenta del pago siguiente; un neto
negativo por persona se rechaza y un neto en cero marca sin mover dinero. Revertir ese pago, desde aquí
(`comisiones.revertir_pago`) o desde pagos, deja sus filas sin pagar. Pagar pide además «pagos.administrar». Lo marcado
pagado antes de esta liga se queda como histórico, con su referencia y sin `pago`: esa referencia puede ser nómina o una
transferencia ya contada en otro lado, y una migración no inventa dinero; se corrige con `desmarcar_pagadas`.

Sin conciliación con un tercero: solo uno de los dos orígenes la usa.

Permisos, módulo «comisiones»: ver (las suyas: lo ajeno da 404) y administrar (todas, reglas, calcular, cerrar, ajustes,
marcar pagadas).

Eventos: comisiones.calculadas, comisiones.periodo_cerrado, comisiones.periodo_reabierto, comisiones.ajustada,
comisiones.ajuste_revertido, comisiones.pagadas, comisiones.pago_revertido, comisiones.pago_desmarcado, comisiones.regla_creada,
comisiones.regla_editada y comisiones.regla_eliminada.

Ajustes (`DJANGOM`): COMISIONES_NOMBRE («Comisiones»), COMISIONES_ALCANCE_POR_COMISIONISTA (True),
COMISIONES_FUENTE_COBROS (True: registra la fuente de referencia),
COMISIONES_POR_PAGINA (50), PLANTILLA_BASE.
"""

_API = ("Comision", "PeriodoComision", "ReglaComision")

__all__ = list(_API)


def __getattr__(nombre: str):
    if nombre in _API:
        from . import models

        return getattr(models, nombre)
    raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
