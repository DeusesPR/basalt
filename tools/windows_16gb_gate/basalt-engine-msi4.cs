// basalt-engine-msi4: high-speed, persistence-preserving adapter between qwen-gate and Basalt (MSI4).
// Improvements over basalt-engine-msi3:
//   1. Direct nvml.dll VRAM check (<1 ms) instead of spawning nvidia-smi.exe, plus respects --n-cpu-moe on shared-GPU reloads.
//   2. Launches Python's `serve.server --lazy` directly (skipping the redundant parent basalt.exe wrapper process) and keeps
//      the lightweight router warm at 0 MiB VRAM across unloads for ~5s warm reloads (0.0s Python/flag-probe startup tax).
//   3. Pipe-linked `--guard` buddy catches qwen-gate's TerminateProcess unload in <1 ms and posts graceful `POST /unload`
//      so Basalt executes `QUIT`, flushes active OpenCode conversations (stale=1) and ple_row_cache.bin to NVMe, and exits
//      cleanly freeing all 15.5 GiB VRAM.
//   4. Waits briefly on startup so qwen-gate's `tie()` attaches us to qwen-gate's Windows Job Object first; all children
//      inherit qwen-gate's Job Object and vanish automatically if qwen-gate stops or rolls back.
//   5. 50 ms health polling (down from 500 ms).
using System;
using System.Collections.Generic;
using System.Diagnostics;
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
                return int.Parse(o.Trim().Split('\n')[0].Trim());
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
        int code = HttpJson("GET", "http://127.0.0.1:" + port + "/health", null, 2000, out body);
        if (code != 200) return false;
        string compact = body.Replace(" ", "");
        modelLoaded = compact.Contains("\"loaded\":true");
        return true;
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

    static bool PidAlive(int pid)
    {
        if (pid <= 0) return false;
        try { Process p = Process.GetProcessById(pid); return !p.HasExited; }
        catch { return false; }
    }

    static void KillTree(int pid)
    {
        if (pid <= 0) return;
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
        // args: --guard <innerPort> <pipeHandle> <lazyPid> <logPath>
        int inner = int.Parse(args[1]);
        string pipeHandle = args[2];
        int lazyPid = int.Parse(args[3]);
        string logPath = args.Length > 4 ? args[4] : "";
        try
        {
            using (AnonymousPipeClientStream pipe = new AnonymousPipeClientStream(PipeDirection.In, pipeHandle))
            {
                while (pipe.ReadByte() != -1) { }
            }
        }
        catch { }

        // Parent basalt-engine-msi4 exited (e.g. qwen-gate unload). Trigger graceful POST /unload so Basalt flushes conversations + PLE cache!
        Stopwatch sw = Stopwatch.StartNew();
        string resp = "";
        int code = -1;
        for (int attempt = 0; attempt < 30; attempt++)
        {
            code = HttpJson("POST", "http://127.0.0.1:" + inner + "/unload", "{}", 120000, out resp);
            if (code == 200) break;
            if (code == 409) { Thread.Sleep(250); continue; } // active stream still tearing down
            break;
        }
        sw.Stop();
        if (code != 200 && PidAlive(lazyPid))
        {
            // Fallback safety: if router didn't respond 200 to /unload, kill the lazy router tree so VRAM is never stranded.
            KillTree(lazyPid);
        }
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
        string body;
        HttpJson("POST", "http://127.0.0.1:" + inner + "/unload", "{}", 60000, out body);
        string sf = StateFile(inner);
        if (File.Exists(sf))
        {
            try
            {
                string[] parts = File.ReadAllText(sf).Trim().Split('|');
                int pid;
                if (parts.Length > 0 && int.TryParse(parts[0], out pid)) KillTree(pid);
                File.Delete(sf);
            }
            catch { }
        }
        return 0;
    }

    static void Pump(Stream from, Stream to, TcpClient a, TcpClient b)
    {
        byte[] buf = new byte[65536];
        try { int n; while ((n = from.Read(buf, 0, buf.Length)) > 0) { to.Write(buf, 0, n); to.Flush(); } } catch { }
        try { a.Close(); } catch { }
        try { b.Close(); } catch { }
    }

    static void Forward(object o)
    {
        object[] st = (object[])o; TcpClient c = (TcpClient)st[0]; int target = (int)st[1];
        TcpClient s = new TcpClient();
        try { s.NoDelay = true; c.NoDelay = true; s.Connect(IPAddress.Loopback, target); }
        catch { try { c.Close(); } catch { } return; }
        NetworkStream cs = c.GetStream(), ss = s.GetStream();
        Thread t = new Thread(delegate() { Pump(cs, ss, c, s); }); t.IsBackground = true; t.Start();
        Pump(ss, cs, c, s);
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

        // Give qwen-gate.exe's `tie(cmd.Process.Pid)` (called right after cmd.Start()) time to attach us to its Job Object
        // before we spawn any child processes, so all children automatically belong to qwen-gate's lifetime Job Object.
        Thread.Sleep(30);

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
        {
            logDir = Directory.Exists(@"C:\LocalAI\logs") ? @"C:\LocalAI\logs" : Path.GetTempPath();
        }
        int inner = port + 1;

        // Dynamic GPU coexistence:
        // When >= 13,800 MiB is free and qwen-gate requested 0 CPU layers, keep --vram-reserve-mib 1000 (100% GPU residency, 0 pinned complement).
        // When another GPU program holds >= ~2.2 GiB (or qwen-gate requested --n-cpu-moe N on a ceiling reload), raise --vram-reserve-mib
        // so both programs coexist safely without spilling into WDDM shared system RAM.
        int ri = rest.IndexOf("--vram-reserve-mib");
        if (ri >= 0 && ri + 1 < rest.Count)
        {
            int want = int.Parse(rest[ri + 1]);
            int free = FreeVramMiB();
            int adj = want;
            if (free > 0 && free < 13800)
                adj = Math.Max(2500, want > 2500 ? Math.Min(want, free - 8700) : 2500);
            if (cpuMoeLayers > 0)
            {
                int fromLayers = 1000 + cpuMoeLayers * 210;
                if (free > 0) fromLayers = Math.Min(fromLayers, Math.Max(2500, free - 5200));
                adj = Math.Max(adj, Math.Min(8400, fromLayers));
            }
            if (adj != want)
            {
                Log("card has " + free + " MiB free (cpu_moe=" + cpuMoeLayers + "): keep-free " + want + " -> " + adj + " MiB");
                rest[ri + 1] = adj.ToString();
            }
        }

        // Dynamic RAM coexistence:
        // Basalt's FileExpertSource requires ~8.5 GiB of reserve + driver page-tracking overhead above the pinned budget.
        // - When >= 13.5 GiB RAM is free, pin 4..8 GiB of cold experts in DDR5 RAM (215-376 tok/s, zero SSD reads, >= 4 GiB left free).
        // - When < 13.5 GiB RAM is free (e.g. WSL / Rust / IDE builds active), switch to buffered --mmap-experts --prefill auto:16384
        //   (0 MiB locked RAM, ~82-94 tok/s via Windows file cache, avoiding unbuffered 0-GiB complement fallback).
        int rbi = rest.IndexOf("--resident-budget-gib");
        if (rbi >= 0 && rbi + 1 < rest.Count)
        {
            int wantGib;
            int freeRam = FreeRamMiB();
            if (freeRam > 0 && int.TryParse(rest[rbi + 1], out wantGib))
            {
                if (freeRam < 13500)
                {
                    Log("PC has " + freeRam + " MiB free RAM: switching --resident-budget-gib " + wantGib + " -> --mmap-experts --prefill auto:16384 (0 locked RAM)");
                    rest.RemoveAt(rbi + 1);
                    rest.RemoveAt(rbi);
                    if (!rest.Contains("--mmap-experts")) rest.Add("--mmap-experts");
                    if (!rest.Contains("--prefill")) { rest.Add("--prefill"); rest.Add("auto:16384"); }
                    int rri = rest.IndexOf("--ram-reserve-mib");
                    if (rri >= 0 && rri + 1 < rest.Count)
                    {
                        int curRes;
                        if (int.TryParse(rest[rri + 1], out curRes) && curRes > 1536) rest[rri + 1] = "1536";
                    }
                }
                else
                {
                    int fitGib = Math.Max(4, (freeRam - 8800) / 1024);
                    if (fitGib < wantGib)
                    {
                        Log("PC has " + freeRam + " MiB free RAM: scaling --resident-budget-gib " + wantGib + " -> " + fitGib + " GiB");
                        rest[rbi + 1] = fitGib.ToString();
                    }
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
        int lazyPid = -1;
        string oldSig = "";
        if (File.Exists(sf))
        {
            try
            {
                string[] parts = File.ReadAllText(sf).Trim().Split('|');
                if (parts.Length >= 2) { int.TryParse(parts[0], out lazyPid); oldSig = parts[1]; }
            }
            catch { }
        }

        bool alreadyLoaded = false;
        bool reuseRouter = (lazyPid > 0 && PidAlive(lazyPid) && oldSig == cfgSig && RouterUp(inner, out alreadyLoaded));

        if (!reuseRouter)
        {
            if (lazyPid > 0 && PidAlive(lazyPid))
            {
                Log("restarting lazy router on port " + inner + " (VRAM share config changed)");
                string tmp;
                HttpJson("POST", "http://127.0.0.1:" + inner + "/unload", "{}", 30000, out tmp);
                KillTree(lazyPid);
                Thread.Sleep(300);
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

            Stopwatch rsw = Stopwatch.StartNew();
            bool up = false;
            while (rsw.ElapsedMilliseconds < 45000 && !rp.HasExited)
            {
                if (RouterUp(inner, out alreadyLoaded)) { up = true; break; }
                Thread.Sleep(50);
            }
            if (!up)
            {
                Log("lazy router failed to start on port " + inner);
                KillTree(lazyPid);
                return 1;
            }
            try { File.WriteAllText(sf, lazyPid + "|" + cfgSig); } catch { }
            Log("lazy router ready in " + rsw.ElapsedMilliseconds + " ms");
        }
        else
        {
            Log("reusing warm lazy router pid=" + lazyPid + " on port " + inner);
        }

        // Start pipe-watched guard buddy so qwen-gate's TerminateProcess triggers graceful POST /unload
        AnonymousPipeServerStream guardPipe = new AnonymousPipeServerStream(PipeDirection.Out, HandleInheritability.Inheritable);
        string selfExe = Process.GetCurrentProcess().MainModule.FileName;
        string guardLog = Path.Combine(logDir, "msi4-guard.log");
        ProcessStartInfo gpsi = new ProcessStartInfo(selfExe,
            "--guard " + inner + " " + guardPipe.GetClientHandleAsString() + " " + lazyPid + " \"" + guardLog + "\"");
        gpsi.WorkingDirectory = Path.GetDirectoryName(selfExe);
        gpsi.UseShellExecute = false;
        gpsi.CreateNoWindow = true;
        Process.Start(gpsi);
        guardPipe.DisposeLocalCopyOfClientHandle();

        // Trigger POST /load (with 1 retry on transient failure)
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

        // Keep running until qwen-gate stops us, or if the backend model/router unexpectedly dies.
        while (PidAlive(lazyPid))
        {
            Thread.Sleep(1000);
            bool stillLoaded;
            if (!RouterUp(inner, out stillLoaded) || !stillLoaded)
            {
                Log("backend engine stopped unexpectedly; exiting wrapper");
                guardPipe.Close();
                return 1;
            }
        }
        Log("lazy router exited; exiting wrapper");
        guardPipe.Close();
        return 1;
    }
}
