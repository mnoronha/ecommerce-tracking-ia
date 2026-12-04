#!/usr/bin/env python3
"""
NoroLabs → Local Obsidian Vault Sync CLI (Delivery 3).

Lightweight zero-dependency Python 3 script (stdlib only) to sync canonical
Markdown projections from `GET /agency/v1/obsidian/export` into a local
Obsidian vault on Windows, macOS, or Linux with a single command.

Folder layout written inside `--vault`:
  Clientes/<Cliente>/Atas/<YYYY-MM-DD>-<slug>.md
  Clientes/<Cliente>/Otimizacoes.md
  Clientes/<Cliente>/Aprendizados.md
  Clientes/<Cliente>/Relatorios/<YYYY-MM-DD>-<weekly|monthly>-v<N>.md

Environment variables (optional defaults so you can run with zero flags):
  OBSIDIAN_LOCAL_VAULT_PATH   e.g. C:\\Users\\maico\\Obsidian\\NoroLabs
  NORO_API_URL                default: https://ecommerce-tracking-ia-production.up.railway.app
  AGENCY_API_ADMIN_KEY        (or AGENCY_API_PLATFORM_KEY)

Usage:
  python scripts/sync_obsidian_vault.py --vault "C:\\Users\\maico\\Obsidian\\NoroLabs"
  python scripts/sync_obsidian_vault.py --vault ./vault --client dipua --dry-run
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_API_URL = "https://ecommerce-tracking-ia-production.up.railway.app"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_target_path(vault_root: Path, rel_path: str) -> Path:
    """Resolve `rel_path` strictly inside `vault_root` (blocks path traversal)."""
    normalized = rel_path.replace("\\", "/").lstrip("/")
    parts = [p for p in normalized.split("/") if p and p != "."]
    if not parts or any(p == ".." for p in parts):
        raise ValueError(f"Unsafe relative path from export: {rel_path!r}")
    root_resolved = vault_root.resolve()
    target = (root_resolved / Path(*parts)).resolve()
    try:
        target.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError(f"Path escapes vault root: {rel_path!r}") from exc
    return target


def fetch_export(
    *,
    api_url: str,
    token: str,
    client_id: str | None = None,
    include_internal: bool = True,
    since: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    params: dict[str, str] = {"include_internal": "true" if include_internal else "false"}
    if client_id:
        params["client_id"] = client_id
    if since:
        params["since"] = since

    base = api_url.rstrip("/")
    url = f"{base}/agency/v1/obsidian/export?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"Export API returned HTTP {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Failed connecting to {base}: {exc.reason}") from exc


def sync_files_to_vault(
    vault_root: Path,
    files: list[dict[str, Any]],
    *,
    dry_run: bool = False,
) -> dict[str, int]:
    """Write exported Markdown files incrementally (SHA-256 diffing)."""
    counts = {"created": 0, "updated": 0, "unchanged": 0}
    if not dry_run:
        vault_root.mkdir(parents=True, exist_ok=True)

    for entry in files:
        rel_path = str(entry.get("path") or "")
        content = str(entry.get("content") or "")
        if not rel_path:
            continue

        target = _safe_target_path(vault_root, rel_path)
        encoded = content.encode("utf-8")
        remote_hash = str(entry.get("sha256") or _sha256_bytes(encoded))

        if target.exists():
            local_hash = _sha256_bytes(target.read_bytes())
            if local_hash == remote_hash:
                counts["unchanged"] += 1
                continue
            counts["updated"] += 1
            action = "UPDATE"
        else:
            counts["created"] += 1
            action = "CREATE"

        if dry_run:
            print(f"[DRY-RUN {action}] {rel_path}")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(encoded)
            print(f"[{action}] {rel_path}")

    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync NoroLabs canonical Markdown projections into a local Obsidian vault.",
    )
    parser.add_argument(
        "--vault",
        default=os.getenv("OBSIDIAN_LOCAL_VAULT_PATH", ""),
        help="Path to your local Obsidian vault folder (or set OBSIDIAN_LOCAL_VAULT_PATH).",
    )
    parser.add_argument(
        "--api-url",
        default=os.getenv("NORO_API_URL", DEFAULT_API_URL),
        help=f"Noro API base URL (default: {DEFAULT_API_URL}).",
    )
    parser.add_argument(
        "--token",
        default=os.getenv("AGENCY_API_ADMIN_KEY") or os.getenv("AGENCY_API_PLATFORM_KEY") or "",
        help="Agency API Bearer token (defaults to AGENCY_API_ADMIN_KEY / AGENCY_API_PLATFORM_KEY).",
    )
    parser.add_argument(
        "--client",
        default=None,
        help="Optional client slug to sync only one client (e.g. dipua, lk-sneakers).",
    )
    parser.add_argument(
        "--exclude-internal",
        action="store_true",
        help="Export CLIENT_SAFE content only (omit INTERNAL_ONLY agency notes/risks).",
    )
    parser.add_argument(
        "--since",
        default=None,
        help="Optional ISO-8601 date/timestamp filter.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview files that would be created/updated without writing to disk.",
    )

    args = parser.parse_args(argv)

    if not args.vault:
        print("ERROR: inform --vault <path> or set OBSIDIAN_LOCAL_VAULT_PATH.", file=sys.stderr)
        return 2
    if not args.token:
        print("ERROR: inform --token <key> or set AGENCY_API_ADMIN_KEY / AGENCY_API_PLATFORM_KEY.", file=sys.stderr)
        return 2

    payload = fetch_export(
        api_url=args.api_url,
        token=args.token,
        client_id=args.client,
        include_internal=not args.exclude_internal,
        since=args.since,
    )
    files = payload.get("files") or []
    counts = sync_files_to_vault(Path(args.vault), files, dry_run=args.dry_run)
    clients = ", ".join(payload.get("clients_exported") or []) or "none"
    print(
        f"Sync complete — clients=[{clients}] "
        f"created={counts['created']} updated={counts['updated']} unchanged={counts['unchanged']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
