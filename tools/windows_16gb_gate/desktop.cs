// Native Windows desktop lifecycle for the gate. Run one lazy Basalt router in a private Job.
// The gate keeps HTTP metadata available while the model is loading, parking or flushing the disk cache.
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

partial class QwenGate
{
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct StartupInfo
    {
        public int cb;
        public IntPtr reserved, desktop, title;
        public int x, y, width, height, cx, cy, fill, flags;
        public short show, cbReserved;
        public IntPtr reservedBytes, input, output, error;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct ProcessInfo { public IntPtr process, thread; public int pid, tid; }
    [StructLayout(LayoutKind.Sequential)]
    struct Accounting
    {
        public long user, kernel, periodUser, periodKernel;
        public uint faults, total, active, terminated;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CreateProcess(string application, StringBuilder command, IntPtr processAttr, IntPtr threadAttr,
        bool inherit, uint flags, IntPtr env, string cwd, ref StartupInfo start, out ProcessInfo pi);
    [DllImport("kernel32.dll", SetLastError = true)] static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool TerminateProcess(IntPtr process, uint code);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool TerminateJobObject(IntPtr job, uint code);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool QueryInformationJobObject(IntPtr job, int type, out Accounting accounting, int bytes, IntPtr read);

    // Only the lifecycle owner touches the job. Status requests use mu, never wait for GPU work.
    readonly object desktopLock = new object();
    IntPtr desktopJob;
    string desktopMode = "off";
    bool desktopParked;
    bool parkFailed;
    int parkedUsed;
    DateTime retryUnload;
    int lowVramTicks;
    DateTime nextHealth;
    static Win32Exception WinError() { return new Win32Exception(Marshal.GetLastWin32Error()); }

    // Match the generation and tokenizer endpoints of serve/handler.py. Keep lifecycle operations local.
    static bool DesktopInference(string path)
    {
        switch (path)
        {
            case "/v1/chat/completions": case "/v1/completions": case "/v1/messages":
            case "/v1/messages/count_tokens": case "/v1/responses":
            case "/v1/v1/messages": case "/v1/v1/messages/count_tokens":
            case "/tokenize": case "/detokenize": case "/api/v1/generate":
            case "/api/extra/generate/stream": case "/api/extra/tokencount": return true;
            default: return false;
        }
    }

    static string QuotePath(string path)
    {
        if (path.IndexOf('"') >= 0) throw new InvalidDataException("Unexpected quote in a path or alias");
        return "\"" + path + "\"";
    }

    bool RouterPortFree()
    {
        TcpListener check = new TcpListener(IPAddress.Loopback, cfg.EnginePort);
        check.ExclusiveAddressUse = true;
        try { check.Start(); return true; }
        catch (SocketException) { return false; }
        finally { check.Stop(); }
    }

    void StartRouter(string extra)
    {
        // Never send a load/unload to a listener that was already using the private port.
        if (!RouterPortFree()) throw new IOException("The private Basalt port is already in use");
        string python = Path.Combine(cfg.BasaltDir, @".venv\Scripts\python.exe");
        if (!File.Exists(python) || !File.Exists(cfg.Engine) || !File.Exists(cfg.Model))
            throw new FileNotFoundException("Check basalt_dir, engine and model in qwen-gate.cfg");
        string cmd = QuotePath(python) + " -u -m serve.server --lazy --host 127.0.0.1 --port " + cfg.EnginePort
            + " --engine-bin " + QuotePath(cfg.Engine) + " --model " + QuotePath(cfg.Model)
            + " --alias " + QuotePath(cfg.Alias) + " " + cfg.Args + " " + extra;
        desktopJob = CreateJobObject(IntPtr.Zero, null);
        if (desktopJob == IntPtr.Zero) throw WinError();
        JobObjectExtendedLimitInformation limits = new JobObjectExtendedLimitInformation();
        limits.BasicLimitInformation.LimitFlags = 0x2000; // KILL_ON_JOB_CLOSE
        if (!SetInformationJobObject(desktopJob, 9, ref limits, (uint)Marshal.SizeOf(limits))) throw WinError();

        string path = Path.Combine(cfg.LogDir, "desktop-server.log");
        if (File.Exists(path) && new FileInfo(path).Length > 4 * 1024 * 1024)
        {
            File.Copy(path, path + ".previous", true);
            File.WriteAllBytes(path, new byte[0]);
        }
        using (FileStream log = new FileStream(path, FileMode.Append, FileAccess.Write,
                                               FileShare.ReadWrite | FileShare.Inheritable))
        {
            StartupInfo startup = new StartupInfo();
            startup.cb = Marshal.SizeOf(startup);
            startup.flags = 0x100; // STARTF_USESTDHANDLES
            startup.output = startup.error = log.SafeFileHandle.DangerousGetHandle();
            ProcessInfo pi;
            // The venv launcher can start its own interpreter immediately. Attach the whole
            // tree before the first instruction, so a gate exit cannot leave CUDA running.
            const uint suspended = 4, noWindow = 0x08000000, belowNormal = 0x4000;
            if (!CreateProcess(python, new StringBuilder(cmd), IntPtr.Zero, IntPtr.Zero, true,
                               suspended | noWindow | belowNormal, IntPtr.Zero, cfg.BasaltDir, ref startup, out pi))
                throw WinError();
            try
            {
                if (!AssignProcessToJobObject(desktopJob, pi.process) || ResumeThread(pi.thread) == uint.MaxValue)
                {
                    Win32Exception error = WinError();
                    TerminateProcess(pi.process, 1);
                    throw error;
                }
            }
            finally { CloseHandle(pi.thread); CloseHandle(pi.process); }
        }
    }

    bool RouterAlive()
    {
        if (desktopJob == IntPtr.Zero) return false;
        Accounting info;
        if (!QueryInformationJobObject(desktopJob, 1, out info, Marshal.SizeOf(typeof(Accounting)), IntPtr.Zero))
            throw WinError();
        return info.active != 0;
    }

    void ReleaseRouter()
    {
        if (desktopJob == IntPtr.Zero) return;
        // Called only after a confirmed unload, a dead server, or a failed start.
        if (RouterAlive() && !TerminateJobObject(desktopJob, 0)) throw WinError();
        Stopwatch wait = Stopwatch.StartNew();
        // Job accounting can reach zero before Winsock finishes releasing the listener.
        // Prove that the next launch can bind before admitting another client.
        while (RouterAlive() || !RouterPortFree())
        {
            if (wait.Elapsed.TotalSeconds > 20)
                throw new TimeoutException("Windows has not finished releasing the local server");
            Thread.Sleep(40);
        }
        CloseHandle(desktopJob);
        desktopJob = IntPtr.Zero;
        lock (mu)
        {
            state = desktopMode = "off";
            desktopParked = false;
            usedLoaded = 0;
            parkedUsed = 0;
            retryUnload = DateTime.MinValue;
            since = DateTime.Now;
        }
    }

    static bool Reports(string health, bool loaded)
    {
        return health.Replace(" ", "").Contains(loaded ? "\"loaded\":true" : "\"loaded\":false");
    }

    string DesktopPost(string path, string json, int seconds)
    {
        HttpWebRequest r = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + cfg.EnginePort + path);
        r.Proxy = null;
        r.Method = "POST";
        r.Timeout = r.ReadWriteTimeout = Math.Max(1, seconds) * 1000;
        r.KeepAlive = false;
        r.ContentType = "application/json";
        byte[] data = Encoding.UTF8.GetBytes(json);
        r.ContentLength = data.Length;
        using (Stream s = r.GetRequestStream()) s.Write(data, 0, data.Length);
        try
        {
            using (WebResponse resp = r.GetResponse())
            using (StreamReader sr = new StreamReader(resp.GetResponseStream())) return sr.ReadToEnd();
        }
        catch (WebException e)
        {
            if (e.Response == null) throw;
            using (WebResponse resp = e.Response)
            using (StreamReader sr = new StreamReader(resp.GetResponseStream()))
            {
                string desc = sr.ReadToEnd();
                throw new IOException(path + " refused: " + desc.Substring(0, Math.Min(desc.Length, 350)), e);
            }
        }
    }

    void DesktopState(string next, string note)
    {
        lock (mu) { state = next; since = DateTime.Now; SetReason(note); }
    }

    // Keep the server's own 300-second QUIT window. A health timeout does not confirm
    // anything. In that case the gate stays in "stopping" and the watcher checks again.
    void DrainDesktop(string why)
    {
        DesktopState("stopping", "saving Qwen4 before unload: " + why);
        if (RouterAlive())
        {
            // One QUIT at a time. After a dropped response, poll health until the save is confirmed.
            if (DateTime.UtcNow >= retryUnload)
            {
                retryUnload = DateTime.UtcNow.AddSeconds(355);
                try { DesktopPost("/unload", "{}", 345); }
                catch (Exception e) { LogMsg("waiting for unload confirmation: " + e.Message); }
            }
            string health;
            if (RouterAlive() && (!HttpHealthOk(cfg.EnginePort, out health) || !Reports(health, false)))
                throw new IOException("Waiting for Basalt to confirm unload");
        }
        ReleaseRouter();
        lock (mu) { SetReason("Qwen4 unloaded: " + why); }
    }

    // Give the normal save path a short window at sign-out. Never cancel sign-out, interrupt
    // an active reply, or hold the Windows session event thread for a long cache write.
    void OnSessionEnding(object sender, Microsoft.Win32.SessionEndingEventArgs e)
    {
        lock (mu) { if (state == "off" || inflight > 0) return; }
        Thread save = new Thread(delegate()
        {
            try { DesktopStop("Windows session ending"); }
            catch (Exception ex) { LogMsg("sign-out save incomplete: " + ex.Message); }
        });
        save.IsBackground = true;
        save.Start();
        save.Join(3000);
    }

    bool DesktopStop(string why)
    {
        lock (mu) { if (inflight > 0) return false; }
        if (!Monitor.TryEnter(desktopLock, 2000)) return false;
        try
        {
            lock (mu)
            {
                if (inflight > 0) return false;
                if (state == "off") return true;
            }
            DrainDesktop(why);
            return true;
        }
        finally { Monitor.Exit(desktopLock); }
    }

    internal static string SelectMode(QwenGateConfig c, int ram, GpuSample gpu, bool force)
    {
        if (!gpu.Ok || ram < 0) throw new BusyException("Could not measure available GPU or system memory");
        int required = c.ShareMode ? c.ShareMinFreeVramMiB : c.NeedFreeVramMiB;
        if (ram < c.NeedFreeRamMiB || gpu.FreeMiB < required)
            throw new BusyException(string.Format(CultureInfo.InvariantCulture,
                "Qwen4 needs {0} MiB free RAM and {1} MiB free VRAM. Currently free RAM {2} MiB, VRAM {3} MiB.",
                c.NeedFreeRamMiB, required, ram, gpu.FreeMiB));
        if (!force && c.BusyLoadPercent > 0 && gpu.LoadPercent >= c.BusyLoadPercent)
            throw new BusyException("Another program is using " + gpu.LoadPercent + "% of the GPU. Retry when it is quieter.");
        if (ram >= c.FastRamMiB && gpu.FreeMiB >= c.FastVramMiB) return "fast";
        if (ram >= c.BalancedRamMiB && gpu.FreeMiB >= c.NeedFreeVramMiB &&
            !String.IsNullOrEmpty(c.BalancedArgs)) return "balanced";
        if (ram >= c.CompactRamMiB && gpu.FreeMiB >= c.NeedFreeVramMiB &&
            !String.IsNullOrEmpty(c.CompactArgs)) return "compact";
        return "shared";
    }

    void ColdStart(bool force, bool conserve)
    {
        GpuSample gpu = SampleGpuFast(cfg.Smi);
        if (!force && gpu.Ok && cfg.BusyLoadPercent > 0 && gpu.LoadPercent >= cfg.BusyLoadPercent)
        {
            // Ignore one short compositor spike.
            Thread.Sleep(350);
            gpu = ReadGpu(cfg.Smi);
        }
        int ram = AvailRamMiB();
        string mode = SelectMode(cfg, ram, gpu, force);
        if (conserve) mode = "shared";
        lock (mu) { desktopMode = mode; }
        DesktopState("loading", "loading Qwen4 (" + mode + "), free RAM " + ram + " MiB, VRAM " + gpu.FreeMiB + " MiB");
        Stopwatch timer = Stopwatch.StartNew();
        string args = mode == "fast" ? cfg.FastArgs
            : mode == "balanced" ? cfg.BalancedArgs
            : mode == "compact" ? cfg.CompactArgs : cfg.SharedArgs;
        StartRouter(args);
        string health;
        while (!HttpHealthOk(cfg.EnginePort, out health))
        {
            if (!RouterAlive()) throw new IOException("Basalt exited at startup. See desktop-server.log");
            if (timer.Elapsed.TotalSeconds >= cfg.LoadTimeoutSec) throw new TimeoutException("Basalt router startup timed out");
            Thread.Sleep(70);
        }
        if (!RouterAlive() || !Reports(health, false) || !health.Contains("\"basalt\""))
            throw new IOException("The private port did not return the expected unloaded Basalt health report");
        DesktopPost("/load", "{}", Math.Max(1, cfg.LoadTimeoutSec - (int)timer.Elapsed.TotalSeconds));
        if (!RouterAlive() || !HttpHealthOk(cfg.EnginePort, out health) || !Reports(health, true))
            throw new IOException("Basalt did not confirm that Qwen4 is ready");
        gpu = ReadGpu(cfg.Smi);
        ram = AvailRamMiB();
        if (!gpu.Ok || gpu.FreeMiB < cfg.ReadyFreeVramMiB || ram < cfg.YieldMinRamMiB)
        {
            DrainDesktop("insufficient memory after load");
            throw new BusyException("Windows or another application needed the reserved memory. Qwen4 gave it back.");
        }
        busyStreak = lowVramTicks = 0;
        usedLoaded = gpu.UsedMiB;
        parkFailed = false;
        nextHealth = DateTime.UtcNow.AddSeconds(10);
        DesktopState("ready", "Qwen4 ready in " + timer.Elapsed.TotalSeconds.ToString("F2", CultureInfo.InvariantCulture)
            + " s, free VRAM " + gpu.FreeMiB + " MiB, RAM " + ram + " MiB");
    }

    void ResizeIdle(bool park)
    {
        string target = park ? cfg.ParkFreeVramMiB.ToString(CultureInfo.InvariantCulture) : "null";
        Stopwatch timer = Stopwatch.StartNew();
        DesktopState(park ? "parking" : "resuming", park ? "giving GPU space back" : "restoring active GPU cache");
        try
        {
            string response = DesktopPost("/v1/vram", "{\"reserve_mib\":" + target + "}", 120);
            if (!response.Replace(" ", "").Contains("\"status\":\"ok\""))
                throw new IOException("Basalt could not apply the VRAM reserve immediately");
            GpuSample s = ReadGpu(cfg.Smi);
            if (park) parkedUsed = s.Ok ? s.UsedMiB : usedLoaded;
            else if (s.Ok) usedLoaded = s.UsedMiB;
            lock (mu) { desktopParked = park; }
            DesktopState("ready", (park ? "parked" : "resumed") + " in " + timer.ElapsedMilliseconds
                + " ms, free VRAM " + s.FreeMiB + " MiB");
        }
        catch (Exception)
        {
            parkFailed = true;
            DesktopState("ready", "VRAM resize failed, disabling idle resize until the next load");
            throw;
        }
    }

    Exception DesktopReady(bool force)
    {
        // Let a concurrent prompt share a cold start or a short disk save. Bound the wait if a driver stalls.
        if (!Monitor.TryEnter(desktopLock, 30000))
            return new BusyException("Basalt is still switching state. Retry when the current operation finishes.");
        try
        {
            try
            {
                bool conserve = false;
                if (state == "stopping") DrainDesktop("complete earlier unload");
                if (state == "ready" && !RouterAlive()) ReleaseRouter();
                // Memory can fall while a long reply is running. Avoid handing the next request
                // to an engine that would reject it after sending the SSE response headers.
                if (state == "ready" && AvailRamMiB() < cfg.YieldMinRamMiB)
                {
                    lock (mu)
                    {
                        if (inflight > 1) return new BusyException("Low available memory during another request. Retry shortly.");
                    }
                    DrainDesktop("low available RAM before a new request");
                    conserve = true;
                }
                if (state == "ready" && desktopParked)
                {
                    GpuSample gpu = ReadGpu(cfg.Smi);
                    int restore = Math.Max(0, usedLoaded - parkedUsed);
                    if (!gpu.Ok || AvailRamMiB() < cfg.YieldMinRamMiB || gpu.FreeMiB - restore < cfg.ReadyFreeVramMiB ||
                        (!force && cfg.BusyLoadPercent > 0 && gpu.LoadPercent >= cfg.BusyLoadPercent))
                        return new BusyException("Another application is using the reserved resources. Qwen4 is still parked.");
                    try { ResizeIdle(false); }
                    catch (Exception e)
                    {
                        LogMsg("resume failed: " + e.Message);
                        DrainDesktop("restart after a failed restore");
                    }
                    if (state == "ready")
                    {
                        gpu = ReadGpu(cfg.Smi);
                        if (!gpu.Ok || gpu.FreeMiB < cfg.ReadyFreeVramMiB || AvailRamMiB() < cfg.YieldMinRamMiB)
                        {
                            DrainDesktop("insufficient headroom after resume");
                            return new BusyException("Another application needs this memory. Qwen4 released it.");
                        }
                    }
                }
                if (state == "off") ColdStart(force, conserve);
                busyStreak = lowVramTicks = 0;
                return null;
            }
            catch (Exception e)
            {
                if (state == "loading")
                {
                    try
                    {
                        if (desktopJob != IntPtr.Zero) ReleaseRouter();
                        else DesktopState("off", "could not start router");
                    }
                    catch (Exception failure) { DesktopState("stopping", failure.Message); }
                }
                lock (mu) { SetReason(e.Message); }
                return e;
            }
        }
        finally { Monitor.Exit(desktopLock); }
    }

    void DesktopTick()
    {
        lock (desktopLock)
        {
            double quiet;
            lock (mu)
            {
                if (state == "off") return;
                if (inflight > 0) { busyStreak = lowVramTicks = 0; return; }
                quiet = (DateTime.Now - lastUse).TotalSeconds;
            }
            if (state == "stopping") { DrainDesktop("confirm release"); return; }
            if (state != "ready") return;
            if (!RouterAlive()) { ReleaseRouter(); return; }
            int ram = AvailRamMiB();
            if (ram >= 0 && ram < cfg.YieldMinRamMiB) { DesktopStop("low free RAM (" + ram + " MiB)"); return; }
            if (quiet >= cfg.IdleMinutes * 60.0) { DesktopStop("idle timeout"); return; }
            GpuSample s = ReadGpu(cfg.Smi);
            if (s.Ok)
            {
                lowVramTicks = s.FreeMiB < cfg.YieldFreeVramMiB ? lowVramTicks + 1 : 0;
                if (lowVramTicks >= 2) { DesktopStop("low free VRAM (" + s.FreeMiB + " MiB)"); return; }
                bool compute = cfg.YieldLoadPercent > 0 && s.LoadPercent >= cfg.YieldLoadPercent;
                busyStreak = quiet >= 6 && compute ? busyStreak + 1 : 0;
                if (busyStreak >= 3) { DesktopStop("sustained GPU demand"); return; }
            }
            if (DateTime.UtcNow >= nextHealth)
            {
                nextHealth = DateTime.UtcNow.AddSeconds(10);
                string health;
                if (HttpHealthOk(cfg.EnginePort, out health) && Reports(health, false))
                {
                    DesktopStop("model ended");
                    return;
                }
            }
            if (!desktopParked && !parkFailed && cfg.ParkSeconds > 0 && s.Ok &&
                (quiet >= cfg.ParkSeconds || (quiet >= 5 && usedLoaded > 0 &&
                 cfg.YieldExtraVramMiB > 0 && s.UsedMiB >= usedLoaded + cfg.YieldExtraVramMiB)))
            {
                lock (mu) { if (inflight > 0) return; }
                try { ResizeIdle(true); }
                catch (Exception e)
                {
                    LogMsg("park failed: " + e.Message);
                    DesktopStop("could not release GPU cache");
                }
            }
        }
    }
}
