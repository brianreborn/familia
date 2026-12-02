# SELinux per-bot isolation white paper (LaTeX source)

`main.tex` is the paper. It pulls in `whitepaper-status-plan.tex`,
`proof-whitepaper-s11n-facts-20261201.tex`, `refs.bib`, and `figures/`.

Build (Tectonic runs BibTeX and reruns TeX as needed):

    tectonic -X compile main.tex

Status: the paper itself is a 2026-12-01 8:07 PM PT snapshot (0004 v4.1
loaded permissive; enforcing off). A later permissive apply of 0004 v5.2.1
is not yet folded into the prose. Enforce mode is a separate, later decision.
Policy-bundle sources are not in this directory; see
`docs/research/selinux-policy-bundles/`.

Backup and partial drafts (`main.tex.bak-*`, `main.tex.pre-statusplan`,
and the built PDF) are intentionally omitted.
