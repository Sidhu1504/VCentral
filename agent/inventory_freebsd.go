//go:build freebsd

package main

import (
	"errors"
	"log"
	"strings"
	"time"
)

// kenv reads a kernel environment value, e.g. the SMBIOS data the loader puts there.
func kenv(name string) string {
	lines, err := runCommand(10*time.Second, "/bin/kenv", "-q", name)
	if err != nil || len(lines) == 0 {
		return ""
	}
	return strings.TrimSpace(lines[0])
}

func biosIdentity() (uuid, serial string) {
	return strings.ToLower(kenv("smbios.system.uuid")), kenv("smbios.system.serial")
}

func osPrettyName() string {
	if r := osRelease(); r != nil {
		return r.PrettyName
	}
	return ""
}

// osRelease: pfSense / OPNsense (based on FreeBSD) or plain FreeBSD.
func osRelease() *OSRelease {
	switch {
	case isPfSense("/"):
		raw := readTrim("/etc/version")
		if i := strings.IndexByte(raw, '\n'); i >= 0 {
			raw = raw[:i]
		}
		return &OSRelease{ID: "pfsense", IDLike: "freebsd", VersionID: pfSenseVersion("/"), PrettyName: strings.TrimSpace("pfSense " + raw)}
	case isOPNsense("/"):
		v := opnsenseVersion("/")
		if v == "" {
			if lines, err := runCommand(15*time.Second, "opnsense-version", "-v"); err == nil && len(lines) > 0 {
				v = strings.TrimSpace(lines[0])
			}
		}
		return &OSRelease{ID: "opnsense", IDLike: "freebsd", VersionID: v, PrettyName: strings.TrimSpace("OPNsense " + v)}
	}
	r := &OSRelease{ID: "freebsd"}
	if lines, err := runCommand(15*time.Second, "/bin/freebsd-version", "-u"); err == nil && len(lines) > 0 {
		r.VersionID = strings.TrimSpace(lines[0]) // e.g. 14.1-RELEASE-p5
	}
	r.PrettyName = strings.TrimSpace("FreeBSD " + r.VersionID)
	return r
}

// pkgBinary: pkg-static on pfSense (its pkg wrapper may refuse to run outside pfSense-upgrade); nothing when pkg
// was never bootstrapped (running the /usr/sbin/pkg bootstrap stub would try to install it).
func pkgBinary() string {
	candidates := []string{"/usr/local/sbin/pkg", "/usr/local/sbin/pkg-static"}
	if isPfSense("/") {
		candidates = []string{"/usr/local/sbin/pkg-static", "/usr/local/sbin/pkg"}
	}
	for _, p := range candidates {
		if exists(p) {
			return p
		}
	}
	return ""
}

func installedSoftware() ([]Software, error) {
	pkg := pkgBinary()
	if pkg == "" {
		return nil, errors.New("pkg is not installed")
	}
	lines, err := runCommand(2*time.Minute, pkg, "query", pkgQueryFormat)
	if err != nil {
		return nil, err
	}
	return parsePkgQuery(lines), nil
}

func services() ([]Service, error) {
	lines, err := runCommand(time.Minute, "/usr/sbin/service", "-e")
	if err != nil {
		return nil, err
	}
	return parseServiceEnabled(lines), nil
}

// Like Linux: check with every inventory, wait briefly so the result normally goes out with it.
var pendingUpdates = &updatesChecker{minInterval: 0, wait: 90 * time.Second, check: freebsdUpdates}

const updatesTimeout = 5 * time.Minute

// freebsdUpdates lists pending package upgrades (`pkg upgrade -n`, a dry run) and known vulnerabilities of
// installed packages (`pkg audit -F`, FreeBSD VuXML). It never installs anything. Both refresh their data from
// the package repository / vuxml.freebsd.org.
func freebsdUpdates([]Software) *Updates {
	pkg := pkgBinary()
	if pkg == "" {
		return nil
	}
	u := &Updates{Manager: "pkg"}
	lines, code, err := runCommandCode(updatesTimeout, pkg, "upgrade", "-n")
	if !pkgUpgradeOK(lines, code) {
		if err == nil {
			err = errors.New("pkg upgrade -n failed")
		}
		u.Error = err.Error()
		u.CheckedAt = nowRFC3339()
		return u
	}
	upgrades := parsePkgUpgrade(lines)
	// pkg audit exits 1 when vulnerable packages are found.
	audit, code, err := runCommandCode(updatesTimeout, pkg, "audit", "-F")
	if code != 0 && code != 1 {
		log.Printf("pkg audit -F: %v; using the cached vulnerability database", err)
		audit, code, err = runCommandCode(updatesTimeout, pkg, "audit")
		if code != 0 && code != 1 {
			// Upgrades are still listed; only the vulnerability information is missing.
			log.Printf("pkg audit: %v", err)
			audit = nil
		}
	}
	u.Items = mergePkgUpdates(upgrades, parsePkgAudit(audit))
	u.CheckedAt = nowRFC3339()
	return u
}
