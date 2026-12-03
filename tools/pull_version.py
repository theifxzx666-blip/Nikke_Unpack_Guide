#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pull_version.py — 国际服版本目录 → CDN 清单 / catalog / 解包（英文输出，跨机器复用）

背景
----
NIKKE 国际服的资源树是 `https://cloud.nikke-kr.com/prdenv/<ver>-<hash>/<Platform>/pck/`：

    清单    pck/latest-<N>.txt        第一行总哈希，之后每桶一行 `bucket:<bucketVer>,<count>`
    目录    pck/<bucket>/<bucketVer>/catalog.ndb      NKDB 加密，解密后是 SQLite
            pck/<bucket>/<bucketVer>/catalog.ndb.nds  96 字节签名（可缺）
    资源    pck/<bucket>/<bucketVer>/chunk/<md5>.pak  多 chunk 容器，按 Range 取
            pck/<bucket>/<bucketVer>/raw/<md5>.<ext>

CDN 无鉴权，HEAD/GET/Range 都可直连；但桶禁止列举（403 AccessDenied），
所以**目录名 <ver>-<hash> 只能从跑过客户端的机器上取**（bg-downloader 日志第一行）。
拿到目录名之后，全流程不需要客户端、不需要 store.cdb.idx。

用法
----
    python pull_version.py --dir 154-b81bacd0d4 --list-only
    python pull_version.py --dir 154-b81bacd0d4 --out D:\\nikke\\154
    python pull_version.py --dir 154-b81bacd0d4 --out ... --bucket core dp
    python pull_version.py --dir 154-b81bacd0d4 --out ... --diff D:\\nikke\\153
    python pull_version.py --dir 154-b81bacd0d4 --out ... --emit-key icons-user_frame

产物
----
    <out>/latest-<N>.txt            原始清单
    <out>/<bucket>/catalog.ndb      CDN 原样
    <out>/<bucket>/catalog.dec      解密后的 SQLite
    <out>/<bucket>/keys_<bucket>.txt  全量资源 key（一行一个）
    <out>/diff_added_<b>.txt / diff_removed_<b>.txt   （仅在 --diff 时）
    <out>/_summary.txt              本次抓取的版本与行数

退出码：0 全部成功 / 1 有桶失败 / 2 前置失败（清单扫不到等）
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import re
import sqlite3
import struct
import sys
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path

CDN = "https://cloud.nikke-kr.com"
MANIFEST_TMPL = CDN + "/prdenv/{vdir}/{platform}/pck/latest-{n}.txt"
ROOT_TMPL = CDN + "/prdenv/{vdir}/{platform}/pck"
UA = {"User-Agent": "Mozilla/5.0 (pull_version.py)"}

BUCKETS = ["core", "dp", "en", "ja", "ko", "fd", "saus"]
SQLITE_MAGIC = b"SQLite format 3"


# --------------------------------------------------------------------------- http
def http(url: str, method: str = "GET", rng: tuple[int, int] | None = None,
         timeout: int = 60, retries: int = 3) -> tuple[int, bytes, dict]:
    """(status, body, headers). Range 用来抠单个 chunk。"""
    headers = dict(UA)
    if rng:
        headers["Range"] = "bytes=%d-%d" % rng
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, method=method, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = b"" if method == "HEAD" else r.read()
                return r.status, body, dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, b"", dict(e.headers or {})
        except Exception as e:                       # 抖动重试
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError("network fail %s: %s" % (url, last))


# ----------------------------------------------------------------------- manifest
def find_manifest(vdir: str, platform: str, lo: int, hi: int,
                  workers: int = 24) -> tuple[str, str] | None:
    print("[1/5] scanning latest-%d..%d" % (lo, hi), flush=True)

    def one(n):
        u = MANIFEST_TMPL.format(vdir=vdir, platform=platform, n=n)
        try:
            code, body, _ = http(u, timeout=15, retries=1)
        except Exception:
            return None
        return (n, body.decode("utf-8", "replace")) if code == 200 else None

    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        for r in ex.map(one, range(lo, hi + 1)):
            if r:
                print("      hit: latest-%d.txt" % r[0])
                return "latest-%d.txt" % r[0], r[1]
    return None


def parse_manifest(body: str) -> dict[str, str]:
    """'core:154.8.b19,589048' -> {'core': '154.8.b19'}"""
    out = {}
    for line in body.strip().splitlines()[1:]:        # 首行是总哈希
        line = line.strip()
        if ":" not in line:
            continue
        bucket, rest = line.split(":", 1)
        out[bucket] = rest.split(",")[0]
    return out


