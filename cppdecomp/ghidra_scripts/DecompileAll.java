// DecompileAll - batch decompilation of every function in the current program to JSON.
// Used by cppdecomp (https://github.com/) via Ghidra's analyzeHeadless.
//
// Script arguments:
//   1) output directory (required)
//   2) per-function decompile timeout, seconds (default 90)
//   3) max functions, 0 = all (default 0)
//
// Output: <outDir>/<programName>__<hash>.json
// @category cppdecomp
// @runtime Java

import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.decompiler.DecompiledFunction;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.FunctionManager;
import ghidra.program.model.listing.Instruction;
import ghidra.program.model.listing.InstructionIterator;
import ghidra.program.model.listing.Parameter;
import ghidra.program.model.listing.Program;
import ghidra.program.model.symbol.FlowType;

import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStreamWriter;
import java.io.Writer;

public class DecompileAll extends GhidraScript {

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        if (args.length < 1) {
            println("DecompileAll: output directory argument is required");
            return;
        }
        File outDir = new File(args[0]);
        if (!outDir.isDirectory() && !outDir.mkdirs()) {
            println("DecompileAll: cannot create " + outDir.getAbsolutePath());
            return;
        }
        int timeoutSec = args.length > 1 ? parseIntSafe(args[1], 90) : 90;
        int maxFuncs = args.length > 2 ? parseIntSafe(args[2], 0) : 0;

        Program program = currentProgram;
        if (program == null) {
            println("DecompileAll: no current program");
            return;
        }

        String execPath = "";
        try {
            String p = program.getExecutablePath();
            if (p != null) {
                execPath = p;
            }
        }
        catch (Exception e) {
            execPath = "";
        }

        DecompInterface ifc = new DecompInterface();
        ifc.setSimplificationStyle("decompile");
        if (!ifc.openProgram(program)) {
            println("DecompileAll: cannot open program in decompiler");
            return;
        }

        FunctionManager fm = program.getFunctionManager();
        StringBuilder sb = new StringBuilder(1 << 20);
        sb.append("{\"program\":").append(q(program.getName()));
        sb.append(",\"executablePath\":").append(q(execPath));
        sb.append(",\"language\":").append(q(program.getLanguageID().toString()));
        sb.append(",\"imageBase\":").append(q(program.getImageBase().toString()));
        sb.append(",\"functions\":[");

        int total = 0;
        int okCount = 0;
        int failCount = 0;

        for (Function f : fm.getFunctions(true)) {
            if (monitor.isCancelled()) {
                break;
            }
            if (maxFuncs > 0 && total >= maxFuncs) {
                break;
            }
            if (f.isExternal()) {
                continue;
            }

            String body;
            String errorText = null;
            try {
                DecompileResults res = ifc.decompileFunction(f, timeoutSec, monitor);
                if (res != null && res.decompileCompleted()) {
                    DecompiledFunction df = res.getDecompiledFunction();
                    body = df == null ? null : df.getC();
                    if (body == null) {
                        errorText = "empty decompilation";
                    }
                }
                else {
                    body = null;
                    errorText = (res == null) ? "no result" : res.getErrorMessage();
                }
            }
            catch (Exception e) {
                body = null;
                errorText = String.valueOf(e.getMessage());
            }

            if (total > 0) {
                sb.append(",");
            }
            sb.append("{\"name\":").append(q(f.getName()));
            sb.append(",\"entry\":").append(q(f.getEntryPoint().toString()));
            sb.append(",\"signature\":").append(q(buildSignature(f)));
            sb.append(",\"callingConvention\":").append(q(safeCallingConvention(f)));
            sb.append(",\"isThunk\":").append(f.isThunk());
            sb.append(",\"bodySize\":").append(f.getBody().getNumAddresses());
            sb.append(",\"calls\":").append(callsJson(program, f));
            if (body != null) {
                sb.append(",\"decompiled\":").append(q(body));
                okCount++;
            }
            else {
                sb.append(",\"decompiled\":null");
                sb.append(",\"error\":").append(q(errorText == null ? "unknown" : errorText));
                failCount++;
            }
            sb.append("}");

            total++;
            if (total % 100 == 0) {
                println("DecompileAll: " + total + " functions processed");
            }
        }

