"""Bloque 1: empresas, marcas, familias, productos y su existencia inicial por empresa.

- Razón social: se empareja por el prefijo de folios (COE, CDM, IFB); si ya existe solo se le llenan los vacíos.
- Cada producto va al almacén de la empresa a la que pertenecía (`productos.razon_social_id`): el inventario de una
  empresa no se mezcla con el de otra. Su existencia llega como un «saldo inicial» en el libro de movimientos.
- Los movimientos viejos (`movimientos_inventario`) no se reconstruyen: quedan en el respaldo para consulta.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from djangom.catalogo.models import Producto
from djangom.inventario import servicios as inventario
from djangom.sat import validar_cp, validar_rfc

from almacen import servicios as almacen
from almacen.models import Marca
from catalogos import servicios as catalogos
from nucleo.models import Familia, RazonSocial

from .base import Contexto, decimal, fecha, texto

MOTIVO_SALDO = "Saldo inicial importado de Supabase"
UNIDADES = {"PZA": ("H87", "pieza"), "PZ": ("H87", "pieza"), "SERV": ("E48", "servicio")}


def importar(ctx: Contexto) -> None:
    empresas(ctx)
    marcas(ctx)
    familias(ctx)
    productos(ctx)


def _valido(validador, valor: str, que: str, empresa: str, ctx: Contexto) -> str:
    if not valor:
        return ""
    try:
        validador(valor)
    except ValidationError:
        ctx.informe.aviso(f"{que} inválido de {empresa} ({valor}): se deja vacío.")
        return ""
    return valor


def empresas(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("razones_sociales"):
        if ctx.objeto_id("razones_sociales", fila["id"]):
            ctx.informe.existentes["razones_sociales"] += 1
            continue
        prefijo = (fila.get("prefijo_folio") or "").strip().upper()
        razon = RazonSocial.objects.filter(prefijo_folios=prefijo).first()
        corto = texto(fila["nombre_corto"], 40)
        partes = (texto(fila.get("direccion")), texto(fila.get("colonia")), texto(fila.get("ciudad")),
                  texto(fila.get("estado")))  # fmt: skip
        datos = {
            "rfc": _valido(validar_rfc, (fila.get("rfc") or "").strip().upper(), "RFC", corto, ctx),
            "direccion": ", ".join(p for p in partes if p),
            "codigo_postal": _valido(validar_cp, texto(fila.get("cp")), "Código postal", corto, ctx),
            "telefono": texto(fila.get("telefonos"), 40), "correo": texto(fila.get("email")),
        }  # fmt: skip
        if razon is None:
            razon = RazonSocial.objects.create(
                nombre=texto(fila["nombre"], 200), nombre_corto=corto, prefijo_folios=prefijo,
                activo=bool(fila.get("activo", True)), **datos,
            )  # fmt: skip
            ctx.informe.creados["razones_sociales"] += 1
        else:
            for campo, valor in datos.items():
                if valor and not getattr(razon, campo):
                    setattr(razon, campo, valor)
            razon.save()
            ctx.informe.existentes["razones_sociales"] += 1
        almacen.almacen_de(razon)  # cada empresa lleva su almacén propio
        ctx.ligar("razones_sociales", fila["id"], razon)


def marcas(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("marcas"):
        if ctx.objeto_id("marcas", fila["id"]):
            ctx.informe.existentes["marcas"] += 1
            continue
        nombre = texto(fila["nombre"], 80)
        marca = Marca.objects.filter(nombre__iexact=nombre).first()
        if marca is None:
            marca = Marca.objects.create(nombre=nombre, activa=bool(fila.get("activa", True)))
            ctx.informe.creados["marcas"] += 1
        else:
            ctx.informe.existentes["marcas"] += 1
        ctx.ligar("marcas", fila["id"], marca)


def familias(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("familias_productos"):
        if ctx.objeto_id("familias_productos", fila["id"]):
            ctx.informe.existentes["familias_productos"] += 1
            continue
        nombre = texto(fila["nombre"], 80)
        familia = Familia.objects.filter(nombre__iexact=nombre).first()
        if familia is None:
            familia = Familia.objects.create(nombre=nombre, activa=bool(fila.get("activo", True)))
            ctx.informe.creados["familias_productos"] += 1
        else:
            ctx.informe.existentes["familias_productos"] += 1
        ctx.ligar("familias_productos", fila["id"], familia)


def _familia_clave(ctx: Contexto, fila: dict) -> str:
    familia = ctx.objeto("familias_productos", fila.get("familia_catalogo_id"), Familia)
    if familia is not None:
        return familia.clave
    viejo = texto(fila.get("familia"))
    if viejo:
        familia = Familia.objects.filter(clave=viejo).first() or Familia.objects.filter(nombre__iexact=viejo).first()
        if familia is not None:
            return familia.clave
    return ""


def _marca(ctx: Contexto, fila: dict) -> Marca | None:
    nombre = texto(fila.get("marca"), 80)
    if not nombre:
        return None
    marca = Marca.objects.filter(nombre__iexact=nombre).first()
    if marca is None:
        marca = Marca.objects.create(nombre=nombre)
        ctx.informe.aviso(f"Marca «{nombre}» de un producto no estaba en el catálogo de marcas: se creó.")
    return marca


def _datos_producto(fila: dict) -> tuple[dict, dict]:
    clave = texto(fila["clave"], 40).upper()
    descripcion = texto(fila.get("descripcion"))
    nota = texto(fila.get("notas"))
    original = texto(fila.get("descripcion_original"))
    unidad, unidad_texto = UNIDADES.get((fila.get("unidad") or "").upper(),
                                        ("H87", texto(fila.get("unidad"), 30).lower()))  # fmt: skip
    es_servicio = bool(fila.get("es_servicio"))
    nombre = descripcion or original or clave
    largo = [p for p in (descripcion if len(descripcion) > 200 else "", nota) if p]
    moneda_costo = fila.get("moneda_costo") or "MXN"
    costo_ultimo = decimal(fila.get("costo_ultimo"), None, 4)
    if costo_ultimo is not None and costo_ultimo <= 0:
        costo_ultimo = None
    datos = {
        "tipo": "servicio" if es_servicio else "producto", "codigo": clave, "nombre": nombre[:200],
        "descripcion": "\n".join(largo), "unidad": unidad, "unidad_texto": unidad_texto,
        "precio": max(decimal(fila.get("precio_lista"), Decimal("0")), Decimal("0")),
        "moneda": fila.get("moneda_precio") or "MXN",
        # Producto.costo es el de referencia en pesos: solo si el último costo ya estaba en pesos.
        "costo": costo_ultimo if moneda_costo == "MXN" else None,
        "inventariable": bool(fila.get("inventariable", True)) and not es_servicio,
        "activo": bool(fila.get("activo", True)),
    }  # fmt: skip
    margen = decimal(fila.get("margen_sugerido"), None, 2)
    ficha = {
        "linea": texto(fila.get("linea"), 80), "descripcion_corta": texto(fila.get("descripcion_corta"), 120),
        "es_equipo": bool(fila.get("es_equipo")), "margen_sugerido": margen if margen else None,
        "costo_ultimo": costo_ultimo, "moneda_costo": moneda_costo,
        "costo_ultimo_fecha": fecha(fila.get("costo_ultimo_fecha")),
        "nota_ubicacion": texto(fila.get("ubicacion"), 200),
    }  # fmt: skip
    return datos, ficha


def productos(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("productos"):
        if ctx.objeto_id("productos", fila["id"]):
            ctx.informe.existentes["productos"] += 1
            continue
        try:
            with transaction.atomic():
                datos, ficha = _datos_producto(fila)
                ficha["marca"] = _marca(ctx, fila)
                ficha["familia"] = _familia_clave(ctx, fila)
                if ficha["costo_ultimo"] is not None and not ficha["costo_ultimo_fecha"]:
                    ficha["costo_ultimo_fecha"] = fecha(fila.get("created_at"))
                minimo = decimal(fila.get("existencia_minima"))
                producto = catalogos.crear_producto(ctx.usuario, datos, ficha, minimo=minimo)
                ctx.ligar("productos", fila["id"], producto)
                _existencia(ctx, fila, producto, datos["inventariable"], ficha["costo_ultimo"])
        except ValidationError as e:
            ctx.informe.error(f"Producto {fila['clave']}: {'; '.join(e.messages)}")
            continue
        ctx.informe.creados["productos"] += 1


def _existencia(ctx: Contexto, fila: dict, producto: Producto, inventariable: bool, costo) -> None:
    cantidad = decimal(fila.get("existencia"), Decimal("0"), 4)
    if cantidad < 0:
        ctx.informe.aviso(f"Producto {fila['clave']}: existencia negativa ({cantidad}) en el origen, entra en 0; "
                          "revisar contra el conteo físico.")  # fmt: skip
    if cantidad <= 0 or not inventariable:
        return
    razon = ctx.objeto("razones_sociales", fila.get("razon_social_id"), RazonSocial)
    if razon is None:
        raise ValidationError("tiene existencia pero su empresa no se importó.")
    if costo is None:
        ctx.informe.aviso(f"Producto {fila['clave']}: existencia {cantidad} sin costo conocido, entra a costo 0.")
    inventario.entrada(producto, almacen.almacen_de(razon), cantidad, costo or Decimal("0"), usuario=ctx.usuario,
                       motivo=MOTIVO_SALDO)  # fmt: skip
    ctx.informe.creados["existencias"] += 1
