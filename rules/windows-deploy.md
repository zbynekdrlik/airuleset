---
paths:
  - "*.ps1"
  - "scripts/"
---

### Windows deployment

- A PowerShell script starts with `$ErrorActionPreference = "Stop"`.
- Stop the running instance before you copy: `taskkill /F /IM app.exe`.
- Start a GUI app with `schtasks` and `/it`, so that it runs in the desktop session. `Start-Process` from CI or ssh starts it in session 0, where nobody sees it. Then check that its `SessionId` is above 0.
- After the deploy, check that the app runs and answers.
