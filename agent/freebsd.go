package main

// Parsers for FreeBSD tools (pkg, sockstat, service). They are not build-tagged so they are tested on any OS.

import (
	"errors"
	"os/exec"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"
)

// pkgQueryFormat: name, version, origin (ports category/name), ABI, maintainer. Real tabs: no shell involved.
const pkgQueryFormat = "%n\t%v\t%o\t%q\t%m"

// parsePkgQuery parses `pkg query` output in the format of pkgQueryFormat.
func parsePkgQuery(lines []string) []Software {
	out := make([]Software, 0, len(lines))
	for _, l := range lines {
		f := strings.Split(l, "\t")
		if len(f) < 2 || f[0] == "" {
			continue
		}
		s := Software{Name: f[0], Version: f[1]}
		if len(f) > 2 {
			s.Source = f[2] // origin, e.g. security/openssl
		}
		if len(f) > 3 {
			s.Arch = pkgABIArch(f[3])
		}
		if len(f) > 4 {
			s.Publisher = f[4]
		}
		out = append(out, s)
	}
	return out
}

// pkgABIArch: "FreeBSD:14:amd64" -> "amd64"; "FreeBSD:14:*" (architecture independent) -> "";
// old style "freebsd:11:x86:64" -> "amd64".
func pkgABIArch(abi string) string {
	p := strings.Split(abi, ":")
	if len(p) < 3 {
		return ""
	}
	if len(p) >= 4 && p[2] == "x86" {
		if p[3] == "64" {
			return "amd64"
		}
		return "i386"
	}
	if a := p[len(p)-1]; a != "*" {
		return a
	}
	return ""
}

var pkgUpgradeLine = regexp.MustCompile(`^\s+(\S+): (\S+) -> (\S+)`)

// parsePkgUpgrade parses `pkg upgrade -n`, keeping the "Installed packages to be UPGRADED:" section:
//
//	Installed packages to be UPGRADED:
//		curl: 8.4.0 -> 8.5.0 [FreeBSD]
func parsePkgUpgrade(lines []string) []UpdateItem {
	items := []UpdateItem{}
	inUpgrade := false
	for _, l := range lines {
		if !strings.HasPrefix(l, " ") && !strings.HasPrefix(l, "\t") { // a section header or summary line
			inUpgrade = strings.Contains(l, "to be UPGRADED")
			continue
		}
		if !inUpgrade {
			continue
		}
		if m := pkgUpgradeLine.FindStringSubmatch(l); m != nil {
			items = append(items, UpdateItem{Name: m[1], CurrentVersion: m[2], AvailableVersion: m[3]})
		}
	}
	return items
}

// pkgUpgradeOK: `pkg upgrade -n` exits 1 when it would change something, so exit status 1 with a plan in the
// output is a success; without one (repository unreachable, ...) it is a failure.
func pkgUpgradeOK(lines []string, code int) bool {
	if code == 0 {
		return true
	}
	if code != 1 {
		return false
	}
	for _, l := range lines {
		if strings.Contains(l, "Installed packages to be") || strings.Contains(l, "New packages to be") ||
			strings.Contains(l, "Your packages are up to date") {
			return true
		}
	}
	return false
}

// pkgVuln is one VuXML entry reported by `pkg audit` for an installed package.
type pkgVuln struct {
	Name, Version string // package
	ID            string // VuXML id
	Title         string
	CVEs          []string
}

var pkgAuditHeader = regexp.MustCompile(`^(\S+) is vulnerable:?$`)

// splitPkgNameVersion: "py311-requests-2.31.0_1" -> ("py311-requests", "2.31.0_1"). Versions never contain "-".
func splitPkgNameVersion(s string) (string, string) {
	i := strings.LastIndexByte(s, '-')
	if i <= 0 {
		return s, ""
	}
	return s[:i], s[i+1:]
}

// vuxmlID: "https://vuxml.FreeBSD.org/freebsd/d6c19e8c-6806-11ee-9464-b42e991fc52e.html" -> the id.
func vuxmlID(url string) string {
	u := strings.TrimSpace(url)
	if i := strings.Index(strings.ToLower(u), "/freebsd/"); i >= 0 {
		u = u[i+len("/freebsd/"):]
	} else if i := strings.LastIndexByte(u, '/'); i >= 0 {
		u = u[i+1:]
	}
	return strings.TrimSuffix(u, ".html")
}

