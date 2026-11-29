//go:build linux || freebsd

package main

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
)

// scriptInterpreter: "sh" is /bin/sh; "bash" is bash where installed (/usr/local/bin/bash on FreeBSD), else /bin/sh.
func scriptInterpreter(shell string) string {
	if shell == "bash" {
		for _, p := range []string{"/bin/bash", "/usr/bin/bash", "/usr/local/bin/bash"} {
			if st, err := os.Stat(p); err == nil && !st.IsDir() {
				return p
			}
		}
		if p, err := exec.LookPath("bash"); err == nil {
			return p
		}
	}
	return "/bin/sh"
}

// prepareScript writes the script to a private file and returns the command that runs it.
// The command gets its own process group so a timeout or cancel can stop everything it started.
func prepareScript(dir string, id int64, shell, script string) (*exec.Cmd, string, error) {
	if shell != "bash" && shell != "sh" {
		return nil, "", fmt.Errorf("shell %q is not supported on this system (use bash or sh)", shell)
	}
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, "", err
	}
	path := filepath.Join(dir, fmt.Sprintf("task-%d.sh", id))
	if err := os.WriteFile(path, []byte(script), 0o700); err != nil {
		return nil, "", err
	}
	cmd := exec.Command(scriptInterpreter(shell), path)
	cmd.Dir = dir
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	cmd.Env = append(os.Environ(), "VCENTRAL_TASK_ID="+fmt.Sprint(id))
	return cmd, path, nil
}

func killTree(cmd *exec.Cmd) {
	if cmd.Process != nil {
		_ = syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL)
	}
}

// replaceExecutable swaps the running binary for a new one (rename over it; Linux and FreeBSD allow this).
func replaceExecutable(self string, data []byte) error {
	return writeFileDurable(self, data, 0o755)
}

func cleanupOldExecutable(string) {}
