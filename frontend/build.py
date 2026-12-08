"""Build the offline-ready `kro.` storefront bundle (`frontend/dist/index.html`).

Inlines all local WebP/PNG/WebM media, CSS, 120-product art map, and Option B
contract script (`src/app.js`) into a single self-contained HTML file with zero
external CDN dependencies, ready for FastAPI to serve on `GET /`.
"""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
DEFAULT_TEMPLATE = SRC / "template.html"
DEFAULT_OUTPUT = ROOT / "dist" / "index.html"
ASSET_PATTERN = re.compile(r"kro-asset:([a-z0-9-]+\.(?:webp|png|webm))")
STUDIO_PATTERN = re.compile(r"(<script>\s*const cupHeight.*?</script>)", re.DOTALL)
MIME_TYPES = {".webp": "image/webp", ".png": "image/png", ".webm": "video/webm"}


def build_storefront(source: Path = DEFAULT_TEMPLATE, target: Path = DEFAULT_OUTPUT) -> Path:
    html = source.read_text(encoding="utf-8")
    encoded_assets: dict[Path, str] = {}

    def inline_asset(name: str, assets_dir: Path) -> str:
        asset = assets_dir / name
        if asset not in encoded_assets:
            media = base64.b64encode(asset.read_bytes()).decode("ascii")
            encoded_assets[asset] = f"data:{MIME_TYPES[asset.suffix]};base64,{media}"
        return encoded_assets[asset]

    if source.resolve() != DEFAULT_TEMPLATE.resolve() and STUDIO_PATTERN.search(html):
        renderer = STUDIO_PATTERN.search(DEFAULT_TEMPLATE.read_text(encoding="utf-8"))
        if renderer:
            html = STUDIO_PATTERN.sub(lambda _: renderer[1], html, count=1)

    html = ASSET_PATTERN.sub(lambda match: inline_asset(match[1], source.parent / "assets"), html)
    scripts = list(re.finditer(r"<script>(.*?)</script>", html, flags=re.DOTALL))
    if not scripts or "function renderCatalog()" not in scripts[-1].group(1):
        raise ValueError(f"{source} is missing the kro. preview menu script.")

    template = html[: scripts[-1].start()]
    catalog_marker = '<div id="catalog-rows"></div>'
    required = (
        catalog_marker,
        'id="pickup-form"',
        'class="counter-products"',
        "COUNTER_BOXES",
        "COUNTER_PLATED",
        "createPhotoRenderer",
    )
    missing = [marker for marker in required if marker not in template]
    if missing:
        raise ValueError(f"{source} is an incompatible kro. template. Missing: {', '.join(missing)}")

    application = (SRC / "app.js").read_text(encoding="utf-8")
    if "</script" in application.lower():
        raise ValueError("src/app.js cannot contain an inline closing script tag.")

    art = json.loads((SRC / "catalog-art.json").read_text(encoding="utf-8"))
    for entry in art.values():
        for key in ("shelf", "hot"):
            if key in entry:
                entry[key] = inline_asset(entry[key], SRC / "assets")
    art_script = "const catalogArt = new Map(" + json.dumps(list(art.items())).replace("<", "\\u003c") + ");"

    start, end = scripts[-1].span(1)
    html = html[:start] + "\n" + art_script + "\n" + application + "\n" + html[end:]

    styles = "\n".join((SRC / name).read_text(encoding="utf-8") for name in ("checkout.css", "visual-stage.css"))
    wordmark = inline_asset("visual-06.png", SRC / "assets")
    html = html.replace(
        "</head>",
        f'<link rel="icon" href="{wordmark}">\n<style>\n{styles}\n</style>\n</head>',
        1,
    )

    # Inject Release 1 Account / My Orders trigger buttons in header + sticky menu bar
    html = html.replace(
        '<button class="nav-bag open-order" type="button">',
        '<button class="link-button open-account" type="button">Account</button>\n'
        '      <button class="nav-bag open-order" type="button">',
        1,
    )
    html = html.replace(
        '<button type="button" class="menu-bag open-order">',
        '<div class="menu-actions">'
        '<button type="button" class="menu-account open-account">Account</button>'
        '<button type="button" class="menu-bag open-order">',
        1,
    )
    html = html.replace(
        'Order <span class="order-count" hidden>0</span></button>\n    </div>',
        'Order <span class="order-count" hidden>0</span></button></div>\n    </div>',
        1,
    )

    # Inject matching Account & My Orders drawer alongside #order and #pickup
    account_dialog = (
        f'<dialog id="account" class="drawer" aria-labelledby="account-title">\n'
        f'  <div class="drawer-header"><div><img class="drawer-mark white" src="{wordmark}" alt="kro.">'
        f'<h2 id="account-title">Account</h2></div>'
        f'<button type="button" class="icon-button close-dialog" aria-label="Close account" autofocus>×</button></div>\n'
        f'  <div id="account-body" class="drawer-body"></div>\n'
        f'</dialog>\n'
    )
    html = html.replace('<dialog id="order"', account_dialog + '<dialog id="order"', 1)

    html = html.replace(
        '<button type="button" class="view-button" id="toggle-set"',
        '<button type="button" class="view-button" id="switch-visual" aria-pressed="false" hidden>'
        'Show photo</button><button type="button" class="view-button" id="toggle-set"',
        1,
    )
    html = html.replace(
        '<img id="model-fallback" alt="" hidden>',
        f"""<img id="model-fallback" alt="" hidden>
        <div id="preview-drink-photo" class="preview-photo-frame" hidden>
          <div class="preview-photo-object">
            <img class="preview-photo-picture" alt=""><img class="preview-photo-mark" src="{wordmark}" alt="">
          </div>
          <p class="preview-temperature"></p>
        </div>
        <p id="draft-product-preview" class="draft-art" hidden>Product photo pending</p>""",
        1,
    )
    html = html.replace(
        catalog_marker,
        """
      <div class="menu-search">
        <p id="catalog-preview-note" class="catalog-preview-note" hidden>120-item demo menu. Pickup orders are saved locally in PostgreSQL. No real payment is collected.</p>
        <label for="menu-query">Search the menu</label>
        <input id="menu-query" type="search" placeholder="Try croissant or matcha" autocomplete="off" disabled>
        <p id="menu-search-status" role="status"></p>
      </div>
      <div id="catalog-rows"><p role="status">Loading the menu…</p></div>""",
        1,
    )

    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=target.parent, encoding="utf-8", delete=False) as output:
        pending = Path(output.name)
        try:
            output.write(html)
            output.close()
            pending.replace(target)
        finally:
            pending.unlink(missing_ok=True)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_TEMPLATE, help="Template HTML input.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output bundled HTML path.")
    args = parser.parse_args()
    built = build_storefront(args.source, args.output)
    print(f"Built offline storefront bundle: {built} ({built.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
