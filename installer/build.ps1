#Requires -Version 5.1
[CmdletBinding()]
param(
    [string]$WorkDirectory = (Join-Path ([IO.Path]::GetTempPath()) 'asc-webusb-installer-build'),
    [string]$OutputDirectory = (Join-Path $PSScriptRoot '../assets/driver')
)

$ErrorActionPreference = 'Stop'
$WorkDirectory = [IO.Path]::GetFullPath($WorkDirectory)
$OutputDirectory = [IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Path $WorkDirectory -Force | Out-Null
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null

function Get-VerifiedDownload {
    param([string]$Url, [string]$Name, [string]$Sha256)
    $destination = Join-Path $WorkDirectory $Name
    if (-not (Test-Path -LiteralPath $destination -PathType Leaf)) {
        Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $destination
    }
    if ((Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash -ne $Sha256) {
        throw "Checksum mismatch: $Name"
    }
    return $destination
}

function Invoke-Compiler {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Build step failed: $Executable ($LASTEXITCODE)" }
}

$sourceZip = Get-VerifiedDownload 'https://codeload.github.com/pbatard/libwdi/zip/refs/tags/v1.5.1' 'libwdi-v1.5.1.zip' '746547AAF927CAE44C75512D763941805928427F4BA4DF3DBB40C3F7F561821E'
$compilerArchive = Get-VerifiedDownload 'https://github.com/skeeto/w64devkit/releases/download/v2.12.0/w64devkit-x64-2.12.0.7z.exe' 'w64devkit.exe' '1D4842404CC394B15E49978707E8995C8BA29DA366BCD2C34561381DDD556D5E'
$wdkArchive = Get-VerifiedDownload 'https://go.microsoft.com/fwlink/p/?LinkID=253170' 'wdk-redist.msi' '29314207814CE9D5D73695F7E9239539CF37C79E750B9D5EA5A5EF5487A583D6'
$extractorZip = Get-VerifiedDownload 'https://github.com/activescott/lessmsi/releases/download/v2.12.10/lessmsi-v2.12.10.zip' 'lessmsi.zip' 'B4848A10DDD66EF34310D1266B69A4CC96B77ABA7C35297C490A34EA52B17016'

Expand-Archive -LiteralPath $sourceZip -DestinationPath $WorkDirectory -Force
Expand-Archive -LiteralPath $extractorZip -DestinationPath (Join-Path $WorkDirectory 'lessmsi') -Force
$compilerExtraction = Start-Process -FilePath $compilerArchive -ArgumentList @('-y', ('-o"' + (Join-Path $WorkDirectory 'toolchain') + '"')) -WindowStyle Hidden -Wait -PassThru
if ($compilerExtraction.ExitCode -ne 0) { throw 'Compiler extraction failed.' }
$extractor = Join-Path $WorkDirectory 'lessmsi/lessmsi.exe'
& $extractor x $wdkArchive ((Join-Path $WorkDirectory 'wdk') + '\')
if ($LASTEXITCODE -ne 0) { throw 'WDK redistribution extraction failed.' }

$source = Join-Path $WorkDirectory 'libwdi-1.5.1'
$library = Join-Path $source 'libwdi'
$compilerDirectory = Join-Path $WorkDirectory 'toolchain/w64devkit/bin'
$gcc = Join-Path $compilerDirectory 'gcc.exe'
$ar = Join-Path $compilerDirectory 'ar.exe'
$windres = Join-Path $compilerDirectory 'windres.exe'
$wdk = (Join-Path $WorkDirectory 'wdk/SourceDir/Windows Kits/8.0').Replace('\', '/')
$configuration = @"
#define WDK_DIR "$wdk"
#define WDF_VER 1011
#define COINSTALLER_DIR "wdf"
#define X64_DIR "x64"
#define OPT_M64
#define INCLUDE_DEBUG_LOGGING
#define ENABLE_LOGGING 1
#define _GNU_SOURCE
"@
[IO.File]::WriteAllText((Join-Path $source 'config.h'), $configuration, (New-Object Text.UTF8Encoding($false)))
$common = @('-Os', '-static', '-D_WIN64', '-D_M_AMD64', '-DWINVER=0x0601', '-D_WIN32_WINNT=0x0601', '-D_WIN32_IE=0x0700', '-DCOBJMACROS')
$oldPath = $env:PATH
$env:PATH = $compilerDirectory + ';' + $env:PATH
try {
    Push-Location $library
    try {
        Invoke-Compiler $gcc ($common + @('-I..', 'installer.c', '-o', 'installer_x64.exe', '-lsetupapi', '-lnewdev', '-lole32'))
        Invoke-Compiler $gcc @('-O2', '-I..', 'embedder.c', '-o', 'embedder.exe')
        Invoke-Compiler (Join-Path $library 'embedder.exe') @('embedded.h')
        Invoke-Compiler $gcc ($common + @('-I..', '-c', 'libwdi.c', 'libwdi_dlg.c', 'logging.c', 'pki.c', 'tokenizer.c', 'vid_data.c'))
        Invoke-Compiler $windres @('-i', 'libwdi.rc', '-o', 'libwdi_rc.o')
        Invoke-Compiler $ar @('rcs', (Join-Path $WorkDirectory 'libwdi.a'), 'libwdi.o', 'libwdi_dlg.o', 'logging.o', 'pki.o', 'tokenizer.o', 'vid_data.o', 'libwdi_rc.o')
    } finally { Pop-Location }
    Push-Location $PSScriptRoot
    try {
        Invoke-Compiler $windres @('-i', 'setup.rc', '-o', (Join-Path $WorkDirectory 'setup_rc.o'))
        Invoke-Compiler $gcc ($common + @('-municode', '-mwindows', '-I', $library, 'setup.c', (Join-Path $WorkDirectory 'setup_rc.o'), (Join-Path $WorkDirectory 'libwdi.a'), '-o', (Join-Path $OutputDirectory 'ASC-WebUSB-Driver-Setup.exe'), '-lsetupapi', '-lole32', '-lntdll', '-lcomctl32', '-luuid', '-lcomdlg32', '-lshlwapi', '-lcrypt32', '-lversion'))
    } finally { Pop-Location }
} finally { $env:PATH = $oldPath }

$output = Join-Path $OutputDirectory 'ASC-WebUSB-Driver-Setup.exe'
$checksum = (Get-FileHash -LiteralPath $output -Algorithm SHA256).Hash.ToLowerInvariant()
[IO.File]::WriteAllText((Join-Path $OutputDirectory 'SHA256SUMS.txt'), "$checksum  ASC-WebUSB-Driver-Setup.exe`n", (New-Object Text.UTF8Encoding($false)))
Write-Output "Built $output"
Write-Output "SHA256 $checksum"
