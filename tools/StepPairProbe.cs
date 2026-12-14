// Research-only x64 worker. Only the exact generated pair.step is accepted.
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

internal static class StepPairProbe
{
    private const string PairDigest = "ba441a7c8096fdaf5e0a82a1860688ba11be547af091eb50131e10b2ef5db2e0";
    private static string Digest(byte[] bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate void Start(int tolerance);
    [UnmanagedFunctionPointer(CallingConvention.StdCall, CharSet = CharSet.Unicode)]
    private delegate int Load([MarshalAs(UnmanagedType.LPWStr)] string path);
    [UnmanagedFunctionPointer(CallingConvention.StdCall, CharSet = CharSet.Unicode)]
    private delegate int Export([MarshalAs(UnmanagedType.LPWStr)] string directory,
        [MarshalAs(UnmanagedType.LPWStr)] string id, byte simplified);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate void Stop();

    private static void ConvertPair(string version, string input, string output)
    {
        string pin = version switch
        {
            "19" => "e08f4e42c557abc2c617a7528f4bf90f1253f0b0491643ff55a94725a7750464",
            "20" => "6900fe005708f90c386913ada85b12996ca0535198179a02aa8deb219fe21a00",
            _ => throw new InvalidDataException("Unknown build")
        };
        string root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
            "Sprut Technology", "SprutCAM", "Version " + version, "MachineMaker");
        string bin = Path.Combine(root, "OSDMaker", "bin");
        string dll = Path.Combine(bin, "OSDMaker.dll");
        using var locked = File.OpenRead(dll);
        if (Convert.ToHexStringLower(SHA256.HashData(locked)) != pin)
            throw new InvalidDataException("Unreviewed converter");
        Environment.SetEnvironmentVariable("PATH", bin + Path.PathSeparator + Environment.SystemDirectory);
        nint module = NativeLibrary.Load(dll, typeof(StepPairProbe).Assembly,
            DllImportSearchPath.UseDllDirectoryForDependencies | DllImportSearchPath.System32);
        T Bind<T>(string name) where T : Delegate =>
            Marshal.GetDelegateForFunctionPointer<T>(NativeLibrary.GetExport(module, name));
        try
        {
            var start = Bind<Start>("Initialize");
            var load = Bind<Load>("Load");
            var export = Bind<Export>("ConvertToExplorer");
            var stop = Bind<Stop>("Finalize");
            start(0);
            try
            {
                if (load(input) == 0) throw new InvalidDataException("Load failed");
                if (export(output, "", 0) == 0) throw new InvalidDataException("Export failed");
            }
            finally { stop(); }
        }
        finally { NativeLibrary.Free(module); }
    }

    private static byte[] Read(FileInfo file)
    {
        if (file.Attributes.HasFlag(FileAttributes.ReparsePoint) || file.Length is < 0 or > 4194304)
            throw new InvalidDataException("Unexpected file");
        using var stream = file.OpenRead();
        byte[] bytes = new byte[checked((int)file.Length)];
        stream.ReadExactly(bytes);
        if (stream.ReadByte() != -1) throw new InvalidDataException("Changed file");
        return bytes;
    }

    private static void Manifest(string folder, string output)
    {
        var models = new Dictionary<string, string>(StringComparer.Ordinal);
        var diagnostics = new List<object>();
        var logs = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "(LogSTEP).txt", "LogSTEP.txt", "pair.step(LogSTEP).txt", "pair(LogSTEP).txt",
            "pair.step (LogSTEP).txt", "pair (LogSTEP).txt"
        };
        FileInfo? tree = null;
        foreach (var dir in new[] { folder, output })
        {
            foreach (var item in new DirectoryInfo(dir).EnumerateFileSystemInfos().OrderBy(i => i.Name, StringComparer.Ordinal))
            {
                if (item.Attributes.HasFlag(FileAttributes.ReparsePoint)) throw new InvalidDataException("Link");
                if (dir == folder && item is DirectoryInfo && item.FullName == output) continue;
                if (item is not FileInfo f) throw new InvalidDataException("Unexpected directory");
                if (dir == folder && f.Name == "pair.step") continue;
                if (logs.Contains(f.Name))
                {
                    using var lines = new StringReader(Encoding.UTF8.GetString(Read(f)).TrimStart('\uFEFF'));
                    for (int line = 1; lines.ReadLine() is string text; line++)
                        if (text.StartsWith("ERR:", StringComparison.Ordinal))
                            diagnostics.Add(new { code = "converter_error", line });
                }
                else if (dir == output && f.Name == "pair.step.JSON") tree = f;
                else if (dir == output && models.Count < 2 && Regex.IsMatch(f.Name, @"\A[0-9a-f]{32}\.OSD\z"))
                    models.Add(f.Name, Digest(Read(f)));
                else throw new InvalidDataException("Unexpected converter output");
            }
        }
        if (tree is null || models.Count != 2) throw new InvalidDataException("Incomplete pair");
        using var json = JsonDocument.Parse(Encoding.UTF8.GetString(Read(tree)).TrimStart('\uFEFF'),
            new JsonDocumentOptions { MaxDepth = 16, AllowDuplicateProperties = false });
        var nodes = new List<object>();
        var assets = new List<object>();
        void Visit(JsonElement entry, string id, string? parent)
        {
            if (nodes.Count >= 6 || entry.ValueKind != JsonValueKind.Object ||
                entry.EnumerateObject().Any(p => p.Name is not ("Name" or "Model" or "Items")))
                throw new InvalidDataException("Unexpected tree");
            string? name = entry.GetProperty("Name").GetString();
            string? model = entry.GetProperty("Model").GetString();
            if (string.IsNullOrEmpty(model)) model = null;
            else
            {
                // Use the enumerated files only. A raw Model value is never a path to open.
                if (!models.Remove(model, out var sha256)) throw new InvalidDataException("Unmatched OSD");
                assets.Add(new { path = model, sha256, ch = "not_requested" });
            }
            nodes.Add(new { id, parent, name, model });
            var children = entry.GetProperty("Items");
            if (children.ValueKind == JsonValueKind.String && children.GetString() == "") return;
            int index = 0;
            foreach (var child in children.EnumerateArray()) Visit(child, $"{id}/Items/{index++}", id);
        }
        Visit(json.RootElement, "", null);
        if (models.Count != 0 || nodes.Count is not (4 or 6)) throw new InvalidDataException("Unexpected pair shape");
        using var file = new FileStream(Path.Combine(output, "pair.mm.json"), FileMode.CreateNew, FileAccess.Write);
        JsonSerializer.Serialize(file, new { schema = "mm.assembly/1", units = "unknown", nodes, models = assets, diagnostics });
    }

    private static int Main(string[] args)
    {
        if (!OperatingSystem.IsWindows() || RuntimeInformation.ProcessArchitecture != Architecture.X64 ||
            args.Length != 1) return 2;
        try
        {
            string folder = Environment.CurrentDirectory;
            string input = Path.Combine(folder, "pair.step");
            if (Directory.EnumerateFileSystemEntries(folder).Count() != 1 ||
                new FileInfo(input).Length != 3757 || Digest(Read(new FileInfo(input))) != PairDigest)
                throw new InvalidDataException("Expected private pair fixture");
            string output = Directory.CreateDirectory(Path.Combine(folder, "export")).FullName;
            ConvertPair(args[0], input, output);
            Manifest(folder, output);
            return 0;
        }
        catch (Exception e)
        {
            Console.Error.WriteLine($"{e.GetType().Name}: {e.Message}");
            return 1;
        }
    }
}
