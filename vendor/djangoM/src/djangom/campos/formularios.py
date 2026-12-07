"""El mixin que agrega los campos activos a un ModelForm y los guarda.

    class ContactoForm(CamposEnFormulario, forms.ModelForm):     # el mixin primero
        class Meta: ...

    form = ContactoForm(request.POST or None, instance=contacto, usuario=request.user)
    form.campos_personalizados    # los BoundField, para pintarlos donde quiera la plantilla

`usuario` es obligatorio: los valores se escriben por campos.escribir.<app>.<modelo>, con el permiso de editar el
registro, su alcance y su bitácora, igual que un agente. Con `form.save(commit=False)`, el proyecto guarda el registro y
luego llama a `form.guardar_campos()`, como save_m2m. Si su vista escribe por `acciones.ejecutar`, pasa el objeto que
devolvió: `form.guardar_campos(hecho.valor)`.

shortcut: quien guarda un registro que no alcanza a ver (alta asignada a otra persona bajo «solo lo mío») recibe
NoEncontrado y `save()` revierte todo. Mejorarlo si un CRM necesita esa alta con campos personalizados.
"""

from django import forms
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import transaction

from djangom import acciones

from . import registro, servicios, tipos
from .models import CampoPersonalizado, Tipo


def _opciones_del_registro(campo: CampoPersonalizado, actual) -> list[tuple[str, str]]:
    """Las vigentes y lo que el registro ya tiene, aunque esté retirado: si no, editar otro dato lo perdería."""
    conservar = set(actual) if isinstance(actual, list) else {actual}
    return [(o["valor"], o["etiqueta"]) for o in campo.opciones if o.get("activa", True) or o["valor"] in conservar]


def campo_de_formulario(campo: CampoPersonalizado, actual=None) -> forms.Field:
    """El campo de Django para una definición; `actual` es lo guardado en el registro. Valida el tipo y lo requerido
    para pintar el error en su lugar; la regla final es `tipos.convertir`."""
    comunes = {
        "label": campo.etiqueta,
        "help_text": campo.ayuda,
        "required": campo.requerido,
        "initial": tipos.a_python(campo, actual),
    }
    if campo.tipo == Tipo.TEXTO:
        return forms.CharField(max_length=tipos.TEXTO_MAX, **comunes)
    if campo.tipo == Tipo.NUMERO:
        return forms.IntegerField(min_value=-tipos.ENTERO_MAX, max_value=tipos.ENTERO_MAX, **comunes)
    if campo.tipo == Tipo.DECIMAL:
        return forms.DecimalField(max_digits=tipos.DECIMAL_DIGITOS, **comunes)
    if campo.tipo == Tipo.FECHA:
        entrada = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
        return forms.DateField(widget=entrada, input_formats=["%Y-%m-%d"], **comunes)
    if campo.tipo == Tipo.BOOLEANO:
        # Tres estados y no casilla: una casilla sin marcar no distingue «no» de «sin capturar», y escribiría False en
        # todos los registros que solo se abrieron a editar otra cosa. El requerido lo exige tipos.convertir.
        return forms.NullBooleanField(**{**comunes, "required": False}, widget=forms.NullBooleanSelect)
    if campo.tipo == Tipo.OPCION:
        return forms.ChoiceField(choices=[("", "---"), *_opciones_del_registro(campo, actual)], **comunes)
    if campo.tipo == Tipo.OPCION_MULTIPLE:
        return forms.MultipleChoiceField(
            choices=_opciones_del_registro(campo, actual), widget=forms.CheckboxSelectMultiple, **comunes
        )
    return forms.ModelChoiceField(queryset=tipos.usuarios_vigentes(actual), **comunes)


class CamposEnFormulario:
    """Va antes de `forms.ModelForm`. Un `clean` propio llama a super()."""

    def __init__(self, *args, usuario, **kwargs):
        super().__init__(*args, **kwargs)
        self._usuario_campos = usuario
        modelo = self._meta.model
        if not registro.admite(modelo):
            raise ImproperlyConfigured(f"{modelo._meta.label_lower} no admite campos: regístralo con campos.registrar.")
        self._definidos = {c.clave: c for c in servicios.definiciones(modelo, inactivos=True)}
        guardados = servicios.crudos(self.instance) if self.instance.pk else {}
        self._activos = [c for c in self._definidos.values() if c.activo]
        for campo in self._activos:
            self.fields[campo.llave] = campo_de_formulario(campo, guardados.get(campo.clave))
        self.valores_campos: dict = {}

    @property
    def campos_personalizados(self) -> list:
        return [self[c.llave] for c in self._activos]

    def clean(self):
        limpio = super().clean()
        valores = {c.clave: self.cleaned_data.get(c.llave) for c in self._activos if c.llave not in self.errors}
        try:
            self.valores_campos = servicios.validar(
                self._meta.model,
                valores,
                objeto=self.instance if self.instance.pk else None,
                definidos=self._definidos,
            )
        except ValidationError as error:
            for clave, mensajes in error.message_dict.items():
                self.add_error(self._definidos[clave].llave, mensajes)
        return limpio

    def _llamada(self, objeto) -> tuple:
        nombre = f"campos.escribir.{self._meta.model._meta.label_lower}"
        return nombre, self._usuario_campos, {"id": objeto.pk, "valores": self.valores_campos}

    def guardar_campos(self, objeto=None) -> dict:
        """Escribe los valores ya validados; devuelve {clave: [antes, después]} de lo que cambió."""
        if not self.valores_campos:
            return {}
        return acciones.ejecutar(*self._llamada(objeto if objeto is not None else self.instance)).salida["cambios"]

    def save(self, commit=True):
        if not commit:
            return super().save(commit=False)
        with transaction.atomic():
            objeto = super().save()
            if self.valores_campos:
                acciones.ejecutar(*self._llamada(objeto))
        return objeto