// parsePkgAudit parses the full output of `pkg audit [-F]`:
//
//	curl-8.4.0 is vulnerable:
//	  curl -- SOCKS5 heap buffer overflow
//	  CVE: CVE-2023-38545
//	  WWW: https://vuxml.FreeBSD.org/freebsd/d6c19e8c-6806-11ee-9464-b42e991fc52e.html
//
//	1 problem(s) in 1 installed package(s) found.
//
// A package with several problems has several title / CVE / WWW groups (under one header, or one header each).
func parsePkgAudit(lines []string) []pkgVuln {
	var out []*pkgVuln
	var name, version string
	var cur *pkgVuln
	start := func() *pkgVuln {
		v := &pkgVuln{Name: name, Version: version}
		out = append(out, v)
		return v
	}
	for _, raw := range lines {
		l := strings.TrimSpace(raw)
		if m := pkgAuditHeader.FindStringSubmatch(l); m != nil {
			name, version = splitPkgNameVersion(m[1])
			cur = nil
			continue
		}
		if name == "" {
			continue
		}
		switch {
		case l == "":
			cur = nil
		case strings.Contains(l, "problem(s) in"):
			name, cur = "", nil
		case strings.HasPrefix(l, "CVE:"):
			if cur == nil {
				cur = start()
			}
			for _, c := range strings.Fields(strings.TrimPrefix(l, "CVE:")) {
				cur.CVEs = append(cur.CVEs, strings.TrimRight(c, ","))
			}
		case strings.HasPrefix(l, "WWW:"):
			if cur == nil {
				cur = start()
			}
			cur.ID = vuxmlID(strings.TrimPrefix(l, "WWW:"))
			cur = nil // the link ends an entry
		case strings.HasPrefix(l, "Packages that depend on"):
		default:
			cur = start()
			cur.Title = l
		}
	}
	res := make([]pkgVuln, 0, len(out))
	for _, v := range out {
		if v.ID != "" || v.Title != "" || len(v.CVEs) > 0 {
			res = append(res, *v)
		}
	}
	return res
}

// mergePkgUpdates combines `pkg upgrade -n` and `pkg audit` into one item per package: a vulnerable package is
// marked security (advisory = first VuXML id, all CVEs, titles joined), keeping the available version from the
// upgrade list. Vulnerable packages without an upgrade are added with no available version.
func mergePkgUpdates(upgrades []UpdateItem, vulns []pkgVuln) []UpdateItem {
	items := append([]UpdateItem{}, upgrades...)
	idx := map[string]int{}
	for i, it := range items {
		idx[it.Name] = i
	}
	for _, v := range vulns {
		i, ok := idx[v.Name]
		if !ok {
			items = append(items, UpdateItem{Name: v.Name, CurrentVersion: v.Version})
			i = len(items) - 1
			idx[v.Name] = i
		}
		it := &items[i]
		it.Security = true
		if it.CurrentVersion == "" {
			it.CurrentVersion = v.Version
		}
		if it.Advisory == "" {
			it.Advisory = v.ID
		}
		if v.Title != "" && !strings.Contains(it.Title, v.Title) {
			if it.Title != "" {
				it.Title += "; "
			}
			it.Title += v.Title
		}
		for _, c := range v.CVEs {
			dup := false
			for _, have := range it.CVEs {
				dup = dup || have == c
			}
			if !dup {
				it.CVEs = append(it.CVEs, c)
			}
		}
	}
	return items
}

// parseSockstat parses `sockstat -46l -P tcp`:
//
//	USER     COMMAND    PID   FD  PROTO  LOCAL ADDRESS         FOREIGN ADDRESS
//	root     sshd       812   4   tcp6   *:22                  *:*
func parseSockstat(lines []string) []ListeningPort {
	out := []ListeningPort{}
	seen := map[string]bool{}
	for _, l := range lines {
		f := strings.Fields(l)
		if len(f) < 6 || !strings.HasPrefix(f[4], "tcp") {
			continue
		}
		local := f[5]
		i := strings.LastIndexByte(local, ':')
		if i < 0 {
			continue
		}
		port, err := strconv.ParseUint(local[i+1:], 10, 16)
		if err != nil {
			continue
		}
		addr := local[:i]
		if addr == "*" {
			addr = "0.0.0.0"
			if f[4] != "tcp4" {
				addr = "::"
			}
		}
		key := addr + "|" + strconv.FormatUint(port, 10)
		if seen[key] {
			continue
		}
		seen[key] = true
		lp := ListeningPort{Proto: "tcp", Address: addr, Port: uint32(port)}
		if pid, err := strconv.Atoi(f[2]); err == nil {
			lp.PID = int32(pid)
		}
		if f[1] != "?" {
			lp.Process = f[1]
		}
		out = append(out, lp)
	}
	sort.SliceStable(out, func(i, j int) bool { return out[i].Port < out[j].Port })
	return out
}

func sockstatPorts() ([]ListeningPort, error) {
	if _, err := exec.LookPath("sockstat"); err != nil {
		return nil, errors.New("sockstat not found")
	}
	lines, err := runCommand(time.Minute, "sockstat", "-46l", "-P", "tcp")
	if err != nil {
		return nil, err
	}
	return parseSockstat(lines), nil
}

// parseServiceEnabled parses `service -e` (paths of enabled rc.d scripts). Their state is not checked (one
// `service X status` per service is slow), so it is reported as "enabled".
func parseServiceEnabled(lines []string) []Service {
	out := []Service{}
	seen := map[string]bool{}
	for _, l := range lines {
		l = strings.TrimSpace(l)
		if !strings.HasPrefix(l, "/") {
			continue
		}
		name := l[strings.LastIndexByte(l, '/')+1:]
		if name == "" || seen[name] {
			continue
		}
		seen[name] = true
		out = append(out, Service{Name: name, State: "enabled", StartMode: "enabled"})
	}
	return out
}
