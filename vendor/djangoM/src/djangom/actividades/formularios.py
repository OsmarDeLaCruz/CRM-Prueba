"""Formularios de actividades: alta y edición, completar (con el siguiente paso), reprogramar y cancelar.

Las reglas de fecha son las de cimejal: no se agenda ni se reprograma al pasado, y un año fuera de los límites de
djangom.periodo (un «26» tecleado que llega como 0026) es un error y no una actividad perdida en el año 26.
"""

from django import forms
from django.utils import timezone

from djangom.periodo import limites

from .models import Actividad, tipo_por_defecto, tipos
from .servicios import nombre_de, responsables_de

ERROR_PASADO = "La fecha no puede ser en el pasado."


def _widget_fecha(hoy, **attrs):
    _, techo = limites(hoy)
    return forms.DateInput(
        attrs={"type": "date", "min": hoy.isoformat(), "max": techo.isoformat(), **attrs}, format="%Y-%m-%d"
    )


def _widget_hora():
    return forms.TimeInput(attrs={"type": "time"}, format="%H:%M")


def revisar_fecha(fecha, hoy, *, pasada_permitida=None) -> str:
    """El error de una fecha de actividad, o "" si sirve. `pasada_permitida`: la fecha que ya tenía (editar una
    vencida sin moverle la fecha no es agendar al pasado)."""
    piso, techo = limites(hoy)
    if not piso <= fecha <= techo:
        return f"Revisa el año: la fecha debe estar entre {piso.year} y {techo.year}."
    if fecha < hoy and fecha != pasada_permitida:
        return ERROR_PASADO
    return ""


def _sin_usuario(qs, usuario):
    """Quien llena el formulario ya está como «Yo»: no se repite por su nombre (cimejal D13)."""
    return qs.exclude(pk=usuario.pk) if getattr(usuario, "pk", None) is not None else qs


