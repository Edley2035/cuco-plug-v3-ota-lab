#!/usr/bin/env python3
"""Small signed-request wrapper around micloud, using session.json written by xiaomi_login.py.

The session lives OUTSIDE the repository by default:
    $CUCO_OTA_HOME  or  ~/.config/cuco-ota-lab/session.json
(or pass an explicit path with MI_SESSION=/path/to/session.json).
It contains live Xiaomi credentials (ssecurity, serviceToken, passToken): never commit or share it.
"""
from __future__ import annotations

import json
import os
import sys
import warnings

warnings.filterwarnings("ignore")

try:
    from micloud import MiCloud
except ImportError:  # pragma: no cover
    sys.exit("pip install -r requirements.txt first (needs micloud)")

_MC = None


def default_state_dir() -> str:
    return os.environ.get("CUCO_OTA_HOME") or os.path.join(os.path.expanduser("~"), ".config", "cuco-ota-lab")


def _session_path() -> str:
    return os.environ.get("MI_SESSION") or os.path.join(default_state_dir(), "session.json")


def _client() -> "MiCloud":
    global _MC
    if _MC is not None:
        return _MC
    with open(_session_path(), encoding="utf-8") as fh:
        d = json.load(fh)
    mc = MiCloud()
    mc.user_id = d["user_id"]
    mc.ssecurity = d["ssecurity"]
    mc.service_token = d["service_token"]
    mc.cuser_id = d["cuser_id"]
    mc.pass_token = d["pass_token"]
    mc.locale = "zh_CN"
    mc.default_server = "cn"
    _MC = mc
    return mc


def call(url: str, data: dict | None = None):
    """POST a signed request to a Xiaomi cloud endpoint. Returns parsed JSON or str."""
    raw = _client().request(
        url,
        {"data": json.dumps(data or {}, ensure_ascii=False, separators=(",", ":"))},
    )
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    try:
        return json.loads(raw)
    except Exception:
        return raw


def rpc(did: str, method: str, params: dict | None = None):
    """miIO RPC through the cloud: https://api.io.mi.com/app/home/rpc/<did>."""
    payload = {"method": method}
    if params is not None:
        payload["params"] = params
    return call("https://api.io.mi.com/app/home/rpc/" + str(did), payload)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: mi_cloud.py <https://api.io.mi.com/app/...> [json-data]")
    data = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    result = call(sys.argv[1], data)
    if os.environ.get("MI_RAW_OUTPUT") == "1":
        # Raw cloud responses may contain your account/device details -- opt in explicitly.
        print(json.dumps(result, ensure_ascii=False, indent=1)[:4000])
    elif isinstance(result, dict):
        print("code:", result.get("code"), "| message:", str(result.get("message") or "")[:120],
              "| keys:", sorted(result.keys()))
    else:
        print("response received (not printed; set MI_RAW_OUTPUT=1 to dump, may contain private data)")
