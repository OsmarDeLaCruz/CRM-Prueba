"""Formularios del embudo: alta y edición de una oportunidad, perderla (motivo y nota), mover y reabrir."""

from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.urls import reverse_lazy

from djangom import permisos
from djangom.contactos.forms import ResponsableField
from djangom.contactos.models import Contacto, PersonaDeContacto
from djangom.formato import CampoNumero
from djangom.ui.widgets import Autocompletar
from djangom.web.vistas import id_entero

from .models import Etapa, MotivoPerdida, Oportunidad, TipoEtapa
from .servicios import CAMPOS


class EtapaField(forms.ModelChoiceField):
    def label_from_instance(self, obj) -> str:
        return obj.nombre if not obj.abierta else f"{obj.nombre} · {obj.probabilidad} %"


class OportunidadForm(forms.ModelForm):
    """Alta (con etapa: la de entrada por defecto) y edición (sin etapa: se cambia con mover, ganar o perder).

    El contacto se elige con el autocompletar de djangom.ui (djangom_contactos:buscar): con cientos de contactos el
    <select> ya no se recorría. `contacto` fija el contacto (alta desde su detalle): el campo va oculto y la persona
    de contacto ofrece las suyas.
    Sin contacto conocido, la persona no se ofrece: se elige al editar, cuando ya se sabe de quién es.
    """

    responsable = ResponsableField(
        queryset=get_user_model().objects.none(), required=False, empty_label="Sin responsable"
    )
    etapa = EtapaField(queryset=Etapa.objects.none(), empty_label=None)

    class Meta:
        model = Oportunidad
        fields = [*CAMPOS, "etapa"]
        widgets = {
            "contacto": Autocompletar(reverse_lazy("djangom_contactos:buscar"), placeholder="Escribe un nombre o RFC"),
            "notas": forms.Textarea(attrs={"rows": 3}),
            "cierre_estimado": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "monto": CampoNumero(attrs={"step": "0.01", "min": "0"}, minimo=2),
            "probabilidad": forms.NumberInput(attrs={"inputmode": "numeric", "min": "0", "max": "100"}),
        }

    def __init__(self, *args, usuario=None, contacto: Contacto | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario
        self.alta = self.instance.pk is None
        contactos = Contacto.objects.filter(activo=True)
        if usuario is not None:
            contactos = permisos.visibles(usuario, contactos)
        if self.instance.contacto_id:
            contactos = Contacto.objects.filter(Q(pk__in=contactos.values("pk")) | Q(pk=self.instance.contacto_id))
        if contacto is not None:
            contactos = Contacto.objects.filter(pk=contacto.pk)
            self.fields["contacto"].widget = forms.HiddenInput()
            self.initial["contacto"] = contacto.pk
        self.fields["contacto"].queryset = contactos.order_by("nombre", "pk")
        self.fields["contacto"].empty_label = "Elige un contacto"
        usuarios = get_user_model().objects.filter(is_active=True)
        if self.instance.responsable_id:
            usuarios = get_user_model().objects.filter(Q(is_active=True) | Q(pk=self.instance.responsable_id))
        self.fields["responsable"].queryset = usuarios.order_by("first_name", "last_name", "username")
        conocido = contacto.pk if contacto is not None else self._contacto_conocido()
        # Solo de un contacto que el usuario puede elegir: con el id de uno ajeno se ofrecían sus personas.
        if conocido and not self.fields["contacto"].queryset.filter(pk=conocido).exists():
            conocido = None
        if conocido:
            self.fields["persona"].queryset = PersonaDeContacto.objects.filter(contacto=conocido)
            self.fields["persona"].empty_label = "Sin persona de contacto"
        if not conocido or not self.fields["persona"].queryset.exists():
            del self.fields["persona"]
        if self.alta:
            self.fields["etapa"].queryset = Etapa.objects.filter(activa=True, tipo=TipoEtapa.ABIERTA)
            primera = self.fields["etapa"].queryset.first()
            if primera is not None:
                self.initial.setdefault("etapa", primera.pk)
        else:
            del self.fields["etapa"]
        if len(list(self.fields["moneda"].choices)) <= 1:
            self.fields["moneda"].widget = forms.HiddenInput()
        self.fields["origen"].choices = [("", "Sin dato"), *list(self.fields["origen"].choices)[1:]]

    def _contacto_conocido(self):
        if self.is_bound:
            valor = self.data.get(self.add_prefix("contacto"))
            return id_entero(valor or "")
        return self.instance.contacto_id or self.initial.get("contacto")

    def datos(self) -> dict:
        """Lo que se pasa a servicios.crear / servicios.editar."""
        campos = [c for c in (*CAMPOS, "etapa") if c in self.fields]
        datos = {c: self.cleaned_data.get(c) for c in campos}
        if "persona" not in self.fields and not self.alta:
            # Sin el campo (cambió el contacto o ya no tiene personas): la persona de otro contacto no se queda.
            contacto = datos.get("contacto")
            if contacto is not None and self.instance.persona_id and self.instance.persona.contacto_id != contacto.pk:
                datos["persona"] = None
        return datos


class PerderForm(forms.Form):
    prefijo = "perder"
    motivo = forms.ModelChoiceField(
        label="Motivo", queryset=MotivoPerdida.objects.filter(activo=True), empty_label="Elige el motivo"
    )
    nota = forms.CharField(label="Nota", required=False, max_length=1000, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("prefix", self.prefijo)
        super().__init__(*args, **kwargs)


class MoverForm(forms.Form):
    """Pasar a otra etapa abierta o a una ganada desde el detalle (perder tiene su propio formulario)."""

    etapa = EtapaField(label="Etapa", queryset=Etapa.objects.none(), empty_label=None)

    def __init__(self, *args, abiertas_solo: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        tipos = [TipoEtapa.ABIERTA] if abiertas_solo else [TipoEtapa.ABIERTA, TipoEtapa.GANADA]
        self.fields["etapa"].queryset = Etapa.objects.filter(activa=True, tipo__in=tipos)
