<#
  run_host.ps1 — start the Kernel API + ingest worker on a Windows HOST (no Docker), with
  the full open-weight OCR path enabled (tesseract-rus + table) so a freshly uploaded
  document is parsed end-to-end, not just VLM-captioned.

  Why this exists: the corpus was ingested via the Docker image (which ships
  `tesseract-ocr-rus`). A bare Windows host has the UB-Mannheim tesseract binary but no
  Russian language pack, so this script drops `rus.traineddata` into a repo-local tessdata
  dir (.ocr/tessdata, gitignored) and points TESSDATA_PREFIX at it — no admin / no writing to
  Program Files. The infra (postgres/redis/qdrant/neo4j) must already be up:

      docker compose --profile remote up -d postgres redis qdrant neo4j

  Then:  pwsh scripts/run_host.ps1     (or: powershell -File scripts\run_host.ps1)
  Logs:  backend_*.log / worker_*.log in the repo root. PIDs in backend.pid / worker.pid.
#>
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot          # repo root (kernel/)
$py   = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "venv python not found at $py — create it (uv sync) first." }

# ── locate the tesseract binary (UB-Mannheim default install) ──
$tessExe = @(
  "$env:ProgramFiles\Tesseract-OCR\tesseract.exe",
  "${env:ProgramFiles(x86)}\Tesseract-OCR\tesseract.exe",
  "$env:LOCALAPPDATA\Programs\Tesseract-OCR\tesseract.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $tessExe) {
  Write-Warning "tesseract.exe not found — install it (winget install UB-Mannheim.TesseractOCR). Uploads will fall back to VLM-only captions until then."
}

# ── ensure a repo-local tessdata with eng/osd/rus (download rus once; ~19 MB) ──
$tessdata = Join-Path $root ".ocr\tessdata"
New-Item -ItemType Directory -Force -Path $tessdata | Out-Null
if ($tessExe) {
  $srcTd = Join-Path (Split-Path $tessExe) "tessdata"
  foreach ($lang in @("eng","osd")) {
    $dst = Join-Path $tessdata "$lang.traineddata"
    if (-not (Test-Path $dst) -and (Test-Path "$srcTd\$lang.traineddata")) { Copy-Item "$srcTd\$lang.traineddata" $dst -Force }
  }
}
$rus = Join-Path $tessdata "rus.traineddata"
if (-not (Test-Path $rus)) {
  Write-Host "Downloading rus.traineddata ..."
  Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/tesseract-ocr/tessdata/raw/main/rus.traineddata" -OutFile $rus
}

# ── env the ingest worker needs to use the tesseract OCR routes ──
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONPATH       = (Join-Path $root "backend")
if ($tessExe) { $env:TESSERACT_CMD = $tessExe }
$env:TESSDATA_PREFIX  = $tessdata                 # the tessdata dir itself (this tesseract build)

# ── stop any previous host backend/worker, then start fresh (detached) ──
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -match 'uvicorn|workers.run|dramatiq' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 2

$bk = Join-Path $root "backend"
$b = Start-Process $py -ArgumentList "-m","uvicorn","app.main:app","--host","127.0.0.1","--port","8000" `
       -WorkingDirectory $bk -RedirectStandardOutput "$root\backend_out.log" -RedirectStandardError "$root\backend_err.log" -WindowStyle Hidden -PassThru
$w = Start-Process $py -ArgumentList "-m","app.workers.run" `
       -WorkingDirectory $bk -RedirectStandardOutput "$root\worker_out.log" -RedirectStandardError "$root\worker_err.log" -WindowStyle Hidden -PassThru
$b.Id | Out-File "$root\backend.pid" -Encoding ascii
$w.Id | Out-File "$root\worker.pid" -Encoding ascii

Write-Host "backend PID=$($b.Id)  worker PID=$($w.Id)"
Write-Host "OCR: TESSERACT_CMD=$($env:TESSERACT_CMD)"
Write-Host "OCR: TESSDATA_PREFIX=$($env:TESSDATA_PREFIX)"
Write-Host "UI:  http://localhost:8000/app"
