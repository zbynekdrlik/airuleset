### Work running in the background → skill `verify-launched-work-liveness`

A process that died says nothing, so every wait must also end on death or timeout. Use a bounded foreground loop for a short wait and one background waiter for a long one. A waiter can be lost at a compaction: on your next turn check the real state (the run, the log, the branch) and start it again if it is gone.
