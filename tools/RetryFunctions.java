// Revisit only the failed entries in a previously analyzed Ghidra project.
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileOptions;
import ghidra.app.script.GhidraScript;
import java.nio.file.*;

public class RetryFunctions extends GhidraScript {
    public void run() throws Exception {
        Path module = Path.of(getScriptArgs()[0]);
        Path repair = Files.createDirectories(module.resolve("repair"));
        for (String line : Files.readAllLines(module.resolve("functions.tsv"))) {
            String[] fields = line.split("\t", -1);
            if (!fields[2].equals("failed")) continue;
            String address = fields[0];
            var function = getFunctionAt(toAddr(address));
            if (function == null) throw new IllegalStateException("No function at " + address);
            try (var asm = Files.newBufferedWriter(repair.resolve(address + ".asm"))) {
                for (var ins : currentProgram.getListing().getInstructions(function.getBody(), true)) {
                    asm.write(ins.getAddress() + "\t" + ins + "\n");
                }
            }
            for (String style : new String[] {"conservative", "normalize"}) {
                var dec = new DecompInterface();
                try {
                    var opts = new DecompileOptions();
                    opts.setMaxInstructions(500000);
                    opts.setMaxPayloadMBytes(128);
                    opts.setSplitArrays(false);
                    opts.setSplitStructures(false);
                    opts.setSplitPointers(false);
                    opts.setPredicate(false);
                    opts.setInferConstantPointers(false);
                    opts.setSimplifyDoublePrecision(false);
                    opts.setRespectReadOnly(false);
                    dec.setOptions(opts);
                    dec.toggleSyntaxTree(true);
                    dec.setSimplificationStyle(style.equals("conservative") ? "decompile" : style);
                    if (!dec.openProgram(currentProgram)) throw new IllegalStateException(dec.getLastMessage());
                    var result = dec.decompileFunction(function, 55, monitor);
                    Files.writeString(repair.resolve(address + "." + style + ".log"),
                        String.valueOf(result.getErrorMessage()));
                    if (result.getHighFunction() != null) {
                        try (var ir = Files.newBufferedWriter(repair.resolve(address + "." + style + ".pcode"))) {
                            var iter = result.getHighFunction().getPcodeOps();
                            while (iter.hasNext()) ir.write(iter.next() + "\n");
                        }
                    }
                    if (result.decompileCompleted() && result.getDecompiledFunction() != null) {
                        String code = result.getDecompiledFunction().getC();
                        if (code != null && !code.isBlank()) {
                            Files.writeString(repair.resolve(address + "." + style + ".c"), code);
                            break;
                        }
                    }
                } finally { dec.dispose(); }
            }
        }
    }
}
