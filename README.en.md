# cuco.plug.v3 / Xiaomi Mi Smart Plug 3 — Custom Firmware OTA Lab Notes

[中文](README.md) | **English**

**For learning, research, and your own devices only.** Modifying firmware can brick a device, void its warranty, or break power/safety functions; you do so at your own risk. Do not use this on devices you do not own. Cloud endpoints, domains and firmware mentioned here belong to Xiaomi; this repository **does not redistribute** any Xiaomi firmware binaries.

Tested device: `cuco.plug.v3` (Xiaomi Mi Smart Plug 3, ESP32-C3), firmware `1.1.3` (MCU `0018`).

One-line summary: **On this device, with this firmware, using the `signed_file=False` OTA path, a modified image was accepted by the cloud and downloaded and installed by the device after recomputing the ESP SHA-256, the trailing 40-byte RECOVERYTAG length/CRC, and handing the new md5 to `miIO.ota`. We did not hit a cryptographic signature gate on this path.** But read "Boundaries and open questions" below before generalising this to "any Xiaomi device can be flashed freely".

---

## Test results (2026-12)

| Image pushed | Device reaction |
|---|---|
| Stock 1.1.3 image (re-sealed, byte-identical to stock) | `downloading 1→50 → downloaded → installed 100 → idle 101`, `ota_error` empty, device healthy |
| Modified image: one log string at file offset `0x144e0` replaced by a shorter ASCII sentence (padded with spaces, total length unchanged); SHA-256, RECOVERYTAG CRC and md5 recomputed | **Also installed**, `ota_error` empty; after reboot `fw_ver 1.1.3`, switch/power readings normal |

A byte-by-byte comparison of the modified image against stock shows **59 differing bytes in the whole file**: 23 bytes changed inside the 32-byte log-string slot (the new sentence is 29 bytes + 3 padding spaces), plus the updated 32-byte SHA-256 and 4-byte trailer CRC. Note that "changed 29 bytes" refers to the new sentence length, not the number of differing bytes.

---

## Layout

```
scripts/
  xiaomi_login.py    API password login (getpass + image captcha as fallback; in our run we used web login first — see section 1)
  mi_cloud.py        Thin wrapper for signed requests (call / rpc)
  fetch_firmware.py  Query latest firmware for a model (cuco.plug.v3), download, verify md5
  fw_tool.py         Inspect firmware / verify / reseal / patch strings in place
  serve_https.py     Local HTTPS server (HTTP/1.1 + throttling; this is how our device finished downloading)
  ota_push.py        Trigger OTA through Xiaomi cloud `miIO.ota`
  make-cert.sh       Generate a self-signed cert with CN/SAN = iot-ota-cdn.io.mi.com
```

`.gitignore` ignores runtime artifacts such as `session.json`, `login_session.pkl`, captcha images, `*.pem`, `*.bin`, `*.pkl`, `serve/`, `fw/`. It **only protects untracked files**: do not use `git add -f`, and do not `zip -r` the whole directory and ship it. Login state is not stored in this directory by default either; it goes to `~/.config/cuco-ota-lab/` (override with `CUCO_OTA_HOME`).

---

## 0. Prerequisites

- Python 3.10+, `pip install -r requirements.txt` (`micloud`, `requests`).
- A Linux/Windows PC that can sign in to Mi Home, a plug bound to your Xiaomi account, and **your own** Xiaomi account.
- A router you control: it must be able to resolve `iot-ota-cdn.io.mi.com` to your computer on the LAN via DNS (dnsmasq, or a transparent proxy with fake-IP on OpenWrt; see section 5).
- `openssl` 3.0+ (must support `-addext`).
- Do not experiment on a production or otherwise important network; back up router configuration first.

## 1. Signing in to Xiaomi Cloud (what actually worked for us was web login)

