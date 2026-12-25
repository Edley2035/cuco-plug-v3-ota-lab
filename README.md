# cuco.plug.v3 / 米家智能插座3 — 自定义固件 OTA 实验笔记

**中文** | [English](README.en.md)

**仅用于学习、研究和你自己拥有的设备。** 改固件有变砖、失去保修、功耗/安全功能异常等风险，后果自负。不要用在别人的设备上；文中涉及的云端接口、域名和固件版权归小米所有，本仓库**不再分发**任何小米固件二进制。

实测对象：`cuco.plug.v3`（米家智能插座3，ESP32-C3），固件 `1.1.3`（mcu `0018`）。
一句话结论：**在这台设备、这个固件的 `signed_file=False` OTA 路径上，改过的镜像只要重算 ESP SHA-256、末尾 40 字节 RECOVERYTAG 的长度/CRC，并把新的 md5 交给 `miIO.ota`，就能被云端接受、被设备下载并 installed，没有遇到拦路的密码学签名。** 但请看完「边界与未解」一节，不要把它推广成「所有小米设备都能随便刷」。

---

## 实测结果（2026-12）

| 推过去的包 | 设备反应 |
|---|---|
| 官方 1.1.3 原包（重封后逐字节相同） | `downloading 1→50 → downloaded → installed 100 → idle 101`，`ota_error` 空，设备正常 |
| 改过的包：文件偏移 `0x144e0` 一句日志字符串换成另一句更短的 ASCII（尾部补空格，总长不变）；重算 SHA-256、RECOVERYTAG CRC、md5 | **同样 installed**，`ota_error` 空；重启后 `fw_ver 1.1.3`、开关/功率读数正常 |

第二张包与原包逐字节比对，**全文件共 59 处不同**：日志字符串那 32 字节区域里有 23 个字节变了（新句 29 字节 + 3 个补位空格），外加更新后的 32 字节 SHA-256、4 字节 trailer CRC。注意「改了 29 字节」说的是新句子长度，不是不同字节数。

---

## 目录

```
scripts/
  xiaomi_login.py    API 密码登录（getpass + 图形验证码备用；本次实际先走网页登录，见第 1 节）
  mi_cloud.py        带签名请求的薄封装（call / rpc）
  fetch_firmware.py  查云端最新固件（型号 cuco.plug.v3）并下载、核 md5
  fw_tool.py         看固件结构 / 校验、重封、按字符串原地打补丁
  serve_https.py     本地 HTTPS 服务（HTTP/1.1 + 限速；我们这台设备上是这样下完的）
  ota_push.py        通过小米云 miIO.ota 下发
  make-cert.sh       生成 CN/SAN = iot-ota-cdn.io.mi.com 的自签证书
```

`.gitignore` 默认忽略 `session.json`、`login_session.pkl`、验证码、`*.pem`、`*.bin`、`*.pkl`、`serve/`、`fw/` 等运行产物。它**只对未跟踪文件有效**：别用 `git add -f`，也别直接 `zip -r` 整个目录往外发。登录态默认也不写在本目录，而在 `~/.config/cuco-ota-lab/`（可用 `CUCO_OTA_HOME` 改）。

---

## 0. 准备

- Python 3.10+，`pip install -r requirements.txt`（`micloud`、`requests`）。
- 一台能登录「米家」的 Linux/Windows 电脑、和小米账号绑定的插座、**你自己的**小米账号。
- 一台可控的路由器：能在局域网 DNS 上把 `iot-ota-cdn.io.mi.com` 指向你的电脑（dnsmasq，或 OpenWrt 上带 fake-ip 的透明代理，见第 4 节）。
- `openssl`（3.0+，要支持 `-addext`）。
- 不要用生产/重要环境的网络；实验前备份路由器配置。

## 1. 登录小米云（本次实际走的是网页登录）

> **先交代我们实际走通的是哪条路：最后是靠网页登录进去的。** 仓库里的 `scripts/xiaomi_login.py` 是账号密码 + 图形验证码的脚本实现；我们试了很多轮，小米都回 `87001 验证码输入错误`，单靠它没过关。后来在 Chrome 里打开小米账号的身份验证页（API 返回的 `notificationUrl`）由账号主人登好，之后再用同一账号跑一次 API 密码登录，小米不再要验证码，返回 `result: ok` / `code: 0` / `securityStatus: 0`，这才拿到 `session.json`。

