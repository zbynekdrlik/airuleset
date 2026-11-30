---
paths:
  - "**/*measurement*"
  - "**/*meran*"
  - "**/*load-test*"
  - "**/*loadtest*"
---

### Measurement gate for rig / broadcast boxes (#1419)

**Owner 30.11.2026:** "kazdy vymysli nejake meranie potom par hodin mera a potom povie ze chyby sposobil sam!!!" Our own watchdogs and loops kept ruining measurements. The gate is `python3 ~/devel/airuleset/airuleset.py measure …`, shared by every project on the host.

**What is a measurement:** recording data over time (more than one sample, or longer than 60 s) on or against a rig / broadcast box, to decide something. NOT gated: a one-off read (one command, no loop), and a product's own normal counters and logs. Both still obey the hook: no ssh/scp/rsync polling of a rig box (a loop, `watch`, a remote loop, 3+ calls with sleeps; a deploy chain passes), and no touching a box another project holds a window on.

**Before any data, in this order:**
1. `measure boxes list`: the box must be declared (`measure boxes declare <box> --address A [--address B] --owner <project>`, by the project that owns or maintains it).
2. `measure burned list <box>`: read the methods that already ruined a measurement.
3. Your standing jobs that touch the box are declared in your `jobs.json` (`measure jobs declare <name> --box <box> --every 60s --in-window skip|passive|"keep: <what it protects>"`). A `skip` job runs `airuleset.py measure check <box> || exit 0` before it touches the box; a `passive` job switches to its passive read; a `keep:` job does NOT exit, it keeps protecting real use and is counted as accepted background. Nothing that protects real use is silently turned off.
4. `measure preflight <box> --seconds 60`: a passive count on this host, no login on the box (`ss -tan` connections incl. finished logins, and every account's ssh/scp/rsync processes naming the box), plus every project's jobs, windows and burned methods. It does NOT see remoteos MCP calls (Shell, FileRead, Snapshot through the gateway) or jobs on other hosts: a clean result means "no SSH background from this host", not "nothing touches the box"; list MCP-based jobs in `jobs.json` too. Exit 3 = background: find and stop it, or record why it stays with `--accept "<why>"`.
5. `measure window open <box> --until HH:MM --decision "<which decision the result changes>" --max-attempts N --stop-rules-checked "<…>" (--tool-memory <cap> | --no-box-tool)`. Only a project that declared the box opens a window. No decision, no measurement; the attempts are counted per decision.
6. `measure window close <box> --verdict clean|self-disturbed|external`. Self-disturbed records `--burned-method/--found/--instead`, and your next window needs `--method-fixed "<evidence>"`: fix and prove the method, never start another variant.

**Limits:** check BEFORE any data whether the measured effect can trigger a stop or invalid rule; if it can, the run ends without a verdict but is reported in full. A tool on the box has a memory bound. Prefer a passive read on this host over a login loop on the box. A write to a live device (`ethtool -C`, a sysctl) is a change, not a measurement. The hook reads only the Bash command a Claude session types: scripts, CI, timers and an E2E run started as `bash e2e.sh` are not blocked, so their own loops are your declaration's job; repeated MCP calls are not blocked either, so treat them like an ssh loop by hand.

**Burned methods (worked examples):**
- camera-box 1.11.: ~10 watchdogs on dev1 logged in to strih over ssh and read its 78 MB OBS log; the program link dropped frames. "akekolvek meranie ktore sposobuje vypadky je zle meranie."
- camera-box 29.11.: stream-pp got ~0.86 ssh logins a minute during the service; nobody had listed who logs in.
- camera-box 30.11.: load test 1 made most of 565 ssh logins in 23 min; test 2 still had ≥ 10 of 35 logins from its own standing watchdogs. Neither was a pass.
- dstack 22.11.: a 1 ms NIC logger kept every sample, 12 GB in 14 h, OOM, OBS stalled ~28 s. Instead: fixed-size state, a memory cap, low priority, a long test on fake data.
- dstack 18.11.: `ethtool -C` rx-usecs on a running r8152 reset its receive path, ~2 s gap. Instead: read the driver code first.
- dstack 30.11.: a bit-rate change and a loss cap would have invalidated exactly the runs that show the problem. Instead: check stop rules against the measured effect first.
- dstack 30.11.: ≥ 10 logins in a test window from standing watchdogs nobody listed. Instead: `preflight` + `jobs.json`.
- dstack: two days of rules before asking what each would change. Instead: `--decision` first.
