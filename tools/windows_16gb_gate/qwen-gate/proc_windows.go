//go:build windows

package main

import (
	"os/exec"
	"syscall"
	"unsafe"
)

var (
	k32                 = syscall.NewLazyDLL("kernel32.dll")
	pCreateJobObject    = k32.NewProc("CreateJobObjectW")
	pSetInfoJobObject   = k32.NewProc("SetInformationJobObject")
	pAssignProcessToJob = k32.NewProc("AssignProcessToJobObject")
	pOpenProcess        = k32.NewProc("OpenProcess")
)

type basicLimit struct {
	PerProcessUserTimeLimit int64
	PerJobUserTimeLimit     int64
	LimitFlags              uint32
	MinimumWorkingSetSize   uintptr
	MaximumWorkingSetSize   uintptr
	ActiveProcessLimit      uint32
	Affinity                uintptr
	PriorityClass           uint32
	SchedulingClass         uint32
}
type ioCounters struct{ a, b, c, d, e, f uint64 }
type extLimit struct {
	Basic                 basicLimit
	Io                    ioCounters
	ProcessMemoryLimit    uintptr
	JobMemoryLimit        uintptr
	PeakProcessMemoryUsed uintptr
	PeakJobMemoryUsed     uintptr
}

var job uintptr

// hide runs a child without a console window.
func hide(cmd *exec.Cmd) {
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: 0x08000000} // CREATE_NO_WINDOW
}

// tie makes Windows end the engine if this program ends, so the model never stays loaded on its own.
func tie(pid int) {
	if job == 0 {
		j, _, _ := pCreateJobObject.Call(0, 0)
		if j == 0 {
			return
		}
		var info extLimit
		info.Basic.LimitFlags = 0x2000 // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
		pSetInfoJobObject.Call(j, 9, uintptr(unsafe.Pointer(&info)), unsafe.Sizeof(info))
		job = j
	}
	h, _, _ := pOpenProcess.Call(0x0001|0x0100, 0, uintptr(pid))
	if h != 0 {
		pAssignProcessToJob.Call(job, h)
	}
}

var pGlobalMemoryStatusEx = k32.NewProc("GlobalMemoryStatusEx")

type memStatus struct {
	Length               uint32
	MemoryLoad           uint32
	TotalPhys, AvailPhys uint64
	TotalPageFile        uint64
	AvailPageFile        uint64
	TotalVirtual         uint64
	AvailVirtual         uint64
	AvailExtendedVirtual uint64
}

// availRAMMiB is the memory Windows can hand out right now (free plus standby cache), in MiB.
func availRAMMiB() int {
	var m memStatus
	m.Length = uint32(unsafe.Sizeof(m))
	if r, _, _ := pGlobalMemoryStatusEx.Call(uintptr(unsafe.Pointer(&m))); r == 0 {
		return -1
	}
	return int(m.AvailPhys / (1 << 20))
}
