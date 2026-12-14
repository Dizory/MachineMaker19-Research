#requires -Version 7.0
# Run only through Probe-FixedImages.ps1 -CollisionPairProbe in a fresh pwsh process.
# Build a new geometry-free template. No customer schemes, CAM or simulation.
$folder=Join-Path $CaseRoot ('pair-'+[guid]::NewGuid().ToString('N'))
if (Test-Path -LiteralPath $folder) {throw 'occupied'}
[void][IO.Directory]::CreateDirectory((Join-Path $folder 'Images'))
$assembly=[MM19LayoutHost]::Assembly
$save=[Assets.Scripts.Model.Assembly.AssemblySerializationSession]::new()
$load=[MM19LayoutHost]::LoadSession
[MM19LayoutHost]::SaveSession=$save
[MM19LayoutHost]::Mechanism=$machine
$info=[Assets.Scripts.Serialization.MachineScheme.MachineSchemeData.MachineCollectionParametersData]
$z=@($machine.Nodes | Where-Object { $_.AxisParameters.Address -ceq 'Z' })
$x=@($machine.Nodes | Where-Object { $_.AxisParameters.Address -ceq 'X' })
if ($x.Count -ne 1 -or $z.Count -ne 1) {throw 'axes'}
[void]$machine.AddNode('ProbeChild',$z[0],[Assets.Scripts.Model.MachineNode+ConnectionType]::Fixed)
$assembly.Mechanisms.Add($machine)
$save.Start()
$save.SetMechanisms($assembly.Mechanisms)
$save.SetSchemeMainFolder($folder)
$name='MM09Pair'
$collection=$loader::LoadInheritedFromAbstractMachine($name)
$save.SetMachineCollection($collection)
$collection.Caption=$name
[void]$ext::AddChildObject($collection,'GUID',[guid]::NewGuid().ToString('B'))
[void]$ext::AddChildObject($collection,'Name',$name)
$schema=$ext::GetChildByType($collection,'Schema')
if (!$schema) {$schema=$ext::GetChildById($collection,'Schema')}
$ext::MakeObjectByType($schema,$collection.XMLObjectType)
$schema.Parent=$collection
[void]$data::SaveMillingMachine($schema,$machine)
$assembly.AddIgnoreCollision($z[0],$x[0],$false,$false)
$info::SaveCollisionsNodeList($collection)
$path=Join-Path $folder "$name.xml"
if (!$writer::SaveToPath($save.GetResultSCCollection(),$path)) {throw 'save'}
$doc=[xml][IO.File]::ReadAllText($path)
if (!$writer::CheckSchemeContentHash($doc)) {throw 'hash'}
$pairs=$doc.SelectNodes('/SCCollection/SCType/Simulation/CDIgnoreList/SCArray/CollisionPair')
if ($pairs.Count -ne 1 -or $pairs[0].Node1.NodeID -cne 'AxisZ' -or
    $pairs[0].Node2.NodeID -cne 'AxisX' -or $pairs[0].Node1.WithChildren -cne 'False' -or
    $pairs[0].Node2.WithChildren -cne 'False') {throw 'unexpected XML collision pair'}
if (Test-Path -LiteralPath (Join-Path $folder "$name.cdil")) {throw 'unexpected sidecar'}
$assembly.IgnoreCollisionList.Clear()
$load.Start()
$load.SetSCCollectionItems($loader::LoadSCCollectionItemsFromPath($path), $path)
$back=$conv::LoadMechanismFromXML($load.Schema,$folder,$true).GetAwaiter().GetResult()
if ($back.Count -ne 1 -or $back[0].Nodes.Count -ne $machine.Nodes.Count) {throw 'node count'}
$sim=$ext::GetChildByType($load.MachineCollectionItem,'Simulation')
if (!$sim) {$sim=$ext::GetChildById($load.MachineCollectionItem,'Simulation')}
if (!$sim) {throw 'no simulation section'}
$prior=$assembly.IgnoreCollisionList.Count
if (!$prior) {$info::LoadIgnoreCollisions($sim)}
$items=$assembly.IgnoreCollisionList
if ($items.Count -ne 1) {throw "restored pairs $($items.Count)"}
$pair=$items[0]
if ($pair.FirstNode.AxisParameters.Address -cne 'Z' -or $pair.SecondNode.AxisParameters.Address -cne 'X' -or
    $pair.FirstNodeWithChildren -or $pair.SecondNodeWithChildren) {throw 'restored pair mismatch'}
if (!$back[0].Nodes.Contains($pair.FirstNode) -or !$back[0].Nodes.Contains($pair.SecondNode)) {throw 'original nodes'}
$children=@($back[0].Nodes | Where-Object Name -ceq 'ProbeChild')
if ($children.Count -ne 1 -or ![object]::ReferenceEquals(
    $children[0].GetIncomingConnectionPlace($true).Connection.Parent.Owner,$pair.FirstNode)) {throw 'child parent'}
[pscustomobject]@{nodes=$back[0].Nodes.Count; pairsBeforeExplicitLoad=$prior; pairs=$items.Count
    first=$pairs[0].Node1.NodeID; second=$pairs[0].Node2.NodeID; withChildren=$false; simulated=$false} | ConvertTo-Json -Compress
