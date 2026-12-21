param(
    [switch]$Check,
    [switch]$OfferSetup
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'python_env.ps1')
Set-Location -LiteralPath $ProjectRoot

$python = Find-WingMindPython
if (-not $python -and $OfferSetup -and -not $Check) {
    $answer = Read-Host '首次运行需要在项目 .venv 下安装依赖。现在联网安装吗？[Y/N]'
    if ($answer -match '^(y|yes|是)$') {
        & (Join-Path $PSScriptRoot 'setup_env.ps1')
        $python = $ProjectPython
    }
}
if (-not $python) {
    throw '未找到依赖完整的 Python 环境。请安装 Windows 64 位 Python 3.11，再执行 powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_env.ps1'
}
Write-Host "[WingMind] Python: $python"
if ($Check) {
    Write-Host '[WingMind] Python 与项目依赖版本检查通过。未启动桌面端或 CATIA。'
    exit 0
}

$env:PYTHONUTF8 = '1'
& $python -m desktop.app
exit $LASTEXITCODE
