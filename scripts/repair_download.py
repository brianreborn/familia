#!/usr/bin/env python3
"""repair_download.py: repair a damaged local copy of a Hugging Face (Xet-stored) file by
re-fetching only the chunks that differ, instead of the whole file.

How it proves which bytes are bad (docs.huggingface.co xet spec: chunking, hashing, shard, api):
  1. HF API: the file's xet hash, size and LFS sha256 at the pinned revision; a xet read token.
  2. CAS reconstruction (v2, falls back to v1): the file as ordered terms (xorb, chunk range,
     unpacked length), so every term's byte range in the file is known.
  3. Local content-defined chunking (gearhash CDC, 8/64/128 KiB) and keyed blake3 chunk hashes.
  4. Global dedup API (/v1/chunks/default-merkledb/<chunk>) for eligible local chunks: the shard
     returned lists, per xorb, every chunk's (HMAC'd) hash and unpacked size. Each expected chunk
     of each term is compared with HMAC(blake3(local bytes at that offset)). A xorb no shard describes
     is checked whole: its merkle root rebuilt from the local chunks must equal the xorb hash.
  5. Only mismatched chunks (and the terms of xorbs that fail or cannot take the merkle check) are fetched with HTTP Range
     from the resolve URL into a separate output file; the original is never written.
  6. The output's sha256 must equal the LFS sha256 before --swap replaces the original
     (the damaged copy is kept as NAME.bad until the swapped file re-verifies, then removed; when --out
     is on another filesystem, LOCAL becomes a symlink to it).

Needs the 'blake3' Python module (pip install blake3 / pkg py3xx-blake3). A C compiler (cc) makes
the CDC pass fast; without one a pure-Python chunker is used (slow on multi-GB files).
Network is used only for HF metadata, the CAS reconstruction / dedup queries and the bad ranges.

  repair_download.py --repo ORG/NAME --revision SHA --file NAME --local PATH [--out PATH] [--swap]
  repair_download.py ... --check-only     report bad ranges, fetch nothing
"""
import argparse, hashlib, json, os, shutil, struct, subprocess, sys, tempfile, time, urllib.request, urllib.error

