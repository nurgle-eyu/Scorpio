param(
    [switch]$SkipFrontendBuild,
    [switch]$OneFile,
    [switch]$SmokeTest,
    [switch]$ZipRelease,
    [switch]$BuildInstaller,
    [string]$Version = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$FrontendDir = Join-Path $RepoRoot "frontend"
$SpecPath = Join-Path $PSScriptRoot "companion_core.spec"
$InnoScriptPath = Join-Path $RepoRoot "packaging\inno\CompanionCore.iss"
$PyInstaller = Join-Path $RepoRoot ".venv\Scripts\pyinstaller.exe"

if (-not $Version) {
    $PyProject = Join-Path $RepoRoot "pyproject.toml"
    if (Test-Path -LiteralPath $PyProject) {
        $match = Select-String -Path $PyProject -Pattern '^version\s*=\s*"([^"]+)"' | Select-Object -First 1
        if ($match) {
            $Version = $match.Matches[0].Groups[1].Value
        }
    }
    if (-not $Version) {
        $Version = "0.1.0"
    }
}

if (($ZipRelease -or $BuildInstaller) -and $OneFile) {
    Write-Error "-ZipRelease and -BuildInstaller require directory mode (do not combine with -OneFile)."
}

if (-not $SkipFrontendBuild) {
    Write-Host "[1/4] Building React frontend -> web/ ..." -ForegroundColor Cyan
    Push-Location $FrontendDir
    try {
        if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
            npm install
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        }
        npm run build
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } finally {
        Pop-Location
    }
}

if (-not (Test-Path $PyInstaller)) {
    Write-Error "PyInstaller not found at $PyInstaller. Install desktop extras first: uv sync --locked --no-dev --extra desktop"
}

$RunningProcs = Get-Process -Name "CompanionCore" -ErrorAction SilentlyContinue
if ($RunningProcs) {
    $Pids = ($RunningProcs | Select-Object -ExpandProperty Id) -join ", "
    Write-Error "CompanionCore.exe is currently running (PID: $Pids). Please close it before rebuilding so dist\CompanionCore can be updated cleanly."
}

$DistDir = Join-Path $RepoRoot "dist\CompanionCore"
$PreserveItems = @("companions", "global", "config.yaml", ".env")
$BackupDir = $null
$BackedUpNames = @()

if (-not $OneFile -and (Test-Path $DistDir)) {
    $ExistingToSave = @()
    foreach ($name in $PreserveItems) {
        $src = Join-Path $DistDir $name
        if (Test-Path -LiteralPath $src) {
            $ExistingToSave += $name
        }
    }
    if ($ExistingToSave.Count -gt 0) {
        $Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
        $BackupDir = Join-Path $RepoRoot "build\_userdata_backup_$Stamp"
        New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
        foreach ($name in $ExistingToSave) {
            $src = Join-Path $DistDir $name
            $dst = Join-Path $BackupDir $name
            Copy-Item -LiteralPath $src -Destination $dst -Recurse -Force
            $BackedUpNames += $name
        }
        Write-Host "Backed up existing user data ($($BackedUpNames -join ', ')) -> $BackupDir" -ForegroundColor Yellow
    }
}