> **To be clear about the route that actually worked: we ended up signing in through the web page.** `scripts/xiaomi_login.py` in this repo is a scripted account-password + image-captcha implementation; in our run Xiaomi kept replying `87001 验证码输入错误` ("captcha input error") and the script alone never got through. What worked was: the API returned a `notificationUrl`; the account owner opened that Xiaomi identity-verification page in Chrome and completed sign-in there; after that, running the API password login again with the same account succeeded without a captcha (`result: ok` / `code: 0` / `securityStatus: 0`), and only then did we get `session.json`.

**What we actually did:**

1. When the password-API login responds with a `notificationUrl` (web verification required), open that URL in a browser and let the account owner sign in and complete the second-factor step on the page.
2. Once the web flow has established trust for the account/device, run the API password login again (`scripts/xiaomi_login.py`). It may now skip the captcha and return `result: ok, code: 0, desc: 成功` with `ssecurity / serviceToken / passToken / userId / cUserId` etc. You can keep `last_resp.json` to check the response (sensitive; do not commit).
3. The script writes this session to `session.json` inside the private state directory, and `mi_cloud.py` reads it from there.

We also tried reading cookies (`serviceToken`, `passToken`, `userId`, ...) from the browser session via Chrome DevTools Protocol, but `ssecurity` was missing, and that route requires messing with a debug port and can damage your browser profile — **not recommended**. "Web verification once → API password login" is the simplest path.

**Why the captcha flow is still in `xiaomi_login.py`:** other networks/accounts may not trigger the web second-factor step. The script implements password MD5 + `captCode` image captcha as described by the community (the field name is `captCode`, not `captcha`; and when retrying with a code you **must not GET `pass/serviceLogin` again**, because that rotates the session captcha — hence the script stores the first `_sign` in `sign.txt` and reuses it when a code is supplied). On **our** account it never got past the captcha independently, so treat it as a fallback/reference, not the path we verified. If you are also stuck at 87001 and see a `notificationUrl` in the log/response, do the web login instead.

**Interactive usage** (account via `input()`, password via `getpass` hidden input — no echo, and unlike `export XM_PASS=...` it does not end up in shell history):

```bash
python scripts/xiaomi_login.py
# Xiaomi account (phone / email / uid): <your Xiaomi account>
# Xiaomi password (hidden): <not echoed>
# If an image captcha is required, open captcha.jpg in the state directory as prompted, rerun, and type the letters.
```

Also note: this Xiaomi login endpoint takes its fields in the URL query string (`params=post`), so the account name and password digest may show up in URL logs of local proxies/debugging tools — do not use it on untrusted networks, and do not share verbose HTTP debug logs.

Login state (`login_session.pkl`, `sign.txt`, `captcha.jpg`, `session.json`) is stored under `~/.config/cuco-ota-lab/` by default (chmod 700 on POSIX; `%USERPROFILE%\.config\cuco-ota-lab` on Windows); override with `CUCO_OTA_HOME`. `session.json` contains `ssecurity / service_token / pass_token` and is equivalent to a full login session — **never commit or share it**. Delete the whole directory when you are done.

## 2. Fetch the official firmware

```bash
python scripts/fetch_firmware.py --model cuco.plug.v3 --out fw
```

It calls `https://api.io.mi.com/app/v2/device/latest_ver` with data `{"model":"cuco.plug.v3"}` only. The response includes `version / url / md5 / mcu_version / mcu_safe_url / mcu_md5 ...` (`url` is a time-limited signed CDN link, so do not commit raw responses). The script downloads `fw/cuco.plug.v3_fw_<ver>.bin` and the MCU package, then verifies their md5.

> This step only asks the latest version for a public model; no DID is needed. Passing a DID to `/v2/device/latest_ver` may actually return `code -8 cant check did`. The downloaded firmware is Xiaomi copyrighted material: use it for local research only. **Do not push it to git and do not attach it to a release.**

## 3. What the firmware looks like (1.1.3)

`python scripts/fw_tool.py info fw/cuco.plug.v3_fw_1.1.3.bin`

