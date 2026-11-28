"""Use the approved standalone preview as the visual template."""

import argparse
import base64
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUNDLED_PREVIEW = ROOT / "storefront/template.html"
ASSET_PATTERN = re.compile(r"kro-asset:([a-z0-9-]+\.(?:webp|png|webm))")
MIME_TYPES = {".webp": "image/webp", ".png": "image/png", ".webm": "video/webm"}


def prepare(source=BUNDLED_PREVIEW):
    html = source.read_text(encoding="utf-8")
    encoded_assets = {}

    def inline_asset(match):
        name = match[1]
        if name not in encoded_assets:
            asset = source.parent / "assets" / name
            media = base64.b64encode(asset.read_bytes()).decode("ascii")
            encoded_assets[name] = f"data:{MIME_TYPES[asset.suffix]};base64,{media}"
        return encoded_assets[name]

    html = ASSET_PATTERN.sub(inline_asset, html)
    scripts = list(re.finditer(r"<script>(.*?)</script>", html, flags=re.DOTALL))
    if not scripts or "function renderCatalog()" not in scripts[-1].group(1):
        raise ValueError(f"{source} is missing the kro. preview menu script. Use the bundled template or an approved export.")
    template = html[:scripts[-1].start()]
    catalog_marker = '<div id="catalog-rows"></div>'
    required = (catalog_marker, 'id="pickup-form"', 'class="counter-products"',
                'COUNTER_BOXES', 'COUNTER_PLATED', 'createPhotoRenderer')
    missing = [marker for marker in required if marker not in template]
    if missing:
        raise ValueError(
            f"{source} is an incompatible kro. preview. Missing {', '.join(missing)}. "
            "Use the bundled template or the current approved export."
        )

    application = (ROOT / "storefront/app.js").read_text(encoding="utf-8")
    if "</script" in application.lower():
        raise ValueError("The application cannot contain an inline script closing tag.")
    start, end = scripts[-1].span(1)
    html = html[:start] + "\n" + application + "\n" + html[end:]
    checkout_styles = (ROOT / "storefront/checkout.css").read_text(encoding="utf-8")
    html = html.replace("</head>", f"<style>\n{checkout_styles}\n</style>\n</head>", 1)
    html = html.replace(catalog_marker, """
      <div class="menu-search">
        <label for="menu-query">Search the menu</label>
        <input id="menu-query" type="search" placeholder="Try croissant or matcha" autocomplete="off" disabled>
        <p id="menu-search-status" role="status"></p>
      </div>
      <div id="catalog-rows"><p role="status">Loading the menu…</p></div>""", 1)
    target = ROOT / "site/index.html"
    target.parent.mkdir(exist_ok=True)
    target.write_text(html, encoding="utf-8")
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("preview", type=Path, nargs="?", default=BUNDLED_PREVIEW)
    arguments = parser.parse_args()
    try:
        print(prepare(arguments.preview))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
