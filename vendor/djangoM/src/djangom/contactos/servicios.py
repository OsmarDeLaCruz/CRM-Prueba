"""Escritura de contactos: alta, edición, archivar y reactivar, direcciones, personas, etiquetas y fusión de
duplicados. Todo dentro de `transaction.atomic` y auditado en la bitácora del contacto (djangom.auditoria).

    from djangom.contactos import servicios as contactos
    c = contactos.crear(request.user, {"tipo": "empresa", "nombre": "Ejemplo", "rfc": "EJE010101AB1", ...})
    c = contactos.actualizar(c, request.user, {"correo": "compras@ejemplo.mx"}, etiquetas=["Mayoreo"])
    contactos.archivar(c, request.user)
    contactos.fusionar(conservar=c, eliminar=otro, usuario=request.user)
    contactos.posibles_duplicados({"nombre": "Ejemplo SA de CV", "telefono": "33 1234 5678"}, usuario=request.user)

Cada función valida con full_clean (las reglas viven en el modelo) y lanza ValidationError con los errores por
campo; un formulario ya validado no los verá. Los cambios de direcciones y personas se registran en la bitácora del
contacto, para que su historial cuente todo en un solo lugar.

Teléfonos: `Contacto.telefono` es siempre el número del `TelefonoDeContacto` principal (vacío si no hay). Los
servicios de teléfonos lo copian al contacto, y escribir `telefono` en crear, actualizar o fusionar mueve el
principal: si el número ya era de otro teléfono, ese pasa a principal; si no, el principal cambia de número.
"""

from dataclasses import dataclass, field

from django.apps import apps
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, transaction
from django.db.models.deletion import ProtectedError
from django.utils import timezone

from djangom.auditoria import Evento, cambios_entre, foto, registrar
from djangom.candados import bloquear

from .duplicados import PosibleDuplicado, nombre_base, posibles_duplicados
from .models import Contacto, Direccion, Etiqueta, PersonaDeContacto, TelefonoDeContacto, Tipo, TipoDireccion

__all__ = [
    "CAMPOS",
    "PosibleDuplicado",
    "ResultadoFusion",
    "actualizar",
    "actualizar_direccion",
    "actualizar_persona",
    "actualizar_telefono",
    "agregar_direccion",
    "agregar_persona",
    "agregar_telefono",
    "archivar",
    "crear",
    "etiquetas_de",
    "fusionar",
    "nombre_base",
    "posibles_duplicados",
    "quitar_direccion",
    "quitar_persona",
    "quitar_telefono",
    "reactivar",
]

CAMPOS = (
    "tipo", "nombre", "nombre_comercial", "es_cliente", "es_proveedor", "rfc", "razon_social", "regimen_fiscal",
    "cp_fiscal", "uso_cfdi", "correo", "telefono", "sitio", "notas", "responsable",
)  # fmt: skip
CAMPOS_AUDITADOS = (*CAMPOS, "activo")
CAMPOS_DIRECCION = (
    "tipo", "calle", "numero_exterior", "numero_interior", "colonia", "municipio", "estado", "cp", "pais", "principal",
)  # fmt: skip
CAMPOS_PERSONA = ("nombre", "puesto", "correo", "telefono", "principal")
CAMPOS_TELEFONO = ("numero", "etiqueta", "whatsapp", "principal")
CAMPOS_FISCALES = ("rfc", "razon_social", "regimen_fiscal", "cp_fiscal", "uso_cfdi")
# Lo que la fusión copia del duplicado al que se conserva cuando este lo tiene vacío.
COMPLETABLES = ("nombre_comercial", "correo", "telefono", "sitio", "responsable")
ETIQUETAS_DIRECCION = {
    TipoDireccion.FISCAL: "Dirección fiscal",
    TipoDireccion.ENTREGA: "Dirección de entrega",
    TipoDireccion.OTRA: "Otra dirección",
}
PERSONA = "Persona de contacto"
TELEFONO = "Teléfono"
ERROR_EN_USO = "{} está en uso en otros registros: no se puede quitar."


