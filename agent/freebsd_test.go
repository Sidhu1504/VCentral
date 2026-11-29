package main

import (
	"encoding/json"
	"reflect"
	"strings"
	"testing"
)

func TestParsePkgUpgrade(t *testing.T) {
	out := `Updating FreeBSD repository catalogue...
FreeBSD repository is up to date.
All repositories are up to date.
Checking for upgrades (3 candidates): ... done
Processing candidates (3 candidates): ... done
The following 4 package(s) will be affected (of 0 checked):

New packages to be INSTALLED:
	libidn2: 2.3.4 [FreeBSD]

Installed packages to be UPGRADED:
	curl: 8.4.0 -> 8.5.0 [FreeBSD]
	openssl: 3.0.12,1 -> 3.0.13,1 [FreeBSD]
	py311-requests: 2.31.0 -> 2.31.0_1

Installed packages to be DOWNGRADED:
	foo: 2.0 -> 1.0 [FreeBSD]

Installed packages to be REINSTALLED:
	pkg-1.20.9 [FreeBSD] (options changed)

Number of packages to be installed: 1
Number of packages to be upgraded: 3

12 MiB to be downloaded.`
	lines := splitLines(out)
	got := parsePkgUpgrade(lines)
	want := []UpdateItem{
		{Name: "curl", CurrentVersion: "8.4.0", AvailableVersion: "8.5.0"},
		{Name: "openssl", CurrentVersion: "3.0.12,1", AvailableVersion: "3.0.13,1"},
		{Name: "py311-requests", CurrentVersion: "2.31.0", AvailableVersion: "2.31.0_1"},
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %+v", got)
	}
	if !pkgUpgradeOK(lines, 1) {
		t.Fatal("exit 1 with a plan must count as success")
	}
	if !pkgUpgradeOK(splitLines("Checking for upgrades (0 candidates): done\nYour packages are up to date."), 0) {
		t.Fatal("up to date")
	}
	if pkgUpgradeOK(splitLines("pkg: Repository FreeBSD cannot be opened. 'pkg update' required"), 1) {
		t.Fatal("repository failure must be an error")
	}
	if got := parsePkgUpgrade(splitLines("Your packages are up to date.")); got == nil || len(got) != 0 {
		t.Fatalf("expected empty non-nil, got %#v", got)
	}
}

const pkgAuditOutput = `Fetching vuln.xml.xz: 100%    1 MiB   1.0MB/s    00:01
curl-8.4.0 is vulnerable:
  curl -- SOCKS5 heap buffer overflow
  CVE: CVE-2023-38546
  CVE: CVE-2023-38545
  WWW: https://vuxml.FreeBSD.org/freebsd/d6c19e8c-6806-11ee-9464-b42e991fc52e.html

  curl -- cookie injection
  CVE: CVE-2023-38546
  WWW: https://vuxml.FreeBSD.org/freebsd/aaaa0000-6806-11ee-9464-b42e991fc52e.html

sudo-1.9.14p3 is vulnerable:
sudo -- Rowhammer protection
CVE: CVE-2023-42465
WWW: https://vuxml.FreeBSD.org/freebsd/1b2a8e8a-9ae9-11ee-b1b8-00163e5d0b9d.html

3 problem(s) in 2 installed package(s) found.`

func TestParsePkgAudit(t *testing.T) {
	got := parsePkgAudit(splitLines(pkgAuditOutput))
	want := []pkgVuln{
		{Name: "curl", Version: "8.4.0", ID: "d6c19e8c-6806-11ee-9464-b42e991fc52e", Title: "curl -- SOCKS5 heap buffer overflow",
			CVEs: []string{"CVE-2023-38546", "CVE-2023-38545"}},
		{Name: "curl", Version: "8.4.0", ID: "aaaa0000-6806-11ee-9464-b42e991fc52e", Title: "curl -- cookie injection",
			CVEs: []string{"CVE-2023-38546"}},
		{Name: "sudo", Version: "1.9.14p3", ID: "1b2a8e8a-9ae9-11ee-b1b8-00163e5d0b9d", Title: "sudo -- Rowhammer protection",
			CVEs: []string{"CVE-2023-42465"}},
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %+v", got)
	}
	if got := parsePkgAudit(splitLines("0 problem(s) in 0 installed package(s) found.")); len(got) != 0 {
		t.Fatalf("clean: %+v", got)
	}
}

