#requires -Version 7.0
param(
    [string] $MachineMaker = "$env:ProgramData\Sprut Technology\SprutCAM\Version 19\MachineMaker",
    [string] $ExportFolder
)
$ErrorActionPreference = 'Stop'
$managed = Join-Path $MachineMaker 'MachineMaker_Data/Managed'
foreach ($name in 'MachineCore.Math','MachineCore','Newtonsoft.Json') {
    [void][Reflection.Assembly]::LoadFrom((Join-Path $managed "$name.dll"))
}
$probe = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ("mm19-probe-" + [guid]::NewGuid()))
$color = [MachineCore.Mathematics.ColorRgba]::new(1,0,0,1)
$v = [MachineCore.Mathematics.Vector3D]
$triangle = [Assets.Scripts.Model.VisualModels.RenderSubMesh]::new($color,'Triangles',[int[]](0,1,2))
$mesh = [Assets.Scripts.Model.VisualModels.RenderMeshData]::new(
    'test','Generated',$false,1,
    @($v::new(0,0,0),$v::new(2,0,0),$v::new(0,3,0)),
    @($v::new(0,0,1),$v::new(0,0,1),$v::new(0,0,1)), @($color,$color,$color), @($triangle))
$bytes = [Assets.Scripts.Model.OSD.OSDWriter]::CreateOSDBytes($mesh,$color,$null,$null)
if (!$bytes -or $bytes.Length -lt 105) { throw 'OSD writer returned no mesh' }
$osd = Join-Path $probe.FullName 'triangle.osd'
[IO.File]::WriteAllBytes($osd,$bytes)
$token = [Threading.CancellationToken]::None
$decoded = [Assets.Scripts.Model.OSD.OSDReader]::Read($bytes,$token).GetAwaiter().GetResult()
if ($decoded.Vertices.Count -ne 3 -or $decoded.OGLVersion -ne 2) { throw 'OSD geometry mismatch' }
$matrix = [MachineCore.Mathematics.Matrix4x4D]::Identity
$matrix.set_Item(0,3,17)
if (![Assets.Scripts.Model.OSD.OSDWriter]::SetMatrixToOSD($osd,[ref]$matrix,$true,$true)) { throw 'Matrix write failed' }
$back = [Assets.Scripts.Model.OSD.OSDReader]::GetMatrixFromOSD($osd)
if ($back[0,3] -ne 17) { throw 'Matrix translation mismatch' }
# XML fixture tests the SCCollection writer/reader with a local asset and a parameter link.
$xmlPath = Join-Path $probe.FullName 'probe.xml'
$inputDoc = [xml]'<SCCollection ID=""><SCType ID="Probe" Type="AbstractMachine"><Schema><SCType ID="AxisX" Type="TMachineAxis"><AxisType DefaultValue="Linear"/><ParameterName DefaultValue="AxisXPos"/><ImageFile DefaultValue="triangle.osd"/></SCType></Schema><MachineStateParameters><SCType ID="AxisXPos" Type="TMachineStateParameter"><Address DefaultValue="X"/></SCType></MachineStateParameters></SCType></SCCollection>'
$reader = [Assets.Scripts.Serialization.MachineScheme.MachineSchemeDeserializer]
$writer = [Assets.Scripts.Serialization.MachineScheme.MachineSchemeSerializer]
$items = $reader::LoadSCCollectionItemsFromPath($inputDoc,$false)
if (!$writer::SaveToPath($items,$xmlPath)) { throw 'XML write failed' }
$outputDoc = [xml]::new()
$outputDoc.Load($xmlPath)
$ref = $outputDoc.SelectSingleNode('//Schema/SCType/ParameterName').GetAttribute('DefaultValue')
if (!$outputDoc.SelectSingleNode("//MachineStateParameters/SCType[@ID='$ref']")) { throw 'Axis parameter missing' }
if (!$outputDoc.SelectSingleNode('//SCType[@ID="SchemeContentHash"]') -or !$writer::CheckSchemeContentHash($outputDoc)) { throw 'XML hash check failed' }
$readBack = $reader::LoadSCCollectionItemsFromPath($xmlPath,$false)
if ($readBack[0].Id -ne 'Probe') { throw 'XML readback failed' }
[pscustomobject]@{ Directory=$probe.FullName; Bytes=$bytes.Length; Vertices=$decoded.Vertices.Count; TranslateX=$back[0,3]; StateParameter=$ref; XmlHashVerified=$true }
if ($ExportFolder) {
    $files = @(Get-ChildItem -LiteralPath $ExportFolder -File -Filter '*.ch')
    if (!$files.Count) { throw 'No generated hull files in export folder' }
    foreach ($file in $files) {
        $geometry = [IO.Path]::ChangeExtension($file.FullName, '.osd')
        $model = [Assets.Scripts.Model.OSD.OSDReader]::Read([IO.File]::ReadAllBytes($geometry),$token).GetAwaiter().GetResult()
        $collisions = [MachineCore.Helpers.Readers.CHFileReader]::LoadCHFile($file.FullName)
        if (!$model.Vertices.Count -or !$collisions.ConvexHulls.Count) { throw 'Empty native export' }
        [pscustomobject]@{ File=$file.BaseName; OsdVersion=$model.OGLVersion; Vertices=$model.Vertices.Count; Lines=$model.Lines.Count; Snaps=$model.SnapObjects.Count; ChVersion=$collisions.CHFileVersion; Hulls=$collisions.ConvexHulls.Count; Mode=$collisions.PresetMode }
    }
}
