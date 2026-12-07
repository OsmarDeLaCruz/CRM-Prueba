"""Series y consecutivos de folio por tipo de documento: sin huecos y sin repetidos bajo concurrencia.

App de Django (`djangom.folios`, label `djangom_folios`). Sale del `Consecutivo` de Creativo (folios de pedido por mes,
claves de cliente con una sola serie para varios prefijos, consecutivo que respeta lo importado del Excel).

    INSTALLED_APPS = [..., "djangom.folios"]
    DJANGOM = {
        "FOLIOS_SERIES": {
            "pedidos": {"prefijo": "P", "formato": "{prefijo}{mes_abr}{anio2}-{numero}", "relleno": 3,
                        "reinicio": "mensual"},
        },
    }

    from djangom.folios.servicios import fijar_ultimo, siguiente

    with transaction.atomic():               # la transacción del documento
        pedido.folio = siguiente("pedidos", fecha=pedido.fecha)
        pedido.save()

Regla: `siguiente()` se llama DENTRO de la transacción que guarda el documento (si no, lanza
TransactionManagementError). El incremento del consecutivo queda en esa transacción: si el documento no se guarda y
la transacción se revierte, el número vuelve a estar libre y el siguiente documento lo usa. Por eso no hay huecos.
Pedir el folio en una transacción aparte y guardar el documento después sí dejaría huecos.

Concurrencia: el consecutivo se toma con `select_for_update`. En Postgres eso bloquea la fila hasta el commit del
documento; la segunda alta espera y recibe el número siguiente. En SQLite `select_for_update` no hace nada: quien
serializa es el candado de escritura de la base, uno solo para todo el archivo. Con el modo por defecto (DEFERRED) la
transacción lo pide hasta su primera escritura y dos altas simultáneas pueden chocar con «database is locked» (nunca dan
el mismo folio, pero una falla). El proyecto debe abrir las transacciones de SQLite en modo IMMEDIATE, como hizo
Creativo tras H01:

    DATABASES["default"]["OPTIONS"] = {"transaction_mode": "IMMEDIATE"}

Así la transacción toma el candado al empezar y la segunda espera su turno (hasta `timeout`, 5 s por defecto).

Ajustes (`DJANGOM`): FOLIOS_SERIES (series que se crean solas la primera vez que se piden; las que ya están en la base
mandan sobre el ajuste). Formato y placeholders: ver `djangom.folios.formato`.
"""
