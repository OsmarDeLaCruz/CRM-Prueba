"""Puentes de ventas con otros módulos de djangoM que piden una función por ruta en sus ajustes."""


def cotizacion_de(oportunidad, usuario):
    """Borrador de cotización para el cliente de una oportunidad de djangom.embudo.

    Se configura con `DJANGOM["EMBUDO_CREAR_DOCUMENTO"] = "djangom.ventas.integraciones.cotizacion_de"`. Va sin
    partidas: el monto de la oportunidad es una estimación, no un precio, y las partidas las captura el vendedor.

    La crea `ventas.crear` por el ejecutor, no `guardar_borrador`: así pide `ventas.editar` (con solo
    `embudo.editar` se creaba una cotización), el alcance de agentes, el formulario de la captura (cliente activo,
    marcado como cliente y visible) y deja su Ejecucion. Su ErrorDeAccion sube tal cual: el ejecutor del embudo lo
    anota con su resultado (un SinPermiso queda «negada») y revierte la oportunidad junto con lo demás.
    """
    from djangom import acciones

    datos = {"cliente": oportunidad.contacto_id, "notas_internas": f"De la oportunidad «{oportunidad.titulo}»."}
    if oportunidad.responsable_id:
        datos["vendedor"] = oportunidad.responsable_id
    return acciones.ejecutar("ventas.crear", usuario, datos).valor
