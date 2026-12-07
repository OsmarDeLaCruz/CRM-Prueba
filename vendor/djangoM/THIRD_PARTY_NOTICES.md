# Avisos de terceros

Este paquete incluye material de terceros.
Aquí van los avisos de copyright y de permiso que exigen sus licencias.

## Íconos

Los íconos SVG de trazo de [`src/djangom/iconos/svg.py`](src/djangom/iconos/svg.py) se derivan de Feather Icons y de Lucide.
Algunos se copiaron tal cual y en otros las polilíneas se pasaron a `path` o se redondearon coordenadas.

### Feather Icons

- Origen: <https://github.com/feathericons/feather> (v4.29.2).
- Licencia: MIT.
- Uso: casi todos los íconos de `ICONOS`.

```text
The MIT License (MIT)

Copyright (c) 2013-2023 Cole Bemis

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### Lucide

- Origen: <https://github.com/lucide-icons/lucide> (`lucide-static`).
- Licencia: ISC.
- Uso: el ícono `building`.

```text
ISC License

Copyright (c) Lucide Icons and Contributors

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.
```

Un proyecto que agregue sus propios íconos con `DJANGOM["ICONOS_EXTRA"]` lleva sus avisos en su repositorio.

## SortableJS

- Origen: <https://github.com/SortableJS/Sortable> (1.15.6, el mismo archivo que usa Creativo).
- Licencia: MIT.
- Uso: [`src/djangom/tablero/static/djangom/tablero/vendor/Sortable.min.js`](src/djangom/tablero/static/djangom/tablero/vendor/Sortable.min.js), sin cambios: el arrastre de `djangom.tablero`.

```text
MIT License

Copyright (c) 2019 All contributors to Sortable

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Fuente Inter

La fuente Inter variable de [`src/djangom/ui/static/djangom/ui/fuentes/`](src/djangom/ui/static/djangom/ui/fuentes/) se copió sin cambios del release oficial.

- Origen: <https://github.com/rsms/inter/releases/tag/v4.1> (`Inter-4.1.zip`, archivos `web/InterVariable.woff2` y `web/InterVariable-Italic.woff2`).
- Licencia: SIL Open Font License 1.1, texto completo en [`fuentes/LICENSE.txt`](src/djangom/ui/static/djangom/ui/fuentes/LICENSE.txt).
- Copyright (c) 2016 The Inter Project Authors (https://github.com/rsms/inter).
- Uso: `--dm-fuente` en `ui.css`; la declara `fuentes/inter.css` y la precarga `djangom/base.html`.
