"""Altas y ediciones de las fichas COEBSA de los catálogos: cliente, proveedor y producto, con sus equivalencias.

Los datos generales van por los servicios de djangoM (djangom.contactos, djangom.catalogo); aquí solo lo que cuelga de
ellos en las apps de COEBSA (comercial.FichaCliente, abasto.FichaProveedor, almacen.FichaProducto y Equivalencia).
Viven en catalogos para no chocar con los servicios de cada área mientras se construyen sus pantallas; cada cambio
queda en la bitácora del contacto o del producto con `registrar`.

Códigos: el del cliente (C0001) y la clave de pieza especial (ESP-0001) salen de una serie de djangom.folios, no de
leer el mayor existente (defecto 17 del original: dos altas a la vez chocaban).
"""

import re
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from djangom.auditoria import Evento, cambios_entre, foto, registrar
from djangom.catalogo import servicios as catalogo
from djangom.catalogo.models import Producto
from djangom.contactos import servicios as contactos
from djangom.contactos.models import Contacto, Tipo, revisar_fiscales
from djangom.folios.formato import Reinicio
from djangom.folios.models import Serie
from djangom.folios.servicios import fijar_ultimo, siguiente
from djangom.sat import es_rfc_generico, normalizar_rfc

from abasto.models import FichaProveedor
from almacen.models import Equivalencia, FichaProducto, Marca
from comercial.models import FichaCliente

CAMPOS_FICHA_CLIENTE = ("codigo", "condiciones_pago", "dias_credito", "limite_credito", "moneda", "es_cuenta_clave",
                        "portal_activo", "portal_mostrar_cantidad")  # fmt: skip
CAMPOS_FICHA_PROVEEDOR = ("moneda", "dias_credito", "tiempo_entrega_dias", "descuento_fijo")
CAMPOS_FICHA_PRODUCTO = ("marca", "linea", "familia", "descripcion_corta", "nota_ubicacion", "es_equipo",
                         "margen_sugerido", "costo_ultimo", "moneda_costo", "costo_ultimo_fecha", "imagen", "datos_tecnicos")  # fmt: skip
SERIE_CLIENTE = "coebsa-cliente"
SERIE_ESPECIAL = "coebsa-pieza-especial"


def _serie(clave: str, prefijo: str, existentes) -> None:
    """Crea la serie la primera vez y la hace seguir después del mayor código ya capturado (demo o importación)."""
    _, nueva = Serie.objects.get_or_create(
        clave=clave, defaults={"prefijo": prefijo, "formato": "{prefijo}{numero}", "relleno": 4,
                               "reinicio": Reinicio.NUNCA},
    )  # fmt: skip
    if nueva:
        patron = re.compile(rf"^{re.escape(prefijo)}(\d+)$")
        numeros = [int(m.group(1)) for v in existentes if v and (m := patron.match(v))]
        if numeros:
            fijar_ultimo(clave, max(numeros))


def codigo_cliente() -> str:
    """El siguiente código de cliente (C0001). Dentro de la transacción del alta."""
    _serie(SERIE_CLIENTE, "C", FichaCliente.objects.values_list("codigo", flat=True))
    return siguiente(SERIE_CLIENTE)


def clave_especial() -> str:
    """La siguiente clave de pieza especial (ESP-0001). Dentro de la transacción del alta."""
    _serie(SERIE_ESPECIAL, "ESP-", Producto.objects.filter(codigo__startswith="ESP-").values_list("codigo", flat=True))
    return siguiente(SERIE_ESPECIAL)


def _guardar_ficha(modelo, llave: str, objeto, usuario, datos: dict, campos, etiqueta: str):
    sobran = sorted(set(datos) - set(campos))
    if sobran:
        raise ValueError(f"Campos que no se pueden escribir en la {etiqueta}: {', '.join(sobran)}.")
    ficha = modelo.objects.select_for_update().filter(**{llave: objeto}).first()
    nueva = ficha is None
    if nueva:
        ficha = modelo(**{llave: objeto})
    antes = dict.fromkeys(campos) if nueva else foto(ficha, campos)
    for campo, valor in datos.items():
        setattr(ficha, campo, valor)
    ficha.full_clean(exclude=[llave])
    ficha.save()
    cambios = {k: v for k, v in cambios_entre(antes, ficha, campos, modelo=modelo).items()
               if not nueva or v[1] not in (None, "", False, 0, Decimal("0"))}  # fmt: skip
    if cambios:
        registrar(objeto, usuario, Evento.CAMPO, cambios, f"Cambió la {etiqueta}.")
    return ficha


