[CmdletBinding()]
param(
    [switch]$WithPot,
    [switch]$NoPot,
    [switch]$Here,
    [string]$InstallDir = ""
)

$ErrorActionPreference = "Stop"

$RepoUrl = "https://github.com/CK5515/MP3RIPPER.git"
$Branch = "master"
$AppName = "YouTube to MP3 Converter"

function Update-SessionPath {
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [Environment]::GetEnvironmentVariable("Path", "User")
    $extra = @(
        (Join-Path $env:USERPROFILE ".deno\bin"),
        (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links"),
        (Join-Path $env:ProgramFiles "Git\cmd"),
        $env:WINDIR
    )
    foreach ($pyRoot in @((Join-Path $env:LOCALAPPDATA "Programs\Python"), $env:ProgramFiles)) {
        if ($pyRoot -and (Test-Path $pyRoot)) {
            Get-ChildItem -Path $pyRoot -Filter "Python3*" -Directory -ErrorAction SilentlyContinue | ForEach-Object {
                $extra += $_.FullName
                $extra += (Join-Path $_.FullName "Scripts")
            }
        }
    }
    $wingetPkgs = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages"
    if (Test-Path $wingetPkgs) {
        Get-ChildItem -Path $wingetPkgs -Filter "Gyan.FFmpeg*" -Directory -ErrorAction SilentlyContinue | ForEach-Object {
            Get-ChildItem -Path $_.FullName -Filter "bin" -Directory -Recurse -ErrorAction SilentlyContinue | ForEach-Object {
                $extra += $_.FullName
            }
        }
    }
    $parts = @()
    foreach ($chunk in @($extra, ($user -split ";"), ($machine -split ";"))) {
        foreach ($p in $chunk) {
            if ($p -and ($parts -notcontains $p)) {
                $parts += $p
            }
        }
    }
    $env:Path = ($parts -join ";")
}

function Find-RealPython {
    $candidates = @(
        @{ Exe = "py"; Args = @("-3") },
        @{ Exe = "python"; Args = @() },
        @{ Exe = "python3"; Args = @() }
    )
    foreach ($cand in $candidates) {
        $cmd = Get-Command $cand.Exe -ErrorAction SilentlyContinue
        if (-not $cmd -or $cmd.Source -like "*WindowsApps*") { continue }
        try {
            $prevEap = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            $checkArgs = $cand.Args + @("-c", "import sys, venv, ensurepip; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)")
            & $cmd.Source @checkArgs 2>$null
            $rc = $LASTEXITCODE
            $ErrorActionPreference = $prevEap
            if ($rc -eq 0) {
                return $cand
            }
        } catch {
            $ErrorActionPreference = "Stop"
            continue
        }
    }
    return $null
}

function Install-WithWinget {
    param(
        [string]$PackageId,
        [string]$Label
    )
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "winget is not available. Please install $Label manually, then re-run this installer."
    }
    Write-Host "Installing $Label via winget..."
    & winget install --id $PackageId -e --source winget --accept-source-agreements --accept-package-agreements
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to install $Label via winget (exit code $LASTEXITCODE)."
    }
    Update-SessionPath
}

function Install-SystemPrereqs {
    Update-SessionPath

    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        Install-WithWinget -PackageId "Git.Git" -Label "Git"
    }
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        throw "Git is still not available on PATH. Restart your terminal and re-run."
    }
    Write-Host "[OK] Git found"

    if (-not (Find-RealPython)) {
        Install-WithWinget -PackageId "Python.Python.3.12" -Label "Python 3.12"
    }
    if (-not (Find-RealPython)) {
        throw "Python 3.10+ (with venv) is still not available. Restart your terminal and re-run."
    }
    Write-Host "[OK] Python 3 found"

    if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
        Install-WithWinget -PackageId "Gyan.FFmpeg" -Label "FFmpeg"
    }
    if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
        Write-Warning "FFmpeg was not detected on PATH yet. Restart your terminal after install if MP3 conversion fails."
    } else {
        Write-Host "[OK] FFmpeg found"
    }

    if (-not (Get-Command deno -ErrorAction SilentlyContinue)) {
        Write-Host "Installing Deno (required by yt-dlp for YouTube JS challenges)..."
        try {
            Invoke-RestMethod -Uri "https://deno.land/install.ps1" | Invoke-Expression
            Update-SessionPath
        } catch {
            Write-Warning "Direct Deno install failed; trying winget..."
            Install-WithWinget -PackageId "DenoLand.Deno" -Label "Deno"
        }
    }
    if (Get-Command deno -ErrorAction SilentlyContinue) {
        Write-Host "[OK] Deno found"
    } else {
        Write-Warning "Deno was not detected; YouTube downloads may fail until Deno is installed."
    }
}

