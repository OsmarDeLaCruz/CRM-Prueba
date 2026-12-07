"""Firma autógrafa en pantalla sobre cualquier registro, con evidencia verificable y QR en el PDF.

Estado: nuevo, en incubación (docs/dominio.md), sin proyecto de origen. Primer consumidor previsto: el cierre de un
servicio en campo, donde firman desde el celular quien recibe y quien atendió. Los roles los pone el CRM.

App de Django (`djangom.firmas`, label `djangom_firmas`). Depende de djangom.permisos, djangom.acciones y djangom.web.

    INSTALLED_APPS = [..., "django.contrib.contenttypes", "djangom.permisos", "djangom.acciones", "djangom.firmas"]
    urlpatterns = [..., path("firmas/", include("djangom.firmas.urls"))]
    DJANGOM = {
        "FIRMAS_MODELOS": ["crm.servicio"],
        "FIRMAS_ROLES": {"cliente": "Cliente", "tecnico": "Técnico"},
        "FIRMAS_CONTENIDO": "crm.firmas.contenido_servicio",     # opcional: objeto -> str | bytes
        "FIRMAS_URL_BASE": "https://crm.ejemplo.com",            # para el QR del PDF
    }

    # La pantalla reciclable: /firmas/de/<ct>/<pk>/?rol=cliente (vistas.url_de(servicio, "cliente")).
    # O el campo en un formulario propio, que se envía como cualquier otro (y en cola sin conexión):
    from djangom.firmas.forms import CampoFirma
    firma = CampoFirma(label="Firma del cliente")              # {% load djangom_firmas %}{% firma_campo form.firma %}
    acciones.ejecutar("firmas.firmar", request.user, {"objeto": servicios.ref_de(servicio), "rol": "cliente",
                      "nombre": nombre, "trazo": request.POST["firma"], "ip": ip_cliente(request),
                      "user_agent": request.headers.get("User-Agent", "")})
    {% firma_pdf firma %}                                       # en la plantilla del PDF (WeasyPrint)

Modelo `Firma` (inmutable: no se edita ni se borra): dueño por GenericFK con object_id de texto, rol, nombre escrito,
trazo vectorial (trazo.py: puntos x, y de 0 a 1 y t en ms), hora del teléfono (`capturada_en`) y del servidor
(`recibida_en`), ubicación opcional, user agent, IP, quién capturó, `sha256` del contenido firmable y `token`. Firmar
otra vez en el mismo rol crea otra fila con `reemplaza`; la anterior queda intacta.

Qué prueba cada dato. La huella `sha256` es la del contenido en el momento en que el servidor **recibe** la firma, no
cuando se dibujó: con la cola sin señal (djangom.sinconexion) puede llegar horas después, y si el registro cambió en
medio, la huella es la del registro ya cambiado. Por eso quedan las dos horas, `capturada_en` y `recibida_en`.
`capturada_en` y la ubicación los da el teléfono y no prueban nada por sí solos: un cliente puede mandar la hora y el
lugar que quiera; la única hora del servidor es `recibida_en`.

Contenido firmable: lo da FIRMAS_CONTENIDO; sin él, `servicios.representacion`: JSON canónico con el modelo, la llave y
cada campo concreto del registro (fechas con hora en UTC, decimales como texto, sin los `auto_now`). Las partidas u
otros registros relacionados no entran: el CRM que los quiera cubiertos da su función.

Seguridad: el servidor valida tamaño, trazos, puntos, tipos y rangos del trazo, y dibuja él el SVG (nunca se acepta una
imagen del cliente). Permisos como djangom.adjuntos: módulo «firmas» (ver: consultar y verificar; editar: firmar), el
mismo nivel en el módulo del modelo dueño y el registro visible; lo ajeno es 404. `firmas.firmar` es solo de personas.
La verificación pública (`firmas/verificar/<token>/`) no pide sesión, solo dice rol, nombre, fecha, si el contenido
coincide (o que el documento ya no está disponible) y si la firma fue reemplazada, y tiene tope por IP; el token es de
256 bits. El tope cuenta en la caché por la IP de `djangom.web.seguridad.ip_cliente`: detrás de un proxy exige
WEB_PROXIES_DE_CONFIANZA (o TRUST_X_FORWARDED_FOR) bien puesto, y con varios workers una caché compartida (no LocMem);
si no, todos llegan con la IP del proxy y uno solo agota el tope para todos. El check `djangom_firmas.W001` avisa de
la caché por proceso con DEBUG=False. La acción `firmas.verificar` sobre un registro borrado da `coincide` null y solo
lo que dice la página pública.

Concurrencia: dos firmas a la vez en el mismo rol se ordenan con `select_for_update` sobre el registro. En Postgres la
segunda espera y reemplaza a la primera (probado en tests/test_firmas.py, CarreraTests). En SQLite no hay candado de
fila y lo cierra la base: `reemplaza` es único y la restricción `dm_firmas_primera_por_rol` deja una sola firma por
registro y rol sin `reemplaza`; la que choca relee la vigente y reintenta una vez, y si vuelve a chocar responde
ValidationError «concurrente» (CarreraSinCandadoTests).

Cuándo se puede firmar: FIRMAS_PUEDE_FIRMAR (función o ruta punteada, `(usuario, objeto, rol) -> bool`; sin él,
siempre). Se aplica en `servicios.firmar`, bajo el candado y con el registro releído, así que cubre la vista, la acción y
cualquier otra entrada; la vista además oculta el formulario y dice «Este registro ya no admite firmas.». El rechazo es
ValidationError (código «no_admite»): 422 en la vista y ErrorDeAccion en la acción, nunca 500. Un servicio cerrado:

    # crm/firmas.py
    def puede_firmar(usuario, servicio, rol):
        return servicio.estado != "cerrado"          # ni firma nueva ni reemplazo de una ya puesta
    DJANGOM = {..., "FIRMAS_PUEDE_FIRMAR": "crm.firmas.puede_firmar"}

Valor legal: firma electrónica simple con evidencia (quién, cuándo, desde dónde y sobre qué contenido, con huella
verificable). No es firma electrónica avanzada ni constancia de conservación NOM-151 de un prestador de servicios de
certificación (PSC); eso queda fuera y se podría montar encima, mandando la huella `sha256` a un PSC al firmar.

Ajustes (`DJANGOM`): FIRMAS_MODELOS (vacío: ninguno), FIRMAS_ROLES ({clave: etiqueta} o lista), FIRMAS_CONTENIDO,
FIRMAS_UBICACION (False: el widget no pide ubicación y el servidor la descarta), FIRMAS_URL_BASE, FIRMAS_VERIFICAR_POR_MINUTO
(30 por IP), FIRMAS_MODULO («firmas»), FIRMAS_MODULO_POR_MODELO, FIRMAS_NOMBRE, FIRMAS_REGISTRAR_MODULO (True), FIRMAS_PUEDE_FIRMAR,
FIRMAS_MAX_KB (128), FIRMAS_MAX_PUNTOS (4000), FIRMAS_MAX_TRAZOS (100), FIRMAS_MIN_PUNTOS (5), PLANTILLA_BASE.
El QR pide el extra «firmas» (segno); sin él el PDF sale sin QR.
"""
