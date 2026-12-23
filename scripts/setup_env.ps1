$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'python_env.ps1')
Set-Location -LiteralPath $ProjectRoot
$env:PYTHONUTF8 = '1'
if ([Console]::IsOutputRedirected) {
    [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    $OutputEncoding = [Console]::OutputEncoding
}

if (-not (Test-Path -LiteralPath $ProjectPython -PathType Leaf)) {
    $venv = Join-Path $ProjectRoot '.venv'
    if (Test-Path -LiteralPath $venv) {
        throw '已有 .venv 目录，但找不到 Scripts\python.exe。请先检查该目录，安装程序不会将其覆盖。'
    }
    $launcher = Get-Command -Name py.exe -CommandType Application -ErrorAction SilentlyContinue
    $base = $null
    $options = @()
    if ($env:CATIAGENT_PYTHON) { $base = Find-CATIAgentPython -BaseOnly }
    $localPython = Join-Path $ProjectRoot '.python311\python.exe'
    if (-not $base -and (Test-Path -LiteralPath $localPython -PathType Leaf)) {
        & $localPython -B $EnvironmentCheck --base-only
        if ($LASTEXITCODE -eq 0) { $base = $localPython }
    }
    if (-not $base -and $launcher) {
        foreach ($version in '-3.11', '-3') {
            & $launcher.Source $version -B $EnvironmentCheck --base-only
            if ($LASTEXITCODE -eq 0) {
                $base = $launcher.Source
                $options += $version
                break
            }
        }
    }
    if (-not $base) { $base = Find-CATIAgentPython -BaseOnly }
    if (-not $base) {
        throw '请安装 Windows 64 位 Python 3.11 和 Python Launcher，或将 CATIAGENT_PYTHON 设为 python.exe 的完整路径。'
    }
    Write-Host '[CATIAgent] 在当前项目中创建 .venv ...'
    & $base @options -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw '创建 .venv 失败。' }
}

& $ProjectPython -B $EnvironmentCheck --base-only
if ($LASTEXITCODE -ne 0) { throw '项目 .venv 中的 Python 不兼容。' }
Write-Host '[CATIAgent] 将 requirements.txt 中的依赖安装到项目 .venv ...'
& $ProjectPython -m pip install -r (Join-Path $ProjectRoot 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw '安装失败，请检查上面的 pip 提示和网络连接。' }
& $ProjectPython -B $EnvironmentCheck
if ($LASTEXITCODE -ne 0) { throw '安装后依赖检查未通过。' }

& $ProjectPython -c 'from backend.config import ensure_workspace; ensure_workspace()'
if ($LASTEXITCODE -ne 0) { throw '工作区初始化失败，请检查项目所在目录的写入权限。' }
Write-Host '[CATIAgent] 安装完成。双击项目根目录的 CATIAgent.exe 即可使用。'
