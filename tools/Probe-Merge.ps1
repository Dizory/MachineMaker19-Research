#requires -Version 7.0
param(
    [string] $MachineMaker = "$env:ProgramData\Sprut Technology\SprutCAM\Version 19\MachineMaker",
    [switch] $Reverse,
    [ValidateSet(0,45,90)] [int] $Angle = 0
)
$ErrorActionPreference = 'Stop'
$fixture = & "$PSScriptRoot/Probe-MachineCore.ps1" -MachineMaker $MachineMaker
$first = Join-Path $fixture.Directory 'triangle.osd'
$second = Join-Path $fixture.Directory 'copy.osd'
Copy-Item -LiteralPath $first -Destination $second
$matrix = [MachineCore.Mathematics.Matrix4x4D]::Identity
$radians = $Angle * [Math]::PI / 180
$matrix.set_Item(0,0,[Math]::Cos($radians))
$matrix.set_Item(0,2,[Math]::Sin($radians))
$matrix.set_Item(2,0,-[Math]::Sin($radians))
$matrix.set_Item(2,2,[Math]::Cos($radians))
$matrix.set_Item(0,3,33)
if (![Assets.Scripts.Model.OSD.OSDWriter]::SetMatrixToOSD($second,[ref]$matrix,$true,$false)) {
    throw 'Could not set the second translation'
}
$sources = @($first,$second)
if ($Reverse) { [array]::Reverse($sources) }
$request = @{
    dir = $fixture.Directory
    objects = @(@{Name='merged.osd'; Objects=$sources})
} | ConvertTo-Json -Depth 4 -Compress
$bin = Join-Path $MachineMaker 'OSDMaker/bin'
$previous = [Environment]::CurrentDirectory
$previousPath = $env:Path
try {
    [Environment]::CurrentDirectory = $MachineMaker
    $env:Path += ";$bin"
    if (!('MM19Merge' -as [type])) {
        Add-Type -TypeDefinition @"
using System.Runtime.InteropServices;
public static class MM19Merge {
    [DllImport(@"$bin\OSDMaker.dll")] public static extern void Initialize(int tolerance);
    [DllImport(@"$bin\OSDMaker.dll", EntryPoint="MergeOSDFiles", ExactSpelling=true)]
    public static extern int Merge([MarshalAs(UnmanagedType.LPWStr)] string json);
    [DllImport(@"$bin\OSDMaker.dll", EntryPoint="Finalize")] public static extern void Close();
}
"@
    }
    [MM19Merge]::Initialize(0)
    try { $rc = [MM19Merge]::Merge($request) }
    finally { [MM19Merge]::Close() }
} finally {
    [Environment]::CurrentDirectory = $previous
    $env:Path = $previousPath
}
$target = Join-Path $fixture.Directory 'merged.osd'
$bytes = [IO.File]::ReadAllBytes($target)
$mesh = [Assets.Scripts.Model.OSD.OSDReader]::Read($bytes, [Threading.CancellationToken]::None).GetAwaiter().GetResult()
$mergedMatrix = [Assets.Scripts.Model.OSD.OSDReader]::GetMatrixFromOSD($target)
if (!$rc -or $mesh.OGLVersion -ne 2 -or $mesh.Vertices.Count -ne 6) { throw 'Unexpected merge result' }
$expected = @()
foreach ($source in $sources) {
    $pose = [Assets.Scripts.Model.OSD.OSDReader]::GetMatrixFromOSD($source)
    foreach ($pair in @(@(0,0), @(2,0), @(0,3))) {
        $expected += ,@(foreach ($row in 0..2) {
            $pose[$row,0]*$pair[0] + $pose[$row,1]*$pair[1] + $pose[$row,3]
        })
    }
}
$maxError = 0.0
foreach ($i in 0..5) {
    $point = $mesh.Vertices[$i]
    foreach ($row in 0..2) {
        $world = $mergedMatrix[$row,0]*$point.X + $mergedMatrix[$row,1]*$point.Y +
                 $mergedMatrix[$row,2]*$point.Z + $mergedMatrix[$row,3]
        $maxError = [Math]::Max($maxError, [Math]::Abs($world - $expected[$i][$row]))
    }
}
if ($maxError -gt 1e-5) { throw "Merged positions differ by $maxError" }
[pscustomobject]@{
    Directory = $fixture.Directory
    Reverse = $Reverse.IsPresent
    Angle = $Angle
    MaxCoordinateError = $maxError
    ReturnCode = $rc
    OSDVersion = $mesh.OGLVersion
    Vertices = $mesh.Vertices.Count
    Bytes = $bytes.Length
    TranslationX = $mergedMatrix[0,3]
    InputFilesLeft = @($sources | Where-Object { Test-Path -LiteralPath $_ }).Count
    Coordinates = ($mesh.Vertices | ForEach-Object { "$($_.X),$($_.Y),$($_.Z)" }) -join ' | '
}
