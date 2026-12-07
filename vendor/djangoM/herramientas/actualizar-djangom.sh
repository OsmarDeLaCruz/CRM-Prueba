#!/usr/bin/env bash
# Uso: herramientas/actualizar-djangom.sh <ruta-del-crm> <etiqueta-nueva>
#
# Sube la etiqueta de djangom que fija un CRM y arma el informe de lo que cambia.
# Existe porque cada CRM fija djangom por etiqueta de git y copia una vez las
# plantillas de despliegue (Dockerfile, entrypoint.sh, .env.example): subir la
# etiqueta no actualiza esas copias ni avisa de migraciones o ajustes nuevos,
# y esa omision es lo que se pierde en cada actualizacion hecha a mano.
#
# Cambia solo pyproject.toml y uv.lock del CRM. No hace commit, no migra, no
# despliega y no lee .env ni archivos de secretos.
set -eu

uso() { echo "Uso: $0 <ruta-del-crm> <etiqueta-nueva>" >&2; exit 2; }
falla() { echo "error: $*" >&2; exit 1; }

[ $# -eq 2 ] || uso
crm=$(cd "$1" 2>/dev/null && pwd) || falla "no existe la ruta $1"
nueva=$2
dj=$(cd "$(dirname "$0")/.." && pwd)
nombre=$(basename "$crm")

# 1. Validaciones
git -C "$crm" rev-parse --is-inside-work-tree >/dev/null 2>&1 || falla "$crm no es un repo git"
[ -z "$(git -C "$crm" status --porcelain)" ] || falla "$nombre tiene cambios sin commit: deja el árbol limpio o trabaja en un worktree"
git -C "$dj" fetch --tags --quiet 2>/dev/null || echo "aviso: no se pudo hacer fetch de etiquetas, se usan las locales" >&2
git -C "$dj" rev-parse -q --verify "refs/tags/$nueva^{commit}" >/dev/null || falla "la etiqueta $nueva no existe en el repo de djangoM ($dj)"

# 2. Etiqueta actual. Dos formas: rev = "vX" en [tool.uv.sources] o ...djangoM@vX (PEP 508).
py="$crm/pyproject.toml"
[ -f "$py" ] || falla "$nombre no tiene pyproject.toml"
re_rev='^[[:space:]]*djangom[[:space:]]*=.*rev[[:space:]]*=[[:space:]]*"[^"]+"'
re_pep='djangom(\[[^]]*\])?[[:space:]]*@[[:space:]]*git\+[^"@ ]*djangoM(\.git)?@[^"[:space:]]+'
if grep -Eq "$re_rev" "$py"; then
  forma=rev
  vieja=$(grep -E "$re_rev" "$py" | head -n1 | sed -E 's/.*rev[[:space:]]*=[[:space:]]*"([^"]+)".*/\1/')
elif grep -Eq "$re_pep" "$py"; then
  forma=pep
  vieja=$(grep -Eo "$re_pep" "$py" | head -n1 | sed -E 's/.*@//')
else
  falla "$nombre no depende de djangom"
fi
if [ "$vieja" = "$nueva" ]; then
  echo "$nombre ya está en $nueva, nada que hacer"
  exit 0
fi
git -C "$dj" rev-parse -q --verify "refs/tags/$vieja^{commit}" >/dev/null || falla "la etiqueta actual $vieja no existe en el repo de djangoM: no se puede comparar"

# 3. Reemplazo de esa sola ocurrencia (solo en la línea de djangom) y relock
cp "$py" "$py.bak-djangom"
trap 'rm -f "$py.bak-djangom"' EXIT
if [ "$forma" = rev ]; then
  sed -E "/$re_rev/ s/(rev[[:space:]]*=[[:space:]]*\")[^\"]+\"/\1$nueva\"/" "$py.bak-djangom" > "$py"
else
  sed -E "/$re_pep/ s/(djangoM(\.git)?@)[^\"[:space:]]+/\1$nueva/" "$py.bak-djangom" > "$py"
fi
if ! (cd "$crm" && uv lock --upgrade-package djangom); then
  cp "$py.bak-djangom" "$py"
  git -C "$crm" checkout -- uv.lock 2>/dev/null || true
  falla "uv lock falló; pyproject.toml restaurado"
fi

# 4. Informe
c_vieja=$(git -C "$dj" rev-parse --short "$vieja^{commit}")
c_nueva=$(git -C "$dj" rev-parse --short "$nueva^{commit}")
echo
echo "== $nombre: djangom $vieja ($c_vieja) -> $nueva ($c_nueva) =="

echo
echo "== CHANGELOG entre $vieja y $nueva =="
# Secciones "## X.Y.Z" con vieja < X.Y.Z <= nueva, leídas del CHANGELOG de la etiqueta nueva.
vv=${vieja#v}; vn=${nueva#v}
secciones=$(git -C "$dj" show "$nueva:CHANGELOG.md" 2>/dev/null | awk -v vv="$vv" -v vn="$vn" '
  function mayor(a, b,   i, x, y, pa, pb, na, nb) {
    na = split(a, pa, "."); nb = split(b, pb, ".")
    for (i = 1; i <= 3; i++) { x = pa[i] + 0; y = pb[i] + 0; if (x != y) return x > y }
    return 0
  }
  /^## / {
    en = 0
    if (match($0, /[0-9]+\.[0-9]+\.[0-9]+/)) {
      v = substr($0, RSTART, RLENGTH)
      if (mayor(v, vv) && !mayor(v, vn)) en = 1
    }
  }
  en { print }')
if [ -n "$secciones" ]; then
  printf '%s\n' "$secciones"
else
  echo "(no se pudieron aislar secciones; git log)"
  git -C "$dj" log --oneline "$vieja..$nueva"
fi

echo
echo "== Plantillas de despliegue: git diff $vieja $nueva =="
echo "AVISO: estos cambios se pasan a mano a los archivos que el CRM copió; no se actualizan solos."
copias=""
for f in Dockerfile entrypoint.sh .env.example env.ejemplo; do
  [ -e "$crm/$f" ] && copias="$copias $f"
done
echo "Copias en la raíz de $nombre:${copias:- (ninguna)}"
plant=src/djangom/despliegue/plantillas/
if [ -z "$(git -C "$dj" diff "$vieja" "$nueva" -- $plant)" ]; then
  echo "(sin cambios en las plantillas)"
else
  git -C "$dj" diff "$vieja" "$nueva" -- $plant
fi

echo
echo "== Migraciones nuevas =="
# Módulos de djangom que el CRM lista en sus settings ("djangom.<modulo>")
mods=$(git -C "$crm" ls-files '*settings*.py' | while read -r s; do cat "$crm/$s"; done 2>/dev/null \
  | grep -Eo '["'"'"']djangom\.[a-z_0-9]+' | sed -E 's/.*djangom\.//' | sort -u || true)
nuevas=$(git -C "$dj" diff --name-only --diff-filter=A "$vieja" "$nueva" -- 'src/djangom/*/migrations/*.py' | grep -v '__init__' || true)
if [ -n "$mods" ] && [ -n "$nuevas" ]; then
  filtro=$(echo "$mods" | paste -sd'|' -)
  nuevas=$(echo "$nuevas" | grep -E "^src/djangom/($filtro)/" || true)
  echo "(filtradas a los módulos de INSTALLED_APPS de $nombre: $(echo "$mods" | paste -sd' ' -))"
elif [ -z "$mods" ]; then
  echo "(no se detectaron módulos djangom en los settings: se listan todas)"
fi
if [ -n "$nuevas" ]; then
  echo "$nuevas"
  echo "AVISO: respalda la base antes de migrar (regla de Chamba: respaldo cifrado en Drive)."
else
  echo "(ninguna)"
fi

echo
echo "== Ajustes nuevos o cambiados en env.ejemplo =="
anadidas=$(git -C "$dj" diff -U0 "$vieja" "$nueva" -- "${plant}env.ejemplo" | grep -E '^\+' | grep -v '^+++' || true)
if [ -n "$anadidas" ]; then echo "$anadidas"; else echo "(ninguno)"; fi

echo
echo "== Migraciones del CRM contra la etiqueta nueva =="
# Si el CRM tiene modelos que heredan o apuntan a los de djangom, la etiqueta nueva puede dejarle una migración
# pendiente o un conflicto de hojas; se ve aquí y no al desplegar. No escribe nada: --check --dry-run y --plan.
if [ -f "$crm/manage.py" ]; then
  if (cd "$crm" && uv run python manage.py makemigrations --check --dry-run >/dev/null 2>&1); then
    echo "makemigrations: sin pendientes"
  else
    echo "AVISO: makemigrations --check falla en $nombre: genera la migración del CRM antes de desplegar."
    (cd "$crm" && uv run python manage.py makemigrations --check --dry-run 2>&1 | tail -n 15) || true
  fi
  if plan=$(cd "$crm" && uv run python manage.py migrate --plan 2>&1); then
    printf '%s\n' "$plan" | tail -n 20
  else
    printf '%s\n' "$plan" | tail -n 5
    echo "AVISO: migrate --plan falló (¿base local sin levantar?); corre 'manage.py migrate --plan' antes de migrar."
  fi
else
  echo "(sin manage.py en la raíz de $nombre: córrelo a mano en su carpeta)"
fi

# 5. Lo que queda a mano
cat <<FIN

== Pasos a mano ==
1. Revisar 'git diff' en $crm (pyproject.toml y uv.lock).
2. Pasar a mano los cambios de plantillas y los ajustes nuevos a los archivos copiados del CRM.
3. Respaldar la base y migrar en local (manage.py migrate).
4. Correr las pruebas del CRM.
5. Commit.
FIN
