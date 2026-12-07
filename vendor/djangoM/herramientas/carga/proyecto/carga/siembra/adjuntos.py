"""Adjuntos: 20 mil archivos a escala 1, en expedientes de contactos (85 %, con documentos faltantes y vencidos) y en
oportunidades, con versiones. Cada fila tiene su archivo chico en MEDIA_ROOT con la firma correcta (PDF, PNG o XLSX),
así la descarga y el .zip leen del disco como en producción."""

import hashlib
import io
import uuid
import zipfile
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.contenttypes.models import ContentType

from djangom.adjuntos import firmas
from djangom.adjuntos.models import Adjunto, TipoDocumento
from djangom.auditoria.models import Registro
from djangom.contactos.models import Contacto
from djangom.embudo.models import Oportunidad

from .base import Contexto

DEPENDE = ("contactos", "embudo")

# (nombre, requerido, vigencia en días, extensiones)
TIPOS = (
    ("Acta constitutiva", True, None, "pdf"),
    ("Constancia de situación fiscal", True, 90, "pdf"),
    ("Comprobante de domicilio", True, 90, "pdf, png"),
    ("Identificación oficial", True, None, "pdf, png"),
    ("Contrato firmado", True, None, "pdf"),
    ("Opinión de cumplimiento", True, 30, "pdf"),
    ("Estados financieros", False, 365, "xlsx, pdf"),
    ("Otros", False, None, ""),
)
EXTENSIONES = ("pdf", "pdf", "pdf", "png", "xlsx")
_PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"


def _contenido(extension: str, n: int, relleno: int) -> bytes:
    """Unos cientos de bytes con la firma de la clase, distintos por `n` para que cada sha256 sea propio."""
    if extension == "pdf":
        return (
            f"%PDF-1.4\n1 0 obj<</Title(Documento {n})>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n".encode()
            + b"0" * relleno
        )
    if extension == "png":
        return _PNG + n.to_bytes(4, "big") + b"\x00" * relleno
    memoria = io.BytesIO()
    with zipfile.ZipFile(memoria, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        )
        z.writestr(
            "xl/workbook.xml", f'<?xml version="1.0"?><workbook><sheets><sheet name="Hoja{n}"/></sheets></workbook>'
        )
        z.writestr("xl/hoja.xml", "<d>" + "x" * relleno + "</d>")
    return memoria.getvalue()


def _tipos(ct_contacto) -> list[TipoDocumento]:
    existentes = TipoDocumento.objects.count()
    if not existentes:
        creados = TipoDocumento.objects.bulk_create(
            [TipoDocumento(nombre=n, requerido=r, vigencia_dias=v, extensiones=e, orden=i)
             for i, (n, r, v, e) in enumerate(TIPOS)]
        )  # fmt: skip
        for t in creados:
            t.modelos.add(ct_contacto)
    return list(TipoDocumento.objects.order_by("orden"))


