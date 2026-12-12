#requires -Version 7.0
param(
    [string] $MachineMaker = "$env:ProgramData\Sprut Technology\SprutCAM\Version 19\MachineMaker",
    [string] $CamExe = "$env:ProgramFiles\Sprut Technology\SprutCAM 19\Bin64\sc.exe"
)
$ErrorActionPreference = 'Stop'
$CamExe = (Get-Item -LiteralPath $CamExe).FullName
foreach ($name in 'MachineCore.Math','MachineCore','Newtonsoft.Json') {
    [void][Reflection.Assembly]::LoadFrom((Join-Path $MachineMaker "MachineMaker_Data/Managed/$name.dll"))
}
# The template loader asks its host for the CAM executable path and emits log messages.
if (!('MM19TemplateHost' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Reflection;
public class MM19TemplateHost : DispatchProxy {
    public static string CamPath;
    protected override object Invoke(MethodInfo method, object[] args) {
        switch (method.Name) {
            case "GetCAMExeFilePath": return CamPath;
            case "Message": return null;
            case "Warning":
            case "Error": Console.Error.WriteLine(args[0]); return null;
            default: throw new NotSupportedException(method.Name);
        }
    }
}
'@
}
[MM19TemplateHost]::CamPath = $CamExe
[ILogger]::SetInstance([Reflection.DispatchProxy]::Create([ILogger],[MM19TemplateHost]))
[ICAMUtilsProvider]::SetInstance([Reflection.DispatchProxy]::Create([ICAMUtilsProvider],[MM19TemplateHost]))
$loader = [Assets.Scripts.Serialization.MachineScheme.MachineSchemeDeserializer]
$machine = $loader::LoadInheritedFromAbstractMachine('MCPProbe')
$schema = @($machine.Childs | Where-Object { $_.Id -eq 'Schema' -or $_.Type -eq 'Schema' })
if (!$machine -or $machine.Id -ne 'MCPProbe' -or !$schema.Count) { throw 'Schema inheritance failed' }
[pscustomobject]@{ Id=$machine.Id; Base=$machine.Type; InheritedChildren=$machine.Childs.Count; SchemaNodes=$schema.Count }
