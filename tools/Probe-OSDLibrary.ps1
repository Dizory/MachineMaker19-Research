#requires -Version 7.0
param(
    [string] $MachineMaker = "$env:ProgramData\Sprut Technology\SprutCAM\Version 19\MachineMaker",
    [string] $Library = "$env:ProgramData\Sprut Technology\SprutCAM\Version 19\Machines\Schemas",
    [int] $Limit = 0
)
$ErrorActionPreference = 'Stop'
$dlls = foreach ($name in 'MachineCore.Math','MachineCore','Newtonsoft.Json') {
    $path = Join-Path $MachineMaker "MachineMaker_Data/Managed/$name.dll"
    [void][Reflection.Assembly]::LoadFrom($path)
    $path
}
if (!('MM19VertexHash' -as [type])) {
    $ref = @((Get-ChildItem "$PSHOME/ref/*.dll").FullName) + $dlls
    Add-Type -ReferencedAssemblies $ref -TypeDefinition @'
using Assets.Scripts.Model.OSD;
using Assets.Scripts.Model.SnapObjects;
using MachineCore.Mathematics;
using System;
using System.IO;
using System.Security.Cryptography;
public class MM19VertexHash {
    public static string[] Values(OSDReaderMeshData mesh) {
        using var buffer = new MemoryStream();
        using var writer = new BinaryWriter(buffer);
        string Digest() {
            var value = Convert.ToHexString(SHA256.HashData(buffer.GetBuffer().AsSpan(0, (int)buffer.Length)));
            buffer.SetLength(0);
            return value;
        }
        foreach (var v in mesh.Vertices) { writer.Write((float)v.X); writer.Write((float)v.Y); writer.Write((float)v.Z); }
        var vertices = Digest();
        foreach (var v in mesh.Normals) { writer.Write((float)v.X); writer.Write((float)v.Y); writer.Write((float)v.Z); }
        var normals = Digest();
        foreach (var pair in mesh.GroupedIndicesByColor) {
            writer.Write(pair.Item2.Count);
            foreach (int i in pair.Item2) writer.Write(i);
        }
        var indices = Digest();
        for (int c=0; c<4; c++) for (int r=0; r<4; r++) writer.Write(mesh.Matrix[r,c]);
        var matrix = Digest();
        void Vector(Vector3D v) { writer.Write(v.X); writer.Write(v.Y); writer.Write(v.Z); }
        foreach (var snap in mesh.SnapObjects) {
            switch (snap) {
                case SnapPoint p:
                    writer.Write((byte)8); Vector(p.Position); Vector(p.Normal); break;
                case SnapLine l:
                    writer.Write((byte)9); Vector(l.Start); Vector(l.End); Vector(l.Normal); break;
                case SnapArc a:
                    writer.Write((byte)10); Vector(a.Center); Vector(a.Normal); writer.Write(a.Radius);
                    Vector(a.Start); Vector(a.End); break;
                default: throw new InvalidDataException("Unexpected snap object");
            }
        }
        var snaps = Digest();
        void Color(ColorRgba v) { writer.Write(v.R); writer.Write(v.G); writer.Write(v.B); }
        void Point(Vector3D v) { writer.Write((float)v.X); writer.Write((float)v.Y); writer.Write((float)v.Z); }
        foreach (var color in mesh.Colors) Color(color);
        foreach (var pair in mesh.GroupedIndicesByColor) Color(pair.Item1);
        var colors = Digest();
        foreach (var line in mesh.Lines) {
            writer.Write((byte)line.Type);
            writer.Write(line.Vertices.Count);
            writer.Write(line.Normals.Count);
            foreach (var v in line.Vertices) Point(v);
            foreach (var n in line.Normals) Point(n);
            foreach (var c in line.Colors) Color(c);
        }
        return new string[] {vertices, normals, indices, matrix, snaps, colors, Digest()};
    }
}
'@
}
$i = 0
foreach ($file in Get-ChildItem -LiteralPath $Library -Recurse -File -Filter '*.osd' | Sort-Object FullName) {
    if ($Limit -gt 0 -and $i++ -ge $Limit) { break }
    $data = [IO.File]::ReadAllBytes($file.FullName)
    $mesh = [Assets.Scripts.Model.OSD.OSDReader]::Read($data,[Threading.CancellationToken]::None).GetAwaiter().GetResult()
    $values = [MM19VertexHash]::Values($mesh)
    [pscustomobject]@{
        File = [IO.Path]::GetRelativePath($Library,$file.FullName)
        Version = $mesh.OGLVersion
        Vertices = $mesh.Vertices.Count
        Normals = $mesh.Normals.Count
        Groups = $mesh.GroupedIndicesByColor.Count
        Lines = $mesh.Lines.Count
        Snaps = $mesh.SnapObjects.Count
        VertexHash = $values[0]
        NormalHash = $values[1]
        IndexHash = $values[2]
        MatrixHash = $values[3]
        SnapHash = $values[4]
        ColorHash = $values[5]
        LineHash = $values[6]
    }
}
