"""Demo de negocio de COEBSA: un distribuidor de bombas ficticio, repartido entre las tres razones sociales.

Todo pasa por los servicios de cada área (los mismos que usarán las pantallas), así la demo prueba los flujos:
cotización -> versión -> conversión -> remisión, OT, apartado, solicitud -> orden de compra -> recepción -> costo de
venta -> comisión. Idempotente: catálogos por llave natural; los documentos solo se siembran si aún no hay
cotizaciones. Los nombres de clientes y proveedores son inventados.
"""

import random
import secrets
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
from djangom.embudo.models import Etapa, MotivoPerdida, TipoEtapa
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Almacen

from abasto import servicios as abasto
from abasto.models import Autorizador, FichaProveedor
from almacen import servicios as almacen
from almacen.models import FichaProducto, Marca, UbicacionProducto
from comercial import servicios as comercial
from comercial.models import CategoriaForecast, Cotizacion, FichaCliente, ResultadoSeguimiento
from finanzas import servicios as finanzas
from finanzas.models import CostoVenta, EsquemaComision, TipoEsquema
from operacion import servicios as operacion

from .folios import continuar_cotizaciones
from .models import Parametros, RazonSocial, UmbralMarca

MARCAS = {
    "Goulds": [("Bomba centrífuga 3196 1x2-8", "48500"), ("Bomba centrífuga 3656 2x2.5-8", "36200"),
               ("Impulsor 3196 8 in inox 316", "9800"), ("Sello mecánico tipo 21 1-3/4", "4200"),
               ("Kit de empaques 3196 STX", "1350"), ("Rodamiento 3196 MTX lado acople", "2100"),
               ("Flecha 3196 STX inox", "11800")],
    "Wilden": [("Bomba de diafragma P2 aluminio", "28900"), ("Bomba de diafragma P4 polipropileno", "41200"),
               ("Kit de diafragmas P2 PTFE", "3900"), ("Kit de bolas y asientos P2", "2650"),
               ("Válvula de aire P4 pro-flo", "7400"), ("Múltiple de descarga P2", "5200"), ("Bomba de diafragma P8 metálica", "96500")],
    "APV": [("Bomba sanitaria W+ 22/20", "61500"), ("Sello sanitario W+ carburo/EPDM", "6900"),
            ("Impulsor W+ 22", "8700"), ("Válvula mariposa sanitaria 2 in", "3200"),
            ("Intercambiador de placas N35 placa", "2400"), ("Empaque de placa N35 NBR", "780"), ("Bomba sanitaria W+ 30/80", "84300")],
    "Durco": [("Bomba Mark 3 1.5x1-8 Alloy 20", "88400"), ("Sello Durco P-50 1-7/8", "8900"),
              ("Impulsor Mark 3 1.5x1-8", "13400"), ("Caja de rodamientos Mark 3 grupo 1", "15600"),
              ("Kit de juntas Mark 3", "1900"), ("Camisa de flecha Mark 3", "4300"), ("Bomba Mark 3 3x2-10 inox 316", "112600")],
    "ABB": [("Motor 7.5 HP 4 polos 213T TEFC", "21800"), ("Motor 15 HP 4 polos 254T TEFC", "34500"),
            ("Variador ACS580 10 HP 460 V", "38900"), ("Variador ACS355 3 HP 230 V", "12900"),
            ("Motor 3 HP 2 polos 182T", "11200"), ("Arrancador suave PSE 30 A", "9600"),
            ("Motor 25 HP 4 polos 284T", "52300")],
    "WCB": [("Bomba de lóbulos Universal 1 018", "74200"), ("Bomba centrífuga C114 sanitaria", "46800"),
            ("Rotor Universal 1 018 inox", "15200"), ("Sello mecánico C114 sencillo", "5100"),
            ("O-ring kit Universal 1 FKM", "1650"), ("Engrane de sincronía Universal 1", "6800"), ("Bomba de lóbulos Universal 2 030", "98700")],
    "Sentinel": [("Detector de fugas Sentinel FL-2", "8900"), ("Sensor de nivel Sentinel LS-10", "4600"),
                 ("Interruptor de presión Sentinel PS-150", "3700"), ("Transmisor de presión Sentinel PT-4", "6200"),
                 ("Manómetro glicerina 4 in 0-150 psi", "980")],
    "QPumps": [("Bomba sumergible QP 2 HP 2 in", "15800"), ("Bomba periférica QP 1 HP", "4200"),
               ("Bomba multietapa QP 5 HP vertical", "29400"), ("Tablero de control QP dúplex", "17600"),
               ("Kit de reparación QP multietapa", "3300"), ("Hidroneumático QP 80 L", "9900")],
    "Yamada": [("Bomba de diafragma NDP-25 aluminio", "26700"), ("Bomba de diafragma NDP-40 inox", "58900"),
               ("Kit de diafragmas NDP-25 Santoprene", "3100"), ("Válvula piloto NDP-25", "4800"),
               ("Amortiguador de pulsaciones AD-25", "13500"), ("Kit de bolas NDP-40 PTFE", "3600"), ("Bomba de diafragma NDP-15 polipropileno", "18400")],
}  # fmt: skip