# Clientes


def guardar_ficha_cliente(contacto: Contacto, usuario, datos: dict) -> FichaCliente:
    """Crea o actualiza la ficha COEBSA del cliente. Sin código, le asigna el siguiente."""
    if not contacto.es_cliente:
        raise ValidationError("Este contacto no es cliente.")
    with transaction.atomic():
        datos = dict(datos)
        actual = FichaCliente.objects.filter(contacto=contacto).values_list("codigo", flat=True).first()
        codigo = (datos.get("codigo", actual) or "").strip() or actual or codigo_cliente()
        datos["codigo"] = codigo
        if FichaCliente.objects.filter(codigo__iexact=codigo).exclude(contacto=contacto).exists():
            raise ValidationError({"codigo": "Ese código ya es de otro cliente."})
        return _guardar_ficha(FichaCliente, "contacto", contacto, usuario, datos, CAMPOS_FICHA_CLIENTE,
                              "ficha de cliente")


CAMPOS_FISCALES_PARCIALES = ("rfc", "regimen_fiscal", "cp_fiscal")


def _fiscales_incompletos(datos: dict) -> bool:
    """Si `datos` trae un RFC válido pero le falta el régimen o el código postal fiscal (lo que djangoM rechaza)."""
    errores = revisar_fiscales(datos.get("tipo") or Tipo.EMPRESA, datos.get("rfc") or "", datos.get("regimen_fiscal") or "",
                               datos.get("cp_fiscal") or "", datos.get("uso_cfdi") or "")
    return bool(errores) and set(errores) <= {"regimen_fiscal", "cp_fiscal"} and bool(normalizar_rfc(datos.get("rfc") or ""))


def faltantes_fiscales(contacto) -> list[str]:
    """Lo que le falta a un cliente para poder facturarle, en palabras para la alerta del alta rápida."""
    faltan = []
    if not contacto.rfc:
        faltan.append("RFC")
    if not contacto.cp_fiscal:
        faltan.append("código postal fiscal")
    if contacto.rfc and not contacto.rfc_generico and not contacto.regimen_fiscal:
        faltan.append("régimen fiscal")
    return faltan


def crear_cliente(usuario, datos: dict, ficha: dict | None = None, etiquetas=None, persona: dict | None = None,
                  *, fiscal_incompleto: bool = False):
    """Alta de cliente: el contacto por djangom.contactos, su ficha y, si viene, la persona de contacto principal
    (el original guardaba «Contacto» como texto en notas, defecto 16).

    `fiscal_incompleto` (alta rápida desde la cotización): un RFC válido sin código postal o sin régimen se guarda
    igual, con la bitácora que deja el alta. djangoM exige los tres juntos (CFDI 4.0) y no se cambia: el contacto se
    crea sin esos campos y se escriben aparte, ya revisados el RFC y que no esté repetido. Sin esos datos no se
    puede facturar al cliente; la ficha los pide al editar."""
    parciales = {}
    if fiscal_incompleto and _fiscales_incompletos(datos):
        parciales = {c: datos.get(c) or "" for c in CAMPOS_FISCALES_PARCIALES}
        parciales["rfc"] = normalizar_rfc(parciales["rfc"])
        datos = {**datos, **dict.fromkeys(CAMPOS_FISCALES_PARCIALES, "")}
        if Contacto.objects.filter(rfc=parciales["rfc"]).exists() and not es_rfc_generico(parciales["rfc"]):
            raise ValidationError({"rfc": [ValidationError("Ya hay un contacto con ese RFC.", code="rfc_duplicado")]})
    with transaction.atomic():
        contacto = contactos.crear(usuario, {**datos, "es_cliente": True}, etiquetas)
        if parciales:
            Contacto.objects.filter(pk=contacto.pk).update(**parciales)
            contacto.refresh_from_db()
            registrar(contacto, usuario, Evento.CAMPO,
                      {"RFC": [None, parciales["rfc"]], "Código postal fiscal": [None, parciales["cp_fiscal"] or None],
                       "Régimen fiscal": [None, parciales["regimen_fiscal"] or None]})
        guardar_ficha_cliente(contacto, usuario, ficha or {})
        if persona and (persona.get("nombre") or "").strip():
            contactos.agregar_persona(contacto, usuario, {"principal": True, **persona})
    return contacto


