#requires -Version 7.0
param([string] $MachineMaker = "$env:ProgramData\Sprut Technology\SprutCAM\Version 19\MachineMaker")
$ErrorActionPreference = 'Stop'
$fixture = & "$PSScriptRoot/Probe-MachineCore.ps1" -MachineMaker $MachineMaker
$path = Join-Path $fixture.Directory 'probe.xml'
$original = [IO.File]::ReadAllText($path)
$writer = [Assets.Scripts.Serialization.MachineScheme.MachineSchemeSerializer]

function Test-Scheme([string] $caseName, [bool] $expected) {
    $document = [Xml.XmlDocument]::new()
    $document.Load($path)
    $actual = $writer::CheckSchemeContentHash($document)
    if ($actual -ne $expected) { throw "$caseName returned $actual" }
    [pscustomobject]@{ Case=$caseName; HashMatches=$actual }
}

Test-Scheme 'Original' $true
[IO.File]::SetLastWriteTimeUtc($path, [datetime]::UtcNow.AddDays(-1))
Test-Scheme 'Timestamp changed' $true
$compact = $original -replace '>\s+<', '><'
if ($compact -ceq $original) { throw 'Fixture has no indentation' }
[IO.File]::WriteAllText($path, $compact)
Test-Scheme 'Indentation removed' $true
$changed = $original.Replace('DefaultValue="Linear"', 'DefaultValue="Rotary"')
if ($changed -ceq $original) { throw 'Fixture has no linear axis' }
[IO.File]::WriteAllText($path, $changed)
Test-Scheme 'Axis type edited' $false
[IO.File]::WriteAllText($path, $original)
$osd = Join-Path $fixture.Directory 'triangle.osd'
$matrix = [MachineCore.Mathematics.Matrix4x4D]::Identity
$matrix.set_Item(0,3,33)
if (![Assets.Scripts.Model.OSD.OSDWriter]::SetMatrixToOSD($osd,[ref]$matrix,$true,$true)) { throw 'OSD update failed' }
$readBack = [Assets.Scripts.Model.OSD.OSDReader]::GetMatrixFromOSD($osd)
if ($readBack[0,3] -ne 33) { throw 'OSD readback mismatch' }
Test-Scheme 'Only OSD translation changed' $true
