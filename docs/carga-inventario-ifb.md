# Carga del inventario de IFB

Pasos para quitar los productos incoherentes del catálogo y cargar las existencias reales de IFB (tarea 22 de los cambios del 30 de noviembre).
Hacerlo primero en una copia de la base y después en producción, con respaldo a mano.

1. **Respaldo** de la base (en Supabase, el respaldo del proyecto; en local, copiar `db.sqlite3`).
2. **Informe** de lo que se retiraría (no cambia nada):
   `uv run python manage.py limpiar_productos_prueba`
   Solo enlista los productos **incoherentes**, cada uno con su motivo: sin descripción, descripción igual a la clave, muy corta o
   sin letras, que dice «prueba/test/demo/ejemplo…», o con una clave con espacios o caracteres raros. El resto del catálogo no se toca.
   Con `--prefijo XX-` se limita a las claves que empiezan así. Revisa la lista antes de aplicar.
3. **Retirar** los incoherentes:
   `uv run python manage.py limpiar_productos_prueba --aplicar` (fuera de DEBUG, además `--confirmo`).
   - Sin historia: se borran.
   - Con kardex o documentos: se desactivan. El libro de inventario no se borra (así lo diseñó djangoM: una corrección es un
     reverso) y las cotizaciones u órdenes emitidas conservan su producto.
4. **Elegir la empresa IFB** en el selector del encabezado (la existencia inicial entra al almacén de la empresa activa).
5. **Cargar el Excel** en Configuración › Importar datos › Productos (plantilla en la misma pantalla). Columnas: Clave,
   Descripción, Existencia, Costo unitario, Moneda y Línea/marca. Una fila con existencia sin costo se rechaza. Se puede
   simular antes de aplicar.
6. Revisar en Inventario que las existencias quedaron en el almacén de IFB y que COEBSA y CDM no cambiaron.

El archivo de existencias de IFB lo entrega la empresa; sin él, solo se puede preparar y probar con datos de ejemplo.
