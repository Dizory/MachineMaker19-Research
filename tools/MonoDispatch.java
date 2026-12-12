// Read-only Ghidra pass for the oversized Mono routine in this specific installation.
// Present cross-region jumps as tail calls while retaining their actual destinations.
import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.cmd.disassemble.DisassembleCommand;
import ghidra.program.model.address.*;
import ghidra.program.model.listing.*;
import ghidra.program.model.symbol.SourceType;
import java.nio.file.*;
import java.util.*;

public class MonoDispatch extends GhidraScript {
    public void run() throws Exception {
        if (!"ea0fb1fd0aa074bb46c71e52831a843bfc2b73ea3cf7ee9f205c57ce6d262fb5"
                .equalsIgnoreCase(currentProgram.getExecutableSHA256())) {
            throw new IllegalStateException("Expected the inventoried Mono runtime");
        }
        Path out = Files.createDirectories(Path.of(getScriptArgs()[0], "dispatch"));
        long start = 0x1802b5740L, table = 0x180312694L, stop = 0x180312692L;
        var cuts = new TreeSet<Long>();
        cuts.add(start);
        cuts.add(0x180311390L);
        cuts.add(stop);
        try (var index = Files.newBufferedWriter(out.resolve("switch.tsv"))) {
            index.write("selector\ttarget\n");
            for (int i = 0; i < 328; i++) {
                long target = 0x180000000L + Integer.toUnsignedLong(getInt(toAddr(table + 4*i)));
                if (target < start || target >= stop) throw new IllegalStateException("Unexpected switch");
                cuts.add(target);
                index.write(i + "\t" + toAddr(target) + "\n");
            }
        }
        var manager = currentProgram.getFunctionManager();
        manager.removeFunction(toAddr(start));
        var entries = new ArrayList<Function>();
        var listing = currentProgram.getListing();
        try (var edges = Files.newBufferedWriter(out.resolve("boundaries.tsv"))) {
            edges.write("source\tdestination\n");
            for (long begin : cuts.headSet(stop)) {
                long end = cuts.higher(begin);
                var span = new AddressSet(toAddr(begin), toAddr(end - 1));
                var cmd = new DisassembleCommand(toAddr(begin), span, true);
                cmd.enableCodeAnalysis(false);
                cmd.applyTo(currentProgram, monitor);
                for (var ins : listing.getInstructions(span, true)) {
                    if (!ins.getFlowType().isJump() || ins.getFlowType().isConditional()) continue;
                    var targets = ins.getFlows();
                    if (ins.getAddress().getOffset() == 0x1802bc991L ||
                            (targets.length == 1 && !span.contains(targets[0]))) {
                        edges.write(ins.getAddress() + "\t" + Arrays.toString(targets) + "\n");
                        ins.setFlowOverride(FlowOverride.CALL_RETURN);
                    }
                }
                Function f = manager.createFunction("region_" + Long.toHexString(begin), toAddr(begin),
                    span, SourceType.USER_DEFINED);
                entries.add(f);
            }
        }
        var dec = new DecompInterface();
        dec.toggleSyntaxTree(false);
        if (!dec.openProgram(currentProgram)) throw new IllegalStateException(dec.getLastMessage());
        try (var index = Files.newBufferedWriter(out.resolve("regions.tsv"))) {
            index.write("region\tstatus\tdiagnostic\n");
            for (var fn : entries) {
                var addr = fn.getEntryPoint().toString();
                var result = dec.decompileFunction(fn, 12, monitor);
                boolean valid = result.decompileCompleted() && result.getDecompiledFunction() != null;
                if (valid) Files.writeString(out.resolve(addr + ".c"), result.getDecompiledFunction().getC());
                index.write(addr + "\t" + (valid ? "ok" : "failed") + "\t" +
                    String.valueOf(result.getErrorMessage()).replaceAll("[\\r\\n\\t]+", " ") + "\n");
                index.flush();
            }
        } finally { dec.dispose(); }
    }
}