HF = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
GEAR = [0xb088d3a9e840f559,0x5652c7f739ed20d6,0x45b28969898972ab,0x6b0a89d5b68ec777,0x368f573e8b7a31b7,0x1dc636dce936d94b,0x207a4c4e5554d5b6,0xa474b34628239acb,0x3b06a83e1ca3b912,0x90e78d6c2f02baf7,0xe1c92df7150d9a8a,0x8e95053a1086d3ad,0x5a2ef4f1b83a0722,0xa50fac949f807fae,0x0e7303eb80d8d681,0x99b07edc1570ad0f,0x689d2fb555fd3076,0x00005082119ea468,0xc4b08306a88fcc28,0x3eb0678af6374afd,0xf19f87ab86ad7436,0xf2129fbfbe6bc736,0x481149575c98a4ed,0x0000010695477bc5,0x1fba37801a9ceacc,0x3bf06fd663a49b6d,0x99687e9782e3874b,0x79a10673aa50d8e3,0xe4accf9e6211f420,0x2520e71f87579071,0x2bd5d3fd781a8a9b,0x00de4dcddd11c873,0xeaa9311c5a87392f,0xdb748eb617bc40ff,0xaf579a8df620bf6f,0x86a6e5da1b09c2b1,0xcc2fc30ac322a12e,0x355e2afec1f74267,0x2d99c8f4c021a47b,0xbade4b4a9404cfc3,0xf7b518721d707d69,0x3286b6587bf32c20,0x0000b68886af270c,0xa115d6e4db8a9079,0x484f7e9c97b2e199,0xccca7bb75713e301,0xbf2584a62bb0f160,0xade7e813625dbcc8,0x000070940d87955a,0x8ae69108139e626f,0xbd776ad72fde38a2,0xfb6b001fc2fcc0cf,0xc7a474b8e67bc427,0xbaf6f11610eb5d58,0x09cb1f5b6de770d1,0xb0b219e6977d4c47,0x00ccbc386ea7ad4a,0xcc849d0adf973f01,0x73a3ef7d016af770,0xc807d2d386bdbdfe,0x7f2ac9966c791730,0xd037a86bc6c504da,0xf3f17c661eaa609d,0xaca626b04daae687,0x755a99374f4a5b07,0x90837ee65b2caede,0x6ee8ad93fd560785,0x0000d9e11053edd8,0x9e063bb2d21cdbd7,0x07ab77f12a01d2b2,0xec550255e6641b44,0x78fb94a8449c14c6,0xc7510e1bc6c0f5f5,0x0000320b36e4cae3,0x827c33262c8b1a2d,0x14675f0b48ea4144,0x267bd3a6498deceb,0xf1916ff982f5035e,0x86221b7ff434fb88,0x9dbecee7386f49d8,0xea58f8cac80f8f4a,0x008d198692fc64d8,0x6d38704fbabf9a36,0xe032cb07d1e7be4c,0x228d21f6ad450890,0x635cb1bfc02589a5,0x4620a1739ca2ce71,0xa7e7dfe3aae5fb58,0x0c10ca932b3c0deb,0x2727fee884afed7b,0xa2df1c6df9e2ab1f,0x4dcdd1ac0774f523,0x000070ffad33e24e,0xa2ace87bc5977816,0x9892275ab4286049,0xc2861181ddf18959,0xbb9972a042483e19,0xef70cd3766513078,0x00000513abfc9864,0xc058b61858c94083,0x09e850859725e0de,0x9197fb3bf83e7d94,0x7e1e626d12b64bce,0x520c54507f7b57d1,0xbee1797174e22416,0x6fd9ac3222e95587,0x0023957c9adfbf3e,0xa01c7d7e234bbe15,0xaba2c758b8a38cbb,0x0d1fa0ceec3e2b30,0x0bb6a58b7e60b991,0x4333dd5b9fa26635,0xc2fd3b7d4001c1a3,0xfb41802454731127,0x65a56185a50d18cb,0xf67a02bd8784b54f,0x696f11dd67e65063,0x00002022fca814ab,0x8cd6be912db9d852,0x695189b6e9ae8a57,0xee9453b50ada0c28,0xd8fc5ea91a78845e,0xab86bf191a4aa767,0x0000c6b5c86415e5,0x267310178e08a22e,0xed2d101b078bca25,0x3b41ed84b226a8fb,0x13e622120f28dc06,0xa315f5ebfb706d26,0x8816c34e3301bace,0xe9395b9cbb71fdae,0x002ce9202e721648,0x4283db1d2bb3c91c,0xd77d461ad2b1a6a5,0xe2ec17e46eeb866b,0xb8e0be4039fbc47c,0xdea160c4d5299d04,0x7eec86c8d28c3634,0x2119ad129f98a399,0xa6ccf46b61a283ef,0x2c52cedef658c617,0x2db4871169acdd83,0x0000f0d6f39ecbe9,0x3dd5d8c98d2f9489,0x8a1872a22b01f584,0xf282a4c40e7b3cf2,0x8020ec2ccb1ba196,0x6693b6e09e59e313,0x0000ce19cc7c83eb,0x20cb5735f6479c3b,0x762ebf3759d75a5b,0x207bfe823d693975,0xd77dc112339cd9d5,0x9ba7834284627d03,0x217dc513e95f51e9,0xb27b1a29fc5e7816,0x00d5cd9831bb662d,0x71e39b806d75734c,0x7e572af006fb1a23,0xa2734f2f6ae91f85,0xbf82c6b5022cddf2,0x5c3beac60761a0de,0xcdc893bb47416998,0x6d1085615c187e01,0x77f8ae30ac277c5d,0x917c6b81122a2c91,0x5b75b699add16967,0x0000cf6ae79a069b,0xf3c40afa60de1104,0x2063127aa59167c3,0x621de62269d1894d,0xd188ac1de62b4726,0x107036e2154b673c,0x0000b85f28553a1d,0xf2ef4e4c18236f3d,0xd9d6de6611b9f602,0xa1fc7955fb47911c,0xeb85fd032f298dbd,0xbe27502fb3befae1,0xe3034251c4cd661e,0x441364d354071836,0x0082b36c75f2983e,0xb145910316fa66f0,0x021c069c9847caf7,0x2910dfc75a4b5221,0x735b353e1c57a8b5,0xce44312ce98ed96c,0xbc942e4506bdfa65,0xf05086a71257941b,0xfec3b215d351cead,0x00ae1055e0144202,0xf54b40846f42e454,0x00007fd9c8bcbcc8,0xbfbd9ef317de9bfe,0xa804302ff2854e12,0x39ce4957a5e5d8d4,0xffb9e2a45637ba84,0x55b9ad1d9ea0818b,0x00008acbf319178a,0x48e2bfc8d0fbfb38,0x8be39841e848b5e8,0x0e2712160696a08b,0xd51096e84b44242a,0x1101ba176792e13a,0xc22e770f4531689d,0x1689eff272bbc56c,0x00a92a197f5650ec,0xbc765990bda1784e,0xc61441e392fcb8ae,0x07e13a2ced31e4a0,0x92cbe984234e9d4d,0x8f4ff572bb7d8ac5,0x0b9670c00b963bd0,0x62955a581a03eb01,0x645f83e5ea000254,0x41fce516cd88f299,0xbbda9748da7a98cf,0x0000aab2fe4845fa,0x19761b069bf56555,0x8b8f5e8343b6ad56,0x3e5d1cfd144821d9,0xec5c1e2ca2b0cd8f,0xfaf7e0fea7fbb57f,0x000000d3ba12961b,0xda3f90178401b18e,0x70ff906de33a5feb,0x0527d5a7c06970e7,0x22d8e773607c13e9,0xc9ab70df643c3bac,0xeda4c6dc8abe12e3,0xecef1f410033e78a,0x0024c2b274ac72cb,0x06740d954fa900b4,0x1d7a299b323d6304,0xb3c37cb298cbead5,0xc986e3c76178739b,0x9fabea364b46f58a,0x6da214c5af85cc56,0x17a43ed8b7a38f84,0x6eccec511d9adbeb,0xf9cab30913335afb,0x4a5e60c5f415eed2,0x00006967503672b4,0x9da51d121454bb87,0x84321e13b9bbc816,0xfb3d6fb6ab2fdd8d,0x60305eed8e160a8d,0xcbbf4b14e9946ce8,0x00004f63381b10c3,0x07d5b7816fcc4e10,0xe5a536726a6a8155,0x57afb23447a07fdd,0x18f346f7abc9d394,0x636dc655d61ad33d,0xcc8bab4939f7f3f6,0x63c7a906c1dd187b]
MIN_CHUNK, MAX_CHUNK, MASK = 8 * 1024, 128 * 1024, 0xFFFF000000000000
INTERNAL_NODE_KEY = bytes([1, 126, 197, 199, 165, 71, 41, 150, 253, 148, 102, 102, 180, 138, 2, 230, 93, 221, 83, 111, 55, 199, 109, 210, 248, 99, 82, 230, 74, 83, 113, 63])
DATA_KEY = bytes([102, 151, 245, 119, 91, 149, 80, 222, 49, 53, 203, 172, 165, 151, 24, 28, 157, 228, 33, 16, 155, 235, 43, 88, 180, 208, 176, 75, 147, 173, 242, 41])
BOOKEND = b"\xff" * 32
UA = "familia-repair-download/1"


