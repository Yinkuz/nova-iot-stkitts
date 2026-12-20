<#
  NOVA quick install (Windows).

  Installs NOVA's Python dependencies, then downloads and runs the latest
  NOVA installer from this repository's GitHub Releases.

  Usage (from the repo folder):
      powershell -ExecutionPolicy Bypass -File scripts\quick-install.ps1
  Options:
      -SkipApp       only install the Python dependencies
      -SkipBrowser   skip the Playwright Chromium download (~150 MB)
#>
param([switch]$SkipApp, [switch]$SkipBrowser)

$ErrorActionPreference = 'Stop'
$Repo = 'Yinkuz/nova-iot-stkitts'

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }

# 1. Python ------------------------------------------------------------------
Step 'Checking Python 3.8+'
$py = (Get-Command python -ErrorAction SilentlyContinue)
if (-not $py) {
    Write-Host 'Python not found. Install it from https://www.python.org/downloads/ (tick "Add to PATH"), then re-run.' -ForegroundColor Yellow
    exit 1
}
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)"
if ($LASTEXITCODE -ne 0) { Write-Host 'Python 3.8 or newer is required.' -ForegroundColor Yellow; exit 1 }

# 2. Python packages ---------------------------------------------------------
Step 'Installing NOVA bridge packages'
$req = Join-Path $PSScriptRoot '..\iot-sk-coder\desktop\bridge\requirements.txt'
if (Test-Path $req) {
    python -m pip install --upgrade --quiet -r $req
} else {
    python -m pip install --upgrade --quiet openai rich questionary ddgs beautifulsoup4 python-docx openpyxl fpdf2 pillow uiautomation
}
if ($LASTEXITCODE -ne 0) { Write-Host 'pip install failed - see the messages above.' -ForegroundColor Red; exit 1 }

if (-not $SkipBrowser) {
    Step 'Installing Playwright + Chromium (self-verification tools)'
    python -m pip install --quiet playwright
    python -m playwright install chromium
}

# 3. NOVA app ----------------------------------------------------------------
if ($SkipApp) { Step 'Done (app download skipped).'; exit 0 }

Step 'Downloading the latest NOVA installer'
$gh = Get-Command gh -ErrorAction SilentlyContinue
if (-not $gh) {
    Write-Host "GitHub CLI not found. Download 'NOVA Setup x.y.z.exe' from https://github.com/$Repo/releases and run it." -ForegroundColor Yellow
    exit 0
}
$dest = Join-Path $env:TEMP 'nova-install'
New-Item -ItemType Directory -Force $dest | Out-Null
Get-ChildItem $dest -Filter '*.exe' -ErrorAction SilentlyContinue | Remove-Item -Force
gh release download --repo $Repo --pattern '*.exe' --dir $dest --clobber
if ($LASTEXITCODE -ne 0) {
    Write-Host "Could not download the release (are you signed in with 'gh auth login' and invited to the repo?)." -ForegroundColor Yellow
    exit 1
}
$exe = Get-ChildItem $dest -Filter '*.exe' | Select-Object -First 1
Step "Running $($exe.Name)"
Start-Process -FilePath $exe.FullName -Wait

Step 'NOVA is installed. Launch it from the Start menu and enter your team access token.'
