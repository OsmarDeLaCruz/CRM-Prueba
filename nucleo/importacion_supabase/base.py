"""Lo común de los bloques: lector del respaldo, equivalencias de ids e informe."""

import json
import uuid as uuidlib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, time
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from nucleo.models import EquivalenciaSupabase


class Origen:
    """Los `.jsonl` del respaldo: una tabla por archivo, una fila por línea."""

    def __init__(self, carpeta):
        self.carpeta = Path(carpeta)
        self._cache: dict[str, list[dict]] = {}

    @property
    def carpeta_archivos(self) -> Path:
        """Los archivos de los buckets: `storage/` junto a la carpeta de datos del respaldo."""
        return self.carpeta.parent / "storage"

    def archivo(self, bucket: str, ruta: str) -> Path | None:
        destino = self.carpeta_archivos / bucket / ruta
        return destino if destino.is_file() else None

    def inventario(self, bucket: str) -> list[dict]:
        """Los archivos de un bucket con su sha256, y `duplicado_de` si repiten el contenido de otro."""
        if "inventario.json" not in self._cache:
            listado = self.carpeta_archivos / "inventario.json"
            self._cache["inventario.json"] = json.loads(listado.read_text(encoding="utf-8")) if listado.is_file() else {}
        return self._cache["inventario.json"].get(bucket, [])

    def filas(self, tabla: str) -> list[dict]:
        if tabla not in self._cache:
            ruta = self.carpeta / f"{tabla}.jsonl"
            if not ruta.exists():
                self._cache[tabla] = []
            else:
                with ruta.open(encoding="utf-8") as f:
                    self._cache[tabla] = [json.loads(linea) for linea in f if linea.strip()]
        return self._cache[tabla]


@dataclass
class Informe:
    creados: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    existentes: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    avisos: list[str] = field(default_factory=list)
    errores: list[str] = field(default_factory=list)

    def aviso(self, texto: str) -> None:
        self.avisos.append(texto)

    def error(self, texto: str) -> None:
        self.errores.append(texto)


class Contexto:
    """Origen + informe + equivalencias (con caché por tabla: una consulta por tabla, no por fila)."""

    def __init__(self, origen: Origen, informe: Informe | None = None, usuario=None, opciones: dict | None = None):
        self.origen = origen
        self.opciones = opciones or {}
        self.informe = informe or Informe()
        self.usuario = usuario
        self._eq: dict[str, dict[str, tuple[str, str]]] = {}
        self._usuarios: dict[str, object] = {}
        self._perfiles: dict[str, dict] | None = None
        self.usados: set[tuple[str, str]] = set()  # archivos del respaldo que algún registro usa (bloque 8)

    def _cargar(self, tabla: str) -> dict[str, tuple[str, str]]:
        if tabla not in self._eq:
            self._eq[tabla] = {
                str(u): (o, d)
                for u, o, d in EquivalenciaSupabase.objects.filter(tabla=tabla).values_list("uuid", "objeto_id", "destino")
            }
        return self._eq[tabla]

    def objeto_id(self, tabla: str, uuid) -> str | None:
        return (self._cargar(tabla).get(str(uuid)) or (None,))[0] if uuid else None

    def ligar(self, tabla: str, uuid, objeto) -> None:
        etiqueta = objeto._meta.label
        EquivalenciaSupabase.objects.create(tabla=tabla, uuid=uuidlib.UUID(str(uuid)), destino=etiqueta,
                                            objeto_id=str(objeto.pk))  # fmt: skip
        self._cargar(tabla)[str(uuid)] = (str(objeto.pk), etiqueta)

    def perfil(self, uuid) -> dict | None:
        """La fila de `profiles` (nombre, correo, rol) de un usuario de la base anterior."""
        if self._perfiles is None:
            self._perfiles = {f["id"]: f for f in self.origen.filas("profiles")}
        return self._perfiles.get(str(uuid)) if uuid else None

    def usuario_de(self, uuid):
        """La cuenta de ahora que corresponde a un usuario de la base anterior, por su correo. Las cuentas de ahora son
        las del VPS (no se importan): sin correo en común no hay a quién ligarlo y devuelve None."""
        if not uuid:
            return None
        clave = str(uuid)
        if clave not in self._usuarios:
            from django.contrib.auth import get_user_model

            perfil = self.perfil(uuid)
            correo = (perfil or {}).get("email") or ""
            self._usuarios[clave] = get_user_model().objects.filter(email__iexact=correo).first() if correo else None
        return self._usuarios[clave]

    def objeto(self, tabla: str, uuid, modelo):
        """El objeto de ahora (de `modelo`) que es esa fila; None si no se importó o se importó como otro modelo."""
        hallado = self._cargar(tabla).get(str(uuid)) if uuid else None
        if hallado is None or hallado[1] != modelo._meta.label:
            return None
        return modelo.objects.filter(pk=hallado[0]).first()


