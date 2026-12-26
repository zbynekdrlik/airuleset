---
name: windows-remote-gui
description: Work on a remote Windows machine — fleet gateway first, failed access, desktop work over SSH (schtasks /it). Load for starting apps, screenshots, window control.
user-invocable: true
---

# Windows machines

## Windows MCP Server Error Handling: the gateway comes first

A project session reaches a Windows machine through the `fleet` gateway (`ListMachines`, `MachineTools`, `Call`), which runs in the desktop session and can start programs, click and take screenshots. Per-machine `win-*` servers exist only in the remoteos-mcp project, for emergencies. `block-destructive-remote.sh` blocks desktop work over ssh where the project's `.mcp.json` has `fleet` or `win-*`.

- Files go with `remoteos-call <machine> put <local> <remote>`, not as base64 typed by hand.
- **Failed access** (`fleet` failed to connect; `Machine '…' is unreachable through the gateway [agent-down|dns|no-reply]`; `not allowed for this token`; `Unauthorized`): stop that part of the work, ask the owner in the same turn with a `❓` (machine, exact error, what is blocked; use `❓ ASKED` only when other work is left) and `peer_send` remoteos-mcp. Don't go around it through another PC, a relay, ssh or another address. `session-start-mcp-fleet.sh`, `mcp-access-record.sh` and `stop-check-mcp-access.sh` watch for this.
- `[offline]` means the machine is switched off: say so, no question.

## Desktop work over SSH

Only for a machine with no gateway, and for starting a GUI app from a CI deploy, which afterwards checks that its `SessionId` is above 0. Screenshots, clicks and window checks go through the gateway. An ssh session runs in session 0 and does not see the desktop: a GUI app starts invisibly, a screenshot is empty and `EnumWindows` returns nothing, on a healthy machine too. Task Scheduler with `/it` runs the command as the logged-in user:

```bash
ssh USER@HOST "schtasks /create /tn TempTask /tr \"\\\"APP_PATH\\\"\" /sc once /st 00:00 /ru DESKTOP_USER /it /f && schtasks /run /tn TempTask && schtasks /delete /tn TempTask /f"
```

- `/it` gives access to the desktop session, `/ru` must be the user who is logged in, `/sc once /st 00:00` is required but ignored, `/rl highest` runs elevated.
- A path with spaces needs the escaped quotes shown above. An app that starts without a window means a missing `/it`, a wrong user, or nobody logged in.

**A PowerShell script on the desktop:** copy it over, then use `/tr "powershell -ExecutionPolicy Bypass -File C:\temp\script.ps1"`, wait, read its output file with `type`, delete the task.

**A screenshot** is such a script:

```powershell
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
$b = New-Object System.Drawing.Bitmap([System.Windows.Forms.Screen]::PrimaryScreen.Bounds.Width,[System.Windows.Forms.Screen]::PrimaryScreen.Bounds.Height)
[System.Drawing.Graphics]::FromImage($b).CopyFromScreen(0,0,0,0,$b.Size)
$b.Save('C:\temp\screenshot.png')
```

then `scp USER@HOST:C:/temp/screenshot.png <local path>`.

**Works over plain ssh:** `tasklist`, `taskkill /IM name.exe /F`, file commands, `reg`, `sc`, `netstat`, `ipconfig`, `schtasks /query`.

**Start with Windows:**

```bash
ssh USER@HOST "reg add \"HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run\" /v AppName /t REG_SZ /d \"\\\"APP_PATH\\\"\" /f"
```
