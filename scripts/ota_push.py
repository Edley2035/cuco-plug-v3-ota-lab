#!/usr/bin/env python3
"""Push a (possibly modified) image to a cuco.plug.v3 over the Xiaomi cloud miIO.ota method.

Needs session.json from xiaomi_login.py. Arguments are all yours: no DID/URL/md5 is baked in.

Example (values from our lab run; --url must be the URL your own mock CDN answers on):
    python ota_push.py --did <YOUR_DID> --md5 <MD5_OF_FILE> --length <BYTES> \
        --url https://iot-ota-cdn.io.mi.com/miio_fw/repack_probe_<OLD_OFFICIAL_MD5>.bin \
        --cert-verify optional

Why signed_file=False: the cloud accepted this path and the device installed an image
whose only modifications were a test string + recomputed ESP SHA-256 + RECOVERYTAG
length/CRC, with md5 matching. We did NOT need any Xiaomi cryptographic signature for
this model/firmware 1.1.3 when sending this way. See README for the caveats.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mi_cloud import call, rpc  # noqa: E402


def _res(r):
    if isinstance(r, dict):
        return r.get("result")
    return r


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--did", required=True)
    ap.add_argument("--url", required=True, help="app_url sent to miIO.ota (https, on iot-ota-cdn.io.mi.com)")
    ap.add_argument("--md5", required=True, help="md5 hex of the exact file served at --url")
    ap.add_argument("--length", type=int, required=True, help="byte length of that file")
    ap.add_argument("--cert-verify", choices=["optional", "verify"], default=None)
    ap.add_argument("--proc", default="dnld")
    ap.add_argument("--mode", default="normal")
    ap.add_argument("--timeout", type=float, default=180)
    args = ap.parse_args()

    params = {
        "app_url": args.url,
        "file_md5": args.md5,
        "proc": args.proc,
        "mode": args.mode,
        "signed_file": False,
        "original_length": args.length,
    }
    if args.cert_verify:
        params["cert_verify"] = args.cert_verify

    r = rpc(args.did, "miIO.ota", params)
    if isinstance(r, dict):
        print("miIO.ota -> code:", r.get("code"), "message:", str(r.get("message") or "")[:80],
              "result:", r.get("result") if isinstance(r.get("result"), list) else "...", flush=True)
    else:
        print("miIO.ota -> unexpected response type", type(r).__name__, flush=True)
    if not isinstance(r, dict) or r.get("code") != 0:
        return 2

    t0 = time.time()
    last = None
    saw_install = False
    while time.time() - t0 < args.timeout:
        time.sleep(1.5)
        state = _res(rpc(args.did, "miIO.get_ota_state"))
        prog = _res(rpc(args.did, "miIO.get_ota_progress"))
        sv = state[0] if isinstance(state, list) and state else state
        pv = prog[0] if isinstance(prog, list) and prog else prog
        line = (str(sv), str(pv))
        if line != last:
            print(f"[{time.time()-t0:5.1f}s] state={sv} progress={pv}", flush=True)
            last = line
        if sv in ("installing", "installed") or pv == 100:
            saw_install = True
        if sv == "idle" and pv == 101 and (saw_install or time.time() - t0 > 12):
            break

    print("saw install stage:", saw_install, "elapsed:", round(time.time() - t0, 1), "s")
    now = int(time.time())
    logs = call(
        "https://api.io.mi.com/app/user/get_user_device_data",
        {"did": args.did, "key": "ota_error", "type": "event", "time_start": now - 300, "time_end": now + 5, "limit": 8},
    )
    # Print only the event text, with IPv4 addresses masked; raw events also carry DID/uid.
    vals = []
    if isinstance(logs, dict) and isinstance(logs.get("result"), list):
        for item in logs["result"]:
            if isinstance(item, dict) and item.get("value"):
                vals.append(re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "<IP>", str(item["value"]))[:200])
    if vals:
        print("recent ota_error values (IPs masked):", vals)
    else:
        print("recent ota_error: none (or no permission to list events)")
    return 0 if saw_install else 1


if __name__ == "__main__":
    raise SystemExit(main())