# Conversión de valores de la base anterior


def decimal(valor, defecto=None, decimales: int | None = None):
    if valor is None or valor == "":
        return defecto
    try:
        numero = Decimal(str(valor))
    except InvalidOperation:
        return defecto
    return numero.quantize(Decimal(1).scaleb(-decimales)) if decimales is not None else numero


def texto(valor, largo: int | None = None) -> str:
    limpio = " ".join(str(valor or "").split())
    return limpio[:largo] if largo else limpio


def fecha(valor):
    """date de un «2026-10-06» o de un «2026-10-06T03:46:24+00:00»."""
    return parse_date(str(valor)[:10]) if valor else None


def fecha_hora(valor):
    """datetime con zona horaria. Un «2026-10-05» sin hora es la medianoche de ese día."""
    if not valor:
        return None
    resultado = parse_datetime(str(valor))
    if resultado is None:
        dia = parse_date(str(valor)[:10])
        resultado = datetime.combine(dia, time.min) if dia else None
    if resultado is not None and timezone.is_naive(resultado):
        resultado = timezone.make_aware(resultado)
    return resultado


def continuar_serie(razon, documento: str, ultimo: int, anio: int) -> None:
    """Que el siguiente folio de `documento` de la razón social siga después de `ultimo` (el último de la base anterior).
    El consecutivo es anual: `anio` es el del folio más alto."""
    from datetime import date

    from djangom.folios.formato import Reinicio
    from djangom.folios.models import Serie
    from djangom.folios.servicios import fijar_ultimo

    from nucleo.folios import SIGLAS, clave_serie

    clave = clave_serie(razon, documento)
    Serie.objects.get_or_create(clave=clave, defaults={
        "prefijo": razon.prefijo_folios, "formato": "{prefijo}-" + SIGLAS[documento] + "-{anio}-{numero}", "relleno": 4,
        "reinicio": Reinicio.ANUAL,
    })  # fmt: skip
    fijar_ultimo(clave, ultimo, fecha=date(anio, 1, 1))


def numero_de_folio(folio: str) -> tuple[int, int] | None:
    """(año, número) de un folio «COE-LV-2026-0007»; None si no tiene esa forma."""
    import re

    m = re.match(r"^[A-Z]+-[A-Z]+-(\d{4})-(\d+)$", folio or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


JSON_CAMPOS = {"caracteristicas", "normas_sanitarias", "problemas_actuales", "numeros_serie", "alcance_suministro",
               "caracteristicas_especiales"}  # fmt: skip


def convertir(campo, valor, ctx: "Contexto", etiqueta: str):
    """El valor de la base anterior en el tipo del campo de ahora; None si no hay (queda el valor por defecto). Una
    opción que ya no existe se deja vacía y se avisa; un texto largo se recorta al largo del campo."""
    if valor is None:
        return None
    tipo = campo.get_internal_type()
    if campo.name in JSON_CAMPOS or tipo == "JSONField":
        return valor if isinstance(valor, (list, dict)) else ([] if campo.name in JSON_CAMPOS else {})
    if tipo == "BooleanField":
        return bool(valor)
    if tipo == "DecimalField":
        return decimal(valor, None, campo.decimal_places)
    if tipo in ("PositiveSmallIntegerField", "PositiveIntegerField", "IntegerField", "SmallIntegerField"):
        return int(valor)
    if tipo == "DateField":
        return fecha(valor)
    if tipo == "DateTimeField":
        return fecha_hora(valor)
    cadena = str(valor).strip()
    if campo.choices and cadena and cadena not in dict(campo.choices):
        # Sin opción válida queda la de por defecto del campo (un tipo de OT no puede quedar vacío) o vacío.
        queda = campo.get_default() if campo.has_default() else ""
        ctx.informe.aviso(f"{etiqueta}: {campo.name} «{cadena}» no es una opción de ahora; queda «{queda}».")
        return queda
    return cadena[: campo.max_length] if getattr(campo, "max_length", None) else cadena


def datos_del_modelo(modelo, fila: dict, ctx: "Contexto", etiqueta: str, *, renombres=None, omitir=()) -> dict:
    """Los campos simples de `fila` que existen en `modelo` (con los `renombres` viejo→nuevo), ya convertidos. Los
    ids y las relaciones (`*_id`) los resuelve cada bloque."""
    renombres = renombres or {}
    campos = {c.name: c for c in modelo._meta.concrete_fields if not c.primary_key and not c.is_relation}
    datos = {}
    for viejo, valor in fila.items():
        nuevo = renombres.get(viejo, viejo)
        if viejo in omitir or nuevo not in campos or viejo.endswith("_id") or viejo in ("created_at", "updated_at"):
            continue
        convertido = convertir(campos[nuevo], valor, ctx, etiqueta)
        if convertido is not None:
            datos[nuevo] = convertido
    return datos
