//go:build windows

package main

import (
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"

	"golang.org/x/sys/windows"
)

// %ProgramData%\vCentral holds the agent's secret, task scripts and downloaded installers that run as SYSTEM.
// Users can create folders in %ProgramData%, so a local user could pre-create it before the agent is installed:
// as its owner they could always re-grant themselves access, whatever ACL is set afterwards. So the folder is
// (re)secured at install and at every start: owner Administrators, only SYSTEM and Administrators in a protected
// ACL that everything inside inherits, and it is checked again before each task file is written.

const (
	sidSystem = "*S-1-5-18"
	sidAdmins = "*S-1-5-32-544"
	// Protected DACL (no inheritance from %ProgramData%): SYSTEM and Administrators full control, inherited by
	// subfolders and files.
	privateDACL = "D:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
)

func icacls(args ...string) error {
	out, err := exec.Command(systemTool("icacls"), args...).CombinedOutput()
	if err != nil {
		return fmt.Errorf("icacls %s: %v: %s", strings.Join(args, " "), err, strings.TrimSpace(string(out)))
	}
	return nil
}

func isReparsePoint(fi os.FileInfo) bool {
	if fi.Mode()&(os.ModeSymlink|os.ModeIrregular) != 0 {
		return true
	}
	if d, ok := fi.Sys().(*syscall.Win32FileAttributeData); ok {
		return d.FileAttributes&windows.FILE_ATTRIBUTE_REPARSE_POINT != 0
	}
	return false
}

func sameDir(a, b string) bool { return strings.EqualFold(filepath.Clean(a), filepath.Clean(b)) }

// secureDir makes dir a real folder owned by Administrators with only SYSTEM and Administrators in its ACL.
// recursive also takes ownership of everything inside and removes explicit permissions there, so it only
// inherits the folder's ACL (used for the agent's own data folder). replaceLink: a link or file planted at dir is
// deleted and a real folder created (at install, before the secret is written); otherwise it is an error.
func secureDir(dir string, recursive, replaceLink bool) error {
	if fi, err := os.Lstat(dir); err == nil && (isReparsePoint(fi) || !fi.IsDir()) {
		if !replaceLink {
			return fmt.Errorf("%s is a link or not a folder; re-run the agent install", dir)
		}
		if err := os.Remove(dir); err != nil { // removes the link itself, not its target
			return fmt.Errorf("%s is a link or not a folder and could not be removed: %w", dir, err)
		}
	}
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return err
	}
	// 1. Owner: Administrators. icacls enables the privileges needed even if the current ACL locks us out.
	//    /L: act on links inside rather than their targets.
	ownerArgs := []string{dir, "/setowner", sidAdmins, "/C", "/L", "/Q"}
	if recursive {
		ownerArgs = append(ownerArgs, "/T")
	}
	if err := icacls(ownerArgs...); err != nil {
		return err
	}
	// 2. Replace the whole ACL in one step (removes any extra entries, e.g. one a previous owner added).
	sd, err := windows.SecurityDescriptorFromString(privateDACL)
	if err != nil {
		return err
	}
	dacl, _, err := sd.DACL()
	if err != nil {
		return err
	}
	if err := windows.SetNamedSecurityInfo(dir, windows.SE_FILE_OBJECT,
		windows.DACL_SECURITY_INFORMATION|windows.PROTECTED_DACL_SECURITY_INFORMATION, nil, nil, dacl, nil); err != nil {
		// Fallback; any entry this cannot remove makes verifyPrivateDir refuse tasks.
		if ierr := icacls(dir, "/inheritance:r", "/grant:r", sidSystem+":(OI)(CI)F", "/grant:r", sidAdmins+":(OI)(CI)F", "/Q"); ierr != nil {
			return fmt.Errorf("set permissions of %s: %v; %v", dir, err, ierr)
		}
	}
	// 3. Everything inside: drop explicit entries so it inherits only the ACL above.
	if recursive {
		entries, err := os.ReadDir(dir)
		if err != nil {
			return err
		}
		var errs []string
		for _, e := range entries {
			if err := icacls(filepath.Join(dir, e.Name()), "/reset", "/T", "/C", "/L", "/Q"); err != nil {
				errs = append(errs, err.Error())
			}
		}
		if len(errs) > 0 {
			return errors.New(strings.Join(errs, "; "))
		}
	}
	return checkPrivateDir(dir)
}

// restrictPermissions limits the folder (and the secret inside) to SYSTEM and Administrators. SIDs are used
// instead of names so this works on non-English Windows. The agent's own data folder is secured recursively.
func restrictPermissions(dir string) error {
	return secureDir(dir, sameDir(dir, dataDir()), true)
}

// hardenDataDir re-secures the data folder at service start (repairs a folder created or altered by someone else).
func hardenDataDir(cfgPath string) error {
	dir := filepath.Dir(cfgPath)
	if !sameDir(dir, dataDir()) || !isAdmin() {
		return nil
	}
	if _, err := os.Lstat(dir); os.IsNotExist(err) {
		return nil
	}
	return secureDir(dir, true, false)
}

// checkPrivateDir checks one folder: a real folder (not a link), owned by SYSTEM or Administrators, and only
// they have access.
func checkPrivateDir(dir string) error {
	fi, err := os.Lstat(dir)
	if err != nil {
		return err
	}
	if isReparsePoint(fi) || !fi.IsDir() {
		return fmt.Errorf("%s is a link or not a folder", dir)
	}
	sd, err := windows.GetNamedSecurityInfo(dir, windows.SE_FILE_OBJECT,
		windows.OWNER_SECURITY_INFORMATION|windows.DACL_SECURITY_INFORMATION)
	if err != nil {
		return fmt.Errorf("read permissions of %s: %w", dir, err)
	}
	if err := checkPrivateSDDL(sd.String()); err != nil {
		return fmt.Errorf("%s %v", dir, err)
	}
	return nil
}

// verifyPrivateDir is called before a task script or downloaded file is written to dir. It checks dir and every
// folder above it up to the agent's data folder; tasks are refused if any of them is not private.
func verifyPrivateDir(dir string) error {
	root := dataDir()
	d := filepath.Clean(dir)
	for {
		if err := checkPrivateDir(d); err != nil {
			return fmt.Errorf("refusing to run tasks: %v. Restart the vCentral agent service (it repairs the "+
				"folder) or re-run the install", err)
		}
		parent := filepath.Dir(d)
		if sameDir(d, root) || parent == d || !strings.HasPrefix(strings.ToLower(parent)+`\`, strings.ToLower(root)+`\`) {
			return nil
		}
		d = parent
	}
}
