### Security

- No credentials in git. `.gitignore` covers `.env`, `*.env.local`, `TARGETS.md`, `credentials.json`, `*.pem`, `*.key`. A committed secret is rotated and purged from history.
- One unix account per project: no new project under `newlevel`; sudo and secrets are declared per account (`onboard-project`).
