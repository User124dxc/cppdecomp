<#
.SYNOPSIS
    Собирает переносимый дистрибутив cppdecomp вместе со своей Ghidra.

.DESCRIPTION
    Копирует программу, примеры и установщик в dist\cppdecomp-bundle, проверяет
    наличие installer\vendor\ghidra и по флагу -Zip упаковывает всё в архив.
    Получившийся каталог можно отдать на машину без интернета:
    запуск installer\install.cmd -All -Yes поставит всё из локальных файлов.

.EXAMPLE
    .\tools\make_bundle.ps1                 # каталог dist\cppdecomp-bundle
    .\tools\make_bundle.ps1 -Zip            # ещё и dist\cppdecomp-bundle.zip
#>
[CmdletBinding()]
param(
    [string]$Out = "",
    [switch]$Zip,
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
if (-not $Out) { $Out = Join-Path $Root "dist\cppdecomp-bundle" }

function Write-Step([string]$Text) { Write-Host ""; Write-Host ("== " + $Text) -ForegroundColor Cyan }
function Write-Ok([string]$Text) { Write-Host ("  [+] " + $Text) -ForegroundColor Green }
function Write-Info([string]$Text) { Write-Host ("      " + $Text) -ForegroundColor Gray }
function Write-Warn([string]$Text) { Write-Host ("  [!] " + $Text) -ForegroundColor Yellow }

function Get-Size([string]$Path) {
    $bytes = (Get-ChildItem $Path -Recurse -File -ErrorAction SilentlyContinue |
        Measure-Object -Property Length -Sum).Sum
    if (-not $bytes) { return "0 МБ" }
    return ("{0:N0} МБ" -f ($bytes / 1MB))
}

Write-Host ""
Write-Host "  Сборка дистрибутива cppdecomp" -ForegroundColor Cyan

if ((Test-Path $Out) -and -not $Force -and (Get-ChildItem $Out -ErrorAction SilentlyContinue)) {
    Write-Warn "каталог не пуст: $Out (используйте -Force для перезаписи)"
    exit 1
}

Write-Step "Копирование файлов"
if (Test-Path $Out) { Remove-Item $Out -Recurse -Force }
New-Item -ItemType Directory -Force -Path $Out | Out-Null
foreach ($item in @("cppdecomp", "examples", "installer", "README.md", "pyproject.toml",
                    "cppdecomp.cmd", ".gitignore")) {
    $from = Join-Path $Root $item
    if (Test-Path $from) {
        Copy-Item $from -Destination $Out -Recurse -Force
        Write-Info $item
    }
}
# мусор не тащим
foreach ($junk in @("__pycache__", ".cppdecomp-cache", ".cppdecomp-work")) {
    Get-ChildItem $Out -Recurse -Directory -Filter $junk -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Ok ("каталог: {0} ({1})" -f $Out, (Get-Size $Out))

Write-Step "Проверка своей Ghidra"
$vendorDir = Join-Path $Out "installer\vendor"
$vendorGhidra = Join-Path $vendorDir "ghidra"
if (Test-Path (Join-Path $vendorGhidra "support\analyzeHeadless.bat")) {
    $ver = ""
    $props = Join-Path $vendorGhidra "application.properties"
    if (Test-Path $props) {
        $line = Select-String -Path $props -Pattern "^application\.version\s*=\s*(.+)$" |
            Select-Object -First 1
        if ($line) { $ver = $line.Matches[0].Groups[1].Value.Trim() }
    }
    Write-Ok ("Ghidra {0} в комплекте, распакована ({1})" -f $ver, (Get-Size $vendorGhidra))
} else {
    $vendorZip = Get-ChildItem $vendorDir -Filter "ghidra*.zip" -File -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($vendorZip) {
        $ver = ""
        if ($vendorZip.Name -match "ghidra_([\d.]+)_PUBLIC") { $ver = $Matches[1] }
        Write-Ok ("Ghidra {0} в комплекте, архив ({1:N0} МБ) — развернётся при установке" -f `
            $ver, ($vendorZip.Length / 1MB))
    } else {
        Write-Warn "installer\vendor\ghidra отсутствует — дистрибутив будет скачивать Ghidra из сети"
        Write-Info "подготовьте её: tools\prepare_ghidra.ps1 -Trim"
    }
}

Write-Step "Инструкция для получателя"
$howTo = @"
cppdecomp — декомпиляция C++ вместе с локальным ИИ
==================================================

Что внутри
----------
  cppdecomp\      сама программа (Python, без внешних зависимостей)
  installer\      установщик; в installer\vendor лежит своя Ghidra 12.2
  examples\       демо-проект и пример готового результата
  README.md       подробная документация
  cppdecomp.cmd   запуск без установки (нужен Python 3.9+)

Установка
---------
  1. Распакуйте архив в любое место.
  2. Запустите:  installer\install.cmd
     (или без вопросов: installer\install.cmd -All -Yes)

     Установщик поставит:
       * Python, Ollama и модель qwen2.5-coder:7b  (если их нет)
       * OpenJDK 25 — нужен Ghidra 12.2
       * Ghidra 12.2 из installer\vendor — БЕЗ скачивания
       * LLVM/objdump, CMake
       * пропишет PATH и переменные среды, создаст ярлык

  3. Откройте новое окно терминала и проверьте:
       cppdecomp doctor

Если интернета нет вообще
-------------------------
  installer\install.cmd -Skip ollama,model -Only jdk,ghidra,cmake -Yes
  (Ghidra развернётся из комплекта, остальное нужно поставить вручную)

Быстрый старт
-------------
  cppdecomp run C:\path\app.exe -o out
  cppdecomp run dumps\ --backend import
  cppdecomp mock-ai          # демо-ИИ, если модель не скачана

Только гидру
------------
  installer\install.cmd -Only ghidra -Yes
  гидру можно пересобрать: tools\prepare_ghidra.ps1 (если tools\ есть в комплекте)

Документация: README.md
"@
Set-Content -Path (Join-Path $Out "КАК-УСТАНОВИТЬ.txt") -Value $howTo -Encoding UTF8
Write-Ok "КАК-УСТАНОВИТЬ.txt добавлен в корень"

if ($Zip) {
    Write-Step "Упаковка"
    $archive = $Out.TrimEnd("\") + ".zip"
    if (Test-Path $archive) { Remove-Item $archive -Force }
    $started = Get-Date
    try {
        # .NET напрямую: Compress-Archive на 543 МБ работает в разы медленнее
        Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction SilentlyContinue
        [System.IO.Compression.ZipFile]::CreateFromDirectory(
            $Out, $archive,
            [System.IO.Compression.CompressionLevel]::Fastest,
            $true)
    } catch {
        Write-Warn2 ("быстрая упаковка не удалась ({0}), пробую Compress-Archive" -f $_.Exception.Message)
        Compress-Archive -Path $Out -DestinationPath $archive -CompressionLevel Optimal
    }
    $secs = ((Get-Date) - $started).TotalSeconds
    $size = (Get-Item $archive).Length
    Write-Ok ("архив: {0} ({1:N0} МБ) за {2:N0} с" -f $archive, ($size / 1MB), $secs)
    $hash = (Get-FileHash -Path $archive -Algorithm SHA256).Hash.ToLower()
    Write-Info ("sha256: {0}" -f $hash)
    $hashFile = $archive + ".sha256.txt"
    ("{0}  {1}" -f $hash, (Split-Path $archive -Leaf)) | Set-Content -Path $hashFile -Encoding ASCII
    Write-Info ("сумма записана: {0}" -f $hashFile)
}

Write-Host ""
Write-Host "  Готово. На целевой машине:" -ForegroundColor White
Write-Host "    installer\install.cmd -All -Yes" -ForegroundColor Gray
Write-Host "  или без модели:" -ForegroundColor White
Write-Host "    installer\install.cmd -Skip model -Yes" -ForegroundColor Gray