**我们这次实际的过程：**

1. 账号密码 API 登录时如果返回 `notificationUrl`（需要网页身份验证），在浏览器里打开这个地址，由账号主人亲自在页面上登录、完成二次验证。
2. 网页那头信任了这个账号之后，再跑一次 API 密码登录（`scripts/xiaomi_login.py`）；这一次可能不触发验证码，直接返回 `result: ok, code: 0, desc: 成功`，带 `ssecurity / serviceToken / passToken / userId / cUserId` 等字段。`last_resp.json` 可留作核对（敏感，别提交）。
3. 脚本把这套票据写进私有状态目录的 `session.json`，`mi_cloud.py` 后续就读它。

我们也曾通过 Chrome DevTools Protocol 从网页会话里读到 `serviceToken`、`passToken`、`userId` 等 cookie，但缺 `ssecurity`，而且那条路要在浏览器里折腾调试端口、还容易弄坏浏览器资料——**不推荐**。走上面「网页验证一次 → API 密码登录」最省事。

**为什么还保留 `xiaomi_login.py` 的验证码流程：** 别人的网络/账号未必会触发网页二次验证，脚本按社区方案实现了密码 MD5 + `captCode` 图形验证码（字段名是 `captCode` 不是 `captcha`；带码重试时**绝不能再 GET 一次 `pass/serviceLogin`**，那会换掉会话里的验证码，所以脚本会把第一次的 `_sign` 存进 `sign.txt` 复用）。只是在**我们这次**的账号上没靠它独立过验证码那一关，所以它是备用/参考，不是本次实测走通的路径。若你也卡在 87001、而日志/响应里有 `notificationUrl`，请改走网页登录。

**交互式运行**（账号 `input()`，密码 `getpass` 隐藏输入，不回显、也不像 `export XM_PASS=...` 那样进 shell 历史）：

```bash
python scripts/xiaomi_login.py
# Xiaomi account (phone / email / uid): <小米账号>
# Xiaomi password (hidden): <密码不回显>
# 若需要图形验证码，按提示打开状态目录里的 captcha.jpg，再跑一次并输入图里的字母。
```

另外注意：小米这个登录接口的字段是放在 URL 查询串里发的（`params=post`），账号和密码摘要可能出现在本机代理/抓包工具的 URL 日志里——别在不可信网络里用，也别把 HTTP 调试日志发出去。

登录态（`login_session.pkl`、`sign.txt`、`captcha.jpg`、`session.json`）默认放在 `~/.config/cuco-ota-lab/`（POSIX 下脚本会 chmod 700；Windows 在 `%USERPROFILE%\.config\cuco-ota-lab`），可用 `CUCO_OTA_HOME` 指定别处。`session.json` 含 `ssecurity / service_token / pass_token`，等于完整登录态，**绝对不能提交或发给别人**。不玩了就把这个目录整个删掉。

## 2. 拿官方固件

```bash
python scripts/fetch_firmware.py --model cuco.plug.v3 --out fw
```

它调用 `https://api.io.mi.com/app/v2/device/latest_ver`，data 只有 `{"model":"cuco.plug.v3"}`。返回里有 `version / url / md5 / mcu_version / mcu_safe_url / mcu_md5 ...`（`url` 是带时效签名的 CDN 链接，所以别把响应原文提交到仓库）。脚本直接下 `fw/cuco.plug.v3_fw_<ver>.bin` 和 MCU 包并核对 md5。

> 这一步只查公开的型号最新版，不需要 DID。`/v2/device/latest_ver` 带 DID 参数反而可能回 `code -8 cant check did`。下载下来的固件是小米版权物，只能自己本地研究，**不要 push 进 git、不要附在 release 里**。

## 3. 固件长什么样（1.1.3）

`python scripts/fw_tool.py info fw/cuco.plug.v3_fw_1.1.3.bin`

