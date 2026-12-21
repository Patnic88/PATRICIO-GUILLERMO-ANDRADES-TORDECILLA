# Instala el skill "contabilidad-chile-automatizada" para Claude Code en Windows,
# en %USERPROFILE%\.claude\skills\, disponible en todos los proyectos.
#
# USO (desde el repositorio clonado, en PowerShell):
#   powershell -ExecutionPolicy Bypass -File scripts\instalar-skill-contabilidad-chile.ps1
#
# Volver a ejecutarlo actualiza la instalación. No borra nada fuera de la carpeta
# del propio skill.

$ErrorActionPreference = 'Stop'

$Nombre  = 'contabilidad-chile-automatizada'
$Raiz    = Split-Path -Parent $PSScriptRoot
$Origen  = Join-Path $Raiz ".claude\skills\$Nombre"
$Base    = if ($env:CLAUDE_CONFIG_DIR) { $env:CLAUDE_CONFIG_DIR } else { Join-Path $env:USERPROFILE '.claude' }
$Destino = Join-Path $Base "skills\$Nombre"

if (-not (Test-Path (Join-Path $Origen 'SKILL.md'))) { throw "No existe $Origen\SKILL.md" }

$Py = $null
foreach ($c in @('python', 'py', 'python3')) {
    if (Get-Command $c -ErrorAction SilentlyContinue) { $Py = $c; break }
}
if (-not $Py) { throw 'Falta Python 3.9 o superior (https://www.python.org/downloads/)' }

New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Destino) | Out-Null
if (Test-Path $Destino) { Remove-Item -Recurse -Force $Destino }
Copy-Item -Recurse -Force $Origen $Destino
Get-ChildItem -Path $Destino -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force

Write-Host '-> Verificando la instalacion con las pruebas del skill'
Push-Location $Destino
try {
    $env:PYTHONUTF8 = '1'
    & $Py -m unittest discover -s tests -q
    if ($LASTEXITCODE -ne 0) { throw 'Las pruebas del skill fallaron' }
} finally {
    Pop-Location
}
Get-ChildItem -Path $Destino -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force
Write-Host "OK: instalado en $Destino"
