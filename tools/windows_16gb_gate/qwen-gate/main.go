// qwen-gate: starts the local Qwen4 engine only when a request needs it, and only if the graphics card is free.
// It stops the engine again after a quiet period, or as soon as another program starts using the graphics card.
// OpenCode (and through it T3 Code) talks to http://127.0.0.1:19090/v1 as if it were the engine itself.
package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"
)

type config struct {
	Listen, Engine, EnginePort, Model, Alias, Args, Smi, LogDir string
	IdleMinutes, NeedFreeMiB, BusyLoadPercent, YieldLoadPercent int
	NeedFreeRAMMiB, YieldMinRAMMiB                              int
	YieldExtraMiB, LoadTimeoutSec, CheckSeconds                 int
	// share mode: when another program holds part of the card, keep some expert layers in system memory instead of refusing
	ShareMode                                          bool
	FullVRAMMiB, PerLayerMiB, MaxCPULayers, MinFreeMiB int
	// BudgetMiB: total card use Qwen4 plans its load to stay under. CeilingMiB: never let the card stay above this
	// (beyond it Windows starts spilling into slow shared memory).
	BudgetMiB, CeilingMiB int
}

func readConfig(path string) config {
	c := config{Listen: "127.0.0.1:19090", EnginePort: "19091", Alias: "qwen4", Smi: "nvidia-smi",
		IdleMinutes: 10, NeedFreeMiB: 13500, BusyLoadPercent: 40, YieldLoadPercent: 30, YieldExtraMiB: 1500,
		LoadTimeoutSec: 300, CheckSeconds: 10, NeedFreeRAMMiB: 16000, YieldMinRAMMiB: 1500,
		FullVRAMMiB: 14440, PerLayerMiB: 210, MaxCPULayers: 40, MinFreeMiB: 4500, BudgetMiB: 15360, CeilingMiB: 15872}
	c.LogDir = filepath.Join(filepath.Dir(path), "logs")
	f, err := os.Open(path)
	if err != nil {
		log.Printf("no config file at %s, using defaults", path)
		return c
	}
	defer f.Close()
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		k, v, ok := strings.Cut(line, "=")
		if !ok {
			continue
		}
		k, v = strings.TrimSpace(k), strings.TrimSpace(v)
		n, _ := strconv.Atoi(v)
		switch k {
		case "listen":
			c.Listen = v
		case "engine":
			c.Engine = v
		case "engine_port":
			c.EnginePort = v
		case "model":
			c.Model = v
		case "alias":
			c.Alias = v
		case "args":
			c.Args = v
		case "nvidia_smi":
			c.Smi = v
		case "log_dir":
			c.LogDir = v
		case "idle_minutes":
			c.IdleMinutes = n
		case "need_free_vram_mib":
			c.NeedFreeMiB = n
		case "busy_load_percent":
			c.BusyLoadPercent = n
		case "yield_load_percent":
			c.YieldLoadPercent = n
		case "yield_extra_vram_mib":
			c.YieldExtraMiB = n
		case "load_timeout_seconds":
			c.LoadTimeoutSec = n
		case "check_seconds":
			c.CheckSeconds = n
		case "need_free_ram_mib":
			c.NeedFreeRAMMiB = n
		case "yield_min_free_ram_mib":
			c.YieldMinRAMMiB = n
		case "share_mode":
			c.ShareMode = v == "1" || strings.EqualFold(v, "on") || strings.EqualFold(v, "true")
		case "share_full_vram_mib":
			c.FullVRAMMiB = n
		case "share_mib_per_layer":
			c.PerLayerMiB = n
		case "share_max_cpu_layers":
			c.MaxCPULayers = n
		case "share_min_free_vram_mib":
			c.MinFreeMiB = n
		case "vram_budget_mib":
			c.BudgetMiB = n
		case "vram_ceiling_mib":
			c.CeilingMiB = n
		}
	}
	return c
}

type gpu struct {
	UsedMiB, TotalMiB, LoadPercent int
	OK                             bool
}

func (g gpu) FreeMiB() int { return g.TotalMiB - g.UsedMiB }

