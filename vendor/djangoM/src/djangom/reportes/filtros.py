"""Lee y valida los filtros de un reporte: el mismo `Contexto` alimenta la vista, el exporte y la acción."""

import copy
from dataclasses import dataclass, field, replace
from datetime import date
from itertools import islice

from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import QuerySet
from django.utils import timezone
from django.utils.choices import flatten_choices

from djangom import formato as fmt
from djangom import periodo as dm_periodo

from .indicadores import Indicador
from .nucleo import Reporte

MAX_OPCIONES = 200


class FiltrosInvalidos(ValidationError):
    """Errores por campo, como cualquier ValidationError (el ejecutor lo vuelve regla de negocio); `form` y `periodo`,
    para que la pantalla repinte los filtros con sus errores."""

    def __init__(self, form, periodo=None):
        super().__init__(form.errors.as_data())
        self.form = form
        self.periodo = periodo


class FormularioFiltros(forms.Form):
    def __init__(self, reporte: Reporte, usuario, datos=None):
        super().__init__(None)
        self.fields.update(copy.deepcopy(reporte.campos(usuario)))
        if datos is not None:
            self.data = self._con_iniciales(datos)
            self.is_bound = True

    def _con_iniciales(self, datos) -> dict:
        """Solo los campos del reporte, y `initial` para el que no vino: un obligatorio con valor por defecto no debe
        dar error en la primera carga. Un dict plano sirve igual para GET y para el JSON de un agente."""
        leidos = {}
        for nombre, campo in self.fields.items():
            if nombre not in datos:
                leidos[nombre] = campo.initial
            elif hasattr(datos, "getlist") and isinstance(
                campo, forms.MultipleChoiceField | forms.ModelMultipleChoiceField
            ):
                leidos[nombre] = datos.getlist(nombre)
            else:
                leidos[nombre] = datos.get(nombre)
        return leidos


def formulario_de(reporte: Reporte, usuario, datos=None) -> FormularioFiltros:
    """El formulario que pinta una pantalla; `contexto_de` valida con este mismo."""
    return FormularioFiltros(reporte, usuario, datos)


def _texto_de(campo, valor) -> str:
    """El valor elegido como lo lee una persona: la etiqueta de la opción, no su clave."""
    if isinstance(valor, list | tuple | QuerySet):
        return ", ".join(_texto_de(campo, v) for v in valor)
    if isinstance(valor, bool):
        return "Sí" if valor else "No"
    if isinstance(valor, date):
        return fmt.fecha_corta(valor)
    if isinstance(campo, forms.ChoiceField):
        return str(dict(flatten_choices(campo.choices)).get(valor, valor))
    return str(valor)


def _tipo_de(campo) -> str:
    tipos = (
        (forms.ModelMultipleChoiceField, "ids"), (forms.ModelChoiceField, "id"),
        (forms.MultipleChoiceField, "opciones"), (forms.ChoiceField, "opcion"),
        (forms.BooleanField, "booleano"), (forms.DateField, "fecha"), (forms.IntegerField, "entero"),
        (forms.DecimalField, "decimal"),
    )  # fmt: skip
    return next((nombre for clase, nombre in tipos if isinstance(campo, clase)), "texto")


def descripcion_de_filtros(reporte: Reporte, usuario) -> list[dict]:
    """Lo que un agente necesita para llenar `filtros`: tipo, si es obligatorio y las opciones válidas, con tope."""
    salida = []
    for nombre, campo in reporte.campos(usuario).items():
        fila = {
            "clave": nombre,
            "etiqueta": str(campo.label or nombre),
            "tipo": _tipo_de(campo),
            "requerido": campo.required and campo.initial is None,
            "ayuda": str(campo.help_text or ""),
        }
        if hasattr(campo, "choices"):
            opciones = ((v, t) for v, t in flatten_choices(campo.choices) if v not in ("", None))
            fila["opciones"] = [{"valor": str(v), "texto": str(t)} for v, t in islice(opciones, MAX_OPCIONES)]
        salida.append(fila)
    return salida