```
[0x0 .. 0x175f84)        ESP32-C3 app 镜像：magic 0xE9, 5 段, entry 0x42000020
   seg0 load 0x3c140020 len 0x3aea0    (rodata 等)
   seg1 load 0x3fc935b0 len 0x3f90
   seg2 load 0x40380000 len 0x11b8
   seg3 load 0x42000020 len 0x131b54   (代码)
   seg4 load 0x403811b8 len 0x4408
[0x175f84 .. 0x175f90)   0 填充
[0x175f90 .. 0x175fb0)   32 字节 ESP-IDF SHA-256，覆盖 [0 .. 0x175f90)
[0x175fb0 .. 0x175fd8)   40 字节 RECOVERYTAG trailer
```

追加的 40 字节（与开源项目 AP01 自定义固件用的是同一格式）：

| 偏移 | 长度 | 含义 |
|---|---|---|
| +0 | 24 | ASCII 文本 `0x5245434f56455259544147`（即 `0x` + `RECOVERYTAG` 的 hex） |
| +24 | 8 | `01 00 02 00 00 00 00 00`（实测常量，原样保留） |
| +32 | 4 | 大端 u32：文件总长度（1.1.3 为 `0x00175fd8` = 1531864） |
| +36 | 4 | 小端 u32 CRC32：`zlib.crc32(data[:-4], 0xFFFFFFFF) ^ 0xFFFFFFFF` |

实测原版：总长 `1531864`，CRC `0x5375209d`，md5 `736410e948472c72145369e27d850091`；`0x5245434f...` 在文件里出现两次（`0xf5d0` 处和文件尾 `0x175fb0` 处），尾部必须是最后那个。这个 1.1.3 包里的代码和字符串是明文，尾部没有看到 ESP Secure Boot v2 那种 4KB 对齐的签名块。注意：**应用镜像可读、能被本机 accepted，不等于能证明设备 Flash 没加密或 eFuse/Secure Boot/防回滚没开**，这些要靠设备端信息才能确认。

字符串里还能看到另一套「签名/标签」代码：`signed_file: %d, original_length: %lu`、`"original_length" not found when "signed_file" is true`、`fw tag verify begin...`、`pems verify...`、`invalid tlv format`、`fw tag verified error`、`fw signature verified error`、`miio_ota_verify`；TLV 字段名包含 `version / pdid / rom_type / model / min version / max version / incompatible inc version`。这些像是对「签过名的厂家包」的校验；**本次 `signed_file=False` 的路径没有触发到拦我们的检查**（见「边界与未解」）。

## 4. 改包、重封

改一个 ASCII 字符串（必须唯一且新串不长于旧串，短的部分补空格，长度不变）：

```bash
python scripts/fw_tool.py patch-string fw/cuco.plug.v3_fw_1.1.3.bin \
  --old '<要替换的唯一 ASCII 日志字符串>' --new '<新的更短 ASCII>' -o fw/custom.bin
```

或自己修改字节后重算校验：

```bash
python scripts/fw_tool.py reseal fw/edited.bin -o fw/custom.bin
```

它会先 `SHA-256(bytes[:0x175f90])` 写回 `0x175f90`（注意：必须先改完正文再算），再把总长（大端）和 `recovery_crc(data[:-4])`（小端）写回 trailer。**任何一处字节变了都必须重封，否则设备下载完也会拒。**

记录新文件的 md5 和长度：

```bash
md5sum fw/custom.bin
stat -c %s fw/custom.bin
```

把文件放到本地服务的目录，路径用官方 **旧的 md5** 起名的那条（见下节）：

```bash
mkdir -p serve/miio_fw
cp fw/custom.bin serve/miio_fw/repack_probe_736410e948472c72145369e27d850091.bin
```

## 5. 在局域网里冒充一次 CDN（自签证书 + 限速 HTTPS）

> 只改一条域名解析。动路由器前备份，记下怎么恢复。下面的 `<LAPTOP_IP>` 是你跑服务那台电脑的局域网地址（示例占位，不是真实地址）。

**DNS**：让局域网客户端查 `iot-ota-cdn.io.mi.com` 得到 `<LAPTOP_IP>`。

