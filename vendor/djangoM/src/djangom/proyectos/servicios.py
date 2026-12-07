"""Escritura de proyectos, paquetes y horas: cada función valida, guarda y deja bitácora en una transacción.

Una regla de negocio es un ValidationError por campo. Nada se borra: un paquete se cancela y unas horas se anulan, y lo
anterior queda en `djangom.auditoria`. Las vistas y los agentes entran por `acciones.py`; un CRM puede llamar aquí directo.
"""

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from djangom import permisos
from djangom.acciones.models import Evento as EventoOutbox
from djangom.auditoria import Evento, cambios_entre, foto, registrar

from . import consultas
from .apps import MODULO
from .models import PaqueteHoras, Proyecto, RegistroHoras, estados_cerrados

EVENTO_POR_AGOTARSE = "proyectos.paquete_por_agotarse"
ESTADO = "estado"
CAMPOS_PROYECTO = ("contacto", "nombre", "responsable", "inicio", "fin", "extra", "reporte_semanal", "correo_reporte")
CAMPOS_PAQUETE = ("horas", "inicio", "vence", "notas")
CAMPOS_HORAS = ("proyecto", "fecha", "horas", "descripcion", "facturable")


def _bloquear(*proyectos) -> None:
    """Serializa lo que le pasa a un proyecto: dos horas a la vez no publican dos veces el evento de «por agotarse». En
    orden de pk, para que dos transacciones que tocan dos proyectos no se traben entre sí."""
    ids = sorted({p.pk for p in proyectos})
    list(Proyecto.objects.select_for_update().filter(pk__in=ids).order_by("pk").values_list("pk"))


def _contacto_activo(contacto) -> None:
    if not contacto.activo:
        raise ValidationError({"contacto": "Ese contacto está inactivo."})


def crear_proyecto(
    usuario, contacto, nombre: str, *, responsable=None, estado: str | None = None, inicio=None, fin=None,
    extra: dict | None = None, miembros=(),
) -> Proyecto:  # fmt: skip
    _contacto_activo(contacto)
    proyecto = Proyecto(contacto=contacto, nombre=nombre, responsable=responsable, inicio=inicio, fin=fin,
                        extra=extra or {})  # fmt: skip
    if estado is not None:
        proyecto.estado = estado
    proyecto.full_clean()
    with transaction.atomic():
        proyecto.save()
        if miembros:
            proyecto.miembros.set(miembros)
        registrar(proyecto, usuario, Evento.CREADO, estado=ESTADO)
    return proyecto


def editar_proyecto(proyecto: Proyecto, usuario, datos: dict, miembros=None) -> Proyecto:
    """Cambia los campos que vengan en `datos` (CAMPOS_PROYECTO) y, si vienen, los miembros. El estado va aparte."""
    desconocidos = set(datos) - set(CAMPOS_PROYECTO)
    if desconocidos:
        raise ValueError(f"Campos que no se editan aquí: {sorted(desconocidos)}.")
    if "contacto" in datos and datos["contacto"].pk != proyecto.contacto_id:
        _contacto_activo(datos["contacto"])
    antes = foto(proyecto, CAMPOS_PROYECTO)
    for campo, valor in datos.items():
        setattr(proyecto, campo, valor)
    proyecto.full_clean()
    with transaction.atomic():
        proyecto.save()
        registrar(proyecto, usuario, Evento.CAMPO, cambios_entre(antes, proyecto, CAMPOS_PROYECTO))
        if miembros is not None:
            _cambiar_miembros(proyecto, usuario, miembros)
    return proyecto


def _cambiar_miembros(proyecto: Proyecto, usuario, miembros) -> None:
    nuevos = {m.pk: m for m in miembros}
    if set(nuevos) != set(proyecto.miembros.values_list("pk", flat=True)):
        proyecto.miembros.set(nuevos.values())
        nombres = ", ".join(sorted(consultas.nombre_de(m) for m in nuevos.values())) or "ninguno"
        registrar(proyecto, usuario, Evento.CAMPO, nota=f"Miembros: {nombres}.")


def cambiar_estado(proyecto: Proyecto, usuario, estado: str, nota: str = "") -> Proyecto:
    antes = foto(proyecto, [ESTADO])
    proyecto.estado = estado
    proyecto.full_clean()
    with transaction.atomic():
        proyecto.save()
        registrar(proyecto, usuario, Evento.ESTADO, cambios_entre(antes, proyecto, [ESTADO]), nota, estado=ESTADO)
    return proyecto


