<#
.SYNOPSIS
    Установщик cppdecomp: ставит сам инструмент и всё, что нужно для декомпиляции C++
    с локальным ИИ (Python, Ollama + модель, Ghidra + JDK, LLVM/objdump, CMake, RetDec).

.DESCRIPTION
    Работает без прав администратора: всё ставится в профиль пользователя.
    Уже установленные компоненты пропускаются. Можно выбрать, что доустановить.

.EXAMPLE
    .\install.cmd                     # интерактивно, рекомендованный набор
    .\install.ps1 -Recommended -Yes   # без вопросов, рекомендованный набор
    .\install.ps1 -All -Yes           # всё, включая RetDec и VS Build Tools
    .\install.ps1 -Only ollama,model  # только локальный ИИ и модель
    .\install.ps1 -Vendor -Only ghidra  # скачать Ghidra с GitHub в vendor и поставить её
    .\install.ps1 -Status             # что уже установлено
    .\install.ps1 -DryRun             # показать план, ничего не менять
#>
[CmdletBinding()]
param(
    [switch]$All,
    [switch]$Recommended,
    [switch]$Yes,
    [switch]$DryRun,
    [switch]$Check,
    [switch]$Status,
    [switch]$Help,
    [string]$Only = "",
    [string[]]$Skip = @(),
    [string]$InstallDir = "",
    [string]$Model = "qwen2.5-coder:7b",
    [string]$GhidraZip = "",
    [string]$GhidraDir = "",
    [string]$RetdecZip = "",
    [switch]$NoModel,
    [switch]$NoEnv,
    [switch]$Vendor,
    [switch]$NoPath,
    [switch]$NoShortcut
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$script:Root = Split-Path -Parent $PSScriptRoot
$script:Log = @()
$script:Changed = @()
$script:Dry = [bool]($DryRun -or $Check)
$script:Model = $Model
$script:NoEnv = [bool]$NoEnv
$script:TotalSteps = 0
$script:DoneSteps = 0

# --------------------------------------------------------------------------- #
#  Вывод
# --------------------------------------------------------------------------- #
function Write-Head([string]$Text) {
    Write-Host ""
    Write-Host ("=" * 74) -ForegroundColor DarkCyan
    Write-Host $Text -ForegroundColor Cyan
    Write-Host ("=" * 74) -ForegroundColor DarkCyan
}

function Write-Step([string]$Text) {
    Write-Host ""
    Write-Host ("== " + $Text) -ForegroundColor Cyan
}

function Write-Ok([string]$Text) { Write-Host ("  [+] " + $Text) -ForegroundColor Green }
function Write-Skip([string]$Text) { Write-Host ("  [=] " + $Text) -ForegroundColor DarkGray }
function Write-Warn2([string]$Text) { Write-Host ("  [!] " + $Text) -ForegroundColor Yellow }
function Write-Err2([string]$Text) { Write-Host ("  [x] " + $Text) -ForegroundColor Red }
function Write-Info2([string]$Text) { Write-Host ("      " + $Text) -ForegroundColor Gray }

function Add-Log([string]$Text) {
    $script:Log += ("{0}  {1}" -f (Get-Date -Format "HH:mm:ss"), $Text)
}

function Ask-YesNo([string]$Question, [bool]$DefaultYes = $true) {
    if ($Yes) { return $DefaultYes }
    if ($script:Dry) { return $DefaultYes }
    $suffix = "[Y/n]"
    if (-not $DefaultYes) { $suffix = "[y/N]" }
    while ($true) {
        Write-Host ("  ? " + $Question + " " + $suffix + " ") -ForegroundColor Yellow -NoNewline
        $answer = Read-Host
        if ([string]::IsNullOrWhiteSpace($answer)) { return $DefaultYes }
        switch ($answer.Trim().ToLower()) {
            "y" { return $true }
            "yes" { return $true }
            "д" { return $true }
            "да" { return $true }
            "n" { return $false }
            "no" { return $false }
            "н" { return $false }
            "нет" { return $false }
        }
    }
}

function Test-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# --------------------------------------------------------------------------- #
#  Поиск установленного
# --------------------------------------------------------------------------- #
function Refresh-Path {
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = ($machine + ";" + $user)
}

function Find-Exe([string]$Name, [string[]]$Extra = @()) {
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($candidate in $Extra) {
        if ($candidate -and (Test-Path $candidate)) { return $candidate }
    }
    return $null
}

function Get-PythonExe {
    foreach ($name in @("python", "python3")) {
        $found = Find-Exe $name
        if ($found) {
            try {
                $ver = & $found -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
                if ($LASTEXITCODE -eq 0 -and $ver) {
                    $parts = $ver.Trim().Split(".")
                    if ([int]$parts[0] -ge 3 -and [int]$parts[1] -ge 9) { return $found }
                }
            } catch { }
        }
    }
    $py = Find-Exe "py"
    if ($py) {
        try {
            $ver = & $py -3 -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
            if ($LASTEXITCODE -eq 0 -and $ver) {
                $parts = $ver.Trim().Split(".")
                if ([int]$parts[0] -ge 3 -and [int]$parts[1] -ge 9) { return $py }
            }
        } catch { }
    }
    return $null
}

function Get-OllamaExe {
    $extra = @(
        "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe",
        "$env:ProgramFiles\Ollama\ollama.exe",
        "${env:ProgramFiles(x86)}\Ollama\ollama.exe"
    )
    return Find-Exe "ollama" $extra
}

function Get-GhidraHome {
    $candidates = @()
    if ($env:GHIDRA_HOME) { $candidates += $env:GHIDRA_HOME }
    if ($env:GHIDRA_INSTALL_DIR) { $candidates += $env:GHIDRA_INSTALL_DIR }
    if ($script:ToolsDir) { $candidates += (Join-Path $script:ToolsDir "ghidra") }
    $candidates += @(
        "C:\ghidra", "C:\Tools\ghidra", "C:\Program Files\ghidra",
        "$env:USERPROFILE\ghidra", "$env:LOCALAPPDATA\ghidra"
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path (Join-Path $c "support\analyzeHeadless.bat"))) { return $c }
    }
    if ($script:ToolsDir -and (Test-Path $script:ToolsDir)) {
        foreach ($dir in Get-ChildItem $script:ToolsDir -Directory -ErrorAction SilentlyContinue) {
            if (Test-Path (Join-Path $dir.FullName "support\analyzeHeadless.bat")) { return $dir.FullName }
        }
    }
    return $null
}

