"""Alta de WhatsApp con un botón (Embedded Signup v4). Estado: en incubación; sin proyecto de origen.

Exige que la app de Meta sea Tech Provider. Apagada por defecto, y el camino de app por cliente no pasa por aquí.

    DJANGOM = {
        ...,                                        # lo de djangom.meta
        "META_EMBEDDED_SIGNUP": True,
        "META_EMBEDDED_SIGNUP_CONFIG_ID": "...",    # la configuración de Facebook Login for Business
        "META_EMBEDDED_SIGNUP_WEBHOOK_URL": "https://crm.ejemplo.mx/meta/webhook/",  # con una app para varios CRM
    }

Otros ajustes: META_EMBEDDED_SIGNUP_ESTADO_MINUTOS (30), META_EMBEDDED_SIGNUP_SDK (para pruebas). También hay que agregar
`path("meta/", include("djangom.meta.urls"))`, que ya pide el webhook, y `djangom.canal_whatsapp`.

El webhook: sin META_EMBEDDED_SIGNUP_WEBHOOK_URL los eventos van a la URL de la app; con él, `subscribed_apps` fija la de este
CRM, con META_VERIFY_TOKEN. Con la app compartida por varios CRM hace falta, y solo alcanza a `messages`: los webhooks de
plantillas y `account_update` siempre van a la URL de la app, así que el estado de plantillas se queda con el barrido.

Los pasos, cada uno confirmado en la base antes del siguiente. Por eso corren después de confirmar la transacción de la
acción y no dentro: dentro, una caída desharía el token ya canjeado y el código no se puede volver a canjear.

- canje: `code` por token. Dura 30 segundos y se usa una vez: no se guarda, y si esto cae hay que volver a abrir el botón.
- verificar: el navegador manda los ids, así que no se les cree: el token tiene que ser de esta app y traer esa WABA en
  `granular_scopes`, y el número estar en `phone_numbers` de esa WABA. Con eso nadie conecta aquí un número ajeno.
- suscribir: `POST <waba>/subscribed_apps`. Repetirlo deja lo mismo.
- registrar: antes pregunta `status`, porque las páginas leídas no dicen qué hace `register` con un número ya registrado, y
  Meta limita los intentos (133016). Se reintenta con el mismo PIN, guardado cifrado. Una respuesta perdida no duplica.
- bandeja: `CuentaMeta` y `Bandeja` en una transacción, con la fila bloqueada. Volver a pasar por el botón con el mismo número
  retoma la misma fila: renueva el token de su cuenta y no crea otra bandeja.

Un cliente solo da de alta en su propio CRM: el estado va firmado con el SECRET_KEY de este CRM, atado al usuario y a su
sesión, y es de un solo uso; y un número que ya está en otra bandeja activa se rechaza antes de gastar el código.

Comprobado en developers.facebook.com/documentation/business-messaging/whatsapp el 2026-11-04:
- `embedded-signup/implementation`: exige Solution Partner o Tech Provider; forma del snippet, de `WA_EMBEDDED_SIGNUP` y de los
  eventos FINISH, FINISH_ONLY_WABA, FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING, FINISH_GRANT_ONLY_API_ACCESS, CANCEL y ERROR; el
  código dura 30 segundos y solo llega con «Finish».
- `embedded-signup/onboarding-customers-as-a-tech-provider`: canje en `GET oauth/access_token` sin `redirect_uri`, suscripción,
  registro con PIN de 6 dígitos, y todo de servidor a servidor. `embedded-signup/version-4`: el aviso de que v2 y v3 caducan
  el 2026-10-15.
- `solution-providers/manage-accounts`: `debug_token` y `granular_scopes`. Ese ejemplo autentica con un token de sistema; aquí
  va el de la app, como `tokens.verificar`: un CRM no tiene el token de sistema del Tech Provider. Falta confirmarlo con Meta.
- `webhooks/override`: `override_callback_uri` y `verify_token`, hasta 200 caracteres, y los campos que no admiten el cambio.
- `reference/whatsapp-business-phone-number/register-api`: registrar dentro de 14 días, o repetir el flujo.
- `support/error-codes`: 133005 PIN incorrecto, 133016 demasiados intentos.
- `facebook-login/facebook-login-for-business`: el token de negocio no vence por defecto; la plantilla «With 60 Expiration
  Token» sí, por eso se guarda `expires_at` y `tokens.barrer` avisa antes.

Fuera: coexistencia (se rechaza su evento), altas sin número, Instagram y Messenger.
"""

