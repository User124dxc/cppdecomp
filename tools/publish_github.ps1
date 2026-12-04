<#
.SYNOPSIS
    Публикация cppdecomp на GitHub: создаёт репозиторий, пушит код, создаёт релиз
    и загружает архив дистрибутива (с вложенной Ghidra) как asset релиза.

.DESCRIPTION
    Нужен personal access token с правом "repo" (classic) или "Contents: Read and write"
    (fine-grained). Токен берётся из -Token, $env:GITHUB_TOKEN или $env:GH_TOKEN.

    Архив (541 МБ) нельзя положить в git — GitHub ограничивает файлы 100 МБ,
    поэтому он загружается как asset релиза (лимит 2 ГБ).

.EXAMPLE
    $env:GITHUB_TOKEN = "ghp_..."
    .\tools\publish_github.ps1

.EXAMPLE
    .\tools\publish_github.ps1 -Repo cppdecomp -Private -DryRun   # что будет сделано
#>
[CmdletBinding()]
param(
    [string]$Repo = "cppdecomp",
    [string]$Token = "",
    [string]$Tag = "v1.0.0",
    [string]$ZipPath = "",
    [string]$Description = "AI-assisted C++ decompilation: Ghidra/RetDec/objdump/dumpbin + local LLM",
    [switch]$Private,
    [switch]$NoCode,
    [switch]$NoRelease,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Root = Split-Path -Parent $PSScriptRoot
if (-not $ZipPath) { $ZipPath = Join-Path $Root "dist\cppdecomp-bundle.zip" }

function Write-Step([string]$Text) { Write-Host ""; Write-Host ("== " + $Text) -ForegroundColor Cyan }
function Write-Ok([string]$Text) { Write-Host ("  [+] " + $Text) -ForegroundColor Green }
function Write-Info([string]$Text) { Write-Host ("      " + $Text) -ForegroundColor Gray }
function Write-Warn2([string]$Text) { Write-Host ("  [!] " + $Text) -ForegroundColor Yellow }
function Write-Err2([string]$Text) { Write-Host ("  [x] " + $Text) -ForegroundColor Red }

# --------------------------------------------------------------------------- #
#  Токен и проверка
# --------------------------------------------------------------------------- #
if (-not $Token) { $Token = $env:GITHUB_TOKEN }
if (-not $Token) { $Token = $env:GH_TOKEN }

Write-Host ""
Write-Host "  Публикация cppdecomp на GitHub" -ForegroundColor Cyan

if (-not $Token -and -not $DryRun) {
    Write-Err2 "не найден GitHub-токен"
    Write-Info "создайте classic token с правом repo: https://github.com/settings/tokens/new"
    Write-Info "затем:  `$env:GITHUB_TOKEN = 'ghp_...'   и повторите"
    Write-Info "или:    .\tools\publish_github.ps1 -Token ghp_..."
    exit 2
}
if (-not $Token) { $Token = "ghp_dryrun_placeholder" }
if ($Token -notmatch "^(gh[pousr]_|github_pat_)") {
    Write-Warn2 "токен не похож на GitHub-token (ожидается ghp_/github_pat_...)"
}

$headers = @{
    Authorization          = "token $Token"
    "User-Agent"           = "cppdecomp-publisher"
    Accept                 = "application/vnd.github+json"
    "X-GitHub-Api-Version" = "2022-11-28"
}

function Api([string]$Method, [string]$Url, $Body = $null) {
    $params = @{
        Method      = $Method
        Uri         = $Url
        Headers     = $headers
        ErrorAction = "Stop"
    }
    if ($null -ne $Body) {
        $params["Body"] = ($Body | ConvertTo-Json -Depth 5)
        $params["ContentType"] = "application/json"
    }
    return Invoke-RestMethod @params
}

# --------------------------------------------------------------------------- #
#  Кто мы и что публикуем
# --------------------------------------------------------------------------- #
if ($DryRun) {
    Write-Step "ПРОБНЫЙ ПРОГОН"
} else {
    Write-Step "Проверка токена"
    try {
        $me = Api "GET" "https://api.github.com/user"
    } catch {
        Write-Err2 ("GitHub не принял токен: {0}" -f $_.Exception.Message)
        exit 2
    }
    $script:Owner = $me.login
    Write-Ok ("аккаунт: {0}" -f $script:Owner)
}

if (-not $script:Owner) { $script:Owner = "<ваш-логин>" }
$repoUrl = "https://github.com/$($script:Owner)/$Repo"
$apiRepo = "https://api.github.com/repos/$($script:Owner)/$Repo"

Write-Info ("репозиторий: {0}" -f $repoUrl)
Write-Info ("приватный  : {0}" -f [bool]$Private)
if (-not $NoRelease) {
    if (-not (Test-Path $ZipPath)) {
        Write-Err2 ("нет архива: {0}" -f $ZipPath)
        Write-Info "соберите его: tools\make_bundle.ps1 -Zip"
        exit 1
    }
    $zipItem = Get-Item $ZipPath
    Write-Info ("архив      : {0} ({1:N0} МБ)" -f $zipItem.Name, ($zipItem.Length / 1MB))
}

if ($DryRun) {
    Write-Step "План"
    Write-Info "1. GET  /user                              — определить логин"
    Write-Info "2. POST /user/repos                        — создать $Repo (если нет)"
    Write-Info "3. git init/add/commit/push                — залить код в main"
    Write-Info "4. POST /repos/.../releases                — создать релиз $Tag"
    Write-Info "5. POST uploads.github.com/.../assets      — загрузить $(Split-Path $ZipPath -Leaf)"
    Write-Host ""
    Write-Host "  Ничего не изменено (DryRun)." -ForegroundColor Yellow
    exit 0
}

# --------------------------------------------------------------------------- #
#  Репозиторий
# --------------------------------------------------------------------------- #
Write-Step "Репозиторий"
$repoExists = $true
try {
    $repoInfo = Api "GET" $apiRepo
} catch {
    $repoExists = $false
}
if (-not $repoExists) {
    Write-Info "создаю $Repo ..."
    $repoInfo = Api "POST" "https://api.github.com/user/repos" @{
        name        = $Repo
        description = $Description
        private     = [bool]$Private
        has_issues  = $true
        auto_init   = $false
    }
    Write-Ok ("создан: {0}" -f $repoInfo.html_url)
} else {
    Write-Ok ("уже существует: {0}" -f $repoInfo.html_url)
}

# --------------------------------------------------------------------------- #
#  Код
# --------------------------------------------------------------------------- #
if (-not $NoCode) {
    Write-Step "Публикация кода"
    Push-Location $Root
    try {
        if (-not (Test-Path (Join-Path $Root ".git"))) {
            & git init -b main | Out-Null
            Write-Info "git init"
        }
        & git add -A | Out-Null
        & git diff --cached --quiet
        if ($LASTEXITCODE -ne 0) {
            & git -c user.name="cppdecomp" -c user.email="cppdecomp@users.noreply.github.com" `
                commit -m "cppdecomp 1.0.0: AI-декомпиляция C++ с локальным ИИ" | Out-Null
            Write-Info "создан коммит"
        } else {
            Write-Info "изменений нет"
        }

        $remoteUrl = "https://github.com/$($script:Owner)/$Repo.git"
        $existing = (& git remote 2>$null) -split "\s+"
        if ($existing -contains "origin") {
            & git remote set-url origin $remoteUrl
        } else {
            & git remote add origin $remoteUrl
        }

        $basic = [Convert]::ToBase64String(
            [Text.Encoding]::ASCII.GetBytes("x-access-token:$Token"))
        Write-Info "git push (может занять минуту)..."
        & git -c "http.extraHeader=AUTHORIZATION: basic $basic" `
            push --set-upstream origin HEAD:main 2>&1 | ForEach-Object { Write-Info "$_" }
        if ($LASTEXITCODE -ne 0) {
            Write-Err2 "git push не удался"
            exit 1
        }
        Write-Ok ("код загружен: {0}" -f $repoUrl)
    } finally {
        Pop-Location
    }
}

# --------------------------------------------------------------------------- #
#  Релиз и архив
# --------------------------------------------------------------------------- #
if ($NoRelease) {
    Write-Step "Релиз пропущен (-NoRelease)"
} else {
    Write-Step "Релиз $Tag"
    $release = $null
    try {
        $release = Api "GET" "$apiRepo/releases/tags/$Tag"
        Write-Ok "релиз уже есть"
    } catch {
        $notes = @"
Автоматическая декомпиляция C++ вместе с локальным ИИ.

В архиве: программа, установщик и своя сборка Ghidra 12.2 (543 МБ) — установка
не требует интернета для Ghidra.

Быстрый старт:
  1. Распакуйте архив
  2. installer\install.cmd
  3. cppdecomp run app.exe -o out

Подробности — в README.md и КАК-УСТАНОВИТЬ.txt.
"@
        $release = Api "POST" "$apiRepo/releases" @{
            tag_name         = $Tag
            target_commitish = "main"
            name             = "cppdecomp $Tag"
            body             = $notes
            draft            = $false
            prerelease       = $false
        }
        Write-Ok ("релиз создан: {0}" -f $release.html_url)
    }

    Write-Step "Загрузка архива"
    $assetName = Split-Path $ZipPath -Leaf
    $existingAssets = @()
    try {
        $existingAssets = Api "GET" "$apiRepo/releases/$($release.id)/assets"
    } catch { }
    if ($existingAssets -and ($existingAssets.name -contains $assetName)) {
        Write-Warn2 "asset $assetName уже загружен — пропускаю"
    } else {
        $uploadUrl = "https://uploads.github.com/repos/$($script:Owner)/$Repo/releases/$($release.id)/assets?name=$assetName"
        $curl = Get-Command curl.exe -ErrorAction SilentlyContinue
        if ($curl) {
            Write-Info "curl, потоковая загрузка (прогресс ниже)..."
            & curl.exe --fail --progress-bar -X POST `
                -H "Authorization: token $Token" `
                -H "Content-Type: application/zip" `
                -H "User-Agent: cppdecomp-publisher" `
                --data-binary "@$ZipPath" $uploadUrl
            $code = $LASTEXITCODE
        } else {
            Write-Info "Invoke-WebRequest..."
            $resp = Invoke-WebRequest -Method Post -Uri $uploadUrl -Headers $headers `
                -ContentType "application/zip" -InFile $ZipPath -UseBasicParsing
            $code = 0
            if ($resp.StatusCode -ne 201) { $code = 1 }
        }
        if ($code -ne 0) {
            Write-Err2 ("загрузка не удалась (код {0}). Проверьте размер и права токена." -f $code)
            exit 1
        }
        $sizeMb = [math]::Round((Get-Item $ZipPath).Length / 1MB)
        Write-Ok ("загружено: {0} ({1} МБ)" -f $assetName, $sizeMb)
    }

    Write-Host ""
    Write-Host "  Готово:" -ForegroundColor White
    Write-Host ("    репозиторий : {0}" -f $repoUrl) -ForegroundColor Gray
    Write-Host ("    релиз       : {0}" -f $release.html_url) -ForegroundColor Gray
    Write-Host ("    скачать     : {0}/releases/download/{1}/{2}" -f $repoUrl, $Tag, $assetName) -ForegroundColor Gray
}
