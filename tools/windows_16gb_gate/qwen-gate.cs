// Windows on-demand gate. Compile together with desktop.cs. A configured basalt_dir selects the
// direct local server. Older configurations can still point engine at the separate MSI4 adapter.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

class QwenGateConfig
{
    public string Listen = "127.0.0.1:19090";
    public string Engine = @"C:\LocalAI\basalt-engine\basalt-engine-msi4.exe";
    public int EnginePort = 19095;
    public string Model = "";
    public string Alias = "qwen4";
    public string Args = "";
    public string BasaltDir = "";
    public string FastArgs = "";
    public string BalancedArgs = "";
    public string CompactArgs = "";
    public string SharedArgs = "";
    public int CompactRamMiB = 14336;
    public int BalancedRamMiB = 16896;
    public int FastRamMiB = 19456;
    public int FastVramMiB = 14900;
    public int ReadyFreeVramMiB = 1536;
    public int YieldFreeVramMiB = 1024;
    public int ParkSeconds = 0;
    public int ParkFreeVramMiB = 6144;
    public bool Direct { get { return !string.IsNullOrEmpty(BasaltDir); } }
    public string Smi = @"C:\Windows\System32\nvidia-smi.exe";
    public string LogDir = @"C:\LocalAI\logs";
    public int IdleMinutes = 5;
    public int NeedFreeVramMiB = 13800;
    public int BusyLoadPercent = 40;
    public int YieldLoadPercent = 30;
    public int YieldExtraVramMiB = 1100;
    public int LoadTimeoutSec = 300;
    public int CheckSeconds = 3;
    public int NeedFreeRamMiB = 4500;
    public int YieldMinRamMiB = 1536;
    public bool ShareMode = true;
    public int VramBudgetMiB = 15360;
    public int VramCeilingMiB = 15700;
    public int ShareFullVramMiB = 14150;
    public int SharePerLayerMiB = 432;
    public int ShareMaxCpuLayers = 40;
    public int ShareMinFreeVramMiB = 8500;

    public static QwenGateConfig Load(string path)
    {
        QwenGateConfig c = new QwenGateConfig();
        if (!File.Exists(path)) return c;
        foreach (string raw in File.ReadAllLines(path))
        {
            string line = raw.Trim();
            if (line.Length == 0 || line[0] == '#') continue;
            int eq = line.IndexOf('=');
            if (eq <= 0) continue;
            string k = line.Substring(0, eq).Trim().ToLowerInvariant();
            string v = line.Substring(eq + 1).Trim();
            int iv;
            switch (k)
            {
                case "listen": c.Listen = v; break;
                case "engine": c.Engine = v; break;
                case "engine_port": if (int.TryParse(v, out iv)) c.EnginePort = iv; break;
                case "model": c.Model = v; break;
                case "alias": c.Alias = v; break;
                case "args": c.Args = v; break;
                case "basalt_dir": c.BasaltDir = v; break;
                case "fast_args": c.FastArgs = v; break;
                case "balanced_args": c.BalancedArgs = v; break;
                case "balanced_ram_mib": if (int.TryParse(v, out iv)) c.BalancedRamMiB = iv; break;
                case "compact_args": c.CompactArgs = v; break;
                case "compact_ram_mib": if (int.TryParse(v, out iv)) c.CompactRamMiB = iv; break;
                case "shared_args": c.SharedArgs = v; break;
                case "fast_ram_mib": if (int.TryParse(v, out iv)) c.FastRamMiB = iv; break;
                case "fast_vram_mib": if (int.TryParse(v, out iv)) c.FastVramMiB = iv; break;
                case "ready_free_vram_mib": if (int.TryParse(v, out iv)) c.ReadyFreeVramMiB = iv; break;
                case "yield_free_vram_mib": if (int.TryParse(v, out iv)) c.YieldFreeVramMiB = iv; break;
                case "park_seconds": if (int.TryParse(v, out iv)) c.ParkSeconds = Math.Max(0, iv); break;
                case "park_free_vram_mib": if (int.TryParse(v, out iv)) c.ParkFreeVramMiB = iv; break;
                case "nvidia_smi": c.Smi = v; break;
                case "log_dir": c.LogDir = v; break;
                case "idle_minutes": if (int.TryParse(v, out iv)) c.IdleMinutes = iv; break;
                case "need_free_vram_mib": if (int.TryParse(v, out iv)) c.NeedFreeVramMiB = iv; break;
                case "busy_load_percent": if (int.TryParse(v, out iv)) c.BusyLoadPercent = iv; break;
                case "yield_load_percent": if (int.TryParse(v, out iv)) c.YieldLoadPercent = iv; break;
                case "yield_extra_vram_mib": if (int.TryParse(v, out iv)) c.YieldExtraVramMiB = iv; break;
                case "load_timeout_seconds": if (int.TryParse(v, out iv)) c.LoadTimeoutSec = iv; break;
                case "check_seconds": if (int.TryParse(v, out iv)) c.CheckSeconds = Math.Max(1, iv); break;
                case "need_free_ram_mib": if (int.TryParse(v, out iv)) c.NeedFreeRamMiB = iv; break;
                case "yield_min_free_ram_mib": if (int.TryParse(v, out iv)) c.YieldMinRamMiB = iv; break;
                case "share_mode": c.ShareMode = (v == "1" || v.Equals("true", StringComparison.OrdinalIgnoreCase)); break;
                case "vram_budget_mib": if (int.TryParse(v, out iv)) c.VramBudgetMiB = iv; break;
                case "vram_ceiling_mib": if (int.TryParse(v, out iv)) c.VramCeilingMiB = iv; break;
                case "share_full_vram_mib": if (int.TryParse(v, out iv)) c.ShareFullVramMiB = iv; break;
                case "share_mib_per_layer": if (int.TryParse(v, out iv)) c.SharePerLayerMiB = Math.Max(1, iv); break;
                case "share_max_cpu_layers": if (int.TryParse(v, out iv)) c.ShareMaxCpuLayers = iv; break;
                case "share_min_free_vram_mib": if (int.TryParse(v, out iv)) c.ShareMinFreeVramMiB = iv; break;
            }
        }
        return c;
    }
}