CLIENTES = [
    "Lácteos Altos de Jalisco", "Embotelladora Río Verde de Occidente", "Química Industrial Tlaquepaque",
    "Cervecería Artesanal Sierra Azul", "Alimentos Procesados La Barca", "Papelera de Occidente del Bajío",
    "Tequilera Los Agaves Azules", "Pinturas y Recubrimientos Zapopan", "Laboratorios Farmacéuticos Atemajac",
    "Curtidos Industriales El Salto", "Minera Tapalpa", "Néctares y Concentrados Ameca", "Aceites Vegetales Chapala",
    "Plásticos Moldeados Tonalá", "Agroindustrias Tepatitlán",
]  # fmt: skip
PROVEEDORES = ["Distribuidora Hidráulica del Pacífico", "Motores y Controles de Occidente",
               "Sellos y Empaques Guadalajara", "Importadora de Bombas del Norte"]  # fmt: skip
VENDEDORES = [("vendedor1", "Mariana", "Ochoa"), ("vendedor2", "Rodrigo", "Pérez"), ("vendedor3", "Lucía", "Navarro")]
ETAPAS = [("Primera llamada", 10, TipoEtapa.ABIERTA, "neutro"), ("Levantamiento", 25, TipoEtapa.ABIERTA, "activo"),
          ("Cotización enviada", 50, TipoEtapa.ABIERTA, "aviso"), ("Negociación", 75, TipoEtapa.ABIERTA, "aviso"),
          ("Ganada", 100, TipoEtapa.GANADA, "bien"), ("Perdida", 0, TipoEtapa.PERDIDA, "error")]  # fmt: skip
MOTIVOS = ["Precio", "Tiempo de entrega", "Especificación técnica", "Crédito o condiciones de pago",
           "Proyecto cancelado", "Sin respuesta del cliente", "Otro"]  # fmt: skip
RESULTADOS = ["Interesado", "Pidió cotización", "Sin respuesta", "Reagendar", "No le interesa"]


def _usuarios():
    Usuario = get_user_model()
    creados, vendedores = [], []
    for clave, nombre, apellido in VENDEDORES:
        correo = f"{clave}@demo.coebsa.mx"
        usuario = Usuario.objects.filter(username=correo).first()
        if usuario is None:
            contrasena = secrets.token_urlsafe(18)
            usuario = Usuario.objects.create_user(username=correo, email=correo, password=contrasena,
                                                  first_name=nombre, last_name=apellido)  # fmt: skip
            permisos.asignar_rol(usuario, "ventas")
            creados.append((f"{nombre} {apellido}", correo, contrasena))
        vendedores.append(usuario)
    direccion = Usuario.objects.get(username="direccion@demo.coebsa.mx")
    compras = Usuario.objects.get(username="compras@demo.coebsa.mx")
    Autorizador.objects.get_or_create(usuario=direccion, defaults={"monto_maximo": None})
    return vendedores, direccion, compras, creados


