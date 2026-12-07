"""Verificación de las conexiones del pool de psycopg (Postgres en producción), probada en Creativo.

    DATABASES["default"]["OPTIONS"]["pool"] = {"check": verificar_conexion, "min_size": 1, "max_size": 4, ...}
    DATABASES["default"].update(CONN_MAX_AGE=0, CONN_HEALTH_CHECKS=True)   # con pool, CONN_MAX_AGE tiene que ser 0

Los imports van dentro de la función: psycopg_pool solo existe con el extra de producción del proyecto, y los
settings se ejecutan en pruebas con una URL de Postgres sin tenerlo instalado.
"""


def verificar_conexion(conn) -> None:
    """`check` del pool: prueba la conexión antes de entregarla (una ida y vuelta vacía, como
    ConnectionPool.check_connection) y, si está muerta, vacía el pool antes de descartarla.

    Una conexión guardada muerta casi siempre es un reinicio de Postgres o del pooler, y entonces las demás guardadas
    también lo están. psycopg_pool las probaría una por una con espera creciente (0, 1, 2 y 4 s): con max_size = 4,
    la conexión nueva llegaba después del `timeout` de 5 s y la primera petición de cada worker respondía 500, el
    login incluido. `drain()` cierra las guardadas y abre otras en su lugar; las que están en uso se cierran al
    devolverse. El costo, si solo murió una suelta, es reabrir las sanas del worker: a lo más max_size.
    """
    from psycopg_pool import ConnectionPool

    try:
        ConnectionPool.check_connection(conn)
    except Exception:
        from django.db import DEFAULT_DB_ALIAS, connections

        connections[DEFAULT_DB_ALIAS].pool.drain()
        raise