# Proveedores


def guardar_ficha_proveedor(contacto: Contacto, usuario, datos: dict, marcas=None) -> FichaProveedor:
    """Crea o actualiza la ficha COEBSA del proveedor; `marcas` (no None) deja exactamente esas."""
    if not contacto.es_proveedor:
        raise ValidationError("Este contacto no es proveedor.")
    with transaction.atomic():
        ficha = _guardar_ficha(FichaProveedor, "contacto", contacto, usuario, datos, CAMPOS_FICHA_PROVEEDOR,
                               "ficha de proveedor")
        if marcas is not None:
            antes = ", ".join(sorted(m.nombre for m in ficha.marcas.all()))
            ficha.marcas.set(marcas)
            despues = ", ".join(sorted(m.nombre for m in ficha.marcas.all()))
            if antes != despues:
                registrar(contacto, usuario, Evento.CAMPO, {"Marcas": [antes or None, despues or None]})
    return ficha


def crear_proveedor(usuario, datos: dict, ficha: dict | None = None, marcas=None, persona: dict | None = None):
    with transaction.atomic():
        contacto = contactos.crear(usuario, {"es_cliente": False, **datos, "es_proveedor": True})
        guardar_ficha_proveedor(contacto, usuario, ficha or {}, marcas)
        if persona and (persona.get("nombre") or "").strip():
            contactos.agregar_persona(contacto, usuario, {"principal": True, **persona})
    return contacto


# Productos


def marca_por_nombre(nombre: str) -> Marca | None:
    """La marca con ese nombre sin distinguir mayúsculas; si no existe, se crea (el selector «Agregar marca nueva»)."""
    nombre = " ".join((nombre or "").split())[:80]
    if not nombre:
        return None
    marca = Marca.objects.filter(nombre__iexact=nombre).first()
    return marca or Marca.objects.create(nombre=nombre)


def limpiar_descripcion(codigo: str, texto: str) -> str:
    """Quita la clave repetida al inicio («0.2248.223 - SELLO» pasa a «SELLO»)."""
    texto = " ".join((texto or "").split())
    if codigo and texto.upper().startswith(codigo.upper()):
        resto = texto[len(codigo):].lstrip(" -–:·")
        return resto or texto
    return texto


def guardar_ficha_producto(producto: Producto, usuario, datos: dict) -> FichaProducto:
    """La ficha y, si vienen (`datos["ubicaciones"]`: [(ubicación, nivel)]), exactamente esas ubicaciones."""
    from almacen.servicios import fijar_ubicaciones

    datos = dict(datos)
    ubicaciones = datos.pop("ubicaciones", None)
    with transaction.atomic():
        ficha = _guardar_ficha(FichaProducto, "producto", producto, usuario, datos, CAMPOS_FICHA_PRODUCTO,
                               "ficha del producto")
        if ubicaciones is not None:
            fijar_ubicaciones(ficha, ubicaciones, usuario)
    return ficha


