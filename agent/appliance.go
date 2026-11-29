package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"
)

// Appliance is a security / network product recognised on this machine (firewall, SIEM, log platform).
type Appliance struct {
	Product string `json:"product"` // pfsense, opnsense, qradar, wazuh, wazuh-agent, splunk, splunk-forwarder
	Version string `json:"version"` // "" when it could not be read
}

func readTrim(path string) string {
	b, err := os.ReadFile(path)
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(b))
}

func exists(path string) bool {
	_, err := os.Stat(path)
	return err == nil
}

var versionRe = regexp.MustCompile(`\d+(?:\.\d+)+`)

// firstVersion returns the first dotted version number in s ("v4.7.2" -> "4.7.2").
func firstVersion(s string) string { return versionRe.FindString(s) }

// isPfSense: /etc/platform holds "pfSense" (also on pfSense Plus).
func isPfSense(root string) bool {
	return strings.Contains(readTrim(filepath.Join(root, "etc/platform")), "pfSense")
}

// pfSenseVersion: /etc/version holds e.g. "2.7.2-RELEASE" -> "2.7.2" ("23.09.1-RELEASE-p1" -> "23.09.1-p1").
func pfSenseVersion(root string) string {
	v := readTrim(filepath.Join(root, "etc/version"))
	if i := strings.IndexByte(v, '\n'); i >= 0 {
		v = strings.TrimSpace(v[:i])
	}
	return strings.Replace(v, "-RELEASE", "", 1)
}

func isOPNsense(root string) bool {
	return exists(filepath.Join(root, "usr/local/opnsense/version/core")) ||
		exists(filepath.Join(root, "usr/local/sbin/opnsense-version"))
}

// opnsenseVersion reads product_version from /usr/local/opnsense/version/core (JSON), e.g. "24.7.5".
func opnsenseVersion(root string) string {
	b, err := os.ReadFile(filepath.Join(root, "usr/local/opnsense/version/core"))
	if err != nil {
		return ""
	}
	var core struct {
		ProductVersion string `json:"product_version"`
	}
	if json.Unmarshal(b, &core) != nil {
		return ""
	}
	return strings.TrimSpace(core.ProductVersion)
}

// splunkVersion reads VERSION= from <home>/etc/splunk.version.
func splunkVersion(home string) string {
	for _, line := range strings.Split(readTrim(filepath.Join(home, "etc/splunk.version")), "\n") {
		if strings.HasPrefix(strings.TrimSpace(line), "VERSION=") {
			return strings.TrimSpace(strings.TrimPrefix(strings.TrimSpace(line), "VERSION="))
		}
	}
	return ""
}

// commandVersion runs a product's own version tool (best effort, short timeout) and returns the first version.
func commandVersion(name string, args ...string) string {
	if !exists(name) {
		return ""
	}
	lines, err := runCommand(15*time.Second, name, args...)
	if err != nil {
		return ""
	}
	return firstVersion(strings.Join(lines, "\n"))
}

// detectAppliances recognises products from files under root ("/" normally; a test folder in tests). Cheap:
// file checks, plus the product's own version tool only when its files did not give the version.
func detectAppliances(root string) []Appliance {
	var out []Appliance
	add := func(product, version string) { out = append(out, Appliance{Product: product, Version: version}) }
	at := func(p string) string { return filepath.Join(root, p) }

	if isPfSense(root) {
		add("pfsense", pfSenseVersion(root))
	}
	if isOPNsense(root) {
		v := opnsenseVersion(root)
		if v == "" {
			v = commandVersion(at("usr/local/sbin/opnsense-version"), "-v")
		}
		add("opnsense", v)
	}
	if exists(at("opt/qradar")) {
		v := ""
		if files, _ := filepath.Glob(at("opt/qradar/conf/ProductVersion*")); len(files) > 0 {
			v = firstVersion(readTrim(files[0]))
		}
		if v == "" {
			v = commandVersion(at("opt/qradar/bin/myver"), "-v")
		}
		add("qradar", v)
	}
	if exists(at("var/ossec/bin/wazuh-control")) {
		// The Wazuh manager and the Wazuh agent share /var/ossec; only the manager has the analysis daemon.
		product := "wazuh-agent"
		if exists(at("var/ossec/bin/wazuh-analysisd")) {
			product = "wazuh"
		}
		v := ""
		for _, line := range strings.Split(readTrim(at("var/ossec/etc/ossec-init.conf")), "\n") {
			if strings.HasPrefix(line, "VERSION=") {
				v = firstVersion(line)
			}
		}
		if v == "" {
			v = commandVersion(at("var/ossec/bin/wazuh-control"), "info", "-v")
		}
		add(product, v)
	}
	if exists(at("opt/splunk/etc/splunk.version")) {
		add("splunk", splunkVersion(at("opt/splunk")))
	}
	if exists(at("opt/splunkforwarder/etc/splunk.version")) || exists(at("opt/splunkforwarder/bin/splunk")) {
		add("splunk-forwarder", splunkVersion(at("opt/splunkforwarder")))
	}
	return out
}
