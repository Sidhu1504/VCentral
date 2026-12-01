// vcentral-agent reports health metrics and inventory of a Linux, FreeBSD (incl. pfSense / OPNsense) or Windows
// machine to vCentral.
//
// It runs scripts and updates sent by vCentral only when they are signed with the server's task key, addressed to
// this agent, unexpired and not run before (see tasks.go); install with --disable-tasks to only report.
package main

import (
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"time"
)

const usageText = `vCentral agent %s

Usage:
  vcentral-agent install --server URL --token TOKEN [--fingerprint SHA256] [--task-key-fp SHA256]
                         [--disable-tasks] [--allow-sleep] [--template]
        Enroll this machine and install the agent as a service (run as root / Administrator).
        --fingerprint: pin vCentral's HTTPS certificate (SHA-256 of the certificate).
        --task-key-fp: pin vCentral's task signing key (SHA-256 of the raw public key, shown in vCentral);
                       without it the key is trusted on first contact.
        --disable-tasks: report only; never run scripts or updates sent by vCentral.
        --template: for a VM template (needs a reusable token). The template stays idle; every VM deployed
                    from it enrolls itself on first boot.
  vcentral-agent upgrade
        Replace an installed agent with this version and restart it. Keeps its identity and settings
        (no token needed). Run as root / Administrator. Works for every older version.
  vcentral-agent uninstall
        Stop and remove the service, its configuration and (on Linux / FreeBSD) the binary.
  vcentral-agent status
        Show the configuration and test the connection to the server.
  vcentral-agent run [--config PATH]
        Run in the foreground (this is what the service runs).
  vcentral-agent enroll --server URL --token TOKEN --config PATH [--fingerprint SHA256] [--task-key-fp SHA256]
        Enroll only and write a config file (for testing; no service is installed).
  vcentral-agent inventory | metrics
        Print what the agent would send, as JSON.
  vcentral-agent version
`

func usage() { fmt.Fprintf(os.Stderr, usageText, Version) }

func main() {
	if len(os.Args) < 2 {
		usage()
		os.Exit(2)
	}
	cmd, args := os.Args[1], os.Args[2:]
	var err error
	switch cmd {
	case "install":
		err = cmdInstall(args)
	case "upgrade":
		err = cmdUpgrade()
	case "uninstall":
		err = cmdUninstall()
	case "status":
		err = cmdStatus(args)
	case "run":
		err = cmdRun(args)
	case "enroll":
		err = cmdEnroll(args)
	case "inventory":
		err = printJSON(collectInventory())
	case "metrics":
		c := NewCollector()
		c.Metrics()
		c.TopProcesses(5)
		time.Sleep(2 * time.Second)
		err = printJSON(map[string]interface{}{"metrics": c.Metrics(), "top_processes": c.TopProcesses(5)})
	case "version", "--version", "-v":
		fmt.Printf("%s (%s/%s, %s)\n", Version, runtime.GOOS, runtime.GOARCH, runtime.Version())
	case "help", "--help", "-h":
		usage()
	default:
		usage()
		os.Exit(2)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "error:", err)
		os.Exit(1)
	}
}

func printJSON(v interface{}) error {
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	return enc.Encode(v)
}

type enrollOptions struct {
	server, token, fp, taskKeyFP, cfgPath string
}

func enrollFlags(name string, args []string, withConfig bool) (o enrollOptions, err error) {
	fs := flag.NewFlagSet(name, flag.ContinueOnError)
	fs.StringVar(&o.server, "server", "", "vCentral URL, e.g. https://vcentral.example.local")
	fs.StringVar(&o.token, "token", "", "enrollment token from the vCentral Agents page")
	fs.StringVar(&o.fp, "fingerprint", "", "SHA-256 fingerprint of the server certificate (for self-signed certificates)")
	fs.StringVar(&o.taskKeyFP, "task-key-fp", "", "SHA-256 fingerprint of the server's task signing key (pins it instead of trusting it on first use)")
	if withConfig {
		fs.StringVar(&o.cfgPath, "config", "", "where to write the config file")
	}
	if err = fs.Parse(args); err != nil {
		return
	}
	if o.server == "" || o.token == "" || (withConfig && o.cfgPath == "") {
		err = errors.New("missing required flags; see 'vcentral-agent help'")
		return
	}
	o.taskKeyFP, err = parseTaskKeyFP(o.taskKeyFP)
	return
}

// popFlag removes a boolean flag (e.g. --disable-tasks) from args and reports whether it was there.
func popFlag(args []string, names ...string) ([]string, bool) {
	rest, found := []string{}, false
	for _, a := range args {
		match := false
		for _, n := range names {
			if a == n {
				match = true
			}
		}
		if match {
			found = true
		} else {
			rest = append(rest, a)
		}
	}
	return rest, found
}

