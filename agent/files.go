package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/shirou/gopsutil/v3/disk"
)

// taskFile is a file (installer, package, helper script) attached to a script task. It is downloaded from
// vCentral before the script runs. It is part of the signed payload, so its name, URL and checksum are as
// trusted as the script itself.
type taskFile struct {
	Name   string `json:"name"`
	Path   string `json:"path"`   // server-relative URL, e.g. /api/agent/files/12?run=345
	SHA256 string `json:"sha256"` // hex
	Size   int64  `json:"size"`   // bytes; a bigger download is refused
}

const maxTaskFileSize = 64 << 30 // sanity limit; vCentral allows up to 8 GB

var windowsReservedNames = map[string]bool{"CON": true, "PRN": true, "AUX": true, "NUL": true,
	"COM1": true, "COM2": true, "COM3": true, "COM4": true, "COM5": true, "COM6": true, "COM7": true, "COM8": true, "COM9": true,
	"LPT1": true, "LPT2": true, "LPT3": true, "LPT4": true, "LPT5": true, "LPT6": true, "LPT7": true, "LPT8": true, "LPT9": true}

// safeFileName accepts only a plain file name that is the same on Linux, FreeBSD and Windows: no directories,
// no "..", no characters Windows treats specially (":" would create an alternate data stream).
func safeFileName(name string) (string, error) {
	bad := func() (string, error) { return "", fmt.Errorf("invalid file name %q", name) }
	if name == "" || len(name) > 200 || name == "." || name == ".." || strings.Contains(name, "..") {
		return bad()
	}
	if strings.ContainsAny(name, "/\\:*?\"<>|") || strings.TrimSpace(name) != name || strings.HasSuffix(name, ".") {
		return bad()
	}
	for _, r := range name {
		if r < 0x20 || r == 0x7f {
			return bad()
		}
	}
	if filepath.Base(name) != name {
		return bad()
	}
	stem := strings.ToUpper(name)
	if i := strings.IndexByte(stem, '.'); i >= 0 {
		stem = stem[:i]
	}
	if windowsReservedNames[stem] {
		return bad()
	}
	return name, nil
}

// checkTaskFiles validates the list before anything is downloaded.
func checkTaskFiles(files []taskFile) error {
	seen := map[string]bool{}
	for _, f := range files {
		if _, err := safeFileName(f.Name); err != nil {
			return err
		}
		if seen[strings.ToLower(f.Name)] {
			return fmt.Errorf("file %q is attached twice", f.Name)
		}
		seen[strings.ToLower(f.Name)] = true
		if sum, err := hex.DecodeString(f.SHA256); err != nil || len(sum) != sha256.Size {
			return fmt.Errorf("file %q has no valid SHA-256 checksum", f.Name)
		}
		if f.Size < 0 || f.Size > maxTaskFileSize {
			return fmt.Errorf("file %q has an invalid size %d", f.Name, f.Size)
		}
		if !strings.HasPrefix(f.Path, "/") || strings.HasPrefix(f.Path, "//") {
			return fmt.Errorf("file %q has an invalid download path", f.Name)
		}
	}
	return nil
}

// fileTimeout: 10 minutes plus 1 minute per 100 MB.
func fileTimeout(size int64) time.Duration {
	return 10*time.Minute + time.Duration(size/(100<<20))*time.Minute
}

func humanSize(n int64) string {
	switch {
	case n >= 1<<30:
		return fmt.Sprintf("%.1f GB", float64(n)/(1<<30))
	case n >= 1<<20:
		return fmt.Sprintf("%.1f MB", float64(n)/(1<<20))
	case n >= 1<<10:
		return fmt.Sprintf("%.1f KB", float64(n)/(1<<10))
	}
	return fmt.Sprintf("%d bytes", n)
}