def _asignar(objeto, datos, permitidos) -> None:
    sobran = sorted(set(datos) - set(permitidos))
    if sobran:
        raise ValueError(f"Campos que no se pueden escribir aquí: {', '.join(sobran)}.")
    for nombre, valor in datos.items():
        setattr(objeto, nombre, valor)


def _texto_etiquetas(contacto) -> str:
    return ", ".join(sorted((e.nombre for e in contacto.etiquetas.all()), key=str.lower))


def etiquetas_de(valores) -> list[Etiqueta]:
    """Etiquetas a partir de objetos o de nombres; un nombre nuevo crea la etiqueta («mayoreo» es la «Mayoreo» que
    ya existía: el nombre es único sin importar mayúsculas)."""
    resultado = []
    for valor in valores or ():
        if isinstance(valor, Etiqueta):
            resultado.append(valor)
            continue
        nombre = " ".join(str(valor).split())[:60]
        if not nombre:
            continue
        etiqueta = Etiqueta.objects.filter(nombre__iexact=nombre).first()
        if etiqueta is None:
            try:
                with transaction.atomic():
                    etiqueta = Etiqueta.objects.create(nombre=nombre)
            except IntegrityError:  # otra petición la creó entre la consulta y el alta
                etiqueta = Etiqueta.objects.get(nombre__iexact=nombre)
        resultado.append(etiqueta)
    return list({e.pk: e for e in resultado}.values())


def crear(usuario, datos: dict, etiquetas=None, *, origen: str = "") -> Contacto:
    """Da de alta un contacto con `datos` ({campo: valor} de CAMPOS y `extra`) y, si se dan, sus etiquetas."""
    with transaction.atomic():
        contacto = Contacto()
        _asignar(contacto, datos, (*CAMPOS, "extra"))
        contacto.full_clean()
        contacto.save()
        cambios = {
            k: v
            for k, v in cambios_entre(dict.fromkeys(CAMPOS_AUDITADOS), contacto, CAMPOS_AUDITADOS).items()
            if v[1] not in (None, "", False)
        }
        _principal_desde_contacto(contacto, cambios)
        if etiquetas:
            contacto.etiquetas.set(etiquetas_de(etiquetas))
            cambios["etiquetas"] = [None, _texto_etiquetas(contacto)]
        registrar(contacto, usuario, Evento.CREADO, cambios, origen=origen)
    return contacto


def actualizar(contacto: Contacto, usuario, datos: dict, etiquetas=None, *, origen: str = "") -> Contacto:
    """Cambia los campos de `datos` y, si `etiquetas` no es None, deja exactamente esas. Devuelve el contacto leído de
    la base con candado: el que llega pudo cambiarlo ya un ModelForm (is_valid escribe en su instancia)."""
    with transaction.atomic():
        actual = Contacto.objects.select_for_update().get(pk=contacto.pk)
        antes = foto(actual, CAMPOS_AUDITADOS)
        etiquetas_antes = _texto_etiquetas(actual)
        _asignar(actual, datos, (*CAMPOS, "extra"))
        actual.full_clean()
        actual.save()
        cambios = cambios_entre(antes, actual, CAMPOS_AUDITADOS)
        if "telefono" in cambios:
            _principal_desde_contacto(actual, cambios)
        if etiquetas is not None:
            actual.etiquetas.set(etiquetas_de(etiquetas))
            despues = _texto_etiquetas(actual)
            if despues != etiquetas_antes:
                cambios["etiquetas"] = [etiquetas_antes or None, despues or None]
        registrar(actual, usuario, Evento.CAMPO, cambios, origen=origen)
    return actual


