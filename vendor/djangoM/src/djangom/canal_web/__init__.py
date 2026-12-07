"""Widget de chat embebible en un sitio ajeno, sobre `djangom.bandeja`. Estado: en incubación, sin proyecto de origen.

App de Django (`djangom.canal_web`, label `djangom_canal_web`); contrato en docs/plataforma.md (fila `canal_web`).

    INSTALLED_APPS += ["djangom.bandeja", "djangom.canal_web"]
    path("canal-web/", include("djangom.canal_web.urls"))

    acciones.ejecutar("bandeja.crear_bandeja", jefe, {"nombre": "Sitio", "canal": "web"})
    acciones.ejecutar("canal_web.configurar", jefe, {"id": pk, "origenes": ["https://www.ejemplo.com"]})
    acciones.ejecutar("canal_web.configuracion", jefe, {"id": pk}).salida["fragmento"]    # lo que se pega en el sitio

Superficie pública y anónima. Lo que la sostiene, en el orden en que se revisa en cada petición (`api.py`):

- Bandeja activa de este canal (404) y `Origin` en su lista exacta, sin comodines (403, sin encabezados CORS). `Origin`
  ausente o `null` también se rechaza. Un cliente fuera del navegador puede inventarlo: por eso no es lo único.
- Topes por IP y, ya verificada la ficha, por ficha (429). La IP sale de `djangom.web.seguridad.ip_cliente`.
- Ficha firmada de vida limitada, solo en `Authorization: Bearer` (401): dice bandeja y visitante, y de ahí sale la
  conversación. Ninguna ruta recibe un id de conversación, así que no hay forma de pedir la de otro.
- La lectura pública es una lista de permitidos (`publico.visibles`): nunca notas, sistema ni salientes fallidos.

El correo del visitante es lo que él dice: vive en `VisitanteWeb.correo_declarado`, nunca en `IdentidadDeCanal.correo`,
y no pasa por `entrada.empatar`. Ligarlo a un contacto es decisión de una persona (`bandeja.ligar_contacto`). Por el
webhook genérico no entra nada (`CanalWeb.verificar_webhook`), y no se baja ninguna URL: el archivo sube aquí mismo.

Actualización por sondeo, no SSE: una conexión abierta por cada visitante anónimo ocupa un worker, y EventSource
obligaría a poner la ficha en la URL, donde acaba en bitácoras.

shortcut: el mismo origen del CRM no se admite: un GET del mismo origen no manda `Origin`. Cuando un CRM lo pida, aceptar
`Sec-Fetch-Site: same-origin`.
shortcut: la ficha vive en localStorage del sitio, que su propio JS puede leer; por eso caduca y se puede revocar. Si
hace falta aislarla del sitio, servir el widget en un iframe.

Ajustes en DJANGOM: CANAL_WEB_TOKEN_HORAS (168), CANAL_WEB_MAX_CARACTERES (4000), CANAL_WEB_MAX_CUERPO_KB (64),
CANAL_WEB_ADJUNTO_MAX_MB (5), CANAL_WEB_EXTENSIONES (pdf e imágenes), CANAL_WEB_SONDEO_SEGUNDOS (4), CANAL_WEB_TOPES
(por minuto; se mezcla con `seguridad.TOPES`), CANAL_WEB_URL_BASE (para armar el fragmento). Los topes usan la caché por
defecto: en producción tiene que ser compartida entre workers (verificar_produccion avisa); si la caché falla se
responde 503, no se deja pasar. Subir archivos se enciende por bandeja con `canal_web.configurar`; el CRM agrega
"djangom_bandeja.mensaje" a ADJUNTOS_MODELOS para que sus agentes los vean.

En el sitio, atributos del `<script>`, todos opcionales salvo `data-api`: `data-titulo`, `data-bienvenida`,
`data-texto-boton`, `data-texto-enviar`, `data-texto-mensaje`, `data-texto-cerrar`, `data-texto-archivo`,
`data-texto-correo`, `data-texto-error`, `data-texto-no-disponible`, `data-pide-correo`, `data-posicion="izquierda"`,
`data-color` y `data-color-texto`.
"""
