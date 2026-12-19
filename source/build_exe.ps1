param([string]$PythonExe = "")
$ErrorActionPreference = "Stop"
$sourceDir = $PSScriptRoot
$rootDir = Split-Path -Parent $sourceDir

if (-not $PythonExe) {
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) { $PythonExe = $cmd.Source } else { $PythonExe = Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe" }
}
if (-not (Test-Path $PythonExe)) { throw "python.exe not found. Pass -PythonExe path." }

$buildDir = Join-Path $env:TEMP "thoughtanchor_pyinstaller_build"
$distDir = Join-Path $env:TEMP "thoughtanchor_pyinstaller_dist"
Remove-Item $buildDir, $distDir -Recurse -Force -ErrorAction SilentlyContinue

$pyArgs = @(
    "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
    "--name", "ThoughtAnchor",
    "--icon", (Join-Path $sourceDir "assets\app.ico"),
    "--add-data", ((Join-Path $sourceDir "web") + ";web"),
    "--add-data", ((Join-Path $sourceDir "tools\schedule_api.ps1") + ";tools"),
    "--hidden-import", "run_ui",
    "--hidden-import", "qqrec.capture_job",
    "--hidden-import", "qqrec.webapi",
    "--hidden-import", "qqrec.extract",
    "--hidden-import", "qqrec.keys",
    "--hidden-import", "qqrec.sqlcipher_reader",
    "--hidden-import", "qqrec.render",
    "--hidden-import", "qqrec.store",
    "--hidden-import", "qqrec.export",
    "--hidden-import", "qqrec.winmem",
    "--collect-all", "cryptography",
    "--distpath", $distDir,
    "--workpath", $buildDir,
    "--specpath", $buildDir,
    (Join-Path $sourceDir "app_main.py")
)
& $PythonExe @pyArgs
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed ($LASTEXITCODE)" }

# Keep this script ASCII-only: Windows PowerShell 5.1 misreads UTF-8 without BOM.
# The Chinese app name is assembled from its four code points so the output filename is always correct.
$appNameZh = "$([char]0x601D)$([char]0x7EEA)$([char]0x951A)$([char]0x70B9)"
$outExe = Join-Path $rootDir ($appNameZh + ".exe")
Copy-Item (Join-Path $distDir "ThoughtAnchor.exe") $outExe -Force
# Workspace sandboxes may mark new files with a Low integrity label; Windows would then
# launch the exe at Low integrity, where onefile temp extraction is denied. Force Medium.
& icacls $outExe /setintegritylevel Medium | Out-Null
Remove-Item $buildDir, $distDir -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "Built: $outExe"