class RepairError(Exception):
    pass


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def _b3():
    try:
        import blake3
    except ImportError:
        raise RepairError("the blake3 Python module is required (pip install --user blake3, or the OS package py3xx-blake3)")
    return blake3.blake3


def hash_to_hex(h):
    """xet hash string form: each 8-byte group byte-reversed (xet spec api.md)."""
    return "".join(h[i:i + 8][::-1].hex() for i in range(0, 32, 8))


def hex_to_hash(s):
    b = bytes.fromhex(s)
    return b"".join(b[i:i + 8][::-1] for i in range(0, 32, 8))


def merkle_root(chunks):
    """xorb hash of [(chunk hash, size), ...] (xet spec hashing.md; tree cut as in xet-core: mean branching 4)."""
    b3 = _b3()
    hv = list(chunks)
    while len(hv) > 1:
        out, i = [], 0
        while i < len(hv):
            rest = len(hv) - i
            j = i + rest
            if rest > 2:
                j = i + min(9, rest)
                for k in range(2, min(9, rest)):
                    if struct.unpack("<Q", hv[i + k][0][24:])[0] % 4 == 0:
                        j = i + k + 1
                        break
            buf = "".join("%s : %d\n" % (hash_to_hex(h), n) for h, n in hv[i:j]).encode()
            out.append((b3(buf, key=INTERNAL_NODE_KEY).digest(), sum(n for _, n in hv[i:j])))
            i = j
        hv = out
    return hv[0][0] if hv else bytes(32)


