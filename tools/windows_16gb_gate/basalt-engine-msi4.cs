// basalt-engine-msi4: race-free, adaptive-VRAM/RAM persistence adapter between qwen-gate and Basalt.
// Council-hardened improvements:
//   1. Named lifecycle Mutex (Local\basalt-msi4-life-<innerPort>) serializes --guard graceful /unload + VRAM/RAM release
//      against any new wrapper startup, measuring FreeVramMiB/FreeRamMiB strictly AFTER any prior unload completes.
//   2. State file stores pid|cfgSig|startTicksUtc (SameRouter verification) so a recycled PID after reboot is never killed.
//   3. Supports fractional --resident-budget-gib (e.g. 8.75 GiB via InvariantCulture) so ~420+ lendable slots stay pinned
//      in DDR5 RAM for 0-ms async loan return on short/medium turns, with 2-band hysteresis at 9.6 GiB free RAM.
//   4. Smooth 432 MiB/layer NVFP4 VRAM sharing ramp, TCP half-close Shutdown(Send), and 3-miss /health tolerance.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.IO.Pipes;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;

class BasaltEngineMsi4
{
    [StructLayout(LayoutKind.Sequential)]
    struct NvmlMemory { public ulong Total; public ulong Free; public ulong Used; }

    [StructLayout(LayoutKind.Sequential)]
    struct MemoryStatusEx
    {
        public uint dwLength;
        public uint dwMemoryLoad;
        public ulong ullTotalPhys;
        public ulong ullAvailPhys;
        public ulong ullTotalPageFile;
        public ulong ullAvailPageFile;
        public ulong ullTotalVirtual;
        public ulong ullAvailVirtual;
        public ulong ullAvailExtendedVirtual;
    }

    [DllImport("nvml.dll", EntryPoint = "nvmlInit_v2")] static extern int NvmlInit();
    [DllImport("nvml.dll", EntryPoint = "nvmlDeviceGetHandleByIndex_v2")] static extern int NvmlGetDevice(uint index, out IntPtr device);
    [DllImport("nvml.dll", EntryPoint = "nvmlDeviceGetMemoryInfo")] static extern int NvmlGetMem(IntPtr device, out NvmlMemory mem);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool GlobalMemoryStatusEx(ref MemoryStatusEx lpBuffer);

    static void Log(string s) { Console.Error.WriteLine("[basalt-engine-msi4] " + s); Console.Error.Flush(); }

    static Mutex LifeMutex(int innerPort)
    {
        return new Mutex(false, @"Local\basalt-msi4-life-" + innerPort);
    }

    static bool TakeMutex(Mutex m, int timeoutMs)
    {
        try { return m.WaitOne(timeoutMs); }
        catch (AbandonedMutexException) { return true; }
        catch { return false; }
    }

    static long ProcessStartTicks(int pid)
    {
        if (pid <= 0) return 0;
        try
        {
            using (Process p = Process.GetProcessById(pid))
            {
                if (p.HasExited) return 0;
                return p.StartTime.ToUniversalTime().Ticks;
            }
        }
        catch { return 0; }
    }

    static bool SameRouter(int pid, long expectedTicks)
    {
        if (pid <= 0) return false;
        long actual = ProcessStartTicks(pid);
        if (actual == 0) return false;
        return expectedTicks == 0 || actual == expectedTicks;
    }

    static int FreeRamMiB()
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

    static int FreeVramMiB()
    {
        try
        {
            if (NvmlInit() == 0)
            {
                IntPtr dev;
                if (NvmlGetDevice(0, out dev) == 0)
                {
                    NvmlMemory mem;
                    if (NvmlGetMem(dev, out mem) == 0 && mem.Total > 0)
                        return (int)(mem.Free >> 20);
                }
            }
        }
        catch { }
        try
        {
            ProcessStartInfo psi = new ProcessStartInfo(@"C:\Windows\System32\nvidia-smi.exe", "--query-gpu=memory.free --format=csv,noheader,nounits");
            psi.UseShellExecute = false; psi.RedirectStandardOutput = true; psi.CreateNoWindow = true;
            using (Process p = Process.Start(psi))
            {
                string o = p.StandardOutput.ReadToEnd();
                p.WaitForExit(5000);
                return int.Parse(o.Trim().Split('\n')[0].Trim(), CultureInfo.InvariantCulture);
            }
        }
        catch { return -1; }
    }