@dataclass
class Contexto:
    """Una corrida de un reporte: quién, con qué periodo y con qué filtros ya validados.

    `filtros`: los valores limpios de cada campo (`form.cleaned_data`). `etiquetas`: los mismos como texto, para el
    encabezado del archivo. `avisos`: lo que se ignoró o ajustó; `filas` puede agregar los suyos.
    Con `Reporte.comparar`, `comparable` y `anterior` son los dos tramos que se comparan (None si no hay con qué)."""

    reporte: Reporte
    usuario: object
    hoy: date
    periodo: dm_periodo.Periodo | None
    filtros: dict
    etiquetas: list[tuple[str, str]] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    comparable: dm_periodo.Periodo | None = None
    anterior: dm_periodo.Periodo | None = None
    _filas: object = field(default=None, repr=False)

    def filas(self):
        """Las filas de esta corrida, calculadas una vez: queryset sin evaluar o lista."""
        if self._filas is None:
            filas = self.reporte.filas(self)
            self._filas = filas if isinstance(filas, QuerySet) else list(filas)
        return self._filas

    @property
    def columnas(self) -> list:
        return list(self.reporte.columnas_para(self))

    def con_periodo(self, periodo: dm_periodo.Periodo) -> "Contexto":
        """Los mismos filtros en otro periodo, sin comparación propia ni filas ya calculadas."""
        return replace(self, periodo=periodo, avisos=[], comparable=None, anterior=None, _filas=None)

    @property
    def texto_comparacion(self) -> str:
        return f"{self.comparable.etiqueta} contra {self.anterior.etiqueta}" if self.anterior else ""

    def indicador(self, clave: str, titulo: str, calculo, **opciones) -> Indicador:
        """`calculo(ctx)` en el periodo y, con comparación, en los dos tramos comparables: comparar un mes a medias
        contra uno completo daría siempre una caída."""
        valor = calculo(self)
        if self.anterior is None:
            return Indicador(clave, titulo, valor, **opciones)
        comparable = None if self.comparable == self.periodo else calculo(self.con_periodo(self.comparable))
        anterior = calculo(self.con_periodo(self.anterior))
        return Indicador(clave, titulo, valor, anterior=anterior, comparable=comparable, **opciones)


def _vacio(valor) -> bool:
    return valor in (None, "", False) or (hasattr(valor, "__len__") and not len(valor))


def contexto_de(reporte: Reporte, datos, usuario, hoy: date | None = None) -> Contexto:
    """El contexto de una corrida desde un QueryDict o un dict: es el único camino a las filas de cualquier salida, así
    que aquí se revisa el permiso. Un periodo inválido se ignora con aviso (`djangom.periodo`); un filtro propio
    inválido lanza `FiltrosInvalidos`: un reporte de otra cosa que la pedida es peor que un error."""
    if not reporte.puede(usuario):
        raise PermissionDenied(f"Tu rol no permite el reporte {reporte.clave}.")
    hoy = hoy or timezone.localdate()
    periodo, aviso = None, ""
    if reporte.periodo is not None:
        periodo, aviso = dm_periodo.periodo_y_aviso(datos, hoy, defecto=reporte.periodo)
    form = formulario_de(reporte, usuario, datos)
    if not form.is_valid():
        raise FiltrosInvalidos(form, periodo)
    etiquetas = [("Periodo", periodo.etiqueta)] if periodo else []
    etiquetas += [
        (str(form.fields[nombre].label or nombre), _texto_de(form.fields[nombre], valor))
        for nombre, valor in form.cleaned_data.items()
        if not _vacio(valor)
    ]
    ctx = Contexto(reporte, usuario, hoy, periodo, form.cleaned_data, etiquetas, [aviso] if aviso else [])
    if reporte.comparar and periodo is not None:
        ctx.anterior = dm_periodo.periodo_anterior(periodo, hoy)
        if ctx.anterior is not None:
            corte = dm_periodo.corte_comparable(periodo, hoy)
            ctx.comparable = periodo if corte == periodo.hasta else periodo.cortado_al(corte)
    return ctx
