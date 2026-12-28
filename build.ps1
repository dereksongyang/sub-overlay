# Builds dist\SubOverlay\ (SubOverlay.exe + lib\) and dist\SubOverlay.zip. No installer.
# Downloads everything it needs: uv, Python 3.12, packages (OCR models are inside the rapidocr package).
# Nothing is installed system-wide and PATH is not changed.
param([string]$Out = "$PSScriptRoot\dist")
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) {
    $uv = "$PSScriptRoot\.tools\uv.exe"
    if (-not (Test-Path $uv)) {
        New-Item -ItemType Directory -Force "$PSScriptRoot\.tools" | Out-Null
        $zip = "$PSScriptRoot\.tools\uv.zip"
        Invoke-WebRequest 'https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip' -OutFile $zip
        Expand-Archive $zip "$PSScriptRoot\.tools" -Force
        Remove-Item $zip
    }
}

& $uv sync --frozen --project $PSScriptRoot
if ($LASTEXITCODE) { throw 'dependency download failed' }
& $uv run --frozen --project $PSScriptRoot pyinstaller "$PSScriptRoot\SubOverlay.spec" --noconfirm --log-level WARN `
    --distpath $Out --workpath "$env:TEMP\sub-overlay-build"
if ($LASTEXITCODE) { throw 'PyInstaller failed' }
& "$env:SystemRoot\System32\tar.exe" -a -c -f "$Out\SubOverlay.zip" -C $Out --exclude settings.json --exclude selftest.txt SubOverlay
if ($LASTEXITCODE) { throw 'zip failed' }
Get-Item "$Out\SubOverlay.zip" | Select-Object FullName, Length
