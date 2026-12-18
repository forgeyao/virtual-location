$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
$backend = Join-Path $projectRoot 'backend'
$icon = Join-Path $projectRoot 'assets/brand/logo-preview.png'
$english = Join-Path $projectRoot 'apps/windows/english.json'
$license = Join-Path $projectRoot 'LICENSE'
$notices = Join-Path $projectRoot 'THIRD_PARTY_NOTICES.md'
$staging = Join-Path $projectRoot '.build/windows/package'
$package = Join-Path $staging 'VirtualLocation'
$dist = Join-Path $projectRoot 'dist'

Push-Location -LiteralPath $projectRoot
try {
    uv run --frozen --with 'pyinstaller==6.22.3' python -m PyInstaller `
        --onedir --windowed --noconfirm --noupx `
        --name VirtualLocation --distpath $staging --workpath .build/windows/work `
        --specpath .build/windows --paths $projectRoot --paths $backend `
        --icon $icon --add-data ('{0}:assets/brand' -f $icon) --add-data ('{0}:apps/windows' -f $english) `
        --add-data ('{0}:.' -f $license) --add-data ('{0}:.' -f $notices) `
        --collect-data pymobiledevice3 --collect-binaries pymobiledevice3 `
        --collect-data pytun_pmd3 --collect-binaries pytun_pmd3 `
        --copy-metadata pymobiledevice3 --copy-metadata pyimg4 apps/windows/launcher.py
    if ($LASTEXITCODE -ne 0) {
        throw "Windows build failed (exit code $LASTEXITCODE)."
    }

    $stagedExe = (Resolve-Path -LiteralPath (Join-Path $package 'VirtualLocation.exe')).Path
    $stagedRuntime = Get-Item -LiteralPath (Join-Path $package '_internal')
    if (-not $stagedRuntime.PSIsContainer) {
        throw 'The staged Windows runtime folder is missing.'
    }
    $runtimeCheck = Start-Process -FilePath $stagedExe -ArgumentList @('--device-worker', 'check-runtime') `
        -WindowStyle Hidden -Wait -PassThru
    if ($runtimeCheck.ExitCode -ne 0) {
        throw "Packaged device runtime check failed (exit code $($runtimeCheck.ExitCode))."
    }
    New-Item -ItemType Directory -Path $dist -Force | Out-Null
    $dist = (Resolve-Path -LiteralPath $dist).Path
    $targetExe = Join-Path $dist 'VirtualLocation.exe'
    $targetRuntime = Join-Path $dist '_internal'
    $previousRuntime = Join-Path $package 'previous-runtime'
    $runtimeInstalled = $false
    $runtimeBackedUp = $false
    try {
        if (Test-Path -LiteralPath $targetRuntime) {
            Move-Item -LiteralPath $targetRuntime -Destination $previousRuntime
            $runtimeBackedUp = $true
        }
        Move-Item -LiteralPath $stagedRuntime.FullName -Destination $targetRuntime
        $runtimeInstalled = $true
        if (Test-Path -LiteralPath $targetExe) {
            [System.IO.File]::Replace($stagedExe, $targetExe, [NullString]::Value)
        } else {
            [System.IO.File]::Move($stagedExe, $targetExe)
        }
    } catch {
        if ($runtimeInstalled) {
            Move-Item -LiteralPath $targetRuntime -Destination $stagedRuntime.FullName
        }
        if ($runtimeBackedUp) {
            Move-Item -LiteralPath $previousRuntime -Destination $targetRuntime
        }
        throw
    }
    if ($runtimeBackedUp) {
        $backup = Get-Item -LiteralPath $previousRuntime
        $packagePath = (Resolve-Path -LiteralPath $package).Path
        if ($backup.Parent.FullName -ne $packagePath -or
                ($backup.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
            throw "Unexpected Windows runtime backup path: $($backup.FullName)"
        }
        Remove-Item -LiteralPath $backup.FullName -Recurse -Force
    }
    Write-Output "Windows executable: $targetExe"
} finally {
    Pop-Location
}