import logging
import secrets
from datetime import UTC, datetime, timedelta
from functools import partial
from urllib.parse import urlsplit

from django.apps import apps
from django.contrib.contenttypes.models import ContentType
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import router, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from djangom.acciones.models import Evento as EventoAccion
from djangom.auditoria import Evento, registrar
from djangom.bandeja.models import Bandeja
from djangom.conf import ajuste

from . import graph, tokens
from .models import AltaWhatsapp, CuentaMeta, IntentoAlta, PasoAlta

log = logging.getLogger(__name__)

ORIGEN = "meta"
SAL = "djangom.meta.alta"
EVENTO_COMPLETA = "meta.alta_completada"
CANAL = "whatsapp"
FINALIZADO = "FINISH"
MENSAJES_EVENTO = {
    "FINISH_ONLY_WABA": "El flujo terminó sin número: este alta necesita uno.",
    "FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING": "Un número de la app WhatsApp Business exige coexistencia, y no está disponible.",
    "FINISH_GRANT_ONLY_API_ACCESS": "El flujo solo dio acceso a la API: este alta necesita un número.",
}
MENSAJE_ESTADO = "Esta solicitud de alta no es válida o ya se usó. Vuelve a abrir la pantalla e inténtalo de nuevo."
MENSAJE_CODIGO = "El código de Meta dura 30 segundos y se usa una vez: vuelve a pasar por el botón con el mismo número."
MENSAJE_INTERNO = "Falló algo de nuestro lado. Inténtalo de nuevo; lo ya hecho no se repite."
MAX_ERROR = 2000
ESTADOS_REGISTRADOS = {"CONNECTED"}


def activa() -> bool:
    return bool(ajuste("META_EMBEDDED_SIGNUP", False))


def exigir_activa() -> None:
    if not activa():
        raise ValidationError("El alta con un botón está apagada: DJANGOM['META_EMBEDDED_SIGNUP'].")


def problemas() -> list[str]:
    """Lo que le falta a este CRM para usar el alta. Si la app ya es Tech Provider, solo Meta lo sabe."""
    faltan = [
        f"Falta DJANGOM['{llave}']."
        for llave in ("META_APP_ID", "META_APP_SECRET", "META_EMBEDDED_SIGNUP_CONFIG_ID")
        if not ajuste(llave, "")
    ]
    try:
        tokens.cifrar("prueba")
    except tokens.LlaveInvalida as error:
        faltan.append(str(error))
    if not apps.is_installed("djangom.canal_whatsapp"):
        faltan.append("Falta djangom.canal_whatsapp en INSTALLED_APPS.")
    url = ajuste("META_EMBEDDED_SIGNUP_WEBHOOK_URL", "")
    if url:
        if urlsplit(url).scheme != "https" or len(url) > 200:
            faltan.append("META_EMBEDDED_SIGNUP_WEBHOOK_URL debe ser https y de hasta 200 caracteres.")
        if not ajuste("META_VERIFY_TOKEN", ""):
            faltan.append("META_EMBEDDED_SIGNUP_WEBHOOK_URL necesita DJANGOM['META_VERIFY_TOKEN'].")
    return faltan


def _huella(sesion: str) -> str:
    return salted_hmac(SAL, sesion).hexdigest()


def _vida_estado() -> timedelta:
    return timedelta(minutes=int(ajuste("META_EMBEDDED_SIGNUP_ESTADO_MINUTOS", 30)))


def emitir_estado(usuario, sesion: str) -> str:
    """El estado firmado que lleva el botón. Limpia de paso los vencidos."""
    IntentoAlta.objects.filter(creado__lt=timezone.now() - _vida_estado()).delete()
    nonce = secrets.token_urlsafe(32)
    IntentoAlta.objects.create(nonce=nonce, usuario=usuario)
    return signing.dumps({"n": nonce, "u": usuario.pk, "s": _huella(sesion)}, salt=SAL)


def _consumir_estado(usuario, estado: str, sesion: str) -> None:
    """El mismo mensaje en todos los casos: no se le dice a nadie cuál de las condiciones falló."""
    invalido = ValidationError(MENSAJE_ESTADO)
    try:
        datos = signing.loads(estado, salt=SAL, max_age=_vida_estado())
    except signing.BadSignature:
        raise invalido from None
    if not sesion or datos.get("u") != usuario.pk or not constant_time_compare(datos.get("s", ""), _huella(sesion)):
        raise invalido
    usados = IntentoAlta.objects.filter(nonce=datos.get("n"), usuario=usuario, usado_en__isnull=True)
    if not usados.update(usado_en=timezone.now()):
        raise invalido


