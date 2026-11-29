package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestWriteFileDurable(t *testing.T) {
	dir := t.TempDir()
	p := filepath.Join(dir, "unit.service")
	if err := os.WriteFile(p, []byte("old"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := writeFileDurable(p, []byte("[Unit]\nDescription=x\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	got, _ := os.ReadFile(p)
	if string(got) != "[Unit]\nDescription=x\n" {
		t.Fatalf("content %q", got)
	}
	if st, _ := os.Stat(p); st.Mode().Perm() != 0o644 {
		t.Fatalf("mode %v", st.Mode().Perm())
	}
	if _, err := os.Stat(p + ".new"); !os.IsNotExist(err) {
		t.Fatal("temporary file left behind")
	}
	// copyFile goes through the same path
	src := filepath.Join(dir, "src")
	_ = os.WriteFile(src, []byte(strings.Repeat("b", 100000)), 0o600)
	dst := filepath.Join(dir, "sub", "bin")
	if err := copyFile(src, dst); err != nil {
		t.Fatal(err)
	}
	if st, _ := os.Stat(dst); st.Size() != 100000 || st.Mode().Perm() != 0o755 {
		t.Fatalf("copy size %d mode %v", st.Size(), st.Mode().Perm())
	}
}
