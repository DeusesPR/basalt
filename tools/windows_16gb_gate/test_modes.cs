// Compile together with qwen-gate.cs and desktop.cs using /main:TestModes. Pass the example config.
using System;

class TestModes
{
    static void Check(QwenGateConfig c, int ram, int vram, string expected,
                      int load = 0, bool force = false, bool ok = true)
    {
        var gpu = new GpuSample { TotalMiB = 16303, UsedMiB = 16303 - vram, Ok = ok, LoadPercent = load };
        string actual;
        try { actual = QwenGate.SelectMode(c, ram, gpu, force); }
        catch (BusyException) { actual = "busy"; }
        if (expected != actual) throw new Exception("Free RAM " + ram + ", VRAM " + vram +
            ", load " + load + ": expected " + expected + ", got " + actual);
    }

    static void Main(string[] args)
    {
        var c = QwenGateConfig.Load(args[0]);
        Check(c, 19456, 14900, "fast");
        Check(c, 19455, 14900, "balanced");
        Check(c, 19456, 14899, "balanced");
        Check(c, 16896, 13800, "balanced");
        Check(c, 16895, 13800, "compact");
        Check(c, 14336, 13800, "compact");
        Check(c, 14335, 13800, "shared");
        Check(c, 19456, 13799, "shared");
        Check(c, 11264, 10240, "shared");
        Check(c, 11263, 10240, "busy", 0, true);
        Check(c, 19456, 10239, "busy", 0, true);
        Check(c, 20000, 15300, "busy", 65);
        Check(c, 20000, 15300, "fast", 65, true);
        Check(c, 20000, 15300, "busy", 0, true, false);
        c.CompactArgs = "";
        Check(c, 15000, 14800, "shared");
        Console.WriteLine("PASS: four profiles, boundaries, GPU load, missing telemetry and config fallback");
    }
}