def _base() -> str:
    return router.db_for_write(AltaWhatsapp)


def _exigir_numero_libre(phone_number_id: str, bandeja_id: int | None = None) -> None:
    """Lo conectado a mano, por el camino de app por cliente, no se toca."""
    from djangom.canal_whatsapp import ruteo

    ocupada = ruteo.bandeja_de_numero(phone_number_id)
    if ocupada is not None and ocupada.pk != bandeja_id:
        raise ValidationError(f"Ese número ya está en la bandeja «{ocupada.nombre}».")


def _pin_nuevo() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def recibir(usuario, *, estado: str, sesion: str, code: str, waba_id: str, phone_number_id: str, business_id: str = "",
            evento: str = FINALIZADO, pin: str = "") -> AltaWhatsapp:  # fmt: skip
    """Consume el estado, deja la fila lista y programa los pasos. `code` solo existe en memoria, de camino al canje."""
    exigir_activa()
    if faltan := problemas():
        raise ValidationError(" ".join(faltan))
    _consumir_estado(usuario, estado, sesion)
    if evento != FINALIZADO:
        raise ValidationError(MENSAJES_EVENTO.get(evento, "El flujo de Meta no terminó con un número listo."))
    alta, nueva = AltaWhatsapp.objects.get_or_create(
        phone_number_id=phone_number_id, defaults={"waba_id": waba_id, "creada_por": usuario}
    )
    _exigir_numero_libre(phone_number_id, alta.bandeja_id)
    alta.waba_id, alta.business_id = waba_id, business_id
    alta.paso, alta.error, alta.token_cifrado = PasoAlta.CANJE, "", ""
    if pin or not alta.pin_cifrado:
        alta.pin_cifrado = tokens.cifrar(pin or _pin_nuevo())
    alta.actualizada = timezone.now()
    alta.save()
    registrar(alta, usuario, Evento.CREADO if nueva else Evento.CAMPO,
              {"phone_number_id": [None, phone_number_id], "waba_id": [None, waba_id], "paso": [None, alta.paso]},
              origen=ORIGEN)  # fmt: skip
    transaction.on_commit(partial(_avanzar, alta.pk, usuario, code), robust=True, using=_base())
    return alta


def reanudar(usuario, alta: AltaWhatsapp, pin: str = "") -> AltaWhatsapp:
    """Sigue en el paso que falta. `pin` corrige el de un número que ya tenía uno (133005)."""
    exigir_activa()
    if alta.paso == PasoAlta.COMPLETA:
        raise ValidationError("Esta alta ya terminó.")
    if alta.paso == PasoAlta.CANJE:
        raise ValidationError(MENSAJE_CODIGO)
    if pin:
        alta.pin_cifrado = tokens.cifrar(pin)
        alta.save(update_fields=["pin_cifrado"])
        registrar(alta, usuario, Evento.CAMPO, {"pin": ["***", "***"]}, origen=ORIGEN)
    transaction.on_commit(partial(_avanzar, alta.pk, usuario), robust=True, using=_base())
    return alta


def descartar(usuario, alta: AltaWhatsapp) -> None:
    exigir_activa()
    if alta.paso == PasoAlta.COMPLETA:
        raise ValidationError("Esta alta ya terminó: lo que queda es su bandeja y su cuenta.")
    registrar(alta, usuario, Evento.BORRADO, {"phone_number_id": [alta.phone_number_id, None]}, origen=ORIGEN)
    alta.delete()


def _canjear(alta: AltaWhatsapp, code: str) -> dict:
    if not code:
        raise ValidationError(MENSAJE_CODIGO)
    # No idempotente: el código se gasta aunque se pierda la respuesta, y repetirlo solo taparía el error de verdad.
    cuerpo = graph.Graph().pedir("GET", "oauth/access_token", idempotente=False, params={
        "client_id": tokens._app_id(), "client_secret": tokens.secreto_de_app(), "code": code,
    })  # fmt: skip
    if not cuerpo.get("access_token"):
        raise graph.ErrorGraph("Meta no devolvió el token.")
    return {"token_cifrado": tokens.cifrar(cuerpo["access_token"])}


