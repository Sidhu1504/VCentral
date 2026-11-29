//go:build freebsd

package main

import (
	"fmt"
	"log"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"strings"
	"syscall"
)

// FreeBSD, pfSense and OPNsense: an rc.d script runs the agent under daemon(8), which restarts it when it exits
// (that is how a self-update finishes) and sends its log to syslog (tag vcentral-agent).
const (
	serviceName      = "vcentral-agent"
	rcName           = "vcentral_agent"
	rcScriptPath     = "/usr/local/etc/rc.d/vcentral_agent"
	pfSenseBootPath  = "/usr/local/etc/rc.d/vcentral_agent.sh" // pfSense runs /usr/local/etc/rc.d/*.sh at boot
	rcConfDPath      = "/etc/rc.conf.d/vcentral_agent"         // OPNsense: enables the rc.d script
	freebsdBinPath   = "/usr/local/bin/vcentral-agent"
	freebsdDataDir   = "/var/db/vcentral-agent"
	freebsdServiceSh = "/usr/sbin/service"
)

func defaultConfigPath() string { return "/usr/local/etc/vcentral-agent/agent.json" }

func installBinPath() string { return freebsdBinPath }

func taskDir() string { return filepath.Join(freebsdDataDir, "tasks") }

func isAdmin() bool { return os.Geteuid() == 0 }

func restrictPermissions(dir string) error { return os.Chmod(dir, 0o700) }

func setupLogging() {} // daemon(8) sends stdout/stderr to syslog

const rcScript = `#!/bin/sh
#
# vCentral agent (installed by "vcentral-agent install"; removed by "vcentral-agent uninstall").
#
# PROVIDE: vcentral_agent
# REQUIRE: LOGIN NETWORKING
# KEYWORD: shutdown

. /etc/rc.subr

name="vcentral_agent"
rcvar="vcentral_agent_enable"
load_rc_config $name
: ${vcentral_agent_enable:="NO"}

pidfile="/var/run/${name}.pid"
command="/usr/sbin/daemon"
# -P: pid file of the supervisor (stopping it stops the agent); -R 10: restart the agent 10 s after it exits;
# -S -T: log to syslog.
command_args="-f -S -T vcentral-agent -R 10 -P ${pidfile} ` + freebsdBinPath + ` run"
required_files="` + freebsdBinPath + `"

run_rc_command "$1"
`

// pfSense does not use rc.conf for add-on services: at boot it runs "<script>.sh start" for every
// /usr/local/etc/rc.d/*.sh (and "stop" at shutdown). This starts the rc.d script without needing the rcvar.
const pfSenseBootScript = `#!/bin/sh
# vCentral agent: pfSense runs /usr/local/etc/rc.d/*.sh at boot and shutdown.
case "$1" in
  start) exec ` + rcScriptPath + ` onestart ;;
  stop) exec ` + rcScriptPath + ` onestop ;;
  restart) exec ` + rcScriptPath + ` onerestart ;;
  status) exec ` + rcScriptPath + ` onestatus ;;
  *) echo "usage: $0 start|stop|restart|status" >&2; exit 1 ;;
esac
`

func rcService(action string) error {
	out, err := exec.Command(freebsdServiceSh, rcName, action).CombinedOutput()
	if err != nil {
		return fmt.Errorf("service %s %s: %v: %s", rcName, action, err, strings.TrimSpace(string(out)))
	}
	return nil
}

func requireServiceManager() error {
	for _, p := range []string{"/usr/sbin/daemon", freebsdServiceSh, "/etc/rc.subr"} {
		if !exists(p) {
			return fmt.Errorf("%s not found; FreeBSD rc.d and daemon(8) are required", p)
		}
	}
	return nil
}

func stopService() {
	if exists(rcScriptPath) {
		_ = exec.Command(freebsdServiceSh, rcName, "onestop").Run()
	}
}

func installService() error {
	if err := os.MkdirAll(filepath.Dir(rcScriptPath), 0o755); err != nil {
		return err
	}
	if err := writeFileDurable(rcScriptPath, []byte(rcScript), 0o755); err != nil {
		return err
	}
	switch {
	case isPfSense("/"):
		if err := writeFileDurable(pfSenseBootPath, []byte(pfSenseBootScript), 0o755); err != nil {
			return err
		}
	case isOPNsense("/"):
		if err := os.MkdirAll(filepath.Dir(rcConfDPath), 0o755); err != nil {
			return err
		}
		if err := writeFileDurable(rcConfDPath, []byte("vcentral_agent_enable=\"YES\"\n"), 0o644); err != nil {
			return err
		}
	default:
		if out, err := exec.Command("/usr/sbin/sysrc", "vcentral_agent_enable=YES").CombinedOutput(); err != nil {
			return fmt.Errorf("sysrc: %v: %s", err, strings.TrimSpace(string(out)))
		}
	}
	stopService() // "restart" without a running agent fails on some releases
	return rcService("onestart")
}

func uninstallService() error {
	stopService()
	var firstErr error
	for _, p := range []string{pfSenseBootPath, rcConfDPath, rcScriptPath, "/var/run/vcentral_agent.pid"} {
		if err := os.Remove(p); err != nil && !os.IsNotExist(err) && firstErr == nil {
			firstErr = err
		}
	}
	if !isPfSense("/") && !isOPNsense("/") {
		_ = exec.Command("/usr/sbin/sysrc", "-x", "vcentral_agent_enable").Run() // fails if never set
	}
	_ = os.RemoveAll(freebsdDataDir)
	return firstErr
}

// ensurePath adds /usr/local/{sbin,bin} (pkg, bash, product tools) to PATH: rc.d starts services with a
// minimal PATH. Task scripts inherit it.
func ensurePath() {
	path := os.Getenv("PATH")
	if path == "" {
		path = "/sbin:/bin:/usr/sbin:/usr/bin"
	}
	have := ":" + path + ":"
	for _, d := range []string{"/usr/local/sbin", "/usr/local/bin"} {
		if !strings.Contains(have, ":"+d+":") {
			path += ":" + d
		}
	}
	_ = os.Setenv("PATH", path)
}

// runService runs the report loop until SIGTERM/SIGINT.
func runService(cfgPath string) error {
	ensurePath()
	stop := make(chan struct{})
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, syscall.SIGTERM, syscall.SIGINT)
	go func() {
		s := <-sig
		log.Printf("received %s, stopping", s)
		close(stop)
	}()
	return runLoop(cfgPath, stop)
}