def sembrar(ctx: Contexto) -> dict:
    a = ctx.azar
    raiz = Path(settings.MEDIA_ROOT)
    ct_contacto = ContentType.objects.get_for_model(Contacto)
    ct_oportunidad = ContentType.objects.get_for_model(Oportunidad)
    tipos = _tipos(ct_contacto)
    total = ctx.n(20_000)
    en_contactos = int(total * 0.85)

    # (content_type, object_id, tipo, [versiones]) donde cada versión es (nombre, extensión, subido_en)
    grupos, filas = [], 0
    clientes = list(Contacto.objects.filter(activo=True, es_cliente=True).values_list("pk", flat=True))
    a.shuffle(clientes)
    for pk in clientes:
        if filas >= en_contactos:
            break
        for t in tipos:
            if a.random() > (0.8 if t.requerido else 0.4):
                continue
            ext = a.choice(t.lista_extensiones or list(EXTENSIONES))
            versiones = a.choices((1, 2, 3), (70, 22, 8))[0]
            base = ctx.fecha(t.vigencia_dias * 2 if t.vigencia_dias else 3 * 365)
            subidos = sorted([base - timedelta(days=60 * k) for k in range(versiones)])
            grupos.append(
                (ct_contacto, str(pk), t, [(f"{t.nombre.lower().replace(' ', '_')}.{ext}", ext, s) for s in subidos])
            )
            filas += versiones
    abiertas = list(Oportunidad.objects.filter(etapa__tipo="abierta").values_list("pk", flat=True)) or list(
        Oportunidad.objects.values_list("pk", flat=True)
    )
    while filas < total and abiertas:
        versiones = a.choices((1, 2), (80, 20))[0]
        ext = a.choice(EXTENSIONES)
        base = ctx.fecha(400)
        subidos = sorted([base - timedelta(days=15 * k) for k in range(versiones)])
        grupos.append((ct_oportunidad, str(a.choice(abiertas)), None, [(f"cotizacion_{a.randint(1000, 9999)}.{ext}", ext, s) for s in subidos]))  # fmt: skip
        filas += versiones

    # Un archivo en disco por versión; los directorios por mes de subida, como ruta_adjunto.
    consecutivo = 0

    def escribir(nombre_ext: str, subido) -> tuple[str, int, str, str]:
        nonlocal consecutivo
        consecutivo += 1
        contenido = _contenido(nombre_ext, consecutivo, a.randint(120, 600))
        relativa = f"adjuntos/{subido:%Y/%m}/{uuid.uuid4().hex}.{nombre_ext}"
        destino = raiz / relativa
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(contenido)
        clase = {"pdf": "pdf", "png": "png", "xlsx": "xlsx"}[nombre_ext]
        return relativa, len(contenido), firmas.mime_de(clase, nombre_ext), hashlib.sha256(contenido).hexdigest()

    # Por niveles: la versión k apunta con `reemplaza` a la k-1, que ya tiene pk.
    ids_grupo = [uuid.uuid4() for _ in grupos]
    todos, previas = [], {}
    for nivel in range(3):
        lote, quien = [], []
        for i, (ct, oid, tipo, versiones) in enumerate(grupos):
            if nivel >= len(versiones):
                continue
            nombre, ext, subido = versiones[nivel]
            ruta, tamano, mime, sha = escribir(ext, subido)
            ultima = nivel == len(versiones) - 1
            lote.append(
                Adjunto(
                    content_type=ct, object_id=oid, tipo=tipo, archivo=ruta, nombre=nombre, tamano=tamano, mime=mime,
                    sha256=sha, subido_por=a.choice(ctx.usuarios), subido_en=subido,
                    vence=(subido + timedelta(days=tipo.vigencia_dias)).date() if tipo and tipo.vigencia_dias else None,
                    grupo=ids_grupo[i], version=nivel + 1, reemplaza=previas.get(i), actual=ultima,
                    archivado=False,
                )
            )  # fmt: skip
            quien.append(i)
        lote = Adjunto.objects.bulk_create(lote, batch_size=5000)
        previas = dict(zip(quien, lote, strict=True))
        todos.extend(lote)

    # Un 3 % de los documentos de contactos queda archivado (todas sus versiones).
    archivados = {g for i, g in enumerate(ids_grupo) if grupos[i][0] == ct_contacto and a.random() < 0.03}
    if archivados:
        Adjunto.objects.filter(grupo__in=archivados).update(archivado=True, archivado_en=ctx.hoy)

    tipo_adjunto = ContentType.objects.get_for_model(Adjunto)
    Registro.objects.bulk_create(
        [
            Registro(content_type=tipo_adjunto, object_id=str(x.pk), objeto_texto=x.nombre, evento="creado",
                     fecha=x.subido_en, usuario=x.subido_por, origen="adjuntos", via="web",
                     cambios={"nombre": [None, x.nombre], "version": [None, x.version], "sha256": [None, x.sha256]})
            for x in todos
        ],
        batch_size=5000,
    )  # fmt: skip

    vigentes: dict[str, list[int]] = {}
    for x in todos:
        if x.content_type_id == ct_contacto.pk and x.actual and x.grupo not in archivados:
            vigentes.setdefault(x.object_id, []).append(x.pk)
    expedientes = [{"contacto": int(pk), "adjuntos": pks} for pk, pks in vigentes.items()]
    a.shuffle(expedientes)
    return {
        "ct_contacto": ct_contacto.pk,
        "expedientes": expedientes[:1500],
        "oportunidades": [
            {"oportunidad": int(x.object_id), "adjunto": x.pk}
            for x in todos[::-1]
            if x.content_type_id == ct_oportunidad.pk and x.actual
        ][:300],
        "ct_oportunidad": ct_oportunidad.pk,
        "tipos": [t.pk for t in tipos],
    }
