"""Expresiones del ORM que comparten los documentos (ventas, pagos, compras)."""

from django.db import NotSupportedError
from django.db.models import DateField, Func


class MasDias(Func):
    """`fecha + dias` (un entero por fila) como fecha. El ORM no tiene aritmética de fechas portable con un número de
    días que sale de una columna: Postgres suma date + integer; SQLite, date() con el modificador «+N days»."""

    output_field = DateField()
    arity = 2

    def as_sql(self, compiler, connection, **extra):
        raise NotSupportedError(f"MasDias no está escrita para {connection.vendor}.")

    def _partes(self, compiler, connection):
        (fecha, p1), (dias, p2) = (compiler.compile(e) for e in self.get_source_expressions())
        return fecha, dias, (*p1, *p2)

    def as_postgresql(self, compiler, connection, **extra):
        fecha, dias, params = self._partes(compiler, connection)
        return f"(({fecha})::date + ({dias})::integer)", params

    def as_sqlite(self, compiler, connection, **extra):
        fecha, dias, params = self._partes(compiler, connection)
        return f"date({fecha}, printf('%%+d days', {dias}))", params
