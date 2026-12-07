"""Archivos sobre cualquier registro: expediente con documentos requeridos, versiones y descarga protegida.

Estado: en incubación (docs/dominio.md). Generaliza lo probado en cimejal (TipoDocumento, Archivo y DocumentoEmpresa
del expediente de una empresa: checklist, subir varios, descarga con sesión, S3 de Supabase sin URL pública) con las
versiones de Creativo (Diseno/VersionDiseno). Sin uso real todavía con este esquema.

App de Django (`djangom.adjuntos`, label `djangom_adjuntos`). Depende de djangom.auditoria, djangom.permisos y
djangom.web.

    INSTALLED_APPS = [..., "django.contrib.contenttypes", "djangom.permisos", "djangom.auditoria", "djangom.adjuntos"]
    urlpatterns = [..., path("adjuntos/", include("djangom.adjuntos.urls"))]
    DJANGOM = {"ADJUNTOS_MODELOS": ["crm.empresa"]}

    from djangom.adjuntos import servicios as adjuntos
    adjuntos.subir(empresa, archivo, usuario, tipo=acta)       # ArchivoRechazado si no pasa la revisión
    adjuntos.reemplazar(adjunto, archivo, usuario)             # nueva versión; la anterior se conserva
    adjuntos.archivar(adjunto, usuario)                        # nada se borra
    adjuntos.expediente(empresa).faltantes

    {% include "djangom/adjuntos/del_objeto.html" with objeto=empresa %}   (con adjuntos.css y adjuntos.js)

Modelos: TipoDocumento (a qué modelos aplica, requerido, extensiones, vigencia en días) y Adjunto (GenericFK con
object_id de texto como djangom.auditoria; tipo, nombre original, tamaño, tipo de contenido detectado por los bytes,
SHA-256, quién y cuándo, vence, versión). En el storage cada archivo se guarda con un nombre aleatorio.

Seguridad: el tipo real sale del contenido (djangom.adjuntos.firmas, firmas propias sin dependencias); un ejecutable,
un HTML con extensión de PDF o un SVG con código se rechazan. La descarga exige el permiso del módulo, el mismo nivel en
el módulo del modelo dueño (ver para leer, editar para subir, reemplazar y archivar) y que el usuario vea al objeto dueño
(si no, 404), también para bajar todos los vigentes en un .zip; se sirve con FileResponse,
`filename*` RFC 5987 y `nosniff`, o con una URL firmada de corta duración si el storage firma (S3 de django-storages,
que no es dependencia).
El resto de /media/ (logos, firmas, fotos de otros FileField) sale por `djangom.adjuntos.media`: `servir_media` con una
regla de permiso por carpeta (`regla_adjuntos` para estos archivos) y `servir_archivo` para un archivo por vista.

Ajustes (`DJANGOM`): ADJUNTOS_MODELOS (modelos a los que se adjunta desde las vistas, «app_label.modelo»; vacío por
defecto), ADJUNTOS_MAX_MB (20), ADJUNTOS_MAX_POR_ENVIO (10), ADJUNTOS_EXTENSIONES (las de cimejal más gif; audio y video
se reconocen por sus bytes, pero el proyecto debe agregar sus extensiones),
ADJUNTOS_URL_FIRMADA_SEG (120), ADJUNTOS_CARPETA («adjuntos»), ADJUNTOS_TIPOS_PARA (función o ruta: filtro fino de
tipos por objeto), ADJUNTOS_MODULO («adjuntos»), ADJUNTOS_MODULO_POR_MODELO («app.modelo» -> clave del módulo dueño;
sin él, el de `permisos.registrar_modulo(..., modelos=)`; un modelo sin módulo solo lo abre el administrador), ADJUNTOS_NOMBRE («Adjuntos»), ADJUNTOS_REGISTRAR_MODULO (True;
False si el proyecto registra el módulo de permisos por su cuenta), ADJUNTOS_ZIP_MAX_MB (200: tope de «Descargar
todos (.zip)»), PLANTILLA_BASE.
"""
