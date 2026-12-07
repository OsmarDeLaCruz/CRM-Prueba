"""Flujos de prueba (tests/test_automatizaciones_f.py): se cargan al arrancar, como el flujos.py de cualquier app."""

from djangom.automatizaciones import flujo

from .models import Ficha

CUENTA = "servicio-flujo"
# La prueba de reintento lo prende para que el flujo se caiga después de crear la ficha.
FALLAR = {"despues_de_crear": False}


@flujo("pruebas.seguimiento", cuenta=CUENTA, disparador={
    "evento": "fichas.creada", "filtro": {"todas": [{"campo": "evento.salida.texto", "op": "contiene",
                                                     "valor": "flujo"}]},
})  # fmt: skip
def seguimiento(ctx):
    """Una ficha de seguimiento por cada ficha nueva que diga «flujo», ya renombrada con su id."""
    texto = ctx.variables["evento"]["salida"]["texto"]
    ctx.log(f"Viene de {texto}")
    linea = Ficha.objects.get(pk=ctx.variables["evento"]["object_id"]).linea_id
    creada = ctx.accion("fichas.crear", {"titulo": f"Seguimiento de {texto}", "linea_id": linea})
    clave_privada = "no-debe-salir-en-el-error"  # noqa: F841 - el extracto del traceback no lleva locales
    if FALLAR["despues_de_crear"]:
        raise RuntimeError("se cayó a la mitad")
    ctx.accion("fichas.renombrar", {"id": creada["id"], "titulo": f"Listo {creada['id']}"})


@flujo("pruebas.resumen_semanal", disparador={"tipo": "programado", "cron": "0 8 * * 1"}, cuenta=CUENTA)
def resumen_semanal(ctx):
    ctx.log(f"Resumen del {ctx.variables['disparo']['fecha']}")
