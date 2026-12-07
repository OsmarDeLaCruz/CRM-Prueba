"""Bloque 2: clientes y proveedores (contactos de djangoM con su ficha de COEBSA), personas de contacto y piezas del
portal.

- Cliente o proveedor = `djangom_contactos.Contacto` + `FichaCliente`/`FichaProveedor`. El vendedor del cliente es el
  `responsable`: se busca la cuenta de ahora por el correo del perfil de entonces (las cuentas son las del VPS). Si no
  hay, el contacto queda sin responsable y el nombre del vendedor se guarda en `extra["vendedor_anterior"]`; el paso
  `responsables` se puede repetir cuando ya estén las cuentas y lo liga.
- La dirección única de la base anterior pasa a una `Direccion` principal si trae calle y código postal válido; si no,
  va completa a las notas, para no perderla.
- Los documentos de clientes y proveedores (archivos) llegan con el bloque de archivos.
"""

import re
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from djangom.catalogo.models import Producto
from djangom.contactos import servicios as contactos
from djangom.contactos.models import Contacto, Estado
from djangom.sat import validar_cp, validar_rfc

from catalogos import servicios as catalogos
from comercial.models import PiezaPortal

from .base import Contexto, decimal, texto

ESTADOS = {nombre.casefold(): clave for clave, nombre in Estado.choices} | {"estado de mexico": "MEX", "edomex": "MEX",
                                                                           "cdmx": "CMX", "df": "CMX",
                                                                           "distrito federal": "CMX", "nl": "NLE",
                                                                           "queretaro": "QUE", "yucatan": "YUC",
                                                                           "michoacan": "MIC", "san luis potosi": "SLP",
                                                                           "mexico": "MEX"}  # fmt: skip


def importar(ctx: Contexto) -> None:
    clientes(ctx)
    contactos_de_clientes(ctx)
    piezas_portal(ctx)
    proveedores(ctx)
    responsables(ctx)


def _sin_acentos(valor: str) -> str:
    return valor.translate(str.maketrans("áéíóúüñ", "aeiouun")).casefold()


def _estado(valor: str) -> str:
    return ESTADOS.get(_sin_acentos(texto(valor)), "")


def _fiscal(fila: dict, ctx: Contexto, que: str) -> tuple[str, dict]:
    """RFC válido o vacío; lo que no se pudo guardar como campo queda en `extra` (no se pierde)."""
    extra = {}
    rfc = (fila.get("rfc") or "").strip().upper()
    if rfc:
        try:
            validar_rfc(rfc)
        except ValidationError:
            ctx.informe.aviso(f"{que} {fila['razon_social']}: RFC «{rfc}» inválido, queda en extra.rfc_anterior.")
            extra["rfc_anterior"] = rfc
            rfc = ""
    return rfc, extra


def _telefono(fila: dict, extra: dict) -> str:
    completo = texto(fila.get("telefonos"))
    if len(completo) > 20:
        extra["telefonos_anteriores"] = completo
        return re.split(r"[,;/]", completo)[0].strip()[:20]
    return completo


def _direccion(fila: dict) -> tuple[dict | None, str]:
    """(datos de la Direccion principal, texto para las notas si no cupo)."""
    calle, cp = texto(fila.get("direccion"), 200), texto(fila.get("cp"), 10)
    partes = [p for p in (texto(fila.get("direccion")), texto(fila.get("colonia")), texto(fila.get("cp")),
                          texto(fila.get("ciudad")), texto(fila.get("estado"))) if p]  # fmt: skip
    if not partes:
        return None, ""
    if calle and cp:
        try:
            validar_cp(cp)
        except ValidationError:
            return None, "Dirección: " + ", ".join(partes)
        return {"tipo": "fiscal", "calle": calle, "colonia": texto(fila.get("colonia"), 120),
                "municipio": texto(fila.get("ciudad"), 120), "estado": _estado(fila.get("estado")), "cp": cp,
                "principal": True}, ""  # fmt: skip
    return None, "Dirección: " + ", ".join(partes)


def _datos_contacto(fila: dict, ctx: Contexto, que: str, **tipo) -> tuple[dict, str]:
    rfc, extra = _fiscal(fila, ctx, que)
    telefono = _telefono(fila, extra)
    direccion, en_notas = _direccion(fila)
    notas = "\n".join(p for p in (texto(fila.get("notas")), en_notas) if p)
    vendedor = ctx.perfil(fila.get("vendedor_id"))
    if vendedor and not ctx.usuario_de(fila.get("vendedor_id")):
        extra["vendedor_anterior"] = vendedor.get("nombre_completo") or vendedor.get("email") or ""
    nombre = texto(fila["razon_social"], 200)
    # Empresa lleva RFC de 12 y persona de 13 (la validación de djangoM): el tipo sale del RFC que trae.
    datos = {"tipo": "persona" if len(rfc) == 13 else "empresa", "nombre": nombre, "nombre_comercial": texto(fila.get("nombre_comercial"), 200),
             "rfc": rfc, "razon_social": nombre, "correo": texto(fila.get("email")), "telefono": telefono,
             "sitio": texto(fila.get("sitio_web"), 200), "notas": notas, "extra": extra, **tipo}  # fmt: skip
    return datos, direccion


