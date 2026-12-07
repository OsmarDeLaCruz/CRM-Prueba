"""Datos mínimos para las pruebas de servicios: razones, clientes, proveedores, productos con existencia, etapas."""

from decimal import Decimal

from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto
from djangom.embudo.models import Etapa, TipoEtapa
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Almacen

from nucleo.models import RazonSocial


def razon(prefijo: str = "COE") -> RazonSocial:
    """COE es dueña del almacén central (`almacen()`), como en producción tras la migración; las demás reciben el
    suyo, vacío, al primer uso (almacen.servicios.almacen_de)."""
    r = RazonSocial.objects.get_or_create(
        prefijo_folios=prefijo, defaults={"nombre_corto": prefijo, "nombre": f"{prefijo} S.A. de C.V."}
    )[0]
    if prefijo == "COE" and r.almacen_id is None and not RazonSocial.objects.filter(almacen=almacen()).exists():
        r.almacen = almacen()
        r.save(update_fields=["almacen"])
    return r


def existencia(producto: Producto, razon_social: RazonSocial, cantidad, costo="60") -> None:
    """Existencia en el almacén de esa empresa (cada razón social tiene el suyo)."""
    from almacen.servicios import almacen_de

    inventario.entrada(producto, almacen_de(razon_social), Decimal(cantidad), Decimal(costo), motivo="Inventario inicial")


def cliente(nombre: str = "Lácteos del Bajío") -> Contacto:
    return Contacto.objects.create(nombre=nombre, es_cliente=True)


def proveedor(nombre: str = "Distribuidora Hidráulica") -> Contacto:
    return Contacto.objects.create(nombre=nombre, es_cliente=False, es_proveedor=True)


def almacen() -> Almacen:
    return Almacen.objects.get_or_create(clave="CEN", defaults={"nombre": "Central", "por_defecto": True})[0]


def producto(codigo: str, *, precio="100", costo="60", existencia=0, inventariable=True) -> Producto:
    p = Producto.objects.create(
        codigo=codigo, nombre=f"Pieza {codigo}", precio=Decimal(precio), costo=Decimal(costo),
        inventariable=inventariable,
    )  # fmt: skip
    if existencia:
        inventario.entrada(p, almacen(), Decimal(existencia), Decimal(costo), motivo="Inventario inicial")
    return p


def etapas() -> dict[str, Etapa]:
    datos = [("Primera llamada", 1, 10, TipoEtapa.ABIERTA), ("Cotización enviada", 2, 50, TipoEtapa.ABIERTA),
             ("Ganada", 3, 100, TipoEtapa.GANADA), ("Perdida", 4, 0, TipoEtapa.PERDIDA)]  # fmt: skip
    return {
        nombre: Etapa.objects.get_or_create(nombre=nombre, defaults={"orden": o, "probabilidad": p, "tipo": t})[0]
        for nombre, o, p, t in datos
    }


def heic(nombre: str = "IMG_0001.HEIC", tamano=(20, 10), orientacion: int = 6):
    """Una foto HEIC como las del iPhone, con orientación EXIF (6: girada 90°). None si este pillow-heif no trae
    codificador HEVC para escribirla (la prueba se salta con esa razón)."""
    import io

    from django.core.files.uploadedfile import SimpleUploadedFile
    from PIL import Image

    imagen = Image.new("RGB", tamano, "#336699")
    exif = Image.Exif()
    exif[0x0112] = orientacion
    salida = io.BytesIO()
    try:
        imagen.save(salida, format="HEIF", quality=80, exif=exif.tobytes())
    except (KeyError, OSError, ValueError):
        return None
    return SimpleUploadedFile(nombre, salida.getvalue(), content_type="image/heic")