func cmdInstall(args []string) error {
	args, disableTasks := popFlag(args, "--disable-tasks", "-disable-tasks")
	args, template := popFlag(args, "--template", "-template")
	args, allowSleep := popFlag(args, "--allow-sleep", "-allow-sleep")
	o, err := enrollFlags("install", args, false)
	if err != nil {
		return err
	}
	server, token, fp := o.server, o.token, o.fp
	if !isAdmin() {
		return errors.New("install must run as root (Linux, FreeBSD) or from an elevated prompt (Windows)")
	}
	if err := requireServiceManager(); err != nil {
		return err
	}
	var cfg *Config
	if template {
		// Do not enroll the template itself; check the token works so deployed VMs can enroll later.
		c, err := newClient(server, fp, "")
		if err != nil {
			return err
		}
		if err := c.CheckTemplateToken(token); err != nil {
			return err
		}
		bios, _ := biosIdentity()
		cfg = &Config{Server: c.server, Fingerprint: normalizeFingerprint(fp), EnrollToken: token, BiosUUID: bios, Template: true,
			TaskKeyFP: o.taskKeyFP}
	} else {
		// Enroll first: if the token or connection is wrong, nothing on this machine has changed yet.
		if cfg, err = enroll(server, fp, token, o.taskKeyFP); err != nil {
			return err
		}
	}
	cfg.TasksDisabled = disableTasks
	cfg.AllowSleep = allowSleep
	// Order matters. vCentral may already count this as the VM's agent (a reinstall retires the previous one once
	// this one reports), so the new identity must reach disk even if replacing the program fails. Stop the running
	// agent first, so it cannot write its own config over ours.
	stopService()
	if err := saveConfig(defaultConfigPath(), cfg); err != nil {
		return fmt.Errorf("write config: %w", err)
	}
	self, err := os.Executable()
	if err != nil {
		return err
	}
	dest := installBinPath()
	keptOld := false
	if !samePath(self, dest) {
		if err := installBinary(self, dest); err != nil {
			if _, serr := os.Stat(dest); serr != nil {
				return fmt.Errorf("copy binary to %s: %w", dest, err) // no agent program at all: cannot continue
			}
			// The previous program stays; it runs with the new identity and updates itself from vCentral.
			fmt.Printf("WARNING: could not replace %s (%v); keeping the installed program with the new enrollment.\n", dest, err)
			keptOld = true
		}
	}
	if err := installService(); err != nil {
		return fmt.Errorf("install service: %w", err)
	}
	if keptOld {
		fmt.Println("  vCentral updates it to the current version automatically once it reports.")
	}
	if template {
		fmt.Printf("vCentral agent %s installed in template mode.\n  This machine stays idle; every VM deployed from it enrolls itself on first boot.\n"+
			"  Now shut it down and convert it to a template (on Windows, sysprep as usual).\n", Version)
		return nil
	}
	fmt.Printf("vCentral agent %s installed and running.\n  Agent ID: %s\n  Server:   %s\n", Version, cfg.AgentID, cfg.Server)
	return nil
}

// cmdUpgrade puts this binary in place of the installed agent and restarts the service. The config (agent ID,
// secret, server, pinned certificate) is kept, so it stays the same agent in vCentral. Also rewrites the service
// definition, so agents installed before self-update existed get the restart-on-exit behaviour it relies on.
func cmdUpgrade() error {
	if !isAdmin() {
		return errors.New("upgrade must run as root (Linux, FreeBSD) or from an elevated prompt (Windows)")
	}
	if err := requireServiceManager(); err != nil {
		return err
	}
	cfgPath := defaultConfigPath()
	cfg, err := loadConfig(cfgPath)
	if err != nil {
		return fmt.Errorf("no installed vCentral agent found (%v); use the install command with an enrollment token instead", err)
	}
	self, err := os.Executable()
	if err != nil {
		return err
	}
	dest := installBinPath()
	backup := dest + ".previous"
	stopService()
	if !samePath(self, dest) {
		haveBackup := copyFile(dest, backup) == nil
		if err := installBinary(self, dest); err != nil {
			_ = installService() // bring the old version back up
			return fmt.Errorf("copy binary to %s: %w", dest, err)
		}
		defer os.Remove(backup)
		if err := installService(); err != nil {
			// Put the old version back so the VM is not left without a running agent.
			if haveBackup && copyFile(backup, dest) == nil {
				_ = installService()
				return fmt.Errorf("could not restart the service with the new version (%v); the previous version was restored", err)
			}
			return fmt.Errorf("restart service: %w", err)
		}
	} else if err := installService(); err != nil {
		return fmt.Errorf("restart service: %w", err)
	}
	who := cfg.AgentID
	if who == "" {
		who = "not enrolled yet (template mode)"
	}
	fmt.Printf("vCentral agent upgraded to %s and restarted.\n  Agent ID: %s (unchanged)\n  Server:   %s\n", Version, who, cfg.Server)
	return nil
}

