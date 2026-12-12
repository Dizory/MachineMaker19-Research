// This optional table scan exceeded the available heap in four large PE images.
import ghidra.app.script.GhidraScript;

public class LargeImage extends GhidraScript {
    public void run() throws Exception {
        setAnalysisOption(currentProgram, "Create Address Tables", "false");
        println("Create Address Tables: " + getCurrentAnalysisOptionsAndValues(currentProgram).get("Create Address Tables"));
    }
}