function Get-GhidraVersion([string]$GhidraHome) {
    if (-not $GhidraHome) { return "" }
    if (Test-Path $GhidraHome -PathType Leaf) {
        # архив: версию берём из имени файла
        if ((Split-Path $GhidraHome -Leaf) -match "ghidra_([\d.]+)_PUBLIC") { return $Matches[1] }
        return ""
    }
    foreach ($rel in @("application.properties", "Ghidra\application.properties")) {
        $file = Join-Path $GhidraHome $rel
        if (-not (Test-Path $file)) { continue }
        $line = Select-String -Path $file -Pattern "^application\.version\s*=\s*(.+)$" -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($line) { return $line.Matches[0].Groups[1].Value.Trim() }
    }
    return ""
}

# Своя (vendored) сборка Ghidra: ищем рядом с установщиком, чтобы не тянуть из сети.
function Get-VendoredGhidra {
    $candidates = @()
    if ($GhidraDir) {
        $candidates += @{ Kind = "dir"; Path = $GhidraDir; Label = "-GhidraDir" }
    }
    foreach ($base in @((Join-Path $PSScriptRoot "vendor"), (Join-Path $script:Root "vendor"), $PSScriptRoot)) {
        if (-not (Test-Path $base)) { continue }
        $candidates += @{ Kind = "dir"; Path = (Join-Path $base "ghidra"); Label = "vendor" }
        foreach ($dir in Get-ChildItem $base -Directory -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -like "ghidra_*_PUBLIC" }) {
            $candidates += @{ Kind = "dir"; Path = $dir.FullName; Label = "vendor" }
        }
        foreach ($zip in Get-ChildItem $base -Filter "ghidra*.zip" -File -ErrorAction SilentlyContinue) {
            $candidates += @{ Kind = "zip"; Path = $zip.FullName; Label = "vendor" }
        }
    }
    foreach ($candidate in $candidates) {
        if ($candidate.Kind -eq "dir") {
            if (Test-Path (Join-Path $candidate.Path "support\analyzeHeadless.bat")) { return $candidate }
        } elseif (Test-Path $candidate.Path) {
            return $candidate
        }
    }
    return $null
}

function Copy-Tree([string]$Source, [string]$Target) {
    try {
        if (Test-Path $Target) { Remove-Item $Target -Recurse -Force -ErrorAction SilentlyContinue }
        New-Item -ItemType Directory -Force -Path $Target | Out-Null
        $robocopy = Find-Exe "robocopy"
        if ($robocopy) {
            & $robocopy $Source $Target /E /NFL /NDL /NJH /NJS /NP /R:1 /W:1 | Out-Null
            # robocopy: коды 0..7 — успех
            if ($LASTEXITCODE -lt 8) { return $true }
            Write-Warn2 ("robocopy вернул код {0}, копирую обычным способом" -f $LASTEXITCODE)
        }
        Copy-Item (Join-Path $Source "*") -Destination $Target -Recurse -Force
        return $true
    } catch {
        Write-Err2 ("ошибка копирования: {0}" -f $_.Exception.Message)
        return $false
    }
}

function Write-VendorStamp([string]$Target, [string]$Source) {
    $lines = @(
        "Ghidra развёрнута установщиком cppdecomp",
        ("источник : " + $Source),
        ("версия   : " + (Get-GhidraVersion $Target)),
        ("дата     : " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))
    )
    try {
        $lines | Set-Content -Path (Join-Path $Target "CPPDECOMP_GHIDRA.txt") -Encoding UTF8
    } catch { }
}

# Скачивает официальный архив Ghidra в installer\vendor — «своя гидра» в комплекте.
function Save-GhidraToVendor {
    $vendorDir = Join-Path $PSScriptRoot "vendor"
    New-Item -ItemType Directory -Force -Path $vendorDir | Out-Null
    $asset = Get-GitHubAsset "NationalSecurityAgency/ghidra" "*_PUBLIC_*.zip" ""
    if (-not $asset) {
        Write-Err2 "не удалось получить сведения о релизе Ghidra"
        Write-Info2 "проверьте доступ к api.github.com или скачайте ZIP вручную:"
        Write-Info2 "  install.cmd -Only ghidra -GhidraZip D:\ghidra_11.x_PUBLIC.zip"
        return $false
    }
    $dst = Join-Path $vendorDir $asset.Name
    if (Test-Path $dst) {
        Write-Skip ("уже скачано: {0}" -f $dst)
    } else {
        Write-Info2 ("качаю {0} (~550 МБ)" -f $asset.Name)
        if (-not (Download-File $asset.Url $dst)) { return $false }
    }
    if (-not (Test-Path $dst)) { return $false }

    $hash = ""
    try { $hash = (Get-FileHash -Path $dst -Algorithm SHA256).Hash.ToLower() } catch { }
    $meta = @(
        "Своя сборка Ghidra для установщика cppdecomp",
        ("версия  : " + $asset.Tag),
        ("файл    : " + $asset.Name),
        ("источник: " + $asset.Url),
        ("размер  : {0:N0} МБ" -f ((Get-Item $dst).Length / 1MB)),
        ("sha256  : " + $hash),
        ("дата    : " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))
    )
    $meta | Set-Content -Path (Join-Path $vendorDir "GHIDRA_SOURCE.txt") -Encoding UTF8
    Write-Ok ("Ghida {0} лежит в vendor: {1}" -f $asset.Tag, $dst)
    Add-Log ("vendor ghidra {0} -> {1}" -f $asset.Tag, $dst)
    return $true
}