def _cambiar_activo(contacto: Contacto, usuario, activo: bool, nota: str) -> Contacto:
    with transaction.atomic():
        actual = Contacto.objects.select_for_update().get(pk=contacto.pk)
        if actual.activo == activo:
            return actual
        actual.activo = activo
        actual.save(update_fields=["activo", "actualizado"])
        evento = Evento.ESTADO if activo else Evento.ARCHIVADO
        registrar(actual, usuario, evento, {"activo": [not activo, activo]}, nota, estado="activo")
    return actual


def archivar(contacto: Contacto, usuario, nota: str = "") -> Contacto:
    """Lo saca de las listas sin borrarlo: su historia (ventas, pagos) sigue apuntando a él."""
    return _cambiar_activo(contacto, usuario, False, nota)


def reactivar(contacto: Contacto, usuario, nota: str = "") -> Contacto:
    return _cambiar_activo(contacto, usuario, True, nota)


def _texto_direccion(d: Direccion | None) -> str | None:
    if d is None:
        return None
    return f"{d.texto} · principal" if d.principal else d.texto


def _texto_persona(p: PersonaDeContacto | None) -> str | None:
    if p is None:
        return None
    partes = [f"{p.nombre} ({p.puesto})" if p.puesto else p.nombre, p.telefono_legible, p.correo]
    return " · ".join(x for x in [*partes, "principal" if p.principal else ""] if x)


def _ordenar_principal(objeto, hermanos: models.QuerySet) -> None:
    """Si `objeto` es principal, los demás dejan de serlo (antes de guardarlo: la base admite uno). Si no hay ningún
    principal entre sus hermanos, `objeto` lo es: la primera dirección de un tipo es la que se propone."""
    otros = hermanos.exclude(pk=objeto.pk)
    if objeto.principal:
        otros.filter(principal=True).update(principal=False)
    elif not otros.filter(principal=True).exists():
        objeto.principal = True


def _promover_otro(hermanos: models.QuerySet) -> None:
    """Al quitar el principal, el siguiente queda en su lugar."""
    if not hermanos.filter(principal=True).exists():
        siguiente = hermanos.order_by("pk").first()
        if siguiente is not None:
            hermanos.filter(pk=siguiente.pk).update(principal=True)


def _guardar_direccion(direccion: Direccion, usuario, datos: dict, antes: str | None) -> Direccion:
    tipo_antes = direccion.tipo
    _asignar(direccion, datos, CAMPOS_DIRECCION)
    direccion.full_clean(exclude=["contacto"], validate_constraints=False)
    _ordenar_principal(direccion, Direccion.objects.filter(contacto=direccion.contacto_id, tipo=direccion.tipo))
    direccion.save()
    if antes is not None and tipo_antes != direccion.tipo:
        _promover_otro(Direccion.objects.filter(contacto=direccion.contacto_id, tipo=tipo_antes))
    etiqueta = ETIQUETAS_DIRECCION[direccion.tipo]
    registrar(direccion.contacto, usuario, Evento.CAMPO, {etiqueta: [antes, _texto_direccion(direccion)]})
    return direccion


def agregar_direccion(contacto: Contacto, usuario, datos: dict) -> Direccion:
    with transaction.atomic():
        return _guardar_direccion(Direccion(contacto=contacto), usuario, datos, None)


def actualizar_direccion(direccion: Direccion, usuario, datos: dict) -> Direccion:
    with transaction.atomic():
        actual = bloquear(Direccion.objects.select_related("contacto"), "contacto").get(pk=direccion.pk)
        return _guardar_direccion(actual, usuario, datos, _texto_direccion(actual))