class CampoResponsable(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return nombre_de(obj)


class ActividadForm(forms.ModelForm):
    # La opción vacía es «Yo» (cimejal): sin elegir, la actividad es de quien la agenda.
    responsable = CampoResponsable(queryset=None, required=False, label="Responsable", empty_label="Yo")

    class Meta:
        model = Actividad
        fields = ["titulo", "tipo", "vence", "hora", "responsable", "notas"]
        labels = {"vence": "Fecha", "hora": "Hora", "titulo": "Qué hay que hacer"}
        help_texts = {"hora": "Opcional."}
        error_messages = {
            "titulo": {"required": "Escribe qué hay que hacer."},
            "vence": {"required": "Pon la fecha.", "invalid": "Escribe una fecha válida."},
        }
        widgets = {"notas": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, usuario=None, objeto=None, **kwargs):
        """`objeto`: al que se cuelga el alta; al editar, el de la actividad. El select solo ofrece a quien lo ve."""
        super().__init__(*args, **kwargs)
        if objeto is None and self.instance.pk:
            objeto = self.instance.objeto
        self.hoy = timezone.localdate()
        self.usuario = usuario
        self.fields["tipo"].choices = tipos()
        self.fields["tipo"].show_hidden_initial = False  # el default del modelo es una función
        if not self.instance.pk:
            self.fields["tipo"].initial = tipo_por_defecto()
        self.fields["responsable"].queryset = _sin_usuario(responsables_de(objeto), usuario)
        self.fields["vence"].widget = _widget_fecha(self.hoy)
        self.fields["hora"].widget = _widget_hora()
        self.fields["titulo"].widget.attrs.setdefault("autocomplete", "off")
        if self.instance.pk and self.instance.responsable_id == getattr(usuario, "pk", None):
            self.initial["responsable"] = None  # su propia actividad sale como «Yo»
        if self.instance.pk and self.instance.vence < self.hoy:
            self.fields["vence"].widget.attrs["min"] = self.instance.vence.isoformat()

    def clean_titulo(self):
        titulo = (self.cleaned_data.get("titulo") or "").strip()
        if not titulo:
            raise forms.ValidationError("Escribe qué hay que hacer.")
        return titulo

    def clean_vence(self):
        fecha = self.cleaned_data["vence"]
        error = revisar_fecha(fecha, self.hoy, pasada_permitida=self.instance.vence if self.instance.pk else None)
        if error:
            raise forms.ValidationError(error)
        return fecha

    def datos(self) -> dict:
        """Los campos para servicios.crear o servicios.editar."""
        d = self.cleaned_data
        return {
            "tipo": d["tipo"],
            "titulo": d["titulo"],
            "vence": d["vence"],
            "hora": d.get("hora"),
            "responsable": d.get("responsable") or self.usuario,
            "notas": d.get("notas", ""),
        }


class CompletarForm(forms.Form):
    """Completar con resultado opcional y, si se marca, el siguiente paso (cimejal CompletarTareaForm)."""

    resultado = forms.CharField(label="Resultado", required=False, widget=forms.Textarea(attrs={"rows": 3}))
    programar_siguiente = forms.BooleanField(label="Programar el siguiente paso", required=False)
    sig_tipo = forms.ChoiceField(label="Tipo", required=False)
    sig_titulo = forms.CharField(label="Siguiente paso", max_length=200, required=False)
    sig_vence = forms.DateField(label="Fecha", required=False)
    sig_hora = forms.TimeField(label="Hora", required=False)
    sig_responsable = CampoResponsable(queryset=None, required=False, label="Responsable", empty_label="Yo")

    def __init__(self, *args, actividad=None, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.hoy = timezone.localdate()
        self.usuario = usuario
        self.fields["sig_tipo"].choices = tipos()
        if actividad is not None:
            self.fields["sig_tipo"].initial = actividad.tipo
        self.fields["sig_vence"].widget = _widget_fecha(self.hoy)
        self.fields["sig_hora"].widget = _widget_hora()
        objeto = actividad.objeto if actividad is not None else None
        self.fields["sig_responsable"].queryset = _sin_usuario(responsables_de(objeto), usuario)

    def clean(self):
        datos = super().clean()
        if not datos.get("programar_siguiente"):
            return datos
        if not (datos.get("sig_titulo") or "").strip():
            self.add_error("sig_titulo", "Describe el siguiente paso.")
        if "sig_vence" in self.errors:
            return datos
        fecha = datos.get("sig_vence")
        if not fecha:
            self.add_error("sig_vence", "Pon la fecha del siguiente paso.")
        elif error := revisar_fecha(fecha, self.hoy):
            self.add_error("sig_vence", error)
        return datos

    def siguiente(self) -> dict | None:
        d = self.cleaned_data
        if not d.get("programar_siguiente"):
            return None
        return {
            "tipo": d.get("sig_tipo") or None,
            "titulo": d["sig_titulo"].strip(),
            "vence": d["sig_vence"],
            "hora": d.get("sig_hora"),
            "responsable": d.get("sig_responsable") or self.usuario,
        }


class ReprogramarForm(forms.Form):
    vence = forms.DateField(label="Nueva fecha")
    hora = forms.TimeField(label="Hora", required=False, help_text="Opcional.")
    motivo = forms.CharField(
        label="Motivo", max_length=200, required=False, help_text="Opcional; queda en el historial."
    )

    def __init__(self, *args, actividad=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.hoy = timezone.localdate()
        self.fields["vence"].widget = _widget_fecha(self.hoy)
        self.fields["hora"].widget = _widget_hora()
        if actividad is not None and not self.is_bound:
            # Una vencida se propone para hoy: no se reprograma al pasado (cimejal fill_reprogramar).
            self.initial.setdefault("vence", max(actividad.vence, self.hoy))
            self.initial.setdefault("hora", actividad.hora)

    def clean_vence(self):
        fecha = self.cleaned_data["vence"]
        if error := revisar_fecha(fecha, self.hoy):
            raise forms.ValidationError(error)
        return fecha


class CancelarForm(forms.Form):
    motivo = forms.CharField(
        label="Motivo", max_length=500, required=False, help_text="Opcional; queda en el historial."
    )