func readGPU(smi string) gpu {
	ctx, cancel := context.WithTimeout(context.Background(), 8*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, smi, "--query-gpu=memory.used,memory.total,utilization.gpu", "--format=csv,noheader,nounits")
	hide(cmd)
	cmd.WaitDelay = 2 * time.Second // never hang on a stuck pipe after the timeout
	out, err := cmd.Output()
	if err != nil {
		return gpu{}
	}
	p := strings.Split(strings.Split(strings.TrimSpace(string(out)), "\n")[0], ",")
	if len(p) < 3 {
		return gpu{}
	}
	u, e1 := strconv.Atoi(strings.TrimSpace(p[0]))
	t, e2 := strconv.Atoi(strings.TrimSpace(p[1]))
	l, e3 := strconv.Atoi(strings.TrimSpace(p[2]))
	return gpu{u, t, l, e1 == nil && e2 == nil && e3 == nil}
}

// sampleGPU reads the card three times a second apart and keeps the worst values, so a single quiet moment does not count as free.
func sampleGPU(smi string) gpu {
	var worst gpu
	for i := 0; i < 3; i++ {
		g := readGPU(smi)
		if !g.OK {
			return g
		}
		if g.UsedMiB > worst.UsedMiB {
			worst.UsedMiB = g.UsedMiB
		}
		if g.LoadPercent > worst.LoadPercent {
			worst.LoadPercent = g.LoadPercent
		}
		worst.TotalMiB, worst.OK = g.TotalMiB, true
		if i < 2 {
			time.Sleep(time.Second)
		}
	}
	return worst
}

type gate struct {
	cfg        config
	mu         sync.Mutex
	state      string // off, loading, ready
	cmd        *exec.Cmd
	exited     chan struct{}
	loadDone   chan struct{}
	loadErr    error
	inflight   int
	lastUse    time.Time
	since      time.Time
	usedLoaded int
	reason     string
	busyStreak int
	cpuLayers  int
}

type busyError struct{ msg string }

func (e busyError) Error() string { return e.msg }

func (g *gate) setReason(format string, a ...any) {
	msg := fmt.Sprintf(format, a...)
	g.reason = time.Now().Format("15:04:05") + " " + msg
	log.Print(msg)
}

// ensureLoaded starts the engine if it is off. It refuses when the graphics card is busy, unless force is set.
func (g *gate) ensureLoaded(force bool) error {
	g.mu.Lock()
	switch g.state {
	case "ready":
		g.mu.Unlock()
		return nil
	case "loading":
		ch := g.loadDone
		g.mu.Unlock()
		<-ch
		g.mu.Lock()
		err := g.loadErr
		g.mu.Unlock()
		return err
	}
	g.state, g.loadDone, g.loadErr = "loading", make(chan struct{}), nil
	g.since = time.Now()
	g.mu.Unlock()

	err := g.start(force)

	g.mu.Lock()
	if err != nil {
		g.state = "off"
	} else {
		g.state = "ready"
	}
	g.since, g.loadErr, g.lastUse = time.Now(), err, time.Now()
	close(g.loadDone)
	g.mu.Unlock()
	return err
}

