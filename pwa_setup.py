"""Build-time helper to generate PNG icons and install root PWA assets into Streamlit."""
import shutil
import struct
import zlib
from pathlib import Path


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def generate_app_icon_png(path: Path, size: int) -> None:
    """Generate a clean square/rounded calendar+home PNG icon using pure Python stdlib."""
    rows = []
    pad = size // 6
    cal_top = int(size * 0.24)
    cal_bot = int(size * 0.80)
    hdr_bot = int(size * 0.36)
    cx = size // 2

    for y in range(size):
        row = bytearray([0])  # filter type 0 (None)
        for x in range(size):
            # Default background: deep navy gradient (#1B365D -> #2B5B84)
            t = (x + y) / (2 * size)
            r = int(27 + t * 16)
            g = int(54 + t * 37)
            b = int(93 + t * 39)

            # Calendar card body
            if pad <= x < (size - pad) and cal_top <= y < cal_bot:
                if y < hdr_bot:
                    # Green header bar (#4CAF50)
                    r, g, b = 76, 175, 80
                else:
                    # White card interior
                    r, g, b = 255, 255, 255

                    # Simple house/pin glyph in center of calendar card
                    roof_top = int(size * 0.45)
                    roof_bot = int(size * 0.58)
                    wall_bot = int(size * 0.72)
                    half_w = int(size * 0.14)

                    if roof_top <= y <= roof_bot:
                        span = int(((y - roof_top) / max(1, roof_bot - roof_top)) * (half_w + size * 0.04))
                        if abs(x - cx) <= span:
                            r, g, b = 27, 54, 93
                    elif roof_bot < y <= wall_bot and abs(x - cx) <= half_w:
                        # Door cutout
                        door_w = max(2, int(size * 0.035))
                        door_top = int(size * 0.63)
                        if not (y >= door_top and abs(x - cx) <= door_w):
                            r, g, b = 27, 54, 93

            row.extend((r, g, b, 255))
        rows.append(bytes(row))

    raw_data = b"".join(rows)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw_data, level=9))
        + _png_chunk(b"IEND", b"")
    )
    path.write_bytes(png_bytes)


def install_pwa_into_streamlit() -> None:
    project_static = Path(__file__).resolve().parent / "static"
    project_static.mkdir(parents=True, exist_ok=True)

    # 1. Generate 192x192 and 512x512 PNG icons required for Android Chrome WebAPK
    icon_192 = project_static / "icon-192.png"
    icon_512 = project_static / "icon-512.png"
    generate_app_icon_png(icon_192, 192)
    generate_app_icon_png(icon_512, 512)
    print(f"[PWA] Generated {icon_192.name} and {icon_512.name}")

    # 2. Copy PWA assets to Streamlit's root static directory so /manifest.json and /sw.js have '/' scope
    import streamlit as st

    st_static = Path(st.__file__).resolve().parent / "static"
    for asset_name in ("manifest.json", "sw.js", "icon-192.png", "icon-512.png", "icon.svg"):
        src = project_static / asset_name
        dst = st_static / asset_name
        if src.exists():
            shutil.copy2(src, dst)
            print(f"[PWA] Installed {asset_name} -> {dst}")

    # 3. Inject manifest link and root service worker registration into Streamlit's index.html
    index_html = st_static / "index.html"
    html_text = index_html.read_text(encoding="utf-8")

    pwa_snippet = (
        '<link rel="manifest" href="/manifest.json" />'
        '<meta name="theme-color" content="#1B365D" />'
        '<link rel="apple-touch-icon" href="/icon-192.png" />'
        "<script>"
        "if('serviceWorker' in navigator){"
        "window.addEventListener('load',function(){"
        "navigator.serviceWorker.register('/sw.js',{scope:'/'}).catch(function(){});"
        "});"
        "}"
        "</script>"
    )

    if 'href="/manifest.json"' not in html_text:
        if "</head>" in html_text:
            html_text = html_text.replace("</head>", f"{pwa_snippet}</head>", 1)
            index_html.write_text(html_text, encoding="utf-8")
            print(f"[PWA] Injected manifest and Service Worker tags into {index_html}")
        else:
            raise RuntimeError(f"Could not locate </head> in {index_html}")
    else:
        print("[PWA] index.html already contains manifest link; skipping injection.")


if __name__ == "__main__":
    install_pwa_into_streamlit()
