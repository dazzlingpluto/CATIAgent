# Shared by the launcher and installer. Windows PowerShell 5.1 and PowerShell 7.
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$ProjectPython = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$EnvironmentCheck = Join-Path $PSScriptRoot 'check_env.py'

function Get-WingMindPythonCandidates {
    if ($env:WINGMIND_PYTHON) { $env:WINGMIND_PYTHON }
    $ProjectPython
    if ($env:VIRTUAL_ENV) { Join-Path $env:VIRTUAL_ENV 'Scripts\python.exe' }
    if ($env:CONDA_PREFIX) { Join-Path $env:CONDA_PREFIX 'python.exe' }
    Join-Path $HOME '.conda\envs\wingmind\python.exe'
    $registry = Join-Path $HOME '.conda\environments.txt'
    if (Test-Path -LiteralPath $registry -PathType Leaf) {
        foreach ($prefix in Get-Content -LiteralPath $registry -Encoding UTF8) {
            if ($prefix -match '[\\/]wingmind$') { Join-Path $prefix 'python.exe' }
        }
    }
    $command = Get-Command -Name python.exe -CommandType Application -ErrorAction SilentlyContinue
    if ($command -and $command.Source -notmatch '\\WindowsApps\\python.exe$') { $command.Source }
}

function Find-WingMindPython {
    param([switch]$BaseOnly)
    $check = @()
    if ($BaseOnly) { $check += '--base-only' }
    foreach ($exe in Get-WingMindPythonCandidates | Select-Object -Unique) {
        if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { continue }
        try {
            $result = & $exe -B $EnvironmentCheck @check
        } catch {
            Write-Host "[WingMind] Cannot start $exe" -ForegroundColor Yellow
            continue
        }
        if ($LASTEXITCODE -eq 0) { return $exe }
        Write-Host "[WingMind] $exe - $result" -ForegroundColor Yellow
    }
}
