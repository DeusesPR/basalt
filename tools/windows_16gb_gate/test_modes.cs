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
        Check(c, 17408, 13800, "fast");
        Check(c, 17407, 13800, "balanced");
        Check(c, 17408, 13799, "balanced");
        Check(c, 15360, 12800, "balanced");
        Check(c, 15359, 12800, "compact");
        Check(c, 12288, 12800, "compact");
        Check(c, 12287, 12800, "shared");
        Check(c, 10240, 12800, "shared");
        Check(c, 10239, 12800, "busy", 0, true);
        Check(c, 17408, 12799, "busy", 0, true);
        Check(c, 20000, 14800, "busy", 85);
        Check(c, 20000, 14800, "fast", 85, true);
        Check(c, 20000, 14800, "busy", 0, true, false);
        c.ShareMode = true;
        Check(c, 17408, 12799, "shared");
        Check(c, 11000, 10240, "shared");
        Check(c, 17408, 10239, "busy", 0, true);
        c.ShareMode = false;
        c.CompactArgs = "";
        Check(c, 13000, 13500, "shared");
        Console.WriteLine("PASS: four profiles, boundaries, GPU load, missing telemetry and config fallback");
    }
}
