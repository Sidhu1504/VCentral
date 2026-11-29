package main

import (
	"encoding/base64"
	"encoding/json"
	"reflect"
	"strings"
	"sync/atomic"
	"testing"
	"time"
	"unicode/utf16"
)

func TestParseAptUpgradable(t *testing.T) {
	lines := []string{
		"Listing...",
		"openssl/jammy-updates,jammy-security 3.0.2-0ubuntu1.15 amd64 [upgradable from: 3.0.2-0ubuntu1.14]",
		"tzdata/jammy-updates 2024a-0ubuntu0.22.04 all [upgradable from: 2023c-0ubuntu0.22.04.2]",
		"libc6/jammy-security 2.35-0ubuntu3.7 i386 [upgradable from: 2.35-0ubuntu3.6]",
	}
	got := parseAptUpgradable(lines)
	want := []UpdateItem{
		{Name: "openssl", CurrentVersion: "3.0.2-0ubuntu1.14", AvailableVersion: "3.0.2-0ubuntu1.15", Security: true},
		{Name: "tzdata", CurrentVersion: "2023c-0ubuntu0.22.04.2", AvailableVersion: "2024a-0ubuntu0.22.04"},
		{Name: "libc6", CurrentVersion: "2.35-0ubuntu3.6", AvailableVersion: "2.35-0ubuntu3.7", Security: true},
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %+v\nwant %+v", got, want)
	}
	if got := parseAptUpgradable([]string{"Listing..."}); got == nil || len(got) != 0 {
		t.Fatalf("expected empty non-nil list, got %#v", got)
	}
}

func TestParseDnfCheckUpdate(t *testing.T) {
	installed := []Software{
		{Name: "openssl", Version: "1:3.0.7-24.el9", Arch: "x86_64"},
		{Name: "openssl-libs", Version: "1:3.0.7-24.el9", Arch: "x86_64"},
		{Name: "a-very-long-package-name-that-wraps", Version: "1.0-1.el9", Arch: "noarch"},
	}
	lines := []string{
		"openssl.x86_64                       1:3.0.7-25.el9_3           baseos",
		"openssl-libs.x86_64                  1:3.0.7-25.el9_3           baseos",
		"a-very-long-package-name-that-wraps.noarch",
		"                                     1.1-1.el9                  appstream",
		"Security: kernel-core-5.14.0-362.el9.x86_64 is an installed security update",
		"Obsoleting Packages",
		"grub2-tools.x86_64                   1:2.06-70.el9              baseos",
	}
	got := parseDnfCheckUpdate(lines, installed)
	want := []UpdateItem{
		{Name: "openssl", CurrentVersion: "1:3.0.7-24.el9", AvailableVersion: "1:3.0.7-25.el9_3"},
		{Name: "openssl-libs", CurrentVersion: "1:3.0.7-24.el9", AvailableVersion: "1:3.0.7-25.el9_3"},
		{Name: "a-very-long-package-name-that-wraps", CurrentVersion: "1.0-1.el9", AvailableVersion: "1.1-1.el9"},
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %+v\nwant %+v", got, want)
	}
}

func TestParseUpdateinfoAndApply(t *testing.T) {
	lines := []string{
		"RHSA-2024:1234 Moderate/Sec.  openssl-1:3.0.7-25.el9_3.x86_64",
		"RHSA-2024:2000 Important/Sec. openssl-1:3.0.7-25.el9_3.x86_64",
		"RHSA-2024:1235 Important/Sec. openssl-libs-1:3.0.7-25.el9_3.x86_64",
		"RLSA-2024:0001 Critical/Sec.  kernel-5.14.0-362.24.1.el9_3.x86_64",
		"ALSA-2024:0002 security Low curl-7.76.1-26.el9_3.3.x86_64", // dnf5 layout
		"garbage",
	}
	adv := parseUpdateinfo(lines)
	if len(adv) != 5 {
		t.Fatalf("got %d advisories: %+v", len(adv), adv)
	}
	if adv[0].Package != "openssl" || adv[0].Severity != "Moderate" || adv[2].Package != "openssl-libs" ||
		adv[4].Package != "curl" || adv[4].Severity != "Low" {
		t.Fatalf("unexpected advisories %+v", adv)
	}
	items := []UpdateItem{{Name: "openssl"}, {Name: "openssl-libs"}, {Name: "tzdata"}, {Name: "curl"}}
	applyAdvisories(items, adv)
	if !items[0].Security || items[0].Severity != "Important" || items[0].Advisory != "RHSA-2024:2000" {
		t.Fatalf("openssl: %+v", items[0])
	}
	if !items[1].Security || items[1].Advisory != "RHSA-2024:1235" {
		t.Fatalf("openssl-libs: %+v", items[1])
	}
	if items[2].Security || items[2].Advisory != "" {
		t.Fatalf("tzdata: %+v", items[2])
	}
	if !items[3].Security || items[3].Severity != "Low" {
		t.Fatalf("curl: %+v", items[3])
	}
}