function Sync-Repository {
    param(
        [string]$TargetDir,
        [bool]$UseHere
    )
    if ($UseHere) {
        Write-Host "[OK] Using existing repository at $TargetDir"
        return
    }
    if (Test-Path (Join-Path $TargetDir ".git")) {
        Write-Host "Updating existing installation..."
        & git -C $TargetDir remote set-url origin $RepoUrl
        & git -C $TargetDir fetch --quiet origin $Branch
        if ($LASTEXITCODE -eq 0) {
            & git -C $TargetDir diff --quiet
            $dirtyWt = ($LASTEXITCODE -ne 0)
            & git -C $TargetDir diff --cached --quiet
            $dirtyIdx = ($LASTEXITCODE -ne 0)
            & git -C $TargetDir merge-base --is-ancestor HEAD "origin/$Branch"
            $canFf = ($LASTEXITCODE -eq 0)
            if ((-not $dirtyWt) -and (-not $dirtyIdx) -and $canFf) {
                & git -C $TargetDir merge --ff-only --quiet "origin/$Branch"
                Write-Host "[OK] Updated repository to latest $Branch"
            } else {
                Write-Warning "Existing install has local tracked changes or diverged history; keeping current files."
            }
        } else {
            Write-Warning "Could not fetch updates; continuing with existing files."
        }
    } elseif ((Test-Path $TargetDir) -and (Get-ChildItem -Path $TargetDir -Force -ErrorAction SilentlyContinue | Measure-Object).Count -gt 0) {
        throw "$TargetDir already exists and is not a git clone of this repo. Move it aside or pass -InstallDir <path>."
    } else {
        $parent = Split-Path -Parent $TargetDir
        if ($parent -and -not (Test-Path $parent)) {
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
        }
        Write-Host "Cloning repository..."
        & git clone --branch $Branch $RepoUrl $TargetDir
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to clone $RepoUrl."
        }
        Write-Host "[OK] Repository cloned"
    }
}

function Install-PythonEnv {
    param([string]$TargetDir)
    $venvDir = Join-Path $TargetDir "venv"
    $venvPy = Join-Path $venvDir "Scripts\python.exe"

    if (-not (Test-Path $venvPy)) {
        Write-Host "Creating Python virtual environment..."
        if (Test-Path $venvDir) {
            Remove-Item -Path $venvDir -Recurse -Force
        }
        $py = Find-RealPython
        if (-not $py) {
            throw "Could not locate Python 3.10+."
        }
        $venvArgs = $py.Args + @("-m", "venv", $venvDir)
        & $py.Exe @venvArgs
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPy)) {
            throw "Failed to create Python virtual environment."
        }
        Write-Host "[OK] Virtual environment created"
    } else {
        Write-Host "[OK] Virtual environment already exists"
    }

    Write-Host "Installing/updating Python packages..."
    & $venvPy -m pip install --upgrade pip -q
    $reqFile = Join-Path $TargetDir "requirements.txt"
    if (Test-Path $reqFile) {
        & $venvPy -m pip install -U --disable-pip-version-check -r $reqFile
    } else {
        & $venvPy -m pip install -U --disable-pip-version-check flask qrcode pillow "yt-dlp[default]" bgutil-ytdlp-pot-provider
    }
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to install Python dependencies."
    }
    Write-Host "[OK] Python packages ready"
}

