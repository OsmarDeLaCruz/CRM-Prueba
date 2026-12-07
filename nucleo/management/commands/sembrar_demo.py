"""Siembra la demo de COEBSA: razones sociales con su logo y color, parámetros, términos por defecto, un usuario
por rol y la demo de negocio de nucleo/demo.py (catálogo de bombas, clientes, documentos de todas las áreas).
Idempotente: correrlo otra vez no duplica nada ni cambia contraseñas; solo crea lo que falte.

La contraseña de cada usuario se genera al azar y se imprime una sola vez, al crearlo. Nunca fijas.
"""

import io
import secrets
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from djangom import permisos
from PIL import Image, ImageDraw, ImageFont

import nucleo
from nucleo import demo
from nucleo.models import Parametros, RazonSocial, TerminosCondiciones
from nucleo.roles import MATRIZ, NOMBRES

RAZONES = [
    {
        "prefijo_folios": "COE",
        "nombre_corto": "COEBSA",
        "nombre": "Conexiones, Equipos y Bombas, S.A. de C.V.",
        "rfc": "CEB010402LW9",
        "regimen_fiscal": "601",
        "direccion": "Calle 8-A No. 1580, Col. Ferrocarril, 44440 Guadalajara, Jal.",
        "codigo_postal": "44440",
        "telefono": "(33) 3162 1511",
        "sitio": "coebsa.com",
    },
    {"prefijo_folios": "CDM", "nombre_corto": "CDM Pumps", "nombre": "CDM Pumps"},
    {"prefijo_folios": "IFB", "nombre_corto": "IFB", "nombre": "IFB FlowTech PHE"},
]

# COEBSA: barra de navegación de coebsa.com. IFB: el verde de su logo, medido del archivo; nucleo.color lo oscurece hasta AA.
# CDM Pumps sigue PROVISIONAL en logo y color: no se ha encontrado un sitio suyo ni tenemos su logo.
# Solo se ponen si el campo está vacío: un color capturado en Configuración no se pisa.
COLORES = {"COE": "#004156", "CDM": "#9A3412", "IFB": "#00C6AD"}

# Derivados de source/identidad/ (herramientas/logo_coebsa.py).
LOGOS = {"COE": "coebsa-logo.png", "IFB": "ifb-logo.png"}
CARPETA_LOGOS = Path(nucleo.__file__).parent / "static/nucleo/marca"

TERMINOS = """Precios en moneda nacional más IVA, salvo que se indique otra moneda.
Vigencia de la cotización: 7 días naturales a partir de su fecha.
Tiempo de entrega sujeto a disponibilidad al momento de confirmar el pedido.
Condiciones de pago: las acordadas en la cotización.
La garantía cubre defectos de fabricación; no cubre mal uso, instalación incorrecta ni desgaste normal."""

# BORRADORES: el texto definitivo de cada tipo lo da COEBSA; hasta entonces son los generales con el nombre del tipo.
MACHOTES_POR_TIPO = ("Venta de equipo", "Refacciones", "Servicio")


def logo_provisional(texto: str) -> bytes:
    """PNG neutro con el nombre corto, para la razón social de la que aún no hay logo real."""
    imagen = Image.new("RGB", (480, 160), "#ffffff")
    dibujo = ImageDraw.Draw(imagen)
    dibujo.rounded_rectangle((4, 4, 475, 155), radius=24, outline="#1f2a2c", width=6)
    fuente = ImageFont.load_default(size=64)
    caja = dibujo.textbbox((0, 0), texto, font=fuente)
    ancho, alto = caja[2] - caja[0], caja[3] - caja[1]
    dibujo.text(((480 - ancho) / 2 - caja[0], (160 - alto) / 2 - caja[1]), texto, font=fuente, fill="#1f2a2c")
    salida = io.BytesIO()
    imagen.save(salida, format="PNG")
    return salida.getvalue()


def sigla_provisional(razon: RazonSocial) -> str:
    return razon.nombre_corto if len(razon.nombre_corto) <= 8 else razon.prefijo_folios


def logo_real(prefijo: str) -> bytes | None:
    return (CARPETA_LOGOS / LOGOS[prefijo]).read_bytes() if prefijo in LOGOS else None


class Command(BaseCommand):
    help = "Siembra la demo: razones sociales, usuarios por rol y la demo de negocio (idempotente)."

    def handle(self, *args, **opciones):
        with transaction.atomic():
            for datos in RAZONES:
                razon, creada = RazonSocial.objects.get_or_create(
                    prefijo_folios=datos["prefijo_folios"], defaults=datos
                )
                if not razon.logo:
                    contenido = logo_real(razon.prefijo_folios) or logo_provisional(sigla_provisional(razon))
                    razon.logo.save(f"{razon.prefijo_folios.lower()}.png", ContentFile(contenido))
                if not razon.color_primario and razon.prefijo_folios in COLORES:
                    razon.color_primario = COLORES[razon.prefijo_folios]
                    razon.save(update_fields=["color_primario", "actualizado"])
                self.stdout.write(f"Razón social {razon}: {'creada' if creada else 'ya existía'}.")

            Parametros.actuales()
            if not TerminosCondiciones.objects.filter(por_defecto=True, razon_social__isnull=True).exists():
                TerminosCondiciones.objects.create(nombre="Generales", texto=TERMINOS, por_defecto=True)
                self.stdout.write("Términos y condiciones generales: creados.")
            for tipo in MACHOTES_POR_TIPO:
                TerminosCondiciones.objects.get_or_create(
                    nombre=f"{tipo} (borrador)", razon_social=None, defaults={"texto": TERMINOS}
                )

            Usuario = get_user_model()
            creados = []
            for clave in MATRIZ:
                nombre = NOMBRES[clave]
                correo = f"{clave.replace('_', '.')}@demo.coebsa.mx"
                if Usuario.objects.filter(username=correo).exists():
                    continue
                contrasena = secrets.token_urlsafe(18)
                usuario = Usuario.objects.create_user(
                    username=correo, email=correo, password=contrasena, first_name=f"Demo {nombre}"
                )
                permisos.asignar_rol(usuario, clave)
                creados.append((nombre, correo, contrasena))

        creados += demo.sembrar(self.stdout)

        if creados:
            self.stdout.write(self.style.WARNING("Usuarios creados (la contraseña no se vuelve a mostrar):"))
            for nombre, correo, contrasena in creados:
                self.stdout.write(f"  {nombre:<18} {correo:<36} {contrasena}")
        else:
            self.stdout.write("Usuarios de demo: ya existían, sin cambios.")
        self.stdout.write(self.style.SUCCESS("Demo sembrada."))
