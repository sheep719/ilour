"""Build an HMAC-signed update archive from a source tree.

Usage:
  python tools/build_update.py --source PATH --version v1 --output pkg.zip \
      --key "$(...)"

The key can also be supplied through EC_UPDATE_HMAC_KEY or the local secret
ring entry `update_hmac`. The signature is written next to the archive.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import sys
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ops.updater import EXACT_FILES, PREFIXES, safe_relative  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--announcement", default="")
    parser.add_argument("--key", default="")
    args = parser.parse_args()

    key = args.key or ""
    if not key:
        import os
        key = os.environ.get("EC_UPDATE_HMAC_KEY", "")
    if not key:
        print("missing signing key", file=sys.stderr)
        return 1

    files: dict[str, str] = {}
    with ZipFile(args.output, "w") as archive:
        for path in sorted(args.source.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(args.source).as_posix()
            try:
                safe = safe_relative(rel)
            except Exception:
                continue
            if safe not in EXACT_FILES and not any(safe.startswith(p) for p in PREFIXES):
                continue
            data = path.read_bytes()
            archive.writestr(safe, data)
            files[safe] = hashlib.sha256(data).hexdigest()
        manifest = {"version": args.version, "announcement": args.announcement,
                    "files": files}
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    signature = hmac.new(key.encode("utf-8"), args.output.read_bytes(), hashlib.sha256)
    sig_path = args.output.with_suffix(args.output.suffix + ".sig")
    sig_path.write_text(signature.hexdigest(), encoding="utf-8")
    print(f"built {args.output} ({len(files)} files) and {sig_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
