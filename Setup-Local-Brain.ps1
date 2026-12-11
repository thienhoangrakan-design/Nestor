# Setup-Local-Brain.ps1
# Cai dat / bo sung runtime llama-server (GPU Vulkan/CPU) va tuy chon tai model GGUF cho Nestor khi chuyen sang may khac
param(
    [ValidateSet("none", "qwen2.5-3b", "qwen2.5-7b", "gemma-2-9b", "qwen2.5-14b", "qwen2.5-32b")]
    [string]$Model = "qwen2.5-7b"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$LlamaDir = Join-Path $Root "tools\llama"
$GgufDir = Join-Path $Root "models\gguf"
$DlDir = Join-Path $Root "cache\downloads"

New-Item -ItemType Directory -Force -Path $LlamaDir, $GgufDir, $DlDir | Out-Null

Write-Host "=== [1/2] Kiem tra llama-server (Vulkan GPU / CPU) ===" -ForegroundColor Cyan
if (-not (Test-Path (Join-Path $LlamaDir "llama-server.exe"))) {
    $zip = Join-Path $DlDir "llama-b13084-bin-win-vulkan-x64.zip"
    & curl.exe -C - -L -f -o $zip "https://github.com/ggml-org/llama.cpp/releases/download/b13084/llama-b13084-bin-win-vulkan-x64.zip"
    Expand-Archive -Path $zip -DestinationPath $LlamaDir -Force
}
Write-Host "OK: llama-server.exe da san sang." -ForegroundColor Green

$Catalog = @{
    "qwen2.5-3b"  = @("qwen2.5-3b-instruct-q4_k_m.gguf", "https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf")
    "qwen2.5-7b"  = @("Qwen2.5-7B-Instruct-Q4_K_M.gguf", "https://huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF/resolve/main/Qwen2.5-7B-Instruct-Q4_K_M.gguf")
    "gemma-2-9b"  = @("gemma-2-9b-it-Q4_K_M.gguf", "https://huggingface.co/bartowski/gemma-2-9b-it-GGUF/resolve/main/gemma-2-9b-it-Q4_K_M.gguf")
    "qwen2.5-14b" = @("Qwen2.5-14B-Instruct-Q4_K_M.gguf", "https://huggingface.co/bartowski/Qwen2.5-14B-Instruct-GGUF/resolve/main/Qwen2.5-14B-Instruct-Q4_K_M.gguf")
    "qwen2.5-32b" = @("Qwen2.5-32B-Instruct-Q4_K_M.gguf", "https://huggingface.co/bartowski/Qwen2.5-32B-Instruct-GGUF/resolve/main/Qwen2.5-32B-Instruct-Q4_K_M.gguf")
}

if ($Model -ne "none") {
    $entry = $Catalog[$Model]
    $target = Join-Path $GgufDir $entry[0]
    Write-Host "=== [2/2] Kiem tra model GGUF: $($entry[0]) ===" -ForegroundColor Cyan
    if (-not (Test-Path $target)) {
        & curl.exe -C - -L -f -o $target $entry[1]
    }
    Set-Content -Path (Join-Path $GgufDir ".active_model") -Value $entry[0] -Encoding UTF8
    Write-Host "OK: Da chon nao cuc bo $($entry[0])." -ForegroundColor Green
}

Write-Host "`nHoan tat! Chay Start-Nestor.bat de mo Nestor." -ForegroundColor Green
