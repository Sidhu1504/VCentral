package main

import (
	"os"
	"path/filepath"
	"reflect"
	"testing"
)

func writeTree(t *testing.T, root string, files map[string]string) {
	t.Helper()
	for p, content := range files {
		full := filepath.Join(root, p)
		if err := os.MkdirAll(filepath.Dir(full), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(full, []byte(content), 0o644); err != nil {
			t.Fatal(err)
		}
	}
}

func TestDetectAppliances(t *testing.T) {
	if got := detectAppliances(t.TempDir()); got != nil {
		t.Fatalf("empty root: %+v", got)
	}

	pf := t.TempDir()
	writeTree(t, pf, map[string]string{"etc/platform": "pfSense\n", "etc/version": "2.7.2-RELEASE\n"})
	if got := detectAppliances(pf); !reflect.DeepEqual(got, []Appliance{{"pfsense", "2.7.2"}}) {
		t.Fatalf("pfsense: %+v", got)
	}

	opn := t.TempDir()
	writeTree(t, opn, map[string]string{"usr/local/opnsense/version/core": `{"product_name":"OPNsense","product_version":"24.7.5"}`})
	if got := detectAppliances(opn); !reflect.DeepEqual(got, []Appliance{{"opnsense", "24.7.5"}}) {
		t.Fatalf("opnsense: %+v", got)
	}

	siem := t.TempDir()
	writeTree(t, siem, map[string]string{
		"opt/qradar/conf/ProductVersion.conf":    "7.5.0.20231023160130\n",
		"var/ossec/bin/wazuh-control":            "",
		"var/ossec/bin/wazuh-analysisd":          "",
		"var/ossec/etc/ossec-init.conf":          "DIRECTORY=\"/var/ossec\"\nVERSION=\"v4.3.10\"\n",
		"opt/splunk/etc/splunk.version":          "VERSION=9.1.2\nBUILD=b6b9c8185839\n",
		"opt/splunkforwarder/etc/splunk.version": "VERSION=9.0.4\n",
	})
	want := []Appliance{{"qradar", "7.5.0.20231023160130"}, {"wazuh", "4.3.10"}, {"splunk", "9.1.2"}, {"splunk-forwarder", "9.0.4"}}
	if got := detectAppliances(siem); !reflect.DeepEqual(got, want) {
		t.Fatalf("siem: %+v", got)
	}

	agentOnly := t.TempDir()
	writeTree(t, agentOnly, map[string]string{"var/ossec/bin/wazuh-control": ""})
	if got := detectAppliances(agentOnly); !reflect.DeepEqual(got, []Appliance{{"wazuh-agent", ""}}) {
		t.Fatalf("wazuh agent: %+v", got)
	}
	if v := pfSenseVersion(writeVersion(t, "23.09.1-RELEASE-p1")); v != "23.09.1-p1" {
		t.Fatal(v)
	}
}

func writeVersion(t *testing.T, v string) string {
	root := t.TempDir()
	writeTree(t, root, map[string]string{"etc/version": v + "\n"})
	return root
}
