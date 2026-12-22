param(
    [int]$Port = 8010,
    [string]$BindHost = "0.0.0.0",
    [string]$Python = "$env:LOCALAPPDATA\AI Edu 2.0\venv\Scripts\python.exe",
    [switch]$AllowPaid,
    # 经 Tailscale Serve 等方式访问时显式放行的主机/来源（逗号分隔），留空保持仅本机。
    [string]$AllowedHosts = "",
    [string]$AllowedOrigins = ""
)
$ErrorActionPreference = 'Stop'
if ($Port -lt 1024 -or $Port -gt 65535) { throw 'Invalid local port' }
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw 'Private Python environment not found; see services/api/README-v2.md'
}
$ApiRoot = Join-Path $PSScriptRoot '..\services\api'
$WorkspaceJudge = Join-Path $PSScriptRoot '..\..\.toolchains\training-judge'
$WorkspaceDependencies = Join-Path $WorkspaceJudge 'python-deps'
$TrainingDependencies = Join-Path $ApiRoot '.venv\training-runtime'
if (Test-Path -LiteralPath $TrainingDependencies -PathType Container) {
    $env:PYTHONPATH = (@($TrainingDependencies, $env:PYTHONPATH) | Where-Object { $_ }) -join [IO.Path]::PathSeparator
}
if (Test-Path -LiteralPath $WorkspaceDependencies -PathType Container) {
    $resolved = (Resolve-Path -LiteralPath $WorkspaceDependencies).ProviderPath
    $env:PYTHONPATH = (@($resolved, $env:PYTHONPATH) | Where-Object { $_ }) -join [IO.Path]::PathSeparator
}
if (Test-Path -LiteralPath (Join-Path $WorkspaceJudge 'runtime.json') -PathType Leaf) {
    try {
        & (Join-Path $PSScriptRoot 'start-training-judge.ps1') -ApplianceRoot $WorkspaceJudge
    } catch {
        Write-Warning "Training appliance unavailable: $($_.Exception.Message)"
    }
}
$env:AIEDU_ALLOW_PAID = if ($AllowPaid) { '1' } else { '0' }
$env:AIEDU_ENABLE_LEGACY_API = '0'
$env:AIEDU_START_WORKER = '1'
# Never reuse the old instance/port or its database. Defaults are repository-external.
# 参数未提供时继承用户级环境变量（setx AIEDU_V2_ALLOWED_HOSTS 等），不清除——
# 否则任何不带参数的重载都会把 tailnet 放行丢掉。当前 shell 环境缺失时再从注册表用户级读取，
# 兼容在 setx 之前启动的陈旧 shell 里执行本脚本的情况。
if (-not $env:AIEDU_V2_ALLOWED_HOSTS) {
    $u = [Environment]::GetEnvironmentVariable("AIEDU_V2_ALLOWED_HOSTS", "User")
    if ($u) { $env:AIEDU_V2_ALLOWED_HOSTS = $u }
}
if (-not $env:AIEDU_V2_ALLOWED_ORIGIN_HOSTS) {
    $u3 = [Environment]::GetEnvironmentVariable("AIEDU_V2_ALLOWED_ORIGIN_HOSTS", "User")
    if ($u3) { $env:AIEDU_V2_ALLOWED_ORIGIN_HOSTS = $u3 }
}
if (-not $env:CORS_ORIGINS) {
    $u2 = [Environment]::GetEnvironmentVariable("CORS_ORIGINS", "User")
    if ($u2) { $env:CORS_ORIGINS = $u2 }
}
if ($AllowedHosts) { $env:AIEDU_V2_ALLOWED_HOSTS = $AllowedHosts }
if ($AllowedOrigins) {
    $env:AIEDU_V2_ALLOWED_ORIGIN_HOSTS = $AllowedOrigins
    $extraCors = ($AllowedOrigins -split ',' | ForEach-Object { "https://$($_.Trim())" }) -join ','
    $env:CORS_ORIGINS = "http://127.0.0.1:3000,http://localhost:3000,http://127.0.0.1:3001,http://localhost:3001,app://obsidian.md,capacitor://localhost,$extraCors"
}
if ($env:DATABASE_URL -and $env:DATABASE_URL.Replace('\','/').Contains('/dsh/ai-edu/')) {
    throw 'Refusing the legacy workspace database'
}
Push-Location -LiteralPath $ApiRoot
try {
    # 默认绑定局域网以供 Reader 直接配对/同步；一般的 owner API 仍由
    # AIEDU_V2_ALLOWED_HOSTS 与 Origin/CSRF 校验限制在本机来源。
    # 不信任 X-Forwarded-*，避免经代理访问时破坏本机会话边界。
    & $Python -m uvicorn app.main:app --host $BindHost --port $Port --no-proxy-headers
    if ($LASTEXITCODE -ne 0) { throw "Backend exited with code $LASTEXITCODE" }
} finally {
    Pop-Location
}
