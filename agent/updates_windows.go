//go:build windows

package main

import (
	"strings"
	"time"

	"github.com/shirou/gopsutil/v3/host"
)

func osRelease() *OSRelease {
	r := &OSRelease{ID: "windows"}
	if hi, err := host.Info(); err == nil {
		r.VersionID = windowsVersionID(hi.PlatformVersion)
		r.PrettyName = strings.TrimSpace(hi.Platform)
	}
	return r
}

// The Windows Update search is slow (minutes) and contacts Windows Update / WSUS, so it runs in the background
// at most every 6 hours; inventories in between send the last result.
var pendingUpdates = &updatesChecker{minInterval: 6 * time.Hour, check: windowsUpdates}

func windowsUpdates([]Software) *Updates {
	u := &Updates{Manager: "windows-update"}
	lines, err := runCommand(15*time.Minute, powershellPath(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
		"-OutputFormat", "Text", "-EncodedCommand", encodePowerShell(windowsUpdateScript))
	if err == nil {
		u.Items, err = parseWindowsUpdates(strings.Join(lines, "\n"))
	}
	if err != nil {
		u.Error = err.Error()
		if u.Error == "" {
			u.Error = "Windows Update search failed"
		}
		u.Items = nil
	}
	u.CheckedAt = nowRFC3339()
	return u
}