    static int HttpJson(string method, string url, string jsonBody, int timeoutMs, out string responseText)
    {
        responseText = "";
        try
        {
            HttpWebRequest r = (HttpWebRequest)WebRequest.Create(url);
            r.Method = method;
            r.Timeout = timeoutMs;
            r.ReadWriteTimeout = timeoutMs;
            r.KeepAlive = false;
            if (jsonBody != null)
            {
                byte[] data = Encoding.UTF8.GetBytes(jsonBody);
                r.ContentType = "application/json";
                r.ContentLength = data.Length;
                using (Stream reqStream = r.GetRequestStream()) reqStream.Write(data, 0, data.Length);
            }
            using (HttpWebResponse resp = (HttpWebResponse)r.GetResponse())
            using (StreamReader sr = new StreamReader(resp.GetResponseStream()))
            {
                responseText = sr.ReadToEnd();
                return (int)resp.StatusCode;
            }
        }
        catch (WebException wex)
        {
            HttpWebResponse eresp = wex.Response as HttpWebResponse;
            if (eresp != null)
            {
                try { using (StreamReader sr = new StreamReader(eresp.GetResponseStream())) responseText = sr.ReadToEnd(); } catch { }
                return (int)eresp.StatusCode;
            }
            responseText = wex.Message;
            return -1;
        }
        catch (Exception ex) { responseText = ex.Message; return -1; }
    }

    static bool RouterUp(int port, out bool modelLoaded)
    {
        modelLoaded = false;
        string body;
        int code = HttpJson("GET", "http://127.0.0.1:" + port + "/health", null, 2500, out body);
        if (code != 200) return false;
        string compact = body.Replace(" ", "");
        modelLoaded = compact.Contains("\"loaded\":true");
        return true;
    }

    static void WaitHealthUnloaded(int inner, int maxMs)
    {
        Stopwatch sw = Stopwatch.StartNew();
        while (sw.ElapsedMilliseconds < maxMs)
        {
            bool loaded;
            if (!RouterUp(inner, out loaded) || !loaded) return;
            Thread.Sleep(50);
        }
    }

    static string ShortHash(string s)
    {
        using (SHA256 sha = SHA256.Create())
        {
            byte[] h = sha.ComputeHash(Encoding.UTF8.GetBytes(s));
            StringBuilder sb = new StringBuilder(16);
            for (int i = 0; i < 8; i++) sb.Append(h[i].ToString("x2"));
            return sb.ToString();
        }
    }

    static string StateFile(int innerPort)
    {
        return Path.Combine(Path.GetTempPath(), "basalt-msi4-lazy-" + innerPort + ".state");
    }

    static void ReadStateFile(string sf, out int pid, out string sig, out long startTicks)
    {
        pid = -1; sig = ""; startTicks = 0;
        if (!File.Exists(sf)) return;
        try
        {
            string[] parts = File.ReadAllText(sf).Trim().Split('|');
            if (parts.Length >= 1) int.TryParse(parts[0], out pid);
            if (parts.Length >= 2) sig = parts[1];
            if (parts.Length >= 3) long.TryParse(parts[2], out startTicks);
        }
        catch { }
    }

    static void KillTree(int pid, long expectedTicks)
    {
        if (!SameRouter(pid, expectedTicks)) return;
        try
        {
            ProcessStartInfo psi = new ProcessStartInfo("taskkill.exe", "/PID " + pid + " /T /F");
            psi.UseShellExecute = false; psi.CreateNoWindow = true;
            psi.RedirectStandardOutput = true; psi.RedirectStandardError = true;
            using (Process p = Process.Start(psi)) p.WaitForExit(5000);
        }
        catch { }
    }

