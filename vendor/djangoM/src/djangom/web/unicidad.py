"""Candado de unicidad de usuario y correo de una cuenta, compartido por «Mi cuenta» y `permisos.crear_usuario`.

auth.User no tiene índice único en minúsculas ni en el correo. En Postgres, `pg_advisory_xact_lock` por cada valor
normalizado (en minúsculas) forma a dos transacciones que toman el mismo usuario o correo, y la revisión de unicidad que
corre después ya ve la otra. En SQLite no hace nada: la base escribe de una en una con `transaction_mode` IMMEDIATE (lo
pide djangom.folios). Sin modelos: se importa aunque djangom.web no esté instalado.
"""

import hashlib

from django.db import connections


def formar(alias: str, *, usuario: str = "", correo: str = "") -> None:
    """Toma el candado del usuario y del correo (los vacíos no) hasta el fin de la transacción en curso."""
    conexion = connections[alias]
    if not conexion.in_atomic_block:
        raise RuntimeError("unicidad.formar va dentro de la transacción que guarda la cuenta.")
    if conexion.vendor != "postgresql":
        return
    valores = [f"usuario:{usuario.lower()}"] * bool(usuario) + [f"correo:{correo.lower()}"] * bool(correo)
    with conexion.cursor() as cursor:
        for valor in sorted(valores):
            resumen = hashlib.blake2b(f"djangom.web.cuenta:{valor}".encode(), digest_size=8).digest()
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [int.from_bytes(resumen, "big", signed=True)])
