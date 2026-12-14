#requires -Version 7.0
param(
    [Parameter(Mandatory)]$Machine,
    [Parameter(Mandatory)][string]$Folder
)

$ErrorActionPreference = 'Stop'

if ($Machine -isnot [Assets.Scripts.Model.Mechanisms.SwissType2FBMachine] -or $Machine.Nodes.Count -ne 10) {
    throw 'Expected a loaded SwissType2FBMachine with 10 nodes.'
}

function Get-SwissNodeRole($node) {
    $role = [string]$Machine.GetNodeTypeByNode($node)
    if ($role -ceq 'Unknown') {
        $role = [string]$Machine.GetSTMAxisIdByAdditNode($node)
    }
    return $role
}

function Assert-SwissChain($node, [string[]]$roles) {
    foreach ($role in $roles) {
        if ($null -eq $node -or (Get-SwissNodeRole $node) -cne $role) {
            throw "Unexpected $role in chain $($roles -join ' <- ')."
        }
        if ($role -ceq 'Base' -and ![object]::ReferenceEquals($node, $Machine.BaseNode)) {
            throw 'Chain does not reach the machine base.'
        }
        $node = $node.GetParent()
    }
    if ($null -ne $node) { throw 'The machine base has a parent.' }
}

function Read-SwissMatrix($matrix) {
    $values = [double[]]::new(16)
    foreach ($row in 0..3) {
        foreach ($column in 0..3) {
            $values[4 * $row + $column] = [double]$matrix[$row, $column]
        }
    }
    return ,$values
}

$connections = [ordered]@{ X1 = 'Linear'; B = 'Rotary'; C1 = 'Rotary'; C2 = 'Rotary' }
$axisNodes = @{}
foreach ($node in $Machine.Nodes) {
    $role = Get-SwissNodeRole $node
    $file = $node.VisualModel.FileName
    if ($role -cnotin $connections.Keys) {
        if ($file) { throw "Unexpected visual model on $role." }
        continue
    }
    if ($axisNodes.ContainsKey($role)) { throw "Duplicate image node for $role." }
    $axisNodes[$role] = $node
}

if ($axisNodes.Count -ne $connections.Count) { throw 'Expected image nodes X1, B, C1 and C2.' }
Assert-SwissChain $axisNodes.B @('B', 'X1', 'Y1', 'Base')
Assert-SwissChain $Machine.MainSpindle @('MainSpindle', 'C1', 'Z1', 'Base')
Assert-SwissChain $Machine.SubSpindle @('SubSpindle', 'C2', 'Z2', 'X2', 'Base')
if (![object]::ReferenceEquals($axisNodes.B.GetParent(), $axisNodes.X1) -or
    ![object]::ReferenceEquals($Machine.MainSpindle.GetParent(), $axisNodes.C1) -or
    ![object]::ReferenceEquals($Machine.SubSpindle.GetParent(), $axisNodes.C2)) {
    throw 'Unexpected axis identity in the restored chains.'
}
foreach ($spindle in @($Machine.MainSpindle, $Machine.SubSpindle)) {
    if ($spindle.GetIncomingConnectionType() -ne 'Fixed' -or $spindle.VisualModel.FileName) {
        throw "Unexpected connection or visual model on $(Get-SwissNodeRole $spindle)."
    }
}

$images = Join-Path $Folder 'Images'
$osd = [Assets.Scripts.Model.OSD.OSDReader]
$models = [ordered]@{}
foreach ($role in $connections.Keys) {
    $node = $axisNodes[$role]
    $connection = [string]$node.GetIncomingConnectionType()
    if ($connection -cne $connections[$role]) { throw "Unexpected connection on $role." }

    $file = $node.VisualModel.FileName
    $expectedFile = Join-Path $images "Axis$role.osd"
    if ($file -cne $expectedFile -or ![IO.File]::Exists($file)) {
        throw "Unexpected or missing image path for $role. Expected $expectedFile."
    }
    $bytes = [IO.File]::ReadAllBytes($file)
    $mesh = $osd::Read($bytes, [Threading.CancellationToken]::None).GetAwaiter().GetResult()
    if ($mesh.OGLVersion -ne 2 -or !$mesh.GroupedIndicesByColor.Count -or
        $mesh.Vertices.Count -ne 12 -or $mesh.SnapObjects.Count -ne 3) {
        throw "Expected an OGL 2 surface with 12 vertices and 3 snap objects on $role."
    }

    $models[$role] = [pscustomobject]@{
        parentRole = Get-SwissNodeRole ($node.GetParent())
        connection = $connection
        localMatrixRowMajor = Read-SwissMatrix ($osd::GetMatrixFromOSD($file))
        visualAfterXmlLoad = Read-SwissMatrix $node.VisualModel.Location.MatrixD
        vertices = $mesh.Vertices.Count
        snaps = $mesh.SnapObjects.Count
        sha256 = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($bytes)).ToLowerInvariant()
    }
}

[pscustomobject]$models
