<#
.SYNOPSIS
    Удаление cppdecomp: каталог установки, PATH, переменные среды, ярлык.

.EXAMPLE
    .\uninstall.cmd
    .\uninstall.ps1 -Yes                  # без вопросов
    .\uninstall.ps1 -Yes -KeepTools       # оставить скачанные Ghidra/RetDec
#>
[CmdletBinding()]
param(
    [switch]$Yes,
    [switch]$KeepTools,
    [switch]$KeepEnv,
    [string]$InstallDir = ""
)

$ErrorActionPreference = "SilentlyContinue"

function Ask-YesNo([string]$Question) {
    if ($Yes) { return $true }
    Write-Host ("  ? " + $Question + " [y/N] ") -ForegroundColor Yellow -NoNewline
    $answer = Read-Host
    return ($answer -match "^(y|yes|д|да)$")
}

if (-not $InstallDir) {
    $InstallDir = Join-Path $env:LOCALAPPDATA "cppdecomp"
}
$target = [System.IO.Path]::GetFullPath($InstallDir)
$bin = Join-Path $target "bin"
$tools = Join-Path $target "tools"

Write-Host ""
Write-Host "  Удаление cppdecomp" -ForegroundColor Cyan
Write-Host ("  Каталог: {0}" -f $target) -ForegroundColor Gray
if (-not (Test-Path $target)) {
    Write-Host "  Каталог не найден — возможно, уже удалено." -ForegroundColor Yellow
}

if (-not (Ask-YesNo "Удалить cppdecomp?")) {
    Write-Host "  Отменено." -ForegroundColor Yellow
    exit 1
}

# PATH
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($userPath -and $bin) {
    $parts = $userPath.Split(";") | Where-Object { $_ -and $_.Trim() -ne "" }
    $kept = $parts | Where-Object { $_.Trim().TrimEnd("\") -ine $bin.TrimEnd("\") }
    if ($kept.Count -ne $parts.Count) {
        [Environment]::SetEnvironmentVariable("Path", ($kept -join ";"), "User")
        Write-Host ("  [+] убран из PATH: {0}" -f $bin) -ForegroundColor Green
    }
}

# Переменные среды
if (-not $KeepEnv) {
    foreach ($name in @("GHIDRA_HOME", "JAVA_HOME", "CPPDECOMP_AI_URL", "CPPDECOMP_AI_MODEL")) {
        $value = [Environment]::GetEnvironmentVariable($name, "User")
        if (-not $value) { continue }
        $inInstall = $value.StartsWith($target, [StringComparison]::OrdinalIgnoreCase)
        $isOurs = ($name -like "CPPDECOMP_*")
        if ($inInstall -or $isOurs) {
            [Environment]::SetEnvironmentVariable($name, $null, "User")
            Write-Host ("  [+] удалена переменная {0}" -f $name) -ForegroundColor Green
        }
    }
}

# Ярлык
$desktop = [Environment]::GetFolderPath("Desktop")
$shortcut = Join-Path $desktop "cppdecomp.lnk"
if (Test-Path $shortcut) {
    Remove-Item $shortcut -Force
    Write-Host "  [+] удалён ярлык с рабочего стола" -ForegroundColor Green
}

# Каталог
if (Test-Path $target) {
    if ($KeepTools -and (Test-Path $tools)) {
        $keep = Join-Path $env:TEMP ("cppdecomp-tools-" + [Guid]::NewGuid().ToString("N").Substring(0, 6))
        Move-Item $tools $keep
        Remove-Item $target -Recurse -Force
        Move-Item $keep $target
        Write-Host ("  [+] оставлены инструменты: {0}" -f (Join-Path $target "tools")) -ForegroundColor Green
    } else {
        Remove-Item $target -Recurse -Force
        Write-Host ("  [+] удалён каталог {0}" -f $target) -ForegroundColor Green
    }
}

Write-Host ""
Write-Host "  Готово. Ollama и Ghidra, установленные системно, не затрагивались." -ForegroundColor Gray
Write-Host "  Модели Ollama лежат в %USERPROFILE%\.ollama — удалите вручную при необходимости." -ForegroundColor Gray
