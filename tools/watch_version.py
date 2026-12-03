#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""watch_version.py — 版更当天：盯客户端下载日志，抽出资源版本目录名（只读）

背景
----
国际服资源树是 `https://cloud.nikke-kr.com/prdenv/<ver>-<hash>/<Platform>/pck/`。
桶禁止列举、哈希不可猜、客户端二进制里也没有，**目录名只能来自跑过客户端的机器**：
客户端开始下载后，`files/bg-downloader/bg_downloader_log_*.txt` 的第一行就带完整 URL。

本工具只做一件事：把那个目录名抽出来，交给 `pull_version.py` 直拉。

**只读**：只调用 adb 的 `ls` / `head`，不写设备、不杀进程、不改任何文件。
「要不要关掉客户端把带宽让给 PC」是人的决策，见 docs/common/版更抢跑.md 的决策点 D1。

用法
----
    python tools/watch_version.py --serial e9711d88                    # 等日志并抽名
    python tools/watch_version.py --serial e9711d88 --pull --out work/154
    python tools/watch_version.py --file bg_downloader_log_xxx.txt     # 离线解析（复盘用）

输出：第一行 `[+] <包名> -> <目录名>  (<Platform>)`，第二行 `目录名<TAB>平台`，便于 `cut -f1`。
退出码：0 抽到；2 超时 / 文件不存在 / adb 不可用。

注：控制台输出为英文，与 pull_version.py 一致；Windows 控制台下请设 `PYTHONUTF8=1`。
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_PKGS = ["com.proximabeta.nikke", "com.gamamobi.nikke"]
LOG_SUBDIR = "files/bg-downloader"
DEV_ROOT = "/storage/emulated/0/Android/data"
URL_RE = re.compile(r"prdenv/(\d+)-([0-9a-f]{6,})/([A-Za-z0-9_]+)/")
HEAD_BYTES = 8192


def adb_bin(arg: str) -> str:
    return arg or os.environ.get("NIKKE_ADB") or "adb"


def sh(adb: str, serial: str, cmd: str, timeout: int = 60) -> tuple[int, str]:
    """跑一条设备侧命令。su 失败时回退到普通 shell（部分机器无 root 但目录可读）。"""
    rc, out = -1, ""
    for wrapped in ("su -c '%s'" % cmd, cmd):
        argv = [adb] + (["-s", serial] if serial else []) + ["shell", wrapped]
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                               encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return -1, "adb not found"
        except subprocess.TimeoutExpired:
            return -2, "timeout"
        out = (r.stdout or "") + (r.stderr or "")
        rc = r.returncode
        if rc == 0 and "No such file" not in out and "Permission denied" not in out:
            return 0, out
    return rc, out


def newest_log(adb: str, serial: str, pkg: str) -> str:
    """返回设备上最新的一个日志文件名（不带路径）。"""
    d = "%s/%s/%s" % (DEV_ROOT, pkg, LOG_SUBDIR)
    rc, out = sh(adb, serial, "ls -1t %s 2>/dev/null | head -5" % d)
    if rc != 0:
        return ""
    names = [l.strip() for l in out.splitlines() if l.strip().endswith(".txt")]
    return names[0] if names else ""


def head_of(adb: str, serial: str, pkg: str, name: str) -> str:
    d = "%s/%s/%s" % (DEV_ROOT, pkg, LOG_SUBDIR)
    rc, out = sh(adb, serial, "head -c %d %s/%s" % (HEAD_BYTES, d, name))
    return out if rc == 0 else ""


def parse(text: str):
    m = URL_RE.search(text)
    if not m:
        return None
    ver, build, platform = m.groups()
    return "%s-%s" % (ver, build), platform


def run_pull(dirname: str, platform: str, out: str, extra: list[str]) -> int:
    impl = Path(__file__).resolve().parent / "pull_version.py"
    if not impl.is_file():
        print("[x] pull_version.py not found next to this script; --pull skipped")
        return 0
    argv = [sys.executable, str(impl), "--dir", dirname, "--platform", platform]
    if out:
        argv += ["--out", out]
    argv += extra
    print("[*] -> %s" % " ".join(argv[1:]))
    return subprocess.call(argv)


def main() -> int:
    ap = argparse.ArgumentParser(description="watch bg-downloader log for the version dir (read-only)")
    ap.add_argument("--adb", default="", help="adb path; defaults to NIKKE_ADB or adb on PATH")
    ap.add_argument("--serial", default="", help="device serial; optional when only one device")
    ap.add_argument("--pkg", action="append", default=None,
                    help="package name, repeatable; default %s" % " / ".join(DEFAULT_PKGS))
    ap.add_argument("--file", default="", help="parse a local log file instead of a device")
    ap.add_argument("--timeout", type=int, default=900, help="wait budget in seconds (default 900)")
    ap.add_argument("--interval", type=float, default=3.0, help="poll interval in seconds (default 3)")
    ap.add_argument("--pull", action="store_true", help="call pull_version.py once the dir is known")
    ap.add_argument("--out", default="", help="output dir passed to pull_version.py")
    ap.add_argument("--pull-args", default="", help="extra args forwarded to pull_version.py")
    args = ap.parse_args()

    if args.file:
        p = Path(args.file)
        if not p.is_file():
            print("[x] file not found: %s" % p)
            return 2
        hit = parse(p.read_bytes()[:HEAD_BYTES].decode("utf-8", "replace"))
        if not hit:
            print("[x] no prdenv/<ver>-<hash>/<Platform>/ in that file")
            return 2
        dirname, platform = hit
        print("[+] file -> %s  (%s)" % (dirname, platform))
        print("%s\t%s" % (dirname, platform))
        if args.pull:
            return run_pull(dirname, platform, args.out, args.pull_args.split())
        return 0

    adb = adb_bin(args.adb)
    pkgs = args.pkg or DEFAULT_PKGS
    print("[*] adb=%s serial=%s pkgs=%s" % (adb, args.serial or "(auto)", ",".join(pkgs)))
    seen = {}
    for p in pkgs:
        seen[p] = newest_log(adb, args.serial, p)
        print("    %-26s current log: %s" % (p, seen[p] or "(none)"))

    deadline = time.time() + args.timeout
    print("[*] waiting for a new download log ... (Ctrl+C to stop)")
    while time.time() < deadline:
        for p in pkgs:
            name = newest_log(adb, args.serial, p)
            if not name or name == seen[p]:
                continue
            seen[p] = name
            hit = parse(head_of(adb, args.serial, p, name))
            if hit:
                dirname, platform = hit
                print("[+] %s -> %s  (%s)" % (p, dirname, platform))
                print("%s\t%s" % (dirname, platform))
                if args.pull:
                    return run_pull(dirname, platform, args.out, args.pull_args.split())
                return 0
        time.sleep(args.interval)

    print("[x] no prdenv log appeared within %.0fs" % args.timeout)
    return 2


if __name__ == "__main__":
    sys.exit(main())
