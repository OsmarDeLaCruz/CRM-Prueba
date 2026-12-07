"""Modelo de djangom.auditoria: un registro de bitácora por evento, sobre cualquier modelo."""

from functools import cached_property

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import FieldDoesNotExist
from django.db import models
from django.utils import timezone

from djangom.conf import ajuste
from djangom.formato import fecha_hora

from ._valores import Linea, etiqueta, legible


class Evento(models.TextChoices):
    CREADO = "creado", "Creado"
    CAMPO = "campo", "Cambio de campo"
    ESTADO = "estado", "Cambio de estado"
    BORRADO = "borrado", "Borrado"
    ARCHIVADO = "archivado", "Archivado"
    NOTA = "nota", "Nota"


# Lo que dice el historial después del nombre de quien lo hizo.
FRASES = {
    Evento.CREADO: "creó el registro",
    Evento.CAMPO: "cambió",
    Evento.ESTADO: "cambió",
    Evento.BORRADO: "borró el registro",
    Evento.ARCHIVADO: "archivó el registro",
    Evento.NOTA: "dejó una nota",
}


class Registro(models.Model):
    """Un evento de la bitácora de un objeto (Creativo CambioEstatus y CambioPago, cimejal CambioEtapa).

    `object_id` es texto para que quepa cualquier pk, entera o UUID (el UUID sin guiones: así lo devuelve el
    CAST en SQLite y así se compara en ultimo_paso_a). `cambios` es {campo: [antes, después]} con valores JSON
    (djangom.auditoria._valores.a_json); una FK, {"pk": …, "texto": …}.
    `estado_campo`/`estado_valor` repiten, en columnas con índice, el campo de estado y su valor nuevo cuando el
    servicio lo marca (registrar(..., estado="campo")): la analítica filtra por ellos sin leer el JSON.
    `origen` es un código libre del proyecto para distinguir por qué se escribió (Creativo: «cancelacion»,
    «relacion»; revertir un pago lee solo los de un origen). `datos` guarda lo que el proyecto necesite para
    deshacer el cambio después (Creativo: la agenda que pisó una entrega).
    """

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, related_name="+")
    object_id = models.CharField(max_length=64)
    objeto = GenericForeignKey("content_type", "object_id")
    objeto_texto = models.CharField("objeto", max_length=200, blank=True)
    evento = models.CharField(max_length=12, choices=Evento.choices)
    fecha = models.DateTimeField(default=timezone.now)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    cambios = models.JSONField(default=dict, blank=True)
    nota = models.TextField(blank=True)
    origen = models.CharField(max_length=30, blank=True)
    estado_campo = models.CharField(max_length=64, blank=True)
    estado_valor = models.CharField(max_length=64, blank=True)
    datos = models.JSONField(default=dict, blank=True)
    # Por dónde llegó el cambio (web, mcp, cli, asistente, automatizacion) y con qué token: djangom.contexto.
    via = models.CharField(max_length=15, blank=True)
    token_id = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["-fecha", "-pk"]
        verbose_name = "registro de auditoría"
        verbose_name_plural = "registros de auditoría"
        indexes = [
            models.Index(fields=["content_type", "object_id", "fecha"], name="dm_auditoria_objeto"),
            models.Index(fields=["fecha"], name="dm_auditoria_fecha"),
            models.Index(fields=["content_type", "estado_campo", "estado_valor", "fecha"], name="dm_auditoria_estado"),
            # Los pasos de un estado por objeto en orden, con el valor incluido: la historia de estados se lee solo
            # del índice (banco de carga, 2026-10-31: tiempo por etapa y conversión del embudo, 260 a 40 ms).
            models.Index(
                fields=["content_type", "estado_campo", "object_id", "fecha", "id"],
                include=["estado_valor"],
                name="dm_auditoria_pasos",
            ),
        ]

    def __str__(self):
        return f"{self.objeto_texto or self.object_id}: {self.get_evento_display()}"

    @property
    def quien(self) -> str:
        """Nombre completo o usuario; sin usuario (procesos, importaciones), AUDITORIA_SIN_USUARIO."""
        if self.usuario is None:
            return ajuste("AUDITORIA_SIN_USUARIO", "El sistema")
        return self.usuario.get_full_name() or self.usuario.get_username()

    @property
    def es_cambio(self) -> bool:
        return self.evento in (Evento.CAMPO, Evento.ESTADO)

    @property
    def frase(self) -> str:
        return FRASES.get(self.evento, self.get_evento_display())

    @property
    def cuando(self) -> str:
        """«16 oct 2026 14:05» en la hora local. La auditoría no pide djangom.ui, así que no usa su filtro."""
        return fecha_hora(self.fecha)

    def _campo(self, modelo, nombre: str):
        if modelo is None:
            return None
        try:
            return modelo._meta.get_field(nombre)
        except FieldDoesNotExist:  # un campo que ya no existe se muestra con su nombre y su valor crudo
            return None

    @cached_property
    def lineas(self) -> list[Linea]:
        """Los cambios legibles, en el orden de los campos del modelo (jsonb de Postgres reordena las llaves).

        No consulta la base: el modelo sale del content_type (select_related en historial) y el texto de una FK
        ya viene guardado.
        """
        modelo = self.content_type.model_class()
        orden = {f.name: i for i, f in enumerate(modelo._meta.fields)} if modelo is not None else {}
        lineas = []
        for nombre in sorted(self.cambios, key=lambda n: (orden.get(n, len(orden)), n)):
            par = self.cambios[nombre]
            antes, despues = (par + [None, None])[:2] if isinstance(par, list) else (None, par)
            campo = self._campo(modelo, nombre)
            lineas.append(Linea(etiqueta(campo, nombre), legible(campo, antes), legible(campo, despues)))
        return lineas