def quitar_direccion(direccion: Direccion, usuario) -> None:
    """Borra la dirección (si otro módulo la usa y la protege, ValidationError). Si era la principal, la siguiente de
    su tipo toma su lugar."""
    with transaction.atomic():
        actual = Direccion.objects.select_related("contacto").get(pk=direccion.pk)
        texto, etiqueta = _texto_direccion(actual), ETIQUETAS_DIRECCION[actual.tipo]
        try:
            with transaction.atomic():
                actual.delete()
        except ProtectedError:
            raise ValidationError(ERROR_EN_USO.format("La dirección")) from None
        _promover_otro(Direccion.objects.filter(contacto=actual.contacto_id, tipo=actual.tipo))
        registrar(actual.contacto, usuario, Evento.CAMPO, {etiqueta: [texto, None]})


def _guardar_persona(persona: PersonaDeContacto, usuario, datos: dict, antes: str | None) -> PersonaDeContacto:
    _asignar(persona, datos, CAMPOS_PERSONA)
    persona.full_clean(exclude=["contacto"], validate_constraints=False)
    _ordenar_principal(persona, PersonaDeContacto.objects.filter(contacto=persona.contacto_id))
    persona.save()
    registrar(persona.contacto, usuario, Evento.CAMPO, {PERSONA: [antes, _texto_persona(persona)]})
    return persona


def agregar_persona(contacto: Contacto, usuario, datos: dict) -> PersonaDeContacto:
    with transaction.atomic():
        return _guardar_persona(PersonaDeContacto(contacto=contacto), usuario, datos, None)


def actualizar_persona(persona: PersonaDeContacto, usuario, datos: dict) -> PersonaDeContacto:
    with transaction.atomic():
        actual = bloquear(PersonaDeContacto.objects.select_related("contacto"), "contacto").get(pk=persona.pk)
        return _guardar_persona(actual, usuario, datos, _texto_persona(actual))


def quitar_persona(persona: PersonaDeContacto, usuario) -> None:
    with transaction.atomic():
        actual = PersonaDeContacto.objects.select_related("contacto").get(pk=persona.pk)
        texto = _texto_persona(actual)
        try:
            with transaction.atomic():
                actual.delete()
        except ProtectedError:
            raise ValidationError(ERROR_EN_USO.format("La persona")) from None
        _promover_otro(PersonaDeContacto.objects.filter(contacto=actual.contacto_id))
        registrar(actual.contacto, usuario, Evento.CAMPO, {PERSONA: [texto, None]})


def _texto_telefono(t: TelefonoDeContacto | None) -> str | None:
    if t is None:
        return None
    partes = [t.telefono_legible, t.etiqueta, "WhatsApp" if t.whatsapp else "", "principal" if t.principal else ""]
    return " · ".join(x for x in partes if x)


def _sincronizar_telefono(contacto: Contacto, cambios: dict) -> None:
    """Copia el número del principal a `Contacto.telefono` y lo anota en `cambios` si cambió."""
    principal = TelefonoDeContacto.objects.filter(contacto=contacto.pk, principal=True).first()
    nuevo = principal.numero if principal else ""
    if contacto.telefono != nuevo:
        cambios["telefono"] = [contacto.telefono or None, nuevo or None]
        Contacto.objects.filter(pk=contacto.pk).update(telefono=nuevo, actualizado=timezone.now())
        contacto.telefono = nuevo


def _principal_desde_contacto(contacto: Contacto, cambios: dict) -> None:
    """`Contacto.telefono` escrito directo (formulario, importación, fusión) manda sobre el principal. Vaciarlo quita
    el principal y el siguiente toma su lugar, como `quitar_telefono`. Quien llama ya tiene el contacto con candado."""
    filas = TelefonoDeContacto.objects.filter(contacto=contacto.pk)
    principal = filas.filter(principal=True).first()
    if principal is not None and principal.numero == contacto.telefono:
        return
    if not contacto.telefono:
        if principal is not None:
            principal.delete()
            _promover_otro(filas)
            _sincronizar_telefono(contacto, cambios)
        return
    existente = filas.filter(numero=contacto.telefono).first()
    if existente is not None:
        filas.filter(principal=True).update(principal=False)
        filas.filter(pk=existente.pk).update(principal=True)
    elif principal is not None:
        filas.filter(pk=principal.pk).update(numero=contacto.telefono)
    else:
        TelefonoDeContacto.objects.create(contacto=contacto, numero=contacto.telefono, principal=True)


