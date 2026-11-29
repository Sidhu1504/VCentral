//go:build !windows

package main

// On Linux and FreeBSD the data folder is root-owned under /var and created with mode 0700 (restrictPermissions);
// the Windows-specific ownership repair and checks are in secure_windows.go.

func hardenDataDir(string) error { return nil }

func verifyPrivateDir(string) error { return nil }