def _nota_de_paquete(paquete: PaqueteHoras, usuario, texto: str) -> None:
    """En la bitácora del proyecto, para que su historial cuente también lo contratado."""
    registrar(paquete.proyecto, usuario, Evento.NOTA, nota=f"Paquete de {paquete.horas} h: {texto}.")


def crear_paquete(proyecto: Proyecto, usuario, horas, inicio=None, vence=None, notas: str = "") -> PaqueteHoras:
    paquete = PaqueteHoras(proyecto=proyecto, horas=horas, vence=vence, notas=notas)
    if inicio is not None:
        paquete.inicio = inicio
    paquete.full_clean()
    with transaction.atomic():
        _bloquear(proyecto)
        paquete.save()
        registrar(paquete, usuario, Evento.CREADO)
        _nota_de_paquete(paquete, usuario, "agregado")
        revisar_aviso(proyecto)
    return paquete


def editar_paquete(paquete: PaqueteHoras, usuario, datos: dict) -> PaqueteHoras:
    if not paquete.activo:
        raise ValidationError("Ese paquete ya está cancelado.")
    desconocidos = set(datos) - set(CAMPOS_PAQUETE)
    if desconocidos:
        raise ValueError(f"Campos que no se editan aquí: {sorted(desconocidos)}.")
    antes = foto(paquete, CAMPOS_PAQUETE)
    for campo, valor in datos.items():
        setattr(paquete, campo, valor)
    paquete.full_clean()
    with transaction.atomic():
        _bloquear(paquete.proyecto)
        paquete.save()
        registrar(paquete, usuario, Evento.CAMPO, cambios_entre(antes, paquete, CAMPOS_PAQUETE))
        _nota_de_paquete(paquete, usuario, "editado")
        revisar_aviso(paquete.proyecto)
    return paquete


def cancelar_paquete(paquete: PaqueteHoras, usuario, motivo: str) -> PaqueteHoras:
    """Deja de contar para el saldo; lo que ya consumió pasa a otro paquete o a exceso. La fila se queda."""
    if not paquete.activo:
        raise ValidationError("Ese paquete ya está cancelado.")
    _motivo(motivo)
    antes = foto(paquete, ["activo"])
    paquete.activo = False
    with transaction.atomic():
        _bloquear(paquete.proyecto)
        paquete.save(update_fields=["activo"])
        registrar(paquete, usuario, Evento.CAMPO, cambios_entre(antes, paquete, ["activo"]), motivo)
        _nota_de_paquete(paquete, usuario, f"cancelado ({motivo})")
        revisar_aviso(paquete.proyecto)
    return paquete


def _motivo(motivo: str) -> None:
    if not (motivo or "").strip():
        raise ValidationError({"motivo": "Escribe el motivo: queda en la bitácora."})


def _proyecto_abierto(proyecto: Proyecto) -> None:
    if proyecto.cerrado:
        raise ValidationError({"proyecto": f"«{proyecto}» está cerrado: reábrelo para cambiar sus horas."})


def _fecha_trabajada(fecha) -> None:
    if fecha is not None and fecha > timezone.localdate():
        raise ValidationError({"fecha": "Solo se registran horas ya trabajadas: la fecha no puede estar en el futuro."})


def puede_cargar_a_otros(usuario, proyecto: Proyecto) -> bool:
    return proyecto.responsable_id == usuario.pk or permisos.puede(usuario, f"{MODULO}.administrar")


def _persona_de(proyecto: Proyecto, usuario, persona):
    if persona is None or persona.pk == usuario.pk:
        return usuario
    if not puede_cargar_a_otros(usuario, proyecto):
        raise ValidationError({"persona": "Solo el responsable del proyecto carga horas a otra persona."})
    if not persona.is_active or not permisos.puede(persona, f"{MODULO}.ver"):
        raise ValidationError({"persona": "Esa persona no existe o no tiene acceso a proyectos."})
    return persona


def registrar_horas(
    proyecto: Proyecto, usuario, fecha, horas, descripcion: str = "", facturable: bool = True, persona=None
) -> RegistroHoras:
    """Horas de `persona` (sin ella, de quien registra). Cero, negativas, más de 24 o en un día futuro se rechazan."""
    _proyecto_abierto(proyecto)
    _fecha_trabajada(fecha)
    registro = RegistroHoras(
        proyecto=proyecto, usuario=_persona_de(proyecto, usuario, persona), fecha=fecha, horas=horas,
        descripcion=descripcion, facturable=facturable,
    )  # fmt: skip
    registro.full_clean()
    with transaction.atomic():
        _bloquear(proyecto)
        registro.save()
        registrar(registro, usuario, Evento.CREADO)
        revisar_aviso(proyecto)
    return registro


