<#
.SYNOPSIS
  构建「森空岛签到助手」发布包（PyInstaller 打包）。

.DESCRIPTION
  在 source 目录同级生成 release\SklandSign\，包含：
    森空岛签到助手.exe       图形界面版
    森空岛命令行签到.exe     命令行版
    config.ini / 使用说明.txt / README.md / LICENSE
    source\                  完整源码、测试与构建脚本

  前置条件：Python 3.10 及以上（自带 tkinter），并已安装 requirements.txt 与 pyinstaller：
    python -m pip install -r requirements.txt pyinstaller

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File build.ps1
  powershell -ExecutionPolicy Bypass -File build.ps1 -Python "C:\Python313\python.exe"
  powershell -ExecutionPolicy Bypass -File build.ps1 -NoTests
#>
[CmdletBinding()]
param(
    [string]$Python = 'python',
    [string]$DistDir = '',
    [switch]$NoTests
)

$ErrorActionPreference = 'Stop'
$src = $PSScriptRoot
if (-not $DistDir) { $DistDir = Join-Path (Split-Path -Parent $src) 'release' }
$work = Join-Path $src 'build'
$specDir = Join-Path $src 'build'
$pkg = Join-Path $DistDir 'SklandSign'

function Invoke-Checked {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "命令失败（退出码 $LASTEXITCODE）：$Exe $($Arguments -join ' ')" }
}

Write-Host "==  interpreters =="
Invoke-Checked $Python @('-c', 'import sys, tkinter; print(sys.version); print(tkinter.TkVersion)')

if (-not $NoTests) {
    Write-Host "==  run unit tests =="
    Push-Location $src
    try { Invoke-Checked $Python @('-m', 'unittest', 'discover', '-s', 'tests', '-q') } finally { Pop-Location }
}

Write-Host "==  run PyInstaller =="
New-Item -ItemType Directory -Force -Path $work, $specDir, $pkg | Out-Null

function New-VersionFile {
    param([string]$Path, [string]$Description, [string]$InternalName)
    $text = @"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=(1, 0, 0, 0), prodvers=(1, 0, 0, 0), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('080404b0', [
      StringStruct('CompanyName', 'SklandSign (open source)'),
      StringStruct('FileDescription', '$Description'),
      StringStruct('FileVersion', '1.0.0'),
      StringStruct('InternalName', '$InternalName'),
      StringStruct('OriginalFilename', '$InternalName'),
      StringStruct('ProductName', 'SklandSign'),
      StringStruct('ProductVersion', '1.0.0')])]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"@
    [System.IO.File]::WriteAllText($Path, $text, (New-Object System.Text.UTF8Encoding($false)))
}

$verGui = Join-Path $specDir 'version_gui.txt'
$verCli = Join-Path $specDir 'version_cli.txt'
New-VersionFile -Path $verGui -Description 'Skland Sign Assistant (GUI)' -InternalName 'SklandSignGUI'
New-VersionFile -Path $verCli -Description 'Skland Sign Assistant (CLI)' -InternalName 'SklandSignCLI'

Push-Location $src
try {
    $iconIco = Join-Path $src 'icon.ico'
    $iconPng = Join-Path $src 'icon.png'
    Invoke-Checked $Python @(
        '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile', '--windowed',
        '--name', '森空岛签到助手', '--icon', $iconIco,
        '--add-data', ($iconIco + ';.'), '--add-data', ($iconPng + ';.'),
        '--version-file', $verGui,
        '--distpath', $pkg, '--workpath', (Join-Path $work 'gui'), '--specpath', $specDir,
        'skland_gui.py'
    )
    Invoke-Checked $Python @(
        '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile', '--console',
        '--name', '森空岛命令行签到', '--icon', $iconIco,
        '--version-file', $verCli,
        '--distpath', $pkg, '--workpath', (Join-Path $work 'cli'), '--specpath', $specDir,
        'skland_cli.py'
    )
} finally { Pop-Location }

Write-Host "==  assemble release =="
foreach ($f in 'config.ini', '使用说明.txt', 'README.md', 'LICENSE') {
    $from = Join-Path $src $f
    if (-not (Test-Path $from)) { throw "缺少发布说明文件：$from" }
    Copy-Item -LiteralPath $from -Destination (Join-Path $pkg $f) -Force
}

$pkgSrc = Join-Path $pkg 'source'
New-Item -ItemType Directory -Force -Path $pkgSrc, (Join-Path $pkgSrc 'tests') | Out-Null
Get-ChildItem -LiteralPath $src -File -Force | Where-Object { $_.Name -notmatch '\.(pyc|pyo|spec|log)$' } | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $pkgSrc $_.Name) -Force
}
Get-ChildItem -LiteralPath (Join-Path $src 'tests') -File -Force | Where-Object { $_.Name -notmatch '\.(pyc|pyo|log)$' } | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination (Join-Path (Join-Path $pkgSrc 'tests') $_.Name) -Force
}
$toolsSrc = Join-Path $src 'tools'
if (Test-Path $toolsSrc) { Copy-Item -LiteralPath $toolsSrc -Destination (Join-Path $pkgSrc 'tools') -Recurse -Force }

foreach ($bad in 'TOKEN.txt', 'config.ini.bak', 'logs', 'build', 'dist', 'release') {
    if (Test-Path (Join-Path $pkg $bad)) { throw "发布目录不该出现：$bad" }
}

Write-Host "==  done =="
Get-ChildItem -LiteralPath $pkg | Select-Object Mode, Length, Name | Format-Table -AutoSize
