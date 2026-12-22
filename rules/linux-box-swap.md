---
paths:
  - "**/*provision*"
  - "**/*provision*/**"
  - "**/user-data"
  - "**/cloud-config*"
  - "**/*bootstrap*.sh"
  - "**/setup*.sh"
  - "**/*install*.sh"
  - "**/cloud-init*"
  - "**/ansible/**"
---

### Every Linux box has active swap (#1235)

Without swap the OOM killer takes down production programs. The owner has ruled this for every Linux box you provision or manage (camera-box stream boxes, customer VPS, new Linux PCs). A container uses its host's swap.

- **Size:** equal to RAM, at least 2 GB and at most 8 GB, written in `/etc/fstab` so that it survives a reboot.
- **A provisioning script creates it and checks it.** Create: `fallocate -l <size> /swapfile` (or `dd`), `chmod 600`, `mkswap`, `swapon`, the fstab line. Check: when `swapon --show` is empty, the step fails.
- **A box without swap is a defect.** Fix it now, or open a ticket now in the project that owns the box.

airuleset's own boxes get swap at every `install`, and `airuleset.py status` prints it.