def _guardar_telefono(telefono: TelefonoDeContacto, usuario, datos: dict, antes: str | None) -> TelefonoDeContacto:
    _asignar(telefono, datos, CAMPOS_TELEFONO)
    telefono.full_clean(exclude=["contacto"], validate_constraints=False)
    _ordenar_principal(telefono, TelefonoDeContacto.objects.filter(contacto=telefono.contacto_id))
    telefono.save()
    cambios = {TELEFONO: [antes, _texto_telefono(telefono)]}
    _sincronizar_telefono(telefono.contacto, cambios)
    registrar(telefono.contacto, usuario, Evento.CAMPO, cambios)
    return telefono


def agregar_telefono(contacto: Contacto, usuario, datos: dict) -> TelefonoDeContacto:
    """Agrega un número; el primero, o uno con `principal`, queda como principal y se copia al contacto."""
    with transaction.atomic():
        bloqueado = bloquear(Contacto.objects.filter(pk=contacto.pk)).get()
        return _guardar_telefono(TelefonoDeContacto(contacto=bloqueado), usuario, datos, None)


def actualizar_telefono(telefono: TelefonoDeContacto, usuario, datos: dict) -> TelefonoDeContacto:
    with transaction.atomic():
        actual = bloquear(TelefonoDeContacto.objects.select_related("contacto"), "contacto").get(pk=telefono.pk)
        return _guardar_telefono(actual, usuario, datos, _texto_telefono(actual))


def quitar_telefono(telefono: TelefonoDeContacto, usuario) -> None:
    """Borra el número. Si era el principal, el siguiente toma su lugar y pasa al contacto."""
    with transaction.atomic():
        actual = bloquear(TelefonoDeContacto.objects.select_related("contacto"), "contacto").get(pk=telefono.pk)
        cambios = {TELEFONO: [_texto_telefono(actual), None]}
        actual.delete()
        _promover_otro(TelefonoDeContacto.objects.filter(contacto=actual.contacto_id))
        _sincronizar_telefono(actual.contacto, cambios)
        registrar(actual.contacto, usuario, Evento.CAMPO, cambios)


@dataclass
class ResultadoFusion:
    contacto: Contacto
    movidos: dict[str, int] = field(default_factory=dict)  # {«direcciones»: 2, «pedidos»: 5, …}

    @property
    def total(self) -> int:
        return sum(self.movidos.values())


def _relaciones_externas():
    """(m2m, fk, uno_a_uno) que apuntan a Contacto desde cualquier app, incluidas las ocultas (related_name="+"),
    sin las propias (direcciones y personas, que la fusión mueve a mano) ni las tablas intermedias de un M2M."""
    m2m, fk, uno = [], [], []
    for rel in Contacto._meta.get_fields(include_hidden=True):
        if not rel.auto_created or rel.concrete:
            continue
        if rel.many_to_many:
            m2m.append(rel)
    intermedias = {rel.through for rel in m2m}
    for rel in Contacto._meta.get_fields(include_hidden=True):
        if not rel.auto_created or rel.concrete or rel.many_to_many:
            continue
        modelo = rel.related_model
        if modelo in (Direccion, PersonaDeContacto, TelefonoDeContacto) or modelo in intermedias or modelo._meta.auto_created:
            continue
        (uno if rel.one_to_one else fk).append(rel)
    return m2m, fk, uno


