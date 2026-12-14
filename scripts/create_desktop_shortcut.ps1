param(
    [string]$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
)
$ErrorActionPreference = 'Stop'

$appName = ([char]0x82F1) + ([char]0x8BED) + ([char]0x7814) + ([char]0x4E60) + ([char]0x5BA4)
$launcherExe = Join-Path $ProjectRoot ($appName + '.exe')
$electronExe = Join-Path $ProjectRoot 'desktop\node_modules\electron\dist\electron.exe'
$desktopApp = Join-Path $ProjectRoot 'desktop'
$iconPath = Join-Path $ProjectRoot 'desktop\assets\icon.ico'

$desktopDir = [Environment]::GetFolderPath('Desktop')
$shortcutPath = Join-Path $desktopDir ($appName + '.lnk')

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
if (Test-Path $launcherExe) {
    $shortcut.TargetPath = $launcherExe
    $shortcut.Arguments = ''
    if (Test-Path $iconPath) {
        $shortcut.IconLocation = "$iconPath,0"
    } else {
        $shortcut.IconLocation = "$launcherExe,0"
    }
} elseif (Test-Path $electronExe) {
    $shortcut.TargetPath = $electronExe
    $shortcut.Arguments = '"' + $desktopApp + '"'
    if (Test-Path $iconPath) {
        $shortcut.IconLocation = "$iconPath,0"
    }
} else {
    throw "Launcher not found: $launcherExe (fallback also missing: $electronExe)"
}
$shortcut.WorkingDirectory = $ProjectRoot
$shortcut.Description = "$appName (CET-4 / CET-6 / Kaoyan Desktop App)"
$shortcut.Save()

Write-Output "Shortcut created: $shortcutPath"
