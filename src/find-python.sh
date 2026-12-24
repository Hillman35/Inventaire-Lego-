# Affiche le premier Python 3.8+ complet (sqlite3 et ssl) du NAS ; échoue s'il n'y en a pas.
find_python() {
    for candidate in /usr/bin/python3 /bin/python3 \
        /var/packages/Python3*/target/usr/bin/python3* /var/packages/Python3*/target/bin/python3 \
        /var/packages/python3*/target/bin/python3 /usr/local/bin/python3; do
        [ -x "$candidate" ] || continue
        if "$candidate" -c 'import sys, sqlite3, ssl; sys.exit(sys.version_info < (3, 8) or sqlite3.sqlite_version_info < (3, 24))' >/dev/null 2>&1; then
            echo "$candidate"
            return 0
        fi
    done
    return 1
}