        sb.append("],\"stats\":{\"functions\":").append(total);
        sb.append(",\"ok\":").append(okCount);
        sb.append(",\"failed\":").append(failCount);
        sb.append("}}\n");

        String base = program.getName().replaceAll("[^A-Za-z0-9._-]", "_");
        if (base.length() == 0) {
            base = "program";
        }
        String hash = Integer.toHexString(execPath.hashCode());
        File outFile = new File(outDir, base + "__" + hash + ".json");
        Writer writer = new OutputStreamWriter(new FileOutputStream(outFile), "UTF-8");
        try {
            writer.write(sb.toString());
        }
        finally {
            writer.close();
        }
        ifc.dispose();
        println("DecompileAll: " + okCount + "/" + total + " functions -> " + outFile.getAbsolutePath());
    }

    private static int parseIntSafe(String s, int fallback) {
        try {
            return Integer.parseInt(s.trim());
        }
        catch (Exception e) {
            return fallback;
        }
    }

    private static String safeCallingConvention(Function f) {
        try {
            String cc = f.getCallingConventionName();
            return cc == null ? "" : cc;
        }
        catch (Exception e) {
            return "";
        }
    }

    private static String buildSignature(Function f) {
        StringBuilder sig = new StringBuilder();
        try {
            sig.append(f.getReturnType() == null ? "void" : f.getReturnType().getDisplayName());
        }
        catch (Exception e) {
            sig.append("void");
        }
        sig.append(" ").append(f.getName()).append("(");
        try {
            Parameter[] params = f.getParameters();
            for (int i = 0; i < params.length; i++) {
                if (i > 0) {
                    sig.append(", ");
                }
                sig.append(params[i].getDataType().getDisplayName());
                if (i == 0) {
                    sig.append(" ").append(params[i].getName());
                }
            }
        }
        catch (Exception e) {
            sig.append("...");
        }
        sig.append(")");
        return sig.toString();
    }

    // Direct call targets of the function, as address strings.
    private static String callsJson(Program program, Function f) {
        StringBuilder sb = new StringBuilder("[");
        int count = 0;
        try {
            InstructionIterator it = program.getListing().getInstructions(f.getBody(), true);
            while (it.hasNext() && count < 64) {
                Instruction ins = it.next();
                FlowType flow = ins.getFlowType();
                if (flow == null || !flow.isCall()) {
                    continue;
                }
                Address[] targets = ins.getFlows();
                if (targets == null) {
                    continue;
                }
                for (Address a : targets) {
                    if (a == null) {
                        continue;
                    }
                    Function callee = program.getFunctionManager().getFunctionAt(a);
                    String label = (callee == null) ? a.toString() : callee.getName();
                    if (count > 0) {
                        sb.append(",");
                    }
                    sb.append(q(label));
                    count++;
                }
            }
        }
        catch (Exception e) {
            // ignore, calls are best-effort context
        }
        sb.append("]");
        return sb.toString();
    }

    private static String q(String s) {
        if (s == null) {
            return "null";
        }
        StringBuilder b = new StringBuilder(s.length() + 16);
        b.append('"');
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"':
                    b.append("\\\"");
                    break;
                case '\\':
                    b.append("\\\\");
                    break;
                case '\n':
                    b.append("\\n");
                    break;
                case '\r':
                    b.append("\\r");
                    break;
                case '\t':
                    b.append("\\t");
                    break;
                default:
                    if (c < 0x20) {
                        b.append(String.format("\\u%04x", Integer.valueOf(c)));
                    }
                    else {
                        b.append(c);
                    }
            }
        }
        b.append('"');
        return b.toString();
    }
}
