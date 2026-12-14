#requires -Version 7.0
# A private child process of verify_swiss_final_load.py. Only the pinned synthetic case is accepted.
param([Parameter(Mandatory)][ValidateSet(19,20)][int]$Version)
$ErrorActionPreference = 'Stop'
$job = [Console]::In.ReadToEnd() | ConvertFrom-Json
$id = $job.id
$guid = $job.guid
if ($id -cnotmatch '\AMM_[a-f0-9]{32}\z' -or
    $guid -cnotmatch '\A\{[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}\}\z' -or
    $job.manifestSha256 -cne 'bdfd2fa7b716982d59678574c4c4442383036e9ab61dec9bdd2f006445782794') {
    throw 'Unexpected synthetic assembly'
}
function Get-Digest([byte[]]$bytes) {
    [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($bytes)).ToLowerInvariant()
}

$xml = [Convert]::FromBase64String($job.xml)
if ((Get-Digest $xml) -cne $job.xmlSha256 -or $xml.Length -ne 10280) { throw 'XML receipt mismatch' }
$profiles = @{
    19 = '54cbb7bcf6acd83c0ebd328b10e00f9674c113a8f420cf247a4017ac7d862dc4'
    20 = '35c8cdc2675fc2a0457d9f2a682dc25e80537601697e2ad63da7de1c282dc42c'
}
# Compare a separate string with only per-run identifiers and checksum abstracted.
# The loader always sees the unmodified bytes and validates the real scheme hash.
$text = [Text.UTF8Encoding]::new($false,$true).GetString($xml).TrimStart([char]0xfeff)
$profile = $text.Replace($id,'ID').Replace($guid,'GUID')
$profile = $profile -creplace '(?<=ID="MechanismGuid" Type="String" DefaultValue=")[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}(?=")','MECH'
$profile = $profile -creplace '(?<=ID="SchemeContentHash" Type="String" Enabled="False" DefaultValue=")[0-9a-f]{64}(?=")','HASH'
if ((Get-Digest ([Text.Encoding]::UTF8.GetBytes($profile))) -cne $profiles[$Version]) {
    throw 'Unexpected scheme profile'
}

$pins = @{
    X1 = 'b99e0e05d3391e70b45264b753fa60a18a34aa1e3d66457e33fde86574212e7d'
    B = 'ee8ca0cf081c84303a3f5522ec9e4db85eb90423be7eaed3a0feef9834be5baa'
}
$bytes = @{}
foreach ($key in $pins.Keys) {
    $bytes[$key] = [Convert]::FromBase64String($job.images.$key)
    if ((Get-Digest $bytes[$key]) -cne $pins[$key]) { throw "Unexpected image $key" }
}
$doc = [xml]$text
$machineXml = $doc.SelectSingleNode("/SCCollection/SCType[@Type='SwissLathe2ChannelTemplate' and @ID='$id']")
$x1Xml = $machineXml.SelectSingleNode('Schema/AxisY1/AxisX1')
if ($machineXml.GUID.DefaultValue -cne $guid -or $machineXml.SelectSingleNode('Name').DefaultValue -cne $id -or
    $doc.SelectNodes('//ImageFile').Count -ne 2 -or $x1Xml.ImageFile.DefaultValue -cne 'Images\AxisX1.osd' -or
    $x1Xml.AxisB.ImageFile.DefaultValue -cne 'Images\AxisB.osd') { throw 'Wrong identity or image links' }

$install = "$env:ProgramData\Sprut Technology\SprutCAM\Version $Version\MachineMaker"
$cam = "$env:ProgramFiles\Sprut Technology\SprutCAM $Version\Bin64\sc.exe"
& "$PSScriptRoot/Initialize-LayoutHost.ps1" -MachineMaker $install -CamExe $cam
$reader = [Assets.Scripts.Serialization.MachineScheme.MachineSchemeDeserializer]
$writer = [Assets.Scripts.Serialization.MachineScheme.MachineSchemeSerializer]
$swiss = [Assets.Scripts.Serialization.MachineScheme.MachineSchemeData.SwissTypeMachineData]
$ext = [Assets.Scripts.Model.MachineScheme.SCTypeExtensions]
if (!$writer::CheckSchemeContentHash($doc)) { throw 'Invalid scheme hash' }