func TestParseRPMLines(t *testing.T) {
	lines := []string{
		"openssl\t1:3.0.7-25.el9_3\tRocky Enterprise Software Foundation\topenssl-3.0.7-25.el9_3.src.rpm\tx86_64",
		"bash\t5.1.8-6.el9_1\tRocky Enterprise Software Foundation\tbash-5.1.8-6.el9_1.src.rpm\tx86_64",
		"python3-libs\t3.9.18-1.el9_3\t(none)\tpython3.9-3.9.18-1.el9_3.src.rpm\tx86_64",
		"gpg-pubkey\t350d275d-6279464b\t(none)\t(none)\t(none)",
	}
	got := parseRPMLines(lines)
	want := []Software{
		{Name: "openssl", Version: "1:3.0.7-25.el9_3", Publisher: "Rocky Enterprise Software Foundation", Source: "openssl", Arch: "x86_64"},
		{Name: "bash", Version: "5.1.8-6.el9_1", Publisher: "Rocky Enterprise Software Foundation", Source: "bash", Arch: "x86_64"},
		{Name: "python3-libs", Version: "3.9.18-1.el9_3", Source: "python3.9", Arch: "x86_64"},
		{Name: "gpg-pubkey", Version: "350d275d-6279464b"},
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %+v\nwant %+v", got, want)
	}
	if n := sourceRPMName("kernel-5.14.0-362.24.1.el9_3.nosrc.rpm"); n != "kernel" {
		t.Fatalf("nosrc: %q", n)
	}
	if !strings.Contains(rpmQueryFormat, "%|EPOCH?{%{EPOCH}:}:{}|%{VERSION}-%{RELEASE}") {
		t.Fatalf("rpm query format lost the epoch: %s", rpmQueryFormat)
	}
}

func TestParseDpkgLines(t *testing.T) {
	lines := []string{
		"ii \tlibssl3\t3.0.2-0ubuntu1.14\tUbuntu Developers <x@ubuntu.com>\topenssl\t3.0.2-0ubuntu1.14\tamd64",
		"rc \toldpkg\t1.0\tSomeone\toldpkg\t1.0\tamd64",
		"hi \tlibc6\t2.35-0ubuntu3.6\tUbuntu Developers <x@ubuntu.com>\tglibc\t2.35-0ubuntu3.6\ti386",
	}
	got := parseDpkgLines(lines)
	want := []Software{
		{Name: "libssl3", Version: "3.0.2-0ubuntu1.14", Publisher: "Ubuntu Developers <x@ubuntu.com>", Source: "openssl", SourceVersion: "3.0.2-0ubuntu1.14", Arch: "amd64"},
		{Name: "libc6", Version: "2.35-0ubuntu3.6", Publisher: "Ubuntu Developers <x@ubuntu.com>", Source: "glibc", SourceVersion: "2.35-0ubuntu3.6", Arch: "i386"},
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %+v\nwant %+v", got, want)
	}
}

func TestParseOSRelease(t *testing.T) {
	ubuntu := `PRETTY_NAME="Ubuntu 22.04.4 LTS"
NAME="Ubuntu"
VERSION_ID="22.04"
VERSION="22.04.4 LTS (Jammy Jellyfish)"
VERSION_CODENAME=jammy
ID=ubuntu
ID_LIKE=debian
UBUNTU_CODENAME=jammy
`
	want := &OSRelease{ID: "ubuntu", IDLike: "debian", VersionID: "22.04", VersionCodename: "jammy", PrettyName: "Ubuntu 22.04.4 LTS"}
	if got := parseOSRelease(ubuntu); !reflect.DeepEqual(got, want) {
		t.Fatalf("got %+v", got)
	}
	rocky := "NAME=\"Rocky Linux\"\nID=\"rocky\"\nID_LIKE=\"rhel centos fedora\"\nVERSION_ID=\"9.3\"\n# comment\nPRETTY_NAME='Rocky Linux 9.3 (Blue \"Onyx\")'\n"
	want = &OSRelease{ID: "rocky", IDLike: "rhel centos fedora", VersionID: "9.3", PrettyName: `Rocky Linux 9.3 (Blue "Onyx")`}
	if got := parseOSRelease(rocky); !reflect.DeepEqual(got, want) {
		t.Fatalf("got %+v", got)
	}
	if got := parseOSRelease("PRETTY_NAME=\"Debian \\\"x\\\"\"\n"); got.PrettyName != `Debian "x"` {
		t.Fatalf("escapes: %q", got.PrettyName)
	}
	if parseOSRelease("") != nil {
		t.Fatal("empty os-release should give nil")
	}
	if v := windowsVersionID("10.0.20348.2340 Build 20348.2340"); v != "10.0.20348" {
		t.Fatalf("windowsVersionID: %q", v)
	}
}

