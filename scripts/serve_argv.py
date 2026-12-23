#!/usr/bin/env python3
"""Handle graph launcher arguments without interpreting them as shell commands."""
import json
import os
import shlex
import sys


def main(argv):
    base = shlex.split(argv[0])
    extra = json.loads(argv[1])
    binary, no_repack, action = argv[2:5]
    options = argv[5:]
    if not base:
        raise ValueError("empty server argv")
    if binary:
        base[0] = binary
    if action == "binary":
        print(base[0])
        return
    if action == "model":
        print(next((base[i + 1] for i, v in enumerate(base[:-1]) if v == "-m"), ""))
        return
    if action == "embedding":
        print("1" if any(v in ("--embedding", "--embeddings") for v in base) else "0")
        return
    if action == "pooling":
        print("1" if "--pooling" in base else "0")
        return

    gpu_flags = ("-ngl", "--n-gpu-layers", "--gpu-layers")

    def ngl(args):
        value = "0"
        for i, token in enumerate(args):
            if token in gpu_flags and i + 1 < len(args):
                value = args[i + 1]
            elif any(token.startswith(flag + "=") for flag in gpu_flags):
                value = token.split("=", 1)[1]
        return value

    if action == "ngl":
        value = ngl(base + extra)
        print(value if value.isdigit() else ("1" if value in ("auto", "all") else "0"))
        return
    if no_repack == "1" and "--no-repack" not in base and "-nr" not in base:
        base.append("--no-repack")
    if action == "bench":
        os.execvp("python3", ["python3", options[0], "check", "--"] + base[1:] + extra)
    if action in ("auth", "run"):
        script, log, cpu = options
        if cpu == "1":
            for args in (base, extra):
                for i, token in enumerate(args):
                    if token in gpu_flags and i + 1 < len(args):
                        args[i + 1] = "0"
                    elif any(token.startswith(flag + "=") for flag in gpu_flags):
                        args[i] = token.split("=", 1)[0] + "=0"
        if log:
            base += ["--log-file", log]
        if action == "auth":
            os.execvp("python3", ["python3", script, "--ensure", "--"] + base + ["--extra-start"] + extra)
        wrapper = os.environ.get("FAMILIA_LLAMA_WRAPPER") or os.environ.get("NV_SGLRUN")
        if wrapper:
            os.execvp(wrapper, [wrapper] + base + extra)
        os.execvp(base[0], base + extra)
    if action == "memcap":
        memmax, memhigh, node, pid = options
        cmd = ["systemd-run", "--user", "--scope", "--quiet", "--unit=familia-%s-%s" % (node, pid)]
        if memhigh:
            cmd += ["-p", "MemoryHigh=" + memhigh]
        cmd += ["-p", "MemoryMax=" + memmax, "--", "sh", "-c",
                'echo ${FAMILIA_OOM_ADJ:-800} > /proc/self/oom_score_adj; exec "$@"', "sh"]
        wrapper = os.environ.get("FAMILIA_LLAMA_WRAPPER") or os.environ.get("NV_SGLRUN")
        if wrapper:
            os.execvp(cmd[0], cmd + [wrapper] + base + extra)
        os.execvp(cmd[0], cmd + base + extra)
    raise ValueError("unknown launcher action")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (ValueError, IndexError, OSError) as exc:
        print("familia-serve: argument handling failed: %s" % exc, file=sys.stderr)
        sys.exit(1)