```
[0x0 .. 0x175f84)        ESP32-C3 app image: magic 0xE9, 5 segments, entry 0x42000020
   seg0 load 0x3c140020 len 0x3aea0    (rodata etc.)
   seg1 load 0x3fc935b0 len 0x3f90
   seg2 load 0x40380000 len 0x11b8
   seg3 load 0x42000020 len 0x131b54   (code)
   seg4 load 0x403811b8 len 0x4408
[0x175f84 .. 0x175f90)   zero padding
[0x175f90 .. 0x175fb0)   32-byte ESP-IDF SHA-256 covering [0 .. 0x175f90)
[0x175fb0 .. 0x175fd8)   40-byte RECOVERYTAG trailer
```

The appended 40 bytes (same format as the open-source AP01 custom firmware):

| Offset | Length | Meaning |
|---|---|---|
| +0 | 24 | ASCII text `0x5245434f56455259544147` (i.e. the hex of `0x` + `RECOVERYTAG`) |
| +24 | 8 | `01 00 02 00 00 00 00 00` (observed constant, kept as-is) |
| +32 | 4 | big-endian u32: total file length (1.1.3: `0x00175fd8` = 1531864) |
| +36 | 4 | little-endian u32 CRC32: `zlib.crc32(data[:-4], 0xFFFFFFFF) ^ 0xFFFFFFFF` |

Measured on stock: total length `1531864`, CRC `0x5375209d`, md5 `736410e948472c72145369e27d850091`; `0x5245434f...` occurs twice in the file (at `0xf5d0` and at the tail `0x175fb0`); the trailer uses the last one. Code and strings inside this 1.1.3 image are plaintext, and there is no 4KB-aligned ESP Secure Boot v2 signature block at the tail. Note: **readable app code and local acceptance do not prove that device flash is unencrypted or that eFuse/Secure Boot/anti-rollback are disabled**; that requires device-side information.

Other "signature/tag" logic is visible in strings: `signed_file: %d, original_length: %lu`, `"original_length" not found when "signed_file" is true`, `fw tag verify begin...`, `pems verify...`, `invalid tlv format`, `fw tag verified error`, `fw signature verified error`, `miio_ota_verify`; TLV field names include `version / pdid / rom_type / model / min version / max version / incompatible inc version`. These look like checks for signed vendor packages; **our `signed_file=False` path did not trigger anything that blocked us** (see "Boundaries and open questions").

## 4. Patching and re-sealing

Patch an ASCII string (must be unique; the new string must not be longer than the old one — shorter is padded with spaces to keep the length):

```bash
python scripts/fw_tool.py patch-string fw/cuco.plug.v3_fw_1.1.3.bin \
  --old '<unique ASCII log string to replace>' --new '<shorter ASCII replacement>' -o fw/custom.bin
```

Or edit bytes yourself and recompute the checks:

```bash
python scripts/fw_tool.py reseal fw/edited.bin -o fw/custom.bin
```

It first writes `SHA-256(bytes[:0x175f90])` back to `0x175f90` (make sure all edits are done first), then writes the total length (big-endian) and `recovery_crc(data[:-4])` (little-endian) into the trailer. **Any single byte you change requires re-sealing, or the device will reject the download after fetching it.**

Record the new md5 and length:

```bash
md5sum fw/custom.bin
stat -c %s fw/custom.bin
```

Place the file in the local server directory under the path named with the **old official md5** (next section):

```bash
mkdir -p serve/miio_fw
cp fw/custom.bin serve/miio_fw/repack_probe_736410e948472c72145369e27d850091.bin
```

## 5. Impersonating the CDN on your LAN (self-signed certificate + throttled HTTPS)

> Only one DNS name is redirected. Back up the router before touching it and write down how to restore it. `<LAPTOP_IP>` below is the LAN address of the computer running the service (a placeholder, not a real address).

**DNS**: make LAN clients resolve `iot-ota-cdn.io.mi.com` to `<LAPTOP_IP>`.