def _tolerante(ctx: Contexto, quien: str, datos: dict, crear, guardar_anterior):
    """Crea con `datos`; si la validación de ahora rechaza un dato que la base anterior sí admitía (teléfono mal
    escrito, RFC sin régimen ni CP fiscal que la factura exige…), ese dato no se pierde ni frena el alta: pasa a
    `guardar_anterior(campo, valor)` y se reintenta sin él."""
    for _ in range(5):
        try:
            return crear(datos)
        except ValidationError as e:
            claves, texto_e = set(getattr(e, "message_dict", {})), " ".join(e.messages).lower()
            mover = []
            if claves & {"rfc", "regimen_fiscal", "cp_fiscal", "uso_cfdi"} or "cfdi" in texto_e or "rfc" in texto_e:
                mover.append("rfc")
            if "telefono" in claves or "teléfono" in texto_e:
                mover.append("telefono")
            if "correo" in claves or "correo" in texto_e:
                mover.append("correo")
            if "sitio" in claves:
                mover.append("sitio")
            mover = [c for c in mover if datos.get(c)]
            if not mover:
                raise
            for campo in mover:
                ctx.informe.aviso(f"{quien}: {campo} «{datos[campo]}» no pasa la validación de ahora; se conserva aparte.")
                guardar_anterior(campo, datos[campo])
                datos[campo] = ""
    return crear(datos)


def _crear(ctx: Contexto, tabla: str, fila: dict, que: str, **tipo) -> Contacto | None:
    datos, direccion = _datos_contacto(fila, ctx, que, **tipo)
    datos["responsable"] = ctx.usuario_de(fila.get("vendedor_id"))
    etiquetas = [e for e in (fila.get("etiquetas") or []) if e]
    def aparte(campo, valor):
        datos["extra"] = {**datos["extra"], f"{campo}_anterior": valor}

    contacto = _tolerante(ctx, f"{que} {fila['razon_social']}", datos,
                          lambda d: contactos.crear(ctx.usuario, d, etiquetas or None), aparte)
    if not fila.get("activo", True):
        contacto.activo = False
        contacto.save(update_fields=["activo"])
    if direccion:
        contactos.agregar_direccion(contacto, ctx.usuario, direccion)
    return contacto


