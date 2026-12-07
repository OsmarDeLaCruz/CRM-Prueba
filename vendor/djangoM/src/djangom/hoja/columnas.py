"""Columnas y filtros de una hoja: qué campo muestran, con qué editor, y cómo se convierte lo que se teclea.

El editor sale del campo del modelo si no se dice: FK → «fk» (con búsqueda), choices → «opcion», BooleanField →
«si_no», DateField → «fecha», números → «numero», lo demás → «texto». «dinero» se pide a mano sobre un DecimalField.
Lo que no es un campo concreto y editable (una propiedad, un DateTimeField, auto_now, la pk) queda de solo lectura.

Lo tecleado se convierte con las mismas reglas que djangom.importar (coma de miles, «$», fechas día/mes/año, «sí»/«no»)
y después lo valida el campo del modelo en `Hoja.editar` (full_clean). Origen: gardenia (`services.Campo` y `editar`:
texto, opción, fecha y dinero con «$12,500.50»), generalizado a cualquier modelo.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured, ValidationError
from django.db import models

from djangom.exportar.tabla import Columna as ColumnaExcel
from djangom.exportar.tabla import texto as texto_excel
from djangom.fechas import fecha_corta
from djangom.texto import numero as numero_legible

EDITORES = ("texto", "numero", "dinero", "fecha", "opcion", "si_no", "fk")
# Ancho por defecto de cada editor, en caracteres: la tabla tiene layout fijo y cada columna necesita uno.
ANCHOS = {"texto": 18, "numero": 9, "dinero": 12, "fecha": 12, "opcion": 14, "si_no": 7, "fk": 18}
SI, NO = "si", "no"


def _capital(texto) -> str:
    texto = str(texto)
    return texto[:1].upper() + texto[1:]


@dataclass
class Columna:
    """Una columna de la hoja.

    - `campo`: el campo del modelo (o un atributo o propiedad, que queda de solo lectura).
    - `titulo`: por defecto el verbose_name del campo.
    - `editor`: uno de EDITORES; vacío, se deduce del campo.
    - `solo_lectura`: se ve pero no se edita.
    - `ancho`: en caracteres, en pantalla y en el Excel.
    - `permiso`: nivel de djangom.permisos que exige además del módulo («ventas.administrar»): el «solo dirección
      reasigna» de gardenia (`solo_direccion`).
    - `ordenar_por`: expresión de orden («responsable__nombre»); `ordenable=False` la quita.
    - `masiva`: aparece en «cambiar varias filas».
    - `buscar_en`: FK, campos del modelo relacionado donde busca el editor (por defecto sus CharField).
    - `relacionados`: FK, `funcion(usuario)` con el queryset de opciones (por defecto, el del modelo relacionado).
    - `mostrar`: `funcion(objeto)` con el texto de la celda.
    """

    campo: str
    titulo: str = ""
    editor: str = ""
    solo_lectura: bool = False
    ancho: int | None = None
    permiso: str = ""
    ordenar_por: str = ""
    ordenable: bool = True
    exportar: bool = True
    masiva: bool = True
    buscar_en: Sequence[str] = ()
    relacionados: Callable | None = None
    mostrar: Callable | None = None
    modelo_campo: models.Field | None = field(default=None, init=False, repr=False)

    def preparar(self, modelo) -> "Columna":
        """Completa lo que no se dijo con el campo de `modelo`. Lo llama la hoja una vez, sobre una copia."""
        try:
            campo = modelo._meta.get_field(self.campo)
        except FieldDoesNotExist:
            campo = None
        if campo is not None and (campo.many_to_many or campo.one_to_many or not getattr(campo, "concrete", False)):
            raise ImproperlyConfigured(f"{modelo.__name__}.{self.campo}: la hoja no edita relaciones múltiples.")
        self.modelo_campo = campo
        if not self.titulo:
            self.titulo = _capital(campo.verbose_name) if campo is not None else _capital(self.campo.replace("_", " "))
        if campo is None or not campo.editable or campo.primary_key or isinstance(campo, models.DateTimeField):
            self.solo_lectura = True  # auto_now y auto_now_add ya son editable=False
        deducido = self._deducir(campo)
        if self.editor and self.editor not in EDITORES:
            raise ImproperlyConfigured(f"Editor desconocido en {self.campo!r}: {self.editor!r} (válidos: {EDITORES}).")
        # De solo lectura, el editor solo decide el formato (una propiedad con «dinero» se lee como dinero).
        if (
            self.editable
            and self.editor
            and self.editor != deducido
            and (self.editor, deducido) != ("dinero", "numero")
        ):
            raise ImproperlyConfigured(f"{self.campo!r}: el campo pide el editor {deducido!r}, no {self.editor!r}.")
        self.editor = self.editor or deducido
        if self.ancho is None:
            self.ancho = ANCHOS[self.editor]
        if self.editor == "fk" and not self.buscar_en:
            relacionado = campo.related_model
            self.buscar_en = tuple(
                f.name for f in relacionado._meta.concrete_fields if isinstance(f, models.CharField) and not f.choices
            )
        return self

    @staticmethod
    def _deducir(campo) -> str:
        if campo is None:
            return "texto"
        if campo.is_relation:
            return "fk"
        if campo.choices:
            return "opcion"
        if isinstance(campo, models.BooleanField):
            return "si_no"
        if isinstance(campo, models.DateField) and not isinstance(campo, models.DateTimeField):
            return "fecha"
        if isinstance(campo, models.IntegerField | models.DecimalField | models.FloatField):
            return "numero"
        return "texto"

    # --- Lectura ---

    @property
    def editable(self) -> bool:
        return not self.solo_lectura

    @property
    def cifra(self) -> bool:
        return self.editor in ("numero", "dinero")

    @property
    def acepta_vacio(self) -> bool:
        campo = self.modelo_campo
        return campo is not None and (campo.null or (campo.blank and not campo.is_relation))

    def valor(self, objeto):
        """El valor de Python (una FK, el objeto relacionado; un atributo llamable, lo que regresa)."""
        valor = getattr(objeto, self.campo, None)
        return valor() if callable(valor) and self.modelo_campo is None else valor

    def crudo(self, objeto) -> str:
        """El valor como lo lleva el editor y como se compara para detectar un conflicto: pk de la FK, «si»/«no»,
        fecha ISO, número sin separadores."""
        campo = self.modelo_campo
        if campo is not None and campo.is_relation:
            valor = getattr(objeto, campo.attname)
            return "" if valor is None else str(valor)
        valor = self.valor(objeto)
        if valor is None:
            return ""
        if isinstance(valor, bool):
            return SI if valor else NO
        if hasattr(valor, "isoformat"):
            return valor.isoformat()
        if isinstance(valor, Decimal):
            return format(valor, "f")
        return str(valor)

    def texto(self, objeto) -> str:
        """Lo que se lee en la celda."""
        if self.mostrar is not None:
            return str(self.mostrar(objeto) or "")
        valor = self.valor(objeto)
        if valor is None or valor == "":
            return ""
        campo = self.modelo_campo
        if self.editor == "opcion" and campo is not None:
            return str(dict(campo.flatchoices).get(valor, valor))
        if isinstance(valor, bool):
            return "Sí" if valor else "No"
        if self.editor == "dinero":
            return texto_excel(valor, ColumnaExcel(self.campo, self.titulo, "dinero"))
        if self.editor == "numero":
            return numero_legible(valor)
        if self.editor == "fecha":
            return fecha_corta(valor)
        if isinstance(campo, models.DateTimeField):
            return texto_excel(valor, ColumnaExcel(self.campo, self.titulo, "fecha_hora"))
        return str(valor)

    def opciones(self) -> list[tuple[str, str]]:
        """(valor, texto) de un editor «opcion» o «si_no»; el vacío va primero si el campo lo acepta."""
        vacio = [("", "—")] if self.acepta_vacio else []
        if self.editor == "si_no":
            return [*([("", "—")] if self.modelo_campo.null else []), (SI, "Sí"), (NO, "No")]
        if self.editor == "opcion":
            return [*vacio, *((str(v), str(t)) for v, t in self.modelo_campo.flatchoices if v not in ("", None))]
        return []

    def consulta_relacionados(self, usuario):
        """Las opciones de una FK que el usuario puede elegir: las de `relacionados` o todas las del modelo."""
        relacionado = self.modelo_campo.related_model
        if self.relacionados is not None:
            return self.relacionados(usuario)
        return relacionado._default_manager.all()

    # --- Lo tecleado ---

    def convertir(self, texto: str, usuario=None, relacionados=None):
        """Lo tecleado (o elegido) → valor de Python, o ValidationError con un texto para la celda. El campo del modelo
        lo valida después (largo, límites, choices, clean del modelo). Una FK se busca en `relacionados` (un queryset;
        la hoja pasa sus `opciones_fk`, con el alcance del usuario) o, sin él, en `consulta_relacionados`."""
        from djangom.importar import columnas as conversion

        texto = (texto or "").strip()
        campo = self.modelo_campo
        if not texto:
            if campo.null:
                return None
            if self.editor in ("texto", "opcion"):
                return ""
            raise ValidationError("Este campo no puede quedar vacío.")
        try:
            if self.editor == "si_no":
                return conversion.Booleano(self.campo).convertir(texto)
            if self.editor == "fecha":
                return conversion.Fecha(self.campo).convertir(texto)
            if self.editor in ("numero", "dinero"):
                if isinstance(campo, models.IntegerField):
                    return conversion.Entero(self.campo, minimo=None, maximo=None).convertir(texto)
                if isinstance(campo, models.FloatField):
                    return float(conversion.Decimal(self.campo).convertir(texto))
                cantidad = conversion.Decimal(self.campo)
                cantidad.con_campo(campo)
                return cantidad.convertir(texto)
        except conversion.ErrorDeCelda as error:
            raise ValidationError(_capital(str(error))) from None
        if self.editor == "opcion" and texto not in {v for v, _ in self.opciones()}:
            raise ValidationError("Elige una opción de la lista.")
        if self.editor == "fk":
            try:
                pk = campo.target_field.to_python(texto)
                consulta = self.consulta_relacionados(usuario) if relacionados is None else relacionados
                return consulta.get(**{campo.target_field.attname: pk})
            except (ValidationError, ValueError, TypeError, campo.related_model.DoesNotExist):
                raise ValidationError("Elige una opción de la lista.") from None
        return texto


@dataclass
class Filtro:
    """Un filtro de la hoja: un select con las opciones del campo (choices, sí/no o las filas de la FK).

    - `opciones`: `funcion(usuario)` con [(valor, texto)] si las del campo no sirven.
    - `aplicar`: `funcion(queryset, valor)` si filtrar por igualdad no basta.
    - `vacio`: texto de la opción «sin valor» de una FK que acepta nulo (por defecto «Sin <título>»).
    """

    campo: str
    titulo: str = ""
    opciones: Callable | None = None
    aplicar: Callable | None = None
    vacio: str = ""
    modelo_campo: models.Field | None = field(default=None, init=False, repr=False)

    NINGUNO = "ninguno"

    def preparar(self, modelo) -> "Filtro":
        try:
            self.modelo_campo = modelo._meta.get_field(self.campo)
        except FieldDoesNotExist:
            if self.opciones is None or self.aplicar is None:
                raise ImproperlyConfigured(
                    f"Filtro {self.campo!r}: no es campo de {modelo.__name__}; da `opciones` y `aplicar`."
                ) from None
        campo = self.modelo_campo
        if not self.titulo:
            self.titulo = _capital(campo.verbose_name if campo is not None else self.campo.replace("_", " "))
        if (
            campo is not None
            and self.opciones is None
            and not (campo.is_relation or campo.choices or isinstance(campo, models.BooleanField))
        ):
            raise ImproperlyConfigured(f"Filtro {self.campo!r}: solo FK, choices o sí/no, o da `opciones`.")
        if campo is not None and campo.is_relation and campo.null and not self.vacio:
            self.vacio = f"Sin {self.titulo.lower()}"
        return self

    def lista(self, usuario, alcance: bool = False) -> list[tuple[str, str]]:
        """[(valor, texto)] del select. Con `alcance` (la hoja con `modulo`), las filas de una FK salen de
        `permisos.visibles`, como `Hoja.opciones_fk`; `opciones` dado por el proyecto no se toca."""
        if self.opciones is not None:
            return [(str(v), str(t)) for v, t in self.opciones(usuario)]
        campo = self.modelo_campo
        if isinstance(campo, models.BooleanField):
            return [(SI, "Sí"), (NO, "No")]
        if campo.choices:
            return [(str(v), str(t)) for v, t in campo.flatchoices if v not in ("", None)]
        relacionados = campo.related_model._default_manager.all()
        if alcance:
            from djangom import permisos

            relacionados = permisos.visibles(usuario, relacionados)
        relacionados = relacionados[:500]
        if campo.related_model is get_user_model():
            # Banco de carga 2026-10-31: instanciar cada usuario por carga y por filtro costaba más que la tabla.
            from djangom.ui.templatetags.djangom_opciones import filas_usuarios

            filas = [(str(pk), texto) for pk, texto in filas_usuarios(relacionados)]
        else:
            filas = [(str(o.pk), str(o)) for o in relacionados]
        return [*filas, (self.NINGUNO, self.vacio)] if self.vacio else filas

    def filtrar(self, qs, valor: str):
        if self.aplicar is not None:
            return self.aplicar(qs, valor)
        campo = self.modelo_campo
        if valor == self.NINGUNO and self.vacio:
            return qs.filter(**{f"{self.campo}__isnull": True})
        if isinstance(campo, models.BooleanField):
            return qs.filter(**{self.campo: valor == SI})
        return qs.filter(**{self.campo: valor})
