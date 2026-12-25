---
paths:
  - "**/*measurement*"
  - "**/*meran*"
  - "**/*load-test*"
  - "**/*loadtest*"
---

### Measurement gate for rig and broadcast boxes (#1419)

Our own watchdogs and loops have repeatedly caused the errors that a measurement then reported. `python3 ~/devel/airuleset/airuleset.py measure …` is the gate shared by the projects on dev1 and dev2; the registry is on dev1, and on dev2 the command runs there by itself.

**A measurement** records data over time (more than one sample, or longer than 60 s) on or against a rig or broadcast box in order to decide something. A one-off read and a product's own counters and logs are not measurements. For those too, the hook refuses polling a rig box over ssh, scp or rsync (a loop, `watch`, three or more calls with sleeps; a deploy chain passes) and touching a box on which another project holds a window.

**Before any data, in this order:**

1. `measure boxes list`. The project that owns or maintains the box declares it: `measure boxes declare <box> --address A [--address B] --owner <project>`.
2. `measure burned list <box>` shows the methods that already spoiled a measurement.
3. Declare your standing jobs that touch the box in `jobs.json`: `measure jobs declare <name> --box <box> --every 60s --in-window skip|passive|"keep: <what it protects>"`. A `skip` job starts with `airuleset.py measure check <box> || exit 0`. A `passive` job switches to its passive read. A `keep:` job goes on, because it protects real use, and counts as accepted background.
4. `measure preflight <box> --seconds 60` counts passively on dev1, without a login on the box: ssh connections including finished ones, processes naming the box, and every project's jobs, windows and burned methods. Exit 3 means background; stop it, or say why it stays with `--accept "<why>"`. It sees neither MCP calls through the remoteos gateway nor jobs on other hosts, so declare MCP jobs in `jobs.json` too. It does not see the monitors of the system or a vendor on the box either: list the running trace sessions and monitoring services there (`logman query -ets` on Windows) and check whether the effect follows their rhythm. Windows' own `GraphicsPerfSvc` opened a trace every 10 000 refreshes and stopped the GPU for about 12 ms each time.
5. `measure window open <box> --until HH:MM --decision "<which decision the result changes>" --max-attempts N --stop-rules-checked "<…>" (--tool-memory <cap> | --no-box-tool)`. Only a project that declared the box can open a window. Without a decision there is no measurement; attempts are counted per decision, except one closed as `external`.
6. **Compare the effect with the measuring tool and without it:** a run with the tool on against one with it off, or for polls the periods with a poll against those without. Only this shows that the tool does not cause what it measures. Nothing measured, or no tool of yours ran: write that instead.
7. `measure window close <box> --verdict clean|self-disturbed|external --compared "<with the tool / without it>"`. With `self-disturbed` add `--burned-method/--found/--instead`; the next window then needs `--method-fixed "<evidence>"`. Fix the method and prove it instead of trying another variant.

**How to measure without disturbing the box:**

- Prefer a passive read on this host to logins on the box. Reading a large log over ssh from several watchdogs made a program link drop frames.
- A tool on the box has fixed-size state, a memory cap and low priority, and has run for a long time on fake data first. A logger that kept every sample filled the memory and stalled OBS.
- Writing to a live device (`ethtool -C`, a sysctl) is a change, not a measurement. Read the driver first: on a running r8152, `ethtool -C` interrupts receiving for about 2 s.
- Check before the first sample whether the effect you measure can trigger a stop rule or an invalid rule. If it can, the run ends without a verdict and is still reported in full.

The hook reads only the Bash command that a Claude session types, and on dev2 it knows no boxes: ask `measure check <box>` there before you touch one. Polls over HTTP, loops in scripts, CI, timers and `bash e2e.sh`, and repeated MCP calls, are yours to declare and keep out of the window.
