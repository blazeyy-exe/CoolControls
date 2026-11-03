param(
    [string]$Python = "py -3.8"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

Push-Location $ProjectRoot
try {
    if (-not (Test-Path $VenvPython)) {
        # Invoke the Windows Python launcher (or a caller-supplied interpreter).
        if ($Python -eq "py -3.8") {
            & py -3.8 -c "import sys; assert sys.version_info[:2] == (3, 8), sys.version; print(sys.version)"
            if ($LASTEXITCODE -ne 0) {
                throw "Python 3.8 x64 is required. Install Python 3.8 x64, then rerun this script."
            }
            & py -3.8 -m venv .venv
        } else {
            & $Python -c "import sys; assert sys.version_info[:2] == (3, 8), sys.version; print(sys.version)"
            if ($LASTEXITCODE -ne 0) { throw "The selected interpreter must be Python 3.8." }
            & $Python -m venv .venv
        }
        if ($LASTEXITCODE -ne 0) { throw "Could not create the project virtual environment." }
    }

    & $VenvPython -m pip install --upgrade "pip<25.1"
    if ($LASTEXITCODE -ne 0) { throw "Could not prepare pip in .venv." }
    & $VenvPython -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed; see pip output above." }
    Write-Host "Spatial runtime installed in $VenvPython"
    Write-Host "Next run: .\.venv\Scripts\python.exe .\scripts\diagnose_spatial_runtime.py"
} finally {
    Pop-Location
}
