"""Datos de peor caso para sembrar una ficha, una lista o un formulario antes de capturarlos a 320, 390 y 1200 px.

Lo que rompe una pantalla «terminada» casi nunca es el dato de demo: es el teléfono con extensión, la razón social de
tres renglones, la cifra de nueve dígitos y el campo vacío que pinta «None» (T3-09; ~24 commits de pulido en
hatch-crm, 11 en fina y 6 en cimejal, p. ej. cimejal 1befcaa y 13caf35, fina 83617c2, 2618014 y 9fe9a11).

    from djangom.ui import peor_caso
    Cliente.objects.create(**peor_caso.sembrar({"nombre": "razon_social", "telefono": "telefono", "rfc": "rfc"}))
    cab = peor_caso.cabecera()      # la cabecera de djangom.ui.registro con todo al límite

Neutro: sin marca ni giro de ningún cliente.
"""

from decimal import Decimal

from djangom.formato import dinero

from .registro import Cabecera, Clave, Etapa

TELEFONO = "+52 (33) 3615-8742 ext. 12345"
TELEFONOS = "33 3615 8742 ext. 101, 102 y 103 / 55 1234 5678"
RAZON_SOCIAL = "Comercializadora Internacional de Productos Agroindustriales y Servicios Logísticos del Occidente, S.A.P.I. de C.V."
NOMBRE = "María Guadalupe de los Ángeles Fernández-Villaseñor y Rodríguez de la Concepción"
CORREO = "facturacion.cuentas.por.pagar.corporativo@comercializadora-internacional-occidente.com.mx"
RFC = "CIP010101AB1"
DIRECCION = (
    "Av. Lázaro Cárdenas 3422 Int. 1104-B, Torre Norte, Col. Jardines de los Arcos Ampliación Poniente, "
    "C.P. 44500, Guadalajara, Jalisco"
)
FOLIO = "COT-2026-000012345-R3"
CIFRA = Decimal("987654321.99")  # nueve dígitos enteros: la que desborda una columna de importes
NEGATIVA = -CIFRA
CANTIDAD = Decimal("123456789.1234")
VACIOS = (None, "")

VALORES = {
    "telefono": TELEFONO,
    "telefonos": TELEFONOS,
    "razon_social": RAZON_SOCIAL,
    "nombre": NOMBRE,
    "correo": CORREO,
    "rfc": RFC,
    "direccion": DIRECCION,
    "folio": FOLIO,
    "cifra": CIFRA,
    "negativa": NEGATIVA,
    "cantidad": CANTIDAD,
    "vacio": None,
    "texto_vacio": "",
}


def sembrar(campos: dict[str, str]) -> dict:
    """{campo del modelo: clave de VALORES} → {campo: valor}, para `Modelo.objects.create(**…)`."""
    return {campo: VALORES[clave] for campo, clave in campos.items()}


def cabecera(nivel: int = 2) -> Cabecera:
    return Cabecera(
        titulo=FOLIO,
        subtitulo=RAZON_SOCIAL,
        estado="Pendiente de autorización",
        estado_tono="aviso",
        nivel=nivel,
        claves=[
            Clave("Total", dinero(CIFRA)),
            Clave("Saldo", dinero(NEGATIVA), nota="A favor del cliente", tono="error"),
            Clave("Teléfono", TELEFONO),
            Clave("Correo", CORREO),
            Clave("Responsable", NOMBRE),
            Clave("Vence", None),
            Clave("Notas", ""),
        ],
        etapas=[Etapa("Solicitud recibida", "hecho"), Etapa("Revisión de documentación", "actual"),
                Etapa("Autorización de dirección general", "pendiente")],
    )  # fmt: skip
