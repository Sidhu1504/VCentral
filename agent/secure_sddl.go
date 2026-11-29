package main

import (
	"fmt"
	"strings"
)

// Windows folder checks, kept free of Windows APIs so they are unit-tested on every platform.
//
// checkPrivateSDDL accepts a security descriptor (SDDL with owner and DACL, as returned for a folder) only if:
//   - the owner is SYSTEM or Administrators (anyone else who owns it can re-grant themselves access), and
//   - the DACL exists and every ACE that grants anything is for SYSTEM or Administrators.
//
// Deny ACEs are harmless and allowed. Anything unexpected is refused.

var privilegedSIDs = map[string]bool{"SY": true, "BA": true, "S-1-5-18": true, "S-1-5-32-544": true}

func checkPrivateSDDL(sddl string) error {
	owner, dacl, err := splitSDDL(sddl)
	if err != nil {
		return err
	}
	if !privilegedSIDs[strings.ToUpper(owner)] {
		return fmt.Errorf("owned by %s instead of SYSTEM or Administrators", owner)
	}
	if dacl == "" || strings.Contains(strings.ToUpper(dacl), "NO_ACCESS_CONTROL") {
		return fmt.Errorf("has no access control list")
	}
	i := strings.IndexByte(dacl, '(')
	if i < 0 {
		return nil // empty DACL: nobody has access
	}
	for _, ace := range strings.Split(dacl[i:], ")") {
		if ace == "" {
			continue
		}
		if !strings.HasPrefix(ace, "(") {
			return fmt.Errorf("unreadable access control list %q", dacl)
		}
		fields := strings.Split(ace[1:], ";")
		if len(fields) < 6 {
			return fmt.Errorf("unreadable access control entry %q", ace)
		}
		switch strings.ToUpper(fields[0]) {
		case "D", "OD", "XD": // deny
			continue
		}
		if !privilegedSIDs[strings.ToUpper(fields[5])] {
			return fmt.Errorf("grants access to %s (only SYSTEM and Administrators may have access)", fields[5])
		}
	}
	return nil
}

// splitSDDL returns the owner SID and the DACL part ("PAI(A;...)(A;...)") of an SDDL string.
func splitSDDL(sddl string) (owner, dacl string, err error) {
	parts := map[byte]string{}
	s := sddl
	for len(s) > 0 {
		if len(s) < 2 || s[1] != ':' || !strings.ContainsRune("OGDS", rune(s[0])) {
			return "", "", fmt.Errorf("unreadable security descriptor %q", sddl)
		}
		tag := s[0]
		s = s[2:]
		// The section ends where the next "X:" tag starts (outside parentheses).
		end, depth := len(s), 0
		for j := 0; j < len(s); j++ {
			switch c := s[j]; {
			case c == '(':
				depth++
			case c == ')':
				depth--
			case depth == 0 && j+1 < len(s) && s[j+1] == ':' && strings.ContainsRune("OGDS", rune(c)):
				end = j
			}
			if end != len(s) {
				break
			}
		}
		parts[tag] = s[:end]
		s = s[end:]
	}
	owner, ok := parts['O']
	if !ok || owner == "" {
		return "", "", fmt.Errorf("security descriptor has no owner: %q", sddl)
	}
	dacl, ok = parts['D']
	if !ok {
		return "", "", fmt.Errorf("security descriptor has no access control list: %q", sddl)
	}
	return owner, dacl, nil
}
