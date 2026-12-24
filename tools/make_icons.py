"""Dessine le logo (une brique 2x3 en perspective) puis l'exporte en PNG.

Usage : python3 tools/make_icons.py   (Chrome ou Chromium requis, voir CHROME)
"""
import math
import os
import shutil
import subprocess
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHROME = os.environ.get("CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
C, S = math.cos(math.pi / 6), 0.5
LONG, WIDE, PITCH, HEIGHT, RADIUS, STUD = 3, 2, 8, 9.6, 2.65, 2


def iso(x, y, z):
    return (x - y) * C, (x + y) * S - z


def polygon(points, fill):
    return '<polygon points="%s" fill="%s" stroke="%s" stroke-width=".25" stroke-linejoin="round"/>' % (
        " ".join("%.2f,%.2f" % iso(*p) for p in points), fill, fill)


def svg():
    a, b, h = LONG * PITCH, WIDE * PITCH, HEIGHT
    parts = [polygon([(0, 0, h), (a, 0, h), (a, b, h), (0, b, h)], "#E9343F"),
             polygon([(0, b, 0), (a, b, 0), (a, b, h), (0, b, h)], "#C41E2C"),
             polygon([(a, 0, 0), (a, b, 0), (a, b, h), (a, 0, h)], "#981420")]
    rx, ry = RADIUS * 1.2247, RADIUS * .7071
    for i in range(LONG):
        for j in range(WIDE):
            x, y = iso((i + .5) * PITCH, (j + .5) * PITCH, h)
            parts.append('<path d="M%.2f %.2fv%.2fa%.2f %.2f 0 0 0 %.2f 0v%.2fz" fill="#B01A27"/>'
                         % (x - rx, y - STUD, STUD, rx, ry, 2 * rx, -STUD))
            parts.append('<ellipse cx="%.2f" cy="%.2f" rx="%.2f" ry="%.2f" fill="#F4525B"/>' % (x, y - STUD, rx, ry))
    left, right = iso(0, b, 0)[0], iso(a, 0, 0)[0]
    top, bottom = iso(0, 0, h)[1] - STUD, iso(a, b, 0)[1]
    side = max(right - left, bottom - top) / .80
    x0, y0 = (left + right - side) / 2, (top + bottom - side) / 2
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="%.2f %.2f %.2f %.2f">'
            '<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" rx="%.2f" fill="#F7CB15"/>%s</svg>'
            % (x0, y0, side, side, x0, y0, side, side, side * .2, "".join(parts)))


def main():
    drawing = svg()
    with open(os.path.join(ROOT, "tools", "logo.svg"), "w") as handle:
        handle.write(drawing)
    ui, web = os.path.join(ROOT, "src/ui/images"), os.path.join(ROOT, "src/web/icons")
    os.makedirs(ui, exist_ok=True)
    os.makedirs(web, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        for size in (16, 24, 32, 48, 64, 72, 256):
            page = os.path.join(tmp, "p.html")
            with open(page, "w") as handle:
                handle.write('<style>body{margin:0}svg{display:block;width:%dpx;height:%dpx}</style>%s' % (size, size, drawing))
            out = os.path.join(ui, "icon_%d.png" % size)
            subprocess.run([CHROME, "--headless=new", "--no-sandbox", "--hide-scrollbars", "--force-device-scale-factor=1",
                            "--default-background-color=00000000", "--window-size=%d,%d" % (size, size),
                            "--screenshot=" + out, "file://" + page], check=True, capture_output=True)
    for size in (64, 256):
        shutil.copy(os.path.join(ui, "icon_%d.png" % size), web)


if __name__ == "__main__":
    main()
