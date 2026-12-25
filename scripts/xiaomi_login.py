#!/usr/bin/env python3
"""Password login to the Xiaomi cloud (xiaomiio sid) with optional image captcha.

Run it interactively; the password is read with getpass (not echoed, not in shell history):

    python scripts/xiaomi_login.py

REALITY CHECK (our run, 2026-12): this password+captcha script alone never got through --
Xiaomi kept answering 87001. What actually worked was: the response carried a
`notificationUrl`; the account owner signed in and completed verification in a browser
page; after that, re-running this API password login succeeded directly (`result: ok`,
`code: 0`, `securityStatus: 0`). If your response has `notificationUrl`, do the web
login first. See README section 1.

Otherwise: first run may fail with 87001 and save `<state>/captcha.jpg`. Open that image,
then run again: the script asks for the captcha code. Answer promptly -- captchas expire.

Notes learned the hard way:
  * the captcha field name is `captCode`, not `captcha`;
  * do NOT request serviceLogin again between reading captcha.jpg and answering it --
    a new serviceLogin rotates the session captcha. The script keeps the first _sign and
    reuses it whenever a captcha code is supplied; leaving the captcha blank requests a
    fresh sign + captcha;
  * Xiaomi's login endpoint takes these fields in the URL query string (that is how the
    web flow works), so the account name and password MD5 may appear in URL-level logs of
    local proxies. Use a trusted network and don't keep verbose proxy/HTTP debug logs.

State (pickle session, sign, captcha.jpg, session.json) lives in a private directory:
    $CUCO_OTA_HOME  or  ~/.config/cuco-ota-lab  (chmod 700 on POSIX)
Nothing is written inside the repository unless you point CUCO_OTA_HOME there.
"""
from __future__ import annotations

import getpass
import hashlib
import json
import os
import pickle
import sys
import warnings

warnings.filterwarnings("ignore")

try:
    from micloud.miutils import get_session
except ImportError:  # pragma: no cover
    sys.exit("pip install -r requirements.txt first (needs micloud)")

ACCOUNT = "https://account.xiaomi.com"
LOGIN_AUTH = ACCOUNT + "/pass/serviceLoginAuth2"


def state_dir() -> str:
    d = os.environ.get("CUCO_OTA_HOME") or os.path.join(os.path.expanduser("~"), ".config", "cuco-ota-lab")
    os.makedirs(d, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
    return d


def main() -> int:
    d = state_dir()
    state_file = os.path.join(d, "login_session.pkl")
    sign_file = os.path.join(d, "sign.txt")
    captcha_file = os.path.join(d, "captcha.jpg")
    session_file = os.path.join(d, "session.json")

    user = os.environ.get("XM_USER") or input("Xiaomi account (phone / email / uid): ").strip()
    pw = os.environ.get("XM_PASS") or getpass.getpass("Xiaomi password (hidden): ")
    cap = os.environ.get("XM_CAPTCHA")
    if cap is None:
        if os.path.exists(captcha_file) and os.path.exists(sign_file):
            cap = getpass.getpass("Captcha from captcha.jpg (blank = get a fresh one): ").strip()
        else:
            cap = ""

    s = pickle.load(open(state_file, "rb")) if os.path.exists(state_file) else get_session()

    if cap and os.path.exists(sign_file):
        # Reuse the _sign that belongs to the captcha currently served in this session.
        sign = open(sign_file, encoding="utf-8").read().strip()
    else:
        r = s.get(ACCOUNT + "/pass/serviceLogin?sid=xiaomiio&_json=true")
        j = json.loads(r.text.replace("&&&START&&&", ""))
        sign = j.get("_sign", "")
        with open(sign_file, "w", encoding="utf-8") as fh:
            fh.write(sign)

    post = {
        "sid": "xiaomiio",
        "hash": hashlib.md5(pw.encode()).hexdigest().upper(),
        "callback": "https://sts.api.io.mi.com/sts",
        "qs": "%3Fsid%3Dxiaomiio%26_json%3Dtrue",
        "user": user,
        "_json": "true",
    }
    if sign:
        post["_sign"] = sign
    if cap:
        post["captCode"] = cap

    r = s.post(
        LOGIN_AUTH,
        params=post,
        headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/x-www-form-urlencoded"},
        allow_redirects=False,
    )
    j2 = json.loads(r.text.replace("&&&START&&&", ""))
    with open(state_file, "wb") as fh:
        pickle.dump(s, fh)

    if j2.get("result") == "ok":
        loc = j2.get("location") or ""
        if loc:
            s.get(loc, allow_redirects=True)
        st = s.cookies.get("serviceToken") or j2.get("serviceToken")
        data = {
            "user_id": j2.get("userId"),
            "ssecurity": j2.get("ssecurity"),
            "service_token": st,
            "cuser_id": j2.get("cUserId"),
            "pass_token": j2.get("passToken"),
        }
        with open(session_file, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        try:
            os.chmod(session_file, 0o600)
            os.chmod(state_file, 0o600)
        except OSError:
            pass
        with open(state_file, "wb") as fh:
            pickle.dump(s, fh)
        print("login ok; wrote credential session under", d, "(service_token present:", bool(st), ")")
        return 0

    print("login failed: code", j2.get("code"), "-", (j2.get("desc") or j2.get("description") or "")[:120])
    if j2.get("notificationUrl"):
        # Our actual successful route: open this in a browser, sign in there, then rerun.
        print("web verification required; open this URL in a browser, sign in, then run again:")
        print(j2["notificationUrl"])
    cu = j2.get("captchaUrl")
    if cu:
        r = s.get(ACCOUNT + cu)
        with open(captcha_file, "wb") as fh:
            fh.write(r.content)
        with open(state_file, "wb") as fh:
            pickle.dump(s, fh)
        print(f"saved {captcha_file} ({len(r.content)} bytes). Open it, then run this script again and type the letters.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
