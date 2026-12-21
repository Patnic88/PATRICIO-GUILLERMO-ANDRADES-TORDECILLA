#!/usr/bin/env bash
# Arma el skill descargable "contabilidad-chile-automatizada".
#
# USO:
#   bash scripts/empaquetar-skill-contabilidad-chile.sh [carpeta-destino]
#
# Genera <carpeta-destino>/contabilidad-chile-automatizada.zip (por defecto dist/).
# Para instalarlo en claude.ai o en la app de escritorio:
#   Configuración → Capacidades → Skills → subir el .zip.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NOMBRE="contabilidad-chile-automatizada"
ORIGEN="$REPO_ROOT/.claude/skills/$NOMBRE"
DESTINO="${1:-$REPO_ROOT/dist}"
mkdir -p "$DESTINO"
DESTINO="$(cd "$DESTINO" && pwd)"
ZIP="$DESTINO/$NOMBRE.zip"

[ -f "$ORIGEN/SKILL.md" ] || { echo "No existe $ORIGEN/SKILL.md" >&2; exit 1; }

rm -f "$ZIP"
(cd "$ORIGEN/.." && zip -qr -X "$ZIP" "$NOMBRE" \
  -x '*/__pycache__/*' '*.pyc' '*/.DS_Store' '*/salidas/*')
echo "✅ $ZIP"
