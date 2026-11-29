package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"testing"
	"time"
)

func signRaw(priv ed25519.PrivateKey, payload string) string {
	return base64.StdEncoding.EncodeToString(ed25519.Sign(priv, []byte(payload)))
}

func sha(data []byte) string { s := sha256.Sum256(data); return hex.EncodeToString(s[:]) }

// fileServer serves /api/agent/files/<name> over TLS and checks the agent's bearer token. It also records task
// progress and results, for the end-to-end test.
type fileServer struct {
	*httptest.Server
	files   map[string][]byte
	mu      sync.Mutex
	results map[string]TaskResult
	output  map[string]string
}

func newFileServer(t *testing.T, files map[string][]byte) (*fileServer, *Client) {
	t.Helper()
	fs := &fileServer{files: files, results: map[string]TaskResult{}, output: map[string]string{}}
	fs.Server = httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer s3cret" {
			http.Error(w, "unauthorized", 401)
			return
		}
		switch {
		case strings.HasPrefix(r.URL.Path, "/api/agent/files/"):
			data, ok := fs.files[strings.TrimPrefix(r.URL.Path, "/api/agent/files/")]
			if !ok {
				http.Error(w, "no such file", 404)
				return
			}
			_, _ = w.Write(data)
		case strings.HasSuffix(r.URL.Path, "/progress"):
			var body map[string]string
			_ = json.NewDecoder(r.Body).Decode(&body)
			fs.mu.Lock()
			fs.output[r.URL.Path] += body["output"]
			fs.mu.Unlock()
			_, _ = w.Write([]byte(`{"cancel": false}`))
		case strings.HasSuffix(r.URL.Path, "/result"):
			var res TaskResult
			_ = json.NewDecoder(r.Body).Decode(&res)
			fs.mu.Lock()
			fs.results[r.URL.Path] = res
			fs.mu.Unlock()
			_, _ = w.Write([]byte(`{}`))
		default:
			http.NotFound(w, r)
		}
	}))
	t.Cleanup(fs.Close)
	fp := sha256.Sum256(fs.Certificate().Raw) // pinned, as for a self-signed vCentral certificate
	c, err := newClient(fs.URL, hex.EncodeToString(fp[:]), "s3cret")
	if err != nil {
		t.Fatal(err)
	}
	return fs, c
}

func TestSafeFileName(t *testing.T) {
	for _, ok := range []string{"setup.msi", "Agent Setup 1.2.exe", "pkg-1.0_1.pkg", "install.sh", "a.deb", "x86_64.rpm"} {
		if _, err := safeFileName(ok); err != nil {
			t.Errorf("%q rejected: %v", ok, err)
		}
	}
	for _, bad := range []string{"", ".", "..", "../x", "a/b", `a\b`, "/etc/passwd", `C:\x.msi`, "x.msi:stream",
		"a..b", "con", "NUL.txt", "name.", " lead", "trail ", "new\nline", "x?.exe", strings.Repeat("a", 201)} {
		if _, err := safeFileName(bad); err == nil {
			t.Errorf("%q accepted", bad)
		}
	}
}

func TestCheckTaskFiles(t *testing.T) {
	good := taskFile{Name: "a.msi", Path: "/api/agent/files/1?run=2", SHA256: sha([]byte("x")), Size: 1}
	if err := checkTaskFiles([]taskFile{good}); err != nil {
		t.Fatal(err)
	}
	cases := map[string]taskFile{
		"dup":      good,
		"sha":      {Name: "b", Path: "/x", SHA256: "abc", Size: 1},
		"size":     {Name: "c", Path: "/x", SHA256: good.SHA256, Size: -1},
		"host":     {Name: "d", Path: "//evil.example/x", SHA256: good.SHA256, Size: 1},
		"relative": {Name: "e", Path: "@evil.example/x", SHA256: good.SHA256, Size: 1},
	}
	for name, f := range cases {
		if err := checkTaskFiles([]taskFile{good, f}); err == nil {
			t.Errorf("%s: accepted", name)
		}
	}
}

func TestFileTimeout(t *testing.T) {
	if got := fileTimeout(0); got != 10*time.Minute {
		t.Fatal(got)
	}
	if got := fileTimeout(8 << 30); got != 10*time.Minute+81*time.Minute {
		t.Fatal(got)
	}
	if humanSize(126353408) != "120.5 MB" {
		t.Fatal(humanSize(126353408))
	}
}