def _catalogos(usuario):
    for nombre, prob, tipo, tono in ETAPAS:
        Etapa.objects.get_or_create(nombre=nombre, defaults={"orden": ETAPAS.index((nombre, prob, tipo, tono)) + 1,
                                                             "probabilidad": prob, "tipo": tipo, "tono": tono})  # fmt: skip
    for orden, nombre in enumerate(MOTIVOS, start=1):
        MotivoPerdida.objects.get_or_create(nombre=nombre, defaults={"orden": orden})
    for orden, nombre in enumerate(RESULTADOS, start=1):
        ResultadoSeguimiento.objects.get_or_create(nombre=nombre, defaults={"orden": orden})
    # La excepción del original (`umbral_forecast_marca` 3000), ahora como un umbral por marca más.
    UmbralMarca.objects.get_or_create(marca="Goulds", defaults={"umbral": D("3000")})
    central, _ = Almacen.objects.get_or_create(clave="CEN", defaults={"nombre": "Almacén central", "por_defecto": True})
    # Un almacén por razón social: el central es el de COEBSA; CDM Pumps e IFB tienen el suyo, con poco material.
    coebsa = RazonSocial.objects.filter(prefijo_folios="COE", almacen__isnull=True).first()
    if coebsa is not None and not RazonSocial.objects.filter(almacen=central).exists():
        coebsa.almacen = central
        coebsa.save(update_fields=["almacen"])
    otros = [almacen.almacen_de(r) for r in RazonSocial.objects.activas().exclude(almacen=central).order_by("pk")]
    azar_otros = random.Random(17)  # aparte, para no mover la secuencia del resto de la demo
    anaquel = almacen.ubicacion_anaquel(central)  # la única ubicación: «Anaquel», con el nivel escrito aparte
    azar = random.Random(2026)
    productos = []
    for m, (marca_nombre, articulos) in enumerate(MARCAS.items(), start=10):
        marca, _ = Marca.objects.get_or_create(nombre=marca_nombre)
        for j, (nombre, precio) in enumerate(articulos):
            codigo = f"{m:02d}-{1030 + j * 10}-{55 + j:02d}"
            producto = Producto.objects.filter(codigo=codigo).first()
            if producto is None:
                costo = (D(precio) * D("0.62")).quantize(D("0.01"))
                producto = catalogo.crear_producto(
                    {"codigo": codigo, "nombre": f"{nombre} {marca_nombre}", "precio": D(precio), "costo": costo},
                    usuario, origen="demo",
                )  # fmt: skip
                azar.random()  # conserva la secuencia de la demo de antes (elegía un anaquel al azar)
                ficha = FichaProducto.objects.create(
                    producto=producto, marca=marca, linea=marca_nombre,
                    es_equipo=nombre.startswith(("Bomba", "Motor", "Variador")), margen_sugerido=D("38"),
                    costo_ultimo=costo, moneda_costo="MXN", costo_ultimo_fecha=timezone.localdate(),
                )  # fmt: skip
                # Anaquel y nivel; las bombas grandes llevan además su nota de piezas repartidas.
                UbicacionProducto.objects.create(ficha=ficha, ubicacion=anaquel, nivel=str(j % 4 + 1))
                if ficha.es_equipo and j % 3 == 0:
                    ficha.nota_ubicacion = "Motor y base en patio de maniobras"
                    ficha.save(update_fields=["nota_ubicacion"])
                existencia = azar.choice([0, 2, 4, 6, 10, 15, 25])
                if existencia:
                    inventario.entrada(producto, central, existencia, costo, usuario=usuario, motivo="Inventario inicial")
                for otro in otros:
                    if azar_otros.random() < 0.35:
                        inventario.entrada(producto, otro, azar_otros.choice([2, 3, 5]), costo, usuario=usuario,
                                           motivo="Inventario inicial")  # fmt: skip
                if azar.random() < 0.3:
                    almacen.fijar_minimo(producto, azar.choice([2, 5, 8]), usuario)
            productos.append(producto)
    clientes = []
    for i, nombre in enumerate(CLIENTES):
        cliente = Contacto.objects.filter(nombre=nombre).first()
        if cliente is None:
            cliente = contactos.crear(usuario, {"nombre": nombre, "es_cliente": True,
                                                "correo": f"compras{i + 1}@cliente-demo.mx"})  # fmt: skip
            FichaCliente.objects.create(contacto=cliente, codigo=f"C{i + 1:04d}", dias_credito=azar.choice([0, 15, 30]),
                                        es_cuenta_clave=i < 4)  # fmt: skip
        clientes.append(cliente)
    proveedores = []
    for nombre in PROVEEDORES:
        proveedor = Contacto.objects.filter(nombre=nombre).first()
        if proveedor is None:
            proveedor = contactos.crear(usuario, {"nombre": nombre, "es_cliente": False, "es_proveedor": True})
            FichaProveedor.objects.create(contacto=proveedor, dias_credito=30, tiempo_entrega_dias=10)
        proveedores.append(proveedor)
    if not EsquemaComision.objects.exists():
        EsquemaComision.objects.create(nombre="General: 2 % de la venta", tipo=TipoEsquema.VENTA, porcentaje=D("2"))
    return productos, clientes, proveedores