function Get-JavaVersion([string]$Exe) {
    try {
        $out = & $Exe -version 2>&1 | Out-String
        if ($out -match '"(?<v>\d+)(?:\.(?<m>\d+))?') {
            $major = [int]$Matches['v']
            if ($major -eq 1 -and $Matches['m']) { $major = [int]$Matches['m'] }
            return $major
        }
    } catch { }
    return 0
}

function Get-JavaInfo([int]$MinVersion = 0) {
    if ($MinVersion -le 0) {
        if ($script:JdkMajor) { $MinVersion = [int]$script:JdkMajor } else { $MinVersion = 17 }
    }
    $candidates = @()
    if ($env:JAVA_HOME) { $candidates += (Join-Path $env:JAVA_HOME "bin\java.exe") }
    foreach ($base in @("$env:ProgramFiles\Microsoft", "$env:ProgramFiles\Eclipse Adoptium",
                        "$env:ProgramFiles\Java", "$env:ProgramFiles\Amazon Corretto",
                        "${env:ProgramFiles(x86)}\Common Files\Oracle\Java")) {
        if (Test-Path $base) {
            foreach ($dir in Get-ChildItem $base -Directory -ErrorAction SilentlyContinue) {
                $candidates += (Join-Path $dir.FullName "bin\java.exe")
                $candidates += (Join-Path $dir.FullName "java8path\java.exe")
            }
        }
    }
    $pathJava = Find-Exe "java"
    if ($pathJava) { $candidates += $pathJava }

    foreach ($candidate in $candidates) {
        if (-not (Test-Path $candidate)) { continue }
        $version = Get-JavaVersion $candidate
        if ($version -ge $MinVersion) {
            return @{ Exe = $candidate; Version = $version; Home = (Split-Path -Parent (Split-Path -Parent $candidate)) }
        }
    }
    return $null
}

# Какая версия JDK нужна Ghidra: 12.x собрана под Java 25, 11.x — под 21, 10.x — под 17.
function Get-RequiredJdkMajor {
    $candidates = @()
    $vendor = Get-VendoredGhidra
    if ($vendor) { $candidates += $vendor.Path }
    $installed = Get-GhidraHome
    if ($installed) { $candidates += $installed }
    foreach ($path in $candidates) {
        $ver = Get-GhidraVersion $path
        if ($ver -match "^(\d+)") {
            $major = [int]$Matches[1]
            if ($major -ge 12) { return 25 }
            if ($major -ge 11) { return 21 }
            return 17
        }
    }
    return 25
}

function Get-JavaExe {
    $info = Get-JavaInfo
    if ($info) { return $info.Exe }
    return $null
}

function Get-ObjdumpExe {
    $extra = @()
    if ($script:ToolsDir) {
        $extra += (Join-Path $script:ToolsDir "llvm\bin\llvm-objdump.exe")
    }
    $extra += @("C:\Program Files\LLVM\bin\llvm-objdump.exe", "C:\Program Files\LLVM\bin\objdump.exe")
    foreach ($base in @("C:\Program Files\Microsoft Visual Studio", "C:\Program Files (x86)\Microsoft Visual Studio")) {
        if (-not (Test-Path $base)) { continue }
        $all = Get-ChildItem $base -Recurse -Depth 8 -Filter "llvm-objdump.exe" -ErrorAction SilentlyContinue
        if (-not $all) { continue }
        $x64 = $all | Where-Object { $_.FullName -like "*\x64\bin\*" } | Select-Object -First 1
        if ($x64) { $extra += $x64.FullName } else { $extra += ($all | Select-Object -First 1).FullName }
    }
    return Find-Exe "objdump" $extra
}

function Get-RetdecExe {
    $extra = @()
    if ($script:ToolsDir) {
        $extra += (Join-Path $script:ToolsDir "retdec\bin\retdec-decompiler.exe")
    }
    $extra += @("C:\Program Files\RetDec\bin\retdec-decompiler.exe", "C:\retdec\bin\retdec-decompiler.exe")
    return Find-Exe "retdec-decompiler" $extra
}

function Get-CmakeExe {
    $extra = @("C:\Program Files\CMake\bin\cmake.exe", "${env:ProgramFiles(x86)}\CMake\bin\cmake.exe")
    return Find-Exe "cmake" $extra
}

function Get-MsvcInfo {
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    if (Test-Path $vswhere) {
        $path = & $vswhere -latest -products * -property installationPath 2>$null
        if ($LASTEXITCODE -eq 0 -and $path) {
            $cl = Get-ChildItem (Join-Path $path.Trim() "VC\Tools\MSVC") -Directory -ErrorAction SilentlyContinue |
                Sort-Object Name -Descending | Select-Object -First 1
            if ($cl) {
                $exe = Join-Path $cl.FullName "bin\Hostx64\x64\cl.exe"
                if (Test-Path $exe) { return @{ Path = $exe; Root = $path.Trim() } }
            }
        }
    }
    return $null
}

function Get-WingetExe {
    return Find-Exe "winget" @("$env:LOCALAPPDATA\Microsoft\WindowsApps\winget.exe")
}