func TestDownloadTaskFiles(t *testing.T) {
	big := bytes.Repeat([]byte("0123456789abcdef"), 300000) // 4.8 MB, more than one copy buffer
	small := []byte("#!/bin/sh\necho hi\n")
	_, c := newFileServer(t, map[string][]byte{"1": big, "2": small})

	dir := t.TempDir()
	var out bytes.Buffer
	files := []taskFile{
		{Name: "setup.msi", Path: "/api/agent/files/1?run=9", SHA256: sha(big), Size: int64(len(big))},
		{Name: "post.sh", Path: "/api/agent/files/2?run=9", SHA256: strings.ToUpper(sha(small)), Size: int64(len(small))},
	}
	paths, err := downloadTaskFiles(c, dir, files, &out, nil)
	if err != nil {
		t.Fatalf("%v\n%s", err, out.String())
	}
	if len(paths) != 2 || paths[0] != filepath.Join(dir, "setup.msi") || paths[1] != filepath.Join(dir, "post.sh") {
		t.Fatalf("paths %v", paths)
	}
	if got, _ := os.ReadFile(paths[0]); !bytes.Equal(got, big) {
		t.Fatal("content differs")
	}
	if !strings.Contains(out.String(), "Downloading setup.msi (4.6 MB)... ok") {
		t.Fatalf("progress: %q", out.String())
	}

	// Checksum mismatch: error, and the file is not left behind.
	dir2 := t.TempDir()
	bad := []taskFile{{Name: "x.msi", Path: "/api/agent/files/2", SHA256: sha([]byte("other")), Size: int64(len(small))}}
	if _, err := downloadTaskFiles(c, dir2, bad, io.Discard, nil); err == nil || !strings.Contains(err.Error(), "checksum mismatch") {
		t.Fatalf("mismatch: %v", err)
	}
	if _, err := os.Stat(filepath.Join(dir2, "x.msi")); !os.IsNotExist(err) {
		t.Fatal("file with a bad checksum left on disk")
	}

	// Bigger than the announced size: refused.
	tooBig := []taskFile{{Name: "y.msi", Path: "/api/agent/files/1", SHA256: sha(big), Size: 1000}}
	if _, err := downloadTaskFiles(c, t.TempDir(), tooBig, io.Discard, nil); err == nil {
		t.Fatal("oversized download accepted")
	}

	// Server error and bad names.
	if _, err := downloadTaskFiles(c, t.TempDir(), []taskFile{{Name: "z", Path: "/api/agent/files/404", SHA256: sha(nil)}}, io.Discard, nil); err == nil {
		t.Fatal("404 accepted")
	}
	if _, err := downloadTaskFiles(c, t.TempDir(), []taskFile{{Name: "../z", Path: "/api/agent/files/2", SHA256: sha(small), Size: 20}}, io.Discard, nil); err == nil {
		t.Fatal("path traversal accepted")
	}

	// Cancelled before it starts.
	cancel := make(chan struct{})
	close(cancel)
	if _, err := downloadTaskFiles(c, t.TempDir(), files, io.Discard, cancel); err != errDownloadCancelled {
		t.Fatalf("cancel: %v", err)
	}
}

func TestVerifyWithFiles(t *testing.T) {
	r, cfg, priv := testRunner(t)
	plain := signed(t, priv, payload(20))
	if strings.Contains(plain.Payload, "files") {
		t.Fatalf("payload without files must not mention them: %s", plain.Payload)
	}
	if p, err := r.verify(cfg, plain); err != nil || len(p.Files) != 0 {
		t.Fatalf("payload without files: %v", err)
	}
	// As the server builds it: raw JSON, signed as is.
	raw := `{"v":1,"run_id":21,"agent_id":"agent-1","kind":"script","shell":"powershell","script":"msiexec /i $env:VCENTRAL_FILE_1 /qn",` +
		`"timeout":600,"issued_at":"","expires_at":"` + time.Now().Add(time.Hour).UTC().Format(time.RFC3339) + `",` +
		`"files":[{"name":"setup.msi","path":"/api/agent/files/12?run=21","sha256":"` + sha([]byte("x")) + `","size":123456}]}`
	st := SignedTask{Payload: raw, Signature: signRaw(priv, raw)}
	p, err := r.verify(cfg, st)
	if err != nil || len(p.Files) != 1 || p.Files[0].Name != "setup.msi" || p.Files[0].Size != 123456 ||
		p.Files[0].Path != "/api/agent/files/12?run=21" {
		t.Fatalf("payload with files: %v %+v", err, p)
	}
	st.Payload = strings.Replace(raw, "12?run=21", "13?run=21", 1)
	if _, err := r.verify(cfg, st); err == nil {
		t.Fatal("tampered file list accepted")
	}
}

