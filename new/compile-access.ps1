param(
    [Parameter(Mandatory=$true)][string]$StageRoot
)
# Invoked by the explicitly approved release-stage build only. No SDK acquisition.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2

function Require-Directory([string]$Path) {
    $item = Get-Item -LiteralPath $Path -ErrorAction Stop
    if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Expected an ordinary local build directory.'
    }
    return $item
}
function Require-File([string]$Path) {
    $item = Get-Item -LiteralPath $Path -ErrorAction Stop
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $item.Length -le 0) {
        throw 'Expected a nonempty ordinary local build file.'
    }
    return $item
}

$stage = Require-Directory $StageRoot
$sourceDir = Require-Directory $PSScriptRoot
$expectedDir = [IO.Path]::GetFullPath((Join-Path $stage.FullName 'new'))
if (-not [string]::Equals($expectedDir, $sourceDir.FullName, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'BrowserAccess build must target the selected stage new directory.'
}
$source = (Require-File (Join-Path $sourceDir.FullName 'BrowserAccess.cs')).FullName
$output = Join-Path $sourceDir.FullName 'BrowserAccess.exe'
$sourceHash = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
$hadOutput = Test-Path -LiteralPath $output
$oldHash = $null
if ($hadOutput) {
    $null = Require-File $output
    $oldHash = (Get-FileHash -LiteralPath $output -Algorithm SHA256).Hash
}

# Resolve only already installed toolchain files. Never install/download them.
$framework = (Require-Directory (Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319')).FullName
$csc = (Require-File (Join-Path $framework 'csc.exe')).FullName
$programFiles = [Environment]::GetFolderPath([Environment+SpecialFolder]::ProgramFilesX86)
$metadataRoot = (Require-Directory (Join-Path $programFiles 'Windows Kits/10/UnionMetadata')).FullName
$metadata = Get-ChildItem -LiteralPath $metadataRoot -Directory | Where-Object {
    $_.Name -match '^10\.\d+\.\d+\.\d+$' -and -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint)
} | Sort-Object -Property @{Expression={[version]$_.Name}} -Descending | ForEach-Object {
    $candidate = Join-Path $_.FullName 'Windows.winmd'
    if (Test-Path -LiteralPath $candidate -PathType Leaf) { $candidate }
} | Select-Object -First 1
if (-not $metadata) { throw 'Local Windows SDK UnionMetadata/Windows.winmd is required.' }
$references = @(
    (Join-Path $framework 'WPF/UIAutomationClient.dll')
    (Join-Path $framework 'WPF/UIAutomationTypes.dll')
    (Join-Path $framework 'WPF/WindowsBase.dll')
    (Join-Path $framework 'System.Runtime.WindowsRuntime.dll')
    $metadata
    (Join-Path $programFiles 'Reference Assemblies/Microsoft/Framework/.NETFramework/v4.8.1/Facades/System.Runtime.dll')
)
$compilerArgs = @('/nologo', '/target:exe', '/platform:x64', '/optimize+')
foreach ($reference in $references) {
    $compilerArgs += ('/r:' + (Require-File $reference).FullName)
}
# Unique same-directory output, never compile over the old helper.
$temp = Join-Path $sourceDir.FullName ('.browser-access-' + [Guid]::NewGuid().ToString('N') + '.exe')
if (Test-Path -LiteralPath $temp) { throw 'Temporary compiler target already exists.' }
$compilerArgs += ('/out:' + $temp)
$compilerArgs += $source
try {
    & $csc @compilerArgs
    if ($LASTEXITCODE -ne 0) { throw 'BrowserAccess C# compilation failed; release stopped.' }
    $candidateInfo = Require-File $temp
    if ($candidateInfo.Length -lt 256 -or $candidateInfo.Length -gt 16777216) {
        throw 'BrowserAccess compilation did not produce a plausible executable.'
    }
    # Read-only PE sanity check; never execute the helper as a build check.
    $bytes = [IO.File]::ReadAllBytes($temp)
    if ($bytes[0] -ne 0x4d -or $bytes[1] -ne 0x5a) { throw 'BrowserAccess executable header invalid.' }
    $pe = [BitConverter]::ToInt32($bytes, 0x3c)
    if ($pe -lt 64 -or $pe -gt ($bytes.Length - 6) -or
        [BitConverter]::ToUInt32($bytes, $pe) -ne 0x4550 -or
        [BitConverter]::ToUInt16($bytes, $pe+4) -ne 0x8664) {
        throw 'BrowserAccess executable must be a valid x64 PE.'
    }
    $newHash = (Get-FileHash -LiteralPath $temp -Algorithm SHA256).Hash
    if ((Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash -ne $sourceHash) {
        throw 'BrowserAccess source changed during compilation.'
    }
    # A changed destination is never overwritten. Keep old bytes on failure.
    if ($hadOutput) {
        $null = Require-File $output
        if ((Get-FileHash -LiteralPath $output -Algorithm SHA256).Hash -ne $oldHash) {
            throw 'Staged BrowserAccess output changed during compilation.'
        }
        [IO.File]::Replace($temp, $output, [NullString]::Value)
    } else {
        if (Test-Path -LiteralPath $output) { throw 'Staged BrowserAccess output appeared during compilation.' }
        [IO.File]::Move($temp, $output)
    }
    if ((Get-FileHash -LiteralPath $output -Algorithm SHA256).Hash -ne $newHash) {
        throw 'Staged BrowserAccess verification failed; release stopped.'
    }
    Write-Output ('BrowserAccess rebuilt: source SHA256 ' + $sourceHash + '; helper SHA256 ' + $newHash)
} finally {
    # Exact unique temporary file only, no recursive deletion.
    if (Test-Path -LiteralPath $temp -PathType Leaf) { Remove-Item -LiteralPath $temp -Force }
}