def _verificar(alta: AltaWhatsapp, code: str) -> dict:
    token = tokens.descifrar(alta.token_cifrado)
    cabeceras = {"Authorization": f"Bearer {tokens._app_id()}|{tokens.secreto_de_app()}"}
    cuerpo = graph.Graph().pedir("GET", "debug_token", params={"input_token": token}, cabeceras=cabeceras)
    datos = cuerpo.get("data") or {}
    if not datos.get("is_valid") or str(datos.get("app_id")) != tokens._app_id():
        raise ValidationError("Meta dice que ese token no es válido para esta app.")
    concedidas = {
        str(destino)
        for alcance in datos.get("granular_scopes") or []
        if alcance.get("scope") == "whatsapp_business_management"
        for destino in alcance.get("target_ids") or []
    }
    if alta.waba_id not in concedidas:
        raise ValidationError("El permiso que dio Meta no incluye esa cuenta de WhatsApp.")
    numeros = graph.Graph(token).paginas(f"{alta.waba_id}/phone_numbers")
    numero = next((n for n in numeros if str(n.get("id")) == alta.phone_number_id), None)
    if numero is None:
        raise ValidationError("Ese número no está en esa cuenta de WhatsApp.")
    vence = int(datos.get("expires_at") or 0)
    visible = str(numero.get("display_phone_number") or alta.phone_number_id)
    return {
        "nombre": f"WhatsApp {visible}"[:120],
        "token_expira_en": datetime.fromtimestamp(vence, tz=UTC) if vence else None,
    }


def _suscribir(alta: AltaWhatsapp, code: str) -> dict:
    # Sin cuerpo, Meta quita un `override_callback_uri` anterior: es lo que se quiere si el CRM no fija el suyo.
    url = ajuste("META_EMBEDDED_SIGNUP_WEBHOOK_URL", "")
    cuerpo = {"override_callback_uri": url, "verify_token": ajuste("META_VERIFY_TOKEN", "")} if url else None
    hecho = graph.Graph(tokens.descifrar(alta.token_cifrado)).pedir(
        "POST", f"{alta.waba_id}/subscribed_apps", json=cuerpo, idempotente=True
    )
    if not hecho.get("success"):
        raise graph.ErrorGraph("Meta no confirmó la suscripción.")
    return {}


def _registrar(alta: AltaWhatsapp, code: str) -> dict:
    cliente = graph.Graph(tokens.descifrar(alta.token_cifrado))
    if cliente.pedir("GET", alta.phone_number_id, params={"fields": "status"}).get("status") not in ESTADOS_REGISTRADOS:
        hecho = cliente.pedir("POST", f"{alta.phone_number_id}/register", idempotente=False, json={
            "messaging_product": "whatsapp", "pin": tokens.descifrar(alta.pin_cifrado),
        })  # fmt: skip
        if not hecho.get("success"):
            raise graph.ErrorGraph("Meta no confirmó el registro.")
    return {"pin_cifrado": ""}


