# nvclock on G84 (8600 GT, driver 340)

Lowlevel `nvclock -n` does not change core clocks on G84; use **NV-CONTROL** via X with **Coolbits**.

## One-time install (root on angel)

```sh
sh gpu-legacy/scripts/install-nvclock-gpu-ramp.sh
# Coolbits is latched when the NVIDIA X driver starts. A machine reboot is not required.
# Probe first (no restart):
#   sh gpu-legacy/scripts/nvclock-coolbits-probe.sh
# If the running Xorg log has no Coolbits line, restart only X/KWin on :0, not FreeBSD.
```

Installs:

- `/usr/local/sbin/nvclock-x` — runs `nvclock -b coolbits` with `DISPLAY=:0` and `XAUTHORITY=/home/green/.Xauthority`
- `/usr/local/sbin/nvclock-gpu-ramp` — gradual ramp under flock + thermal checks
- `sudoers` fragment for ramp, read-only native `nvclock`, and `nvclock-x`

## Manual checks (green)

```sh
sudo -n nvclock -s -T                    # native read (no X)
sudo -n /usr/local/sbin/nvclock-x -s      # NV-CONTROL read (needs KWin/X up)
sudo /usr/local/sbin/nvclock-x -n 600    # one flag per invocation; do not combine -n and -s
```

If `-n` does not raise MHz, probe log is in `~/.grok/long-running-background-tasks/nvclock_gpu_ramp_probe.err`.

## Without restarting the machine

Coolbits is an X driver option. Alternatives, in order:

1. Run `sh gpu-legacy/scripts/nvclock-coolbits-probe.sh`. If clocks already move with `nvclock-x -n`, no restart.
2. Restart only the X session (`:0` / KWin), not the OS. That reloads the NVIDIA driver with the new xorg snippet.
3. `nvidia-settings` can set clocks when Coolbits is already live.
4. A second Xorg on the same 8600 GT while Plasma owns `:0` is not a reliable path.
5. `kldunload nvidia` needs root and blanks the GPU; treat it as an X-class restart.
6. Native `nvclock -n` does not program G84 core clocks.

## Ramp

```sh
sudo -n /usr/local/sbin/nvclock-gpu-ramp
```

Log: `~/.grok/long-running-background-tasks/nvclock_gpu_ramp.log`. Stop: `sudo pkill -f nvclock-gpu-ramp` and remove `/var/run/nvclock-gpu-ramp.lock` if stale.

After changing `install-nvclock-gpu-ramp.sh`, re-run the install script as root so `visudo` validates the sudoers fragment.