- 路由器用 dnsmasq：加一行 `address=/iot-ota-cdn.io.mi.com/<LAPTOP_IP>`，重启/reload dnsmasq。
- 若路由器上还有透明代理或 DNS 接管（比如 fake-IP、53 端口 redirect 之类），只改 dnsmasq 可能不生效，因为客户端的查询会被转给代理。这时还要在代理自己的域名覆盖/hosts 配置里把 `iot-ota-cdn.io.mi.com` 固定到 `<LAPTOP_IP>` 并重载。不同代理软件写法不一样，按自己那款的文档来；验证方法：从笔记本把路由器 IP 当 DNS 服务器查询这个域名，应返回 `<LAPTOP_IP>`，同时别的域名仍能正常解析。

**证书**（CN 和 SAN 都要是这个域名）：

```bash
sh scripts/make-cert.sh        # 生成 ota-cert.pem / ota-key.pem，自签、10 年
```

**起服务**（443 端口要管理员/root）：

```bash
python scripts/serve_https.py --root serve --cert ota-cert.pem --key ota-key.pem
```

下面几点是在我们这台设备上踩过的坑和后来能成功的配置（一次成功不能证明这是唯一或必要的原因，但复现时值得先照做）：
1. `protocol_version="HTTP/1.1"` + `Connection: close` + 看着像 nginx 的 Server 头。我们最初用默认 HTTP/1.0 时设备虽然来了 GET，但 `ota_error` 里是整段响应头；改协议和响应头后变了下一种错误，所以这几项是同时改的，没法把变化单独归因。
2. **限速**：默认 `SimpleHTTPRequestHandler` 一次 16KiB 猛灌时，服务端发了 **81920 字节（5 × 16384）** 后下一次写就被 RST，设备报 `TLS/TCP Read Error, -0x7100, <LAPTOP_IP>`。改成每 **4096 字节睡 4ms** + `TCP_NODELAY` 后，1531864 字节全部 `SENT_OK`，设备进度从 1% 慢慢爬到 100。81920 只是发送端已经写出去的字节数，不能直接当成设备已解析或校验到 80KiB 的证据；不过限速后确实从失败变成了 installed。
3. 先确认没有旧的服务进程还占着 443（我们遇到过一次残留进程让 TLS 握手成功却零字节返回）。

**错误对照（实测）**：
- `TLS Open Failed, -0x2700` → 证书校验没过（没带 `cert_verify` 或 `verify` 模式）。
- 服务端日志发到 81920 字节就 `ConnectionResetError [Errno 10054]`，设备报 `TLS/TCP Read Error, -0x7100` → 灌太快，限速。
- TLS 握手后对方一个字节不回 → 检查 443 是否被残留进程占着/服务本身有没有异常。

## 6. 小米云下发 `miIO.ota`

```bash
python scripts/ota_push.py --did '<你的设备DID>' \
  --md5 "$(md5sum fw/custom.bin | cut -d' ' -f1)" --length "$(stat -c %s fw/custom.bin)" \
  --url 'https://iot-ota-cdn.io.mi.com/miio_fw/repack_probe_736410e948472c72145369e27d850091.bin' \
  --cert-verify optional
```

`miIO.ota` 的 params（通过 `https://api.io.mi.com/app/home/rpc/<did>`，method=`miIO.ota`）：

```json
{
  "app_url": "https://iot-ota-cdn.io.mi.com/miio_fw/repack_probe_...bin",
  "file_md5": "<新文件 md5>",
  "proc": "dnld",
  "mode": "normal",
  "signed_file": false,
  "original_length": 1531864,
  "cert_verify": "optional"
}
```

