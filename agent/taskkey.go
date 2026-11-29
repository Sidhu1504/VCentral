package main

import (
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
)

// The server's task signing key is normally learned on first contact (trust on first use). Installed with
// --task-key-fp, the agent instead accepts only the key whose fingerprint (SHA-256 of the raw 32-byte Ed25519
// public key, hex) matches, so a proxy that intercepts HTTPS cannot hand it a key of its own.

// taskKeyFingerprint returns the fingerprint of a base64 Ed25519 public key.
func taskKeyFingerprint(keyB64 string) (string, error) {
	key, err := base64.StdEncoding.DecodeString(keyB64)
	if err != nil || len(key) != ed25519.PublicKeySize {
		return "", errors.New("not a base64 Ed25519 public key")
	}
	sum := sha256.Sum256(key)
	return hex.EncodeToString(sum[:]), nil
}

// parseTaskKeyFP normalizes a --task-key-fp value ("sha256:AA:BB...", upper case, ...) to lowercase hex.
// An empty value means no pin (trust on first use).
func parseTaskKeyFP(fp string) (string, error) {
	n := normalizeFingerprint(fp)
	if n == "" {
		return "", nil
	}
	if b, err := hex.DecodeString(n); err != nil || len(b) != sha256.Size {
		return "", fmt.Errorf("--task-key-fp must be the SHA-256 fingerprint of the task signing key (64 hex characters), got %q", fp)
	}
	return n, nil
}

// checkTaskKey reports whether key (base64) may be trusted under the pin in cfg. Without a pin, any well-formed
// key is accepted (trust on first use, as before).
func checkTaskKey(pin, keyB64 string) error {
	got, err := taskKeyFingerprint(keyB64)
	if err != nil {
		return err
	}
	if pin != "" && got != pin {
		return fmt.Errorf("the server's task signing key (fingerprint %s) does not match the pinned fingerprint %s "+
			"(--task-key-fp); something between this machine and vCentral may be intercepting HTTPS", got, pin)
	}
	return nil
}
