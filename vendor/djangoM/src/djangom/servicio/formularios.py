"""Formularios de referencia: alta y edición de un ticket, y un comentario. Las reglas viven en las acciones."""

from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.urls import reverse_lazy

from djangom import permisos
from djangom.contactos.forms import ResponsableField
from djangom.contactos.models import Contacto
from djangom.ui.widgets import Autocompletar

from . import servicios
from .models import Categoria, Ticket


class TicketForm(forms.ModelForm):
    """En el alta van contacto, prioridad y asignado; al editar no: esos tienen su propia acción en el detalle."""

    asignado = ResponsableField(queryset=get_user_model().objects.none(), required=False, empty_label="Sin asignar")

    class Meta:
        model = Ticket
        fields = ["contacto", "asunto", "descripcion", "prioridad", "categoria", "asignado"]
        widgets = {
            "contacto": Autocompletar(reverse_lazy("djangom_contactos:buscar"), placeholder="Escribe un nombre o RFC"),
            "descripcion": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, usuario=None, contacto: Contacto | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.alta = self.instance.pk is None
        activas = Q(activa=True) | Q(pk=self.instance.categoria_id)
        self.fields["categoria"].queryset = Categoria.objects.filter(activas)
        self.fields["categoria"].empty_label = "Sin categoría"
        if not self.alta:
            for nombre in ("contacto", "prioridad", "asignado"):
                del self.fields[nombre]
            return
        self.fields["asignado"].queryset = servicios.asignables()
        contactos = Contacto.objects.filter(activo=True)
        self.fields["contacto"].queryset = permisos.visibles(usuario, contactos).order_by("nombre", "pk")
        if contacto is not None:
            self.fields["contacto"].widget = forms.HiddenInput()
            self.initial["contacto"] = contacto.pk

    def _post_clean(self):
        """Quien valida el modelo y escribe es la acción: aquí faltarían folio y estado."""

    def datos(self) -> dict:
        """Lo limpio, como lo pide la acción: las relaciones por id."""
        return {k: getattr(v, "pk", v) for k, v in self.cleaned_data.items()}


class ComentarioForm(forms.Form):
    texto = forms.CharField(label="Comentario", max_length=10000, widget=forms.Textarea(attrs={"rows": 3}))
    publico = forms.BooleanField(label="Visible para el cliente", required=False)
