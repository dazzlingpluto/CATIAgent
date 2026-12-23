param(
    [switch]$Check,
    [switch]$OfferSetup,
    [switch]$ResolvePython
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'python_env.ps1')
Set-Location -LiteralPath $ProjectRoot

if ($ResolvePython) {
    # The graphical launcher needs only the checked interpreter path on stdout.
    [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    $python = Find-CATIAgentPython 6>$null
    if (-not $python) { exit 3 }
    [Console]::WriteLine($python)
    exit 0
}

$python = Find-CATIAgentPython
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
Write-Host "[CATIAgent] Python: $python"
if ($Check) {
    Write-Host '[CATIAgent] Python 与项目依赖版本检查通过。未启动桌面端或 CATIA。'
    exit 0
}

$env:PYTHONUTF8 = '1'
& $python -m desktop.app
exit $LASTEXITCODE
