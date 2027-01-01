@echo off
setlocal
title Hypersonic 2 Registry Setup

rem Base directory = folder containing this script (with trailing backslash).
set "HS_BASE=%~dp0"
set "HS_SELF=%~f0"

rem ---- Re-launch elevated if not running as administrator (HKLM write) ----
whoami /groups | findstr /c:"S-1-16-12288" /c:"S-1-16-16384" >nul 2>&1
if not errorlevel 1 goto :do_patch
echo Requesting administrator privileges...
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Start-Process -FilePath $env:HS_SELF -Verb RunAs -ErrorAction Stop } catch { Write-Host $_; exit 1 }"
exit /b %errorlevel%

:do_patch
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "$base = $env:HS_BASE;" ^
  "$contentDir = (Join-Path $base 'Hypersonic 2 Content').TrimEnd('\');" ^
  "$contentValue = $contentDir + '\';" ^
  "$rewire = [IO.Path]::GetFullPath((Join-Path $base 'HypersonicReWire.dll'));" ^
  "if (-not (Test-Path -LiteralPath $contentDir -PathType Container)) { throw ('Missing folder: ' + $contentDir) };" ^
  "if (-not (Test-Path -LiteralPath $rewire -PathType Leaf)) { throw ('Missing file: ' + $rewire) };" ^
  "$hive = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::LocalMachine, [Microsoft.Win32.RegistryView]::Registry32);" ^
  "try {" ^
  "  $k = $hive.CreateSubKey('Software\Steinberg\Hypersonic 2');" ^
  "  $k.SetValue('Content Location', $contentValue, [Microsoft.Win32.RegistryValueKind]::String);" ^
  "  $k.Close();" ^
  "  $k = $hive.CreateSubKey('Software\Propellerhead Software\ReWire\HypersonicReWire');" ^
  "  $k.SetValue('Device Path', $rewire, [Microsoft.Win32.RegistryValueKind]::String);" ^
  "  $k.Close();" ^
  "} finally { $hive.Close() }" ^
  "Write-Host ('Content Location   = ' + $contentValue);" ^
  "Write-Host ('ReWire Device Path = ' + $rewire);" ^
  "Write-Host 'Hypersonic 2 registry entries updated.'"

if errorlevel 1 (
    echo.
    echo Registry update failed.
    pause
    exit /b 1
)
echo.
pause
exit /b 0
