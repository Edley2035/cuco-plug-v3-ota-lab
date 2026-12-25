#!/usr/bin/env python3
"""Ask Xiaomi cloud for the latest official firmware of a model, download it, verify md5.

Needs session.json from xiaomi_login.py. The binaries are Xiaomi's copyrighted work:
they are downloaded to a local git-ignored folder and must not be redistributed.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mi_cloud import call  # noqa: E402


def download(url: str, dest: str, expect_md5: str) -> bool:
    h = hashlib.md5()
    n = 0
    try:
        with requests.get(url, stream=True, timeout=60) as r:
            if r.status_code != 200:
                print(f"{os.path.basename(dest)}: HTTP {r.status_code} (URL not printed: it carries a temporary signature)")
                return False
            with open(dest, "wb") as f:
                for chunk in r.iter_content(65536):
                    if chunk:
                        f.write(chunk)
                        h.update(chunk)
                        n += len(chunk)
    except requests.RequestException as e:
        # Do not print str(e): it can embed the signed download URL.
        print(f"{os.path.basename(dest)}: download failed ({type(e).__name__}); URL hidden")
        return False
    got = h.hexdigest()
    ok = (got == expect_md5)
    print(f"{os.path.basename(dest)}: {n} bytes md5={got} expect={expect_md5} {'OK' if ok else 'MISMATCH'}")
    return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="cuco.plug.v3")
    ap.add_argument("--out", default="fw")
    args = ap.parse_args()

    r = call("https://api.io.mi.com/app/v2/device/latest_ver", {"model": args.model})
    res = r.get("result") if isinstance(r, dict) else None
    if not isinstance(res, dict) or not res.get("url"):
        if isinstance(r, dict):
            print("latest_ver failed: code", r.get("code"), "-", str(r.get("message") or "")[:120])
        else:
            print("latest_ver failed: unexpected response type", type(r).__name__)
        return 1

    print("version:", res.get("version"), "| md5:", res.get("md5"), "| mcu:", res.get("mcu_version"))
    os.makedirs(args.out, exist_ok=True)

    jobs = [("url", "md5", f"{args.model}_fw_{res.get('version')}.bin")]
    if res.get("mcu_safe_url") or res.get("mcu_url"):
        jobs.append(("mcu_safe_url", "mcu_md5", f"{args.model}_mcu_{res.get('mcu_version', 'unknown')}.bin"))

    all_ok = True
    for url_key, md5_key, name in jobs:
        url = res.get(url_key) or res.get(url_key.replace("_safe", "")) or ""
        if not url:
            print("skip", name, "(no url)")
            continue
        all_ok &= download(url, os.path.join(args.out, name), res.get(md5_key) or "")
    return 0 if all_ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