# ------------------------------------------------------------------------ decrypt
def decrypt_nkdb(data: bytes) -> bytes:
    """NKDB v1：AES-256-OFB 分段 + 分段 zlib。规格见 docs/common/容器-国际服.md。"""
    if data[:4] != b"NKDB":
        raise ValueError("not NKDB: %r" % data[:8])
    aes_key = data[8:24]
    segment_size = int.from_bytes(data[24:28], "big")
    segment_count = int.from_bytes(data[28:32], "big")
    nbytes = 5 if segment_size * segment_count > 0xFFFFFFFF else 4
    pos = 32

    def read_off(p):
        return int.from_bytes(data[p:p + nbytes], "big"), p + nbytes

    cur, pos = read_off(pos)
    segs = []
    for i in range(segment_count):
        nxt, pos = read_off(pos)
        segs.append((cur, nxt - cur, i))
        cur = nxt

    from Crypto.Cipher import AES                      # pycryptodome
    out = bytearray()
    for off, length, idx in segs:
        iv = struct.pack("<ii", idx, off) + b"\x00" * 8
        dec = AES.new(aes_key, AES.MODE_OFB, iv=iv).decrypt(data[off:off + length])
        try:
            dec = zlib.decompress(dec)
        except zlib.error:
            pass
        out += dec
    return bytes(out)


# ---------------------------------------------------------------------- download
def pull_catalog(root: str, out: Path, bucket: str, bver: str, force: bool = False):
    base = "%s/%s/%s" % (root, bucket, bver)
    ndb = out / bucket / "catalog.ndb"
    ndb.parent.mkdir(parents=True, exist_ok=True)
    dec = ndb.parent / "catalog.dec"
    if dec.exists() and dec.stat().st_size > 4096 and not force:
        return bucket, dec, "reuse existing"
    try:
        code, body, _ = http(base + "/catalog.ndb", timeout=300)
        if code != 200:
            return bucket, None, "catalog HTTP %d" % code
        ndb.write_bytes(body)
        try:                                            # .nds 可缺
            c2, b2, _ = http(base + "/catalog.ndb.nds", timeout=30)
            if c2 == 200:
                (ndb.parent / "catalog.ndb.nds").write_bytes(b2)
        except Exception:
            pass
        raw = decrypt_nkdb(body)
        if raw[:15] != SQLITE_MAGIC:
            return bucket, None, "decrypted is not SQLite (key changed?)"
        dec.write_bytes(raw)
        return bucket, dec, ""
    except Exception as e:                              # noqa: BLE001
        return bucket, None, "%s: %s" % (type(e).__name__, e)


# --------------------------------------------------------------------- inventory
def inventory(dec: Path, out: Path, bucket: str) -> dict:
    db = sqlite3.connect(str(dec))
    info = {}
    for t in ("chunks", "chunk_file_map", "files_chunktype", "paks"):
        try:
            info[t] = db.execute('select count(*) from "%s"' % t).fetchone()[0]
        except sqlite3.Error:
            info[t] = -1
    keys = [r[0] for r in db.execute("select key from files_chunktype")]
    (out / ("keys_%s.txt" % bucket)).write_text("\n".join(keys), encoding="utf-8")
    info["keys_unique"] = len(set(keys))
    db.close()
    return info


def norm_key(k: str) -> str:
    """key 尾部带 32 位内容哈希（md5），内容一改键名就变；
    比较"是否同一资源"要先把这段哈希剥掉，否则 diff 会把每个改动算成 增+删 两条。"""
    return re.sub(r"_[0-9a-f]{32}(\.bundle)?$", r"\1", k)


def diff_keys(new_dec: Path, old_dec: Path):
    def load(p):
        db = sqlite3.connect(str(p))
        s = {r[0] for r in db.execute("select key from files_chunktype")}
        db.close()
        return s
    new, old = load(new_dec), load(old_dec)
    raw = (len(new - old), len(old - new))
    add = {norm_key(k) for k in new} - {norm_key(k) for k in old}
    rm = {norm_key(k) for k in old} - {norm_key(k) for k in new}
    return add, rm, raw


# ------------------------------------------------------------------------- bundle
def _open_index(out: Path, bucket: str):
    """读一次 catalog.dec，返回 (pak 映射, key→file_id 查询器, 取 chunk 列表的函数)。"""
    dec = out / bucket / "catalog.dec"
    if not dec.exists():
        return None
    db = sqlite3.connect(str(dec))
    pak = dict(db.execute("select pak_id, pak_name from paks"))
    return db, pak


def _chunks_of(db, file_id):
    return db.execute(
        "select c.hash, c.original_size, c.compressed_size, c.pak_id, c.pak_offset "
        "from chunk_file_map m join chunks c on c.chunk_id = m.chunk_id "
        "where m.file_id = ? order by m.file_offset", (file_id,)).fetchall()


def _decoder():
    try:
        from compression import zstd as _zstd           # Python 3.14+
        return _zstd.decompress
    except ImportError:
        import zstandard
        return zstandard.ZstdDecompressor().decompress