def _dar_de_alta(pk: int, usuario) -> None:
    """Cuenta y bandeja juntas o ninguna. La fila bloqueada y el `paso` releído dejan pasar a una sola corrida."""
    from djangom.canal_whatsapp import servicios as servicios_wa

    with transaction.atomic(using=_base()):
        fila = AltaWhatsapp.objects.select_for_update().filter(pk=pk, paso=PasoAlta.BANDEJA).first()
        if fila is None:
            return
        _exigir_numero_libre(fila.phone_number_id, fila.bandeja_id)
        cuenta = fila.cuenta
        if cuenta is None:
            clave = f"wa-{fila.phone_number_id}"
            if CuentaMeta.objects.filter(clave=clave).exists():
                raise ValidationError(f"Ya hay una cuenta de Meta «{clave}» que esta alta no creó.")
            cuenta = CuentaMeta.objects.create(
                clave=clave, nombre=fila.nombre or clave, tipo=CANAL, id_externo=fila.waba_id,
                token_cifrado=fila.token_cifrado, expira_en=fila.token_expira_en,
            )  # fmt: skip
            registrar(cuenta, usuario, Evento.CREADO, {"clave": [None, clave], "tipo": [None, CANAL]}, origen=ORIGEN)
        else:
            tokens.guardar_token(cuenta, tokens.descifrar(fila.token_cifrado), fila.token_expira_en)
            registrar(cuenta, usuario, Evento.CAMPO, {"token": ["***", "***"]}, origen=ORIGEN)
        bandeja = fila.bandeja or Bandeja.objects.create(
            nombre=fila.nombre or f"WhatsApp {fila.phone_number_id}", canal=CANAL
        )
        bandeja.agentes.add(usuario)
        servicios_wa.conectar(
            usuario, bandeja, phone_number_id=fila.phone_number_id, waba_id=fila.waba_id, cuenta=cuenta.clave
        )
        fila.cuenta, fila.bandeja, fila.token_cifrado = cuenta, bandeja, ""
        fila.paso, fila.error, fila.actualizada = PasoAlta.COMPLETA, "", timezone.now()
        fila.save(update_fields=["cuenta", "bandeja", "token_cifrado", "paso", "error", "actualizada"])
        registrar(fila, usuario, Evento.CAMPO, {"paso": [PasoAlta.BANDEJA, PasoAlta.COMPLETA]}, origen=ORIGEN)
        EventoAccion.objects.create(
            nombre=EVENTO_COMPLETA, content_type=ContentType.objects.get_for_model(AltaWhatsapp), object_id=str(fila.pk),
            datos={"accion": None, "salida": {"alta": fila.pk, "bandeja": bandeja.pk, "cuenta": cuenta.pk}},
        )  # fmt: skip


_PASOS = {
    PasoAlta.CANJE: (_canjear, PasoAlta.VERIFICAR),
    PasoAlta.VERIFICAR: (_verificar, PasoAlta.SUSCRIBIR),
    PasoAlta.SUSCRIBIR: (_suscribir, PasoAlta.REGISTRAR),
    PasoAlta.REGISTRAR: (_registrar, PasoAlta.BANDEJA),
}


def _sin_secretos(texto: str, alta: AltaWhatsapp, code: str) -> str:
    """Meta puede citar en su mensaje lo que recibió. El error se muestra y va a la bitácora."""
    ocultos = [code, ajuste("META_APP_SECRET", ""), ajuste("META_VERIFY_TOKEN", "")]
    for cifrado in (alta.token_cifrado, alta.pin_cifrado):
        if cifrado:
            try:
                ocultos.append(tokens.descifrar(cifrado))
            except tokens.LlaveInvalida:
                pass
    for secreto in ocultos:
        if secreto:
            texto = texto.replace(secreto, "***")
    return texto[:MAX_ERROR]


def _texto_de(error: Exception) -> str:
    if isinstance(error, ValidationError):
        return "; ".join(error.messages)
    if isinstance(error, graph.ErrorGraph | tokens.LlaveInvalida | graph.FaltaConfiguracion):
        return str(error)
    # Lo no previsto no se copia: no se sabe qué lleva su mensaje.
    log.error("Falló un paso del alta de WhatsApp: %s", type(error).__name__)
    return MENSAJE_INTERNO


def _anotar_falla(alta: AltaWhatsapp, usuario, paso: str, error: Exception, code: str) -> None:
    texto = _sin_secretos(_texto_de(error), alta, code)
    if AltaWhatsapp.objects.filter(pk=alta.pk, paso=paso).update(error=texto, actualizada=timezone.now()):
        registrar(alta, usuario, Evento.CAMPO, {"error": [paso, texto[:500]]}, origen=ORIGEN)


def _avanzar(pk: int, usuario, code: str = "") -> None:
    """Corre lo que falta, de paso en paso. El `update` condicionado es la llave de cada paso: si otra corrida ya lo movió,
    esta se detiene en vez de pisarla."""
    while True:
        alta = AltaWhatsapp.objects.filter(pk=pk).first()
        if alta is None or alta.paso == PasoAlta.COMPLETA:
            return
        paso = alta.paso
        try:
            if paso == PasoAlta.BANDEJA:
                _dar_de_alta(pk, usuario)
                return
            funcion, siguiente = _PASOS[PasoAlta(paso)]
            campos = funcion(alta, code)
        except Exception as error:
            _anotar_falla(alta, usuario, paso, error, code)
            return
        movida = AltaWhatsapp.objects.filter(pk=pk, paso=paso)
        if not movida.update(paso=siguiente, error="", actualizada=timezone.now(), **campos):
            return
        registrar(alta, usuario, Evento.CAMPO, {"paso": [paso, siguiente]}, origen=ORIGEN)
