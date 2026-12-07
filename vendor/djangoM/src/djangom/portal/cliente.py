"""Lo que hace el cliente con su propia sesión. No son acciones: `acciones.ejecutar` corre como un usuario del CRM con
permisos, y aquí no hay usuario. Cada función recibe la cuenta ya validada por `seguridad.de_portal`, o no recibe
ninguna (entrar, recuperar, enlace) y entonces responde igual exista o no la cuenta.

Lo que escribe deja un Evento para las automatizaciones, con una Ejecucion `contaminado=True`: su texto es de terceros.
"""

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.http import Http404
from django.utils import timezone

from djangom import contexto
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.adjuntos import servicios as adjuntos
from djangom.adjuntos.models import Adjunto
from djangom.auditoria import Evento as EventoBitacora
from djangom.auditoria import registrar
from djangom.auditoria.bitacora import clave
from djangom.conf import ajuste
from djangom.contactos.models import Contacto

from . import bitacora, enlaces, recursos, sesion
from .models import CuentaPortal, EventoAcceso, Motivo, RevisionDocumento, Solicitud

ORIGEN = "portal"


class Bloqueada(Exception):
    """Pasó del límite de intentos, tenga o no cuenta ese correo."""


class Excedida(ValidationError):
    """Pasó del tope por hora de escrituras de la cuenta."""


def _tope_ip() -> int:
    return int(ajuste("PORTAL_TASA_POR_IP", 20))


def entrar(request, correo: str, contrasena: str) -> CuentaPortal | None:
    """La cuenta si correo y contraseña coinciden. Corre el hash aunque la cuenta no exista, esté revocada o no tenga
    contraseña (check_password con un hash vacío gasta lo mismo). Una cuenta del personal no está en esta tabla."""
    correo = bitacora.normalizar_correo(correo)
    if bitacora.excedida(request, (EventoAcceso.ENTRADA_FALLIDA,), correo=correo,
                         por_correo=int(ajuste("PORTAL_TASA_POR_CUENTA", 5)), por_ip=_tope_ip()):  # fmt: skip
        raise Bloqueada
    cuenta = CuentaPortal.objects.select_related("contacto").filter(correo=correo).first()

    def mejorar_hash(crudo):
        cuenta.contrasena = make_password(crudo)
        cuenta.save(update_fields=["contrasena"])

    coincide = check_password(contrasena, cuenta.contrasena if cuenta else "", setter=mejorar_hash)
    if not coincide or cuenta is None or not cuenta.puede_entrar:
        bitacora.anotar(request, EventoAcceso.ENTRADA_FALLIDA, correo=correo, cuenta=cuenta)
        return None
    cuenta.ultimo_acceso = timezone.now()
    cuenta.save(update_fields=["ultimo_acceso"])
    bitacora.anotar(request, EventoAcceso.ENTRADA, correo=correo, cuenta=cuenta)
    return cuenta


def solicitar_recuperacion(request, correo: str) -> None:
    """Manda el enlace si el correo es de una cuenta que puede entrar. La pantalla responde igual en todos los casos,
    también al pasarse del límite; el correo sale al guardado en la cuenta, nunca al que se escribió."""
    correo = bitacora.normalizar_correo(correo)
    limite = int(ajuste("PORTAL_TASA_RECUPERAR", 3))
    if bitacora.excedida(request, (EventoAcceso.RECUPERACION,), correo=correo, por_correo=limite, por_ip=_tope_ip()):
        return
    bitacora.anotar(request, EventoAcceso.RECUPERACION, correo=correo)
    cuenta = CuentaPortal.objects.select_related("contacto").filter(correo=correo).first()
    if cuenta is None or not cuenta.puede_entrar:
        return
    crudo = enlaces.emitir(cuenta, Motivo.RECUPERAR)
    transaction.on_commit(lambda: enlaces.enviar(cuenta, crudo, Motivo.RECUPERAR, segundo_plano=True))


def enlace_valido(request, crudo: str) -> bool:
    """Revisa un enlace sin gastarlo. Anota los inválidos, que además cuentan para el límite por IP."""
    token = enlaces.vigente(crudo)
    if token is not None and token.cuenta.puede_entrar:
        return True
    bitacora.anotar(request, EventoAcceso.ENLACE_INVALIDO)
    return False