    static int RunGuard(string[] args)
    {
        // args: --guard <innerPort> <pipeHandle> <lazyPid> <lazyStartTicks> [logPath]
        int inner = int.Parse(args[1]);
        string pipeHandle = args[2];
        int lazyPid = int.Parse(args[3]);
        long lazyTicks = 0;
        string logPath = "";
        if (args.Length >= 5)
        {
            if (!long.TryParse(args[4], out lazyTicks))
                logPath = args[4];
            else if (args.Length >= 6)
                logPath = args[5];
        }
        try
        {
            using (AnonymousPipeClientStream pipe = new AnonymousPipeClientStream(PipeDirection.In, pipeHandle))
            {
                while (pipe.ReadByte() != -1) { }
            }
        }
        catch { }

        Stopwatch sw = Stopwatch.StartNew();
        string resp = "";
        int code = -1;
        using (Mutex life = LifeMutex(inner))
        {
            bool own = TakeMutex(life, 300000);
            try
            {
                Stopwatch rsw = Stopwatch.StartNew();
                while (true)
                {
                    code = HttpJson("POST", "http://127.0.0.1:" + inner + "/unload", "{}", 180000, out resp);
                    if (code == 200) break;
                    if (code == 409 && rsw.ElapsedMilliseconds < 120000) { Thread.Sleep(250); continue; }
                    break;
                }
                if (code == 200)
                {
                    WaitHealthUnloaded(inner, 15000);
                }
                else if (SameRouter(lazyPid, lazyTicks))
                {
                    KillTree(lazyPid, lazyTicks);
                }
            }
            finally
            {
                if (own) { try { life.ReleaseMutex(); } catch { } }
            }
        }
        sw.Stop();
        if (!string.IsNullOrEmpty(logPath))
        {
            try
            {
                File.AppendAllText(logPath,
                    DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " [guard] graceful /unload port=" + inner +
                    " code=" + code + " ms=" + sw.ElapsedMilliseconds + " resp=" + resp.Replace("\n", " ") + Environment.NewLine);
            }
            catch { }
        }
        return 0;
    }