def http(url, headers=None, data=None, method=None, timeout=120, tries=5):
    h = {"User-Agent": UA}
    h.update(headers or {})
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=h, data=data, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            if e.code in (404, 400, 401, 403, 416):
                return e.code, dict(e.headers or {}), e.read()
            if i == tries - 1:
                raise
            wait = int((e.headers or {}).get("Retry-After") or 0) or 2 ** (i + 1)
            log("  HTTP %d, retry in %ds" % (e.code, wait))
            time.sleep(min(wait, 120))
        except (urllib.error.URLError, OSError):
            if i == tries - 1:
                raise
            time.sleep(2 ** (i + 1))


def hf_file_info(repo, rev, fname, kind="model"):
    st, _, body = http("%s/api/%ss/%s/paths-info/%s" % (HF, kind, repo, rev), data=json.dumps({"paths": [fname], "expand": True}).encode(),
                       headers={"Content-Type": "application/json"}, method="POST")
    if st != 200:
        raise RepairError("paths-info %s@%s: HTTP %d" % (repo, rev, st))
    for e in json.loads(body):
        if e.get("path") == fname:
            lfs = e.get("lfs") or {}
            return {"size": e.get("size"), "sha256": lfs.get("oid"), "xet_hash": e.get("xetHash")}
    raise RepairError("%s@%s has no file %s" % (repo, rev, fname))


def xet_token(repo, rev, kind="model"):
    st, _, body = http("%s/api/%ss/%s/xet-read-token/%s" % (HF, kind, repo, rev))
    if st != 200:
        raise RepairError("xet-read-token: HTTP %d (repo not on Xet storage?)" % st)
    d = json.loads(body)
    return d["casUrl"].rstrip("/"), d["accessToken"]


def reconstruction(cas, tok, xet_hash):
    for v in ("v2", "v1"):
        st, _, body = http("%s/%s/reconstructions/%s" % (cas, v, xet_hash), headers={"Authorization": "Bearer " + tok})
        if st == 200:
            return json.loads(body)["terms"]
        if st not in (404, 501):
            raise RepairError("reconstruction %s: HTTP %d" % (v, st))
    raise RepairError("reconstruction: not available")


def dedup_shard(cas, tok, chunk_hash):
    st, _, body = http("%s/v1/chunks/default-merkledb/%s" % (cas, hash_to_hex(chunk_hash)), headers={"Authorization": "Bearer " + tok})
    return body if st == 200 else None


def parse_shard(b):
    """-> (hmac_key or None, {xorb_hash_bytes: [(chunk_hash_bytes, size), ...]}) (xet spec shard.md)."""
    if len(b) < 48:
        return None, {}
    ver, fsz = struct.unpack_from("<QQ", b, 32)
    if ver != 2:
        raise RepairError("shard header version %d" % ver)
    key = None
    if fsz:
        foot = b[len(b) - fsz:]
        k = foot[72:104]
        key = k if any(k) else None
    p = 48
    while True:   # file info section (empty for dedup shards)
        h = b[p:p + 32]
        if h == BOOKEND:
            p += 48
            break
        flags, n = struct.unpack_from("<II", b, p + 32)
        p += 48 + 48 * n
        if flags & 0x80000000:
            p += 48 * n
        if flags & 0x40000000:
            p += 48
    cas = {}
    while p + 48 <= len(b):
        h = b[p:p + 32]
        if h == BOOKEND:
            break
        _, n, _, _ = struct.unpack_from("<IIII", b, p + 32)
        p += 48
        ent = []
        for i in range(n):
            ch = b[p:p + 32]
            _, size, _, _ = struct.unpack_from("<IIII", b, p + 32)
            ent.append((ch, size))
            p += 48
        cas[h] = ent
    return key, cas


CDC_C = r"""
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
static const uint64_t T[256] = {%s};
int main(int c, char **v) {
  FILE *f = fopen(v[1], "rb"); if (!f) return 2;
  static unsigned char buf[1 << 20]; uint64_t h = 0, pos = 0, start = 0; size_t n;
  while ((n = fread(buf, 1, sizeof buf, f)) > 0) {
    for (size_t i = 0; i < n; i++) {
      h = (h << 1) + T[buf[i]]; uint64_t sz = pos + i + 1 - start;
      if (sz < %d) continue;
      if (sz >= %d || (h & 0xFFFF000000000000ULL) == 0) { uint32_t l = (uint32_t)sz; fwrite(&l, 4, 1, stdout); start = pos + i + 1; h = 0; }
    }
    pos += n;
  }
  if (start < pos) { uint32_t l = (uint32_t)(pos - start); fwrite(&l, 4, 1, stdout); }
  return 0;
}
"""


