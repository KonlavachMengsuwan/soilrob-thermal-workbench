# Optional download from the official Windows ExifTool distribution.
$ErrorActionPreference = 'Stop'
$root = Join-Path $PSScriptRoot '.tools'
$dest = Join-Path $root 'exiftool-13.68_64'
if (Test-Path -LiteralPath $dest) {
    $exe = Join-Path $dest 'exiftool.exe'
    if (Test-Path -LiteralPath $exe -PathType Leaf) { & $exe -ver; exit $LASTEXITCODE }
    throw 'An incomplete folder already exists. Choose a separate ExifTool installation in the workbench.'
}
New-Item $root -ItemType Directory -Force | Out-Null
$stage = Join-Path $root ([guid]::NewGuid().ToString())
New-Item $stage -ItemType Directory | Out-Null
$zip = Join-Path $stage 'distribution.zip'
$url = 'https://downloads.sourceforge.net/project/exiftool/exiftool-13.68_64.zip'
if (Get-Command curl.exe -ErrorAction SilentlyContinue) {
    & curl.exe --fail --location --silent --show-error --retry 2 --max-time 120 $url --output $zip
    if ($LASTEXITCODE -ne 0) { throw 'Could not download ExifTool from SourceForge.' }
} else {
    Invoke-WebRequest -UseBasicParsing -UserAgent 'curl/8.0' -Uri $url -OutFile $zip
}
if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne '5a8826d52ecbf52147ad97326b00b35e00168b83fa068931f11be3984295b7bf') {
    throw 'Archive hash differs from the ExifTool 13.68 release checksum.'
}
Expand-Archive -LiteralPath $zip -DestinationPath $stage
$extracted = Join-Path $stage 'exiftool-13.68_64'
Rename-Item -LiteralPath (Join-Path $extracted 'exiftool(-k).exe') -NewName 'exiftool.exe'
Move-Item -LiteralPath $extracted -Destination $dest
Remove-Item -LiteralPath $zip
Remove-Item -LiteralPath $stage
& (Join-Path $dest 'exiftool.exe') -ver