// End to end on Linux / FreeBSD: files are downloaded, the script runs in their folder with the variables set,
// the folder is deleted afterwards, and a fresh inventory is requested.
func TestRunScriptWithFiles(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("uses sh")
	}
	data := []byte("payload-bytes\n")
	fs, c := newFileServer(t, map[string][]byte{"5": data})
	taskDir := t.TempDir()
	t.Setenv("VCENTRAL_AGENT_TASK_DIR", taskDir)
	r := newTaskRunner(c, &Config{AgentID: "agent-1"}, filepath.Join(t.TempDir(), "agent.json"))

	p := payload(31)
	p.Shell = "sh"
	p.Script = `echo "dir=$VCENTRAL_FILES_DIR"; echo "pwd=$(pwd)"; cat "$VCENTRAL_FILE_1"`
	p.Files = []taskFile{{Name: "data.bin", Path: "/api/agent/files/5?run=31", SHA256: sha(data), Size: int64(len(data))}}
	r.runScript(&p)

	fs.mu.Lock()
	res := fs.results["/api/agent/tasks/31/result"]
	output := fs.output["/api/agent/tasks/31/progress"] + res.Output
	fs.mu.Unlock()
	dir := filepath.Join(taskDir, "run-31-files")
	if res.ExitCode == nil || *res.ExitCode != 0 || res.Error != "" {
		t.Fatalf("result %+v", res)
	}
	for _, want := range []string{"Downloading data.bin (14 bytes)... ok", "dir=" + dir, "pwd=" + dir, "payload-bytes"} {
		if !strings.Contains(output, want) {
			t.Fatalf("output lacks %q:\n%s", want, output)
		}
	}
	if _, err := os.Stat(dir); !os.IsNotExist(err) {
		t.Fatal("files folder not deleted after the run")
	}
	select {
	case <-r.inventorySoon:
	default:
		t.Fatal("no fresh inventory requested after the task")
	}

	// A bad checksum fails the run and the script does not run.
	p2 := payload(32)
	p2.Script = "echo SHOULD-NOT-RUN"
	p2.Files = []taskFile{{Name: "data.bin", Path: "/api/agent/files/5", SHA256: sha([]byte("x")), Size: int64(len(data))}}
	r.runScript(&p2)
	fs.mu.Lock()
	res2 := fs.results["/api/agent/tasks/32/result"]
	out2 := fs.output["/api/agent/tasks/32/progress"] + res2.Output
	fs.mu.Unlock()
	if !strings.Contains(res2.Error, "checksum mismatch") || res2.ExitCode != nil || strings.Contains(out2, "SHOULD-NOT-RUN") {
		t.Fatalf("bad checksum: %+v", res2)
	}
	if _, err := os.Stat(filepath.Join(taskDir, "run-32-files")); !os.IsNotExist(err) {
		t.Fatal("files folder not deleted after a failed download")
	}
}

func TestStaleFilesRemovedAtStart(t *testing.T) {
	taskDir := t.TempDir()
	stale := filepath.Join(taskDir, "run-7-files")
	_ = os.MkdirAll(stale, 0o700)
	_ = os.WriteFile(filepath.Join(stale, "x.msi"), []byte("x"), 0o600)
	t.Setenv("VCENTRAL_AGENT_TASK_DIR", taskDir)
	newTaskRunner(nil, &Config{}, filepath.Join(t.TempDir(), "agent.json"))
	if _, err := os.Stat(stale); !os.IsNotExist(err) {
		t.Fatal("leftover files folder not removed")
	}
}
