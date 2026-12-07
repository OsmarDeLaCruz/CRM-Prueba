"""Catálogo: 5 mil productos y servicios con clave SAT y configuración fiscal, 40 categorías en árbol y 3 listas de
precios con unos 8 mil renglones (fijos y descuentos, escalones por volumen y una lista de temporada con vigencia).

La bitácora es la que dejarían los servicios: alta de cada producto, lista y renglón (los renglones con
`datos={"producto", "lista"}`, que es lo que lee el historial del producto) y cambios de precio de algunos productos.
"""

from datetime import timedelta
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType

from djangom.auditoria.models import Evento, Registro
from djangom.catalogo.models import Categoria, ListaPrecios, PrecioEnLista, Producto

from .base import Contexto

DEPENDE = ()

RAICES = {
    "Ferretería": ["Tornillería", "Herramienta manual", "Herramienta eléctrica", "Cerraduras"],
    "Eléctrico": ["Cable", "Iluminación", "Contactos y apagadores", "Tableros"],
    "Plomería": ["Tubería", "Conexiones", "Válvulas", "Bombas"],
    "Pinturas": ["Vinílicas", "Esmaltes", "Impermeabilizantes", "Accesorios"],
    "Papelería": ["Hojas", "Escritura", "Archivo", "Consumibles"],
    "Limpieza": ["Químicos", "Jarciería", "Desechables", "Dispensadores"],
    "Seguridad": ["Guantes", "Calzado", "Protección visual", "Señalización"],
    "Servicios": ["Instalación", "Mantenimiento", "Fletes", "Asesoría"],
}
# Claves c_ClaveProdServ reales por raíz (8 dígitos); los servicios usan las de la familia 72 y 81.
CLAVES = {
    "Ferretería": ["31161500", "27111500", "27112700", "46171500"],
    "Eléctrico": ["26121600", "39111500", "39121400", "39121100"],
    "Plomería": ["40142000", "40141700", "40141600", "40151500"],
    "Pinturas": ["31211500", "31211600", "30121700", "31211900"],
    "Papelería": ["14111500", "44121700", "44122000", "44103100"],
    "Limpieza": ["47131800", "47131500", "47131700", "47131600"],
    "Seguridad": ["46181500", "46181600", "46181800", "55121700"],
    "Servicios": ["72101500", "72151500", "78101800", "80101500"],
}
SUSTANTIVOS = (
    "Tornillo Taquete Martillo Pinza Taladro Cable Foco Lámpara Contacto Apagador Tubo Codo Válvula Bomba Pintura "
    "Esmalte Brocha Rodillo Hoja Pluma Folder Tóner Cloro Jabón Escoba Trapeador Guante Bota Lente Señal Cinta Llave "
    "Sierra Nivel Flexómetro Clavo Broca Disco Manguera"
).split()
ADJETIVOS = (
    "galvanizado inoxidable industrial reforzado ligero profesional económico premium blanco negro rojo azul "
    "mate brillante térmico flexible"
).split()
MEDIDAS = (
    "1/4",
    "3/8",
    "1/2",
    "3/4",
    "1",
    "2",
    "10 m",
    "50 m",
    "1 L",
    "4 L",
    "19 L",
    "carta",
    "oficio",
    "chico",
    "grande",
)
SERVICIOS = ("Instalación de", "Mantenimiento a", "Flete de", "Asesoría en", "Revisión de")


def _registro(tipo, objeto, texto, evento, fecha, usuario, **extra) -> Registro:
    return Registro(content_type=tipo, object_id=str(objeto.pk), objeto_texto=texto[:200], evento=evento,
                    fecha=fecha, usuario=usuario, **extra)  # fmt: skip


