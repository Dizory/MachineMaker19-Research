// Export every internal function identified by Ghidra. Run as a headless post-script.
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.Function;
import java.io.BufferedWriter;
import java.nio.file.*;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.concurrent.*;

public class ExportFunctions extends GhidraScript {
    private record Entry(String address, String name, String diagnostic, String body) {}

    private Entry export(DecompInterface dec, Function f) {
        String address = f.getEntryPoint().toString();
        String name = f.getName(true).replace('\t', ' ');
        var result = dec.decompileFunction(f, 90, monitor);
        String body = result.decompileCompleted() && result.getDecompiledFunction() != null
            ? result.getDecompiledFunction().getC() : null;
        String diagnostic = String.valueOf(result.getErrorMessage()).replaceAll("[\\r\\n\\t]+", " ");
        return new Entry(address, name, diagnostic, body);
    }

    public void run() throws Exception {
        Path folder = Path.of(getScriptArgs()[0]);
        Files.createDirectories(folder);
        var decoders = new ConcurrentLinkedQueue<DecompInterface>();
        var local = ThreadLocal.withInitial(() -> {
            var dec = new DecompInterface();
            decoders.add(dec);
            dec.toggleSyntaxTree(false);
            if (!dec.openProgram(currentProgram)) throw new IllegalStateException(dec.getLastMessage());
            return dec;
        });
        var pool = Executors.newFixedThreadPool(3);
        var pending = new ArrayDeque<Future<Entry>>();
        var functions = currentProgram.getFunctionManager().getFunctions(true);
        println("Functions before export: " + currentProgram.getFunctionManager().getFunctionCount());
        int ok = 0, failed = 0;
        try (BufferedWriter code = Files.newBufferedWriter(folder.resolve("listing.c"));
             BufferedWriter index = Files.newBufferedWriter(folder.resolve("functions.tsv"))) {
            index.write("address\tname\tstatus\tdiagnostic\n");
            while (functions.hasNext() || !pending.isEmpty()) {
                monitor.checkCancelled();
                while (functions.hasNext() && pending.size() < 64) {
                    Function f = functions.next();
                    if (!f.isExternal()) pending.add(pool.submit(() -> export(local.get(), f)));
                }
                if (pending.isEmpty()) break;
                var entry = pending.remove().get();
                boolean done = entry.body() != null && !entry.body().isBlank();
                index.write(entry.address() + "\t" + entry.name() + "\t" +
                    (done ? "ok" : "failed") + "\t" + entry.diagnostic() + "\n");
                if (done) {
                    code.write("\n/* " + entry.address() + " */\n");
                    code.write(entry.body());
                    ok++;
                } else failed++;
                if ((ok + failed) % 512 == 0) { code.flush(); index.flush(); }
            }
        } finally {
            pool.shutdownNow();
            pool.awaitTermination(95, TimeUnit.SECONDS);
            decoders.forEach(DecompInterface::dispose);
        }
        Files.writeString(folder.resolve("counts.txt"), ok + "\t" + failed + "\n", StandardCharsets.UTF_8);
    }
}