func cmdUninstall() error {
	if !isAdmin() {
		return errors.New("uninstall must run as root (Linux, FreeBSD) or from an elevated prompt (Windows)")
	}
	if err := uninstallService(); err != nil {
		return err
	}
	_ = os.RemoveAll(filepath.Dir(defaultConfigPath()))
	bin := installBinPath()
	if err := os.Remove(bin); err != nil && !os.IsNotExist(err) {
		fmt.Printf("Service removed. Delete %s manually to finish.\n", filepath.Dir(bin))
		return nil
	}
	if runtime.GOOS == "windows" {
		_ = os.Remove(filepath.Dir(bin))
	}
	fmt.Println("vCentral agent removed. Revoke it on the vCentral Agents page if it is still listed.")
	return nil
}

func cmdRun(args []string) error {
	fs := flag.NewFlagSet("run", flag.ContinueOnError)
	cfgPath := fs.String("config", defaultConfigPath(), "config file")
	if err := fs.Parse(args); err != nil {
		return err
	}
	// Repair ownership / permissions of the data folder (Windows) before anything is read from or written to it.
	hardenErr := hardenDataDir(*cfgPath)
	setupLogging()
	if hardenErr != nil {
		log.Printf("WARNING: could not secure the agent's data folder: %v (tasks are refused while it is not secure)", hardenErr)
	}
	return runService(*cfgPath)
}

func cmdEnroll(args []string) error {
	o, err := enrollFlags("enroll", args, true)
	if err != nil {
		return err
	}
	cfg, err := enroll(o.server, o.fp, o.token, o.taskKeyFP)
	if err != nil {
		return err
	}
	if err := saveConfig(o.cfgPath, cfg); err != nil {
		return err
	}
	fmt.Printf("Enrolled as %s; config written to %s\n", cfg.AgentID, o.cfgPath)
	return nil
}

func cmdStatus(args []string) error {
	fs := flag.NewFlagSet("status", flag.ContinueOnError)
	cfgPath := fs.String("config", defaultConfigPath(), "config file")
	if err := fs.Parse(args); err != nil {
		return err
	}
	cfg, err := loadConfig(*cfgPath)
	if err != nil {
		return fmt.Errorf("not enrolled (%v)", err)
	}
	pinned := "no (system certificate authorities)"
	if cfg.Fingerprint != "" {
		pinned = "yes"
	}
	current, _ := biosIdentity()
	keyPinned := "no (learned on first contact)"
	if cfg.TaskKeyFP != "" {
		keyPinned = "yes (" + cfg.TaskKeyFP + ")"
	}
	fmt.Printf("Agent version: %s\nServer:        %s\nAgent ID:      %s\nCert pinned:   %s\nTask key pin:  %s\n",
		Version, cfg.Server, cfg.AgentID, pinned, keyPinned)
	if !cfg.enrolled() {
		if cfg.Template && current != "" && current == cfg.BiosUUID {
			fmt.Println("Mode:          template (idle here; VMs deployed from this template enroll themselves)")
		} else {
			fmt.Println("Mode:          not enrolled yet; the service enrolls this machine automatically")
		}
	} else if cfg.BiosUUID != "" && current != "" && current != cfg.BiosUUID {
		fmt.Println("Identity:      CHANGED since enrollment (cloned machine?) — re-run install")
	}
	client, err := newClient(cfg.Server, cfg.Fingerprint, cfg.Secret)
	if err != nil {
		return err
	}
	if err := client.Ping(); err != nil {
		fmt.Printf("Connection:    FAILED (%v)\n", err)
		return errors.New("cannot reach server")
	}
	fmt.Println("Connection:    OK")
	return nil
}

func samePath(a, b string) bool {
	ra, err1 := filepath.EvalSymlinks(a)
	rb, err2 := filepath.EvalSymlinks(b)
	if err1 != nil || err2 != nil {
		return false
	}
	if runtime.GOOS == "windows" {
		return strings.EqualFold(ra, rb)
	}
	return ra == rb
}

// installBinary puts src at dst. If dst cannot be overwritten (Windows: the .exe of a process that is still running,
// or held open by an antivirus scan), move it aside and write the new one, as the agent's self-update does.
func installBinary(src, dst string) error {
	err := copyFile(src, dst)
	if err == nil {
		return nil
	}
	if _, serr := os.Stat(dst); serr != nil {
		return err
	}
	data, rerr := os.ReadFile(src)
	if rerr != nil {
		return err
	}
	if ferr := replaceExecutable(dst, data); ferr != nil {
		return fmt.Errorf("%v; moving the old file aside also failed: %v", err, ferr)
	}
	return nil
}

func copyFile(src, dst string) error {
	if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
		return err
	}
	in, err := os.Open(src)
	if err != nil {
		return err
	}
	defer in.Close()
	return replaceDurable(dst, 0o755, func(w io.Writer) error {
		_, err := io.Copy(w, in)
		return err
	})
}
