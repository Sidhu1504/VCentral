//go:build linux

package main

import (
	"bufio"
	"errors"
	"log"
	"os"
	"os/exec"
	"strings"
	"time"
)

func biosIdentity() (uuid, serial string) {
	return strings.ToLower(readTrim("/sys/class/dmi/id/product_uuid")), readTrim("/sys/class/dmi/id/product_serial")
}

func osPrettyName() string {
	f, err := os.Open("/etc/os-release")
	if err != nil {
		return ""
	}
	defer f.Close()
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		line := sc.Text()
		if strings.HasPrefix(line, "PRETTY_NAME=") {
			return strings.Trim(strings.TrimPrefix(line, "PRETTY_NAME="), `"'`)
		}
	}
	return ""
}

func installedSoftware() ([]Software, error) {
	if _, err := exec.LookPath("rpm"); err == nil {
		lines, err := runCommand(2*time.Minute, "rpm", "-qa", "--queryformat", rpmQueryFormat)
		if err == nil {
			return parseRPMLines(lines), nil
		}
		if _, derr := exec.LookPath("dpkg-query"); derr != nil {
			return nil, err
		}
	}
	if _, err := exec.LookPath("dpkg-query"); err == nil {
		lines, err := runCommand(2*time.Minute, "dpkg-query", "-W", "-f", dpkgQueryFormat)
		if err != nil {
			return nil, err
		}
		return parseDpkgLines(lines), nil
	}
	return nil, errors.New("no rpm or dpkg found")
}

func osRelease() *OSRelease {
	for _, p := range []string{"/etc/os-release", "/usr/lib/os-release"} {
		if b, err := os.ReadFile(p); err == nil {
			return parseOSRelease(string(b))
		}
	}
	return nil
}

// Linux: check with every inventory; wait briefly for the result so it normally goes out with this inventory,
// but a slow repository refresh never holds up metric reports (the result then goes with the next inventory).
var pendingUpdates = &updatesChecker{minInterval: 0, wait: 90 * time.Second, check: linuxUpdates}

const updatesTimeout = 5 * time.Minute

// linuxUpdates asks the package manager which updates are pending. It only reads: it never refreshes the apt
// package lists or installs anything.
func linuxUpdates(installed []Software) *Updates {
	has := func(name string) bool { _, err := exec.LookPath(name); return err == nil }
	var u *Updates
	switch {
	case has("dpkg-query") && has("apt"):
		u = &Updates{Manager: "apt"}
		lines, err := runCommand(updatesTimeout, "apt", "list", "--upgradable")
		if err != nil {
			u.Error = err.Error()
		} else {
			u.Items = parseAptUpgradable(lines)
		}
	case has("dnf"):
		u = rpmUpdates("dnf", installed)
	case has("yum"):
		u = rpmUpdates("yum", installed)
	case has("zypper"):
		u = &Updates{Manager: "zypper"}
		lines, _, err := runCommandCode(updatesTimeout, "zypper", "-q", "--non-interactive", "--no-refresh", "--xmlout", "list-updates")
		if err != nil {
			u.Error = err.Error()
		} else if u.Items, err = parseZypperUpdates(strings.Join(lines, "\n")); err != nil {
			u.Error = "zypper: " + err.Error()
		}
	default:
		return nil
	}
	u.CheckedAt = nowRFC3339()
	if u.Error != "" {
		u.Items = nil
	} else if u.Items == nil {
		u.Items = []UpdateItem{}
	}
	return u
}

// rpmUpdates: `check-update` exits 100 when updates are available, 0 when there are none.
func rpmUpdates(tool string, installed []Software) *Updates {
	u := &Updates{Manager: tool}
	lines, code, err := runCommandCode(updatesTimeout, tool, "-q", "check-update")
	if code != 0 && code != 100 {
		u.Error = err.Error()
		return u
	}
	u.Items = parseDnfCheckUpdate(lines, installed)
	if len(u.Items) == 0 {
		return u
	}
	args := []string{"-q", "updateinfo", "list", "--security"}
	if tool == "yum" {
		args = []string{"-q", "updateinfo", "list", "security"}
	}
	adv, err := runCommand(updatesTimeout, tool, args...)
	if err != nil {
		// Updates are still listed; only the security classification is missing.
		log.Printf("%s updateinfo: %v", tool, err)
		return u
	}
	applyAdvisories(u.Items, parseUpdateinfo(adv))
	return u
}

func services() ([]Service, error) {
	if _, err := exec.LookPath("systemctl"); err != nil {
		return nil, errors.New("systemctl not found")
	}
	units, err := runCommand(time.Minute, "systemctl", "list-units", "--type=service", "--all", "--no-legend", "--no-pager", "--plain")
	if err != nil {
		return nil, err
	}
	modes := map[string]string{}
	if files, err := runCommand(time.Minute, "systemctl", "list-unit-files", "--type=service", "--no-legend", "--no-pager"); err == nil {
		for _, l := range files {
			if f := strings.Fields(l); len(f) >= 2 {
				modes[f[0]] = f[1]
			}
		}
	}
	out := []Service{}
	for _, l := range units {
		f := strings.Fields(l)
		if len(f) < 4 || f[1] == "not-found" {
			continue
		}
		s := Service{Name: strings.TrimSuffix(f[0], ".service"), State: f[2] + "/" + f[3], StartMode: modes[f[0]]}
		if len(f) > 4 {
			s.DisplayName = strings.Join(f[4:], " ")
		}
		switch {
		case f[2] == "active" && f[3] == "running":
			s.State = "running"
		case f[2] == "inactive":
			s.State = "stopped"
		case f[2] == "failed":
			s.State = "failed"
		}
		out = append(out, s)
	}
	return out, nil
}