func TestParseWindowsUpdates(t *testing.T) {
	sample := `[{"Title":"2024-03 Cumulative Update for Microsoft server operating system version 21H2 for x64-based Systems (KB5035857)",` +
		`"KBArticleIDs":["5035857"],"MsrcSeverity":"Critical","CveIDs":["CVE-2024-21407","CVE-2024-21408"],` +
		`"Categories":["Security Updates","Microsoft Server operating system-21H2"],"CategoryIDs":["0fa1201d-4330-4fa8-8ae9-b877473b6441"]},` +
		`{"Title":"Windows Malicious Software Removal Tool x64 - v5.122 (KB890830)","KBArticleIDs":"890830","MsrcSeverity":"",` +
		`"CveIDs":[],"Categories":{"value":["Update Rollups"],"Count":1},"CategoryIDs":[]},` +
		`{"Title":"Mise à jour de sécurité (KB5034439)","KBArticleIDs":["5034439"],"MsrcSeverity":"",` +
		`"CveIDs":[],"Categories":["Mises a jour"],"CategoryIDs":["0FA1201D-4330-4FA8-8AE9-B877473B6441"]}]`
	got, err := parseWindowsUpdates(sample)
	if err != nil {
		t.Fatal(err)
	}
	if len(got) != 3 {
		t.Fatalf("got %d items", len(got))
	}
	a := got[0]
	if a.KB != "KB5035857" || a.AvailableVersion != "KB5035857" || !a.Security || a.Severity != "Critical" ||
		!reflect.DeepEqual(a.CVEs, []string{"CVE-2024-21407", "CVE-2024-21408"}) || a.Name != a.Title {
		t.Fatalf("first: %+v", a)
	}
	if b := got[1]; b.KB != "KB890830" || b.Security || b.CVEs != nil {
		t.Fatalf("second: %+v", b)
	}
	if c := got[2]; !c.Security || c.Title != "Mise à jour de sécurité (KB5034439)" {
		t.Fatalf("third: %+v", c)
	}

	// PowerShell 3/4 wraps arrays; a single update may come back as a bare object.
	single, err := parseWindowsUpdates(`{"Title":"X (KB1)","KBArticleIDs":"1","MsrcSeverity":"Important","CveIDs":"CVE-2024-1","Categories":"Updates"}`)
	if err != nil || len(single) != 1 || !single[0].Security || !reflect.DeepEqual(single[0].CVEs, []string{"CVE-2024-1"}) {
		t.Fatalf("single: %+v %v", single, err)
	}
	wrapped, err := parseWindowsUpdates(`{"value":[{"Title":"A","KBArticleIDs":[]},{"Title":"B"}],"Count":2}`)
	if err != nil || len(wrapped) != 2 {
		t.Fatalf("wrapped: %+v %v", wrapped, err)
	}
	if empty, err := parseWindowsUpdates("[]\n"); err != nil || empty == nil || len(empty) != 0 {
		t.Fatalf("empty: %#v %v", empty, err)
	}
	if _, err := parseWindowsUpdates(`{"error":"Exception from HRESULT: 0x8024402C"}`); err == nil || !strings.Contains(err.Error(), "8024402C") {
		t.Fatalf("error not reported: %v", err)
	}
}

func TestParseZypperUpdates(t *testing.T) {
	out := `<?xml version='1.0'?>
<stream>
<update-status version="0.6">
<update-list>
<update kind="package" name="openssl-3" edition="3.0.8-150500.5.27.1" arch="x86_64" edition-old="3.0.8-150500.5.20.1">
<summary>Secure Sockets and Transport Layer Security</summary>
<source url="http://example" alias="repo-sle-update"/>
</update>
</update-list>
</update-status>
</stream>`
	got, err := parseZypperUpdates(out)
	if err != nil {
		t.Fatal(err)
	}
	want := []UpdateItem{{Name: "openssl-3", CurrentVersion: "3.0.8-150500.5.20.1", AvailableVersion: "3.0.8-150500.5.27.1",
		Title: "Secure Sockets and Transport Layer Security"}}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %+v", got)
	}
}

