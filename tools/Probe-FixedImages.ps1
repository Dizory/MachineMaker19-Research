#requires -Version 7.0
# Run only from the fixed-image verification scripts, in a fresh pwsh process for each generated case.
param(
    [Parameter(Mandatory)] [string] $MachineMaker,
    [Parameter(Mandatory)] [string] $CamExe,
    [Parameter(Mandatory)] [string] $Server,
    [Parameter(Mandatory)] [string] $CaseRoot,
    [ValidateSet('none','X','Z','XZ')] [string] $Variant = 'XZ',
    [ValidateSet('AB','BA','12','21')] [string] $SiblingOrder,
    [switch] $WithoutX,
    [switch] $OccurrencePlan
)
$ErrorActionPreference = 'Stop'
& "$PSScriptRoot/Probe-Template.ps1" -MachineMaker $MachineMaker -CamExe $CamExe | Out-Null
if (!('MM19LayoutHost' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Reflection;
public class MM19LayoutHost : DispatchProxy {
    public static object Assembly;
    public static object LoadSession;
    public static object SaveSession;
    public static object Mechanism;
    protected override object Invoke(MethodInfo method, object[] args) {
        switch (method.Name) {
            case "get_Assembly": return Assembly;
            case "get_LoadSession": return LoadSession;
            case "get_SaveSession": return SaveSession;
            case "get_Mechanism": return Mechanism;
            case "IsLocalizableTableKey": return false;
            case "Generate": return Guid.NewGuid().ToString((bool)args[0] ? "N" : "D");
            case "GetEnglishStringValue": return args[0].ToString();
            default: throw new NotSupportedException(method.Name);
        }
    }
}
'@
}
[IGuidGenerator]::SetInstance([Reflection.DispatchProxy]::Create([IGuidGenerator],[MM19LayoutHost]))
[ILocalizationProvider]::SetInstance([Reflection.DispatchProxy]::Create([ILocalizationProvider],[MM19LayoutHost]))
[MM19LayoutHost]::Assembly = [Assets.Scripts.Model.Assembly.Assembly]::new()
[MM19LayoutHost]::LoadSession = [Assets.Scripts.Model.Assembly.AssemblyDeserializationSession]::new()
[IAssemblyProvider]::SetInstance([Reflection.DispatchProxy]::Create([IAssemblyProvider],[MM19LayoutHost]))
$loader=[Assets.Scripts.Serialization.MachineScheme.MachineSchemeDeserializer]

$id='MillMachine_3d_Z_Tool_YX_Workpiece'
$type=[Reflection.Assembly]::LoadFrom($Server).GetType('MachineMakerMcp.MillingResources',$true)
$resources=$type.GetMethod('Load').Invoke($null,@($MachineMaker))
$geo=$type.GetProperty('Geometry').GetValue($resources)
$extText=$type.GetProperty('Extensions').GetValue($resources)
[Assets.Scripts.Model.Mechanisms.GenericGeometryTemplate]::TextLoader=[Func[string,string]] { param($name) if($name -eq $id){return $geo};throw 'unexpected layout' }
$loader::InternalResourceText=[Func[string,string]] { param($resource) if([IO.Path]::GetFileName($resource) -eq 'MillingMachineExtensions'){return $extText};throw 'unexpected resource' }
$ids=[Assets.Scripts.Model.Mechanisms.GenericMillingGeometry]::SupportedTemplates
if($id -notin $ids){throw "template missing: $ids"}
$machine=[Assets.Scripts.Model.Mechanisms.MillingMachine]::new()
$machine.EnableGeneric()
if (!$machine.ChangeKinematicsByTemplateType($id)) {throw 'template failure'}
$writer=[Assets.Scripts.Serialization.MachineScheme.MachineSchemeSerializer]
$conv=[Assets.Scripts.Serialization.MachineScheme.MachineSchemeDataConverter]
$data=[Assets.Scripts.Serialization.MachineScheme.MachineSchemeData.MillingMachineData]
$ext=[Assets.Scripts.Model.MachineScheme.SCTypeExtensions]

$plan=Get-Content -LiteralPath "$CaseRoot/cases.json" -Raw | ConvertFrom-Json -AsHashtable
$nodes=@{}
if ($OccurrencePlan) {
    if ($SiblingOrder -or $WithoutX) {throw 'conflicting case options'}
    foreach ($key in $plan.Keys) {
        if ($key -cnotmatch '^[XYZ](Part[A-F0-9]{16})?\z' -or
            $plan[$key].source -cnotin 'Slide','Head') {throw 'unexpected fixture key'}
        $axis=$key.Substring(0,1)
        $parent=$machine.Nodes | Where-Object { $_.AxisParameters.Address -eq $axis }
        if ($key.Length -eq 1) {
            $nodes[$key]=$parent
        } else {
            $nodes[$key]=$machine.AddNode($key,$parent,[Assets.Scripts.Model.MachineNode+ConnectionType]::Fixed)
        }
    }
} else {
    foreach($axis in 'X','Z'){
        $parent=$machine.Nodes | Where-Object { $_.AxisParameters.Address -eq $axis }
        if (!$WithoutX -or $axis -ne "X") { $nodes[$axis]=$parent }
        if ($SiblingOrder) {
            if ($axis -eq 'X') {
                foreach ($suffix in $SiblingOrder.ToCharArray()) {
                    $part = 'XPart' + $suffix
                    $nodes[$part]=$machine.AddNode($part,$parent,[Assets.Scripts.Model.MachineNode+ConnectionType]::Fixed)
                }
            }
        } elseif ($Variant.Contains($axis)){
            $nodes[$axis+'Aux']=$machine.AddNode($axis+'Aux',$parent,[Assets.Scripts.Model.MachineNode+ConnectionType]::Fixed)
        }
    }
}

# Pin the exact bytes for each occurrence before creating any draft directory.
$payloads=@{}
foreach ($key in $nodes.Keys) {
    $inputKey=if ($OccurrencePlan) {$plan[$key].source} elseif ($key.StartsWith('XPart')) {'Shared'} else {$key}
    if (!$payloads.ContainsKey($inputKey)) {
        $payloads[$inputKey]=[IO.File]::ReadAllBytes((Join-Path $CaseRoot "$inputKey.osd"))
    }
    $hash=[Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($payloads[$inputKey]))
    if ($hash -ne $plan[$key].sha256) {throw 'OSD_DIGEST_MISMATCH'}
}

function Invoke-FixedImageRoundTrip($machine, $nodes, $previous) {
    $save=[Assets.Scripts.Model.Assembly.AssemblySerializationSession]::new()
    $load=[Assets.Scripts.Model.Assembly.AssemblyDeserializationSession]::new()
    [MM19LayoutHost]::LoadSession=$load
    [MM19LayoutHost]::Assembly.Mechanisms.Clear()
    [MM19LayoutHost]::SaveSession=$save
    [MM19LayoutHost]::Mechanism=$machine
    $name="MM09_"+[guid]::NewGuid().ToString("N")
    $folder=Join-Path $CaseRoot $name
    $images=Join-Path $folder Images
    if(Test-Path -LiteralPath $folder){throw 'occupied'}
    [void][IO.Directory]::CreateDirectory($images)
    $path=Join-Path $folder "$name.xml"
    $guid=[guid]::NewGuid().ToString("B")
    [MM19LayoutHost]::Assembly.Mechanisms.Add($machine)
    $save.Start()
    $save.SetMechanisms([MM19LayoutHost]::Assembly.Mechanisms)
    $save.SetSchemeMainFolder($folder)
    $collection=$loader::LoadInheritedFromAbstractMachine($name)
    $save.SetMachineCollection($collection)
    $collection.Caption=$name
    [void]$ext::AddChildObject($collection, 'GUID', $guid)
    [void]$ext::AddChildObject($collection, 'Name', $name)
    $schema=$ext::GetChildByType($collection,'Schema')
    if(!$schema){$schema=$ext::GetChildById($collection,'Schema')}
    $ext::MakeObjectByType($schema,$collection.XMLObjectType)
    $schema.Parent=$collection

    foreach($key in $nodes.Keys){
        $node=$nodes[$key]
        $target=Join-Path $images "$key.osd"
        if ($previous) {
            $source=Join-Path $previous "$key.osd"
            if ($node.VisualModel.FileName -ne $source) {throw 'previous path'}
            $requested=[Assets.Scripts.Model.OSD.OSDReader]::GetMatrixFromOSD($source)
            [IO.File]::Copy($source,$target,$false)
        } else {
            $inputKey=if ($OccurrencePlan) {$plan[$key].source} elseif ($key.StartsWith('XPart')) {'Shared'} else {$key}
            $stream=[IO.File]::Open($target,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write)
            try { $stream.Write($payloads[$inputKey],0,$payloads[$inputKey].Length) }
            finally { $stream.Dispose() }
            $requested=[MachineCore.Mathematics.Matrix4x4D]::Identity
            foreach($r in 0..3){foreach($c in 0..3){$requested."m$r$c"=[double]$plan[$key].matrix[($r*4+$c)]}}
        }
        $node.VisualModel.FileName=$target
        $node.VisualModel.Location.SetMatrixD([ref]$requested)
    }
    [void]$data::SaveMillingMachine($schema,$machine)
    if(!$writer::SaveToPath($save.GetResultSCCollection(), $path)){throw 'save'}
    $doc=[xml][IO.File]::ReadAllText($path)
    if(!$writer::CheckSchemeContentHash($doc)){throw 'hash'}
    $m=$doc.SelectSingleNode("/SCCollection/SCType[@ID='$name' and @Type='AbstractMachine']")
    if($m.GUID.DefaultValue -ne $guid -or $m.SelectSingleNode('Name').DefaultValue -ne $name){throw 'id'}

    $load.Start()
    $load.SetSCCollectionItems($loader::LoadSCCollectionItemsFromPath($path), $path)
    $back=$conv::LoadMechanismFromXML($load.Schema,$folder,$true).GetAwaiter().GetResult()
    if($back.Count -ne 1 -or $back[0].Nodes.Count -ne $machine.Nodes.Count){throw 'unexpected node count'}
    $seen=@{}
    foreach($node in $back[0].Nodes){
        $orig=@($machine.Nodes | Where-Object Name -eq $node.Name)
        if($orig.Count -ne 1){throw 'unexpected node'}
        $original=$orig[0]
        $parent=$node.GetIncomingConnectionPlace($true).Connection.Parent.Owner
        if($parent.Name -ne $original.GetIncomingConnectionPlace($true).Connection.Parent.Owner.Name -or
           $node.AxisParameters.Address -ne $original.AxisParameters.Address -or
           $node.GetIncomingConnectionType() -ne $original.GetIncomingConnectionType()){throw 'connection'}
        $key=if($nodes.ContainsKey($node.Name)){$node.Name}else{$node.AxisParameters.Address}
        if(!$key -or !$nodes.ContainsKey($key)){
            if($node.VisualModel.FileName){throw 'extra image'}
            continue
        }
        $seen.Add($key,$node)
        if($key.Length -gt 1 -and ($node.AxisParameters.Address -or
            $node.GetIncomingConnectionType() -ne 'Fixed' -or
            $parent.AxisParameters.Address -cne $key.Substring(0,1))){throw 'unexpected fixed child'}
        $file=Join-Path $images "$key.osd"
        if($node.VisualModel.FileName -ne $file){throw 'path'}
        $matrix=[Assets.Scripts.Model.OSD.OSDReader]::GetMatrixFromOSD($file)
        foreach($r in 0..3){foreach($c in 0..3){
            $value=[double]$plan[$key].matrix[($r*4+$c)]
            if(!([Math]::Abs($matrix[$r,$c]-$value) -lt 1e-8)){throw 'pose'}
        }}
    }
    if($seen.Count -ne $nodes.Count){throw 'missing image'}
    $report=[pscustomobject]@{id=$name;guid=$guid;nodes=$back[0].Nodes.Count;axesCount=$back[0].AxesCount}
    return @{report=$report;loaded=$back[0];images=$images;nodes=$seen}
}

# The second writer restores each visual pose from the first output before assigning a new path.
$first=Invoke-FixedImageRoundTrip $machine $nodes $null
if (!$SiblingOrder -and !$OccurrencePlan) {
    $first.report | ConvertTo-Json -Compress
    return
}
$directory=Split-Path $first.images
$before=Get-ChildItem -LiteralPath $directory -File -Recurse | Get-FileHash
$second=Invoke-FixedImageRoundTrip $first.loaded $first.nodes $first.images
$after=Get-ChildItem -LiteralPath $directory -File -Recurse | Get-FileHash
if (Compare-Object $before $after -Property Path,Hash) {throw 'first draft changed'}
@($first.report,$second.report) | ConvertTo-Json -Compress
