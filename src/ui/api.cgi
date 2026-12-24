#!/bin/sh
PKG="${INVLEGO_PKG:-/var/packages/inventaire-lego}"
PY=$(cat "$PKG/var/python" 2>/dev/null)
[ -x "$PY" ] || PY=/usr/bin/python3
exec "$PY" -I "$PKG/target/dsm_cgi.py"
