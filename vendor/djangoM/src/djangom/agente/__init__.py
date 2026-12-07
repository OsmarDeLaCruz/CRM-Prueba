"""Bucle de agente sobre el catálogo de acciones: lo usan el asistente del CRM y, después, el chatbot (fase G).

App de Django (`djangom.agente`, label `djangom_agente`) por su tabla de consumo. Cada acción que el usuario puede
correr por la vía en curso (`acciones.catalogo`, con su rol y el alcance de agentes) es una herramienta; cada llamada
pasa por `acciones.ejecutar`. La llave es la del cliente (`DJANGOM["ANTHROPIC_API_KEY"]`) y no sale a ninguna parte.

    from djangom import agente

    resultado = agente.correr(
        usuario, historial + [{"role": "user", "content": texto}],
        via="asistente", hilo=f"asistente:{conversacion.pk}", sistema=SISTEMA,
    )
    resultado.texto, resultado.pasos, resultado.mensajes   # respuesta, herramientas corridas, lo que va al historial
    resultado.confirmaciones                                # pasos que una persona debe aprobar

Para el chatbot (fase G), otra vía, otro alcance, su sistema, su memoria y sus herramientas:

    pasar = agente.Herramienta("pasar_a_humano", "Pasa la conversación a una persona.",
                               {"type": "object", "properties": {"motivo": {"type": "string"}},
                                "required": ["motivo"], "additionalProperties": False},
                               funcion=lambda e: asignar_a_humano(conv, e["motivo"]), termina=True)
    agente.correr(cuenta_del_bot, memoria + [{"role": "user", "content": agente.delimitar(hilo, mensaje)}],
                  via="automatizacion", hilo=f"chatbot:{conv.pk}", alcance=bot.alcance, sistema=bot.sistema,
                  herramientas_extra=(pasar,), contaminado=True,
                  topes=agente.Topes(pasos=4, usd_hilo="0.20"))

Lo que cuida (docs/plataforma.md, «Inyección de prompts»): lo que devuelve una herramienta es dato, entre etiquetas
con un código que sale de SECRET_KEY; si la acción leyó texto de terceros (su Ejecucion quedó `contaminado`, o su
nombre está en `contaminantes`), el resto de la corrida va contaminado y el alcance puede usarlo. Una acción que pide
confirmación vuelve como paso «confirmacion» con el id; cuando una persona la aprueba, `reintentar` la corre una vez.

Topes (`Topes`, ajustes AGENTE_*): llamadas al modelo por corrida, `max_tokens`, y gasto por hilo, por usuario al día
y del CRM al día (ConsumoAgente). Antes de cada llamada se compara lo gastado más el máximo que podría costar.

Otros ajustes: AGENTE_MODELO, AGENTE_MODELO_POTENTE, AGENTE_PRECIOS, AGENTE_ESFUERZO («low»), AGENTE_TIMEOUT (120 s),
AGENTE_RESULTADO_MAX (20000 caracteres por resultado), AGENTE_HERRAMIENTAS_ESTRICTAS (True).
"""

_PEREZOSOS = {
    "Herramienta": "herramientas",
    "Paso": "herramientas",
    "nombre_api": "herramientas",
    "accion_de": "herramientas",
    "ErrorDeAgente": "cliente",
    "Topes": "bucle",
    "Resultado": "bucle",
    "correr": "bucle",
    "reintentar": "bucle",
    "delimitar": "bucle",
    "gastado": "bucle",
}

__all__ = list(_PEREZOSOS)


def __getattr__(nombre: str):
    modulo = _PEREZOSOS.get(nombre)
    if modulo is None:
        raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
    from importlib import import_module

    return getattr(import_module(f".{modulo}", __name__), nombre)
