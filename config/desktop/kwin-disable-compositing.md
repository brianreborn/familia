# KWin compositing off (angel G84 / NVIDIA 340)

KWin X11 OpenGL compositing can segfault in `libGL-NVIDIA` (`glXCreateContextAttribsARB`) on this stack. Use software/no compositing until clocks or driver work is done.

## Persistent settings

`~/.config/kwinrc`:

```ini
[Compositing]
Enabled=false
OpenGLIsUnsafe=true
```

Or:

```sh
kwriteconfig6 --file kwinrc --group Compositing --key Enabled false
kwriteconfig6 --file kwinrc --group Compositing --key OpenGLIsUnsafe true
```

`~/.config/plasma-workspace/env/disable-kwin-compositing.sh`:

```sh
#!/bin/sh
export KWIN_COMPOSE=N
```

## Apply without full re-login

If KWin is running:

```sh
qdbus6 org.kde.KWin /Compositor suspend
```

Or replace KWin after config change:

```sh
kwin_x11 --replace &
```

If the session is wedged, switch to a VT, ensure `Enabled=false` in `kwinrc`, then restart the display manager or Plasma session.

## Re-enable later

```sh
kwriteconfig6 --file kwinrc --group Compositing --key Enabled true
rm -f ~/.config/plasma-workspace/env/disable-kwin-compositing.sh
```