func TestEncodePowerShell(t *testing.T) {
	b, err := base64.StdEncoding.DecodeString(encodePowerShell("Write-Output 'é'"))
	if err != nil {
		t.Fatal(err)
	}
	u := make([]uint16, len(b)/2)
	for i := range u {
		u[i] = uint16(b[2*i]) | uint16(b[2*i+1])<<8
	}
	if s := string(utf16.Decode(u)); s != "Write-Output 'é'" {
		t.Fatalf("round trip: %q", s)
	}
}

func TestUpdatesJSONShape(t *testing.T) {
	u := &Updates{Manager: "apt", CheckedAt: "2024-01-01T00:00:00Z", Items: []UpdateItem{{Name: "x", AvailableVersion: "2"}}}
	b, _ := json.Marshal(u)
	want := `{"manager":"apt","checked_at":"2024-01-01T00:00:00Z","items":[{"name":"x","available_version":"2","security":false}]}`
	if string(b) != want {
		t.Fatalf("got %s", b)
	}
}

func TestUpdatesCheckerCadence(t *testing.T) {
	var calls int32
	release := make(chan struct{})
	c := &updatesChecker{minInterval: time.Hour, check: func([]Software) *Updates {
		atomic.AddInt32(&calls, 1)
		<-release
		return &Updates{Manager: "test"}
	}}
	if c.get(nil) != nil { // starts the check in the background, nothing cached yet
		t.Fatal("expected no result before the first check finished")
	}
	for i := 0; i < 500 && atomic.LoadInt32(&calls) == 0; i++ {
		time.Sleep(time.Millisecond)
	}
	if c.get(nil) != nil || atomic.LoadInt32(&calls) != 1 {
		t.Fatal("a running check must not be started twice")
	}
	close(release)
	deadline := time.Now().Add(5 * time.Second)
	for {
		if r := c.get(nil); r != nil {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("result never cached")
		}
		time.Sleep(10 * time.Millisecond)
	}
	if atomic.LoadInt32(&calls) != 1 {
		t.Fatalf("minInterval not respected: %d calls", calls)
	}

	// With a wait, a fast check is returned by the same call.
	fast := &updatesChecker{wait: 5 * time.Second, check: func([]Software) *Updates { return &Updates{Manager: "apt"} }}
	if r := fast.get(nil); r == nil || r.Manager != "apt" {
		t.Fatalf("fast: %+v", r)
	}
}

// After a script task: the cached result is dropped, a fresh check starts even within minInterval, a check that
// was already running is repeated, and a result that arrives after the inventory went out is announced on ready().
func TestUpdatesCheckerInvalidate(t *testing.T) {
	var calls int32
	release := make(chan struct{}, 10)
	c := &updatesChecker{minInterval: 6 * time.Hour, check: func([]Software) *Updates {
		n := atomic.AddInt32(&calls, 1)
		<-release
		return &Updates{Manager: "test", CheckedAt: string(rune('0' + n))}
	}}
	waitResult := func(want string) {
		t.Helper()
		select {
		case <-c.ready():
		case <-time.After(5 * time.Second):
			t.Fatal("result not announced on ready()")
		}
		if r := c.get(nil); r == nil || r.CheckedAt != want {
			t.Fatalf("want result %s, got %+v", want, r)
		}
	}
	c.get(nil) // check 1 starts (Windows-style: no wait)
	release <- struct{}{}
	waitResult("1")
	if c.get(nil) == nil || atomic.LoadInt32(&calls) != 1 {
		t.Fatal("minInterval must still apply without invalidate")
	}

	c.invalidate() // a script task finished
	if r := c.get(nil); r != nil {
		t.Fatalf("stale result still sent: %+v", r)
	}
	for i := 0; i < 500 && atomic.LoadInt32(&calls) < 2; i++ {
		time.Sleep(time.Millisecond)
	}
	// Another task finishes while check 2 runs: check 2's result is stale, check 3 runs automatically.
	c.invalidate()
	release <- struct{}{}
	release <- struct{}{}
	waitResult("3")
	if atomic.LoadInt32(&calls) != 3 {
		t.Fatalf("calls %d", calls)
	}

	// A check whose result the same inventory carries (Linux-style wait) is not announced again.
	fast := &updatesChecker{wait: 5 * time.Second, check: func([]Software) *Updates { return &Updates{Manager: "apt"} }}
	if r := fast.get(nil); r == nil {
		t.Fatal("fast: no result")
	}
	select {
	case <-fast.ready():
		t.Fatal("result already sent, but announced again")
	default:
	}
}
