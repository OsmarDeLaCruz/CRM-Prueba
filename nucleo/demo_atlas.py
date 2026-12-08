"""Datos de prueba con tema del Atlas FC (Guadalajara, Jalisco), encima de la demo base de nucleo/demo.py.

Es ficción de prueba: los correos, teléfonos, RFC y montos son inventados. De la realidad solo se usan datos públicos
del club (fundado en 1916, «Los Zorros» / rojinegros, Estadio Jalisco, bicampeón de Liga MX en el Apertura 2021 y el
Clausura 2022). Idempotente: cada bloque busca por llave natural antes de crear.
"""

import unicodedata
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from djangom import permisos
from djangom.catalogo import servicios as catalogo
from djangom.catalogo.models import Producto
from djangom.contactos import servicios as contactos
from djangom.contactos.models import Contacto
from djangom.embudo.models import Etapa

from almacen.models import FichaProducto, Marca
from comercial import servicios as comercial
from comercial.models import CategoriaForecast, Cotizacion, FichaCliente

from .models import RazonSocial

# (nombre, comercial, correo, teléfono, cuenta clave, días de crédito, ciudad/colonia, personas de contacto)
CLIENTES = [
    ("Club Atlas FC, S.A. de C.V. (demo)", "Atlas FC", "compras@atlasfc-demo.mx", "(33) 3600 1916", True, 30,
     ("Av. Siglo XXI (Estadio Jalisco)", "Guadalajara", "44790"),
     [("Diego Cocca", "Director técnico (campeón Apertura 2021 y Clausura 2022)"),
      ("Camilo Vargas", "Portero y capitán del primer equipo"),
      ("Aldo Rocha", "Mediocampista, mantenimiento de vestidores")]),
    ("Estadio Jalisco (administración, demo)", "Estadio Jalisco", "operacion@estadiojalisco-demo.mx", "(33) 3600 1960",
     True, 30, ("Calzada Independencia Norte 2200", "Guadalajara", "44340"),
     [("Julián Quiñones", "Coordinación de eventos"), ("Jonathan Herrera", "Jefe de campo y riego")]),
    ("Academia Atlas Colomos (demo)", "Academia Atlas", "fuerzasbasicas@atlasfc-demo.mx", "(33) 3600 2020", False, 15,
     ("Complejo deportivo Colomos", "Zapopan", "45110"), [("Matheus Doria", "Coordinador de instalaciones")]),
    ("Tienda Rojinegra Atlas (demo)", "Tienda Rojinegra", "tienda@atlasfc-demo.mx", "(33) 3600 1921", False, 0,
     ("Blvd. Puerta de Hierro 4965 (Andares)", "Zapopan", "45116"), [("Aníbal Chalá", "Gerente de tienda")]),
    ("Patrocinios Zorros del Bajío (demo)", "Zorros del Bajío", "patrocinio@zorros-demo.mx", "(33) 3600 1999", False, 30,
     ("Av. Vallarta 3000", "Guadalajara", "44100"), []),
]  # fmt: skip

# (código, nombre, precio de lista, marca)
PRODUCTOS = [
    ("ATL-1001", "Bomba de riego para cancha de pasto natural 5 HP", "36800", "Goulds"),
    ("ATL-1002", "Bomba de achique para fosa del Estadio Jalisco 3 HP", "21400", "QPumps"),
    ("ATL-1003", "Variador ACS355 para bombeo de cisterna del vestidor", "12900", "ABB"),
    ("ATL-1004", "Hidroneumático para regaderas de la Academia 120 L", "14800", "QPumps"),
    ("ATL-1005", "Kit de sello mecánico para bomba de riego rojinegra", "4200", "Goulds"),
]  # fmt: skip

OPORTUNIDADES = [
    ("Sistema de riego de la cancha del Estadio Jalisco", 0, "Cotización enviada", "480000"),
    ("Bombeo de cisterna para vestidores del primer equipo", 0, "Levantamiento", "95000"),
    ("Achique de fosa pluvial del Estadio Jalisco", 1, "Negociación", "130000"),
    ("Regaderas y agua caliente de la Academia Atlas", 2, "Primera llamada", "72000"),
    ("Cisterna de la Tienda Rojinegra", 3, "Levantamiento", "38000"),
]  # fmt: skip

CUENTAS = [  # (clave de rol, nombre, apellidos, correo)
    ("direccion", "Dirección", "Rojinegra", "direccion@atlas.demo.mx"),
    ("administracion", "Administración", "Zorros", "administracion@atlas.demo.mx"),
    ("ventas", "Ventas", "Estadio Jalisco", "ventas@atlas.demo.mx"),
    ("compras", "Compras", "Rojinegro", "compras@atlas.demo.mx"),
    ("almacen", "Almacén", "Colomos", "almacen@atlas.demo.mx"),
    ("taller", "Taller", "Zorros", "taller@atlas.demo.mx"),
]  # fmt: skip


