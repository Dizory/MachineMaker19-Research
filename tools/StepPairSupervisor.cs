// Research-only supervisor for the pinned Pair. The caller owns a fresh temporary directory.
using System.Diagnostics;
using System.Security.Cryptography;

internal static class StepPairSupervisor
{
    private static byte[] Source(string path)
    {
        var file = new FileInfo(path);
        if (file.Length != 3757) throw new InvalidDataException("Pair size");
        var data = StepPairProbe.Read(file);
        if (Convert.ToHexStringLower(SHA256.HashData(data)) != StepPairProbe.PairDigest)
            throw new InvalidDataException("Pair digest");
        return data;
    }

    private static async Task Execute(string job, string scratch, string version, string mode, CancellationToken token)
    {
        var host = Environment.ProcessPath!;
        if (!Path.GetFileName(host).Equals("dotnet.exe", StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("Run with dotnet");
        var start = new ProcessStartInfo(host)
        {
            WorkingDirectory = job, UseShellExecute = false, CreateNoWindow = true,
            WindowStyle = ProcessWindowStyle.Hidden, RedirectStandardInput = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
            ArgumentList = { typeof(StepPairSupervisor).Assembly.Location, "--child", version, mode }
        };
        foreach (var key in new[] { "TEMP", "TMP", "TMPDIR" }) start.Environment[key] = scratch;
        token.ThrowIfCancellationRequested();
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(token);
        limit.CancelAfter(TimeSpan.FromSeconds(60));
        using var child = Process.Start(start) ?? throw new IOException("Start");
        try
        {
            child.StandardInput.Close();
#if PAIR_SUPERVISOR_TEST
            if (mode == "stall")
            {
                var line = await child.StandardOutput.ReadLineAsync(limit.Token).AsTask()
                    .WaitAsync(TimeSpan.FromSeconds(10), token);
                if (line != "Locked") throw new InvalidDataException("Missing lock signal");
                limit.CancelAfter(TimeSpan.FromSeconds(2));
            }
#endif
            var output = child.StandardOutput.BaseStream.CopyToAsync(Stream.Null, limit.Token);
            var errors = child.StandardError.BaseStream.CopyToAsync(Stream.Null, limit.Token);
            await child.WaitForExitAsync(limit.Token);
            await Task.WhenAll(output, errors);
            if (child.ExitCode != 0) throw new IOException("Child exit " + child.ExitCode);
        }
        catch (OperationCanceledException) when (limit.IsCancellationRequested && !token.IsCancellationRequested)
        {
            throw new TimeoutException("Child timeout");
        }
        finally
        {
            if (!child.HasExited)
            {
                try { child.Kill(); }
                catch (InvalidOperationException) when (child.HasExited) { }
                await child.WaitForExitAsync(CancellationToken.None);
            }
        }
    }

    private static async Task Cleanup(DirectoryInfo directory)
    {
        // Windows can briefly retain the killed writer's exclusive handle after exit.
        for (int attempt = 0; ; attempt++)
        {
            try { directory.Delete(recursive: true); return; }
            catch (DirectoryNotFoundException) { return; }
            catch (IOException) when (attempt < 8) { await Task.Delay(100); }
        }
    }

    private static async Task Run(string root, string version, byte[] input, string mode, string destination,
                                  CancellationToken token)
    {
        var stage = Directory.CreateTempSubdirectory("PairStage-");
        bool published = false;
        DirectoryInfo? temporary = null;
        try
        {
            string job = stage.FullName;
            temporary = Directory.CreateTempSubdirectory("PairScratch-");
            string scratch = temporary.FullName;
            string cad = Path.Combine(job, "pair.step");
            string output = Path.Combine(job, "export");
            File.WriteAllBytes(cad, input);
#if PAIR_SUPERVISOR_TEST
            // Seed only the mock worker with a complete result from our first successful run.
            if (mode != "native")
            {
                Directory.CreateDirectory(output);
                foreach (var path in Directory.GetFiles(Path.Combine(root, "first", "export")))
                {
                    var bytes = File.ReadAllBytes(path);
                    if (Path.GetFileName(path) == "pair.mm.json")
                    {
                        if (mode == "missing") continue;
                        if (mode is "partial" or "stall") bytes = "{"u8.ToArray();
                        if (mode == "empty") bytes = "{}"u8.ToArray();
                    }
                    if (mode == "image" && path.EndsWith(".OSD", StringComparison.Ordinal)) bytes[^1] ^= 1;
                    File.WriteAllBytes(Path.Combine(output, Path.GetFileName(path)), bytes);
                }
            }
#endif
            await Execute(job, scratch, version, mode, token);
            foreach (string dir in new[] { job, output, scratch })
                if (File.GetAttributes(dir).HasFlag(FileAttributes.ReparsePoint)) throw new IOException("Link");
            Source(cad);
            string manifest = Path.Combine(output, "pair.mm.json");
            string held = Path.Combine(scratch, "candidate");
            File.Move(manifest, held);
            byte[] candidate = StepPairProbe.Read(new FileInfo(held));
            byte[] rebuilt = StepPairProbe.BuildManifest(job, output, 2, version == "19" ? 4 : 6);
            if (!candidate.AsSpan().SequenceEqual(rebuilt)) throw new InvalidDataException("Manifest mismatch");
            File.Move(held, manifest);
            await Cleanup(temporary);
            temporary = null;
            token.ThrowIfCancellationRequested();
            Directory.Move(job, Path.Combine(root, destination));
            published = true;
        }
        finally
        {
            try { if (temporary != null) await Cleanup(temporary); }
            finally { if (!published) await Cleanup(stage); }
        }
    }

#if PAIR_SUPERVISOR_TEST
    private static int Simulate(string mode)
    {
        string manifest = Path.Combine("export", "pair.mm.json");
        switch (mode)
        {
            case "exit": return 37; // Even a complete result cannot override failure.
            case "stall":
                using (File.Open(manifest, FileMode.Open, FileAccess.Read, FileShare.None))
                {
                    Console.WriteLine("Locked");
                    Console.Out.Flush();
                    Thread.Sleep(TimeSpan.FromMinutes(2));
                }
                return 38;
            case "missing" or "partial" or "empty" or "image": break;
            default: return 2;
        }
        return 0;
    }

    private static async Task Controls(string root, string version, byte[] input, CancellationToken token)
    {
        await Run(root, version, input, "native", "first", token);
        foreach (string mode in new[] { "exit", "stall", "missing", "partial", "empty", "image" })
        {
            try
            {
                await Run(root, version, input, mode, "rejected", token);
                throw new InvalidOperationException("Published " + mode);
            }
            catch (Exception ex) when (mode switch
            {
                "exit" => ex is IOException { Message: "Child exit 37" },
                "stall" => ex is TimeoutException { Message: "Child timeout" },
                "missing" => ex is FileNotFoundException,
                _ => ex is InvalidDataException { Message: "Manifest mismatch" }
            })
            {
                if (Directory.Exists(Path.Combine(root, "rejected"))) throw;
                Console.WriteLine("Rejected " + mode);
            }
        }
    }
#endif

    internal static async Task<int> Main(string[] args)
    {
        try { return await Dispatch(args); }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.GetType().Name + ": " + ex.Message);
            return 1;
        }
    }

    private static async Task<int> Dispatch(string[] args)
    {
        if (!OperatingSystem.IsWindows()) return 2;
        if (args is ["--child", "19" or "20", "native"]) return StepPairProbe.Main([args[1]]);
#if PAIR_SUPERVISOR_TEST
        if (args is ["--child", "19" or "20", _]) return Simulate(args[2]);
#endif
        if (args is not ["19" or "20"]) return 2;
        string root = Environment.CurrentDirectory;
        string source = Path.Combine(root, "pair.step");
        if (Directory.EnumerateFileSystemEntries(root).Count() != 1) return 2;
        byte[] input = Source(source);
        using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(150));
#if PAIR_SUPERVISOR_TEST
        await Controls(root, args[0], input, deadline.Token);
#endif
        await Run(root, args[0], input, "native", "ready", deadline.Token);
        Console.WriteLine("Ready");
        return 0;
    }
}