def cdc_lengths(path, tmp):
    """Chunk lengths of the whole file (xet gearhash CDC)."""
    cc = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
    if cc:
        src, exe = os.path.join(tmp, "cdc.c"), os.path.join(tmp, "cdc")
        with open(src, "w") as f:
            f.write(CDC_C % (",".join("%sULL" % hex(x) for x in GEAR), MIN_CHUNK, MAX_CHUNK))
        if subprocess.run([cc, "-O2", "-o", exe, src]).returncode == 0:
            out = subprocess.run([exe, path], stdout=subprocess.PIPE, check=True).stdout
            return list(struct.unpack("<%dI" % (len(out) // 4), out))
        log("cc failed; using the pure-Python chunker (slow)")
    lens, h, start, pos = [], 0, 0, 0
    M64 = (1 << 64) - 1
    with open(path, "rb") as f:
        while True:
            buf = f.read(1 << 20)
            if not buf:
                break
            for i, byte in enumerate(buf):
                h = ((h << 1) + GEAR[byte]) & M64
                sz = pos + i + 1 - start
                if sz >= MIN_CHUNK and (sz >= MAX_CHUNK or not (h & MASK)):
                    lens.append(sz); start = pos + i + 1; h = 0
            pos += len(buf)
    if start < pos:
        lens.append(pos - start)
    return lens


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def merge(ranges, gap=0):
    out = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def local_chunks(path, tmp, cache_dir):
    """{offset: (length, chunk hash)} and the dedup-eligible (offset, hash) list; cached per file state."""
    b3 = _b3()
    st = os.stat(path)
    tag = hashlib.sha256(("%s|%d|%d" % (os.path.realpath(path), st.st_size, st.st_mtime_ns)).encode()).hexdigest()[:24]
    cpath = os.path.join(cache_dir, tag + ".chunks") if cache_dir else None
    rows = None
    if cpath and os.path.isfile(cpath):
        with open(cpath, "rb") as f:
            raw = f.read()
        rows = [(n, raw[i + 4:i + 36]) for i in range(0, len(raw), 36) for n in struct.unpack_from("<I", raw, i)]
        log("local chunk table from cache (%d chunks)" % len(rows))
    if rows is None:
        log("chunking local copy (CDC) ...")
        lens = cdc_lengths(path, tmp)
        rows = []
        with open(path, "rb") as f:
            for n in lens:
                rows.append((n, b3(f.read(n), key=DATA_KEY).digest()))
        if cpath:
            os.makedirs(cache_dir, mode=0o700, exist_ok=True)
            with open(cpath + ".tmp", "wb") as f:
                for n, h in rows:
                    f.write(struct.pack("<I", n) + h)
            os.replace(cpath + ".tmp", cpath)
    local, elig, o = {}, [], 0
    for i, (n, h) in enumerate(rows):
        local[o] = (n, h)
        if i == 0 or struct.unpack("<Q", h[24:])[0] % 1024 == 0:
            elig.append((o, h))
        o += n
    return local, elig


def analyse(args, info, tmp):
    """-> (bad ranges, unverifiable ranges, stats). Bad = proven different from the original."""
    b3 = _b3()
    cas, tok = xet_token(args.repo, args.revision, args.repo_type)
    terms = reconstruction(cas, tok, info["xet_hash"])
    off = 0
    for t in terms:
        t["off"] = off
        off += t["unpacked_length"]
    if off != info["size"]:
        raise RepairError("reconstruction covers %d bytes, file is %d" % (off, info["size"]))
    ours = {t["hash"] for t in terms}
    log("reconstruction: %d terms, %d xorbs" % (len(terms), len(ours)))
    cache_dir = args.cache_dir
    local, elig = local_chunks(args.local, tmp, cache_dir)
    log("local: %d chunks, %d eligible for dedup queries" % (len(local), len(elig)))
    stats = {"dedup_queries": 0, "shard_bytes": 0}
    # chunk hashes per xorb from the global dedup shards (only our xorbs are kept)
    spath = os.path.join(cache_dir, "shards-%s.json" % info["xet_hash"][:24]) if cache_dir else None
    xorbs = {}
    if spath and os.path.isfile(spath):
        with open(spath) as f:
            xorbs = {k: (bytes.fromhex(v[0]) if v[0] else None, [(bytes.fromhex(h), n) for h, n in v[1]])
                     for k, v in json.load(f).items()}
    import bisect
    starts = [t["off"] for t in terms]
    done_q = set()
    for o, h in elig:
        j = bisect.bisect_right(starts, o) - 1
        if j < 0 or terms[j]["hash"] in xorbs or h in done_q:
            continue
        done_q.add(h)
        sb = dedup_shard(cas, tok, h)
        stats["dedup_queries"] += 1
        if sb:
            stats["shard_bytes"] += len(sb)
            key, c = parse_shard(sb)
            for xh, ent in c.items():
                xh = hash_to_hex(xh)
                if xh in ours:
                    xorbs.setdefault(xh, (key, ent))
        if stats["dedup_queries"] % 25 == 0:
            log("  dedup queries %d (%d MB), our xorbs described %d" % (stats["dedup_queries"], stats["shard_bytes"] >> 20, len(xorbs)))
    if spath:
        with open(spath + ".tmp", "w") as f:
            json.dump({k: [v[0].hex() if v[0] else "", [[h.hex(), n] for h, n in v[1]]] for k, v in xorbs.items()}, f)
        os.replace(spath + ".tmp", spath)
    log("dedup queries: %d (%d bytes of shards); xorbs described: %d of %d" % (stats["dedup_queries"], stats["shard_bytes"], len(xorbs), len(ours)))
    bad, unknown_terms, checked = [], [], 0
    with open(args.local, "rb") as f:
        for t in terms:
            x = xorbs.get(t["hash"])
            a, end = t["off"], t["off"] + t["unpacked_length"]
            seg = x[1][t["range"]["start"]:t["range"]["end"]] if x else None
            if not seg or sum(s for _, s in seg) != t["unpacked_length"]:
                unknown_terms.append(t); continue
            key = x[0]
            o = a
            for eh, size in seg:
                lh = local.get(o)
                if lh and lh[0] == size:
                    h = lh[1]
                else:
                    f.seek(o)
                    h = b3(f.read(size), key=DATA_KEY).digest()
                if (b3(h, key=key).digest() if key else h) != eh:
                    bad.append((o, o + size))
                checked += 1
                o += size
    # xorbs no shard describes: rebuild each xorb's merkle root from the local chunks of all its terms
    by_xorb = {}
    for t in unknown_terms:
        by_xorb.setdefault(t["hash"], []).append(t)
    unknown, xorb_ok = [], 0
    for xh, ts in by_xorb.items():
        allts = [t for t in terms if t["hash"] == xh]
        idx = {}
        good = True
        for t in allts:
            o, end = t["off"], t["off"] + t["unpacked_length"]
            hs = []
            while o < end and o in local:
                n, h = local[o]
                hs.append((h, n)); o += n
            if o != end or len(hs) != t["range"]["end"] - t["range"]["start"]:
                good = False; break
            for k, v in enumerate(hs):
                if idx.setdefault(t["range"]["start"] + k, v) != v:
                    good = False
        if good and sorted(idx) == list(range(len(idx))) and hash_to_hex(merkle_root([idx[k] for k in range(len(idx))])) == xh:
            xorb_ok += 1
            continue
        unknown += [(t["off"], t["off"] + t["unpacked_length"]) for t in ts]
    stats.update({"checked_chunks": checked, "xorbs_verified_by_merkle": xorb_ok, "xorbs_unverified": len(by_xorb) - xorb_ok})
    log("chunk check: %d chunks, %d bad; xorbs without shard: %d (%d verified good by xorb hash)" % (checked, len(bad), len(by_xorb), xorb_ok))
    return bad, unknown, stats


def fetch_ranges(args, ranges, out):
    pre = "" if args.repo_type == "model" else args.repo_type + "s/"
    url = "%s/%s%s/resolve/%s/%s" % (HF, pre, args.repo, args.revision, args.file)
    total = 0
    with open(out, "r+b") as f:
        for a, b in ranges:
            st, _, body = http(url, headers={"Range": "bytes=%d-%d" % (a, b - 1)}, timeout=600)
            if st != 206 or len(body) != b - a:
                raise RepairError("range %d-%d: HTTP %d, %d bytes" % (a, b - 1, st, len(body)))
            f.seek(a); f.write(body)
            total += len(body)
        f.flush(); os.fsync(f.fileno())
    return total


def main(argv=None):
    ap = argparse.ArgumentParser(prog="repair_download.py", description=__doc__.split("\n")[0])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--repo-type", default="model", choices=("model", "dataset", "space"))
    ap.add_argument("--revision", required=True)
    ap.add_argument("--file", required=True, help="file path inside the repo")
    ap.add_argument("--local", required=True, help="the damaged local copy (never written)")
    ap.add_argument("--out", help="repaired output path (default: LOCAL.repair next to it)")
    ap.add_argument("--check-only", action="store_true", help="report bad ranges, fetch nothing")
    ap.add_argument("--swap", action="store_true", help="after the sha256 matches, put the repaired file in place of LOCAL")
    ap.add_argument("--cache-dir", default=os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "familia", "repair"),
                    help="local chunk table and shard cache (no secrets; default ~/.cache/familia/repair; '' = none)")
    ap.add_argument("--max-unknown-mb", type=float, default=4096, help="refuse when more than this must be fetched blind")
    args = ap.parse_args(argv)
    try:
        info = hf_file_info(args.repo, args.revision, args.file, args.repo_type)
        if not info.get("xet_hash"):
            raise RepairError("%s is not Xet-stored; chunk-level repair needs Xet" % args.file)
        if os.path.getsize(args.local) != info["size"]:
            raise RepairError("local size %d != %d (truncated download: resume it instead)" % (os.path.getsize(args.local), info["size"]))
        old = os.umask(0o077)
        tmp = tempfile.mkdtemp(prefix="repair-")
        try:
            bad, unknown, stats = analyse(args, info, tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            os.umask(old)
        bad_b = sum(b - a for a, b in bad); unk_b = sum(b - a for a, b in unknown)
        ranges = merge(bad + unknown)
        stats.update({"bad_chunks": len(bad), "bad_bytes": bad_b, "unverified_bytes": unk_b, "fetch_ranges": len(ranges),
                      "fetch_bytes": sum(b - a for a, b in ranges), "bad_ranges": merge(bad)[:40]})
        print(json.dumps(stats))
        if args.check_only:
            return 0 if not ranges else 3
        if unk_b > args.max_unknown_mb * 1e6:
            raise RepairError("%d bytes are not covered by chunk hashes (limit --max-unknown-mb %g)" % (unk_b, args.max_unknown_mb))
        out = args.out or args.local + ".repair"
        if os.path.exists(out):
            raise RepairError("%s exists; remove it or pass --out" % out)
        log("copying to %s ..." % out)
        shutil.copyfile(args.local, out)
        got_b = fetch_ranges(args, ranges, out) if ranges else 0
        log("re-fetched %d bytes in %d ranges; verifying sha256 ..." % (got_b, len(ranges)))
        sha = sha256_file(out)
        print(json.dumps({"refetched_bytes": got_b, "sha256": sha, "expected": info["sha256"], "ok": sha == info["sha256"]}))
        if sha != info["sha256"]:
            raise RepairError("repaired sha256 %s != %s; %s kept for inspection, original untouched" % (sha, info["sha256"], out))
        if args.swap:
            real = os.path.realpath(args.local)
            badp = real + ".bad"
            outr = os.path.realpath(out)
            same_fs = os.stat(os.path.dirname(outr)).st_dev == os.stat(os.path.dirname(real)).st_dev
            os.replace(real, badp)
            if same_fs:
                os.replace(outr, real)
            else:   # keep the verified copy where it is (e.g. the checksummed fast pool) and link to it
                os.symlink(outr, real)
            if sha256_file(real) != info["sha256"]:
                if os.path.islink(real) or os.path.exists(real):
                    os.remove(real) if os.path.islink(real) else os.replace(real, outr)
                os.replace(badp, real)
                raise RepairError("swapped file failed re-verification; original restored")
            os.remove(badp)
            log("swapped in %s%s (sha256 ok); damaged copy removed" % (real, "" if same_fs else " -> " + outr))
        return 0
    except RepairError as e:
        log("repair-download: %s" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