func (g *gate) start(force bool) error {
	c := g.cfg
	cpuLayers := 0
	if c.ShareMode {
		s := sampleGPU(c.Smi)
		// plan the load so the whole card (other programs + Qwen4) stays under the budget
		if need := s.UsedMiB + c.FullVRAMMiB - c.BudgetMiB; s.OK && need > 0 {
			cpuLayers = (need + c.PerLayerMiB - 1) / c.PerLayerMiB
			if cpuLayers > c.MaxCPULayers || s.FreeMiB() < c.MinFreeMiB {
				if !force {
					msg := fmt.Sprintf("Qwen4 was not loaded because other programs are using most of the graphics card (%.1f of %.1f GB in use). "+
						"Pick a cloud model, or try again when the other program is done.", float64(s.UsedMiB)/1024, float64(s.TotalMiB)/1024)
					g.mu.Lock()
					g.setReason("refused to load: %d MiB used on the card, too little left even with sharing", s.UsedMiB)
					g.mu.Unlock()
					return busyError{msg}
				}
				cpuLayers = c.MaxCPULayers
			}
		}
	} else if !force {
		s := sampleGPU(c.Smi)
		if !s.OK {
			g.setReason("could not read the graphics card, loading anyway")
		} else if s.FreeMiB() < c.NeedFreeMiB || s.LoadPercent >= c.BusyLoadPercent {
			msg := fmt.Sprintf("Qwen4 was not loaded because the graphics card is busy with another program (%.1f of %.1f GB in use, %d%% load). "+
				"Pick a cloud model, or try again when the other program is done.", float64(s.UsedMiB)/1024, float64(s.TotalMiB)/1024, s.LoadPercent)
			g.mu.Lock()
			g.setReason("refused to load: %d MiB used, %d%% load", s.UsedMiB, s.LoadPercent)
			g.mu.Unlock()
			return busyError{msg}
		}
	}
	if !force {
		if ram := availRAMMiB(); ram >= 0 && ram < c.NeedFreeRAMMiB+cpuLayers*c.PerLayerMiB {
			msg := fmt.Sprintf("Qwen4 was not loaded because the PC's memory is busy with other programs (%.1f GB free, Qwen4 needs about %.1f GB). "+
				"Pick a cloud model, or try again when the other programs are done.", float64(ram)/1024, float64(c.NeedFreeRAMMiB)/1024)
			g.mu.Lock()
			g.setReason("refused to load: only %d MiB of memory free", ram)
			g.mu.Unlock()
			return busyError{msg}
		}
	}
	for attempt := 0; ; attempt++ {
		used, err := g.launch(cpuLayers)
		if err != nil {
			return err
		}
		// Safety net: if the card ended up above the ceiling (the estimate was off, or another program grew while
		// loading), reload once with enough extra expert layers in system memory so nothing spills into shared memory.
		if c.ShareMode && used > c.CeilingMiB && attempt == 0 && cpuLayers < c.MaxCPULayers {
			extra := (used - c.BudgetMiB + c.PerLayerMiB - 1) / c.PerLayerMiB
			cpuLayers = min(c.MaxCPULayers, cpuLayers+extra)
			g.stop(fmt.Sprintf("card at %d MiB, over the %d MiB ceiling; reloading with %d expert layers in system memory", used, c.CeilingMiB, cpuLayers))
			continue
		}
		g.mu.Lock()
		g.usedLoaded = used
		g.setReason("Qwen4 ready (%d MiB in use on the card, %d expert layers in system memory)", used, cpuLayers)
		g.mu.Unlock()
		return nil
	}
}

// launch starts the engine with the given number of expert layers in system memory and waits until it answers.
// It returns the card's memory use once the engine is ready.
func (g *gate) launch(cpuLayers int) (int, error) {
	c := g.cfg
	args := []string{"-m", c.Model, "--host", "127.0.0.1", "--port", c.EnginePort, "-a", c.Alias}
	args = append(args, strings.Fields(c.Args)...)
	if cpuLayers > 0 {
		args = append(args, "--n-cpu-moe", strconv.Itoa(cpuLayers))
	}
	cmd := exec.Command(c.Engine, args...)
	cmd.Dir = filepath.Dir(c.Engine)
	lf, err := os.Create(filepath.Join(c.LogDir, "engine.log"))
	if err == nil {
		cmd.Stdout, cmd.Stderr = lf, lf
	}
	hide(cmd)
	if err := cmd.Start(); err != nil {
		g.mu.Lock()
		g.setReason("could not start the engine: %v", err)
		g.mu.Unlock()
		return 0, err
	}
	tie(cmd.Process.Pid)
	exited := make(chan struct{})
	go func() {
		cmd.Wait()
		if lf != nil {
			lf.Close()
		}
		close(exited)
		g.mu.Lock()
		if g.cmd == cmd {
			g.cmd, g.state, g.since = nil, "off", time.Now()
			g.setReason("engine stopped")
		}
		g.mu.Unlock()
	}()
	g.mu.Lock()
	g.cmd, g.exited, g.cpuLayers = cmd, exited, cpuLayers
	if cpuLayers > 0 {
		g.setReason("loading Qwen4, sharing the card: %d of %d expert layers in system memory", cpuLayers, c.MaxCPULayers)
	} else {
		g.setReason("loading Qwen4")
	}
	g.mu.Unlock()

	deadline := time.Now().Add(time.Duration(c.LoadTimeoutSec) * time.Second)
	health := "http://127.0.0.1:" + c.EnginePort + "/health"
	client := &http.Client{Timeout: 3 * time.Second}
	for time.Now().Before(deadline) {
		select {
		case <-exited:
			return 0, errors.New("the Qwen4 engine stopped while loading; see C:\\LocalAI\\logs\\engine.log")
		default:
		}
		if r, err := client.Get(health); err == nil {
			r.Body.Close()
			if r.StatusCode == 200 {
				time.Sleep(time.Second) // let the last buffers settle before measuring
				return readGPU(c.Smi).UsedMiB, nil
			}
		}
		time.Sleep(500 * time.Millisecond)
	}
	g.stop("it did not finish loading in time")
	return 0, errors.New("Qwen4 did not finish loading in time")
}
func (g *gate) stop(why string) {
	g.mu.Lock()
	cmd, exited := g.cmd, g.exited
	if cmd == nil {
		g.mu.Unlock()
		return
	}
	g.cmd, g.state, g.since = nil, "off", time.Now()
	g.setReason("unloaded Qwen4: %s", why)
	g.mu.Unlock()
	cmd.Process.Kill()
	select {
	case <-exited:
	case <-time.After(10 * time.Second):
	}
}