def _fetch_file(root: str, bucket: str, bver: str, pak: dict, rows, decomp, workers: int = 8) -> bytes:
    urls = ["%s/%s/%s/chunk/%s" % (root, bucket, bver, pak[pak_id]) for (_h, _o, _c, pak_id, _p) in rows]

    def fetch(item):
        i, (chash, osize, csize, pak_id, poff) = item
        code, data, _ = http(urls[i], rng=(poff, poff + csize - 1), timeout=120)
        if code not in (200, 206):
            raise RuntimeError("chunk %s HTTP %d" % (bytes(chash).hex(), code))
        try:
            return decomp(data)
        except Exception:
            return data

    blob = bytearray()
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        for part in ex.map(fetch, enumerate(rows)):
            blob += part
    return bytes(blob)


def emit_bundle(root: str, out: Path, bucket: str, bver: str, key_sub: str) -> Path | None:
    """按 key 子串取一个文件（单件版，保留给手工排查用）。"""
    got = _open_index(out, bucket)
    if not got:
        print("      [!] missing %s, run a full pull first" % (out / bucket / "catalog.dec"))
        return None
    db, pak = got
    row = db.execute("select file_id, key from files_chunktype where key like ? limit 1",
                     ("%" + key_sub + "%",)).fetchone()
    if not row:
        print("      [!] no key matched %r" % key_sub)
        db.close()
        return None
    hits = db.execute("select count(*) from files_chunktype where key like ?",
                      ("%" + key_sub + "%",)).fetchone()[0]
    if hits > 1:
        print("      [!] %r 命中 %d 个 bundle，取第一个；要精确请带上路径前缀" % (key_sub, hits))
    file_id, full_key = row
    rows = _chunks_of(db, file_id)
    db.close()
    reworked = _write_bundle(out, bucket, full_key, _fetch_file(root, bucket, bver, pak, rows, _decoder()), len(rows))
    return reworked


def _write_bundle(out: Path, bucket: str, full_key: str, blob: bytes, nchunks: int) -> Path:
    name = full_key.replace("/", "_")
    if not name.endswith(".bundle"):
        name += ".bundle"
    dst = out / bucket / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(blob)
    print("      bundle: %s  %d chunks  %d bytes  magic=%s"
          % (dst.name, nchunks, len(blob), blob[:7]))
    return dst


def emit_keys_file(root: str, out: Path, bucket: str, bver: str, keys_file: Path) -> int:
    """批量版：一次进程内处理整份 key 清单，只解析一次 catalog。"""
    got = _open_index(out, bucket)
    if not got:
        print("      [!] missing catalog.dec, run a full pull first")
        return 0
    db, pak = got
    subs = [l.strip().lstrip("\ufeff") for l in
            keys_file.read_text(encoding="utf-8-sig").splitlines()
            if l.strip() and not l.strip().startswith("#")]
    decomp = _decoder()
    miss, dup, jobs = [], 0, []
    for sub in subs:
        rows = db.execute("select file_id, key from files_chunktype where key like ?",
                          ("%" + sub + "%",)).fetchall()
        if not rows:
            miss.append(sub)
            continue
        if len(rows) > 1:
            dup += 1
            print("      [!] %r matches %d bundles, taking the first (add a path prefix)" % (sub, len(rows)))
        file_id, full_key = rows[0]
        jobs.append((sub, full_key, _chunks_of(db, file_id)))
    db.close()

    # 文件级 4 路并发、文件内 4 路取块：8 线程单文件已是 ~2.5 MB/s 的上限，
    # 再堆线程没有收益（实测 16/32 并发更不稳定），所以拆成 4×4。
    def work(job):
        sub, full_key, chunks = job
        try:
            blob = _fetch_file(root, bucket, bver, pak, chunks, decomp, workers=4)
        except Exception as e:  # noqa: BLE001
            print("      [!] %s failed: %s" % (sub, e))
            return 0
        _write_bundle(out, bucket, full_key, blob, len(chunks))
        return 1

    done = 0
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        for ok in ex.map(work, jobs):
            done += ok
    print("\nbatch done: %d/%d ok, %d missed%s"
          % (done, len(subs), len(miss), (", %d ambiguous" % dup) if dup else ""))
    for m in miss[:10]:
        print("      missed: %s" % m)
    return done


