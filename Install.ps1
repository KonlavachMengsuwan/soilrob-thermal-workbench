[CmdletBinding()]
param([string]$Python, [string]$Wheelhouse)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$venvPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
    if ($Python) {
        & $Python -m venv .venv
    } elseif (Get-Command py.exe -ErrorAction SilentlyContinue) {
        & py.exe -3.12 -m venv .venv
    } else {
        & python.exe -m venv .venv
    }
    if ($LASTEXITCODE -ne 0) { throw 'Install 64-bit Python 3.12, or pass its path using -Python.' }
}
& $venvPython -c "import struct,sys; sys.exit(0 if sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8 else 1)"
if ($LASTEXITCODE -ne 0) { throw 'This lock was tested with 64-bit Python 3.12. Choose that interpreter in a fresh project copy.' }
$pipArgs = @('-m','pip','--disable-pip-version-check','install','--only-binary=:all:','-r','requirements.lock')
if ($Wheelhouse) { $pipArgs += @('--no-index','--find-links', (Resolve-Path -LiteralPath $Wheelhouse).Path) }
& $venvPython @pipArgs
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
& $venvPython -m pip --disable-pip-version-check check
if ($LASTEXITCODE -ne 0) { throw 'Dependency consistency check failed.' }
& $venvPython -X utf8 -m soilrob diagnostics
if ($LASTEXITCODE -ne 0) { throw 'Diagnostics failed.' }
$env:QT_QPA_PLATFORM = 'offscreen'
& $venvPython -X utf8 -c "from PySide6.QtWidgets import QApplication; from soilrob.gui import Workbench; a=QApplication([]); w=Workbench(); print(w.windowTitle()); w.close()"
if ($LASTEXITCODE -ne 0) { throw 'Desktop startup check failed.' }
