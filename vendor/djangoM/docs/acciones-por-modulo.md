# Acciones por módulo: la convención

Cómo un módulo de djangoM queda manejable por un agente (fase 1 de [plataforma.md](plataforma.md)).
Salió del piloto en `actividades` (2026-10-29); el ejemplo de referencia es [`actividades/acciones.py`](../src/djangom/actividades/acciones.py) con [`tests/test_actividades_acciones.py`](../tests/test_actividades_acciones.py).

## Qué lleva cada módulo

1. `acciones.py` en el paquete del módulo: se carga solo (`autodiscover_modules("acciones")`).
2. Las vistas que escriben llaman a `acciones.ejecutar`, nunca a `servicios.py`.
3. `tests/test_<modulo>_acciones.py` con la paridad y el contrato.

## Acciones

- Una por cada función pública de `servicios.py` que una persona puede disparar, con `servicio=` para la prueba de paridad.
- Lecturas para lo que la UI deja ver: listas con los mismos filtros que la vista (periodo como mes específico, año o rango, nunca «últimos N días»; con `periodo_y_aviso` si la vista lo usa) y detalle.
- Una lectura devuelve dicts con lo que pinta la fila de la UI (`resumen()`); `detalle` agrega lo demás. Toda lista lleva tope (`limite`, máximo 200) y devuelve `total` y `ocultas`.
- Nombre `<modulo>.<verbo>` en minúsculas; es contrato público y no cambia. Un cambio incompatible de entrada sube `version`.
- `permiso`: el mismo que exige la vista equivalente, desde la misma constante del módulo (`MODULO` de `apps.py` o su ajuste).
- `efecto`: `lee`, `escribe`, `configuracion`, `destructiva` (cancelar, borrar, revertir), `dinero` (cobros, pagos, devoluciones, anticipos), `fiscal` (timbrar, cancelar CFDI).
- Con un objeto existente: `modelo=` y `pk="id"`. El ejecutor ya lo busca entre lo visible; no se repite.
- `evento=` en las que escriben, en participio: `ventas.enviada`, `pagos.cobro_registrado`.
- `externa=True` si toca algo fuera de la base (correo, archivos, PAC).
- `SIN_ACCION = {"funcion": "motivo"}` para lo público de `servicios.py` que no es acción (cálculos internos, bloques que arma una lectura), cada uno con su porqué.

## Entradas

- Heredan de `djangom.acciones.Entrada` (campo de más = error). Tipos reales: `date`, `Decimal`, `int`, `Literal` para choices.
- Las reglas del formulario que un agente se saltaría se repiten en la acción con las mismas funciones de `formularios.py` o `forms.py`.
- Escritura parcial con `model_fields_set`: el campo que no viene no cambia; `null` explícito tiene su significado.
- Un secreto (contraseña, token de un tercero) va como `pydantic.SecretStr`: la bitácora `Ejecucion` guarda la entrada, y `SecretStr` sale enmascarado.
- Usuarios por id; objetos de otro módulo como `"app.modelo:pk"` cuando la relación es genérica.

## Errores

- Regla de negocio = `ValidationError` (mejor por campo) o una excepción propia del servicio declarada en `errores=`.
- **Nunca `errores=(ValueError,)`**: un bug que lance ValueError saldría como «rechazada». Si el servicio usa ValueError como regla, se crea una subclase propia (`DatoInvalido(ValueError)` en actividades) y se lanza esa.
- La vista atrapa `ErrorDeAccion` y muestra el mismo mensaje y estado HTTP que antes: la UX no cambia y las pruebas de vistas existentes pasan sin tocarlas.

## Pruebas

- `paridad.huecos(servicios, SIN_ACCION) == []` y `paridad.escrituras_directas(<vistas*.py>, servicios) == []`.
- `CONTRATO`: efecto y permiso de cada acción del módulo, fijos en la prueba.
- Por acción: camino feliz con `via="mcp"`, `SinPermiso` del rol que no alcanza, `NoEncontrado` sobre lo ajeno si hay alcance por fila, y la regla de negocio principal.
- Lecturas: mismos resultados que la vista para un caso con datos mezclados.
- Las escrituras dejan `Ejecucion` con su vía y su `Evento`.

## Las vistas de lectura

Siguen con sus querysets.
Las lecturas de agentes quedan en `Ejecucion` (sin guardar su salida); migrar cada página vista al ejecutor llenaría la bitácora sin ganar nada.