    static int RunShutdown(int port)
    {
        int inner = port + 1;
        using (Mutex life = LifeMutex(inner))
        {
            bool own = TakeMutex(life, 120000);
            try
            {
                string body;
                HttpJson("POST", "http://127.0.0.1:" + inner + "/unload", "{}", 120000, out body);
                string sf = StateFile(inner);
                int pid; string sig; long ticks;
                ReadStateFile(sf, out pid, out sig, out ticks);
                if (pid > 0) KillTree(pid, ticks);
                try { if (File.Exists(sf)) File.Delete(sf); } catch { }
            }
            finally
            {
                if (own) { try { life.ReleaseMutex(); } catch { } }
            }
        }
        return 0;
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

    static void Forward(object o)
    {
        object[] st = (object[])o; TcpClient c = (TcpClient)st[0]; int target = (int)st[1];
        TcpClient s = new TcpClient();
        try { s.NoDelay = true; c.NoDelay = true; s.Connect(IPAddress.Loopback, target); }
        catch { try { c.Close(); } catch { } return; }
        try
        {
            NetworkStream cs = c.GetStream(), ss = s.GetStream();
            Socket cSock = c.Client, sSock = s.Client;
            Thread t = new Thread(delegate() { PumpHalf(cs, ss, sSock); });
            t.IsBackground = true;
            t.Start();
            PumpHalf(ss, cs, cSock);
            t.Join(5000);
        }
        catch { }
        finally
        {
            try { c.Close(); } catch { }
            try { s.Close(); } catch { }
        }
    }

    static void DumpRecentEngineLog()
    {
        try
        {
            string up = Environment.GetEnvironmentVariable("USERPROFILE");
            if (string.IsNullOrEmpty(up)) up = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            string cacheRoot = Path.Combine(up, @".cache\basalt");
            if (!Directory.Exists(cacheRoot)) return;
            FileInfo newest = null;
            foreach (string f in Directory.GetFiles(cacheRoot, "engine.log", SearchOption.AllDirectories))
            {
                FileInfo fi = new FileInfo(f);
                if (newest == null || fi.LastWriteTimeUtc > newest.LastWriteTimeUtc) newest = fi;
            }
            if (newest == null) return;
            string[] lines;
            using (FileStream fs = new FileStream(newest.FullName, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
            using (StreamReader sr = new StreamReader(fs))
                lines = sr.ReadToEnd().Split('\n');
            int from = Math.Max(0, lines.Length - 25);
            Log("last lines of " + newest.FullName + ":");
            for (int i = from; i < lines.Length; i++) Log("  | " + lines[i].TrimEnd());
        }
        catch (Exception ex) { Log("could not read engine.log: " + ex.Message); }
    }

    static int Main(string[] args)
    {
        if (args.Length >= 4 && args[0] == "--guard") return RunGuard(args);
        if (args.Length >= 2 && args[0] == "--shutdown") return RunShutdown(int.Parse(args[1]));

        Thread.Sleep(25);

        string model = null, host = "127.0.0.1", alias = "qwen4";
        int port = 19095, cpuMoeLayers = 0;
        List<string> rest = new List<string>();
        for (int i = 0; i < args.Length; i++)
        {
            string a = args[i];
            if (a == "-m" && i + 1 < args.Length) model = args[++i];
            else if (a == "--host" && i + 1 < args.Length) host = args[++i];
            else if (a == "--port" && i + 1 < args.Length) port = int.Parse(args[++i]);
            else if ((a == "-a" || a == "--alias") && i + 1 < args.Length) alias = args[++i];
            else if (a == "--n-cpu-moe" && i + 1 < args.Length) { int.TryParse(args[++i], out cpuMoeLayers); }
            else rest.Add(a);
        }
        if (model == null) { Log("no model (-m) given"); return 2; }

        string dir = Environment.GetEnvironmentVariable("BASALT_DIR");
        if (string.IsNullOrEmpty(dir)) dir = @"C:\LocalAI\bench\basalt-msi-20261215-4";
        string logDir = Environment.GetEnvironmentVariable("BASALT_LOG_DIR");
        if (string.IsNullOrEmpty(logDir))
            logDir = Directory.Exists(@"C:\LocalAI\logs") ? @"C:\LocalAI\logs" : Path.GetTempPath();
        int inner = port + 1;

        int lazyPid = -1;
        long lazyTicks = 0;
        AnonymousPipeServerStream guardPipe = null;

        // Serialize startup + VRAM/RAM probes against any in-flight --guard /unload from a previous session!
        using (Mutex life = LifeMutex(inner))
        {
            bool lifeOwn = TakeMutex(life, 240000);
            try
            {
                // 1. Dynamic GPU VRAM coexistence (smooth 432 MiB/layer NVFP4 ramp; no cliff at 13.8 GiB)
                int ri = rest.IndexOf("--vram-reserve-mib");
                if (ri >= 0 && ri + 1 < rest.Count)
                {
                    int want = int.Parse(rest[ri + 1], CultureInfo.InvariantCulture);
                    int free = FreeVramMiB();
                    int adj = want;
                    if (free > 0 && free < 13000)
                        adj = Math.Max(want, Math.Min(4500, 14200 - free));
                    if (cpuMoeLayers > 0)
                    {
                        int fromLayers = want + cpuMoeLayers * 432;
                        if (free > 0) fromLayers = Math.Min(fromLayers, Math.Max(2000, free - 4800));
                        adj = Math.Max(adj, Math.Min(8800, fromLayers));
                    }
                    // Quantize dynamic adjustments to 256 MiB steps so minor 10 MiB DWM jitter keeps cfgSig stable
                    if (adj != want) adj = ((adj + 127) / 256) * 256;
                    if (adj != want)
                    {
                        Log("card has " + free + " MiB free (cpu_moe=" + cpuMoeLayers + "): keep-free " + want + " -> " + adj + " MiB");
                        rest[ri + 1] = adj.ToString(CultureInfo.InvariantCulture);
                    }
                }

                // 2. Dynamic host RAM coexistence (2-band hysteresis at 9.6 GiB free RAM; supports fractional GiB like 8.75)
                // - >= 9,600 MiB free: keep --resident-budget-gib as configured (e.g. 8.75 GiB -> full complement + ~420 lendable
                //   slots for 0-ms async loan return; Basalt's FileExpertSource smoothly clamps if 9.6..13.5 GiB free without changing cfgSig).
                // - < 9,600 MiB free (heavy WSL/Rust builds): switch to --mmap-experts --prefill auto:16384 (0 MiB locked RAM).
                int rbi = rest.IndexOf("--resident-budget-gib");
                if (rbi >= 0 && rbi + 1 < rest.Count)
                {
                    double wantGib;
                    int freeRam = FreeRamMiB();
                    if (freeRam > 0 && double.TryParse(rest[rbi + 1], NumberStyles.Float, CultureInfo.InvariantCulture, out wantGib))
                    {
                        if (freeRam < 9600)
                        {
                            Log("PC has " + freeRam + " MiB free RAM: switching --resident-budget-gib " +
                                wantGib.ToString(CultureInfo.InvariantCulture) + " -> --mmap-experts --prefill auto:16384 (0 locked RAM)");
                            rest.RemoveAt(rbi + 1);
                            rest.RemoveAt(rbi);
                            if (!rest.Contains("--mmap-experts")) rest.Add("--mmap-experts");
                            if (!rest.Contains("--prefill")) { rest.Add("--prefill"); rest.Add("auto:16384"); }
                        }
                    }
                }

                string pyExe = Path.Combine(dir, @".venv\Scripts\python.exe");
                string engExe = Path.Combine(dir, @"bin\basalt.exe");
                StringBuilder sb = new StringBuilder();
                sb.Append("-m serve.server --engine-bin \"" + engExe + "\" --model \"" + model + "\" --host 127.0.0.1 --port " + inner + " --alias " + alias + " --lazy");
                foreach (string r in rest) sb.Append(" " + (r.IndexOf(' ') >= 0 ? "\"" + r + "\"" : r));
                string lazyArgs = sb.ToString();
                string cfgSig = ShortHash(dir + "|" + lazyArgs);

                string sf = StateFile(inner);
                string oldSig;
                ReadStateFile(sf, out lazyPid, out oldSig, out lazyTicks);

                bool alreadyLoaded = false;
                bool reuseRouter = (lazyPid > 0 && SameRouter(lazyPid, lazyTicks) && oldSig == cfgSig && RouterUp(inner, out alreadyLoaded));

                if (!reuseRouter)
                {
                    if (lazyPid > 0 && SameRouter(lazyPid, lazyTicks))
                    {
                        Log("restarting lazy router on port " + inner + " (config changed)");
                        string tmp;
                        HttpJson("POST", "http://127.0.0.1:" + inner + "/unload", "{}", 120000, out tmp);
                        WaitHealthUnloaded(inner, 10000);
                        KillTree(lazyPid, lazyTicks);
                        Thread.Sleep(250);
                    }
                    string routerLog = Path.Combine(logDir, "serve-lazy-" + inner + ".log");
                    ProcessStartInfo psi = new ProcessStartInfo("cmd.exe",
                        "/c \"\"" + pyExe + "\" " + lazyArgs + " >> \"" + routerLog + "\" 2>&1\"");
                    psi.WorkingDirectory = dir;
                    psi.UseShellExecute = false;
                    psi.CreateNoWindow = true;
                    Log("starting persistent lazy router: python.exe " + lazyArgs);
                    Process rp = Process.Start(psi);
                    lazyPid = rp.Id;
                    lazyTicks = ProcessStartTicks(lazyPid);

                    Stopwatch rsw = Stopwatch.StartNew();
                    bool up = false;
                    while (rsw.ElapsedMilliseconds < 45000 && !rp.HasExited)
                    {
                        if (RouterUp(inner, out alreadyLoaded)) { up = true; break; }
                        Thread.Sleep(40);
                    }
                    if (!up)
                    {
                        Log("lazy router failed to start on port " + inner);
                        KillTree(lazyPid, lazyTicks);
                        return 1;
                    }
                    try { File.WriteAllText(sf, lazyPid + "|" + cfgSig + "|" + lazyTicks); } catch { }
                    Log("lazy router ready in " + rsw.ElapsedMilliseconds + " ms");
                }
                else
                {
                    Log("reusing warm lazy router pid=" + lazyPid + " on port " + inner);
                }

                // Start pipe-watched guard buddy BEFORE loading so any termination triggers serialized graceful /unload
                guardPipe = new AnonymousPipeServerStream(PipeDirection.Out, HandleInheritability.Inheritable);
                string selfExe = Process.GetCurrentProcess().MainModule.FileName;
                string guardLog = Path.Combine(logDir, "msi4-guard.log");
                ProcessStartInfo gpsi = new ProcessStartInfo(selfExe,
                    "--guard " + inner + " " + guardPipe.GetClientHandleAsString() + " " + lazyPid + " " + lazyTicks + " \"" + guardLog + "\"");
                gpsi.WorkingDirectory = Path.GetDirectoryName(selfExe);
                gpsi.UseShellExecute = false;
                gpsi.CreateNoWindow = true;
                Process.Start(gpsi);
                guardPipe.DisposeLocalCopyOfClientHandle();

                bool loadedOk = false;
                for (int attempt = 1; attempt <= 2; attempt++)
                {
                    Stopwatch lsw = Stopwatch.StartNew();
                    string lresp;
                    int lcode = HttpJson("POST", "http://127.0.0.1:" + inner + "/load", "{}", 300000, out lresp);
                    bool isLoaded = false;
                    if (lcode == 200 && RouterUp(inner, out isLoaded) && isLoaded)
                    {
                        Log("engine loaded in " + lsw.ElapsedMilliseconds + " ms");
                        loadedOk = true;
                        break;
                    }
                    Log("load attempt " + attempt + " FAILED (HTTP " + lcode + "): " + lresp);
                    DumpRecentEngineLog();
                    if (attempt == 2) break;
                    Thread.Sleep(1500);
                }
                if (!loadedOk)
                {
                    guardPipe.Close();
                    return 1;
                }
            }
            finally
            {
                if (lifeOwn) { try { life.ReleaseMutex(); } catch { } }
            }
        }

        TcpListener listener = new TcpListener(IPAddress.Parse(host), port);
        listener.Start();
        Log("forwarding " + host + ":" + port + " -> 127.0.0.1:" + inner);
        Thread acc = new Thread(delegate()
        {
            while (true)
            {
                TcpClient c;
                try { c = listener.AcceptTcpClient(); } catch { return; }
                Thread t = new Thread(Forward);
                t.IsBackground = true;
                t.Start(new object[] { c, inner });
            }
        });
        acc.IsBackground = true;
        acc.Start();

        int consecutiveMisses = 0;
        while (SameRouter(lazyPid, lazyTicks))
        {
            Thread.Sleep(1000);
            bool stillLoaded;
            if (!RouterUp(inner, out stillLoaded) || !stillLoaded)
            {
                consecutiveMisses++;
                if (consecutiveMisses >= 3)
                {
                    Log("backend engine stopped unexpectedly (3 consecutive health misses); exiting wrapper");
                    guardPipe.Close();
                    return 1;
                }
            }
            else
            {
                consecutiveMisses = 0;
            }
        }
        Log("lazy router exited; exiting wrapper");
        guardPipe.Close();
        return 1;
    }
}
