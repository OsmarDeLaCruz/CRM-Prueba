"""full_clean de muchas filas sin una consulta por fila: lo que full_clean busca en la base se busca una vez en lote.

Banco de carga 2026-10-31: con 5000 filas, validar hacía una consulta por fila y por campo único o llave foránea
(«¿ya existe esta clave?», «¿existe ese cliente?»), y la vista valida dos veces más al confirmar.

`Precarga(modelo, objetos, exclude)` consulta de una vez, por campo, los valores únicos ya ocupados y las llaves
foráneas que existen. `full_clean(objeto, exclude)` hace lo mismo que `Model.full_clean` y da los mismos errores:
- una llave foránea que sí existe se valida sin consulta; la que no, por el camino de Django (su error exacto);
- un campo `unique` se compara contra lo precargado y su error es `unique_error_message` de Django;
- lo demás (unique_together, unique_for_date, constraints, `clean`) va por Django, fila por fila.
Si el modelo redefine full_clean, clean_fields, validate_unique o clean, todo va por Django. Un campo único con
`db_collation`, en un unique_together o en un UniqueConstraint, tampoco se precarga: la base compara distinto o el
chequeo de Django lo necesita.
`anotar(objeto)` tras guardarlo mantiene la precarga al día dentro de aplicar (otra fila del archivo ya lo ocupa).
"""

from collections import defaultdict

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import connections, models, router
from django.db.models.expressions import DatabaseDefault

TROZO = 2000  # valores por IN: SQLite acepta 32766 variables, de sobra con margen


def _redefine(modelo) -> bool:
    # Consejo 2026-10-31: «clean» también; corre después de la precarga y puede cambiar el valor único (normalizarlo),
    # y entonces lo ocupado se habría consultado con el valor de antes.
    return any(
        getattr(modelo, nombre) is not getattr(models.Model, nombre)
        for nombre in ("full_clean", "clean_fields", "validate_unique", "clean")
    )


def _en_trozos(valores):
    valores = list(valores)
    for i in range(0, len(valores), TROZO):
        yield valores[i : i + TROZO]


