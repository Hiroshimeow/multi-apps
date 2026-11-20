# MD G6 Browser RDP — Cloudflare Access

Status: **Provisioned and externally reachable (2026-11-20)**. Cloudflare OTP and the Windows desktop login **have not been completed end-to-end**.

## User access

- Recommended: `https://hcu-lab.cloudflareaccess.com` -> **G6 Browser RDP** / **g6-desktop**.
- Direct RDP URL: `https://rdp.hcu-lab.me/rdp/6befdb11-9342-4bda-8c0c-bf0dd5f0ac22/127.0.0.1/3389`
- Open from the company computer in any modern Chromium browser. No Tailscale, WARP, RDP client, or plugin is required on the company computer.
- **Do not open `https://rdp.hcu-lab.me/` alone.** Cloudflare returns `Unable to find your RDP target!` because this root URL omits the VNET, IP and port. The direct URL above includes all three and its Cloudflare login redirect preserves `/rdp/<vnet>/<ip>/<port>`.
- In multi-run-apps the `g6-rdp-open` shortcut opens the correct deep link. This shortcut opens on G6 itself; for the company computer copy/paste the deep link shown above.
- Cloudflare login: owner account email -> One-Time PIN. Windows login: `DESKTOP-B5E4IUE\admin` and its Windows account **password** (not Windows Hello PIN).

## Architecture

Browser -> Cloudflare Access (single email allow policy, 8h session) -> Cloudflare browser RDP (hostname `rdp.hcu-lab.me`, port 3389) -> default Cloudflare VNET -> `127.0.0.1/32` Cloudflare Tunnel CIDR route -> dedicated connector on G6 -> Windows RDP `127.0.0.1:3389` (TLS + NLA).

The loopback route does not depend on Wi-Fi IP or router port forwarding. **Do not expose inbound TCP/3389** to the public Internet.

## Cloudflare objects (nonsecret identifiers)

- Account: `41bc083e9dc3570615f61150095d6d7f`
- Tunnel: `g6-browser-rdp` `8c424589-c47c-4e64-80ac-481453a84bbe` — remotely managed, healthy; independent of existing MCP/CDPA tunnels.
- Route: `3f8fdba2-f910-4ce7-b915-c63b51fc3dfc` — `127.0.0.1/32` in default VNET `6befdb11-9342-4bda-8c0c-bf0dd5f0ac22`.
- Target: `g6-desktop` `01a1f73a-5e6b-7ec3-9ecb-aa246e0b5d73`.
- Access app: `G6 Browser RDP` `a5a5dd48-d6be-403c-9dbc-e97afa823ebf`, type `rdp`, visible in App Launcher.
- Access policy: **G6 owner OTP only**. Single owner email, allow only. Clipboard: text only; file transfer disabled. `allow_authenticate_via_warp=false`.
- DNS: proxied CNAME `rdp.hcu-lab.me` -> tunnel hostname. Created via authorized `cloudflared tunnel route dns`; API token does not have direct DNS access.

## Connector lifecycle

- Installed `cloudflared` binary: `C:\Program Files (x86)\cloudflared\cloudflared.exe`.
- Owner-only token file: `C:\Users\admin\AppData\Local\Cloudflare-G6-RDP\tunnel.token` — keep private, never commit it or paste it into logs.
- Log: `C:\Users\admin\AppData\Local\Cloudflare-G6-RDP\connector.log`.
- Windows Scheduled Task: `Cloudflare-G6-Browser-RDP`, user `admin`, logon trigger, `--protocol http2`, restart on error (10 attempts, 1-minute interval), runs independently of multi-run-apps.
- No duplicate `cloudflared` service or tunnel is launched by multi-run-apps. The pre-existing `Cloudflared` service is unrelated and unchanged.

**Important boot limitation:** The task is owned by a non-elevated Windows user and triggers **on logon**, not at machine power-on. If G6 reboots and nobody signs into Windows, its dedicated RDP connector will be unavailable until the first logon. To guarantee RDP access before interactive logon, install an independent Windows service or SYSTEM startup task using one-time administrator elevation. That has **not** been done, because the currently available remote shell runs without an elevated administrator token.

## Multi-run-apps

Machine-local `setting.yaml` contains `g6-rdp-health`, shown as **G6 RDP / Cloudflare Health**; `auto_start: false` (intentional). It runs `powershell.exe -NoProfile -ExecutionPolicy Bypass -File lib/g6-rdp-health.ps1` and checks connector task, local RDP security, public Access redirect and Cloudflare tunnel health. The source script is tracked under `lib`; `setting.yaml` itself is gitignored.

Local health check passed 10/10 on 2026-11-20. G8 independently verified `rdp.hcu-lab.me` returns HTTP 302 to Cloudflare Access, and the browser login page correctly identifies G6 Browser RDP.

## Operational limitations and final verification

1. On a **different network**, open the Access App Launcher or direct RDP URL.
2. Authenticate with the owner's OTP and confirm the RDP Windows login form appears.
3. Sign in with the Windows account password and check keyboard/mouse. This may **lock the G6 physical console** and interrupt CDPA browser automation. Disconnect rather than sign out if you want to preserve running programs.
4. Negative test: an unlisted email must be rejected by Cloudflare Access.
5. A reboot/pre-logon verification is still needed if you upgrade to a Windows system service.

Cloudflare docs: https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/use-cases/rdp/rdp-browser/