def clientes(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("clientes"):
        if ctx.objeto_id("clientes", fila["id"]):
            ctx.informe.existentes["clientes"] += 1
            continue
        try:
            with transaction.atomic():
                contacto = _crear(ctx, "clientes", fila, "Cliente", es_cliente=True, es_proveedor=False)
                limite = decimal(fila.get("limite_credito"), None, 2)
                ficha = {
                    "codigo": f"C{int(fila['codigo']):04d}" if str(fila.get("codigo") or "").isdigit() else "",
                    "condiciones_pago": texto(fila.get("condiciones_pago"), 200),
                    "dias_credito": int(fila.get("dias_credito") or 0),
                    "limite_credito": limite if limite else None, "moneda": fila.get("moneda_default") or "MXN",
                    "es_cuenta_clave": bool(fila.get("es_cuenta_clave")),
                    "portal_activo": bool(fila.get("portal_activo")),
                    "portal_mostrar_cantidad": bool(fila.get("portal_mostrar_cantidad")),
                }  # fmt: skip
                catalogos.guardar_ficha_cliente(contacto, ctx.usuario, ficha)
                ctx.ligar("clientes", fila["id"], contacto)
        except ValidationError as e:
            ctx.informe.error(f"Cliente {fila['razon_social']}: {'; '.join(e.messages)}")
            continue
        ctx.informe.creados["clientes"] += 1


def _persona(ctx: Contexto, fila: dict, contacto: Contacto):
    """La persona de contacto del cliente. Lo que no cabe en sus campos va a las notas del cliente; a un cliente que es
    persona física (RFC de 13) djangoM no le admite personas de contacto: sus datos van todos a las notas."""
    puesto = texto(fila.get("puesto"), 120)
    if fila.get("es_contacto_tecnico") and "técnico" not in puesto.lower():
        puesto = texto(f"{puesto} (contacto técnico)".strip(), 120)
    datos = {"nombre": texto(fila["nombre"], 160), "puesto": puesto, "correo": texto(fila.get("email")),
             "telefono": texto(fila.get("telefono") or fila.get("celular"), 20),
             "principal": bool(fila.get("es_principal"))}  # fmt: skip
    notas = [texto(fila.get("notas"))]
    try:
        persona = _tolerante(ctx, f"Contacto {datos['nombre']}", datos,
                             lambda d: contactos.agregar_persona(contacto, ctx.usuario, d),
                             lambda campo, valor: notas.append(f"{campo} anterior: {valor}"))
    except ValidationError as e:
        if not any("son de una empresa" in m for m in e.messages):
            raise
        detalle = ", ".join(f"{k}: {v}" for k, v in datos.items() if v and k != "principal")
        notas = [f"Contacto ({detalle})", *[n for n in notas if n]]
        persona = None
        nombre = datos["nombre"]
    else:
        notas, nombre = [n for n in notas if n], persona.nombre
    if notas:
        linea = f"{nombre}: {'; '.join(notas)}" if persona else "; ".join(notas)
        contacto.notas = "\n".join(p for p in (contacto.notas, linea) if p)
        contacto.save(update_fields=["notas"])
    return persona or contacto


def contactos_de_clientes(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("cliente_contactos"):
        if ctx.objeto_id("cliente_contactos", fila["id"]):
            ctx.informe.existentes["cliente_contactos"] += 1
            continue
        contacto = ctx.objeto("clientes", fila["cliente_id"], Contacto)
        if contacto is None:
            ctx.informe.error(f"Contacto {fila.get('nombre')}: su cliente no se importó.")
            continue
        try:
            with transaction.atomic():
                ctx.ligar("cliente_contactos", fila["id"], _persona(ctx, fila, contacto))
        except ValidationError as e:
            ctx.informe.error(f"Contacto {fila.get('nombre')}: {'; '.join(e.messages)}")
            continue
        ctx.informe.creados["cliente_contactos"] += 1


def piezas_portal(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("cliente_productos_portal"):
        if ctx.objeto_id("cliente_productos_portal", fila["id"]):
            ctx.informe.existentes["cliente_productos_portal"] += 1
            continue
        cliente = ctx.objeto("clientes", fila["cliente_id"], Contacto)
        producto = ctx.objeto("productos", fila["producto_id"], Producto)
        if cliente is None or producto is None:
            ctx.informe.error(f"Pieza del portal {fila['id']}: falta su cliente o su producto.")
            continue
        pieza = PiezaPortal.objects.create(
            cliente=cliente, producto=producto, alias_cliente=texto(fila.get("alias_cliente"), 160),
            equipo_relacionado=texto(fila.get("equipo_relacionado"), 160),
            consumo_estimado_mensual=decimal(fila.get("consumo_estimado_mensual"), None, 4),
            notas=texto(fila.get("notas")), activo=bool(fila.get("activo", True)),
        )  # fmt: skip
        ctx.ligar("cliente_productos_portal", fila["id"], pieza)
        ctx.informe.creados["cliente_productos_portal"] += 1


def proveedores(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("proveedores"):
        if ctx.objeto_id("proveedores", fila["id"]):
            ctx.informe.existentes["proveedores"] += 1
            continue
        try:
            with transaction.atomic():
                fila = {**fila, "notas": "\n".join(p for p in (texto(fila.get("notas")), (
                    f"Contacto: {texto(fila['contacto'])}" if texto(fila.get("contacto")) else "")) if p)}  # fmt: skip
                contacto = _crear(ctx, "proveedores", fila, "Proveedor", es_cliente=False, es_proveedor=True)
                marcas = [catalogos.marca_por_nombre(m) for m in (fila.get("marcas") or [])]
                catalogos.guardar_ficha_proveedor(contacto, ctx.usuario, {
                    "moneda": fila.get("moneda_default") or "MXN", "dias_credito": int(fila.get("dias_credito") or 0),
                    "tiempo_entrega_dias": int(fila["tiempo_entrega_dias_default"] or 0) or None
                    if fila.get("tiempo_entrega_dias_default") is not None else None,
                    "descuento_fijo": decimal(fila.get("descuento_fijo_pct"), Decimal("0"), 2),
                }, marcas=[m for m in marcas if m])  # fmt: skip
                ctx.ligar("proveedores", fila["id"], contacto)
        except ValidationError as e:
            ctx.informe.error(f"Proveedor {fila['razon_social']}: {'; '.join(e.messages)}")
            continue
        ctx.informe.creados["proveedores"] += 1


def responsables(ctx: Contexto) -> None:
    """Liga el vendedor de cada cliente con su cuenta de ahora cuando por fin existe (repetible)."""
    for fila in ctx.origen.filas("clientes"):
        contacto = ctx.objeto("clientes", fila["id"], Contacto)
        usuario = ctx.usuario_de(fila.get("vendedor_id"))
        if contacto is not None and usuario is not None and contacto.responsable_id is None:
            contacto.responsable = usuario
            contacto.extra.pop("vendedor_anterior", None)
            contacto.save(update_fields=["responsable", "extra"])
            ctx.informe.creados["responsables ligados"] += 1
