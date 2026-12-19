[CmdletBinding()]
param(
    [switch]$Yes,
    [string]$InstallDir = ""
)

$ErrorActionPreference = "Stop"
$AppName = "YouTube to MP3 Converter"
$TargetDir = if ($InstallDir) { $InstallDir } else { Join-Path $env:LOCALAPPDATA "YouTubeToMp3Converter" }
$StateDir = Join-Path $env:LOCALAPPDATA "YouTubeToMp3Converter-state"

foreach ($folder in @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))) {
    if (-not $folder) { continue }
    $lnk = Join-Path $folder "$AppName.lnk"
    if (Test-Path $lnk) {
        Remove-Item -Path $lnk -Force
    }
}
if (Test-Path $StateDir) {
    Remove-Item -Path $StateDir -Recurse -Force
}
Write-Host "[OK] Removed shortcuts and launcher cache"

if (Test-Path $TargetDir) {
    if ($Yes) {
        Remove-Item -Path $TargetDir -Recurse -Force
        Write-Host "[OK] Removed $TargetDir"
    } elseif ([Environment]::UserInteractive -and -not [Console]::IsInputRedirected) {
        $ans = Read-Host "Delete install folder $TargetDir? [y/N]"
        if ($ans -match "^[Yy]") {
            Remove-Item -Path $TargetDir -Recurse -Force
            Write-Host "[OK] Removed $TargetDir"
        } else {
            Write-Host "Kept $TargetDir"
        }
    } else {
        Write-Host "Kept $TargetDir (re-run with -Yes to remove it)"
    }
}

Write-Host "Uninstall complete. Shared tools (Python, Git, FFmpeg, Deno) were left installed."
