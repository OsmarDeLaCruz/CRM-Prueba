"""Cabecera y relacionados de las fichas de cliente, proveedor y producto (djangom.ui.registro).

Solo cifras que ya existían en la ficha o que salen de una consulta agregada; cada lista respeta el mismo filtro de
empresa y de «solo lo propio» que su pestaña, y su «Ver todas» lleva a esa pestaña.
"""


from django.db.models import Count, Max, Q
from djangom import formato
from djangom.ui.registro import Cabecera, Clave, Relacionado
from djangom.ui.templatetags.djangom_formato import hace

FILAS_RELACIONADAS = 5

# Los tonos de estado de coebsa usan «activo» (en curso); la cabecera de djangoM lo llama «info».
_TONOS_REGISTRO = {"bien", "aviso", "error", "info", "neutro"}

TONOS_OT = {"abierta": "info", "en_proceso": "info", "esperando_material": "aviso", "terminada": "bien",
            "entregada": "bien", "cerrada": "neutro", "cancelada": "error"}  # fmt: skip
TONOS_ACTA = {"borrador": "neutro", "validado": "info", "entregado": "bien"}


def tono_registro(tono: str | None) -> str:
    if tono == "activo":
        return "info"
    return tono if tono in _TONOS_REGISTRO else "neutro"


def url_pestana(pestanas, clave: str) -> str | None:
    return next((p.url for p in pestanas if p.clave == clave), None)


def _estado(contacto_o_producto) -> tuple[str, str]:
    return ("Activo", "bien") if contacto_o_producto.activo else ("Inactivo", "neutro")


def _dias(n) -> str:
    return f"{n} día{'s' if n != 1 else ''}"


def _rfc(contacto, *, exigir_cfdi: bool) -> Clave:
    if not contacto.rfc:
        return Clave("RFC", "—", nota="Sin datos fiscales", tono="aviso" if exigir_cfdi else None)
    falta = exigir_cfdi and not contacto.datos_fiscales_completos and not contacto.rfc_generico
    nota = "Faltan datos para facturar" if falta else None
    return Clave("RFC", contacto.rfc, nota=nota, tono="aviso" if falta else None)


def _ultima(fecha, vacio: str):
    """Fecha pasada con `|hace` («Hace 3 días», tinta tenue): lo último que pasó no vence, `|cuando` la pintaría roja."""
    return hace(fecha) if fecha else vacio


def cabecera_cliente(cliente, ficha, cotizaciones) -> Cabecera:
    """`cotizaciones`: las que el usuario ve (empresa y lo propio), o None si su rol no ve cotizaciones."""
    estado, tono = _estado(cliente)
    vendedor = cliente.responsable
    limite = ficha.limite_credito if ficha else None
    claves = [
        Clave("Vendedor", (vendedor.get_full_name() or vendedor.get_username()) if vendedor else "Sin asignar"),
        _rfc(cliente, exigir_cfdi=True),
        Clave("Crédito", _dias(ficha.dias_credito) if ficha and ficha.dias_credito else "Contado",
              nota=f"Límite {formato.dinero(limite, ficha.moneda or 'MXN')}" if limite else None),
    ]  # fmt: skip
    if cotizaciones is not None:
        from comercial.vistas_cotizaciones import ABIERTAS

        cifras = cotizaciones.aggregate(abiertas=Count("pk", filter=Q(estado__in=ABIERTAS)), ultima=Max("venta__fecha"))
        claves += [Clave("Cotizaciones abiertas", cifras["abiertas"]),
                   Clave("Última cotización", _ultima(cifras["ultima"], "Sin cotizaciones"))]  # fmt: skip
    partes = [f"Cliente {ficha.codigo}" if ficha and ficha.codigo else "Cliente sin código"]
    if cliente.nombre_comercial:
        partes.append(cliente.nombre_comercial)
    if ficha and ficha.es_cuenta_clave:
        partes.append("Cuenta clave")
    return Cabecera(cliente.nombre, subtitulo=" · ".join(partes), estado=estado, estado_tono=tono, claves=claves)


def cabecera_proveedor(proveedor, ficha, ordenes) -> Cabecera:
    """`ordenes`: las OC que el usuario ve (empresa activa), o None si su rol no ve órdenes de compra."""
    from djangom.compras.models import Estado

    estado, tono = _estado(proveedor)
    claves = [
        _rfc(proveedor, exigir_cfdi=False),
        Clave("Crédito", _dias(ficha.dias_credito) if ficha and ficha.dias_credito else "Contado",
              nota=ficha.moneda if ficha and ficha.moneda else "MXN"),
        Clave("Tiempo de entrega", _dias(ficha.tiempo_entrega_dias) if ficha and ficha.tiempo_entrega_dias else "—"),
    ]  # fmt: skip
    if ordenes is not None:
        cifras = ordenes.aggregate(abiertas=Count("pk", filter=Q(estado__in=Estado.abiertas())), ultima=Max("fecha"))
        claves += [Clave("OC abiertas", cifras["abiertas"]),
                   Clave("Última OC", _ultima(cifras["ultima"], "Sin órdenes"))]  # fmt: skip
    partes = [proveedor.nombre_comercial] if proveedor.nombre_comercial else []
    marcas = [m.nombre for m in ficha.marcas.all()] if ficha else []
    if marcas:
        partes.append("Marcas: " + ", ".join(marcas))
    return Cabecera(proveedor.nombre, subtitulo=" · ".join(partes) or "Proveedor", estado=estado, estado_tono=tono,
                    claves=claves)  # fmt: skip


def cabecera_producto(producto, ficha, *, disponible, minimo, familia, ver_precios: bool = True) -> Cabecera:
    estado, tono = _estado(producto)
    if producto.inventariable:
        if disponible <= 0:
            nota, tono_nota = "Sin disponible", "error"
        elif minimo and disponible < minimo:
            nota, tono_nota = f"Bajo el mínimo ({formato.cantidad(minimo)})", "aviso"
        else:
            nota, tono_nota = (f"Mínimo {formato.cantidad(minimo)}" if minimo else None), None
        claves = [
            Clave("Existencia", formato.cantidad(producto.existencia),
                  nota=f"{formato.cantidad(producto.apartado)} apartadas" if producto.apartado else None),
            Clave("Disponible", formato.cantidad(disponible), nota=nota, tono=tono_nota),
        ]  # fmt: skip
    else:
        claves = [Clave("Tipo", "Pieza especial", nota="Se compra al aceptar la cotización")]
    if ver_precios:
        claves.append(Clave("Precio de lista", formato.precio(producto.precio, producto.moneda) if producto.precio else "Sin precio"))
    claves += [
        Clave("Familia", familia or "—"),
        Clave("Marca", ficha.marca.nombre if ficha and ficha.marca else "—"),
    ]
    return Cabecera(producto.codigo, subtitulo=ficha.descripcion_corta if ficha and ficha.descripcion_corta
                    else producto.nombre, estado=estado, estado_tono=tono, claves=claves)  # fmt: skip


def relacionado(titulo, qs, fila, *, ver_todas, vacio) -> Relacionado:
    """Tarjeta con el conteo real de `qs` y sus primeras filas; `fila(objeto)` da la tupla de djangom."""
    cuenta = qs.count()
    return Relacionado(titulo, filas=[fila(o) for o in qs[:FILAS_RELACIONADAS]] if cuenta else [], cuenta=cuenta,
                       ver_todas=ver_todas if cuenta else None, vacio=vacio, limite=FILAS_RELACIONADAS)  # fmt: skip