$folder = [IO.Directory]::CreateTempSubdirectory('SwissFinal-').FullName
$images = [IO.Directory]::CreateDirectory((Join-Path $folder 'Images')).FullName
$path = Join-Path $folder "$id.xml"
function Write-NewFile([string]$name, [byte[]]$data) {
    $stream = [IO.File]::Open($name, 'CreateNew', 'Write', 'None')
    try { $stream.Write($data,0,$data.Length) } finally { $stream.Dispose() }
}
Write-NewFile $path $xml
foreach ($key in $pins.Keys) { Write-NewFile (Join-Path $images "Axis$key.osd") $bytes[$key] }

function Test-AssemblyFiles {
    if ([IO.Directory]::GetFileSystemEntries($folder).Length -ne 2 -or
        [IO.Directory]::GetFileSystemEntries($images).Length -ne 2 -or
        (Get-FileHash -LiteralPath $path).Hash -ne $job.xmlSha256) { throw 'Unexpected file set or changed XML' }
    foreach ($key in $pins.Keys) {
        if ((Get-FileHash -LiteralPath (Join-Path $images "Axis$key.osd")).Hash -ne $pins[$key]) {
            throw "Changed $key image"
        }
    }
}
Test-AssemblyFiles
$load = [MM19LayoutHost]::LoadSession
$load.Start()
$load.SetSCCollectionItems($reader::LoadSCCollectionItemsFromPath($path),$path)
$machines = $swiss::LoadSwissTypeMachineFromXML($load).GetAwaiter().GetResult()
if ($machines.Count -ne 1 -or $machines[0].Nodes.Count -ne 10 -or
    $ext::GetChildByType($load.MachineCollectionItem,'GUID').DefaultValue -cne $guid -or
    $ext::GetChildByType($load.MachineCollectionItem,'Name').DefaultValue -cne $id) { throw 'Unexpected restored machine' }
$machine = $machines[0]
$frames = & "$PSScriptRoot/Read-SwissAssemblyFrames.ps1" -Machine $machine
$models = @{}
$osd = [Assets.Scripts.Model.OSD.OSDReader]
foreach ($node in $machine.Nodes) {
    $key = [string]$machine.GetNodeTypeByNode($node)
    $file = $node.VisualModel.FileName
    if (!$pins.ContainsKey($key)) {
        if ($file) { throw "Unexpected visual model on $key" }
        continue
    }
    if ($file -ne (Join-Path $images "Axis$key.osd")) { throw "Unexpected path for $key" }
    $mesh = $osd::Read([IO.File]::ReadAllBytes($file),[Threading.CancellationToken]::None).GetAwaiter().GetResult()
    if ($mesh.OGLVersion -ne 2 -or !$mesh.Vertices.Count -or !$mesh.GroupedIndicesByColor.Count) {
        throw "Missing surface on $key"
    }
    $pose = $osd::GetMatrixFromOSD($file)
    $visual = $node.VisualModel.Location.MatrixD
    $matrix = foreach ($r in 0..3) { foreach ($c in 0..3) { [double]$pose[$r,$c] } }
    $models[$key] = [pscustomobject]@{
        vertices = $mesh.Vertices.Count
        snaps = $mesh.SnapObjects.Count
        localMatrixRowMajor = $matrix
        visualAfterXmlLoad = @(foreach ($r in 0..3) { foreach ($c in 0..3) { [double]$visual[$r,$c] } })
    }
}
Test-AssemblyFiles
[pscustomobject]@{ id=$id; guid=$guid; xmlSha256=$job.xmlSha256; frames=$frames; images=$models } |
    ConvertTo-Json -Depth 6 -Compress