func TestMergePkgUpdates(t *testing.T) {
	upgrades := []UpdateItem{{Name: "curl", CurrentVersion: "8.4.0", AvailableVersion: "8.5.0"},
		{Name: "tzdata", CurrentVersion: "2023c", AvailableVersion: "2024a"}}
	got := mergePkgUpdates(upgrades, parsePkgAudit(splitLines(pkgAuditOutput)))
	want := []UpdateItem{
		{Name: "curl", CurrentVersion: "8.4.0", AvailableVersion: "8.5.0", Security: true, Advisory: "d6c19e8c-6806-11ee-9464-b42e991fc52e",
			Title: "curl -- SOCKS5 heap buffer overflow; curl -- cookie injection", CVEs: []string{"CVE-2023-38546", "CVE-2023-38545"}},
		{Name: "tzdata", CurrentVersion: "2023c", AvailableVersion: "2024a"},
		{Name: "sudo", CurrentVersion: "1.9.14p3", Security: true, Advisory: "1b2a8e8a-9ae9-11ee-b1b8-00163e5d0b9d",
			Title: "sudo -- Rowhammer protection", CVEs: []string{"CVE-2023-42465"}},
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %+v\nwant %+v", got, want)
	}
	if upgrades[0].Security {
		t.Fatal("input modified")
	}
	b, _ := json.Marshal(Updates{Manager: "pkg", Items: got[2:]})
	if !strings.Contains(string(b), `{"name":"sudo","current_version":"1.9.14p3","available_version":"","security":true,`+
		`"advisory":"1b2a8e8a-9ae9-11ee-b1b8-00163e5d0b9d","title":"sudo -- Rowhammer protection","cves":["CVE-2023-42465"]}`) {
		t.Fatalf("json: %s", b)
	}
}

func TestParsePkgQuery(t *testing.T) {
	got := parsePkgQuery([]string{"curl\t8.5.0\tftp/curl\tFreeBSD:14:amd64\tsunpoet@FreeBSD.org",
		"ca_root_nss\t3.93\tsecurity/ca_root_nss\tFreeBSD:14:*\tports@FreeBSD.org", "old\t1.0\tx/old\tfreebsd:11:x86:64\tm"})
	want := []Software{
		{Name: "curl", Version: "8.5.0", Source: "ftp/curl", Arch: "amd64", Publisher: "sunpoet@FreeBSD.org"},
		{Name: "ca_root_nss", Version: "3.93", Source: "security/ca_root_nss", Publisher: "ports@FreeBSD.org"},
		{Name: "old", Version: "1.0", Source: "x/old", Arch: "amd64", Publisher: "m"},
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %+v", got)
	}
}

func TestParseSockstat(t *testing.T) {
	out := `USER     COMMAND    PID   FD  PROTO  LOCAL ADDRESS         FOREIGN ADDRESS
root     sshd       812   4   tcp6   *:22                  *:*
root     sshd       812   5   tcp4   *:22                  *:*
www      nginx      900   6   tcp4   192.168.1.1:443       *:*
unbound  unbound    77    3   tcp6   ::1:953               *:*
?        ?          ?     ?   tcp46  *:2049                *:*
root     syslogd    300   7   udp4   *:514                 *:*`
	got := parseSockstat(splitLines(out))
	want := []ListeningPort{
		{Proto: "tcp", Address: "::", Port: 22, PID: 812, Process: "sshd"},
		{Proto: "tcp", Address: "0.0.0.0", Port: 22, PID: 812, Process: "sshd"},
		{Proto: "tcp", Address: "192.168.1.1", Port: 443, PID: 900, Process: "nginx"},
		{Proto: "tcp", Address: "::1", Port: 953, PID: 77, Process: "unbound"},
		{Proto: "tcp", Address: "::", Port: 2049},
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %+v", got)
	}
}

func TestParseServiceEnabled(t *testing.T) {
	got := parseServiceEnabled([]string{"/etc/rc.d/hostid", "/etc/rc.d/sshd", "/usr/local/etc/rc.d/vcentral_agent", "garbage"})
	if len(got) != 3 || got[1] != (Service{Name: "sshd", State: "enabled", StartMode: "enabled"}) {
		t.Fatalf("got %+v", got)
	}
}
