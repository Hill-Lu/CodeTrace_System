param([Parameter(Mandatory=$true)][string]$PublicKey, [string]$Iscc)
$ErrorActionPreference = 'Stop'
$projectDirectory = Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $projectDirectory
# Provision CPython 3.13.12 x64 on the publisher machine only. End users need no Python.
py -3.13 -m venv .build-venv
if ($LASTEXITCODE -ne 0) { throw '无法创建 Python 3.13 构建环境' }
& .\.build-venv\Scripts\python.exe -m pip install -r packaging\requirements-build.lock
if ($LASTEXITCODE -ne 0) { throw '锁定依赖安装失败' }
$buildArguments = @('tools\build_windows.py', '--public-key', $PublicKey)
if ($Iscc) { $buildArguments += @('--iscc', $Iscc) }
& .\.build-venv\Scripts\python.exe @buildArguments
if ($LASTEXITCODE -ne 0) { throw '构建失败' }