class Precarga:
    def __init__(self, modelo, objetos, exclude=()):
        self.modelo = modelo
        self.activa = modelo is not None and not _redefine(modelo)
        self.fks: dict = {}
        self.unicos: dict = {}
        self._valor_de: dict = {}
        if not self.activa:
            return
        exclude = set(exclude)
        compartidos = self._campos_compartidos()
        base = router.db_for_read(modelo)
        self._nulo_vacio = connections[base].features.interprets_empty_strings_as_nulls
        for f in modelo._meta.fields:
            if f.name in exclude or f.generated:
                continue
            if isinstance(f, models.ForeignKey) and not f.remote_field.parent_link:
                self.fks[f] = self._existentes(f, {v for o in objetos if (v := self._fk(f, o)) is not None})
            elif (
                f.unique
                and not f.primary_key
                and f.model is modelo
                and not f.db_collation
                and f.name not in compartidos
            ):
                self.unicos[f] = self._ocupados(f, base, objetos)

    def _campos_compartidos(self) -> set:
        """Campos que aparecen en un unique_together, un UniqueConstraint o un unique_for_*: van por Django."""
        nombres = set()
        for grupo in self.modelo._meta.unique_together:
            nombres.update(grupo)
        for restriccion in self.modelo._meta.constraints:
            nombres.update(getattr(restriccion, "fields", ()) or ())
        for f in self.modelo._meta.fields:
            for fecha in ("unique_for_date", "unique_for_month", "unique_for_year"):
                if getattr(f, fecha, None):
                    nombres.update({f.name, getattr(f, fecha)})
        return nombres

    @staticmethod
    def _fk(f, objeto):
        crudo = getattr(objeto, f.attname)
        if crudo is None or isinstance(crudo, DatabaseDefault):
            return None
        try:
            return f.to_python(crudo)
        except ValidationError:
            return None

    @staticmethod
    def _existentes(f, valores) -> set:
        destino = f.remote_field.model
        nombre = f.remote_field.field_name
        hay = set()
        for trozo in _en_trozos(valores):
            qs = destino._base_manager.using(router.db_for_read(destino)).filter(**{f"{nombre}__in": trozo})
            hay.update(qs.complex_filter(f.get_limit_choices_to()).values_list(nombre, flat=True))
        return hay

    def _ocupados(self, f, base, objetos) -> dict:
        valores = set()
        for o in objetos:
            try:
                valor = f.to_python(getattr(o, f.attname))
            except ValidationError:
                continue
            # Consejo 2026-10-31: "" solo se descarta donde la base lo guarda como NULL (como en full_clean, abajo); en
            # las demás dos "" chocan. Y nada con NUL: Postgres no lo admite en un parámetro (clean_fields ya lo rechaza).
            if valor is None or (valor == "" and self._nulo_vacio) or (isinstance(valor, str) and "\x00" in valor):
                continue
            valores.add(valor)
        ocupados = defaultdict(set)
        gestor = self.modelo._default_manager.using(base)
        for trozo in _en_trozos(valores):
            for valor, pk in gestor.filter(**{f"{f.attname}__in": trozo}).values_list(f.attname, "pk"):
                ocupados[valor].add(pk)
                self._valor_de[(f, pk)] = valor
        return ocupados

    def full_clean(self, objeto, exclude=()):
        """Lo mismo que `objeto.full_clean(exclude=exclude)`, con las consultas de la precarga."""
        if not self.activa:
            objeto.full_clean(exclude=list(exclude))
            return
        exclude = set(exclude)
        directas = [f for f, hay in self.fks.items() if (v := self._fk(f, objeto)) is not None and v in hay]
        errores = {}
        try:
            objeto.clean_fields(exclude=exclude | {f.name for f in directas})
        except ValidationError as error:
            errores = error.update_error_dict(errores)
        for f in directas:
            crudo = getattr(objeto, f.attname)
            if f.blank and crudo in f.empty_values:
                continue
            try:
                valor = f.to_python(crudo)
                models.Field.validate(f, valor, objeto)  # lo de Field (nulo, blank, choices); la existencia ya se vio
                f.run_validators(valor)
                setattr(objeto, f.attname, valor)
            except ValidationError as error:
                errores[f.name] = error.error_list
        orden = [f.name for f in self.modelo._meta.fields]
        errores = {k: errores[k] for k in sorted(errores, key=lambda k: orden.index(k) if k in orden else len(orden))}
        try:
            objeto.clean()
        except ValidationError as error:
            errores = error.update_error_dict(errores)
        exclude.update(k for k in errores if k != NON_FIELD_ERRORS)
        en_lote = [f for f in self.unicos if f.name not in exclude]
        try:
            objeto.validate_unique(exclude=exclude | {f.name for f in en_lote})
        except ValidationError as error:
            errores = error.update_error_dict(errores)
        for f in en_lote:
            valor = getattr(objeto, f.attname)
            if valor is None or (valor == "" and self._nulo_vacio):
                continue
            propio = None if objeto._state.adding else objeto.pk
            if self.unicos[f].get(valor, set()) - {propio}:
                errores.setdefault(f.name, []).append(objeto.unique_error_message(self.modelo, (f.name,)))
        exclude.update(k for k in errores if k != NON_FIELD_ERRORS)
        try:
            objeto.validate_constraints(exclude=exclude)
        except ValidationError as error:
            errores = error.update_error_dict(errores)
        if errores:
            raise ValidationError(errores)

    def anotar(self, objeto):
        """Tras guardar `objeto`: sus valores únicos quedan ocupados y el que tenía antes, libre."""
        for f, ocupados in self.unicos.items():
            anterior = self._valor_de.pop((f, objeto.pk), None)
            if anterior is not None:
                ocupados[anterior].discard(objeto.pk)
            valor = getattr(objeto, f.attname)
            if valor is not None:
                ocupados[valor].add(objeto.pk)
                self._valor_de[(f, objeto.pk)] = valor