def _documentos(vendedores, direccion, compras, productos, clientes, proveedores, log):
    azar = random.Random(29)
    razones = list(RazonSocial.objects.activas().order_by("pk"))
    etapas = {e.nombre: e for e in Etapa.objects.all()}
    hoy = timezone.localdate()
    con_existencia = [p for p in productos if inventario.disponible(p) >= 4]
    sin_existencia = [p for p in productos if inventario.disponible(p) == 0]
    tc_usd = Parametros.actuales().tc_usd

    for i in range(20):
        vendedor = vendedores[i % 3]
        etapa = list(etapas.values())[i % 4]
        moneda = "USD" if i % 7 == 3 else "MXN"
        comercial.crear_oportunidad(
            vendedor, razon_social=razones[i % 3],
            datos={"titulo": f"{azar.choice(['Bomba', 'Refacciones', 'Variador', 'Reparación'])} para planta {i % 4 + 1}",
                   "contacto": clientes[i % 15], "etapa": etapa, "monto": D(azar.randrange(8, 400) * 1000),
                   "moneda": moneda, "cierre_estimado": hoy + timedelta(days=azar.randrange(5, 120)),
                   "responsable": vendedor},
            ficha={"categoria_forecast": list(CategoriaForecast)[i % 4], "proxima_accion": "Llamar para seguimiento",
                   "fecha_proxima_accion": hoy + timedelta(days=azar.randrange(-5, 15))},
        )  # fmt: skip

    continuar_cotizaciones(38500)
    cotizaciones = []
    for i in range(22):
        vendedor = vendedores[i % 3]
        moneda = "USD" if i % 6 == 5 else "MXN"
        partidas = [{"producto": p, "cantidad": azar.choice([1, 1, 2, 3])}
                    for p in azar.sample(con_existencia, azar.choice([1, 2, 3]))]  # fmt: skip
        if i % 5 == 0:
            partidas.append({"descripcion": "Acoplamiento bomba-motor con base y guarda", "cantidad": 1,
                             "precio_unitario": "18500" if moneda == "MXN" else "1000", "tipo": "equipo",
                             "componentes": [{"producto": con_existencia[0], "descripcion": "Motor", "cantidad": 1,
                                              "costo_unitario": con_existencia[0].costo},
                                             {"descripcion": "Base de acero al carbón", "cantidad": 1,
                                              "costo_unitario": "2400"}]})  # fmt: skip
        if i % 4 == 1 and sin_existencia:
            partidas.append({"producto": sin_existencia[i % len(sin_existencia)], "cantidad": 2})
        if moneda == "USD":
            partidas = [{**p, "precio_unitario": (p["producto"].precio / tc_usd).quantize(D("0.01"))}
                        if p.get("producto") else p for p in partidas]
        cot = comercial.guardar_cotizacion(
            None, vendedor, razon_social=razones[i % 3], partidas=partidas,
            datos={"cliente": clientes[(i * 2) % 15], "vendedor": vendedor, "moneda": moneda,
                   "tipo_cambio": tc_usd if moneda == "USD" else D("1"),
                   "fecha": hoy - timedelta(days=azar.randrange(0, 45)), "atencion_a": "Ing. de mantenimiento"},
        )  # fmt: skip
        if i % 11 != 0:
            cot = comercial.cambiar_estado(cot, vendedor, "enviada")
        cotizaciones.append(cot)

    # Versiones: tres cotizaciones con V2 (una ya aceptada antes).
    for cot in cotizaciones[1:4]:
        comercial.nueva_version(cot, cot.venta.vendedor, confirmar=True)
    v2 = list(Cotizacion.objects.filter(version=2))
    for cot in v2:
        comercial.cambiar_estado(cot, cot.venta.vendedor, "enviada")

    # Conversión con las cuatro acciones.
    aceptadas = []
    por_convertir = [c for c in cotizaciones[4:] if c.estado == "enviada"][:8] + v2[:2]
    for n, cot in enumerate(por_convertir):
        acciones = []
        for partida in cot.venta.partidas.prefetch_related("componentes"):
            accion = comercial.accion_sugerida(partida, cot.razon_social)
            if accion == "remision" and n % 3 == 1:
                accion = "apartado"
            acciones.append({"partida": partida, "accion": accion, "cantidad": partida.cantidad})
        comercial.convertir(cot, cot.venta.vendedor, oc_cliente=f"OC-{4400 + n}", acciones=acciones)
        aceptadas.append(cot)
    restantes = Cotizacion.objects.filter(pk__in=[c.pk for c in cotizaciones[12:]], estado="enviada").order_by("pk")
    for cot, estado in zip(restantes,
                           ["en_seguimiento", "perdida", "rechazada", "en_seguimiento", "perdida"], strict=False):  # fmt: skip
        comercial.cambiar_estado(cot, cot.venta.vendedor, estado, motivo="Precio", competidor="Otro distribuidor")
    log(f"Cotizaciones: {Cotizacion.objects.count()} ({len(aceptadas)} aceptadas, {len(v2)} con V2).")

    # Remisiones de préstamo, prueba y traslado; facturar las de venta.
    def disponibles(razon):
        return [p for p in productos if almacen.disponible(p, razon) >= 2]

    for n, tipo in enumerate(["prestamo", "prueba", "traslado"]):
        suyos = disponibles(razones[n])
        if not suyos:
            continue
        producto = suyos[n % len(suyos)]
        rem = operacion.guardar_remision(
            None, direccion, razon_social=razones[n],
            datos={"cliente": clientes[10 + n], "tipo": tipo, "vendedor": vendedores[n],
                   "fecha_limite_devolucion": hoy + timedelta(days=15) if tipo != "traslado" else None},
            partidas=[{"producto": producto, "cantidad": 1, "precio_unitario": producto.precio}],
        )  # fmt: skip
        if tipo == "prestamo":
            operacion.confirmar_salida(rem, direccion)
    for n, rem in enumerate(operacion.Remision.objects.filter(tipo="venta", estado="abierta")[:3]):
        operacion.facturar_remision(rem, direccion, f"F-{8100 + n}")

    # OT: una terminada con su acta, una en proceso con material apartado.
    for ot in operacion.OrdenTrabajo.objects.filter(estado="abierta")[:2]:
        for material in ot.materiales.filter(estado="pendiente", producto__isnull=False):
            if almacen.disponible(material.producto, ot.razon_social) >= material.cantidad:
                operacion.apartar_material(material, direccion)
        operacion.cambiar_estado_ot(ot, direccion, "en_proceso")
    for n in range(2):
        suyos = disponibles(razones[n])[4:]
        if not suyos:
            continue
        producto = suyos[0]
        ot = operacion.crear_ot(
            direccion, razon_social=razones[n],
            datos={"cliente": clientes[n + 5], "vendedor": vendedores[n], "asignado_a": direccion,
                   "descripcion": "Reparación de bomba centrífuga: cambio de sello e impulsor",
                   "tipo": "reparacion", "prioridad": "urgente" if n else "normal",
                   "fecha_compromiso": hoy + timedelta(days=7)},
            equipos=[{"bomba": producto.nombre[:160], "motor": "7.5HP EN 4P", "sello": "J CRANE EPDM",
                      "es_reparacion": True}],
        )  # fmt: skip
        material = operacion.agregar_material(ot, direccion, producto=producto, cantidad=1)
        operacion.apartar_material(material, direccion)
        operacion.cambiar_estado_ot(ot, direccion, "en_proceso")
        operacion.nota_ot(ot, direccion, "Se desarmó el equipo; el impulsor viene con desgaste.")
    # terminar_ot genera el acta de cada equipo (operacion.servicios.actas_al_terminar).
    for ot in operacion.OrdenTrabajo.objects.filter(estado="en_proceso"):
        if ot.materiales.exclude(estado__in=["apartado", "surtido", "cancelado"]).exists():
            continue
        series = {e.pk: [f"SN-{ot.pk:03d}-{k + 1}" for k in range(e.cantidad)] for e in ot.equipos.all()}
        operacion.terminar_ot(ot, direccion, series)
        break
    for ot in operacion.OrdenTrabajo.objects.filter(estado__in=["abierta", "en_proceso"]):
        if ot.materiales.filter(estado="pendiente", partidas_solicitud__isnull=True).exists():
            operacion.solicitar_compra_ot(ot, direccion)
            break

    # Orden de compra con recepción: de las solicitudes pendientes de una razón social.
    pendientes = list(abasto.SolicitudCompra.objects.filter(estado="pendiente", razon_social=razones[0])[:2])
    if pendientes:
        pendientes = [abasto.cambiar_estado_solicitud(s, direccion, "autorizada") for s in pendientes]
        orden = abasto.oc_desde_solicitudes(compras, razon_social=razones[0], proveedor=proveedores[0],
                                            solicitudes=pendientes)  # fmt: skip
        abasto.autorizar_oc(orden, direccion)
        abasto.enviar_oc(orden, compras)
        abasto.recibir_oc(orden, compras, {p.pk: p.cantidad for p in orden.partidas.all()},
                          factura="A-15560", folio_guia="GUIA-8832")  # fmt: skip

    # Un costo de venta confirmado.
    costo = CostoVenta.objects.filter(cancelada_en__isnull=True).first()
    if costo is not None:
        finanzas.confirmar_costos(costo, direccion, {
            p.pk: ((p.costo_estimado_unitario * D("1.04")).quantize(D("0.0001")), "Costo de la factura del proveedor")
            for p in costo.partidas.all()
        })  # fmt: skip
        finanzas.registrar_cobro(costo, direccion, monto=costo.total, fecha=timezone.localdate(), forma_pago="03",
                                referencia="Transferencia de prueba")  # fmt: skip


def sembrar(stdout) -> list[tuple[str, str, str]]:
    """Siembra lo que falte; devuelve los usuarios creados con su contraseña (se muestra una sola vez)."""
    with transaction.atomic():
        vendedores, direccion, compras, creados = _usuarios()
        productos, clientes, proveedores = _catalogos(direccion)
        stdout.write(f"Catálogo: {len(productos)} productos, {len(clientes)} clientes, {len(proveedores)} proveedores.")
        if Cotizacion.objects.exists():
            stdout.write("Documentos de demo: ya existían, sin cambios.")
        else:
            _documentos(vendedores, direccion, compras, productos, clientes, proveedores, stdout.write)
    return creados
