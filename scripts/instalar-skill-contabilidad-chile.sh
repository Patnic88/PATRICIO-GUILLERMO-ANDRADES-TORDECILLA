#!/usr/bin/env bash
# Instala el skill "contabilidad-chile-automatizada" para Claude Code en este
# computador (macOS o Linux), en ~/.claude/skills/, disponible en todos los proyectos.
#
# USO (desde el repositorio clonado):
#   bash scripts/instalar-skill-contabilidad-chile.sh
#
# Volver a ejecutarlo actualiza la instalación. No borra nada fuera de la carpeta
# del propio skill.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NOMBRE="contabilidad-chile-automatizada"
ORIGEN="$REPO_ROOT/.claude/skills/$NOMBRE"
DESTINO="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/$NOMBRE"

[ -f "$ORIGEN/SKILL.md" ] || { echo "No existe $ORIGEN/SKILL.md" >&2; exit 1; }

PY="$(command -v python3 || command -v python || true)"
[ -n "$PY" ] || { echo "Falta Python 3.9 o superior (https://www.python.org/downloads/)" >&2; exit 1; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
cp -R "$ORIGEN" "$TMP/$NOMBRE"
find "$TMP/$NOMBRE" -name '__pycache__' -type d -prune -exec rm -rf {} +

mkdir -p "$(dirname "$DESTINO")"
rm -rf "$DESTINO"
mv "$TMP/$NOMBRE" "$DESTINO"

echo "→ Verificando la instalación con las pruebas del skill"
(cd "$DESTINO" && "$PY" -m unittest discover -s tests -q)
find "$DESTINO" -name '__pycache__' -type d -prune -exec rm -rf {} +
echo "✅ Instalado en $DESTINO"