def corregir_horas(registro: RegistroHoras, usuario, motivo: str, datos: dict) -> RegistroHoras:
    """Cambia los campos de `datos` (CAMPOS_HORAS), con el antes y el después en la bitácora. Mover a otro proyecto vale
    entre proyectos abiertos; los dos recalculan su aviso."""
    desconocidos = set(datos) - set(CAMPOS_HORAS)
    if desconocidos:
        raise ValueError(f"Campos que no se corrigen aquí: {sorted(desconocidos)}.")
    if registro.anulado:
        raise ValidationError("Ese registro ya está anulado.")
    _motivo(motivo)
    origen = registro.proyecto
    _proyecto_abierto(origen)
    _proyecto_abierto(datos.get("proyecto", origen))
    _fecha_trabajada(datos.get("fecha"))
    antes = foto(registro, CAMPOS_HORAS)
    for campo, valor in datos.items():
        setattr(registro, campo, valor)
    registro.full_clean()
    cambios = cambios_entre(antes, registro, CAMPOS_HORAS)
    if not cambios:
        raise ValidationError("No cambiaste nada.")
    destino = registro.proyecto
    with transaction.atomic():
        _bloquear(origen, destino)
        registro.save()
        registrar(registro, usuario, Evento.CAMPO, cambios, motivo)
        revisar_aviso(origen)
        if destino.pk != origen.pk:
            revisar_aviso(destino)
    return registro


def anular_horas(registro: RegistroHoras, usuario, motivo: str) -> RegistroHoras:
    """Deja de contar en saldo y consultas. La fila se queda, con quién y por qué."""
    if registro.anulado:
        raise ValidationError("Ese registro ya está anulado.")
    _motivo(motivo)
    _proyecto_abierto(registro.proyecto)
    antes = foto(registro, ["anulado"])
    registro.anulado = True
    with transaction.atomic():
        _bloquear(registro.proyecto)
        registro.save(update_fields=["anulado", "actualizado"])
        registrar(registro, usuario, Evento.CAMPO, cambios_entre(antes, registro, ["anulado"]), motivo)
        revisar_aviso(registro.proyecto)
    return registro


def revisar_aviso(proyecto: Proyecto, al=None) -> bool:
    """Publica `proyectos.paquete_por_agotarse` si el proyecto acaba de cruzar el umbral; True si lo publicó. Al volver
    a tener horas se rearma. Corre dentro de la transacción del cambio: si se revierte, el evento también."""
    if proyecto.cerrado:
        return False
    saldo = consultas.saldo_de(proyecto, al)
    # De la base y no de la instancia: esta pudo leerse antes de esperar el candado de otra transacción que ya avisó.
    ya_avisado = Proyecto.objects.values_list("aviso_agotamiento", flat=True).get(pk=proyecto.pk)
    if saldo.por_agotarse == ya_avisado:
        return False
    Proyecto.objects.filter(pk=proyecto.pk).update(aviso_agotamiento=saldo.por_agotarse)
    proyecto.aviso_agotamiento = saldo.por_agotarse
    if not saldo.por_agotarse:
        return False
    EventoOutbox.objects.create(
        nombre=EVENTO_POR_AGOTARSE, content_type=ContentType.objects.get_for_model(Proyecto),
        object_id=str(proyecto.pk),
        datos={"accion": None, "salida": {
            "proyecto": proyecto.pk, "nombre": proyecto.nombre, "contacto": proyecto.contacto_id,
            "responsable": proyecto.responsable_id, "estado": saldo.estado, "porcentaje": saldo.porcentaje,
            "disponibles": str(saldo.disponibles), "excedidas": str(saldo.excedidas),
            "paquetes": [p.id for p in saldo.paquetes if p.estado == "vigente"],
        }},
    )  # fmt: skip
    return True


def revisar_avisos(usuario, al=None) -> list[Proyecto]:
    """Repasa los proyectos abiertos que `usuario` ve y publica los avisos pendientes: un paquete que venció puede cruzar
    el umbral sin que nadie registre horas. Para una regla programada o un cron; devuelve los que avisaron."""
    avisados = []
    qs = permisos.visibles(usuario, Proyecto.objects.exclude(estado__in=estados_cerrados()))
    for proyecto in qs.filter(pk__in=PaqueteHoras.objects.filter(activo=True).values("proyecto")):
        with transaction.atomic():
            _bloquear(proyecto)
            if revisar_aviso(proyecto, al):
                avisados.append(proyecto)
    return avisados
