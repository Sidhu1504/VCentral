package main

import (
	"io"
	"os"
	"path/filepath"
)

// writeFileDurable replaces path with data so that a power cut or hard reset can never leave it empty or half
// written: write a temporary file next to it, fsync it, rename it over the old one, then fsync the directory.
// (Without this, a VM powered off soon after an install or update could come back with a 0-byte systemd unit, which
// systemd reports as "masked", or an empty config / binary.)
func writeFileDurable(path string, data []byte, perm os.FileMode) error {
	return replaceDurable(path, perm, func(w io.Writer) error {
		_, err := w.Write(data)
		return err
	})
}

// replaceDurable is writeFileDurable for content produced by fill (e.g. copied from another file).
func replaceDurable(path string, perm os.FileMode, fill func(io.Writer) error) error {
	tmp := path + ".new"
	f, err := os.OpenFile(tmp, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, perm)
	if err != nil {
		return err
	}
	if err := fill(f); err != nil {
		f.Close()
		os.Remove(tmp)
		return err
	}
	if err := f.Sync(); err != nil {
		f.Close()
		os.Remove(tmp)
		return err
	}
	if err := f.Close(); err != nil {
		os.Remove(tmp)
		return err
	}
	if err := os.Chmod(tmp, perm); err != nil { // umask may have narrowed the mode
		os.Remove(tmp)
		return err
	}
	if err := os.Rename(tmp, path); err != nil {
		os.Remove(tmp)
		return err
	}
	syncDir(filepath.Dir(path))
	return nil
}

// syncDir makes a rename in dir durable. Best effort: not supported on Windows, where it is not needed.
func syncDir(dir string) {
	if d, err := os.Open(dir); err == nil {
		_ = d.Sync()
		d.Close()
	}
}
