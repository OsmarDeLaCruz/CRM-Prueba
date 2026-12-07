# djangoM

Módulos de Django reciclables para los CRM y ERP de Hatch.
Un CRM nuevo los instala como dependencia; un arreglo hecho en un CRM se sube aquí.

## Instalar en un CRM

```bash
uv add "djangom @ git+https://github.com/v01c/djangoM@v0.14.0"
# con extras: "djangom[excel,pdf] @ git+..."
```

En local, para trabajar los dos repos a la vez: `uv add --editable ../djangoM`.

## Interfaz

De djangoM se usa el código, nunca la interfaz: cada CRM hace la suya a la medida de su usuario o empresa.
Detalle en [`docs/dominio.md`](docs/dominio.md#interfaz).

## Actualizar un CRM

```bash
herramientas/actualizar-djangom.sh <ruta-del-crm> <etiqueta-nueva>
```

Sube la etiqueta en el `pyproject.toml` del CRM y rehace `uv.lock`.
Imprime el CHANGELOG entre las dos versiones, el diff de las plantillas de despliegue que el CRM copió, las migraciones nuevas y los ajustes nuevos de `env.ejemplo`.
No hace commit, no migra ni despliega; el CRM debe tener el árbol limpio.

## Desarrollo

```bash
uv sync
uv run python runtests.py          # toda la suite
uv run python runtests.py tests.test_periodo
uv run ruff check .
uv run playwright install chromium  # una vez, para las pruebas en navegador
DJANGOM_NAVEGADOR=1 uv run python runtests.py   # con Chromium: barrido, recorridos y cada JS de djangoM
```

Pruebas en navegador de un CRM: `djangom.pruebas.navegador` (extra `navegador`).
El barrido se hereda dando el usuario y la siembra, y descubre las URLs del URLconf del CRM:

```python
from djangom.pruebas import navegador

class Barrido(navegador.Barrido):
    excluir = {"reportes:costos_pdf": "PDF lento"}
    def usuario(self):
        return User.objects.create_superuser("barrido", password="x")
    def sembrar(self):
        call_command("sembrar_demo")
```

Detalle (qué visita, qué hace fallar, `data-dm-listo`) en el docstring de [`navegador.py`](src/djangom/pruebas/navegador.py).

Catálogo de módulos, estado y origen de cada uno: [`PROJECT_STATUS.md`](PROJECT_STATUS.md).
Hoja de ruta y la investigación de ERPs: [`docs/hoja-de-ruta.md`](docs/hoja-de-ruta.md).