struct GpuSample
{
    public bool Ok;
    public int UsedMiB;
    public int TotalMiB;
    public int LoadPercent;
    public int FreeMiB { get { return Math.Max(0, TotalMiB - UsedMiB); } }
}

class BusyException : Exception { public BusyException(string msg) : base(msg) { } }

partial class QwenGate
{
    [StructLayout(LayoutKind.Sequential)]
    struct NvmlMemory { public ulong Total; public ulong Free; public ulong Used; }
    [StructLayout(LayoutKind.Sequential)]
    struct NvmlUtilization { public uint Gpu; public uint Memory; }
    [StructLayout(LayoutKind.Sequential)]
    struct MemoryStatusEx
    {
        public uint dwLength, dwMemoryLoad;
        public ulong ullTotalPhys, ullAvailPhys, ullTotalPageFile, ullAvailPageFile, ullTotalVirtual, ullAvailVirtual, ullAvailExtendedVirtual;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct JobObjectBasicLimitInformation
    {
        public long PerProcessUserTimeLimit, PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass, SchedulingClass;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct IoCounters { public ulong r1, r2, r3, r4, r5, r6; }
    [StructLayout(LayoutKind.Sequential)]
    struct JobObjectExtendedLimitInformation
    {
        public JobObjectBasicLimitInformation BasicLimitInformation;
        public IoCounters IoInfo;
        public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed;
    }

    [DllImport("nvml.dll", EntryPoint = "nvmlInit_v2")] static extern int NvmlInit();
    [DllImport("nvml.dll", EntryPoint = "nvmlDeviceGetHandleByIndex_v2")] static extern int NvmlGetDevice(uint index, out IntPtr device);
    [DllImport("nvml.dll", EntryPoint = "nvmlDeviceGetMemoryInfo")] static extern int NvmlGetMem(IntPtr device, out NvmlMemory mem);
    [DllImport("nvml.dll", EntryPoint = "nvmlDeviceGetUtilizationRates")] static extern int NvmlGetUtil(IntPtr device, out NvmlUtilization util);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool GlobalMemoryStatusEx(ref MemoryStatusEx lpBuffer);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern IntPtr CreateJobObject(IntPtr lpJobAttributes, string lpName);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool SetInformationJobObject(IntPtr hJob, int infoType, ref JobObjectExtendedLimitInformation lpJobObjectInfo, uint cbJobObjectInfoLength);
    [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr OpenProcess(uint dwDesiredAccess, bool bInheritHandle, int dwProcessId);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool CloseHandle(IntPtr hObject);

    static IntPtr s_job = IntPtr.Zero;
    static bool s_nvmlReady = false;
    static IntPtr s_nvmlDev = IntPtr.Zero;
    static readonly object s_logLock = new object();
    static string s_logPath = null;

    static void InitJob()
    {
        try
        {
            s_job = CreateJobObject(IntPtr.Zero, null);
            if (s_job != IntPtr.Zero)
            {
                JobObjectExtendedLimitInformation info = new JobObjectExtendedLimitInformation();
                info.BasicLimitInformation.LimitFlags = 0x2000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                SetInformationJobObject(s_job, 9, ref info, (uint)Marshal.SizeOf(typeof(JobObjectExtendedLimitInformation)));
            }
        }
        catch { }
    }

    static void TieProcess(int pid)
    {
        if (s_job == IntPtr.Zero || pid <= 0) return;
        IntPtr hProc = IntPtr.Zero;
        try
        {
            hProc = OpenProcess(0x0100 | 0x0001, false, pid); // PROCESS_SET_QUOTA | PROCESS_TERMINATE
            if (hProc != IntPtr.Zero) AssignProcessToJobObject(s_job, hProc);
        }
        catch { }
        finally
        {
            if (hProc != IntPtr.Zero) CloseHandle(hProc);
        }
    }

    static void LogMsg(string msg)
    {
        string line = DateTime.Now.ToString("yyyy/MM/dd HH:mm:ss", CultureInfo.InvariantCulture) + " " + msg + Environment.NewLine;
        lock (s_logLock)
        {
            if (!string.IsNullOrEmpty(s_logPath))
            {
                try { File.AppendAllText(s_logPath, line); } catch { }
            }
        }
    }

    static GpuSample ReadGpu(string smiPath)
    {
        GpuSample s = new GpuSample();
        try
        {
            if (!s_nvmlReady)
            {
                if (NvmlInit() == 0 && NvmlGetDevice(0, out s_nvmlDev) == 0) s_nvmlReady = true;
            }
            if (s_nvmlReady)
            {
                NvmlMemory mem;
                if (NvmlGetMem(s_nvmlDev, out mem) == 0 && mem.Total > 0)
                {
                    s.Ok = true;
                    s.TotalMiB = (int)(mem.Total >> 20);
                    s.UsedMiB = (int)(mem.Used >> 20);
                    NvmlUtilization util;
                    if (NvmlGetUtil(s_nvmlDev, out util) == 0) s.LoadPercent = (int)util.Gpu;
                    return s;
                }
            }
        }
        catch { }
        try
        {
            ProcessStartInfo psi = new ProcessStartInfo(smiPath, "--query-gpu=memory.used,memory.total,utilization.gpu --format=csv,noheader,nounits");
            psi.UseShellExecute = false; psi.RedirectStandardOutput = true; psi.CreateNoWindow = true;
            using (Process p = Process.Start(psi))
            {
                string o = p.StandardOutput.ReadToEnd();
                p.WaitForExit(4000);
                string[] parts = o.Trim().Split('\n')[0].Split(',');
                if (parts.Length >= 3)
                {
                    s.UsedMiB = int.Parse(parts[0].Trim(), CultureInfo.InvariantCulture);
                    s.TotalMiB = int.Parse(parts[1].Trim(), CultureInfo.InvariantCulture);
                    s.LoadPercent = int.Parse(parts[2].Trim(), CultureInfo.InvariantCulture);
                    s.Ok = s.TotalMiB > 0;
                }
            }
        }
        catch { }
        return s;
    }

    static GpuSample SampleGpuFast(string smiPath)
    {
        // 3 rapid NVML samples across 120 ms (instead of 2,200 ms of nvidia-smi spawns) to catch active compute spikes
        GpuSample worst = ReadGpu(smiPath);
        if (!worst.Ok) return worst;
        for (int i = 0; i < 2; i++)
        {
            Thread.Sleep(60);
            GpuSample cur = ReadGpu(smiPath);
            if (!cur.Ok) break;
            if (cur.UsedMiB > worst.UsedMiB) worst.UsedMiB = cur.UsedMiB;
            if (cur.LoadPercent > worst.LoadPercent) worst.LoadPercent = cur.LoadPercent;
        }
        return worst;
    }

    static int AvailRamMiB()
    {
        try
        {
            MemoryStatusEx ms = new MemoryStatusEx();
            ms.dwLength = (uint)Marshal.SizeOf(typeof(MemoryStatusEx));
            if (GlobalMemoryStatusEx(ref ms) && ms.ullTotalPhys > 0)
                return (int)(ms.ullAvailPhys >> 20);
        }
        catch { }
        return -1;
    }

    readonly QwenGateConfig cfg;
    readonly object mu = new object();
    string state = "off";
    DateTime since = DateTime.Now;
    DateTime lastUse = DateTime.Now;
    int inflight = 0;
    string reason = "";
    Exception loadErr = null;
    ManualResetEvent loadDone = null;
    ManualResetEvent stopDone = null;
    Process cmdProc = null;
    ManualResetEvent procExited = null;
    int cpuLayers = 0;
    int usedLoaded = 0;
    int busyStreak = 0;

    public QwenGate(QwenGateConfig c)
    {
        cfg = c;
        SetReason("gate started on " + cfg.Listen);
    }

    void SetReason(string s)
    {
        reason = DateTime.Now.ToString("HH:mm:ss", CultureInfo.InvariantCulture) + " " + s;
        LogMsg(s);
    }

    static bool HttpHealthOk(int port, out string body)
    {
        body = "";
        try
        {
            HttpWebRequest r = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/health");
            r.Method = "GET";
            r.Proxy = null;
            r.Timeout = 1500;
            r.ReadWriteTimeout = 1500;
            r.KeepAlive = false;
            using (HttpWebResponse resp = (HttpWebResponse)r.GetResponse())
            using (StreamReader sr = new StreamReader(resp.GetResponseStream()))
            {
                body = sr.ReadToEnd();
                return (int)resp.StatusCode == 200;
            }
        }
        catch (WebException e)
        {
            if (e.Response != null) e.Response.Dispose();
            return false;
        }
        catch { return false; }
    }

    static void PostInnerUnload(int port, int timeoutMs)
    {
        try
        {
            HttpWebRequest r = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/unload");
            r.Method = "POST";
            r.Timeout = timeoutMs;
            r.ReadWriteTimeout = timeoutMs;
            r.KeepAlive = false;
            byte[] data = Encoding.UTF8.GetBytes("{}");
            r.ContentType = "application/json";
            r.ContentLength = data.Length;
            using (Stream s = r.GetRequestStream()) s.Write(data, 0, data.Length);
            using (HttpWebResponse resp = (HttpWebResponse)r.GetResponse())
            using (StreamReader sr = new StreamReader(resp.GetResponseStream())) { sr.ReadToEnd(); }
        }
        catch { }
    }

    void WaitInnerFullyUnloaded(int maxMs)
    {
        int inner = cfg.EnginePort + 1;
        Stopwatch sw = Stopwatch.StartNew();
        // First wait briefly so --guard acquires Local\basalt-msi4-life-<inner>, then synchronize on the same mutex
        Thread.Sleep(80);
        try
        {
            using (Mutex life = new Mutex(false, @"Local\basalt-msi4-life-" + inner))
            {
                bool got = false;
                int remain = Math.Max(1000, maxMs - (int)sw.ElapsedMilliseconds);
                try { got = life.WaitOne(remain); }
                catch (AbandonedMutexException) { got = true; }
                if (got)
                {
                    try
                    {
                        string hbody;
                        if (HttpHealthOk(inner, out hbody) && hbody.Replace(" ", "").Contains("\"loaded\":true"))
                        {
                            // Belt-and-suspenders fallback if --guard did not fire
                            PostInnerUnload(inner, Math.Max(5000, maxMs - (int)sw.ElapsedMilliseconds));
                        }
                    }
                    finally
                    {
                        try { life.ReleaseMutex(); } catch { }
                    }
                }
            }
        }
        catch { }

        // Confirm inner router (if lazy router is running) reports loaded:false
        while (sw.ElapsedMilliseconds < maxMs)
        {
            string body;
            if (!HttpHealthOk(inner, out body)) break;
            if (!body.Replace(" ", "").Contains("\"loaded\":true")) break;
            Thread.Sleep(50);
        }
    }

    public void StopEngine(string why, bool onlyIfIdle)
    {
        Process pToKill;
        ManualResetEvent exitedEvt;
        ManualResetEvent myStopDone;
        lock (mu)
        {
            if (onlyIfIdle && (inflight > 0 || state != "ready")) return;
            if (state == "stopping")
            {
                myStopDone = stopDone;
                pToKill = null;
                exitedEvt = null;
            }
            else if (cmdProc == null)
            {
                return;
            }
            else
            {
                pToKill = cmdProc;
                exitedEvt = procExited;
                myStopDone = new ManualResetEvent(false);
                cmdProc = null;
                state = "stopping";
                since = DateTime.Now;
                stopDone = myStopDone;
                SetReason("unloaded Qwen4: " + why);
            }
        }

        if (pToKill == null)
        {
            if (myStopDone != null) myStopDone.WaitOne(90000);
            return;
        }

        try { if (!pToKill.HasExited) pToKill.Kill(); } catch { }
        if (exitedEvt != null) exitedEvt.WaitOne(10000);
        WaitInnerFullyUnloaded(90000);

        lock (mu)
        {
            if (state == "stopping" && stopDone == myStopDone)
            {
                state = "off";
                since = DateTime.Now;
            }
            myStopDone.Set();
        }
    }

    Exception EnsureLoaded(bool force)
    {
        if (cfg.Direct) return DesktopReady(force);
        while (true)
        {
            ManualResetEvent waitLoad = null;
            ManualResetEvent waitStop = null;
            ManualResetEvent myLoadDone = null;
            lock (mu)
            {
                if (state == "ready") return null;
                if (state == "loading")
                {
                    waitLoad = loadDone;
                }
                else if (state == "stopping")
                {
                    waitStop = stopDone;
                }
                else
                {
                    state = "loading";
                    since = DateTime.Now;
                    myLoadDone = new ManualResetEvent(false);
                    loadDone = myLoadDone;
                }
            }

            if (waitStop != null)
            {
                waitStop.WaitOne(120000);
                continue;
            }
            if (waitLoad != null)
            {
                waitLoad.WaitOne(cfg.LoadTimeoutSec * 1000 + 30000);
                lock (mu) { return state == "ready" ? null : (loadErr ?? new Exception("load failed")); }
            }

            Exception err = null;
            try { err = StartInternal(force); }
            catch (Exception ex) { err = ex; }

            lock (mu)
            {
                if (err != null) state = "off";
                else state = "ready";
                since = DateTime.Now;
                lastUse = DateTime.Now;
                loadErr = err;
                myLoadDone.Set();
            }
            return err;
        }
    }

    Exception StartInternal(bool force)
    {
        int layers = 0;
        GpuSample s = force ? ReadGpu(cfg.Smi) : SampleGpuFast(cfg.Smi);
        if (!force && s.Ok && s.LoadPercent >= cfg.BusyLoadPercent && s.FreeMiB < cfg.NeedFreeVramMiB)
        {
            string msg = string.Format(CultureInfo.InvariantCulture,
                "Qwen4 was not loaded because the graphics card is busy with another program ({0:F1} of {1:F1} GB in use, {2}% load). Pick a cloud model, or try again when the other program is done.",
                s.UsedMiB / 1024.0, s.TotalMiB / 1024.0, s.LoadPercent);
            lock (mu) { SetReason("refused to load: " + s.UsedMiB + " MiB used, " + s.LoadPercent + "% load"); }
            return new BusyException(msg);
        }

        if (cfg.ShareMode)
        {
            int need = s.UsedMiB + cfg.ShareFullVramMiB - cfg.VramBudgetMiB;
            if (s.Ok && need > 0)
            {
                layers = (need + cfg.SharePerLayerMiB - 1) / cfg.SharePerLayerMiB;
                if (layers > cfg.ShareMaxCpuLayers || s.FreeMiB < cfg.ShareMinFreeVramMiB)
                {
                    if (!force)
                    {
                        string msg = string.Format(CultureInfo.InvariantCulture,
                            "Qwen4 was not loaded because other programs are using most of the graphics card ({0:F1} of {1:F1} GB in use). Pick a cloud model, or try again when the other program is done.",
                            s.UsedMiB / 1024.0, s.TotalMiB / 1024.0);
                        lock (mu) { SetReason("refused to load: " + s.UsedMiB + " MiB used on the card, too little left even with sharing"); }
                        return new BusyException(msg);
                    }
                    layers = cfg.ShareMaxCpuLayers;
                }
            }
        }
        else if (!force && s.Ok && (s.FreeMiB < cfg.NeedFreeVramMiB || s.LoadPercent >= cfg.BusyLoadPercent))
        {
            string msg = string.Format(CultureInfo.InvariantCulture,
                "Qwen4 was not loaded because the graphics card is busy with another program ({0:F1} of {1:F1} GB in use, {2}% load). Pick a cloud model, or try again when the other program is done.",
                s.UsedMiB / 1024.0, s.TotalMiB / 1024.0, s.LoadPercent);
            lock (mu) { SetReason("refused to load: " + s.UsedMiB + " MiB used, " + s.LoadPercent + "% load"); }
            return new BusyException(msg);
        }

        if (!force)
        {
            int ram = AvailRamMiB();
            if (ram >= 0 && ram < cfg.NeedFreeRamMiB)
            {
                string msg = string.Format(CultureInfo.InvariantCulture,
                    "Qwen4 was not loaded because the PC's memory is busy with other programs ({0:F1} GB free, Qwen4 needs at least {1:F1} GB). Pick a cloud model, or try again when the other programs are done.",
                    ram / 1024.0, cfg.NeedFreeRamMiB / 1024.0);
                lock (mu) { SetReason("refused to load: only " + ram + " MiB of memory free"); }
                return new BusyException(msg);
            }
        }

        for (int attempt = 0; ; attempt++)
        {
            int used;
            Exception lerr = LaunchProcess(layers, out used);
            if (lerr != null) return lerr;
            if (cfg.ShareMode && used > cfg.VramCeilingMiB && attempt == 0 && layers < cfg.ShareMaxCpuLayers)
            {
                int extra = (used - cfg.VramBudgetMiB + cfg.SharePerLayerMiB - 1) / cfg.SharePerLayerMiB;
                layers = Math.Min(cfg.ShareMaxCpuLayers, layers + Math.Max(1, extra));
                StopInlineForCeiling("card at " + used + " MiB, over the " + cfg.VramCeilingMiB + " MiB ceiling; reloading with " + layers + " expert layers in system memory");
                continue;
            }
            lock (mu)
            {
                usedLoaded = used;
                SetReason("Qwen4 ready (" + used + " MiB in use on the card, " + layers + " expert layers in system memory)");
            }
            return null;
        }
    }

    void StopInlineForCeiling(string why)
    {
        Process pToKill;
        ManualResetEvent exitedEvt;
        lock (mu)
        {
            pToKill = cmdProc;
            exitedEvt = procExited;
            cmdProc = null;
            SetReason("unloaded Qwen4: " + why);
        }
        if (pToKill != null)
        {
            try { if (!pToKill.HasExited) pToKill.Kill(); } catch { }
            if (exitedEvt != null) exitedEvt.WaitOne(10000);
            WaitInnerFullyUnloaded(60000);
        }
    }

    static void PumpStreamToLog(Stream src, FileStream dst, object writeLock)
    {
        byte[] buf = new byte[4096];
        try
        {
            while (true)
            {
                int n = src.Read(buf, 0, buf.Length);
                if (n <= 0) break;
                if (dst != null)
                {
                    lock (writeLock)
                    {
                        if (dst != null && dst.CanWrite)
                        {
                            try { dst.Write(buf, 0, n); dst.Flush(); } catch { }
                        }
                    }
                }
            }
        }
        catch { }
    }

    Exception LaunchProcess(int layers, out int usedVramMiB)
    {
        usedVramMiB = 0;
        StringBuilder argSb = new StringBuilder();
        argSb.Append("-m \"").Append(cfg.Model).Append("\" --host 127.0.0.1 --port ").Append(cfg.EnginePort).Append(" -a ").Append(cfg.Alias);
        if (!string.IsNullOrEmpty(cfg.Args)) argSb.Append(' ').Append(cfg.Args);
        if (layers > 0) argSb.Append(" --n-cpu-moe ").Append(layers);

        string engLogPath = Path.Combine(cfg.LogDir, "engine.log");
        try { Directory.CreateDirectory(cfg.LogDir); } catch { }
        ProcessStartInfo psi = new ProcessStartInfo(cfg.Engine, argSb.ToString());
        psi.WorkingDirectory = Path.GetDirectoryName(cfg.Engine);
        psi.UseShellExecute = false;
        psi.CreateNoWindow = true;
        psi.RedirectStandardOutput = true;
        psi.RedirectStandardError = true;

        Process proc;
        try { proc = Process.Start(psi); }
        catch (Exception ex)
        {
            lock (mu) { SetReason("could not start the engine: " + ex.Message); }
            return ex;
        }

        object logWriteLock = new object();
        FileStream logFs = null;
        try { logFs = new FileStream(engLogPath, FileMode.Create, FileAccess.Write, FileShare.ReadWrite); } catch { }
        Thread outPump = new Thread(delegate() { PumpStreamToLog(proc.StandardOutput.BaseStream, logFs, logWriteLock); });
        outPump.IsBackground = true; outPump.Start();
        Thread errPump = new Thread(delegate() { PumpStreamToLog(proc.StandardError.BaseStream, logFs, logWriteLock); });
        errPump.IsBackground = true; errPump.Start();

        TieProcess(proc.Id);
        ManualResetEvent exited = new ManualResetEvent(false);
        Thread waiter = new Thread(delegate()
        {
            // WaitForExit(int.MaxValue) waits directly on the Win32 process handle without blocking on child-inherited pipes
            try { proc.WaitForExit(int.MaxValue); } catch { }
            exited.Set();
            try { outPump.Join(200); } catch { }
            try { errPump.Join(200); } catch { }
            lock (logWriteLock)
            {
                if (logFs != null) { try { logFs.Close(); } catch { } logFs = null; }
            }
            lock (mu)
            {
                if (cmdProc == proc)
                {
                    cmdProc = null;
                    state = "off";
                    since = DateTime.Now;
                    SetReason("engine stopped");
                }
            }
        });
        waiter.IsBackground = true;
        waiter.Start();

        lock (mu)
        {
            cmdProc = proc;
            procExited = exited;
            cpuLayers = layers;
            if (layers > 0) SetReason("loading Qwen4, sharing the card: " + layers + " of " + cfg.ShareMaxCpuLayers + " expert layers in system memory");
            else SetReason("loading Qwen4");
        }

        Stopwatch sw = Stopwatch.StartNew();
        long limitMs = (long)cfg.LoadTimeoutSec * 1000L;
        while (sw.ElapsedMilliseconds < limitMs)
        {
            if (exited.WaitOne(0))
                return new Exception("the Qwen4 engine stopped while loading; see " + engLogPath);
            string hbody;
            if (HttpHealthOk(cfg.EnginePort, out hbody))
            {
                usedVramMiB = ReadGpu(cfg.Smi).UsedMiB;
                return null;
            }
            Thread.Sleep(50);
        }

        StopInlineForCeiling("it did not finish loading in time");
        return new Exception("Qwen4 did not finish loading in time");
    }

    public void WatchLoop()
    {
        while (true)
        {
            Thread.Sleep(cfg.CheckSeconds * 1000);
            if (cfg.Direct)
            {
                try { DesktopTick(); }
                catch (Exception e) { LogMsg("desktop check: " + e.Message); }
                continue;
            }
            bool ready;
            int inf;
            DateTime last;
            int uLoaded;
            lock (mu)
            {
                ready = (state == "ready");
                inf = inflight;
                last = lastUse;
                uLoaded = usedLoaded;
            }
            if (!ready || inf > 0)
            {
                busyStreak = 0;
                continue;
            }
            double quietSec = (DateTime.Now - last).TotalSeconds;
            if (quietSec >= cfg.IdleMinutes * 60.0)
            {
                busyStreak = 0;
                StopEngine("not used for " + cfg.IdleMinutes + " minutes", true);
                continue;
            }
            if (quietSec < 20.0) continue;

            GpuSample s = ReadGpu(cfg.Smi);
            if (!s.Ok) continue;

            // Compute-bound OR VRAM-bound GPU demand while Qwen4 is idle (works even under share_mode=1)
            bool computeDemand = (cfg.YieldLoadPercent > 0 && s.LoadPercent >= cfg.YieldLoadPercent);
            bool vramDemand = (uLoaded > 0 && s.UsedMiB > uLoaded + cfg.YieldExtraVramMiB) ||
                              (cfg.VramCeilingMiB > 0 && s.UsedMiB > cfg.VramCeilingMiB);
            if (computeDemand || vramDemand) busyStreak++;
            else busyStreak = 0;

            int ram = AvailRamMiB();
            if (ram >= 0 && ram < cfg.YieldMinRamMiB)
            {
                busyStreak = 0;
                StopEngine("the PC is running low on memory (" + ram + " MiB free)", true);
                continue;
            }
            // Require 4 consecutive ticks (~12s) for compute spikes so brief desktop DWM animations never false-trigger
            int neededTicks = vramDemand ? 3 : 4;
            if (busyStreak >= neededTicks)
            {
                busyStreak = 0;
                StopEngine("another program is using the graphics card (" + s.LoadPercent + "% load, " + s.UsedMiB + " MiB in use)", true);
            }
        }
    }

    static string JsonEscape(string s)
    {
        if (s == null) return "";
        return s.Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", "\\r").Replace("\n", "\\n");
    }

    string StatusJson()
    {
        GpuSample s = ReadGpu(cfg.Smi);
        int ram = AvailRamMiB();
        string st, sn, rsn;
        int inf, idleM, cpuL, bud, ceil;
        bool share;
        string mode;
        bool parked;
        lock (mu)
        {
            mode = desktopMode;
            parked = desktopParked;
            st = state;
            sn = since.ToString("yyyy-MM-ddTHH:mm:sszzz", CultureInfo.InvariantCulture);
            inf = inflight;
            idleM = cfg.IdleMinutes;
            rsn = reason;
            share = cfg.ShareMode;
            cpuL = cpuLayers;
            bud = cfg.VramBudgetMiB;
            ceil = cfg.VramCeilingMiB;
            if (cfg.Direct && s.Ok)
            {
                bud = Math.Max(0, s.TotalMiB - (parked ? cfg.ParkFreeVramMiB : cfg.ReadyFreeVramMiB));
                ceil = Math.Max(0, s.TotalMiB - cfg.YieldFreeVramMiB);
            }
        }
        StringBuilder sb = new StringBuilder(384);
        sb.Append("{\"cpuExpertLayers\":").Append(cpuL)
          .Append(",\"gpu\":{\"loadPercent\":").Append(s.LoadPercent)
          .Append(",\"totalMiB\":").Append(s.TotalMiB)
          .Append(",\"freeMiB\":").Append(s.FreeMiB)
          .Append(",\"usedMiB\":").Append(s.UsedMiB).Append("}")
          .Append(",\"memoryMode\":\"").Append(JsonEscape(mode)).Append("\"")
          .Append(",\"parked\":").Append(parked ? "true" : "false")
          .Append(",\"idleMinutes\":").Append(idleM)
          .Append(",\"inflight\":").Append(inf)
          .Append(",\"last\":\"").Append(JsonEscape(rsn)).Append("\"")
          .Append(",\"ramAvailableMiB\":").Append(ram)
          .Append(",\"shareMode\":").Append(share ? "true" : "false")
          .Append(",\"since\":\"").Append(sn).Append("\"")
          .Append(",\"state\":\"").Append(JsonEscape(st)).Append("\"")
          .Append(",\"vramBudgetMiB\":").Append(bud)
          .Append(",\"vramCeilingMiB\":").Append(ceil)
          .Append("}");
        return sb.ToString();
    }

    static void WriteHttpJson(NetworkStream ns, int code, string statusText, string json)
    {
        byte[] body = Encoding.UTF8.GetBytes(json + "\n");
        string hdr = "HTTP/1.1 " + code + " " + statusText + "\r\n" +
                     "Content-Type: application/json\r\n" +
                     "Content-Length: " + body.Length + "\r\n" +
                     "Connection: close\r\n\r\n";
        byte[] hb = Encoding.ASCII.GetBytes(hdr);
        ns.Write(hb, 0, hb.Length);
        ns.Write(body, 0, body.Length);
        ns.Flush();
    }

    static void WriteApiError(NetworkStream ns, int code, string statusText, string kind, string msg)
    {
        string json = "{\"error\":{\"message\":\"" + JsonEscape(msg) + "\",\"type\":\"" + JsonEscape(kind) + "\",\"code\":\"" + JsonEscape(kind) + "\"}}";
        WriteHttpJson(ns, code, statusText, json);
    }

    static void PumpHalf(Stream from, Stream to, Socket dstSock)
    {
        byte[] buf = new byte[65536];
        try
        {
            int n;
            while ((n = from.Read(buf, 0, buf.Length)) > 0)
            {
                to.Write(buf, 0, n);
                to.Flush();
            }
        }
        catch { }
        try { dstSock.Shutdown(SocketShutdown.Send); } catch { }
    }

    static int FindHeaderEnd(byte[] buf, int len)
    {
        for (int i = 0; i + 3 < len; i++)
        {
            if (buf[i] == '\r' && buf[i + 1] == '\n' && buf[i + 2] == '\r' && buf[i + 3] == '\n')
                return i + 4;
        }
        return -1;
    }

    // On Windows closing over an unread POST can reset the socket before the
    // client receives the JSON. Never wait for an unbounded body on a refusal.
    static void DiscardSmallBody(NetworkStream stream, string header, byte[] buffer, int received)
    {
        long left = ParseContentLength(header) - received;
        if (left <= 0 || left > 65536 || IsChunked(header) ||
            header.IndexOf("\r\nExpect:", StringComparison.OrdinalIgnoreCase) >= 0) return;
        int timeout = stream.ReadTimeout;
        try
        {
            stream.ReadTimeout = 2000;
            while (left > 0)
            {
                int read = stream.Read(buffer, 0, (int)Math.Min(left, buffer.Length));
                if (read == 0) break;
                left -= read;
            }
        }
        catch (IOException) { }
        finally { stream.ReadTimeout = timeout; }
    }

    public void HandleClient(object obj)
    {
        TcpClient client = (TcpClient)obj;
        try
        {
            client.NoDelay = true;
            client.ReceiveTimeout = 30000;
            NetworkStream cs = client.GetStream();

            byte[] reqBuf = new byte[65536];
            int totalRead = 0;
            int hdrEnd = -1;
            while (totalRead < reqBuf.Length)
            {
                int n = cs.Read(reqBuf, totalRead, reqBuf.Length - totalRead);
                if (n <= 0) return;
                totalRead += n;
                hdrEnd = FindHeaderEnd(reqBuf, totalRead);
                if (hdrEnd >= 0) break;
            }
            if (hdrEnd < 0)
            {
                WriteApiError(cs, 400, "Bad Request", "bad_request", "HTTP headers too large");
                return;
            }

            client.ReceiveTimeout = 0; // unlimited once headers read (for long SSE streams)
            string hdrText = Encoding.ASCII.GetString(reqBuf, 0, hdrEnd);
            int lineEnd = hdrText.IndexOf("\r\n");
            string reqLine = lineEnd > 0 ? hdrText.Substring(0, lineEnd) : hdrText;
            string[] rl = reqLine.Split(' ');
            if (rl.Length < 2) return;
            string method = rl[0].ToUpperInvariant();
            string rawUrl = rl[1];
            string path = rawUrl;
            string query = "";
            int qi = rawUrl.IndexOf('?');
            if (qi >= 0) { path = rawUrl.Substring(0, qi); query = rawUrl.Substring(qi + 1); }
            if (path.Length > 1 && path.EndsWith("/")) path = path.TrimEnd('/');

            bool loadControl = path == "/gate/load" || cfg.Direct && (path == "/load" || path == "/v1/load" || path == "/models/load");
            bool unloadControl = path == "/gate/unload" || cfg.Direct && (path == "/unload" || path == "/v1/unload" || path == "/models/unload");
            if (loadControl || unloadControl || path == "/gate/status" || path == "/health")
                DiscardSmallBody(cs, hdrText, reqBuf, totalRead - hdrEnd);
            if (path == "/gate/status")
            {
                WriteHttpJson(cs, 200, "OK", StatusJson());
                return;
            }
            if (unloadControl)
            {
                if (method != "POST") { WriteApiError(cs, 405, "Method Not Allowed", "method", "use POST"); return; }
                if (cfg.Direct)
                {
                    try
                    {
                        if (!DesktopStop("manual unload"))
                        {
                            WriteApiError(cs, 409, "Conflict", "busy", "A request is active. Retry when it finishes.");
                            return;
                        }
                    }
                    catch (Exception e)
                    {
                        WriteApiError(cs, 503, "Service Unavailable", "stopping", e.Message);
                        return;
                    }
                }
                else StopEngine("asked to", false);
                WriteHttpJson(cs, 200, "OK", StatusJson());
                return;
            }
            if (loadControl)
            {
                if (method != "POST") { WriteApiError(cs, 405, "Method Not Allowed", "method", "use POST"); return; }
                bool force = Array.IndexOf(query.Split('&'), "force=1") >= 0;
                lock (mu) { inflight++; }
                Exception err = null;
                try { err = EnsureLoaded(force); }
                finally { lock (mu) { inflight--; if (err == null) lastUse = DateTime.Now; } }
                if (err != null) { WriteApiError(cs, 503, "Service Unavailable", "not_loaded", err.Message); return; }
                WriteHttpJson(cs, 200, "OK", StatusJson());
                return;
            }
            if (method == "GET" && (path == "/v1/models" || path == "/models" ||
                path == "/v1/models/" + cfg.Alias || path == "/models/" + cfg.Alias))
            {
                string model = "{\"id\":\"" + JsonEscape(cfg.Alias) + "\",\"object\":\"model\",\"owned_by\":\"local\"}";
                bool list = path == "/v1/models" || path == "/models";
                WriteHttpJson(cs, 200, "OK", list ? "{\"object\":\"list\",\"data\":[" + model + "]}" : model);
                return;
            }
            if (path == "/health")
            {
                string st;
                lock (mu) { st = state; }
                WriteHttpJson(cs, 200, "OK", "{\"status\":\"ok\",\"engine\":\"" + JsonEscape(st) + "\"}");
                return;
            }

            // Discovery, stray probes and typos must never boot a 35B model or refresh its idle timer.
            bool active = !cfg.Direct || (method == "POST" && DesktopInference(path));
            bool metadata = false;
            if (!active)
            {
                lock (mu)
                {
                    metadata = state == "ready" && method == "GET" &&
                        (path == "/v1/status" || path == "/metrics" || path == "/props" || path == "/api/health");
                    if (metadata) inflight++;
                }
                if (!metadata)
                {
                    DiscardSmallBody(cs, hdrText, reqBuf, totalRead - hdrEnd);
                    WriteApiError(cs, 404, "Not Found", "not_found", "Unknown or inactive endpoint");
                    return;
                }
            }
            // Proxied request: ensure engine is loaded, then transparently forward exact bytes + stream response
            if (active) lock (mu) { inflight++; }
            bool admitted = false;
            try
            {
                Exception lerr = active ? EnsureLoaded(false) : null;
                if (lerr != null)
                {
                    string kind = (lerr is BusyException) ? "gpu_busy" : "not_loaded";
                    DiscardSmallBody(cs, hdrText, reqBuf, totalRead - hdrEnd);
                    WriteApiError(cs, 503, "Service Unavailable", kind, lerr.Message);
                    return;
                }

                admitted = active;
                using (TcpClient backend = new TcpClient())
                {
                    backend.NoDelay = true;
                    try { backend.Connect(IPAddress.Loopback, cfg.EnginePort); }
                    catch (Exception ex)
                    {
                        WriteApiError(cs, 502, "Bad Gateway", "engine_error", "Qwen4 engine did not answer: " + ex.Message);
                        return;
                    }

                    // Rewrite Connection header to close so each proxied HTTP request completes cleanly and updates lastUse/inflight
                    NetworkStream bs = backend.GetStream();
                    string rewrittenHdr = RewriteConnectionClose(hdrText);
                    byte[] outHdr = Encoding.ASCII.GetBytes(rewrittenHdr);
                    bs.Write(outHdr, 0, outHdr.Length);
                    int bodyAlready = totalRead - hdrEnd;
                    if (bodyAlready > 0) bs.Write(reqBuf, hdrEnd, bodyAlready);
                    bs.Flush();

                    // Check if request has more body bytes to stream (Content-Length or chunked)
                    long contentLen = ParseContentLength(hdrText);
                    bool chunked = IsChunked(hdrText);
                    if (chunked || contentLen > bodyAlready)
                    {
                        if (!chunked && contentLen > bodyAlready)
                        {
                            long rem = contentLen - bodyAlready;
                            byte[] cbuf = new byte[65536];
                            while (rem > 0)
                            {
                                int r = cs.Read(cbuf, 0, (int)Math.Min(cbuf.Length, rem));
                                if (r <= 0) break;
                                bs.Write(cbuf, 0, r);
                                rem -= r;
                            }
                            bs.Flush();
                        }
                        else
                        {
                            Thread upPump = new Thread(delegate() { PumpHalf(cs, bs, backend.Client); });
                            upPump.IsBackground = true;
                            upPump.Start();
                        }
                    }

                    PumpHalf(bs, cs, client.Client);
                }
            }
            finally
            {
                lock (mu) { inflight--; if (admitted) lastUse = DateTime.Now; }
            }
        }
        catch (Exception ex)
        {
            if (!(ex is IOException) && !(ex is SocketException) && !(ex is ObjectDisposedException))
                LogMsg("client handler error: " + ex.GetType().Name + ": " + ex.Message);
        }
        finally
        {
            try { client.Close(); } catch { }
        }
    }

    static string RewriteConnectionClose(string hdrText)
    {
        string[] lines = hdrText.Split(new string[] { "\r\n" }, StringSplitOptions.None);
        StringBuilder sb = new StringBuilder(hdrText.Length + 32);
        bool wroteConn = false;
        for (int i = 0; i < lines.Length; i++)
        {
            string ln = lines[i];
            if (ln.Length == 0) continue;
            if (i > 0 && ln.StartsWith("Connection:", StringComparison.OrdinalIgnoreCase))
            {
                sb.Append("Connection: close\r\n");
                wroteConn = true;
            }
            else
            {
                sb.Append(ln).Append("\r\n");
            }
        }
        if (!wroteConn) sb.Append("Connection: close\r\n");
        sb.Append("\r\n");
        return sb.ToString();
    }

    static long ParseContentLength(string hdrText)
    {
        foreach (string ln in hdrText.Split(new string[] { "\r\n" }, StringSplitOptions.RemoveEmptyEntries))
        {
            if (ln.StartsWith("Content-Length:", StringComparison.OrdinalIgnoreCase))
            {
                long v;
                if (long.TryParse(ln.Substring(15).Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out v))
                    return v;
            }
        }
        return 0;
    }

    static bool IsChunked(string hdrText)
    {
        foreach (string ln in hdrText.Split(new string[] { "\r\n" }, StringSplitOptions.RemoveEmptyEntries))
        {
            if (ln.StartsWith("Transfer-Encoding:", StringComparison.OrdinalIgnoreCase) &&
                ln.IndexOf("chunked", StringComparison.OrdinalIgnoreCase) >= 0)
                return true;
        }
        return false;
    }

    static int Main(string[] args)
    {
        string exeDir = Path.GetDirectoryName(Process.GetCurrentProcess().MainModule.FileName);
        string cfgPath = args.Length > 0 ? args[0] : Path.Combine(exeDir, "qwen-gate.cfg");
        QwenGateConfig cfg = QwenGateConfig.Load(cfgPath);
        if (!cfg.Direct) InitJob();
        else
        {
            Environment.SetEnvironmentVariable("PYTHONUTF8", "1");
            Environment.SetEnvironmentVariable("PYTHONDONTWRITEBYTECODE", "1");
        }

        try { Directory.CreateDirectory(cfg.LogDir); } catch { }
        s_logPath = Path.Combine(cfg.LogDir, "qwen-gate.log");
        try
        {
            FileInfo fi = new FileInfo(s_logPath);
            if (fi.Exists && fi.Length > (1 << 20))
            {
                string old = s_logPath + ".old";
                if (File.Exists(old)) File.Delete(old);
                File.Move(s_logPath, old);
            }
        }
        catch { }

        string hostStr = "127.0.0.1";
        int listenPort = 19090;
        int colon = cfg.Listen.LastIndexOf(':');
        if (colon > 0)
        {
            hostStr = cfg.Listen.Substring(0, colon);
            int.TryParse(cfg.Listen.Substring(colon + 1), out listenPort);
        }
        IPAddress bindIp = (hostStr == "0.0.0.0" || hostStr == "*") ? IPAddress.Any : IPAddress.Parse(hostStr);
        if (cfg.Direct && !IPAddress.IsLoopback(bindIp))
            throw new InvalidOperationException("Desktop mode requires a loopback listener.");

        TcpListener listener;
        try
        {
            listener = new TcpListener(bindIp, listenPort);
            listener.Start();
        }
        catch (Exception ex)
        {
            LogMsg("already running or port busy (" + ex.Message + "); exiting");
            return 0;
        }

        QwenGate gate = new QwenGate(cfg);
        if (cfg.Direct && Environment.UserInteractive)
        {
            try { Microsoft.Win32.SystemEvents.SessionEnding += gate.OnSessionEnding; }
            catch (Exception e) { LogMsg("Windows session events unavailable: " + e.Message); }
        }
        Thread watcher = new Thread(gate.WatchLoop);
        watcher.IsBackground = true;
        watcher.Start();

        while (true)
        {
            TcpClient c;
            try { c = listener.AcceptTcpClient(); }
            catch { continue; }
            ThreadPool.QueueUserWorkItem(gate.HandleClient, c);
        }
    }
}