# --------------------------------------------------------------------------- #
#  Установка через winget / скачивание
# --------------------------------------------------------------------------- #
function Install-Winget([string]$Id, [string]$Label, [string[]]$ExtraArgs = @()) {
    $winget = Get-WingetExe
    if (-not $winget) {
        Write-Warn2 "winget не найден — установите $Label вручную"
        return $false
    }
    if ($script:Dry) {
        Write-Info2 ("winget install --id {0} -e {1}" -f $Id, ($ExtraArgs -join " "))
        return $true
    }
    Write-Info2 ("winget install {0} (это может занять несколько минут)" -f $Id)
    $arguments = @("install", "--id", $Id, "-e", "--accept-package-agreements",
                   "--accept-source-agreements", "--disable-interactivity") + $ExtraArgs
    & $winget @arguments 2>&1 | ForEach-Object { Write-Host ("      " + $_) -ForegroundColor DarkGray }
    Refresh-Path
    if ($LASTEXITCODE -eq 0) {
        Write-Ok "$Label установлен"
        Add-Log "winget install $Id"
        return $true
    }
    Write-Warn2 "${Label}: winget вернул код $LASTEXITCODE (возможно, уже установлен)"
    return $false
}

function Download-File([string]$Url, [string]$Destination) {
    if ($script:Dry) {
        Write-Info2 "скачать $Url"
        return $true
    }
    Write-Info2 "загрузка: $Url"
    $client = New-Object System.Net.WebClient
    $client.Headers.Add("User-Agent", "cppdecomp-installer")
    $client.Proxy = [System.Net.WebRequest]::DefaultWebProxy
    try {
        $client.DownloadFile($Url, $Destination)
    } catch {
        Write-Err2 "не удалось скачать: $($_.Exception.Message)"
        return $false
    } finally {
        $client.Dispose()
    }
    return (Test-Path $Destination)
}