# --------------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description="NIKKE intl CDN pull (manifest/catalog/keys/bundle)")
    ap.add_argument("--dir", required=True, help="version dir, e.g. 154-b81bacd0d4")
    ap.add_argument("--platform", default="Android",
                    choices=["Android", "StandaloneWindows64", "iOS"])
    ap.add_argument("--out", default="", help="output dir, default ./_cdn_<dir>")
    ap.add_argument("--bucket", nargs="*", default=None, help="subset of buckets")
    ap.add_argument("--manifest", default="", help="explicit manifest name, skip scanning")
    ap.add_argument("--scan", default="600-900", help="manifest scan range, default 600-900")
    ap.add_argument("--list-only", action="store_true")
    ap.add_argument("--diff", default="", help="previous pull dir (or a catalog.dec) for key diff")
    ap.add_argument("--emit-key", default="", help="key substring, pull that one bundle")
    ap.add_argument("--emit-keys-file", default="",
                    help="key list file (one substring per line), batch pull in one process")
    ap.add_argument("--force", action="store_true", help="re-download catalogs even if decrypted")
    args = ap.parse_args()

    vdir = args.dir.strip()
    out = Path(args.out or ("_cdn_" + vdir))
    out.mkdir(parents=True, exist_ok=True)
    root = ROOT_TMPL.format(vdir=vdir, platform=args.platform)
    t0 = time.time()

    if args.manifest:
        code, body, _ = http(root + "/" + args.manifest, timeout=30)
        if code != 200:
            print("[x] manifest %s HTTP %d" % (args.manifest, code))
            return 2
        mname, mbody = args.manifest, body.decode("utf-8", "replace")
        (out / mname).write_text(mbody, encoding="utf-8")
    else:
        lo, hi = (int(x) for x in args.scan.split("-"))
        hit = find_manifest(vdir, args.platform, lo, hi)
        if not hit:
            print("[x] no manifest found; adjust --scan or pass --manifest")
            return 2
        mname, mbody = hit
        (out / mname).write_text(mbody, encoding="utf-8")

    versions = parse_manifest(mbody)
    print("      manifest %s -> %d buckets" % (mname, len(versions)))
    for b, v in versions.items():
        print("        %-5s %s" % (b, v))
    if args.list_only:
        return 0

    buckets = [b for b in (args.bucket or BUCKETS) if b in versions]
    for b in [b for b in (args.bucket or []) if b not in versions]:
        print("      [!] bucket %s not in manifest" % b)

    print("[2/5] catalog download + decrypt (%d buckets)" % len(buckets), flush=True)
    results = {}
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(pull_catalog, root, out, b, versions[b], args.force) for b in buckets]
        for f in cf.as_completed(futs):
            bucket, dec, err = f.result()
            results[bucket] = (dec, err)
            print("      %-5s %s" % (bucket, err or "OK  %d bytes"
                                     % (dec.stat().st_size if dec else 0)))

    ok = {b: d for b, (d, e) in results.items() if d}
    bad = {b: e for b, (d, e) in results.items() if not d}

    print("[3/5] inventory + keys")
    summary = {}
    for b, dec in ok.items():
        info = inventory(dec, out, b)
        summary[b] = info
        print("      %-5s %s" % (b, "  ".join("%s=%s" % kv for kv in info.items())))

    if args.diff:
        print("[4/5] key diff vs %s" % args.diff)
        prev = Path(args.diff)
        if prev.name.endswith(".dec"):
            prev = prev.parent
        for b, dec in ok.items():
            p = (prev / b / "catalog.dec") if prev.is_dir() else prev
            if not p.exists():
                print("      %-5s skip (no %s)" % (b, p))
                continue
            add, rm, raw = diff_keys(dec, p)
            (out / ("diff_added_%s.txt" % b)).write_text("\n".join(sorted(add)), encoding="utf-8")
            (out / ("diff_removed_%s.txt" % b)).write_text("\n".join(sorted(rm)), encoding="utf-8")
            print("      %-5s added %d / removed %d  (raw key diff +%d/-%d)"
                  % (b, len(add), len(rm), raw[0], raw[1]))

    if args.emit_key:
        b = (args.bucket or ["core"])[0]
        print("[5/5] emit bundle: %s (%s)" % (args.emit_key, b))
        emit_bundle(root, out, b, versions[b], args.emit_key)

    if args.emit_keys_file:
        b = (args.bucket or ["core"])[0]
        kf = Path(args.emit_keys_file)
        if not kf.is_file():
            print("[x] key list not found: %s" % kf)
            return 2
        print("[5/5] batch emit from %s (%s)" % (kf.name, b))
        emit_keys_file(root, out, b, versions[b], kf)

    (out / "_summary.txt").write_text(
        "dir=%s platform=%s manifest=%s\n" % (vdir, args.platform, mname)
        + "\n".join("%-5s %s" % (b, versions[b]) for b in versions)
        + "\n\n" + "\n".join("%-5s %s" % (b, summary[b]) for b in summary),
        encoding="utf-8")

    print("\ndone in %.1fs -> %s" % (time.time() - t0, out.resolve()))
    if bad:
        print("failed %d bucket(s): %s" % (len(bad), ", ".join("%s(%s)" % kv for kv in bad.items())))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