实测要点：
- `app_url` 必须是 `https://`：换成 `http://` 同域名，云端回 `{"error":{"code":-30000,"message":"sys undefined error."}}`，设备没动。
- `app_url` 指向局域网 IP 或别的路径名 → 云端 / `ota bucket not permit` 一类拒绝；域名必须写成 `iot-ota-cdn.io.mi.com`，我们放行的路径是 `/miio_fw/repack_probe_736410e948472c72145369e27d850091.bin`——文件名里那串是**官方原包的 md5**，改了包也沿用了这个名字。云端对路径的精确白名单条件没完全摸清。
- **不带 `cert_verify` / 带 `"verify"`**：云端收下（`code 0`, `result ["ok"]`），设备随后 `ota_error = ["TLS Open Failed, -0x2700, …"]`。带 `"optional"` 设备才真的来 GET。
- 成功状态序列（轮询 `miIO.get_ota_state` / `miIO.get_ota_progress`）：`downloading` 进度 1→50，`downloaded` 50，`installed` 100，然后短时 `progress 101` / `state idle`。`user/get_user_device_data` key=`ota_error` 此时为空。
- 设备端的 `miIO.ota` 看起来还接受其他参数（`app_hostip_list`, `mcu_url`, `mcu_signed_file` 等），没细试；`file_md5` 必须等于实际下发文件 md5。
- `proc: "dnld"` 我们原以为只是下载，实测设备在下载完成后也走了 `installed` 并重启进新固件（`life` 计数归零）。所以**别把它当无风险的演练**；真正的下载测试可以参考 AP01 项目里 `download_only` 的写法或自己观察状态。

## 7. 边界与未解（重要）

- 我们只实测了 **ESP32-C3 主固件 1.1.3、`signed_file=False`、同版本包**；MCU 包（152,992 字节，`MI.TFOTA` 开头那个）没动、没推。
- 改过的包安装成功，只能说明**这一条路径**上设备没有拒它。固件静态字符串里明明有 `fw tag verify`、`fw signature verify`、PEM 证书、TLV（version/pdid/rom_type/model/…）这套逻辑；`signed_file=True`、别的型号/固件版本、带 eFuse/secure boot/防回滚的机器是不是同样放行——**没验证，不要假定**。
- 我们**没有**证明 `fw tag` 就是 RECOVERYTAG trailer；只是社区项目（AP01）用同一套「重算 40 字节 CRC/长度 → installed」，我们复算 CRC 也与设备接受的事实一致。
- 直接改代码段风险高：RISC-V 压缩指令长短不同，乱挪会跑飞；改字符串最保守。改功能请自己反汇编并准备恢复手段。实测前设备跑的是官方 1.1.3，我们手头也留着官方原包；但**不能保证任何状态下都能靠回刷原包救回来**（实测同版本能重装，不等于 bootloader 坏掉或分区写坏时也能）。
- 没有做拆机/USB/UART 读出整片 flash 的备份；不保证变砖可救。

## 8. 收尾清理

- 停掉 `serve_https.py`，恢复路由器 DNS / 代理的 hosts 配置（用你的备份）。
- 删私有状态目录 `~/.config/cuco-ota-lab/`（或你的 `CUCO_OTA_HOME`）：里面有 `session.json`、`login_session.pkl`、`sign.txt`、`captcha.jpg`；再删工作目录里的 `*.pem/*.key`、`fw/`、`serve/`（这些默认都不在 git 里，但别随手打包发人）。`serve_https.py` 的运行日志默认不打印客户端 IP，但仍有请求路径，贴出去前自己扫一眼。
- 若想撤回登录态：小米账号安全设置里登出其他设备/改密码。

## 致谢与参考

- [wqytommy666/cuktech-screen-controller](https://github.com/wqytommy666/cuktech-screen-controller)：AP01 自定义固件脚本。它先公开写出了 Xiaomi 固件尾部 `RECOVERYTAG` 的 24 字节标签、大端总长、小端 CRC 校验变体，以及用 `signed_file: False` 送包的思路；本项目样机 `cuco.plug.v3` 的 trailer 与之完全一致。本项目没有复制它的源码文件，`fw_tool.py` 的校验实现是按这套公开格式自己写的；若后续要引用其代码，请先核对该仓库的许可证与署名要求。
- `micloud`（python-miio 生态的 MiCloud 客户端）：小米云登录和签名请求的现成实现。
- 免责：小米、米家、Redmi 等是小米公司的商标；本项目与小米无关，未获其认可或支持。请遵守当地法律与设备使用条款。