// watch unloads the engine after a quiet period, or when another program starts working the graphics card while Qwen4 is idle.
func (g *gate) watch() {
	t := time.NewTicker(time.Duration(g.cfg.CheckSeconds) * time.Second)
	for range t.C {
		g.mu.Lock()
		ready, inflight, last, usedLoaded := g.state == "ready", g.inflight, g.lastUse, g.usedLoaded
		g.mu.Unlock()
		if !ready || inflight > 0 {
			g.busyStreak = 0
			continue
		}
		quiet := time.Since(last)
		if quiet >= time.Duration(g.cfg.IdleMinutes)*time.Minute {
			g.stop(fmt.Sprintf("not used for %d minutes", g.cfg.IdleMinutes))
			continue
		}
		if quiet < 20*time.Second {
			continue
		}
		s := readGPU(g.cfg.Smi)
		if !s.OK {
			continue
		}
		// Another program wants the card: high load (when not sharing), it grew well past what Qwen4 left, or the card
		// sits above the ceiling (beyond it Windows pushes programs into slow shared memory instead of failing).
		if (!g.cfg.ShareMode && s.LoadPercent >= g.cfg.YieldLoadPercent) || (usedLoaded > 0 && s.UsedMiB > usedLoaded+g.cfg.YieldExtraMiB) ||
			(g.cfg.CeilingMiB > 0 && s.UsedMiB > g.cfg.CeilingMiB) {
			g.busyStreak++
		} else {
			g.busyStreak = 0
		}
		if ram := availRAMMiB(); ram >= 0 && ram < g.cfg.YieldMinRAMMiB {
			g.busyStreak = 0
			g.stop(fmt.Sprintf("the PC is running low on memory (%d MiB free)", ram))
			continue
		}
		if g.busyStreak >= 3 {
			g.busyStreak = 0
			g.stop(fmt.Sprintf("another program is using the graphics card (%d%% load, %d MiB in use)", s.LoadPercent, s.UsedMiB))
		}
	}
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	json.NewEncoder(w).Encode(v)
}

func apiError(w http.ResponseWriter, code int, kind, msg string) {
	writeJSON(w, code, map[string]any{"error": map[string]any{"message": msg, "type": kind, "code": kind}})
}

