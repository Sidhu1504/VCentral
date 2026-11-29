package main

import (
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"path/filepath"
	"strings"
	"testing"
)

func newKey(t *testing.T) (string, string, ed25519.PrivateKey) {
	t.Helper()
	pub, priv, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	sum := sha256.Sum256(pub)
	return base64.StdEncoding.EncodeToString(pub), hex.EncodeToString(sum[:]), priv
}

func TestTaskKeyFingerprint(t *testing.T) {
	key, fp, _ := newKey(t)
	got, err := taskKeyFingerprint(key)
	if err != nil || got != fp {
		t.Fatalf("fingerprint = %q, %v; want %q", got, err, fp)
	}
	if _, err := taskKeyFingerprint("not base64!"); err == nil {
		t.Fatal("invalid key accepted")
	}
	if _, err := taskKeyFingerprint(base64.StdEncoding.EncodeToString([]byte("short"))); err == nil {
		t.Fatal("key of the wrong size accepted")
	}
}

func TestParseTaskKeyFP(t *testing.T) {
	_, fp, _ := newKey(t)
	if got, err := parseTaskKeyFP(""); err != nil || got != "" {
		t.Fatalf("empty pin: %q, %v", got, err)
	}
	var colons []string
	for i := 0; i < len(fp); i += 2 {
		colons = append(colons, strings.ToUpper(fp[i:i+2]))
	}
	for _, in := range []string{fp, strings.ToUpper(fp), "sha256:" + strings.Join(colons, ":"), " " + fp + " "} {
		if got, err := parseTaskKeyFP(in); err != nil || got != fp {
			t.Fatalf("parseTaskKeyFP(%q) = %q, %v", in, got, err)
		}
	}
	for _, bad := range []string{"abc", fp[:62], fp + "00", strings.Repeat("zz", 32)} {
		if _, err := parseTaskKeyFP(bad); err == nil {
			t.Fatalf("parseTaskKeyFP(%q) accepted", bad)
		}
	}
}

func TestCheckTaskKey(t *testing.T) {
	key, fp, _ := newKey(t)
	other, _, _ := newKey(t)
	if err := checkTaskKey(fp, key); err != nil {
		t.Fatalf("matching key refused: %v", err)
	}
	if err := checkTaskKey("", other); err != nil {
		t.Fatalf("no pin (trust on first use) refused a key: %v", err)
	}
	if err := checkTaskKey(fp, other); err == nil || !strings.Contains(err.Error(), "does not match") {
		t.Fatalf("other key accepted under the pin: %v", err)
	}
}

func pinnedRunner(t *testing.T, pin string) (*TaskRunner, *Config) {
	cfg := &Config{Server: "https://v", AgentID: "agent-1", Secret: "s", TaskKeyFP: pin}
	path := filepath.Join(t.TempDir(), "agent.json")
	return newTaskRunner(nil, cfg, path), cfg
}

func TestLearnTaskKeyPinned(t *testing.T) {
	key, fp, priv := newKey(t)
	evil, _, evilPriv := newKey(t)

	// A different key (e.g. from an intercepting proxy) is never stored, and its tasks are refused.
	r, cfg := pinnedRunner(t, fp)
	r.learnTaskKey(cfg, evil)
	if cfg.TaskKey != "" {
		t.Fatal("key not matching the pin was stored")
	}
	if _, err := r.verify(cfg, signed(t, evilPriv, payload(1))); err == nil {
		t.Fatal("task signed with the wrong key accepted")
	}

	// The genuine key is stored and its tasks run; the pin and the key survive a reload.
	r.learnTaskKey(cfg, key)
	if cfg.TaskKey != key {
		t.Fatal("matching key was not stored")
	}
	if _, err := r.verify(cfg, signed(t, priv, payload(2))); err != nil {
		t.Fatalf("genuine task refused: %v", err)
	}
	saved, err := loadConfig(r.cfgPath)
	if err != nil || saved.TaskKey != key || saved.TaskKeyFP != fp {
		t.Fatalf("saved config: %+v, %v", saved, err)
	}

	// Once stored, the key never changes.
	r.learnTaskKey(cfg, evil)
	if cfg.TaskKey != key {
		t.Fatal("stored key was replaced")
	}
}

func TestVerifyRefusesStoredKeyNotMatchingPin(t *testing.T) {
	_, fp, _ := newKey(t)
	evil, _, evilPriv := newKey(t)
	r, cfg := pinnedRunner(t, fp)
	cfg.TaskKey = evil // e.g. config edited, or learned before the pin was added
	if _, err := r.verify(cfg, signed(t, evilPriv, payload(3))); err == nil || !strings.Contains(err.Error(), "does not match") {
		t.Fatalf("task signed with a key not matching the pin accepted: %v", err)
	}
}

func TestLearnTaskKeyUnpinnedKeepsTOFU(t *testing.T) {
	key, _, priv := newKey(t)
	other, _, _ := newKey(t)
	r, cfg := pinnedRunner(t, "") // old config without task_key_fp
	r.learnTaskKey(cfg, key)
	if cfg.TaskKey != key {
		t.Fatal("first key not trusted without a pin")
	}
	if _, err := r.verify(cfg, signed(t, priv, payload(4))); err != nil {
		t.Fatalf("task refused: %v", err)
	}
	r.learnTaskKey(cfg, other)
	if cfg.TaskKey != key {
		t.Fatal("key changed after first use")
	}
}

func TestEnrollFlagsTaskKeyFP(t *testing.T) {
	_, fp, _ := newKey(t)
	o, err := enrollFlags("install", []string{"--server", "https://v", "--token", "vct_x", "--task-key-fp", strings.ToUpper(fp)}, false)
	if err != nil || o.taskKeyFP != fp {
		t.Fatalf("enrollFlags: %+v, %v", o, err)
	}
	if _, err := enrollFlags("install", []string{"--server", "https://v", "--token", "vct_x", "--task-key-fp", "nope"}, false); err == nil {
		t.Fatal("invalid --task-key-fp accepted")
	}
	if o, err := enrollFlags("install", []string{"--server", "https://v", "--token", "vct_x"}, false); err != nil || o.taskKeyFP != "" {
		t.Fatalf("without --task-key-fp: %+v, %v", o, err)
	}
}

func TestCheckPrivateSDDL(t *testing.T) {
	ok := []string{
		"O:BAD:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)",
		"O:SYD:AI(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)",
		"O:S-1-5-32-544D:P(A;OICI;FA;;;S-1-5-18)(D;;FA;;;WD)",
		"O:BAG:SYD:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)",
		"O:BAD:P",
	}
	for _, s := range ok {
		if err := checkPrivateSDDL(s); err != nil {
			t.Errorf("%s refused: %v", s, err)
		}
	}
	bad := []string{
		"O:S-1-5-21-1-2-3-1001D:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)", // pre-created by a local user
		"O:BUD:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)",
		"O:BAD:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FR;;;S-1-5-21-1-2-3-1001)",
		"O:BAD:AI(A;OICIID;FA;;;SY)(A;OICIID;0x1200a9;;;BU)(A;CIIOID;GA;;;CO)", // inherits %ProgramData%
		"O:BAD:PAI(A;OICI;FA;;;SY)(A;;FA;;;OW)",
		"O:BAD:NO_ACCESS_CONTROL",
		"O:BA",
		"D:PAI(A;OICI;FA;;;SY)",
		"garbage",
	}
	for _, s := range bad {
		if err := checkPrivateSDDL(s); err == nil {
			t.Errorf("%s accepted", s)
		}
	}
}