function Maybe-InstallPot {
    param(
        [string]$TargetDir,
        [bool]$FlagWith,
        [bool]$FlagNo
    )
    $potDir = Join-Path $TargetDir "bgutil-ytdlp-pot-provider"
    if (Test-Path $potDir) {
        Write-Host "[OK] PO-token helper already installed"
        return
    }
    if ($FlagNo -or -not (Get-Command deno -ErrorAction SilentlyContinue)) {
        return
    }

    $doInstall = $false
    if ($FlagWith) {
        $doInstall = $true
    } elseif ([Environment]::UserInteractive -and -not [Console]::IsInputRedirected) {
        try {
            $ans = Read-Host "Install the optional PO-token helper (helps if YouTube blocks downloads)? [y/N]"
            if ($ans -match "^[Yy]") {
                $doInstall = $true
            }
        } catch {
            $doInstall = $false
        }
    } else {
        Write-Host "Skipping optional PO-token helper (re-run with -WithPot to install it later)."
    }

    if ($doInstall) {
        $venvPy = Join-Path $TargetDir "venv\Scripts\python.exe"
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $pipInfo = & $venvPy -m pip show bgutil-ytdlp-pot-provider 2>$null
        $ErrorActionPreference = $prevEap
        $pvLine = $pipInfo | Where-Object { $_ -match "^Version:\s*(.+)$" } | Select-Object -First 1
        $pv = if ($pvLine -match "^Version:\s*(.+)$") { $Matches[1].Trim() } else { "" }
        $ok = $false
        if ($pv) {
            & git clone --depth 1 --branch $pv "https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git" $potDir
            if ($LASTEXITCODE -eq 0) {
                Push-Location (Join-Path $potDir "server")
                try {
                    & deno install --allow-scripts=npm:canvas --frozen
                    $ok = ($LASTEXITCODE -eq 0)
                } finally {
                    Pop-Location
                }
            }
        }
        if ($ok) {
            Write-Host "[OK] PO-token helper installed (starts automatically with the app)"
        } else {
            Write-Warning "PO-token helper install failed; the app still works without it."
            if (Test-Path $potDir) {
                Remove-Item -Path $potDir -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
    }
}

function Create-Shortcuts {
    param([string]$TargetDir)
    $pythonw = Join-Path $TargetDir "venv\Scripts\pythonw.exe"
    if (-not (Test-Path $pythonw)) {
        $pythonw = Join-Path $TargetDir "venv\Scripts\python.exe"
    }
    $launcher = Join-Path $TargetDir "launcher.py"
    $icon = Join-Path $TargetDir "static\icon.ico"

    $desktopDir = [Environment]::GetFolderPath("Desktop")
    $programsDir = [Environment]::GetFolderPath("Programs")
    $shell = New-Object -ComObject WScript.Shell

    foreach ($folder in @($desktopDir, $programsDir)) {
        if (-not $folder) { continue }
        if (-not (Test-Path $folder)) {
            New-Item -ItemType Directory -Path $folder -Force | Out-Null
        }
        $lnkPath = Join-Path $folder "$AppName.lnk"
        $shortcut = $shell.CreateShortcut($lnkPath)
        $shortcut.TargetPath = $pythonw
        $shortcut.Arguments = "`"$launcher`""
        $shortcut.WorkingDirectory = $TargetDir
        if (Test-Path $icon) {
            $shortcut.IconLocation = "$icon,0"
        }
        $shortcut.Description = "Download YouTube and Spotify music as tagged MP3s"
        $shortcut.Save()
        Write-Host "[OK] Created shortcut: $lnkPath"
    }
}

try {
    if ($Here) {
        if (-not $PSScriptRoot -or -not (Test-Path (Join-Path $PSScriptRoot "main.py"))) {
            throw "-Here must be run from inside the repository directory."
        }
        $TargetDir = $PSScriptRoot
    } elseif ($InstallDir) {
        $TargetDir = $InstallDir
    } else {
        $TargetDir = Join-Path $env:LOCALAPPDATA "YouTubeToMp3Converter"
    }

    Write-Host "============================================================"
    Write-Host "  Installing $AppName"
    Write-Host "  Install folder: $TargetDir"
    Write-Host "============================================================"
    Write-Host ""

    Install-SystemPrereqs
    Sync-Repository -TargetDir $TargetDir -UseHere ([bool]$Here)
    Install-PythonEnv -TargetDir $TargetDir
    Maybe-InstallPot -TargetDir $TargetDir -FlagWith ([bool]$WithPot) -FlagNo ([bool]$NoPot)
    Create-Shortcuts -TargetDir $TargetDir

    Write-Host ""
    Write-Host "============================================================"
    Write-Host "  Installation complete!"
    Write-Host "  Double-click '$AppName' on your Desktop"
    Write-Host "  or launch it from your Start Menu."
    Write-Host "  Updates from GitHub are checked automatically on launch."
    Write-Host "============================================================"
} catch {
    Write-Host ""
    Write-Host "Installation failed: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