def crear_producto(usuario, datos: dict, ficha: dict | None = None, *, especial: bool = False, minimo=None):
    """Alta de producto con su ficha. Pieza especial: no inventariable y, sin clave, la siguiente ESP-NNNN."""
    from almacen.servicios import fijar_minimo

    with transaction.atomic():
        datos = dict(datos)
        codigo = (datos.get("codigo") or "").strip().upper()
        if not codigo:
            if not especial:
                raise ValidationError({"codigo": "Escribe la clave del producto."})
            codigo = clave_especial()
        if Producto.objects.filter(codigo__iexact=codigo).exists():
            raise ValidationError({"codigo": "Ya existe un producto con esa clave."})
        datos["codigo"] = codigo
        datos["nombre"] = limpiar_descripcion(codigo, datos.get("nombre", ""))
        if especial:
            datos["inventariable"] = False
        producto = catalogo.crear_producto(datos, usuario)
        ficha = dict(ficha or {})
        if ficha.get("costo_ultimo") is not None and not ficha.get("costo_ultimo_fecha"):
            from django.utils import timezone

            ficha["costo_ultimo_fecha"] = timezone.localdate()
        guardar_ficha_producto(producto, usuario, ficha)
        if minimo:
            producto = fijar_minimo(producto, minimo, usuario)
    return producto


def actualizar_producto(producto: Producto, usuario, datos: dict, ficha: dict, minimo=None) -> Producto:
    """Datos generales, ficha y mínimo (almacen.servicios.fijar_minimo). La clave solo la cambia quien tiene la bandera
    «clave_producto»; djangom.catalogo registra el antes y el después en el historial del producto. Las partidas de
    cotizaciones, remisiones, órdenes y compras guardan su propia copia de la clave: lo ya emitido no cambia."""
    from almacen.servicios import LLAVE_MINIMO, fijar_minimo
    from nucleo.roles import bandera

    datos = dict(datos)
    if "codigo" in datos:
        codigo = (datos.pop("codigo") or "").strip().upper()
        if codigo != producto.codigo:
            if not bandera(usuario, "clave_producto"):
                raise PermissionDenied("Solo Dirección y Almacén cambian la clave de un producto.")
            if not codigo:
                raise ValidationError({"codigo": "Escribe la clave del producto."})
            if Producto.objects.filter(codigo__iexact=codigo).exclude(pk=producto.pk).exists():
                raise ValidationError({"codigo": "Ya existe un producto con esa clave."})
            datos["codigo"] = codigo
    with transaction.atomic():
        producto = catalogo.actualizar_producto(producto, datos, usuario)
        actual = FichaProducto.objects.filter(producto=producto).first()
        if actual and "costo_ultimo" in ficha and ficha["costo_ultimo"] != actual.costo_ultimo:
            from django.utils import timezone

            ficha.setdefault("costo_ultimo_fecha", timezone.localdate())
        guardar_ficha_producto(producto, usuario, ficha)
        if minimo is not None and Decimal(minimo or 0) != Decimal(producto.extra.get(LLAVE_MINIMO) or 0):
            producto = fijar_minimo(producto, minimo, usuario)
    return producto


def agregar_equivalencia(producto: Producto, usuario, clave_alterna: str, fuente: str = "", notas: str = ""):
    clave_alterna = " ".join((clave_alterna or "").split())
    if not clave_alterna:
        raise ValidationError({"clave_alterna": "Escribe la clave alterna."})
    with transaction.atomic():
        if Equivalencia.objects.filter(producto=producto, clave_alterna__iexact=clave_alterna).exists():
            raise ValidationError({"clave_alterna": "Este producto ya tiene esa clave alterna."})
        equivalencia = Equivalencia(producto=producto, clave_alterna=clave_alterna, fuente=fuente, notas=notas)
        equivalencia.full_clean()
        equivalencia.save()
        registrar(producto, usuario, Evento.CAMPO, {"Equivalencia": [None, clave_alterna]})
    return equivalencia


def quitar_equivalencia(equivalencia: Equivalencia, usuario) -> None:
    with transaction.atomic():
        producto, clave = equivalencia.producto, equivalencia.clave_alterna
        equivalencia.delete()
        registrar(producto, usuario, Evento.CAMPO, {"Equivalencia": [clave, None]})


# Solicitudes de producto (cambios del 30 de noviembre, tarea 18)

SERIE_SOLICITUD = "coebsa-producto-solicitado"