def enlaces_bloqueados(request) -> bool:
    return bitacora.excedida(request, (EventoAcceso.ENLACE_INVALIDO,), por_ip=_tope_ip())


def _revisar_contrasena(contrasena: str, cuenta: CuentaPortal) -> None:
    """Un piso propio además de AUTH_PASSWORD_VALIDATORS: el proyecto puede tener esa lista vacía."""
    minimo = int(ajuste("PORTAL_CONTRASENA_MIN", 10))
    if len(contrasena) < minimo:
        raise ValidationError(f"Usa al menos {minimo} caracteres.")
    validate_password(contrasena, user=cuenta)


@transaction.atomic
def definir_contrasena(request, crudo: str, contrasena: str) -> bool:
    """Gasta el enlace y pone la contraseña; False si el enlace ya no sirve. El candado sobre el token hace que dos
    envíos simultáneos no lo usen dos veces. Cierra toda sesión abierta: quien robó la anterior ya no sigue dentro.
    No abre sesión: la persona entra con su contraseña, y un enlace reenviado no da acceso directo."""
    token = enlaces.vigente_con_candado(crudo)
    if token is None or not token.cuenta.puede_entrar:
        bitacora.anotar(request, EventoAcceso.ENLACE_INVALIDO)
        return False
    cuenta = token.cuenta
    _revisar_contrasena(contrasena, cuenta)
    cuenta.contrasena = make_password(contrasena)
    cuenta.save(update_fields=["contrasena"])
    enlaces.anular(cuenta)
    sesion.cerrar_todas(cuenta)
    registrar(cuenta, None, EventoBitacora.NOTA, nota="Puso su contraseña con el enlace del correo.", origen=ORIGEN)
    bitacora.anotar(request, EventoAcceso.ENLACE_USADO, correo=cuenta.correo, cuenta=cuenta, detalle=token.motivo)
    return True


def salir(request, cuenta: CuentaPortal, respuesta) -> None:
    sesion.cerrar(request, respuesta)
    bitacora.anotar(request, EventoAcceso.SALIDA, correo=cuenta.correo, cuenta=cuenta)


def _publicar(nombre: str, objeto, cuenta: CuentaPortal) -> None:
    ejecucion = Ejecucion.objects.create(
        accion=nombre, via=contexto.actual().via, contaminado=True, resultado=Resultado.OK, datos={"cuenta": cuenta.pk},
        content_type=ContentType.objects.get_for_model(objeto), object_id=clave(objeto),
    )  # fmt: skip
    Evento.objects.create(
        nombre=nombre, ejecucion=ejecucion, content_type=ejecucion.content_type, object_id=ejecucion.object_id,
        datos={"cuenta": cuenta.pk, "contacto": cuenta.contacto_id, "contaminado": True},
    )  # fmt: skip


def tipos_pedidos(cuenta: CuentaPortal):
    """Los documentos que se le piden a este contacto: los tipos de djangom.adjuntos que aplican."""
    return adjuntos.tipos_para(cuenta.contacto)


def subir_documento(request, cuenta: CuentaPortal, tipo_pk, archivo) -> RevisionDocumento:
    """El archivo pasa por la revisión de tipo real de djangom.adjuntos (ArchivoRechazado). Un tipo que no aplica al
    contacto es 404. El adjunto cuelga del contacto de la sesión; el cliente nunca elige el dueño."""
    tipo = tipos_pedidos(cuenta).filter(pk=tipo_pk).first()
    if tipo is None:
        raise Http404("Ese documento no aplica")
    if bitacora.escrituras_excedidas(cuenta, EventoAcceso.SUBIDA):
        raise Excedida("Subiste demasiados archivos en esta hora. Intenta más tarde.")
    with transaction.atomic():
        adjunto = adjuntos.subir(cuenta.contacto, archivo, None, tipo=tipo)
        adjunto.extra = {**adjunto.extra, "portal": {"cuenta": cuenta.pk, "contaminado": True}}
        adjunto.save(update_fields=["extra"])
        revision = RevisionDocumento.objects.create(adjunto=adjunto, contacto=cuenta.contacto, cuenta=cuenta)
        registrar(revision, None, EventoBitacora.CREADO, {"estatus": [None, revision.estatus]}, estado="estatus",
                  origen=ORIGEN, datos={"cuenta": cuenta.pk})  # fmt: skip
        _publicar("portal.documento_subido", revision, cuenta)
        bitacora.anotar(request, EventoAcceso.SUBIDA, correo=cuenta.correo, cuenta=cuenta,
                        detalle=f"revision:{revision.pk}")  # fmt: skip
    return revision


