"""The agent has its own version (agent/VERSION). This test notices agent code changes without a version bump.

If it fails: the agent's code changed. Bump agent/VERSION (so agents get the update), then put the new hash
printed below into agent/SOURCE_HASH. If the agent did not really change (comments only), just update the hash.
"""
import hashlib
from pathlib import Path

AGENT = Path(__file__).resolve().parents[2] / "agent"


def source_hash() -> str:
    h = hashlib.sha256()
    for f in sorted(AGENT.glob("*.go")) + [AGENT / "go.mod", AGENT / "go.sum"]:
        if f.name.endswith("_test.go"):
            continue
        h.update(f.name.encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def test_agent_version_bumped_with_code():
    recorded = (AGENT / "SOURCE_HASH").read_text().split()
    version = (AGENT / "VERSION").read_text().strip()
    assert recorded == [version, source_hash()], (
        f"Agent code changed since version {recorded[0]} was recorded. Bump agent/VERSION, then write "
        f"'<version> {source_hash()}' to agent/SOURCE_HASH.")