function Expand-Zip([string]$Zip, [string]$Target) {
    if ($script:Dry) {
        Write-Info2 "распаковать $Zip -> $Target"
        return $true
    }
    if (Test-Path $Target) { Remove-Item $Target -Recurse -Force -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Force -Path $Target | Out-Null
    $started = Get-Date
    try {
        # .NET напрямую: на больших архивах (Ghidra ~550 МБ) заметно быстрее Expand-Archive
        Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction SilentlyContinue
        [System.IO.Compression.ZipFile]::ExtractToDirectory($Zip, $Target)
    } catch {
        try {
            Expand-Archive -Path $Zip -DestinationPath $Target -Force
        } catch {
            Write-Err2 "не удалось распаковать: $($_.Exception.Message)"
            return $false
        }
    }
    $sec = ((Get-Date) - $started).TotalSeconds
    Write-Info2 ("распаковано за {0:N0} с" -f $sec)
    return $true
}

function Get-GitHubAsset([string]$Repo, [string]$Pattern, [string]$FallbackVersion) {
    try {
        $release = Invoke-RestMethod -Uri ("https://api.github.com/repos/{0}/releases/latest" -f $Repo) `
            -Headers @{ "User-Agent" = "cppdecomp-installer" } -TimeoutSec 30
        foreach ($asset in $release.assets) {
            if ($asset.name -like $Pattern) {
                return @{ Url = $asset.browser_download_url; Name = $asset.name; Tag = $release.tag_name }
            }
        }
    } catch {
        Write-Info2 "GitHub API недоступен: $($_.Exception.Message)"
    }
    return $null
}

# --------------------------------------------------------------------------- #
#  Компоненты
# --------------------------------------------------------------------------- #
function Test-Component([string]$Key) {
    switch ($Key) {
        "python" { return [bool](Get-PythonExe) }
        "ollama" { return [bool](Get-OllamaExe) }
        "model" {
            $ollama = Get-OllamaExe
            if (-not $ollama) { return $false }
            try {
                $list = & $ollama list 2>$null
                if ($LASTEXITCODE -ne 0) { return $false }
                return [bool]($list | Select-String -SimpleMatch ($script:Model.Split(":")[0]))
            } catch { return $false }
        }
        "ghidra" { return [bool](Get-GhidraHome) }
        "jdk" { return [bool](Get-JavaInfo) }
        "llvm" { return [bool](Get-ObjdumpExe) }
        "retdec" { return [bool](Get-RetdecExe) }
        "cmake" { return [bool](Get-CmakeExe) }
        "msvc" { return [bool](Get-MsvcInfo) }
        "mock" { return $true }
        default { return $false }
    }
}

function Get-ComponentTitle([string]$Key) {
    switch ($Key) {
        "python" { return "Python 3.9+ (сам инструмент)" }
        "ollama" { return "Ollama (локальный ИИ-сервер)" }
        "model" { return ("модель {0}" -f $script:Model) }
        "ghidra" { return "Ghidra (своя сборка из vendor, иначе скачивание)" }
        "jdk" { return ("OpenJDK {0} (нужен Ghidra)" -f $script:JdkMajor) }
        "llvm" { return "LLVM / objdump (дизассемблер)" }
        "retdec" { return "RetDec (альтернативный декомпилятор)" }
        "cmake" { return "CMake (сборка восстановленных исходников)" }
        "msvc" { return "Visual Studio Build Tools (dumpbin + компилятор)" }
        "mock" { return "демо-ИИ (mock-сервер, без модели)" }
        default { return $Key }
    }
}

function Find-OfflineZip([string]$Pattern) {
    foreach ($dir in @((Join-Path $PSScriptRoot "offline"), $PSScriptRoot, $script:Root)) {
        if (-not (Test-Path $dir)) { continue }
        $hit = Get-ChildItem $dir -Filter $Pattern -File -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($hit) { return $hit.FullName }
    }
    return $null
}

function Install-Component([string]$Key) {
    switch ($Key) {
        "python" {
            if (-not (Install-Winget "Python.Python.3.12" "Python")) { return $false }
            Refresh-Path
            return [bool](Get-PythonExe)
        }
        "ollama" {
            if (-not (Install-Winget "Ollama.Ollama" "Ollama")) { return $false }
            return [bool](Get-OllamaExe)
        }
        "model" {
            $ollama = Get-OllamaExe
            if (-not $ollama) { Write-Warn2 "сначала нужен Ollama"; return $false }
            # сервер должен быть запущен, иначе pull не сработает
            try {
                & $ollama list 2>$null | Out-Null
                if ($LASTEXITCODE -ne 0) { Start-OllamaServer $ollama }
            } catch { Start-OllamaServer $ollama }
            if ($script:Dry) {
                Write-Info2 ("ollama pull {0}" -f $script:Model)
                return $true
            }
            Write-Info2 ("загрузка модели {0} (~5 ГБ, долго)" -f $script:Model)
            & $ollama pull $script:Model 2>&1 | ForEach-Object { Write-Host ("      " + $_) -ForegroundColor DarkGray }
            if ($LASTEXITCODE -eq 0) {
                Write-Ok "модель загружена"
                Add-Log "ollama pull $script:Model"
                return $true
            }
            Write-Warn2 ("ollama pull вернул код {0}" -f $LASTEXITCODE)
            return $false
        }
        "jdk" {
            $id = "Microsoft.OpenJDK." + $script:JdkMajor
            if (-not (Install-Winget $id ("OpenJDK " + $script:JdkMajor))) { return $false }
            return [bool](Get-JavaInfo)
        }
        "ghidra" {
            $ghidra = Get-GhidraHome
            if ($ghidra) { return $true }
            New-Item -ItemType Directory -Force -Path $script:ToolsDir | Out-Null
            $target = Join-Path $script:ToolsDir "ghidra"

            # 1) своя сборка рядом с установщиком (vendor) или указанная явно
            $vendor = Get-VendoredGhidra
            if ($vendor) {
                $desc = ("своя сборка ({0}): {1}" -f $vendor.Label, $vendor.Path)
                Write-Info2 ("источник: " + $desc)
                if ($script:Dry) {
                    Write-Info2 ("развернуть в {0}" -f $target)
                    return $true
                }
                if ($vendor.Kind -eq "dir") {
                    if (-not (Copy-Tree $vendor.Path $target)) { return $false }
                } else {
                    $tmp = Join-Path $env:TEMP ("cppdecomp-ghidra-" + [Guid]::NewGuid().ToString("N").Substring(0, 8))
                    if (-not (Expand-Zip $vendor.Path $tmp)) { return $false }
                    $inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
                    if (-not $inner) {
                        Write-Err2 "в архиве нет каталога Ghidra"
                        return $false
                    }
                    if (Test-Path $target) { Remove-Item $target -Recurse -Force -ErrorAction SilentlyContinue }
                    Move-Item $inner.FullName $target
                    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
                }
                Write-VendorStamp $target $desc
                Set-EnvVar "GHIDRA_HOME" $target
                $ver = Get-GhidraVersion $target
                Write-Ok ("Ghidra {0} развёрнута из своей сборки" -f $ver)
                Add-Log ("ghidra vendor {0} -> {1}" -f $ver, $target)
                return $true
            }

            # 2) архив, переданный вручную или лежащий в installer\offline
            $zip = $null
            $tag = ""
            if ($GhidraZip) {
                if (-not (Test-Path $GhidraZip)) { Write-Err2 "нет файла: $GhidraZip"; return $false }
                $zip = $GhidraZip
            }
            if (-not $zip) { $zip = Find-OfflineZip "*ghidra*.zip" }
            if ($zip) {
                Write-Info2 ("локальный архив: {0}" -f $zip)
            } else {
                # 3) в крайнем случае — скачивание с GitHub
                $asset = Get-GitHubAsset "NationalSecurityAgency/ghidra" "*_PUBLIC_*.zip" ""
                if (-not $asset) {
                    Write-Err2 "не удалось получить архив Ghidra с GitHub"
                    Write-Info2 "варианты:"
                    Write-Info2 "  1) соберите свою сборку: tools\prepare_ghidra.ps1 (положит её в installer\vendor)"
                    Write-Info2 "  2) повторите: install.cmd -Only ghidra -GhidraZip D:\ghidra_11.x_PUBLIC.zip"
                    Write-Info2 "  3) или положите архив в installer\offline\"
                    return $false
                }
                $zip = Join-Path $env:TEMP $asset.Name
                $tag = $asset.Tag
                if (-not (Download-File $asset.Url $zip)) { return $false }
            }

            $tmp = Join-Path $env:TEMP ("cppdecomp-ghidra-" + [Guid]::NewGuid().ToString("N").Substring(0, 8))
            if (-not (Expand-Zip $zip $tmp)) { return $false }
            if ($script:Dry) {
                Write-Info2 ("распаковать в {0}\ghidra" -f $script:ToolsDir)
                return $true
            }
            $inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
            if (-not $inner) { Write-Err2 "в архиве нет каталога Ghidra"; return $false }
            if (Test-Path $target) { Remove-Item $target -Recurse -Force -ErrorAction SilentlyContinue }
            Move-Item $inner.FullName $target
            Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
            if ($zip.StartsWith($env:TEMP)) { Remove-Item $zip -Force -ErrorAction SilentlyContinue }
            Write-VendorStamp $target ("архив: " + $zip)
            Set-EnvVar "GHIDRA_HOME" $target
            Write-Ok ("Ghidra {0} установлена: {1}" -f $tag, $target)
            Add-Log "ghidra $tag -> $target"
            return $true
        }
        "llvm" {
            if (Install-Winget "LLVM.LLVM" "LLVM") {
                return [bool](Get-ObjdumpExe)
            }
            return [bool](Get-ObjdumpExe)
        }
        "retdec" {
            $retdec = Get-RetdecExe
            if ($retdec) { return $true }
            New-Item -ItemType Directory -Force -Path $script:ToolsDir | Out-Null

            $zip = $null
            $tag = ""
            if ($RetdecZip) {
                if (-not (Test-Path $RetdecZip)) { Write-Err2 "нет файла: $RetdecZip"; return $false }
                $zip = $RetdecZip
            }
            if (-not $zip) { $zip = Find-OfflineZip "*retdec*.zip" }
            if ($zip) {
                Write-Info2 ("локальный архив: {0}" -f $zip)
            } else {
                $asset = Get-GitHubAsset "avast/retdec" "*windows*.zip" ""
                if (-not $asset) { $asset = Get-GitHubAsset "avast/retdec" "*.zip" "" }
                if (-not $asset) {
                    Write-Err2 "не удалось получить архив RetDec с GitHub"
                    Write-Info2 "скачайте вручную: https://github.com/avast/retdec/releases (после распаковки ~5 ГБ)"
                    Write-Info2 "затем: install.cmd -Only retdec -RetdecZip D:\retdec.zip"
                    return $false
                }
                $zip = Join-Path $env:TEMP $asset.Name
                $tag = $asset.Tag
                if (-not (Download-File $asset.Url $zip)) { return $false }
            }

            $target = Join-Path $script:ToolsDir "retdec"
            if (-not (Expand-Zip $zip $target)) { return $false }
            if ($script:Dry) { return $true }

            $inner = Get-ChildItem $target -Directory | Select-Object -First 1
            if ($inner -and (Test-Path (Join-Path $inner.FullName "bin"))) {
                foreach ($item in Get-ChildItem $inner.FullName) {
                    Move-Item $item.FullName $target -Force
                }
                Remove-Item $inner.FullName -Recurse -Force -ErrorAction SilentlyContinue
            }
            if ($zip.StartsWith($env:TEMP)) { Remove-Item $zip -Force -ErrorAction SilentlyContinue }
            Add-UserPath (Join-Path $target "bin")
            Write-Ok ("RetDec {0} установлен: {1}" -f $tag, $target)
            Add-Log "retdec $tag -> $target"
            return $true
        }
        "cmake" {
            return (Install-Winget "Kitware.CMake" "CMake")
        }
        "msvc" {
            if (Get-MsvcInfo) { return $true }
            if (-not (Test-Admin)) {
                Write-Warn2 "VS Build Tools требуют прав администратора — пропускаю"
                Write-Info2 "установите вручную: https://visualstudio.microsoft.com/ru/vs/build-tools/"
                Write-Info2 "нужен компонент 'Разработка классических приложений на C++'"
                return $false
            }
            $override = "--quiet --wait --norestart --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
            return (Install-Winget "Microsoft.VisualStudio.2022.BuildTools" "VS Build Tools" @("--override", $override))
        }
        "mock" {
            Write-Info2 "mock-ИИ не требует установки: python -m cppdecomp mock-ai"
            return $true
        }
        default { return $false }
    }
}

function Start-OllamaServer([string]$OllamaExe) {
    if ($script:Dry) { return }
    Write-Info2 "запуск Ollama..."
    $existing = Get-Process -Name "ollama" -ErrorAction SilentlyContinue
    if (-not $existing) {
        Start-Process -FilePath $OllamaExe -ArgumentList "serve" -WindowStyle Hidden
    }
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Seconds 1
        try {
            Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 2 | Out-Null
            return
        } catch { }
    }
    Write-Warn2 "Ollama не ответила за 20 секунд (попробуйте запустить её вручную)"
}

function Set-EnvVar([string]$Name, [string]$Value) {
    if ($script:NoEnv) {
        Write-Info2 ("пропуск переменной {0} (-NoEnv)" -f $Name)
        return
    }
    $current = [Environment]::GetEnvironmentVariable($Name, "User")
    if ($current -eq $Value) { return }
    if ($script:Dry) {
        Write-Info2 ("переменная {0} = {1}" -f $Name, $Value)
        return
    }
    [Environment]::SetEnvironmentVariable($Name, $Value, "User")
    Set-Item -Path ("Env:" + $Name) -Value $Value -ErrorAction SilentlyContinue
    Write-Ok ("{0} = {1}" -f $Name, $Value)
    Add-Log "env $Name=$Value"
}

function Add-UserPath([string]$Directory) {
    if ($NoPath) { return }
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (-not $userPath) { $userPath = "" }
    $parts = $userPath.Split(";") | Where-Object { $_ -and $_.Trim() -ne "" }
    foreach ($part in $parts) {
        if ($part.Trim().TrimEnd("\") -ieq $Directory.TrimEnd("\")) {
            Write-Skip "PATH уже содержит $Directory"
            return
        }
    }
    if ($script:Dry) {
        Write-Info2 ("добавить в PATH: {0}" -f $Directory)
        return
    }
    $newPath = ($userPath.TrimEnd(";") + ";" + $Directory).TrimStart(";")
    [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
    $env:Path = $env:Path + ";" + $Directory
    Write-Ok ("в PATH добавлен {0}" -f $Directory)
    Add-Log "PATH += $Directory"
}

# --------------------------------------------------------------------------- #
#  Основные шаги
# --------------------------------------------------------------------------- #
function Show-Banner {
    Write-Host ""
    Write-Host "  cppdecomp — декомпиляция C++ вместе с локальным ИИ" -ForegroundColor Cyan
    Write-Host "  установщик: сам инструмент + декомпиляторы + локальная модель" -ForegroundColor DarkGray
    Write-Host ""
}

function Resolve-InstallDir {
    if (-not $InstallDir) {
        $InstallDir = Join-Path $env:LOCALAPPDATA "cppdecomp"
    }
    $script:InstallDirPath = [System.IO.Path]::GetFullPath([Environment]::ExpandEnvironmentVariables($InstallDir))
    $script:ToolsDir = Join-Path $script:InstallDirPath "tools"
    $script:BinDir = Join-Path $script:InstallDirPath "bin"
    $script:JdkMajor = Get-RequiredJdkMajor
    Write-Host ("  Каталог установки : {0}" -f $script:InstallDirPath) -ForegroundColor Gray
    Write-Host ("  Доп. инструменты  : {0}" -f $script:ToolsDir) -ForegroundColor Gray
    Write-Host ("  JDK для Ghidra    : {0}" -f $script:JdkMajor) -ForegroundColor Gray
}

function Install-App {
    Write-Step "Установка cppdecomp"
    $target = $script:InstallDirPath
    $source = $script:Root
    if ($script:Dry) {
        Write-Info2 ("скопировать {0} -> {1}" -f $source, $target)
    } elseif ((Resolve-Path $source).Path -ne (Resolve-Path $target -ErrorAction SilentlyContinue).Path) {
        New-Item -ItemType Directory -Force -Path $target | Out-Null
        foreach ($item in @("cppdecomp", "examples", "README.md", "pyproject.toml")) {
            $from = Join-Path $source $item
            if (Test-Path $from) {
                Copy-Item $from -Destination $target -Recurse -Force
            }
        }
        # установщик копируем без vendor/offline: там может лежать Ghidra на 550 МБ,
        # а установленной копии она не нужна
        $installerSrc = Join-Path $source "installer"
        if (Test-Path $installerSrc) {
            $installerDst = Join-Path $target "installer"
            New-Item -ItemType Directory -Force -Path $installerDst | Out-Null
            Get-ChildItem $installerSrc -File -ErrorAction SilentlyContinue |
                Copy-Item -Destination $installerDst -Force -ErrorAction SilentlyContinue
            New-Item -ItemType Directory -Force -Path (Join-Path $installerDst "offline") | Out-Null
        }
        Write-Ok "файлы скопированы"
    } else {
        Write-Skip "запуск из каталога установки"
    }

    # лаунчер
    if (-not $script:Dry) {
        New-Item -ItemType Directory -Force -Path $script:BinDir | Out-Null
    }
    $launcher = @'
@echo off
setlocal
set "CPPDECOMP_HOME=%~dp0.."
set "PYTHONPATH=%CPPDECOMP_HOME%;%PYTHONPATH%"
where python >nul 2>&1
if errorlevel 1 (
  where py >nul 2>&1
  if errorlevel 1 (
    echo [!] Python не найден. Запустите установщик: "%CPPDECOMP_HOME%\installer\install.cmd"
    exit /b 9009
  )
  py -3 -X utf8 -m cppdecomp %*
) else (
  python -X utf8 -m cppdecomp %*
)
'@
    if ($script:Dry) {
        Write-Info2 ("создать {0}\cppdecomp.cmd" -f $script:BinDir)
    } else {
        Set-Content -Path (Join-Path $script:BinDir "cppdecomp.cmd") -Value $launcher -Encoding ASCII
        Write-Ok "лаунчер: $script:BinDir\cppdecomp.cmd"
    }
    Add-UserPath $script:BinDir
}

function Get-Plan {
    $all = @("python", "ollama", "model", "jdk", "ghidra", "llvm", "cmake", "retdec", "msvc", "mock")
    $recommended = @("python", "ollama", "model", "jdk", "ghidra", "llvm", "cmake")

    if ($Only) {
        $plan = @()
        foreach ($part in $Only.Split(",")) {
            $key = $part.Trim().ToLower()
            if ($key -eq "recommended") { $plan += $recommended }
            elseif ($key -eq "all") { $plan += $all }
            elseif ($all -contains $key) { $plan += $key }
            else { Write-Warn2 ("неизвестный компонент: {0}" -f $key) }
        }
        return ($plan | Select-Object -Unique)
    }
    if ($All) { return $all }
    if ($Recommended) { return $recommended }
    return $recommended
}

function Confirm-Plan($plan) {
    if ($Yes -or $script:Dry) { return $true }
    Write-Host ""
    Write-Host "  Что будем устанавливать:" -ForegroundColor White
    foreach ($key in $plan) {
        $mark = "[ ]"
        if (Test-Component $key) { $mark = "[+]" }
        Write-Host ("    {0} {1}" -f $mark, (Get-ComponentTitle $key))
    }
    Write-Host ""
    Write-Host "  [+] уже установлено, [ ] будет установлено" -ForegroundColor DarkGray
    return (Ask-YesNo "Продолжить?" $true)
}

function Invoke-Plan($plan) {
    $script:TotalSteps = $plan.Count
    foreach ($key in $plan) {
        $script:DoneSteps++
        Write-Step ("[{0}/{1}] {2}" -f $script:DoneSteps, $script:TotalSteps, (Get-ComponentTitle $key))
        if (Test-Component $key) {
            Write-Skip "уже установлено"
            continue
        }
        $ok = Install-Component $key
        if ($script:Dry) {
            Write-Info2 "план: компонент будет установлен"
            continue
        }
        if ($ok) {
            Write-Ok "готово"
        } else {
            Write-Warn2 "не удалось установить автоматически"
            Add-Log ("FAILED: " + $key)
        }
    }
}

function Set-DefaultEnv {
    Write-Step "Настройка окружения"
    $ghidra = Get-GhidraHome
    if ($ghidra) { Set-EnvVar "GHIDRA_HOME" $ghidra }

    $javaInfo = Get-JavaInfo
    if ($javaInfo) {
        Set-EnvVar "JAVA_HOME" $javaInfo.Home
    } else {
        $anyJava = Find-Exe "java"
        if ($anyJava) {
            Write-Warn2 ("найден Java без версии {0} (Ghidra требует JDK {0}+) — JAVA_HOME не меняю" -f $script:JdkMajor)
        }
    }

    $ollama = Get-OllamaExe
    if ($ollama) {
        Set-EnvVar "CPPDECOMP_AI_URL" "http://127.0.0.1:11434"
        if (-not $NoModel) {
            Set-EnvVar "CPPDECOMP_AI_MODEL" $script:Model
        }
    } else {
        Write-Skip "Ollama не найдена — ИИ будет в эвристическом режиме"
    }
}

function New-Shortcut {
    if ($NoShortcut) { return }
    if ($script:Dry) {
        Write-Info2 "создать ярлык на рабочем столе"
        return
    }
    try {
        $desktop = [Environment]::GetFolderPath("Desktop")
        $shell = New-Object -ComObject WScript.Shell
        $link = $shell.CreateShortcut((Join-Path $desktop "cppdecomp.lnk"))
        $link.TargetPath = Join-Path $script:BinDir "cppdecomp.cmd"
        $link.WorkingDirectory = $script:InstallDirPath
        $link.Description = "cppdecomp — AI-декомпиляция C++"
        $link.Save()
        Write-Ok "ярлык на рабочем столе: cppdecomp.lnk"
    } catch {
        Write-Warn2 "не удалось создать ярлык: $($_.Exception.Message)"
    }
}

function Show-FinalStatus {
    Write-Head "Итог"
    $rows = @(
        @{ Name = "Python"; Value = (Get-PythonExe) },
        @{ Name = "Ollama"; Value = (Get-OllamaExe) },
        @{ Name = "Ghidra"; Value = (Get-GhidraHome) },
        @{ Name = "JDK"; Value = (Get-JavaExe) },
        @{ Name = "objdump"; Value = (Get-ObjdumpExe) },
        @{ Name = "RetDec"; Value = (Get-RetdecExe) },
        @{ Name = "CMake"; Value = (Get-CmakeExe) },
        @{ Name = "MSVC"; Value = $(if (Get-MsvcInfo) { "да" } else { "" }) }
    )
    foreach ($row in $rows) {
        if ($row.Value) {
            Write-Host ("  [+] {0,-10} {1}" -f $row.Name, $row.Value) -ForegroundColor Green
        } else {
            Write-Host ("  [ ] {0,-10} нет" -f $row.Name) -ForegroundColor DarkGray
        }
    }

    if ($script:Dry) {
        Write-Host ""
        Write-Host "  Это был пробный прогон (-DryRun), ничего не изменено." -ForegroundColor Yellow
        return
    }

    Write-Host ""
    Write-Host "  Готово. Дальше:" -ForegroundColor White
    Write-Host ""
    Write-Host "    cppdecomp doctor                     # проверка окружения" -ForegroundColor Gray
    Write-Host "    cppdecomp run app.exe -o out         # декомпиляция с локальным ИИ" -ForegroundColor Gray
    Write-Host "    cppdecomp run dumps\ --backend import" -ForegroundColor Gray
    Write-Host "    cppdecomp mock-ai                    # демо-ИИ, если модель не скачана" -ForegroundColor Gray
    Write-Host ""
    Write-Host "  Если команда cppdecomp не находится — откройте новое окно терминала." -ForegroundColor DarkYellow
    if ($script:Log.Count -gt 0) {
        $logPath = Join-Path $script:InstallDirPath "install.log"
        if (-not $script:Dry) {
            ($script:Log -join "`r`n") | Set-Content -Path $logPath -Encoding UTF8
            Write-Host ("  Журнал: {0}" -f $logPath) -ForegroundColor DarkGray
        }
    }
}

function Show-Status {
    Write-Head "Что уже установлено"
    $keys = @("python", "ollama", "model", "jdk", "ghidra", "llvm", "cmake", "retdec", "msvc", "mock")
    foreach ($key in $keys) {
        if (Test-Component $key) {
            Write-Host ("  [+] {0}" -f (Get-ComponentTitle $key)) -ForegroundColor Green
        } else {
            Write-Host ("  [ ] {0}" -f (Get-ComponentTitle $key)) -ForegroundColor DarkGray
        }
    }
    Write-Host ""
    $vendor = Get-VendoredGhidra
    if ($vendor) {
        $ver = Get-GhidraVersion $vendor.Path
        Write-Host ("  Своя Ghidra : {0} {1}" -f $vendor.Path, $ver) -ForegroundColor Cyan
        Write-Host "  Будет развёрнута из vendor — без скачивания." -ForegroundColor DarkGray
    } else {
        Write-Host "  Своя Ghidra : не найдена" -ForegroundColor DarkGray
        Write-Host "  Подготовить: tools\prepare_ghidra.ps1  (скачает и положит в installer\vendor)" -ForegroundColor DarkGray
    }
    Write-Host ""
    Write-Host ("  Каталог установки: {0}" -f (Join-Path $env:LOCALAPPDATA "cppdecomp")) -ForegroundColor Gray
    Write-Host "  Доустановить: .\install.cmd -Only ghidra,llvm   (или -All)" -ForegroundColor Gray
}

# --------------------------------------------------------------------------- #
#  Точка входа
# --------------------------------------------------------------------------- #
if ($Help) {
    Get-Help $MyInvocation.MyCommand.Path -Detailed
    exit 0
}

Show-Banner
Resolve-InstallDir

if ($Status) {
    Show-Status
    exit 0
}

if ($Vendor) {
    Write-Step "Своя Ghidra: загрузка с GitHub в installer\vendor"
    if ($script:Dry) {
        Write-Info2 "будет скачан последний релиз Ghidra (*_PUBLIC_*.zip) в installer\vendor"
    } else {
        $existingVendor = Get-VendoredGhidra
        if ($existingVendor) {
            Write-Skip ("уже есть: {0}" -f $existingVendor.Path)
        } elseif (-not (Save-GhidraToVendor)) {
            Write-Err2 "не удалось подготовить свою Ghidra"
            exit 1
        }
    }
}

$plan = Get-Plan
if ($Skip.Count -gt 0) {
    $plan = $plan | Where-Object { $Skip -notcontains $_ }
}
if (-not $plan -or $plan.Count -eq 0) {
    Write-Err2 "нечего устанавливать"
    exit 1
}

if (-not (Confirm-Plan $plan)) {
    Write-Host "  Отменено." -ForegroundColor Yellow
    exit 1
}

if ($script:Dry) {
    Write-Host ""
    Write-Host "  ПРОБНЫЙ ПРОГОН: ничего не будет изменено" -ForegroundColor Yellow
}

Install-App
Invoke-Plan $plan
Set-DefaultEnv
New-Shortcut
Show-FinalStatus

if ($script:Dry) { exit 0 }
exit 0