- With dnsmasq on the router: add `address=/iot-ota-cdn.io.mi.com/<LAPTOP_IP>` and restart/reload dnsmasq.
- If a transparent proxy or DNS interception (fake-IP, port-53 redirect, etc.) is also active on the router, editing dnsmasq alone may not be enough because client queries get forwarded to the proxy. In that case also pin `iot-ota-cdn.io.mi.com` to `<LAPTOP_IP>` in the proxy's own domain-override/hosts config and reload it. Syntax differs per proxy, so follow its docs. To verify, query that name from the laptop using the router IP as DNS server: it should return `<LAPTOP_IP>` while other names still resolve normally.

**Certificate** (both CN and SAN must be the domain):

```bash
sh scripts/make-cert.sh        # creates ota-cert.pem / ota-key.pem, self-signed, 10 years
```

**Start the server** (port 443 requires admin/root):

```bash
python scripts/serve_https.py --root serve --cert ota-cert.pem --key ota-key.pem
```

The points below are pitfalls we hit on our device and the configuration that eventually worked (one success does not prove these are the only or necessary causes, but they are worth trying first when reproducing):

1. `protocol_version="HTTP/1.1"` + `Connection: close` + a Server header that looks like nginx. With the default HTTP/1.0 the device did send GET, but `ota_error` stored the whole response header; after we changed protocol and headers the error changed to the next one, so these changes were made together and we cannot attribute the difference to any single one.
2. **Throttling**: with the default `SimpleHTTPRequestHandler` blasting 16KiB at a time, the server had written **81920 bytes (5 × 16384)** before the next write was reset by the peer; the device reported `TLS/TCP Read Error, -0x7100, <LAPTOP_IP>`. After switching to **4096 bytes then sleep 4ms** + `TCP_NODELAY`, all 1531864 bytes were `SENT_OK` and the device progress crawled from 1% to 100. The 81920 is only what the sender had already written; it is not proof that the device parsed or verified 80KiB. Still, throttling did change the outcome from failure to installed.
3. Make sure no stale server process still occupies port 443 (we hit a leftover process that completed the TLS handshake but returned zero bytes).

**Error reference (observed)**:
- `TLS Open Failed, -0x2700` → certificate verification failed (no `cert_verify` or mode `verify`).
- Server log shows `ConnectionResetError [Errno 10054]` after 81920 bytes, device reports `TLS/TCP Read Error, -0x7100` → sending too fast; throttle.
- TLS handshake succeeds but peer returns zero bytes → check whether a stale process holds port 443, or whether the server itself is misbehaving.

## 6. Push through Xiaomi cloud `miIO.ota`

```bash
python scripts/ota_push.py --did '<YOUR_DEVICE_DID>' \
  --md5 "$(md5sum fw/custom.bin | cut -d' ' -f1)" --length "$(stat -c %s fw/custom.bin)" \
  --url 'https://iot-ota-cdn.io.mi.com/miio_fw/repack_probe_736410e948472c72145369e27d850091.bin' \
  --cert-verify optional
```

Params for `miIO.ota` (via `https://api.io.mi.com/app/home/rpc/<did>`, method=`miIO.ota`):

```json
{
  "app_url": "https://iot-ota-cdn.io.mi.com/miio_fw/repack_probe_...bin",
  "file_md5": "<new file md5>",
  "proc": "dnld",
  "mode": "normal",
  "signed_file": false,
  "original_length": 1531864,
  "cert_verify": "optional"
}
```

