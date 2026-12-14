#requires -Version 7.0
# Private child of verify_swiss_spindles.py. Accept only the four synthetic snapshots.
param([Parameter(Mandatory)][ValidateSet(19,20)][int]$Version)
$ErrorActionPreference = 'Stop'
$job = [Console]::In.ReadToEnd() | ConvertFrom-Json -AsHashtable
$pins = @{
    X1='b99e0e05d3391e70b45264b753fa60a18a34aa1e3d66457e33fde86574212e7d'
    B='563b8cba4f47e6a46c0df4310357e3ded232f3afbca61beebeae4c9ef4a0763a'
    C1='f0bfa45f3e60d7e44fb7fe05251507ca8b73e8272b906a7b47ee5b62624708eb'
    C2='0ad2e3d523d0650dc7f7978508f004918bceabe8bdb0033b490582250541c9d5'
}
if ($job.Count -ne 4) { throw 'Expected four snapshots' }
$inputs = [IO.Directory]::CreateTempSubdirectory('SwissControl-').FullName
foreach ($key in $pins.Keys) {
    $data = [Convert]::FromBase64String($job[$key])
    if ([Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($data)) -ne $pins[$key]) {
        throw "Unexpected snapshot on $key"
    }
    $stream = [IO.File]::Open((Join-Path $inputs "Axis$key.osd"),'CreateNew','Write','None')
    try { $stream.Write($data,0,$data.Length) } finally { $stream.Dispose() }
}

$install = "$env:ProgramData\Sprut Technology\SprutCAM\Version $Version\MachineMaker"
$cam = "$env:ProgramFiles\Sprut Technology\SprutCAM $Version\Bin64\sc.exe"
$files = Join-Path $install 'MachineMaker_Data'
$settingsHash = (Get-FileHash -LiteralPath "$files/globalgamemanagers").Hash
$assemblyHash = (Get-FileHash -LiteralPath "$files/Managed/Assembly-CSharp.dll").Hash
$coreHash = (Get-FileHash -LiteralPath "$files/Managed/MachineCore.dll").Hash
$builds = Get-Content -Raw -LiteralPath "$PSScriptRoot/../contracts/layout/editor-builds.json" | ConvertFrom-Json
$build = @($builds | Where-Object {
    $_.globalManagersSha256 -eq $settingsHash -and $_.assemblySha256 -eq $assemblyHash -and
    $_.coreSha256 -eq $coreHash -and $_.isNightBuildVersion -is [bool]
})
if ($build.Count -ne 1) { throw 'Unreviewed editor build' }
& "$PSScriptRoot/Initialize-LayoutHost.ps1" -MachineMaker $install -CamExe $cam
$machine = [Assets.Scripts.Model.Mechanisms.SwissType2FBMachine]::new()
$machine.ProcessInitNodesAddressables([MM19LayoutHost]::Assembly.Mechanisms)
$variants = @($machine.GetTemplateTypes() | Where-Object { $_.Item2 -ceq 'Type A (X2 - Y)' })
if ($variants.Count -ne 1 -or !$machine.ChangeKinematicsByTemplateType($variants[0].Item1)) {
    throw 'Expected a unique Swiss Type A (X2 - Y)'
}
$probe = @{
    Machine=$machine; Folder=[IO.Directory]::CreateTempSubdirectory('SwissSpindles-').FullName
    Variant=$variants[0].Item2; Blocks='Main'; HolderPoses=$true; SocketPairs=$true
    Initial=45.25; Design=12.5; PairInputs=$inputs; SpindleBuild=$build[0]
}
& "$PSScriptRoot/Probe-SwissXml.ps1" @probe | ConvertTo-Json -Depth 8 -Compress
