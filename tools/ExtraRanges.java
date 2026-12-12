// Classify additional PE runtime ranges against a read-only Ghidra project.
import ghidra.app.cmd.disassemble.DisassembleCommand;
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.AddressSet;
import ghidra.program.model.listing.Function;
import java.nio.file.*;

public class ExtraRanges extends GhidraScript {
    public void run() throws Exception {
        var folder = Path.of(getScriptArgs()[0]);
        var dec = new DecompInterface();
        dec.toggleSyntaxTree(false);
        if (!dec.openProgram(currentProgram)) throw new IllegalStateException(dec.getLastMessage());
        try (var index = Files.newBufferedWriter(folder.resolve("extra.tsv"));
             var code = Files.newBufferedWriter(folder.resolve("extra.c"))) {
            index.write("address\tend\tparent\tstatus\tdiagnostic\n");
            int done = 0;
            for (var line : Files.readAllLines(folder.resolve("missing.tsv"))) {
                monitor.checkCancelled();
                var fields = line.split("\t");
                var address = toAddr(fields[0]);
                var limit = toAddr(fields[1]);
                Function found = getFunctionContaining(address);
                if (found != null) {
                    index.write(line + "\t" + found.getEntryPoint() + "\tcontained\t\n");
                    continue;
                }
                var span = new AddressSet(address, limit.subtract(1));
                if (getInstructionAt(address) == null) {
                    var command = new DisassembleCommand(address, span, true);
                    command.enableCodeAnalysis(false);
                    command.applyTo(currentProgram, monitor);
                }
                if (getInstructionAt(address) == null) {
                    index.write(line + "\t\tundecoded\t" + getDataContaining(address) + "\n");
                    continue;
                }
                found = createFunction(address, null);
                if (found == null) {
                    index.write(line + "\t\tundecoded\tNo function boundary\n");
                    continue;
                }
                var result = dec.decompileFunction(found, 15, monitor);
                String body = result.decompileCompleted() && result.getDecompiledFunction() != null
                    ? result.getDecompiledFunction().getC() : null;
                boolean valid = body != null && !body.isBlank();
                if (valid) code.write("\n/* " + address + " */\n" + body);
                index.write(line + "\t" + found.getEntryPoint() + "\t" + (valid ? "ok" : "failed") + "\t" +
                    String.valueOf(result.getErrorMessage()).replaceAll("[\\r\\n\\t]+", " ") + "\n");
                if (++done % 256 == 0) { code.flush(); index.flush(); }
            }
        } finally { dec.dispose(); }
    }
}