func (g *gate) status() map[string]any {
	s := readGPU(g.cfg.Smi) // read the card before taking the lock, so a slow nvidia-smi never blocks requests
	ram := availRAMMiB()
	g.mu.Lock()
	defer g.mu.Unlock()
	return map[string]any{"state": g.state, "since": g.since.Format(time.RFC3339), "inflight": g.inflight,
		"idleMinutes": g.cfg.IdleMinutes, "last": g.reason, "shareMode": g.cfg.ShareMode, "cpuExpertLayers": g.cpuLayers,
		"gpu":             map[string]any{"usedMiB": s.UsedMiB, "totalMiB": s.TotalMiB, "loadPercent": s.LoadPercent},
		"ramAvailableMiB": ram, "vramBudgetMiB": g.cfg.BudgetMiB, "vramCeilingMiB": g.cfg.CeilingMiB}
}

func main() {
	exe, _ := os.Executable()
	cfgPath := filepath.Join(filepath.Dir(exe), "qwen-gate.cfg")
	if len(os.Args) > 1 {
		cfgPath = os.Args[1]
	}
	cfg := readConfig(cfgPath)
	os.MkdirAll(cfg.LogDir, 0o755)
	logPath := filepath.Join(cfg.LogDir, "qwen-gate.log")
	if st, err := os.Stat(logPath); err == nil && st.Size() > 1<<20 {
		os.Rename(logPath, logPath+".old")
	}
	if lf, err := os.OpenFile(logPath, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644); err == nil {
		log.SetOutput(lf)
	}
	ln, err := net.Listen("tcp", cfg.Listen)
	if err != nil {
		log.Printf("already running or port busy (%v); exiting", err)
		return
	}
	g := &gate{cfg: cfg, state: "off", since: time.Now()}
	g.setReason("gate started on %s", cfg.Listen)
	go g.watch()

	target, _ := url.Parse("http://127.0.0.1:" + cfg.EnginePort)
	proxy := httputil.NewSingleHostReverseProxy(target)
	proxy.FlushInterval = -1
	proxy.ErrorHandler = func(w http.ResponseWriter, r *http.Request, err error) {
		apiError(w, 502, "engine_error", "Qwen4 engine did not answer: "+err.Error())
	}

	mux := http.NewServeMux()
	mux.HandleFunc("/gate/status", func(w http.ResponseWriter, r *http.Request) { writeJSON(w, 200, g.status()) })
	mux.HandleFunc("/gate/unload", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			apiError(w, 405, "method", "use POST")
			return
		}
		g.stop("asked to")
		writeJSON(w, 200, g.status())
	})
	mux.HandleFunc("/gate/load", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			apiError(w, 405, "method", "use POST")
			return
		}
		g.mu.Lock()
		g.inflight++
		g.mu.Unlock()
		err := g.ensureLoaded(r.URL.Query().Get("force") == "1")
		g.mu.Lock()
		g.inflight--
		g.lastUse = time.Now()
		g.mu.Unlock()
		if err != nil {
			apiError(w, 503, "not_loaded", err.Error())
			return
		}
		writeJSON(w, 200, g.status())
	})
	models := func(w http.ResponseWriter) {
		writeJSON(w, 200, map[string]any{"object": "list", "data": []map[string]any{{"id": cfg.Alias, "object": "model", "owned_by": "local"}}})
	}
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		p := strings.TrimSuffix(r.URL.Path, "/")
		if r.Method == http.MethodGet && (p == "/v1/models" || p == "/models") {
			models(w) // listing models must never load the engine
			return
		}
		if p == "/health" {
			g.mu.Lock()
			st := g.state
			g.mu.Unlock()
			writeJSON(w, 200, map[string]any{"status": "ok", "engine": st}) // no nvidia-smi on health checks
			return
		}
		g.mu.Lock()
		g.inflight++
		g.mu.Unlock()
		defer func() {
			g.mu.Lock()
			g.inflight--
			g.lastUse = time.Now()
			g.mu.Unlock()
		}()
		if err := g.ensureLoaded(false); err != nil {
			var be busyError
			if errors.As(err, &be) {
				apiError(w, 503, "gpu_busy", be.msg)
			} else {
				apiError(w, 503, "not_loaded", err.Error())
			}
			return
		}
		proxy.ServeHTTP(w, r)
	})
	srv := &http.Server{Handler: mux, ReadHeaderTimeout: 30 * time.Second}
	log.Fatal(srv.Serve(ln))
}