def _mover_m2m(rel, de: Contacto, a: Contacto) -> int:
    """Pasa las filas de la tabla intermedia de `de` a `a`; la que `a` ya tenía se borra en vez de repetirse."""
    intermedia = rel.through
    propia = next(f for f in intermedia._meta.fields if f.is_relation and f.related_model is Contacto)
    otra = next(f for f in intermedia._meta.fields if f.is_relation and f is not propia and f.related_model is not None)
    ya = set(intermedia._base_manager.filter(**{propia.name: a}).values_list(otra.attname, flat=True))
    filas = intermedia._base_manager.filter(**{propia.name: de})
    filas.filter(**{f"{otra.attname}__in": ya}).delete()
    return filas.update(**{propia.name: a})


def _mover_genericas(de: Contacto, a: Contacto) -> dict[str, int]:
    """Lo que cuelga del contacto por GenericForeignKey (adjuntos, notas de otros módulos). La bitácora no se mueve:
    la historia del duplicado se queda con él y la fusión la cita."""
    movidos = {}
    tipo = ContentType.objects.get_for_model(Contacto)
    for modelo in apps.get_models():
        if modelo._meta.label == "djangom_auditoria.Registro":
            continue
        for gfk in (f for f in modelo._meta.private_fields if isinstance(f, GenericForeignKey)):
            campo_id = modelo._meta.get_field(gfk.fk_field)
            texto = isinstance(campo_id, models.CharField | models.TextField)
            filtro = {gfk.ct_field: tipo, gfk.fk_field: str(de.pk) if texto else de.pk}
            n = modelo._base_manager.filter(**filtro).update(**{gfk.fk_field: str(a.pk) if texto else a.pk})
            if n:
                movidos[str(modelo._meta.verbose_name_plural)] = n
    return movidos


def _fotografia(contacto: Contacto) -> dict:
    return {k: v[1] for k, v in cambios_entre(dict.fromkeys(CAMPOS_AUDITADOS), contacto, CAMPOS_AUDITADOS).items()}


def _completar(a: Contacto, b: Contacto) -> None:
    """Lo que `a` tiene vacío lo toma de `b`; los datos fiscales van juntos, solo si `a` no tiene RFC y son del mismo
    tipo (un RFC de 12 no le sirve a una persona). Cliente y proveedor se suman; las notas se juntan."""
    for campo in COMPLETABLES:
        if not getattr(a, campo) and getattr(b, campo):
            setattr(a, campo, getattr(b, campo))
    if not a.rfc and b.rfc and a.tipo == b.tipo:
        for campo in CAMPOS_FISCALES:
            setattr(a, campo, getattr(b, campo))
    elif not a.razon_social and a.rfc == b.rfc:
        a.razon_social = b.razon_social
    a.es_cliente = a.es_cliente or b.es_cliente
    a.es_proveedor = a.es_proveedor or b.es_proveedor
    a.activo = a.activo or b.activo
    if b.notas.strip() and b.notas.strip() not in a.notas:
        a.notas = f"{a.notas.rstrip()}\n\n{b.notas.strip()}".strip()
    a.extra = {**(b.extra or {}), **(a.extra or {})}


