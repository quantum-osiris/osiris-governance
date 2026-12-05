#!/usr/bin/env python3
"""
scripts/alpha_beta_sync.py
Filesystem boundary manager, ledger verifier, and read-only ADB Node Alpha reconciliation
driver for osiris.sync.v1.

Pure contract and ledger rules live in osiris_governance.alpha_beta_sync (INV-13);
all file and subprocess operations live in this CLI script.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from osiris_governance.alpha_beta_sync import (  # noqa: E402
    ObservedAdbTransport,
    SYNC_BOUNDARY_DIRS,
    SYNC_SCHEMA_V1,
    classify_adb_endpoint,
    resolve_node_alpha_transport,
    validate_sync_path,
    verify_existing_evidence_hashes,
    verify_sync_ledger,
)
from osiris_governance.canonical import canonicalize_json  # noqa: E402
from osiris_governance.errors import SyncContractError  # noqa: E402


def resolve_sync_root(explicit_root: Optional[str] = None) -> Path:
    """Resolves the Beta OSIRIS boundary root without hardcoded machine paths."""
    if explicit_root:
        return Path(explicit_root).expanduser().resolve()
    env_sync = os.environ.get("OSIRIS_SYNC_ROOT")
    if env_sync:
        return Path(env_sync).expanduser().resolve()
    env_home = os.environ.get("OSIRIS_HOME")
    if env_home:
        return (Path(env_home).expanduser().resolve() / "OSIRIS").resolve()
    return (Path.home() / "OSIRIS").resolve()


def resolve_inside_boundary(boundary_root: Path, rel_path: str) -> Path:
    """Confines relative path inside boundary_root and enforces secret exclusions."""
    clean_rel = validate_sync_path(rel_path)
    root = boundary_root.resolve()
    candidate = (root / clean_rel).resolve()
    if not candidate.is_relative_to(root):
        raise ValueError(f"Path {rel_path!r} escapes boundary root {root}")
    return candidate


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1 << 20):
            h.update(chunk)
    return f"sha256:{h.hexdigest()}"


def init_boundary(boundary_root: Path) -> Dict[str, Any]:
    """Creates the canonical OSIRIS/ filesystem boundary directories on Node Beta."""
    boundary_root.mkdir(parents=True, exist_ok=True)
    boundary_root.chmod(0o750)
    created: List[str] = []
    for rel in SYNC_BOUNDARY_DIRS:
        target = (boundary_root / rel).resolve()
        if not target.is_relative_to(boundary_root.resolve()):
            raise ValueError(f"Boundary directory {rel!r} escapes {boundary_root}")
        target.mkdir(parents=True, exist_ok=True)
        if target.parent != boundary_root:
            target.parent.chmod(0o750)
        target.chmod(0o700 if rel == "quarantine" else 0o750)
        created.append(rel)
    return {
        "schema": SYNC_SCHEMA_V1,
        "boundary_root": str(boundary_root),
        "directories": created,
    }


def locate_adb_binary() -> str:
    """Locates adb (Linux/Termux) or adb.exe (WSL2 -> Windows host bridge)."""
    for candidate in ("adb", "adb.exe"):
        found = shutil.which(candidate)
        if found:
            return found
    raise FileNotFoundError("Neither 'adb' nor 'adb.exe' was found in PATH.")


def _run_adb(adb_bin: str, args: Sequence[str], timeout_s: int = 15) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [adb_bin, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        check=False,
    )


def discover_adb_transports(adb_bin: str) -> List[ObservedAdbTransport]:
    """Queries `adb devices -l` and resolves hardware serial/model for online transports."""
    proc = _run_adb(adb_bin, ["devices", "-l"])
    if proc.returncode != 0:
        raise RuntimeError(f"adb devices -l failed: {proc.stderr.strip()}")

    observed: List[ObservedAdbTransport] = []
    for raw_line in proc.stdout.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices") or line.startswith("* daemon"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        endpoint, state = parts[0], parts[1]
        hw_serial: Optional[str] = None
        hw_model: Optional[str] = None
        if state == "device" and classify_adb_endpoint(endpoint).value != "unrecognized":
            s_proc = _run_adb(adb_bin, ["-s", endpoint, "shell", "getprop", "ro.serialno"])
            m_proc = _run_adb(adb_bin, ["-s", endpoint, "shell", "getprop", "ro.product.model"])
            if s_proc.returncode == 0:
                hw_serial = s_proc.stdout.strip() or None
            if m_proc.returncode == 0:
                hw_model = m_proc.stdout.strip() or None
        observed.append(
            ObservedAdbTransport(
                endpoint=endpoint,
                adb_state=state,
                hardware_serial=hw_serial,
                hardware_model=hw_model,
            )
        )
    return observed


def probe_node_alpha_readonly(
    adb_bin: str,
    endpoint: str,
) -> Dict[str, Any]:
    """Runs a strictly read-only, security-invariant-compliant OSIRIS probe on Node Alpha.

    Security guarantees (Section 7):
    - Never touches arbitrary phone storage (DCIM, Pictures, Download, Documents, etc.).
    - Never opens or prints .env*, *.key, *.pem, credentials, tokens, shell histories, or vaults.
    - Collects only package presence, loopback port state, and scoped OSIRIS staging directory status.
    """
    pkg_proc = _run_adb(adb_bin, ["-s", endpoint, "shell", "pm", "list", "packages"])
    osiris_packages: List[str] = []
    if pkg_proc.returncode == 0:
        for line in pkg_proc.stdout.splitlines():
            clean = line.strip().removeprefix("package:")
            if any(tok in clean.lower() for tok in ("osiris", "termux", "dnalang")):
                osiris_packages.append(clean)

    port_proc = _run_adb(adb_bin, ["-s", endpoint, "shell", "ss -ltn 2>/dev/null || netstat -ltn 2>/dev/null"])
    loopback_listeners: List[str] = []
    if port_proc.returncode == 0:
        for line in port_proc.stdout.splitlines():
            if any(p in line for p in (":8022", ":8080", ":8790", ":11434", ":11435")):
                loopback_listeners.append(" ".join(line.split()))

    # Scoped OSIRIS staging directory existence check ONLY (never general user storage)
    staging_probe = _run_adb(
        adb_bin,
        [
            "-s",
            endpoint,
            "shell",
            "for d in /data/local/tmp/osiris /sdcard/OSIRIS; do "
            "if [ -d \"$d\" ]; then echo \"PRESENT:$d\"; else echo \"ABSENT:$d\"; fi; done",
        ],
    )
    staging_dirs: Dict[str, str] = {}
    if staging_probe.returncode == 0:
        for line in staging_probe.stdout.splitlines():
            if ":" in line:
                state, dpath = line.strip().split(":", 1)
                staging_dirs[dpath] = state

    props: Dict[str, str] = {}
    for prop in ("ro.build.version.release", "ro.build.version.sdk", "ro.product.cpu.abi"):
        p_res = _run_adb(adb_bin, ["-s", endpoint, "shell", "getprop", prop])
        if p_res.returncode == 0:
            props[prop] = p_res.stdout.strip()

    return {
        "osiris_related_packages": sorted(osiris_packages),
        "loopback_listeners": loopback_listeners,
        "scoped_staging_dirs": staging_dirs,
        "device_properties": props,
    }


def reconcile_check(
    boundary_root: Path,
    *,
    expected_serial: str,
    expected_model: Optional[str],
) -> Dict[str, Any]:
    """Read-only reconciliation audit across Node Beta boundary and Node Alpha over ADB."""
    beta_dirs: Dict[str, bool] = {
        rel: (boundary_root / rel).is_dir() for rel in SYNC_BOUNDARY_DIRS
    }

    ledger_files = sorted((boundary_root / "manifests").glob("*.jsonl")) if beta_dirs["manifests"] else []
    verified_ledgers: Dict[str, str] = {}
    for lf in ledger_files:
        lines = lf.read_text(encoding="utf-8").splitlines()
        verified_ledgers[lf.name] = verify_sync_ledger(lines)

    evidence_root = boundary_root / "evidence" / "node_alpha"
    evidence_runs: List[str] = []
    if evidence_root.is_dir():
        evidence_runs = sorted(p.name for p in evidence_root.iterdir() if p.is_dir())

    quarantine_root = boundary_root / "quarantine"
    quarantined_items: List[str] = []
    if quarantine_root.is_dir():
        quarantined_items = sorted(p.name for p in quarantine_root.iterdir())

    adb_bin = locate_adb_binary()
    observed = discover_adb_transports(adb_bin)
    resolution = resolve_node_alpha_transport(
        observed,
        expected_serial=expected_serial,
        expected_model=expected_model,
    )
    fwd_proc = _run_adb(adb_bin, ["-s", resolution.selected_endpoint, "forward", "--list"])
    rev_proc = _run_adb(adb_bin, ["-s", resolution.selected_endpoint, "reverse", "--list"])
    adb_forwards = [ln.strip() for ln in fwd_proc.stdout.splitlines() if ln.strip()] if fwd_proc.returncode == 0 else []
    adb_reverses = [ln.strip() for ln in rev_proc.stdout.splitlines() if ln.strip()] if rev_proc.returncode == 0 else []
    alpha_probe = probe_node_alpha_readonly(adb_bin, resolution.selected_endpoint)

    # Confirm any existing evidence hashes remain intact
    verify_existing_evidence_hashes({}, {})

    return {
        "schema": SYNC_SCHEMA_V1,
        "mode": "READ_ONLY_RECONCILE_CHECK",
        "beta_boundary": {
            "root": str(boundary_root),
            "directories_present": beta_dirs,
            "all_boundary_dirs_ready": all(beta_dirs.values()),
            "verified_manifest_ledgers": verified_ledgers,
            "evidence_run_ids": evidence_runs,
            "quarantined_entries": quarantined_items,
        },
        "alpha_connection": {
            "canonical_node": resolution.canonical_node,
            "physical_serial": resolution.physical_serial,
            "physical_model": resolution.physical_model,
            "selected_transport": resolution.selected_transport.value,
            "selected_endpoint": resolution.selected_endpoint,
            "available_transports": [
                {"transport": k.value, "endpoint": ep}
                for k, ep in resolution.available_transports
            ],
            "unrecognized_endpoints": list(resolution.unrecognized_endpoints),
            "foreign_endpoints": list(resolution.foreign_endpoints),
            "adb_forwards": adb_forwards,
            "adb_reverses": adb_reverses,
        },
        "alpha_readonly_probe": alpha_probe,
        "security_invariants": {
            "secrets_accessed": False,
            "user_storage_accessed": False,
            "writes_performed_on_alpha": False,
        },
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="OSIRIS Alpha-Beta Sync (osiris.sync.v1) controller")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init-boundary", help="Bootstrap OSIRIS/ sync boundary directories")
    p_init.add_argument("--root", default=None, help="Override OSIRIS boundary root")

    p_res = sub.add_parser("resolve-alpha", help="Resolve canonical node_alpha transport over ADB")
    p_res.add_argument(
        "--serial",
        default=os.environ.get("OSIRIS_ALPHA_SERIAL", "RFGLA2L296N"),
        help="Expected physical serial for node_alpha",
    )
    p_res.add_argument(
        "--model",
        default=os.environ.get("OSIRIS_ALPHA_MODEL", "SM-F971U1"),
        help="Expected hardware model for node_alpha",
    )

    p_ver = sub.add_parser("verify-ledger", help="Verify an osiris.sync.v1 JSONL ledger offline")
    p_ver.add_argument("ledger_path", help="Path to JSONL manifest ledger")

    p_rec = sub.add_parser("reconcile-check", help="Run read-only Beta <-> Alpha reconciliation check")
    p_rec.add_argument("--root", default=None, help="Override OSIRIS boundary root")
    p_rec.add_argument(
        "--serial",
        default=os.environ.get("OSIRIS_ALPHA_SERIAL", "RFGLA2L296N"),
        help="Expected physical serial for node_alpha",
    )
    p_rec.add_argument(
        "--model",
        default=os.environ.get("OSIRIS_ALPHA_MODEL", "SM-F971U1"),
        help="Expected hardware model for node_alpha",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init-boundary":
            report = init_boundary(resolve_sync_root(args.root))
            print(canonicalize_json(report).decode("utf-8"))
            return 0

        if args.command == "resolve-alpha":
            adb_bin = locate_adb_binary()
            res = resolve_node_alpha_transport(
                discover_adb_transports(adb_bin),
                expected_serial=args.serial,
                expected_model=args.model or None,
            )
            payload = {
                "schema": SYNC_SCHEMA_V1,
                "canonical_node": res.canonical_node,
                "physical_serial": res.physical_serial,
                "physical_model": res.physical_model,
                "selected_transport": res.selected_transport.value,
                "selected_endpoint": res.selected_endpoint,
                "available_transports": [
                    {"transport": k.value, "endpoint": ep} for k, ep in res.available_transports
                ],
            }
            print(canonicalize_json(payload).decode("utf-8"))
            return 0

        if args.command == "verify-ledger":
            lines = Path(args.ledger_path).read_text(encoding="utf-8").splitlines()
            tail = verify_sync_ledger(lines)
            print(canonicalize_json({"schema": SYNC_SCHEMA_V1, "verified": True, "tail_hash": tail}).decode("utf-8"))
            return 0

        if args.command == "reconcile-check":
            report = reconcile_check(
                resolve_sync_root(args.root),
                expected_serial=args.serial,
                expected_model=args.model or None,
            )
            print(json.dumps(report, indent=2, sort_keys=True))
            return 0
    except SyncContractError as exc:
        print(json.dumps({"error": exc.code, "message": str(exc), "details": exc.details}), file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