def clave_provisional() -> str:
    """La siguiente clave provisional de un producto solicitado (SOL-0001). Dentro de la transacción."""
    from .models import PREFIJO_SOLICITUD

    _serie(SERIE_SOLICITUD, PREFIJO_SOLICITUD,
           Producto.objects.filter(codigo__startswith=PREFIJO_SOLICITUD).values_list("codigo", flat=True))
    return siguiente(SERIE_SOLICITUD)


def solicitar_producto(usuario, *, nombre: str, descripcion: str = "", cotizacion=None):
    """Alta inmediata de un producto pedido desde una cotización: solo su nombre y su descripción. Queda como pieza
    especial (sin inventario) con clave provisional SOL-NNNN, listo para usarse en la partida, y en la cola de Dirección.
    Devuelve la solicitud (`.producto` es el producto)."""
    from .models import SolicitudProducto

    nombre = " ".join((nombre or "").split())
    descripcion = (descripcion or "").strip()
    if not nombre:
        raise ValidationError({"nombre": "Escribe cómo se llama el producto."})
    if len(nombre) > 200:
        raise ValidationError({"nombre": "El nombre admite hasta 200 letras."})
    with transaction.atomic():
        producto = crear_producto(usuario, {"codigo": clave_provisional(), "nombre": nombre, "descripcion": descripcion,
                                            "unidad_texto": "PZA", "precio": 0, "moneda": "MXN", "activo": True},
                                  especial=True)  # fmt: skip
        solicitud = SolicitudProducto.objects.create(
            producto=producto, codigo=producto.codigo, nombre=producto.nombre, descripcion=descripcion,
            solicitado_por=usuario, cotizacion_folio=getattr(cotizacion, "folio", "") or "")  # fmt: skip
        registrar(producto, usuario, Evento.CREADO, nota="Solicitado desde una cotización: espera aprobación de Dirección.")
    return solicitud


def aprobar_solicitud(solicitud, usuario):
    """Dirección aprueba: el producto queda como válido y Almacén recibe el aviso de completar clave, precio y datos."""
    from django.utils import timezone

    from .models import EstadoSolicitudProducto as Estado

    with transaction.atomic():
        solicitud = type(solicitud).objects.select_for_update().get(pk=solicitud.pk)
        if solicitud.estado != Estado.PENDIENTE:
            raise ValidationError(f"Esta solicitud ya está {solicitud.get_estado_display().lower()}.")
        solicitud.estado, solicitud.resuelta_por, solicitud.resuelta = Estado.APROBADA, usuario, timezone.now()
        solicitud.save(update_fields=["estado", "resuelta_por", "resuelta"])
        if solicitud.producto_id:
            registrar(solicitud.producto, usuario, Evento.CAMPO,
                      nota="Solicitud aprobada: Almacén completa clave, precio y demás datos.")
    return solicitud


def eliminar_solicitud(solicitud, usuario, motivo: str = ""):
    """Dirección elimina la solicitud: el producto se borra si nadie lo usó; si ya está en una cotización u otro
    documento, se desactiva (lo emitido conserva su clave)."""
    from django.db.models import ProtectedError
    from django.utils import timezone

    from .models import EstadoSolicitudProducto as Estado

    with transaction.atomic():
        solicitud = type(solicitud).objects.select_for_update().get(pk=solicitud.pk)
        if solicitud.estado == Estado.ELIMINADA:
            raise ValidationError("Esta solicitud ya está eliminada.")
        producto = solicitud.producto
        if producto is not None:
            try:
                with transaction.atomic():
                    producto.delete()
                solicitud.producto = None
            except ProtectedError:
                catalogo.actualizar_producto(producto, {"activo": False}, usuario, nota="Solicitud eliminada.")
        solicitud.estado, solicitud.resuelta_por, solicitud.resuelta = Estado.ELIMINADA, usuario, timezone.now()
        solicitud.motivo = (motivo or "").strip()[:200]
        solicitud.save(update_fields=["estado", "resuelta_por", "resuelta", "motivo"])
    return solicitud