def fusionar(conservar: Contacto, eliminar: Contacto, usuario, nota: str = "") -> ResultadoFusion:
    """Junta un duplicado en el contacto que se conserva y borra el duplicado.

    Pasan al que se conserva: direcciones, personas y teléfonos (sin duplicar la principal ni un número), etiquetas, todo lo de otras apps que
    apunta al duplicado por FK o M2M (aunque su related_name sea "+") y lo que cuelga por GenericForeignKey (adjuntos).
    Un OneToOne de otra app que tengan los dos no se puede juntar sin perder uno: ValidationError, y no cambia nada.
    Lo vacío del que se conserva se llena con lo del duplicado (`_completar`). Queda en la bitácora de los dos: el
    duplicado con su foto completa (evento Borrado) y el que se conserva con lo que cambió y cuánto se movió.
    """
    if conservar.pk == eliminar.pk:
        raise ValidationError("Elige dos contactos distintos.")
    with transaction.atomic():
        bloqueados = {c.pk: c for c in Contacto.objects.select_for_update().filter(pk__in=[conservar.pk, eliminar.pk])}
        a, b = bloqueados[conservar.pk], bloqueados[eliminar.pk]
        if a.tipo == Tipo.PERSONA and b.personas.exists():
            raise ValidationError(f"«{b}» tiene personas de contacto y «{a}» es una persona: conserva la empresa.")
        antes, etiquetas_antes = foto(a, CAMPOS_AUDITADOS), _texto_etiquetas(a)
        movidos: dict[str, int] = {}

        principales = set(a.direcciones.filter(principal=True).values_list("tipo", flat=True))
        for d in b.direcciones.all():
            d.principal = d.principal and d.tipo not in principales
            d.contacto = a
            d.save(update_fields=["contacto", "principal"])
            movidos["direcciones"] = movidos.get("direcciones", 0) + 1
        persona_principal = a.personas.filter(principal=True).exists()
        for p in b.personas.all():
            p.principal = p.principal and not persona_principal
            persona_principal = persona_principal or p.principal
            p.contacto = a
            p.save(update_fields=["contacto", "principal"])
            movidos["personas de contacto"] = movidos.get("personas de contacto", 0) + 1
        numeros = set(a.telefonos.values_list("numero", flat=True))
        telefono_principal = a.telefonos.filter(principal=True).exists()
        for t in b.telefonos.exclude(numero__in=numeros):  # los repetidos se van con el duplicado
            t.principal = t.principal and not telefono_principal
            telefono_principal = telefono_principal or t.principal
            t.contacto = a
            t.save(update_fields=["contacto", "principal"])
            movidos["teléfonos"] = movidos.get("teléfonos", 0) + 1
        a.etiquetas.add(*b.etiquetas.all())

        m2m, fks, unos = _relaciones_externas()
        for rel in unos:
            filas = rel.related_model._base_manager.filter(**{rel.field.name: b})
            if not filas.exists():
                continue
            if rel.related_model._base_manager.filter(**{rel.field.name: a}).exists():
                nombre = rel.related_model._meta.verbose_name
                raise ValidationError(
                    f"«{a}» y «{b}» tienen los dos {nombre}: junta esos datos a mano antes de fusionar."
                )
            movidos[str(rel.related_model._meta.verbose_name)] = filas.update(**{rel.field.name: a})
        for rel in fks:
            n = rel.related_model._base_manager.filter(**{rel.field.name: b}).update(**{rel.field.name: a})
            if n:
                nombre = str(rel.related_model._meta.verbose_name_plural)
                movidos[nombre] = movidos.get(nombre, 0) + n
        for rel in m2m:
            n = _mover_m2m(rel, b, a)
            if n:
                nombre = str(rel.related_model._meta.verbose_name_plural)
                movidos[nombre] = movidos.get(nombre, 0) + n
        movidos.update(_mover_genericas(b, a))

        resumen = f"Fusionado en «{a}» (#{a.pk})."
        registrar(b, usuario, Evento.BORRADO, nota=resumen, datos={"fusionado_en": a.pk, "foto": _fotografia(b)})
        _completar(a, b)
        b_pk, b_texto = b.pk, str(b)
        b.delete()  # antes de guardar `a`: el RFC que se le copie es único
        a.full_clean()
        a.save()
        _principal_desde_contacto(a, {})
        cambios = cambios_entre(antes, a, CAMPOS_AUDITADOS)
        despues = _texto_etiquetas(a)
        if despues != etiquetas_antes:
            cambios["etiquetas"] = [etiquetas_antes or None, despues or None]
        cambios["Fusión"] = [None, f"{b_texto} (#{b_pk})"]
        registrar(a, usuario, Evento.CAMPO, cambios, nota, datos={"fusionado": b_pk, "movidos": movidos})
    return ResultadoFusion(a, movidos)
