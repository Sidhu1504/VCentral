package main

import (
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"encoding/xml"
	"errors"
	"strings"
	"sync"
	"time"
	"unicode/utf16"
)

// OSRelease identifies the distribution (from /etc/os-release on Linux) for vulnerability matching.
type OSRelease struct {
	ID              string `json:"id,omitempty"`
	IDLike          string `json:"id_like,omitempty"`
	VersionID       string `json:"version_id,omitempty"`
	VersionCodename string `json:"version_codename,omitempty"`
	PrettyName      string `json:"pretty_name,omitempty"`
}

// Updates lists the updates the package manager / Windows Update says are pending.
type Updates struct {
	Manager   string       `json:"manager"`
	CheckedAt string       `json:"checked_at"`
	Error     string       `json:"error,omitempty"`
	Items     []UpdateItem `json:"items"`
}

type UpdateItem struct {
	Name             string   `json:"name"`
	CurrentVersion   string   `json:"current_version,omitempty"`
	AvailableVersion string   `json:"available_version"`
	Security         bool     `json:"security"`
	Severity         string   `json:"severity,omitempty"`
	Advisory         string   `json:"advisory,omitempty"`
	KB               string   `json:"kb,omitempty"`
	Title            string   `json:"title,omitempty"`
	CVEs             []string `json:"cves,omitempty"`
}

// updatesChecker runs the (possibly slow) pending-updates check in the background so it never holds up
// metric reports. Each inventory starts a new check when none is running and minInterval has passed, waits
// up to `wait` for it, and otherwise sends the last finished result (or none yet). A result that arrives after
// the inventory that started it went out is announced on ready(), so the agent can send another inventory.
type updatesChecker struct {
	mu          sync.Mutex
	last        *Updates
	running     bool
	started     time.Time
	gen         int        // bumped by invalidate: a check started before that has a stale result
	installed   []Software // from the latest inventory, for a check that has to run again
	readyCh     chan struct{}
	minInterval time.Duration
	wait        time.Duration
	check       func(installed []Software) *Updates
}

// ready is signalled when a check finished whose result no inventory has carried yet.
func (c *updatesChecker) ready() <-chan struct{} {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.readyCh == nil {
		c.readyCh = make(chan struct{}, 1)
	}
	return c.readyCh
}

// invalidate forgets the last result (e.g. after a script task that may have installed updates), so the next
// inventory starts a fresh check regardless of minInterval. A check already running is run again when it ends,
// since it may have read the package list from before the change.
func (c *updatesChecker) invalidate() {
	c.mu.Lock()
	c.gen++
	c.last = nil
	c.started = time.Time{}
	c.mu.Unlock()
}

