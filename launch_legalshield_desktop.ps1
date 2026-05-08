$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$venvRoot = Join-Path $PSScriptRoot ".venv"
$hashFile = Join-Path $PSScriptRoot ".venv\requirements.sha256"
$installLog = Join-Path $PSScriptRoot ".venv\install.log"
$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$streamlitExe = Join-Path $PSScriptRoot ".venv\Scripts\streamlit.exe"
$preferredPort = 8501
$appPort = $null
$appUrl = ""

function Fail-Launch {
    param(
        [string]$Message,
        [string]$Detail = ""
    )
    Write-Host "[ERROR] $Message" -ForegroundColor Red
    if ($Detail) {
        Write-Host "[INFO] $Detail" -ForegroundColor Yellow
    }
    exit 1
}

function Get-PythonCommand {
    $candidates = New-Object System.Collections.Generic.List[object]

    $pyCmd = Get-Command py -ErrorAction SilentlyContinue
    if ($pyCmd) {
        $pyList = & $pyCmd.Source -0p 2>$null
        foreach ($line in $pyList) {
            if ($line -match '(-?3\.\d+).*?([A-Za-z]:\\.*python(?:w)?\.exe)') {
                $versionText = $matches[1].TrimStart('-')
                $pathText = $matches[2]
                if (Test-Path -LiteralPath $pathText) {
                    $candidates.Add(
                        [pscustomobject]@{
                            FilePath = $pathText
                            Arguments = @()
                            Label = $pathText
                            Version = [version]$versionText
                        }
                    )
                }
            }
        }
    }

    $pythonCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pythonCmd) {
        try {
            $pythonVersionText = (& $pythonCmd.Source -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')").Trim()
            if ($pythonVersionText) {
                $candidates.Add(
                    [pscustomobject]@{
                        FilePath = $pythonCmd.Source
                        Arguments = @()
                        Label = $pythonCmd.Source
                        Version = [version]$pythonVersionText
                    }
                )
            }
        } catch {
        }
    }

    $commonPatterns = @(
        (Join-Path $env:LocalAppData "Programs\Python\Python*\python.exe"),
        (Join-Path $env:LocalAppData "Python\pythoncore-*\python.exe"),
        (Join-Path $env:ProgramFiles "Python*\python.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Python*\python.exe")
    ) | Where-Object { $_ }

    foreach ($pattern in $commonPatterns) {
        Get-ChildItem -Path $pattern -ErrorAction SilentlyContinue | ForEach-Object {
            try {
                $versionText = (& $_.FullName -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')").Trim()
                if ($versionText) {
                    $candidates.Add(
                        [pscustomobject]@{
                            FilePath = $_.FullName
                            Arguments = @()
                            Label = $_.FullName
                            Version = [version]$versionText
                        }
                    )
                }
            } catch {
            }
        }
    }

    $uniqueCandidates = $candidates |
        Sort-Object FilePath -Unique |
        Where-Object { $_.Version.Major -eq 3 -and $_.Version.Minor -ge 11 }

    if (-not $uniqueCandidates) {
        return $null
    }

    $preferred = $uniqueCandidates |
        Sort-Object `
            @{ Expression = { if ($_.Version.Minor -in @(11, 12, 13)) { 0 } else { 1 } } }, `
            @{ Expression = { -$_.Version.Major } }, `
            @{ Expression = { -$_.Version.Minor } }, `
            @{ Expression = { -$_.Version.Build } } |
        Select-Object -First 1

    return $preferred
}

function Invoke-LoggedProcess {
    param(
        [string]$FilePath,
        [string[]]$Arguments,
        [string]$LogPath
    )
    $output = & $FilePath @Arguments 2>&1
    if ($LogPath) {
        $output | Out-File -FilePath $LogPath -Encoding utf8 -Append
    }
    return $LASTEXITCODE
}

function Test-VenvHealthy {
    param(
        [string]$PythonPath
    )
    if (-not (Test-Path -LiteralPath $PythonPath)) {
        return $false
    }

    try {
        $null = & $PythonPath -c "import sys; print(sys.executable)" 2>$null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Reset-Venv {
    if (Test-Path -LiteralPath $venvRoot) {
        Write-Host "[INFO] Existing .venv is invalid for this machine. Rebuilding..."
        Remove-Item -LiteralPath $venvRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Get-AvailablePort {
    param(
        [int]$StartPort = 8501,
        [int]$MaxAttempts = 20
    )

    for ($port = $StartPort; $port -lt ($StartPort + $MaxAttempts); $port++) {
        $listener = $null
        try {
            $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $port)
            $listener.Start()
            $listener.Stop()
            return $port
        } catch {
            if ($listener) {
                try { $listener.Stop() } catch {}
            }
        }
    }

    return $null
}

$pythonCommand = Get-PythonCommand
if (-not $pythonCommand) {
    Fail-Launch "Python 3.11+ was not found." "Install Python 3.11, 3.12, or 3.13, enable Add Python to PATH, then run the launcher again."
}

if (-not (Test-VenvHealthy -PythonPath $venvPython)) {
    Reset-Venv
}

if (-not (Test-Path -LiteralPath $venvPython)) {
    Write-Host "[1/5] Creating virtual environment..."
    Write-Host "[INFO] Using Python $($pythonCommand.Version.ToString()) from $($pythonCommand.FilePath)"
    & $pythonCommand.FilePath @($pythonCommand.Arguments + @("-m", "venv", ".venv"))
    if ($LASTEXITCODE -ne 0) {
        Fail-Launch "Failed to create virtual environment." "Possible causes: broken Python installation, insufficient permissions, or low disk space."
    }
}

Write-Host "[2/5] Checking dependency status..."
New-Item -ItemType Directory -Path $venvRoot -Force | Out-Null

if (-not (Test-VenvHealthy -PythonPath $venvPython)) {
    Reset-Venv
    Write-Host "[2/5] Recreating virtual environment for current machine..."
    & $pythonCommand.FilePath @($pythonCommand.Arguments + @("-m", "venv", ".venv"))
    if ($LASTEXITCODE -ne 0) {
        Fail-Launch "Failed to rebuild virtual environment." "The copied .venv likely points to another machine's Python path."
    }
}

$reqHash = (Get-FileHash -LiteralPath (Join-Path $PSScriptRoot "requirements.txt") -Algorithm SHA256).Hash
$installedHash = ""
if (Test-Path -LiteralPath $hashFile) {
    $installedHash = (Get-Content -LiteralPath $hashFile -ErrorAction SilentlyContinue | Select-Object -First 1).Trim()
}

$needInstall = $true
if ((Test-Path -LiteralPath $streamlitExe) -and $reqHash -eq $installedHash) {
    $needInstall = $false
}

if ($needInstall) {
    Write-Host "[3/5] Installing or updating dependencies..."
    "===== 合同审查官 install log =====" | Out-File -FilePath $installLog -Encoding utf8
    "Time: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')" | Out-File -FilePath $installLog -Encoding utf8 -Append
    "Python: $($pythonCommand.Label)" | Out-File -FilePath $installLog -Encoding utf8 -Append
    "" | Out-File -FilePath $installLog -Encoding utf8 -Append

    $pipUpgradeCode = Invoke-LoggedProcess -FilePath $venvPython -Arguments @("-m", "pip", "install", "--upgrade", "pip") -LogPath $installLog
    if ($pipUpgradeCode -ne 0) {
        Fail-Launch "pip upgrade failed." "See .venv\install.log for details. Check network, permissions, or pip environment."
    }

    $installCode = Invoke-LoggedProcess -FilePath $venvPython -Arguments @("-m", "pip", "install", "-r", "requirements.txt") -LogPath $installLog
    if ($installCode -ne 0) {
        Fail-Launch "Dependency installation failed." "See .venv\install.log for details. Common causes: network timeout, incompatible Python version, insufficient permissions, or antivirus blocking."
    }

    Set-Content -LiteralPath $hashFile -Value $reqHash -Encoding ascii
} else {
    Write-Host "[3/5] Dependencies unchanged, skipping reinstall."
}

$appPort = Get-AvailablePort -StartPort $preferredPort -MaxAttempts 30
if (-not $appPort) {
    Fail-Launch "No available local port was found." "Ports from 8501 to 8530 are all occupied. Close another app or widen the search range."
}
$appUrl = "http://localhost:$appPort"
if ($appPort -ne $preferredPort) {
    Write-Host "[INFO] Port $preferredPort is busy. Using port $appPort instead."
}

Write-Host "[4/5] Preparing browser launch..."
Start-Job -ScriptBlock {
    param($url)
    Start-Sleep -Seconds 6
    Start-Process $url
} -ArgumentList $appUrl | Out-Null

Write-Host "[5/5] Starting 合同审查官..."
Write-Host "[URL] $appUrl"
& $venvPython -m streamlit run main.py --server.headless true --server.port $appPort
