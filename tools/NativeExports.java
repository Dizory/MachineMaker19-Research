// Ghidra headless script. Argument: local output file for the decompiler listing.
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import java.io.PrintWriter;
import java.nio.charset.StandardCharsets;
import java.util.Set;

public class NativeExports extends GhidraScript {
    private static final Set<String> TARGETS = Set.of(
        "Initialize", "Load", "ConvertTo", "ConvertToExplorer", "MergeOSDFiles",
        "GetProgress", "Clear", "Finalize", "ConvexDecomposeMeshFromOSDFile",
        "IsDecomposing", "CancelDecompose");

    @Override
    public void run() throws Exception {
        var decompiler = new DecompInterface();
        decompiler.openProgram(currentProgram);
        try (var out = new PrintWriter(getScriptArgs()[0], StandardCharsets.UTF_8)) {
            out.println(currentProgram.getName() + " image base " + currentProgram.getImageBase());
            for (var symbol : currentProgram.getSymbolTable().getAllSymbols(true)) {
                if (!TARGETS.contains(symbol.getName()) || symbol.isExternal()) continue;
                Address entry = symbol.getAddress();
                Function fn = getFunctionAt(entry);
                if (fn == null) {
                    disassemble(entry);
                    fn = createFunction(entry, symbol.getName());
                }
                out.println("\n=== " + symbol.getName() + " RVA " +
                    Long.toHexString(entry.subtract(currentProgram.getImageBase())) + " ===");
                if (fn == null) {
                    out.println("Function unavailable");
                    continue;
                }
                var result = decompiler.decompileFunction(fn, 60, monitor);
                if (result.decompileCompleted()) out.println(result.getDecompiledFunction().getC());
                else out.println(result.getErrorMessage());
            }
        } finally {
            decompiler.dispose();
        }
    }
}