def _ascii(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()


def _admin():
    return get_user_model().objects.get(username="direccion@demo.coebsa.mx")


def sembrar_clientes(usuario) -> list[Contacto]:
    """Club, estadio, academia, tienda y un patrocinador; con personas de contacto y ficha de cliente."""
    clientes = []
    for i, (nombre, comercial_, correo, telefono, clave, credito, direccion, personas) in enumerate(CLIENTES, start=1):
        cliente = Contacto.objects.filter(nombre=nombre).first()
        if cliente is None:
            cliente = contactos.crear(usuario, {"nombre": nombre, "nombre_comercial": comercial_, "es_cliente": True,
                                                "correo": correo, "telefono": telefono, "sitio": "atlasfc-demo.mx",
                                                "notas": "Dato de prueba con tema Atlas FC (Los Zorros, 1916)."})  # fmt: skip
            FichaCliente.objects.create(contacto=cliente, codigo=f"ATL{i:03d}", dias_credito=credito,
                                        es_cuenta_clave=clave)  # fmt: skip
            contactos.agregar_direccion(cliente, usuario, {"tipo": "entrega", "calle": direccion[0],
                                                           "municipio": direccion[1], "estado": "JAL",
                                                           "cp": direccion[2], "pais": "MEX", "principal": True})  # fmt: skip
            for k, (persona, puesto) in enumerate(personas):
                contactos.agregar_persona(cliente, usuario, {"nombre": persona, "puesto": puesto,
                                                             "correo": f"{_ascii(persona.split()[0])}@atlasfc-demo.mx",
                                                             "principal": k == 0})  # fmt: skip
        clientes.append(cliente)
    return clientes


def sembrar_productos(usuario) -> list[Producto]:
    productos = []
    for codigo, nombre, precio, marca_nombre in PRODUCTOS:
        producto = Producto.objects.filter(codigo=codigo).first()
        if producto is None:
            costo = (D(precio) * D("0.62")).quantize(D("0.01"))
            producto = catalogo.crear_producto({"codigo": codigo, "nombre": nombre, "precio": D(precio), "costo": costo},
                                               usuario, origen="demo")  # fmt: skip
            marca, _ = Marca.objects.get_or_create(nombre=marca_nombre)
            FichaProducto.objects.create(producto=producto, marca=marca, linea="Atlas FC", es_equipo=True,
                                         margen_sugerido=D("38"), costo_ultimo=costo, moneda_costo="MXN",
                                         costo_ultimo_fecha=timezone.localdate())  # fmt: skip
        productos.append(producto)
    return productos


def sembrar_ventas(clientes, productos) -> int:
    """Oportunidades y cotizaciones de los clientes Atlas; solo si aún no hay ninguna de ellos."""
    if Cotizacion.objects.filter(venta__cliente__in=clientes).exists():
        return 0
    Usuario = get_user_model()
    vendedores = list(Usuario.objects.filter(username__startswith="vendedor", username__endswith="@demo.coebsa.mx"))
    razon = RazonSocial.objects.activas().order_by("pk").first()
    etapas = {e.nombre: e for e in Etapa.objects.all()}
    hoy = timezone.localdate()
    for i, (titulo, idx, etapa, monto) in enumerate(OPORTUNIDADES):
        vendedor = vendedores[i % len(vendedores)]
        comercial.crear_oportunidad(
            vendedor, razon_social=razon,
            datos={"titulo": titulo, "contacto": clientes[idx], "etapa": etapas[etapa], "monto": D(monto),
                   "moneda": "MXN", "cierre_estimado": hoy + timedelta(days=30 + i * 10), "responsable": vendedor},
            ficha={"categoria_forecast": list(CategoriaForecast)[i % 4],
                   "proxima_accion": "Llamar al Atlas para seguimiento",
                   "fecha_proxima_accion": hoy + timedelta(days=i + 2)},
        )  # fmt: skip
    creadas = 0
    for i, producto in enumerate(productos[:4]):
        vendedor = vendedores[i % len(vendedores)]
        cot = comercial.guardar_cotizacion(
            None, vendedor, razon_social=razon, partidas=[{"producto": producto, "cantidad": 1 + i % 2}],
            datos={"cliente": clientes[i % 3], "vendedor": vendedor, "moneda": "MXN", "tipo_cambio": D("1"),
                   "fecha": hoy - timedelta(days=i * 3), "atencion_a": "Operaciones Atlas FC"},
        )  # fmt: skip
        if i % 2 == 0:
            comercial.cambiar_estado(cot, vendedor, "enviada")
        creadas += 1
    return creadas


def sembrar_cuentas(contrasena_de) -> list[tuple[str, str, str, str]]:
    """Un usuario Atlas por rol. `contrasena_de()` da la contraseña; solo se crean las que faltan."""
    Usuario = get_user_model()
    creadas = []
    for rol, nombre, apellidos, correo in CUENTAS:
        if Usuario.objects.filter(username=correo).exists():
            continue
        contrasena = contrasena_de()
        usuario = Usuario.objects.create_user(username=correo, email=correo, password=contrasena,
                                              first_name=nombre, last_name=apellidos)  # fmt: skip
        permisos.asignar_rol(usuario, rol)
        creadas.append((f"{nombre} {apellidos}", rol, correo, contrasena))
    return creadas


@transaction.atomic
def sembrar(stdout, contrasena_de):
    usuario = _admin()
    clientes = sembrar_clientes(usuario)
    productos = sembrar_productos(usuario)
    ventas = sembrar_ventas(clientes, productos)
    stdout.write(f"Atlas: {len(clientes)} clientes, {len(productos)} productos, {ventas} cotizaciones nuevas.")
    return sembrar_cuentas(contrasena_de)