func (c *updatesChecker) get(installed []Software) *Updates {
	c.mu.Lock()
	if c.check == nil {
		c.mu.Unlock()
		return nil
	}
	if c.readyCh == nil {
		c.readyCh = make(chan struct{}, 1)
	}
	c.installed = append([]Software(nil), installed...)
	var done chan struct{}
	if !c.running && (c.started.IsZero() || time.Since(c.started) >= c.minInterval) {
		c.running, c.started = true, time.Now()
		done = make(chan struct{})
		gen, sw := c.gen, c.installed
		go func() {
			for {
				res := c.check(sw)
				c.mu.Lock()
				if c.gen != gen { // invalidated while running: check again
					gen, sw, c.started = c.gen, c.installed, time.Now()
					c.mu.Unlock()
					continue
				}
				if res != nil {
					c.last = res
				}
				c.running = false
				if res != nil {
					select { // drained below if the inventory that started this check takes the result
					case c.readyCh <- struct{}{}:
					default:
					}
				}
				c.mu.Unlock()
				close(done)
				return
			}
		}()
	}
	c.mu.Unlock()
	if done != nil && c.wait > 0 {
		select {
		case <-done:
			select { // this inventory carries the result: no need for another one
			case <-c.readyCh:
			default:
			}
		case <-time.After(c.wait):
		}
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.last
}

func nowRFC3339() string { return time.Now().UTC().Format(time.RFC3339) }

// ---- /etc/os-release ----

func parseOSRelease(content string) *OSRelease {
	r := &OSRelease{}
	for _, line := range strings.Split(content, "\n") {
		line = strings.TrimSpace(line)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		i := strings.IndexByte(line, '=')
		if i <= 0 {
			continue
		}
		key, val := line[:i], unquoteOSRelease(line[i+1:])
		switch key {
		case "ID":
			r.ID = val
		case "ID_LIKE":
			r.IDLike = val
		case "VERSION_ID":
			r.VersionID = val
		case "VERSION_CODENAME":
			r.VersionCodename = val
		case "PRETTY_NAME":
			r.PrettyName = val
		}
	}
	if r.VersionCodename == "" { // older Ubuntu/Debian releases only have UBUNTU_CODENAME or none
		for _, line := range strings.Split(content, "\n") {
			if strings.HasPrefix(line, "UBUNTU_CODENAME=") {
				r.VersionCodename = unquoteOSRelease(strings.TrimPrefix(strings.TrimSpace(line), "UBUNTU_CODENAME="))
			}
		}
	}
	if *r == (OSRelease{}) {
		return nil
	}
	return r
}

func unquoteOSRelease(v string) string {
	v = strings.TrimSpace(v)
	if len(v) >= 2 && (v[0] == '"' || v[0] == '\'') && v[len(v)-1] == v[0] {
		q := v[0]
		v = v[1 : len(v)-1]
		if q == '"' {
			var b strings.Builder
			for i := 0; i < len(v); i++ {
				if v[i] == '\\' && i+1 < len(v) {
					i++
				}
				b.WriteByte(v[i])
			}
			v = b.String()
		}
	}
	return v
}

// windowsVersionID turns gopsutil's "10.0.20348.2340 Build 20348.2340" into "10.0.20348".
func windowsVersionID(platformVersion string) string {
	f := strings.Fields(platformVersion)
	if len(f) == 0 {
		return ""
	}
	parts := strings.Split(f[0], ".")
	if len(parts) > 3 {
		parts = parts[:3]
	}
	return strings.Join(parts, ".")
}

// ---- installed packages ----

func none(s string) string {
	if s == "(none)" {
		return ""
	}
	return s
}

// rpm: version is [EPOCH:]VERSION-RELEASE, as package managers and advisories compare it.
const rpmQueryFormat = "%{NAME}\t%|EPOCH?{%{EPOCH}:}:{}|%{VERSION}-%{RELEASE}\t%{VENDOR}\t%{SOURCERPM}\t%{ARCH}\n"

const dpkgQueryFormat = "${db:Status-Abbrev}\t${Package}\t${Version}\t${Maintainer}\t${source:Package}\t${source:Version}\t${Architecture}\n"

// parseRPMLines parses `rpm -qa` output in the format of rpmQueryFormat.
func parseRPMLines(lines []string) []Software {
	out := make([]Software, 0, len(lines))
	for _, l := range lines {
		f := strings.Split(l, "\t")
		if len(f) < 2 || f[0] == "" {
			continue
		}
		s := Software{Name: f[0], Version: f[1]}
		if len(f) > 2 {
			s.Publisher = none(f[2])
		}
		if len(f) > 3 {
			s.Source = sourceRPMName(none(f[3]))
		}
		if len(f) > 4 {
			s.Arch = none(f[4])
		}
		out = append(out, s)
	}
	return out
}

// sourceRPMName: "openssl-3.0.7-25.el9_3.src.rpm" -> "openssl".
func sourceRPMName(srpm string) string {
	s := strings.TrimSuffix(strings.TrimSuffix(srpm, ".src.rpm"), ".nosrc.rpm")
	for n := 0; n < 2; n++ { // drop -RELEASE then -VERSION
		i := strings.LastIndexByte(s, '-')
		if i <= 0 {
			return s
		}
		s = s[:i]
	}
	return s
}

// parseDpkgLines parses `dpkg-query -W` output in the format of dpkgQueryFormat, keeping installed packages.
func parseDpkgLines(lines []string) []Software {
	out := make([]Software, 0, len(lines))
	for _, l := range lines {
		if !strings.HasPrefix(l, "ii") && !strings.HasPrefix(l, "hi") { // installed (or held)
			continue
		}
		f := strings.Split(l, "\t")
		if len(f) < 3 || f[1] == "" {
			continue
		}
		s := Software{Name: f[1], Version: f[2]}
		if len(f) > 3 {
			s.Publisher = f[3]
		}
		if len(f) > 4 {
			s.Source = f[4]
		}
		if len(f) > 5 {
			s.SourceVersion = f[5]
		}
		if len(f) > 6 {
			s.Arch = f[6]
		}
		out = append(out, s)
	}
	return out
}

// ---- apt ----

// parseAptUpgradable parses `apt list --upgradable` lines such as
// "openssl/jammy-updates,jammy-security 3.0.2-0ubuntu1.15 amd64 [upgradable from: 3.0.2-0ubuntu1.14]".
func parseAptUpgradable(lines []string) []UpdateItem {
	items := []UpdateItem{}
	for _, l := range lines {
		f := strings.Fields(l)
		if len(f) < 3 || !strings.Contains(f[0], "/") {
			continue // "Listing...", warnings
		}
		slash := strings.IndexByte(f[0], '/')
		it := UpdateItem{Name: f[0][:slash], AvailableVersion: f[1]}
		for _, suite := range strings.Split(f[0][slash+1:], ",") {
			if strings.Contains(suite, "-security") {
				it.Security = true
			}
		}
		if i := strings.Index(l, "[upgradable from: "); i >= 0 {
			it.CurrentVersion = strings.TrimSuffix(strings.TrimSpace(l[i+len("[upgradable from: "):]), "]")
		}
		items = append(items, it)
	}
	return items
}

// ---- dnf / yum ----

// parseDnfCheckUpdate parses `dnf -q check-update` lines "name.arch  [epoch:]version-release  repo".
// Long names may be wrapped onto their own line, with version and repo on the next one.
func parseDnfCheckUpdate(lines []string, installed []Software) []UpdateItem {
	current := map[string]string{}
	for _, s := range installed {
		current[s.Name+"."+s.Arch] = s.Version
		if _, ok := current[s.Name]; !ok {
			current[s.Name] = s.Version
		}
	}
	items := []UpdateItem{}
	var pending string
	for _, l := range lines {
		if strings.HasPrefix(strings.TrimSpace(l), "Obsoleting Packages") {
			break
		}
		f := strings.Fields(l)
		if pending != "" {
			f = append([]string{pending}, f...)
			pending = ""
		}
		if len(f) == 1 && strings.Contains(f[0], ".") && !strings.HasPrefix(l, " ") {
			pending = f[0]
			continue
		}
		if len(f) < 3 {
			continue
		}
		dot := strings.LastIndexByte(f[0], '.')
		if dot <= 0 {
			continue
		}
		name := f[0][:dot]
		it := UpdateItem{Name: name, AvailableVersion: f[1]}
		if v, ok := current[f[0]]; ok {
			it.CurrentVersion = v
		} else {
			it.CurrentVersion = current[name]
		}
		items = append(items, it)
	}
	return items
}

var severityRank = map[string]int{"low": 1, "moderate": 2, "important": 3, "critical": 4}

type rpmAdvisory struct {
	ID, Severity, Package string // Package is the name without version and arch
}

// parseUpdateinfo parses `dnf -q updateinfo list --security` lines such as
// "RHSA-2024:1234 Important/Sec. openssl-1:3.0.7-25.el9_3.x86_64" (also dnf5's "ID security Severity NEVRA").
func parseUpdateinfo(lines []string) []rpmAdvisory {
	var out []rpmAdvisory
	for _, l := range lines {
		f := strings.Fields(l)
		if len(f) < 3 {
			continue
		}
		a := rpmAdvisory{ID: f[0]}
		nevra := f[2]
		switch {
		case strings.HasSuffix(f[1], "/Sec."):
			a.Severity = strings.TrimSuffix(f[1], "/Sec.")
		case f[1] == "security" && len(f) >= 4:
			a.Severity, nevra = f[2], f[3]
		case f[1] == "security":
		default:
			continue
		}
		if a.Severity == "None" || a.Severity == "Unknown" {
			a.Severity = ""
		}
		a.Package = rpmNameFromNEVRA(nevra)
		if a.Package == "" {
			continue
		}
		out = append(out, a)
	}
	return out
}

// rpmNameFromNEVRA: "openssl-1:3.0.7-25.el9_3.x86_64" -> "openssl".
func rpmNameFromNEVRA(nevra string) string {
	s := nevra
	if i := strings.LastIndexByte(s, '.'); i > 0 {
		s = s[:i] // arch
	}
	for n := 0; n < 2; n++ {
		i := strings.LastIndexByte(s, '-')
		if i <= 0 {
			return ""
		}
		s = s[:i]
	}
	return s
}

// applyAdvisories marks items fixed by a security advisory, keeping the most severe advisory per package.
func applyAdvisories(items []UpdateItem, advisories []rpmAdvisory) {
	idx := map[string][]int{}
	for i, it := range items {
		idx[it.Name] = append(idx[it.Name], i)
	}
	for _, a := range advisories {
		for _, i := range idx[a.Package] {
			it := &items[i]
			if !it.Security || severityRank[strings.ToLower(a.Severity)] > severityRank[strings.ToLower(it.Severity)] {
				it.Severity, it.Advisory = a.Severity, a.ID
			}
			it.Security = true
		}
	}
}

// ---- zypper ----

// parseZypperUpdates parses `zypper --xmlout list-updates`.
func parseZypperUpdates(data string) ([]UpdateItem, error) {
	start := strings.Index(data, "<stream")
	if start < 0 {
		return nil, errors.New("no XML in zypper output")
	}
	var doc struct {
		Updates []struct {
			Kind       string `xml:"kind,attr"`
			Name       string `xml:"name,attr"`
			Edition    string `xml:"edition,attr"`
			EditionOld string `xml:"edition-old,attr"`
			Category   string `xml:"category,attr"`
			Severity   string `xml:"severity,attr"`
			Summary    string `xml:"summary"`
		} `xml:"update-status>update-list>update"`
	}
	if err := xml.Unmarshal([]byte(data[start:]), &doc); err != nil {
		return nil, err
	}
	items := []UpdateItem{}
	for _, u := range doc.Updates {
		if u.Kind != "" && u.Kind != "package" {
			continue
		}
		it := UpdateItem{Name: u.Name, AvailableVersion: u.Edition, CurrentVersion: u.EditionOld,
			Title: strings.TrimSpace(u.Summary)}
		if u.Category == "security" {
			it.Security, it.Severity = true, u.Severity
		}
		items = append(items, it)
	}
	return items, nil
}

// ---- Windows Update ----

// windowsUpdateScript searches the Windows Update Agent (Windows Update or WSUS) for missing updates and prints
// them as ASCII-only JSON. Works with Windows PowerShell 3.0+; it only searches and never installs anything.
const windowsUpdateScript = `$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
  $session = New-Object -ComObject Microsoft.Update.Session
  try { $session.ClientApplicationID = 'vCentral agent' } catch {}
  $result = $session.CreateUpdateSearcher().Search("IsInstalled=0 and Type='Software' and IsHidden=0")
  $out = @()
  foreach ($u in $result.Updates) {
    $kb = @(); foreach ($k in $u.KBArticleIDs) { $kb += [string]$k }
    $cve = @(); try { foreach ($c in $u.CveIDs) { $cve += [string]$c } } catch {}
    $cat = @(); $catIds = @(); foreach ($c in $u.Categories) { $cat += [string]$c.Name; $catIds += [string]$c.CategoryID }
    $out += New-Object PSObject -Property @{ Title = [string]$u.Title; KBArticleIDs = $kb; MsrcSeverity = [string]$u.MsrcSeverity; CveIDs = $cve; Categories = $cat; CategoryIDs = $catIds }
  }
  if ($out.Count -eq 0) { $json = '[]' } else { $json = ConvertTo-Json -InputObject @($out) -Depth 4 -Compress }
} catch {
  $json = ConvertTo-Json -InputObject (New-Object PSObject -Property @{ error = [string]$_.Exception.Message }) -Compress
}
[regex]::Replace($json, '[^\x00-\x7F]', { param($m) '\u{0:x4}' -f [int][char]$m.Value })
`

const securityUpdatesCategoryID = "0fa1201d-4330-4fa8-8ae9-b877473b6441"

// flexJSON decodes values that Windows PowerShell's ConvertTo-Json may emit as a single value, an array,
// or (PowerShell 3/4 quirk) {"value": [...], "Count": n}.
func flexJSON(raw json.RawMessage) []json.RawMessage {
	raw = json.RawMessage(strings.TrimSpace(string(raw)))
	if len(raw) == 0 || string(raw) == "null" {
		return nil
	}
	var arr []json.RawMessage
	if json.Unmarshal(raw, &arr) == nil {
		return arr
	}
	var wrapped struct {
		Value json.RawMessage `json:"value"`
		Count *int            `json:"Count"`
	}
	if json.Unmarshal(raw, &wrapped) == nil && wrapped.Count != nil && len(wrapped.Value) > 0 {
		return flexJSON(wrapped.Value)
	}
	return []json.RawMessage{raw}
}

func flexStrings(raw json.RawMessage) []string {
	var out []string
	for _, r := range flexJSON(raw) {
		var s string
		if json.Unmarshal(r, &s) == nil && strings.TrimSpace(s) != "" {
			out = append(out, strings.TrimSpace(s))
		}
	}
	return out
}

// parseWindowsUpdates parses the JSON printed by windowsUpdateScript.
func parseWindowsUpdates(data string) ([]UpdateItem, error) {
	data = strings.TrimSpace(strings.TrimPrefix(data, "\ufeff"))
	if data == "" {
		return []UpdateItem{}, nil
	}
	var top json.RawMessage
	if err := json.Unmarshal([]byte(data), &top); err != nil {
		return nil, err
	}
	var failed struct {
		Error *string `json:"error"`
	}
	if json.Unmarshal(top, &failed) == nil && failed.Error != nil {
		return nil, errors.New(strings.TrimSpace(*failed.Error))
	}
	items := []UpdateItem{}
	for _, r := range flexJSON(top) {
		var u struct {
			Title        string          `json:"Title"`
			KBArticleIDs json.RawMessage `json:"KBArticleIDs"`
			MsrcSeverity string          `json:"MsrcSeverity"`
			CveIDs       json.RawMessage `json:"CveIDs"`
			Categories   json.RawMessage `json:"Categories"`
			CategoryIDs  json.RawMessage `json:"CategoryIDs"`
		}
		if err := json.Unmarshal(r, &u); err != nil {
			return nil, err
		}
		if u.Title == "" {
			continue
		}
		it := UpdateItem{Name: u.Title, Title: u.Title, Severity: strings.TrimSpace(u.MsrcSeverity),
			CVEs: flexStrings(u.CveIDs)}
		if kbs := flexStrings(u.KBArticleIDs); len(kbs) > 0 {
			it.KB = kbs[0]
			if !strings.HasPrefix(strings.ToUpper(it.KB), "KB") {
				it.KB = "KB" + it.KB
			}
		}
		it.AvailableVersion = it.KB
		it.Security = it.Severity != ""
		for _, c := range flexStrings(u.Categories) {
			if strings.Contains(c, "Security") {
				it.Security = true
			}
		}
		for _, c := range flexStrings(u.CategoryIDs) {
			if strings.EqualFold(c, securityUpdatesCategoryID) {
				it.Security = true
			}
		}
		items = append(items, it)
	}
	return items, nil
}

// encodePowerShell encodes a script for -EncodedCommand (base64 of UTF-16LE), which avoids quoting problems.
func encodePowerShell(script string) string {
	units := utf16.Encode([]rune(script))
	b := make([]byte, 2*len(units))
	for i, u := range units {
		binary.LittleEndian.PutUint16(b[2*i:], u)
	}
	return base64.StdEncoding.EncodeToString(b)
}