def documentos_de(cuenta: CuentaPortal) -> list[dict]:
    """Cada documento pedido con la última revisión de lo que subió este contacto. Solo lee revisiones: lo que el
    personal guardó en el expediente no sale."""
    ultimas = (
        RevisionDocumento.objects.filter(contacto=cuenta.contacto, adjunto__tipo__isnull=False)
        .order_by()
        .values("adjunto__tipo")
        .annotate(ultima=Max("pk"))
        .values_list("ultima", flat=True)
    )
    filas = RevisionDocumento.objects.filter(pk__in=list(ultimas)).select_related("adjunto")
    revisiones = {r.adjunto.tipo_id: r for r in filas}
    return [{"tipo": t, "revision": revisiones.get(t.pk)} for t in tipos_pedidos(cuenta)]


def crear_solicitud(request, cuenta: CuentaPortal, asunto: str, detalle: str = "") -> Solicitud:
    if bitacora.escrituras_excedidas(cuenta, EventoAcceso.SOLICITUD):
        raise Excedida("Enviaste demasiadas solicitudes en esta hora. Intenta más tarde.")
    asunto = (asunto or "").strip()
    if not asunto:
        raise ValidationError({"asunto": "Escribe qué necesitas."})
    with transaction.atomic():
        solicitud = Solicitud.objects.create(contacto=cuenta.contacto, cuenta=cuenta, asunto=asunto[:200],
                                             detalle=(detalle or "").strip()[:5000])  # fmt: skip
        registrar(solicitud, None, EventoBitacora.CREADO, {"estado": [None, solicitud.estado]}, estado="estado",
                  origen=ORIGEN, datos={"cuenta": cuenta.pk})  # fmt: skip
        _publicar("portal.solicitud_creada", solicitud, cuenta)
        bitacora.anotar(request, EventoAcceso.SOLICITUD, correo=cuenta.correo, cuenta=cuenta,
                        detalle=f"solicitud:{solicitud.pk}")  # fmt: skip
    return solicitud


def _dueno_en_alcance(cuenta: CuentaPortal, adjunto: Adjunto) -> bool:
    """El dueño del archivo se comprueba al bajarlo: si el registro cambia de cliente, el acceso se va con él."""
    modelo = adjunto.content_type.model_class()
    if modelo is Contacto:
        # Un archivo del contacto no cuelga de ningún recurso de filas: lo abre el recurso «documentos».
        return recursos.de_clave("documentos") is not None and adjunto.object_id == str(cuenta.contacto_id)
    for recurso in recursos.todos():
        if recurso.modelo is modelo:
            try:
                if recursos.consulta(recurso, cuenta).filter(pk=adjunto.object_id).exists():
                    return True
            except (ValueError, ValidationError):
                continue
    return False


def _visibles():
    return Adjunto.objects.filter(archivado=False, actual=True, visible_portal__isnull=False)


def adjunto_descargable(cuenta: CuentaPortal, pk: int) -> Adjunto:
    adjunto = _visibles().select_related("content_type").filter(pk=pk).first()
    if adjunto is None or not _dueno_en_alcance(cuenta, adjunto):
        raise Http404("No encontrado")
    return adjunto


def adjuntos_visibles_de(objeto) -> list[Adjunto]:
    """Los archivos marcados de un objeto que la vista ya acotó a la cuenta."""
    tipo = ContentType.objects.get_for_model(objeto)
    return list(_visibles().filter(content_type=tipo, object_id=clave(objeto)).order_by("-subido_en", "-pk"))


def anotar_descarga(request, cuenta: CuentaPortal, adjunto: Adjunto) -> None:
    bitacora.anotar(request, EventoAcceso.DESCARGA, correo=cuenta.correo, cuenta=cuenta, detalle=f"adjunto:{adjunto.pk}")
    registrar(adjunto, None, EventoBitacora.NOTA, nota="Lo descargó una cuenta del portal.", origen=ORIGEN,
              datos={"cuenta": cuenta.pk})  # fmt: skip