Observed notes:
- `app_url` must be `https://`: with `http://` on the same domain the cloud returns `{"error":{"code":-30000,"message":"sys undefined error."}}` and the device does nothing.
- `app_url` pointing to a LAN IP or another path name gets rejected by cloud / `ota bucket not permit`-style errors; the domain must be `iot-ota-cdn.io.mi.com`, and the path that was allowed for us is `/miio_fw/repack_probe_736410e948472c72145369e27d850091.bin` — the hex part is the **stock package's md5**, and we kept that filename after modifying the package. The exact path whitelist rule in the cloud is not fully understood.
- **Without `cert_verify` / with `"verify"`**: cloud accepts (`code 0`, `result ["ok"]`), then the device reports `ota_error = ["TLS Open Failed, -0x2700, …"]`. Only with `"optional"` did the device actually GET the file.
- Success sequence (polling `miIO.get_ota_state` / `miIO.get_ota_progress`): `downloading` progress 1→50, `downloaded` 50, `installed` 100, then briefly `progress 101` / `state idle`. `user/get_user_device_data` with key=`ota_error` is empty.
- The device-side `miIO.ota` seems to accept other params too (`app_hostip_list`, `mcu_url`, `mcu_signed_file`, ...); not tested in detail. `file_md5` must equal the md5 of the actual file served.
- With `proc: "dnld"` we expected download only, but the device also went through `installed` and rebooted into the new firmware (`life` counter reset). So **do not treat it as a risk-free drill**; for a download-only test, see AP01's `download_only` approach or watch the state yourself.

## 7. Boundaries and open questions (important)

- We only tested **ESP32-C3 main firmware 1.1.3, `signed_file=False`, same-version package**; the MCU package (152,992 bytes, starts with `MI.TFOTA`) was neither touched nor pushed.
- A modified package installing only proves the device did not reject it **on this path**. Static strings do contain `fw tag verify`, `fw signature verify`, PEM certs and TLV logic (version/pdid/rom_type/model/…); whether `signed_file=True`, other models/versions, or devices with eFuse/Secure Boot/anti-rollback behave the same is **untested — do not assume**.
- We have **not** proven that `fw tag` is the RECOVERYTAG trailer; the community project (AP01) uses the same "recompute 40-byte CRC/length → installed" recipe, and our CRC check is consistent with what the device accepted.
- Editing code segments directly is risky: RISC-V compressed instructions vary in size, moving bytes can crash; editing strings is the most conservative change. For functional changes, disassemble and prepare recovery. Before the test the device ran stock 1.1.3 and we kept the stock package around; however **we cannot promise a reflash of the stock package will rescue the device from any state** (same-version reinstall working does not mean it works with a broken bootloader or corrupted partition).
- We did not make a full flash backup by opening the device or using USB/UART; no guarantee of recovery from a brick.

## 8. Cleanup

- Stop `serve_https.py`; restore router DNS / proxy hosts config (use your backups).
- Delete the private state directory `~/.config/cuco-ota-lab/` (or your `CUCO_OTA_HOME`): it contains `session.json`, `login_session.pkl`, `sign.txt`, `captcha.jpg`. Also delete `*.pem/*.key`, `fw/`, `serve/` from your working tree (ignored by git by default, but do not zip and share them anyway). `serve_https.py` logs omit client IP by default but still contain request paths; skim them before pasting publicly.
- To revoke the session: sign out other devices / change your Xiaomi account password in account security settings.

## Acknowledgements & references

- [wqytommy666/cuktech-screen-controller](https://github.com/wqytommy666/cuktech-screen-controller): AP01 custom firmware scripts. It first publicly documented the Xiaomi firmware trailer's 24-byte `RECOVERYTAG` label, big-endian total length, little-endian CRC variant, and the `signed_file: False` delivery idea; the `cuco.plug.v3` trailer matches it exactly. This project did not copy its source files; `fw_tool.py`'s verification was written independently from that published format. If you later reuse its code, check that repository's licence and attribution requirements first.
- `micloud` (MiCloud client from the python-miio ecosystem): ready-made Xiaomi cloud login and signed requests.
- Disclaimer: Xiaomi, Mi Home, Redmi etc. are trademarks of Xiaomi Inc. This project is not affiliated with or endorsed by Xiaomi. Follow applicable laws and device terms of service.
