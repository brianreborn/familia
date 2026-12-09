# FreeBSD qualification jail

For the code purpose of the qualification gate on FreeBSD (no bubblewrap).
Two scripts, no arguments, fixed jail name `familia-qual`, fixed root
`/var/familia-qual/root`.

| file | installed at | owner, mode |
|---|---|---|
| familia-jail-create | /usr/local/libexec/familia-jail/familia-jail-create | root:wheel 0755 |
| familia-jail-remove | /usr/local/libexec/familia-jail/familia-jail-remove | root:wheel 0755 |
| familia-jail-lib.sh | /usr/local/libexec/familia-jail/familia-jail-lib.sh | root:wheel 0644 |
| directory | /usr/local/libexec/familia-jail | root:wheel 0755 |
| directories | /var/familia-qual, /var/familia-qual/root | root:wheel 0755 |
| work dir | /var/familia-qual/work | the swarm user, 0755 (mounted read-only into the jail) |

Install as root, by hand: `sh install-familia-jail.sh USER`. It installs the
files above and prints the sudoers line. It never edits sudoers and never
runs a jail.

Sudoers (the empty "" means no arguments are allowed):

    USER ALL=(root) NOPASSWD: /usr/local/libexec/familia-jail/familia-jail-create "", /usr/local/libexec/familia-jail/familia-jail-remove ""

Nothing else is allowed through sudo. The scripts also refuse arguments, a
non-root caller, a root or work directory that is a symlink, and a root
directory that is not root-owned and root-only writable.

The jail: ip4 and ip6 disabled, `children.max=0`, `securelevel=3`, runs as
nobody, not persistent (it ends when the worker exits), no
exec.prestart/poststart/start hooks. Mounts (all nullfs, read-only, nosuid):
/lib, /libexec, /usr/lib, /usr/local/bin, /usr/local/lib, the work directory
(noexec too), and a devfs with ruleset 4. Python runs as `python3 -I -S`.
Removal is idempotent; remove always runs after each job.
