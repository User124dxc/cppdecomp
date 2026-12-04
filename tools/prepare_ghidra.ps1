<#
.SYNOPSIS
    Готовит «свою» Ghidra для установщика: скачивает официальный архив, проверяет
    контрольную сумму, распаковывает в installer\vendor\ghidra и (опционально)
    урезает лишнее.

.DESCRIPTION
    После этого install.cmd ставит Ghidra из локальной сборки, без обращения к сети.
    Запускать один раз на машине с интернетом; получившийся каталог vendor можно
    копировать на другие машины и включать в дистрибутив (tools\make_bundle.ps1).

.EXAMPLE
    .\tools\prepare_ghidra.ps1                     # последний релиз + урезание
    .\tools\prepare_ghidra.ps1 -Trim               # явно урезать (~на 30% меньше)
    .\tools\prepare_ghidra.ps1 -ZipPath D:\ghidra_11.4.2_PUBLIC_20250526.zip
    .\tools\prepare_ghidra.ps1 -Version 11.2.1 -Sha256 <hex>
#>
[CmdletBinding()]
param(
    [string]$Version = "latest",
    [string]$ZipPath = "",
    [string]$Sha256 = "",
    [string]$OutDir = "",
    [switch]$Trim,
    [switch]$Force
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Root = Split-Path -Parent $PSScriptRoot
if (-not $OutDir) { $OutDir = Join-Path $Root "installer\vendor\ghidra" }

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
Write-Host "  Подготовка своей сборки Ghidra" -ForegroundColor Cyan
Write-Host ("  Куда: {0}" -f $OutDir) -ForegroundColor Gray

if ((Test-Path $OutDir) -and -not $Force) {
    Write-Warn "каталог уже существует: $OutDir"
    Write-Warn "используйте -Force, чтобы перезаписать"
    exit 1
}

# --------------------------------------------------------------------------- #
#  1. Где взять архив
# --------------------------------------------------------------------------- #
$zip = $ZipPath
$sourceUrl = "локальный файл"
$resolvedVersion = ""

if (-not $zip) {
    Write-Step "Поиск релиза на GitHub"
    $headers = @{ "User-Agent" = "cppdecomp-prepare-ghidra" }
    try {
        if ($Version -ieq "latest") {
            $release = Invoke-RestMethod -Uri "https://api.github.com/repos/NationalSecurityAgency/ghidra/releases/latest" `
                -Headers $headers -TimeoutSec 60
        } else {
            $all = Invoke-RestMethod -Uri "https://api.github.com/repos/NationalSecurityAgency/ghidra/releases?per_page=100" `
                -Headers $headers -TimeoutSec 60
            $release = $all | Where-Object { $_.tag_name -like "*$Version*" -or $_.name -like "*$Version*" } |
                Select-Object -First 1
        }
    } catch {
        Write-Warn ("GitHub API недоступен: {0}" -f $_.Exception.Message)
        Write-Info "скачайте ZIP вручную и повторите с -ZipPath"
        exit 1
    }
    if (-not $release) {
        Write-Warn "релиз не найден (версия: $Version)"
        exit 1
    }
    $asset = $release.assets | Where-Object { $_.name -like "*_PUBLIC_*.zip" } | Select-Object -First 1
    if (-not $asset) {
        Write-Warn "в релизе нет ZIP-архива Ghidra"
        exit 1
    }
    $resolvedVersion = $release.tag_name
    $sourceUrl = $asset.browser_download_url
    $zip = Join-Path $env:TEMP $asset.Name
    Write-Info ("версия: {0}" -f $resolvedVersion)
    Write-Info ("файл : {0}" -f $asset.Name)
    Write-Step ("Скачивание ({0:N0} МБ)" -f ($asset.size / 1MB))
    $client = New-Object System.Net.WebClient
    $client.Headers.Add("User-Agent", "cppdecomp-prepare-ghidra")
    try {
        $client.DownloadFile($asset.browser_download_url, $zip)
    } finally {
        $client.Dispose()
    }
}

if (-not (Test-Path $zip)) {
    Write-Warn "архив не найден: $zip"
    exit 1
}
Write-Ok ("архив: {0} ({1})" -f $zip, (Get-Item $zip | Select-Object -ExpandProperty Length | ForEach-Object { "{0:N0} МБ" -f ($_ / 1MB) }))

# --------------------------------------------------------------------------- #
#  2. Проверка контрольной суммы
# --------------------------------------------------------------------------- #
Write-Step "Проверка целостности"
$hash = (Get-FileHash -Path $zip -Algorithm SHA256).Hash.ToLower()
Write-Info ("sha256: {0}" -f $hash)
if ($Sha256) {
    if ($hash -ne $Sha256.ToLower()) {
        Write-Warn "контрольная сумма не совпала!"
        Write-Warn ("ожидалось: {0}" -f $Sha256)
        exit 1
    }
    Write-Ok "сумма совпала"
} else {
    Write-Info "ожидаемая сумма не задана (-Sha256) — пропускаю сравнение"
}

# --------------------------------------------------------------------------- #
#  3. Распаковка
# --------------------------------------------------------------------------- #
Write-Step "Распаковка"
$tmp = Join-Path $env:TEMP ("cppdecomp-ghidra-prep-" + [Guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
Expand-Archive -Path $zip -DestinationPath $tmp -Force
$inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
if (-not $inner -or -not (Test-Path (Join-Path $inner.FullName "support\analyzeHeadless.bat"))) {
    Write-Warn "в архиве нет каталога Ghidra с support\analyzeHeadless.bat"
    exit 1
}
Write-Ok ("распаковано: {0}" -f (Get-Size $inner.FullName))

# --------------------------------------------------------------------------- #
#  4. Урезание (по желанию)
# --------------------------------------------------------------------------- #
if ($Trim) {
    Write-Step "Урезание документации и исходников"
    $before = (Get-ChildItem $inner.FullName -Recurse -File | Measure-Object -Property Length -Sum).Sum
    foreach ($rel in @("docs", "GhidraDocs")) {
        $p = Join-Path $inner.FullName $rel
        if (Test-Path $p) { Remove-Item $p -Recurse -Force -ErrorAction SilentlyContinue }
    }
    foreach ($dir in Get-ChildItem $inner.FullName -Recurse -Directory -Filter "src" -ErrorAction SilentlyContinue) {
        if ($dir.FullName -match "\\Ghidra\\(Features|Framework|Processors)\\") {
            Remove-Item $dir.FullName -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
    Get-ChildItem $inner.FullName -Recurse -Include "*.html", "*.pdf" -File -ErrorAction SilentlyContinue |
        Remove-Item -Force -ErrorAction SilentlyContinue
    $after = (Get-ChildItem $inner.FullName -Recurse -File | Measure-Object -Property Length -Sum).Sum
    Write-Ok ("было {0:N0} МБ, стало {1:N0} МБ" -f ($before / 1MB), ($after / 1MB))
}

# --------------------------------------------------------------------------- #
#  5. Публикация в vendor
# --------------------------------------------------------------------------- #
Write-Step "Публикация"
if (Test-Path $OutDir) { Remove-Item $OutDir -Recurse -Force }
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $OutDir) | Out-Null
Move-Item $inner.FullName $OutDir
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue

$versionFile = Join-Path $OutDir "application.properties"
if (-not (Test-Path $versionFile)) {
    foreach ($rel in @("Ghidra\application.properties")) {
        $candidate = Join-Path $OutDir $rel
        if (Test-Path $candidate) { $versionFile = $candidate }
    }
}
$ghidraVersion = ""
if (Test-Path $versionFile) {
    $line = Select-String -Path $versionFile -Pattern "^application\.version\s*=\s*(.+)$" |
        Select-Object -First 1
    if ($line) { $ghidraVersion = $line.Matches[0].Groups[1].Value.Trim() }
}

$meta = @(
    "Своя сборка Ghidra для установщика cppdecomp",
    ("версия     : " + $ghidraVersion + " " + $resolvedVersion),
    ("источник   : " + $sourceUrl),
    ("sha256     : " + $hash),
    ("урезано    : " + [bool]$Trim),
    ("размер     : " + (Get-Size $OutDir)),
    ("дата       : " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))
)
$meta | Set-Content -Path (Join-Path $OutDir "VENDOR_GHIDRA.txt") -Encoding UTF8

Write-Ok ("своя Ghidra готова: {0}" -f $OutDir)
Write-Info ("версия: {0}, размер: {1}" -f $ghidraVersion, (Get-Size $OutDir))
Write-Host ""
Write-Host "  Дальше:" -ForegroundColor White
Write-Host "    installer\install.cmd -Only ghidra     на этой машине" -ForegroundColor Gray
Write-Host "    tools\make_bundle.ps1                  собрать дистрибутив с Ghidra внутри" -ForegroundColor Gray

if ($zip -and $zip.StartsWith($env:TEMP)) { Remove-Item $zip -Force -ErrorAction SilentlyContinue }
