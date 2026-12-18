# Build-Portable-Release.ps1
# Dong goi ban Nestor-Portable Zero-dependency (khong can cai Python, Node.js, CUDA)
# Nguoi nhan chi can giai nen -> nhay dup Nestor.exe de su dung ngay.
param(
    [string]$Version = "1.0",
    [switch]$ReuseExistingDir
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$ReleaseRoot = Join-Path $Root "release"
$OutDir = Join-Path $ReleaseRoot "Nestor-$Version"
$ZipPath = Join-Path $ReleaseRoot "Nestor-Portable-v$Version.zip"

if ((-not $ReuseExistingDir) -and ((Test-Path $OutDir) -or (Test-Path $ZipPath))) {
    $stamp = Get-Date -Format "yyyyMMdd_HHmmss"
    $OutDir = Join-Path $ReleaseRoot "Nestor-$Version-$stamp"
    $ZipPath = Join-Path $ReleaseRoot "Nestor-Portable-v$Version-$stamp.zip"
}

Write-Host "=== [1/7] Tao cau truc thu muc Portable tai $OutDir ===" -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path `
    "$OutDir\resources\app\electron", `
    "$OutDir\resources\app\assets", `
    "$OutDir\runtime\python\Lib\site-packages", `
    "$OutDir\backend\app\routers", `
    "$OutDir\backend\app\services", `
    "$OutDir\backend\static", `
    "$OutDir\tools\llama", `
    "$OutDir\models\gguf", `
    "$OutDir\data\db", `
    "$OutDir\sample_data" | Out-Null

Write-Host "=== [2/7] Sao chep Electron Standalone -> Nestor.exe ===" -ForegroundColor Cyan
$ElectronDist = "$Root\desktop\node_modules\electron\dist"
if (-not (Test-Path "$ElectronDist\electron.exe")) {
    throw "Khong tim thay Electron runtime tai $ElectronDist"
}
Get-ChildItem -Path $ElectronDist | Where-Object { $_.Name -notin @("electron.exe", "resources", "dist") } | ForEach-Object {
    Copy-Item -Path $_.FullName -Destination $OutDir -Recurse -Force
}
Copy-Item -Path "$ElectronDist\electron.exe" -Destination "$OutDir\Nestor.exe" -Force
if (Test-Path "$ElectronDist\resources") {
    New-Item -ItemType Directory -Force -Path "$OutDir\resources" | Out-Null
    Get-ChildItem -Path "$ElectronDist\resources" | Where-Object { $_.Name -ne "default_app.asar" } | ForEach-Object {
        Copy-Item -Path $_.FullName -Destination "$OutDir\resources" -Recurse -Force
    }
}
Copy-Item -Path "$Root\desktop\electron\main.cjs" -Destination "$OutDir\resources\app\electron\main.cjs" -Force
Copy-Item -Path "$Root\desktop\electron\preload.cjs" -Destination "$OutDir\resources\app\electron\preload.cjs" -Force
if (Test-Path "$Root\desktop\assets\nestor.ico") {
    Copy-Item -Path "$Root\desktop\assets\nestor.ico" -Destination "$OutDir\resources\app\assets\nestor.ico" -Force
}
@"
{
  "name": "nestor-literature-assistant",
  "version": "$Version.0",
  "main": "electron/main.cjs"
}
"@ | Set-Content -Path "$OutDir\resources\app\package.json" -Encoding UTF8

Write-Host "=== [3/7] Cai dat Python 3.13.15 Embeddable doc lap ===" -ForegroundColor Cyan
$DownloadsDir = Join-Path $Root "cache\downloads"
New-Item -ItemType Directory -Force -Path $DownloadsDir | Out-Null
$PyEmbedZip = Join-Path $DownloadsDir "python-3.13.15-embed-amd64.zip"
$KrishnaPyZip = "D:\Krishna\cache\downloads\python-3.13.15-embed-amd64.zip"
if (-not (Test-Path $PyEmbedZip)) {
    if (Test-Path $KrishnaPyZip) {
        Copy-Item -Path $KrishnaPyZip -Destination $PyEmbedZip -Force
    } else {
        & curl.exe -L -f -o $PyEmbedZip "https://www.python.org/ftp/python/3.13.15/python-3.13.15-embed-amd64.zip"
    }
}
Expand-Archive -Path $PyEmbedZip -DestinationPath "$OutDir\runtime\python" -Force
@'
python313.zip
.
Lib\site-packages
..\..\backend
import site
'@ | Set-Content -Path "$OutDir\runtime\python\python313._pth" -Encoding ASCII

$SrcSite = "$Root\backend\.venv\Lib\site-packages"
$DstSite = "$OutDir\runtime\python\Lib\site-packages"
$ExcludePrefixes = @(
    "pip", "pytest", "_pytest", "pluggy", "iniconfig",
    "onnxruntime", "numpy", "networkx",
    "pymupdf4llm", "pymupdf_layout",
    "pygments", "tabulate", "flatbuffers", "__pycache__"
)
Get-ChildItem -Path $SrcSite | ForEach-Object {
    $name = $_.Name
    $skip = $false
    foreach ($ex in $ExcludePrefixes) {
        if ($name -like "$ex*") { $skip = $true; break }
    }
    if (-not $skip) {
        Copy-Item -Path $_.FullName -Destination $DstSite -Recurse -Force
    }
}

Write-Host "=== [4/7] Sao chep Backend sach (KHONG kem CSDL hay API key ca nhan) ===" -ForegroundColor Cyan
Copy-Item -Path "$Root\backend\run_server.py" -Destination "$OutDir\backend\run_server.py" -Force
Copy-Item -Path "$Root\backend\requirements.txt" -Destination "$OutDir\backend\requirements.txt" -Force
Copy-Item -Path "$Root\backend\app\*.py" -Destination "$OutDir\backend\app" -Force
Copy-Item -Path "$Root\backend\app\routers\*.py" -Destination "$OutDir\backend\app\routers" -Force
Copy-Item -Path "$Root\backend\app\services\*.py" -Destination "$OutDir\backend\app\services" -Force
Copy-Item -Path "$Root\backend\static\*" -Destination "$OutDir\backend\static" -Force

Write-Host "=== [5/7] Sao chep llama-server Vulkan GPU + 2 bai mau + Tai lieu huong dan ===" -ForegroundColor Cyan
if (Test-Path "$Root\tools\llama\llama-server.exe") {
    Copy-Item -Path "$Root\tools\llama\llama-server.exe" -Destination "$OutDir\tools\llama\" -Force
    Copy-Item -Path "$Root\tools\llama\*.dll" -Destination "$OutDir\tools\llama\" -Force
}
if (Test-Path "$Root\sample_data\*.docx") {
    Copy-Item -Path "$Root\sample_data\*.docx" -Destination "$OutDir\sample_data\" -Force
}
Copy-Item -Path "$Root\Start-Nestor.bat" -Destination "$OutDir\Start-Nestor.bat" -Force
Copy-Item -Path "$Root\Launch-Nestor-Silent.vbs" -Destination "$OutDir\Launch-Nestor-Silent.vbs" -Force
Copy-Item -Path "$Root\Setup-Local-Brain.ps1" -Destination "$OutDir\Setup-Local-Brain.ps1" -Force
Copy-Item -Path "$Root\.env.example" -Destination "$OutDir\.env.example" -Force
Copy-Item -Path "$Root\README.md" -Destination "$OutDir\README.md" -Force

@"
================================================================
   NESTOR $Version — AI CHAM BAI & PHE BINH VAN HOC (PORTABLE)
================================================================

KHONG CAN CAI PYTHON, NODE.JS HAY BAT KY PHAN MEM NAO KHAC!

CACH SU DUNG (3 BUOC DON GIAN):
1. Giai nen toan bo thu muc nay ra bat ky o dia nao tren Windows 10/11 (64-bit)
   (VD: Desktop, C:\Nestor hoac D:\Nestor).
2. Nhay dup file:  Nestor.exe
   - Neu Windows hien bang xanh "Windows protected your PC" (SmartScreen):
     Bam "More info" -> "Run anyway" (do ung dung dong goi cuc bo chua ky chung chi).
3. Chon Bo Nao phu hop voi may cua ban:
   - Bam nut "Chon Nao" o goc tren ben phai giao dien (hoac tab "Bo Nao & Cai dat"):
     * CHE DO UU TIEN INTERNET (Mac dinh): Nhap Gemini API Key (Google Search Grounding
       se tu dong kiem chung trich dan van hoc, tac gia, nam xuat ban) hoac Cloud API
       (OpenAI, OpenRouter, DeepSeek, Groq...).
     * NAO CUC BO GGUF (Chay Offline / Du phong): Tai truc tiep 1 trong 5 bo nao
       (Qwen2.5-3B, Qwen2.5-7B, Gemma-2-9B-It, Qwen2.5-14B, Qwen2.5-32B) ngay trong app
       de chay truc tiep tren GPU/CPU cua may ban.

TINH NANG CHINH:
- Cham bai tieu luan Van hoc (Cu nhan & Cao hoc) theo Rubric, Kho bai mau & Tri nho GV.
- Check AI 2 lop chuyen biet Van hoc + canh bao Nhay vot phong do qua tung hoc ky.
- Hoi-dap truc tiep voi Nestor ngay tren tung bai dang duyet ("Hoi Nestor ve bai van nay").
- Nap hang loat file .docx / .pdf / link Google Docs cong khai; xuat Excel (.xlsx) chuan.
- Thu nghiem nhanh: Bam "+ Nap 2 bai mau thu nghiem (.docx)" trong tab Dot cham bai.
- Bao mat: Toan bo du lieu va lich su chi luu cuc bo trong thu muc data\db\ tren may ban.
================================================================
"@ | Set-Content -Path "$OutDir\HUONG-DAN-SU-DUNG.txt" -Encoding UTF8

Write-Host "=== [6/7] Kiem tra tinh toan ven va thong ke dung luong ban Portable ===" -ForegroundColor Cyan
$RequiredPaths = @(
    "Nestor.exe",
    "ffmpeg.dll",
    "icudtl.dat",
    "v8_context_snapshot.bin",
    "resources.pak",
    "locales",
    "resources\app\electron\main.cjs",
    "runtime\python\python.exe",
    "tools\llama\llama-server.exe"
)
foreach ($rel in $RequiredPaths) {
    $full = Join-Path $OutDir $rel
    if (-not (Test-Path $full)) {
        throw "Thieu tep bat buoc trong ban Portable: $rel ($full)"
    }
}
$totalMB = [math]::Round(((Get-ChildItem -Path $OutDir -Recurse -File | Measure-Object -Property Length -Sum).Sum / 1MB), 1)
Write-Host "Kiem tra toan ven OK. Tong dung luong chua nen: $totalMB MB" -ForegroundColor Yellow

Write-Host "=== [7/7] Dang nen file ZIP: $ZipPath ===" -ForegroundColor Cyan
$pyZip = "$Root\backend\.venv\Scripts\python.exe"
& $pyZip -c "import os, zipfile; src=r'$OutDir'; dst=r'$ZipPath'; base=os.path.dirname(src); zf=zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True); [zf.write(os.path.join(r,f), os.path.relpath(os.path.join(r,f), base)) for r,_,fs in os.walk(src) for f in fs]; zf.close()"
if ($LASTEXITCODE -ne 0) {
    throw "Nen ZIP bang Python that bai (exit code $LASTEXITCODE)"
}
$zipMB = [math]::Round(((Get-Item $ZipPath).Length / 1MB), 2)
Write-Host "Hoan tat nen ZIP: $ZipPath ($zipMB MB)" -ForegroundColor Green
Write-Output "PORTABLE_DIR=$OutDir"
Write-Output "PORTABLE_ZIP=$ZipPath"
Write-Output "PORTABLE_ZIP_MB=$zipMB"