def sembrar(ctx: Contexto) -> dict:
    a = ctx.azar
    raices = Categoria.objects.bulk_create([Categoria(nombre=n, orden=i) for i, n in enumerate(RAICES)])
    hijas = Categoria.objects.bulk_create(
        [Categoria(nombre=h, padre=r, orden=j) for r in raices for j, h in enumerate(RAICES[r.nombre])]
    )
    raiz_de = {h.pk: h.padre.nombre for h in hijas}

    productos = []
    for i in range(ctx.n(5_000)):
        categoria = a.choice(hijas)
        raiz = raiz_de[categoria.pk]
        servicio = raiz == "Servicios" or a.random() < 0.04
        if servicio:
            nombre = f"{a.choice(SERVICIOS)} {a.choice(SUSTANTIVOS).lower()} {a.choice(ADJETIVOS)}"
        else:
            nombre = f"{a.choice(SUSTANTIVOS)} {a.choice(ADJETIVOS)} {a.choice(MEDIDAS)}"
        precio = Decimal(a.choice((a.randint(8, 400), a.randint(100, 3_000), a.randint(1_000, 25_000))))
        precio += Decimal(a.randint(0, 99)) / 100
        if a.random() < 0.02:
            precio = Decimal("0")  # sin precio de catálogo: el documento lo pide a mano
        iva = a.choices(("16", "0", "8", "exento"), (85, 8, 4, 3))[0]
        retiene = servicio and iva == "16" and a.random() < 0.3
        productos.append(Producto(
            tipo="servicio" if servicio else "producto",
            codigo=f"{raiz[:3].upper()}-{i + 1:05d}",
            nombre=nombre,
            descripcion=f"{nombre}. Uso {a.choice(ADJETIVOS)}." if a.random() < 0.3 else "",
            categoria=categoria,
            unidad="E48" if servicio else a.choices(("H87", "XBX", "XPK", "MTR", "LTR", "KGM"), (70, 8, 8, 6, 5, 3))[0],
            unidad_texto="servicio" if servicio else "",
            clave_prod_serv=a.choice(CLAVES["Servicios" if servicio else raiz]),
            precio=precio,
            costo=(precio * Decimal(a.randint(50, 78)) / 100).quantize(Decimal("0.0001")) if precio else
            Decimal(a.randint(5, 500)),
            objeto_impuesto="02",
            iva=iva,
            ieps_tasa=Decimal("0.08") if iva == "16" and not servicio and a.random() < 0.02 else None,
            retiene_iva=Decimal("0.106667") if retiene else None,
            retiene_isr=Decimal("0.10") if retiene else None,
            inventariable=not servicio,
            activo=a.random() < 0.96,
            creado=ctx.fecha(),
        ))  # fmt: skip
    productos = Producto.objects.bulk_create(productos, batch_size=2000)
    activos = [p for p in productos if p.activo and p.precio]

    hoy = ctx.hoy.date()
    mayoreo = ListaPrecios.objects.create(nombre="Mayoreo", notas="Clientes con compra mensual.")
    distribuidores = ListaPrecios.objects.create(nombre="Distribuidores")
    temporada = ListaPrecios.objects.create(
        nombre="Temporada de lluvias", desde=hoy - timedelta(days=60), hasta=hoy + timedelta(days=60)
    )
    renglones = []
    escala = ctx.n(8_000) / 8_000
    for p in a.sample(activos, min(len(activos), int(3_000 * escala) or 1)):
        renglones.append(PrecioEnLista(lista=mayoreo, producto=p, descuento=Decimal(a.choice((5, 8, 10, 12, 15)))))
        if a.random() < 0.15:  # escalón por volumen
            renglones.append(PrecioEnLista(lista=mayoreo, producto=p, cantidad_minima=Decimal(a.choice((10, 50, 100))),
                                           descuento=Decimal(a.choice((18, 20, 25)))))  # fmt: skip
    for p in a.sample(activos, min(len(activos), int(3_000 * escala) or 1)):
        fijo = (p.precio * Decimal(a.randint(70, 90)) / 100).quantize(Decimal("0.01"))
        renglones.append(PrecioEnLista(lista=distribuidores, producto=p, precio=fijo))
    for p in a.sample(activos, min(len(activos), int(1_500 * escala) or 1)):
        renglones.append(PrecioEnLista(lista=temporada, producto=p, descuento=Decimal(a.choice((10, 20, 30)))))
    renglones = PrecioEnLista.objects.bulk_create(renglones, batch_size=5000)

    ct_producto = ContentType.objects.get_for_model(Producto)
    ct_lista = ContentType.objects.get_for_model(ListaPrecios)
    ct_renglon = ContentType.objects.get_for_model(PrecioEnLista)
    ct_categoria = ContentType.objects.get_for_model(Categoria)
    inicio = ctx.hoy - timedelta(days=3 * 365)
    jefe = ctx.jefes[0]
    filas = [_registro(ct_categoria, c, c.nombre, Evento.CREADO, inicio, jefe) for c in raices + hijas]
    for p in productos:
        texto = str(p)
        filas.append(_registro(ct_producto, p, texto, Evento.CREADO, p.creado, a.choice(ctx.jefes)))
        fecha = p.creado
        for _ in range(a.choice((0, 0, 1, 2, 3))):
            fecha += timedelta(days=a.randint(20, 200))
            if fecha > ctx.hoy:
                break
            antes = (p.precio * Decimal("0.93")).quantize(Decimal("0.01"))
            filas.append(_registro(ct_producto, p, texto, Evento.CAMPO, fecha, a.choice(ctx.usuarios),
                                   cambios={"precio": [f"{antes}", f"{p.precio}"]}, nota="Ajuste de precio"))  # fmt: skip
        if not p.activo:
            filas.append(_registro(ct_producto, p, texto, Evento.ARCHIVADO, ctx.fecha(200), jefe,
                                   cambios={"activo": [True, False]}, estado_campo="activo", estado_valor="False"))  # fmt: skip
    for lista in (mayoreo, distribuidores, temporada):
        filas.append(_registro(ct_lista, lista, lista.nombre, Evento.CREADO, inicio, jefe))
    for r in renglones:
        texto = f"{r.lista.nombre} · {r.producto.codigo}"
        filas.append(_registro(ct_renglon, r, texto, Evento.CREADO, ctx.fecha(), a.choice(ctx.jefes),
                               origen="precio_en_lista", datos={"producto": r.producto_id, "lista": r.lista_id}))  # fmt: skip
    Registro.objects.bulk_create(filas, batch_size=5000)

    muestra = a.sample(activos, min(2000, len(activos)))
    return {
        "pks": [p.pk for p in muestra],
        "codigos": [p.codigo for p in muestra[:300]],
        "categorias": [c.pk for c in raices + hijas],
        "listas": [mayoreo.pk, distribuidores.pk, temporada.pk],
        "palabras": ["tornillo", "galvanizado", "pintura blanca", "cable 50", "foco", "guante", "instalación", "tubo"],
        "prefijos": ["to", "tor", "torn", "ca", "cab", "pi", "pin", "pint", "fe", "fer"],
        "lista_palabras": ["fer", "tornillo", "pla", "esmalte"],
        "jefes": [u.username for u in ctx.jefes],
    }
