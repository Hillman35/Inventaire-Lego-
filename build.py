#!/usr/bin/env python3
"""Construit le paquet Synology : python3 build.py [dossier de sortie]"""
import gzip
import hashlib
import io
import os
import re
import sys
import tarfile

ROOT = os.path.dirname(os.path.abspath(__file__))
BUILD = "0001"


def add(tar, name, data, mode=0o644):
    info = tarfile.TarInfo(name)
    info.size, info.mode, info.mtime = len(data), mode, 1767225600
    info.uname = info.gname = "root"
    tar.addfile(info, io.BytesIO(data))


def add_tree(tar, folder, prefix="", mode=0o644, replace=None):
    for base, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        rel = os.path.relpath(base, folder)
        inner = prefix if rel == "." else prefix + rel + "/"
        if inner and rel != ".":
            info = tarfile.TarInfo(inner.rstrip("/"))
            info.type, info.mode, info.mtime = tarfile.DIRTYPE, 0o755, 1767225600
            info.uname = info.gname = "root"
            tar.addfile(info)
        for name in sorted(files):
            with open(os.path.join(base, name), "rb") as handle:
                data = handle.read()
            if replace:
                data = replace(name, data)
            add(tar, inner + name, data, 0o755 if name.endswith(".cgi") else mode)


def read(*path):
    with open(os.path.join(ROOT, *path), "rb") as handle:
        return handle.read()


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "dist")
    os.makedirs(out, exist_ok=True)
    version = re.search(r'^VERSION = "([\d.]+)"', read("src", "server.py").decode(), re.M).group(1) + "-" + BUILD

    def versioned(name, data):
        """Une adresse par version : le navigateur ne ressort pas les anciens fichiers."""
        if name != "index.html":
            return data
        return re.sub(rb'"((?:app|style|vendor/zxing_reader)\.(?:js|css))"', rb'"\1?v=' + version.encode() + b'"', data)

    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.GNU_FORMAT) as tar:
        add_tree(tar, os.path.join(ROOT, "src"), replace=versioned)
        # DSM sert lui-même la page depuis « ui », pour QuickConnect.
        add_tree(tar, os.path.join(ROOT, "src", "web"), "ui/", replace=versioned)
    payload = gzip.compress(raw.getvalue(), 9, mtime=0)
    info = read("spk", "INFO.in").decode().replace("@VERSION@", version).replace(
        "@CHECKSUM@", hashlib.md5(payload).hexdigest())

    path = os.path.join(out, "inventaire-lego-%s-noarch.spk" % version)
    with tarfile.open(path, "w", format=tarfile.GNU_FORMAT) as tar:
        add(tar, "INFO", info.encode())
        add(tar, "PACKAGE_ICON.PNG", read("src", "ui", "images", "icon_64.png"))
        add(tar, "PACKAGE_ICON_256.PNG", read("src", "ui", "images", "icon_256.png"))
        add(tar, "package.tgz", payload)
        add_tree(tar, os.path.join(ROOT, "spk", "scripts"), "scripts/", 0o755)
        add_tree(tar, os.path.join(ROOT, "spk", "conf"), "conf/")
    print(path)


if __name__ == "__main__":
    main()
