"""Proyectos: proyectos por contacto, paquetes de horas contratadas y registro de horas, con saldo y consumo.

Estado: en incubación (docs/dominio.md). Toma la idea y las reglas probadas de un CRM en uso (bolsa de horas por
proyecto, cada recarga es un paquete, las horas no facturables no consumen, aviso desde el 80 %) y agrega vigencia,
paquetes que se traslapan y corrección con bitácora. No factura, no lleva tarifas ni cobros: el dinero va por
`djangom.pagos`.

App de Django (`djangom.proyectos`, label `djangom_proyectos`):

    INSTALLED_APPS = [..., "djangom.permisos", "djangom.auditoria", "djangom.periodo", "djangom.exportar",
                      "djangom.acciones", "djangom.contactos", "djangom.actividades", "djangom.proyectos"]
    urlpatterns = [path("proyectos/", include("djangom.proyectos.urls")), ...]

    from djangom.proyectos import consultas, servicios
    proyecto = servicios.crear_proyecto(usuario, contacto, "Rediseño", responsable=usuario)
    servicios.crear_paquete(proyecto, usuario, horas=Decimal("40"), inicio=hoy, vence=fin)
    servicios.registrar_horas(proyecto, usuario, fecha=hoy, horas=Decimal("1.50"), descripcion="Junta")
    consultas.saldo_de(proyecto).disponibles        # la cuenta vive en saldos.calcular, y solo ahí
    consultas.horas_por(qs, "persona")              # también "proyecto" y "mes"

Saldo: las reglas de vigencia, exceso y traslape están en `saldos.calcular`. Las horas no se borran: se corrigen o
anulan con motivo y queda en `djangom.auditoria`.

Reporte semanal al cliente (`reporte.reporte_semanal`): las horas facturables de la semana anterior (lunes a domingo
en la zona del proyecto), por día y persona, y el saldo al domingo; solo horas, sin dinero. Lo recibe
`Proyecto.correo_reporte` (o el correo del contacto) de los proyectos con `reporte_semanal`. El comando diario
`python manage.py reporte_semanal` lo manda; cada envío es una fila `EnvioReporte` única por proyecto y semana que se
aparta antes de mandar, así que correrlo a diario no duplica y lo que falló sale en la siguiente corrida.

Evento para automatizaciones: `proyectos.paquete_por_agotarse`, una vez cada vez que un proyecto cruza el umbral, en la
misma transacción que lo causó. Como el tiempo también agota (un paquete vence), una regla programada puede correr la
acción `proyectos.revisar_avisos`.

Tareas de un proyecto: `djangom.actividades` colgada del proyecto (`objeto="djangom_proyectos.proyecto:<pk>"`).

Permisos, módulo «proyectos»: ver (lo suyo), editar (registrar y corregir sus horas, dar de alta proyectos, cambiar los
que tiene a cargo) y administrar (ver todo, paquetes, cambiar cualquier proyecto). Quien no administra ve los proyectos
de los que es responsable, miembro o donde tiene horas; y sus horas, más las de los proyectos a su cargo.

Ajustes (`DJANGOM`):
- PROYECTOS_NOMBRE: el nombre del módulo en el menú y en la ficha de contacto («Proyectos»).
- PROYECTOS_ESTADOS: [(valor, etiqueta), …]; por defecto abierto y cerrado. El primero es el inicial.
- PROYECTOS_ESTADOS_CERRADOS: los que ya no aceptan horas (["cerrado"]).
- PROYECTOS_AVISO_DESDE: porcentaje consumido desde el que avisa (80).
- PROYECTOS_ALCANCE_POR_PERSONA: False para que todo rol con el módulo vea todos los proyectos y todas las horas (True).
- PROYECTOS_SECCION_CONTACTO: False para no colgar la sección de la ficha de contacto (True).
- PROYECTOS_POR_PAGINA: filas por página de los listados (50).
- PROYECTOS_ZONA: zona horaria (IANA) que decide dónde empieza la semana del reporte; por defecto TIME_ZONE.
- PROYECTOS_REPORTE_APARTADO_VENCE_MIN: minutos tras los que un envío «apartado» se toma por huérfano y se reintenta
  (30); debe pasar de sobra EMAIL_TIMEOUT.
- PROYECTOS_REPORTE_FIRMA: la línea con la que cierra el correo del reporte ("").
- PLANTILLA_BASE: el marco de las páginas.
"""

_API = ("EnvioReporte", "PaqueteHoras", "Proyecto", "RegistroHoras")

__all__ = list(_API)


def __getattr__(nombre: str):
    if nombre in _API:
        from . import models

        return getattr(models, nombre)
    raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
