#!/bin/sh
# Quick CUDA driver API probe under nv-sglrun (angel G84). Exit 0 only if cuCtxCreate works.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FAMILIA=$(CDPATH= cd -- "$ROOT/.." && pwd)
export PATH="${NV_SGLRUN_PATH:-/home/green/workspace/libc6-shim/bin}:$PATH"
# shellcheck source=/dev/null
. "$(dirname -- "$0")/nv-sglrun-env.sh"

PROBE=${PROBE:-/tmp/cuda_probe}
if [ ! -x "$PROBE" ]; then
  cat > /tmp/cuda_probe.c <<'EOF'
#include <stdio.h>
#include <dlfcn.h>
#include <stdlib.h>
typedef int CUresult; typedef int CUdevice; typedef void *CUcontext;
int main(void) {
  const char * lib = getenv("SM11_LIBCUDA");
  void *h = dlopen(lib && *lib ? lib : "/compat/linux/usr/lib64/libcuda.so.1", RTLD_LAZY);
  if (!h) { fprintf(stderr, "dlopen: %s\n", dlerror()); return 1; }
  CUresult (*cuInit)(unsigned) = dlsym(h,"cuInit");
  CUresult (*cuDeviceGet)(CUdevice*,int) = dlsym(h,"cuDeviceGet");
  CUresult (*cuCtxCreate)(CUcontext*,unsigned,CUdevice) = dlsym(h,"cuCtxCreate_v2");
  CUresult (*cuGetErrorString)(CUresult,const char**) = dlsym(h,"cuGetErrorString");
  CUresult (*cuMemGetInfo)(size_t*,size_t*) = dlsym(h,"cuMemGetInfo_v2");
  int flags = getenv("SM11_CTX_FLAGS") ? (unsigned)strtoul(getenv("SM11_CTX_FLAGS"),0,0) : 4u;
  CUdevice d=0; CUcontext c=0; CUresult r;
  cuInit(0); cuDeviceGet(&d,0);
  r = cuCtxCreate(&c, (unsigned)flags, d);
  const char *e=0; if (cuGetErrorString) cuGetErrorString(r,&e);
  if (r) { fprintf(stderr, "cuCtxCreate(%d) -> %d %s\n", flags, r, e?e:""); return 1; }
  size_t f=0,t=0; if (cuMemGetInfo) cuMemGetInfo(&f,&t);
  printf("cuda-driver-probe: OK dev0 VRAM %zu/%zu MiB\n", f/1048576,t/1048576);
  return 0;
}
EOF
  cc -O2 -o "$PROBE" /tmp/cuda_probe.c -ldl
fi

sm11_prepare_ptx 2>/dev/null || true
nv_sglrun "$PROBE"