Write-Host "[2/4] Packaging Windows desktop app with PyInstaller ..." -ForegroundColor Cyan
$env:COMPANION_ONEFILE = if ($OneFile) { "1" } else { "0" }
Push-Location $RepoRoot
try {
    & $PyInstaller --noconfirm --clean $SpecPath
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally {
    Pop-Location
    Remove-Item Env:\COMPANION_ONEFILE -ErrorAction SilentlyContinue
    if ($BackupDir -and (Test-Path -LiteralPath $BackupDir)) {
        if (-not (Test-Path -LiteralPath $DistDir)) {
            New-Item -ItemType Directory -Path $DistDir -Force | Out-Null
        }
        foreach ($name in $BackedUpNames) {
            $src = Join-Path $BackupDir $name
            $dst = Join-Path $DistDir $name
            if (Test-Path -LiteralPath $src) {
                if (Test-Path -LiteralPath $dst) {
                    Remove-Item -LiteralPath $dst -Recurse -Force
                }
                Copy-Item -LiteralPath $src -Destination $dst -Recurse -Force
            }
        }
        Remove-Item -LiteralPath $BackupDir -Recurse -Force
        Write-Host "Restored user data ($($BackedUpNames -join ', ')) -> $DistDir" -ForegroundColor Green
    }
}

$ExePath = if ($OneFile) {
    Join-Path $RepoRoot "dist\CompanionCore.exe"
} else {
    Join-Path $RepoRoot "dist\CompanionCore\CompanionCore.exe"
}

Write-Host "[3/4] Built executable: $ExePath" -ForegroundColor Green

if ($SmokeTest) {
    Write-Host "Running detached .exe smoke test ..." -ForegroundColor Cyan
    $proc = Start-Process -FilePath $ExePath -ArgumentList "--smoke-test" -Wait -PassThru -NoNewWindow
    if ($proc.ExitCode -ne 0) {
        Write-Error "Executable smoke test failed with exit code $($proc.ExitCode)."
    }
    Write-Host "Smoke test PASSED (exit code 0)." -ForegroundColor Green
}

if ($ZipRelease -or $BuildInstaller) {
    Write-Host "[4/4] Creating clean release artifacts (v$Version) ..." -ForegroundColor Cyan
    $ReleaseDir = Join-Path $RepoRoot "dist\release"
    $StageRoot = Join-Path $RepoRoot "build\_release_stage"
    $StageAppDir = Join-Path $StageRoot "CompanionCore"

    if (Test-Path -LiteralPath $StageRoot) {
        Remove-Item -LiteralPath $StageRoot -Recurse -Force
    }
    New-Item -ItemType Directory -Path $StageAppDir -Force | Out-Null
    New-Item -ItemType Directory -Path $ReleaseDir -Force | Out-Null

    # Stage ONLY clean app binaries (never copy personal companions/, global/, config.yaml, .env)
    Copy-Item -LiteralPath (Join-Path $DistDir "CompanionCore.exe") -Destination $StageAppDir -Force
    Copy-Item -LiteralPath (Join-Path $DistDir "_internal") -Destination $StageAppDir -Recurse -Force

    try {
        if ($ZipRelease) {
            $ZipPath = Join-Path $ReleaseDir "CompanionCore-Portable-Windows-x64.zip"
            if (Test-Path -LiteralPath $ZipPath) {
                Remove-Item -LiteralPath $ZipPath -Force
            }
            Compress-Archive -Path $StageAppDir -DestinationPath $ZipPath -CompressionLevel Optimal
            Write-Host "Created portable ZIP: $ZipPath" -ForegroundColor Green
        }

        if ($BuildInstaller) {
            $IsccCandidates = @(
                (Get-Command iscc -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
                "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
                "C:\Program Files\Inno Setup 6\ISCC.exe"
            ) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }

            $IsccExe = $IsccCandidates | Select-Object -First 1
            if (-not $IsccExe) {
                Write-Error "Inno Setup 6 (ISCC.exe) not found. Install Inno Setup 6 or run via GitHub Actions workflow."
            }

            & $IsccExe `
                "/DAppVersion=$Version" `
                "/DSourceDir=$StageAppDir" `
                "/DOutputDir=$ReleaseDir" `
                $InnoScriptPath
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

            $InstallerPath = Join-Path $ReleaseDir "CompanionCore-Setup-Windows-x64.exe"
            Write-Host "Created Windows installer: $InstallerPath" -ForegroundColor Green
        }
    } finally {
        if (Test-Path -LiteralPath $StageRoot) {
            Remove-Item -LiteralPath $StageRoot -Recurse -Force
        }
    }
}