// DownloadToFile streams a file from the server (same pinned, authenticated connection as Download) into a new
// file at dest, never holding it in memory. It returns the SHA-256 (hex) and the size. More than maxSize bytes
// is an error. On any error dest is removed.
func (c *Client) DownloadToFile(ctx context.Context, path, dest string, maxSize int64) (string, int64, error) {
	if !strings.HasPrefix(path, "/") || strings.HasPrefix(path, "//") {
		return "", 0, fmt.Errorf("invalid download path %q", path)
	}
	req, err := http.NewRequestWithContext(ctx, "GET", c.server+path, nil)
	if err != nil {
		return "", 0, err
	}
	req.Header.Set("User-Agent", "vcentral-agent/"+Version)
	req.Header.Set("Authorization", "Bearer "+c.secret)
	client := *c.http
	client.Timeout = 0 // the context limits the whole download
	resp, err := client.Do(req)
	if err != nil {
		return "", 0, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		detail, _ := io.ReadAll(io.LimitReader(resp.Body, 300))
		msg := strings.TrimSpace(string(detail))
		if msg == "" {
			msg = "download failed"
		}
		return "", 0, &apiError{Status: resp.StatusCode, Detail: msg}
	}
	if resp.ContentLength > maxSize {
		return "", 0, fmt.Errorf("server sent %s, more than the expected %s", humanSize(resp.ContentLength), humanSize(maxSize))
	}
	f, err := os.OpenFile(dest, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o700)
	if err != nil {
		return "", 0, err
	}
	h := sha256.New()
	n, err := io.CopyBuffer(io.MultiWriter(f, h), io.LimitReader(resp.Body, maxSize+1), make([]byte, 1<<20))
	if cerr := f.Close(); err == nil {
		err = cerr
	}
	if err == nil && n > maxSize {
		err = fmt.Errorf("download is larger than the expected %s", humanSize(maxSize))
	}
	if err != nil {
		os.Remove(dest)
		if ctx.Err() != nil {
			err = ctx.Err()
		}
		return "", n, err
	}
	return hex.EncodeToString(h.Sum(nil)), n, nil
}

var errDownloadCancelled = errors.New("cancelled")

// downloadTaskFiles downloads every file into dir (which must exist and be private), checking size and SHA-256,
// and writes one progress line per file to out. Returns the full paths in the order given. cancel aborts.
func downloadTaskFiles(c *Client, dir string, files []taskFile, out io.Writer, cancel <-chan struct{}) ([]string, error) {
	if err := checkTaskFiles(files); err != nil {
		return nil, err
	}
	var total int64
	for _, f := range files {
		total += f.Size
	}
	if u, err := disk.Usage(dir); err == nil && u.Free < uint64(total)+(64<<20) {
		return nil, fmt.Errorf("not enough free disk space in %s for the attached files (%s needed, %s free)",
			dir, humanSize(total), humanSize(int64(u.Free)))
	}
	paths := make([]string, 0, len(files))
	for _, f := range files {
		dest := filepath.Join(dir, f.Name)
		fmt.Fprintf(out, "Downloading %s (%s)... ", f.Name, humanSize(f.Size))
		ctx, stop := context.WithTimeout(context.Background(), fileTimeout(f.Size))
		watchDone := make(chan struct{})
		go func() {
			select {
			case <-cancel:
				stop()
			case <-watchDone:
			}
		}()
		start := time.Now()
		sum, n, err := c.DownloadToFile(ctx, f.Path, dest, f.Size)
		timedOut := ctx.Err() == context.DeadlineExceeded
		close(watchDone)
		stop()
		select {
		case <-cancel:
			fmt.Fprintln(out, "cancelled")
			return nil, errDownloadCancelled
		default:
		}
		if err != nil {
			fmt.Fprintln(out, "failed")
			if timedOut {
				err = fmt.Errorf("timed out after %s", fileTimeout(f.Size))
			}
			return nil, fmt.Errorf("download of %s failed: %v", f.Name, err)
		}
		if !strings.EqualFold(sum, f.SHA256) {
			os.Remove(dest)
			fmt.Fprintln(out, "checksum mismatch")
			return nil, fmt.Errorf("checksum mismatch for %s (got sha256 %s…, %s; expected %s…, %s); the script was not run",
				f.Name, sum[:12], humanSize(n), strings.ToLower(f.SHA256[:12]), humanSize(f.Size))
		}
		fmt.Fprintf(out, "ok (%s)\n", time.Since(start).Round(time.Second))
		paths = append(paths, dest)
	}
	return paths, nil
}

// removeAllRetry deletes a directory, retrying for a while: on Windows an installer that just exited (or a
// process it started) can still hold a file open for a few seconds.
func removeAllRetry(dir string) error {
	var err error
	for i := 0; i < 6; i++ {
		if err = os.RemoveAll(dir); err == nil {
			return nil
		}
		time.Sleep(2 * time.Second)
	}
	return err
}
