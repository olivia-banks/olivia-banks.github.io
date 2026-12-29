import hashlib
import json
import shutil
from filecmp import cmp
from html import escape
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote, unquote, urlsplit

from PIL import Image, ImageCms, ImageOps, __version__ as pillow_version

RASTER_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".avif"}
DIRECT_IMAGES = {
    Path("img/favicon.png"): (180, "PNG", {"optimize": True}),
    Path("img/og-image.jpg"): (1200, "JPEG", {"quality": 85, "optimize": True}),
    Path("img/warrant-canary.jpg"): (None, "JPEG", {"quality": 94, "optimize": True}),
}

ARTICLE_SIZES = "auto, (max-width: 56rem) calc(100vw - 2rem), 52rem"
SLIDESHOW_SIZES = "clamp(5.5rem, 27vw, 15rem)"
SRGB = ImageCms.createProfile("sRGB")


def load_pixels(source_bytes):
    with Image.open(BytesIO(source_bytes)) as original:
        oriented = ImageOps.exif_transpose(original)
        has_alpha = "A" in oriented.getbands() or "transparency" in oriented.info
        alpha = oriented.convert("RGBA").getchannel("A") if has_alpha else None
        profile = oriented.info.get("icc_profile")
        if profile:
            color = oriented
            if color.mode not in {"RGB", "CMYK", "L", "LAB"}:
                color = color.convert("L" if color.mode == "LA" else "RGB")

            pixels = ImageCms.profileToProfile(color, BytesIO(profile), SRGB, outputMode="RGB")
        else:
            pixels = oriented.convert("RGB")

        if alpha is not None:
            pixels.putalpha(alpha)

        pixels.info.clear()
        return pixels


def resize(pixels, width):
    if width == pixels.width:
        return pixels

    height = max(1, round(pixels.height * width / pixels.width))
    return pixels.resize((width, height), Image.Resampling.LANCZOS)


def encode(pixels, format_name, options):
    output = BytesIO()
    pixels.save(output, format_name, **options)

    return output.getvalue()


def write_image(output, relative_path, data):
    path = output / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)

    return "/" + quote(relative_path.as_posix())


def write_variant(output, relative_path, width, extension, data):
    digest = hashlib.sha256(data).hexdigest()[:12]
    name = f"{relative_path.name}.{width}w.{digest}.{extension}"
    directory = Path("img/optimized") / relative_path.parent.relative_to("img")

    return write_image(output, directory / name, data)


def build_image(source_bytes, relative_path, output):
    pixels = load_pixels(source_bytes)
    if relative_path in DIRECT_IMAGES:
        limit, format_name, options = DIRECT_IMAGES[relative_path]
        width = min(pixels.width, limit) if limit else pixels.width
        write_image(output, relative_path, encode(resize(pixels, width), format_name, options))

        return None

    is_slide = relative_path.parts[1] == "slide"
    steps = (240, 480, 720) if is_slide else (400, 800, 1200, 1600)
    widths = sorted({min(width, pixels.width) for width in steps})
    lossless = relative_path.suffix.lower() == ".png" or pixels.mode == "RGBA"
    fallback_format, fallback_extension, fallback_options = (
        ("PNG", "png", {"optimize": True})
        if lossless else ("JPEG", "jpg", {"quality": 85, "optimize": True, "progressive": True})
    )

    formats = {"avif": [], "webp": [], "fallback": []}

    for width in widths:
        candidate = resize(pixels, width)
        fallback = encode(candidate, fallback_format, fallback_options)
        url = write_variant(output, relative_path, width, fallback_extension, fallback)
        formats["fallback"].append([url, width])
        webp = encode(candidate, "WEBP", {"quality": 82, "lossless": lossless})
        if not lossless or len(webp) < len(fallback):
            url = write_variant(output, relative_path, width, "webp", webp)
            formats["webp"].append([url, width])

        if not lossless:
            avif = encode(candidate, "AVIF", {"quality": 58, "speed": 6})
            url = write_variant(output, relative_path, width, "avif", avif)
            formats["avif"].append([url, width])

    # Preserve stable URLs used by the published Markdown and direct links.
    if not is_slide:
        extension = relative_path.suffix.lower()
        if extension == ".webp":
            fallback = webp
        elif extension == ".avif":
            fallback = encode(candidate, "AVIF", {"quality": 58, "speed": 6})

        write_image(output, relative_path, fallback)

    return {
        "width": candidate.width,
        "height": candidate.height,
        "formats": formats,
    }


def publish_cached_file(source, destination):
    if destination.is_file() and cmp(source, destination, shallow=False):
        return

    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as staging:
        staged_file = Path(staging) / destination.name
        shutil.copyfile(source, staged_file)
        staged_file.replace(destination)


def read_cache_entry(entry):
    try:
        data = json.loads((entry / "manifest.json").read_text())
    except (FileNotFoundError, ValueError):
        return None

    if not all((entry / file).is_file() for file in data["files"]):
        return None

    return data


def build_images(content, output, cache):
    """Reuse encoded raster assets and return responsive candidates by source URL."""
    manifest = {}
    cache.mkdir(parents=True, exist_ok=True)
    recipe = hashlib.sha256(Path(__file__).read_bytes() + pillow_version.encode()).digest()
    hits = 0
    encoded = 0
    for source in sorted((content / "img").rglob("*")):
        if not source.is_file() or source.suffix.lower() not in RASTER_EXTENSIONS:
            continue

        relative_path = source.relative_to(content)
        fingerprint = hashlib.sha256(recipe + relative_path.as_posix().encode() + b"\0")
        source_bytes = source.read_bytes()
        fingerprint.update(source_bytes)
        entry = cache / fingerprint.hexdigest()

        data = read_cache_entry(entry)
        if data is None:
            with TemporaryDirectory(dir=cache) as staging:
                staging = Path(staging)
                asset = build_image(source_bytes, relative_path, staging)
                files = sorted(
                    path.relative_to(staging).as_posix()
                    for path in staging.rglob("*")
                    if path.is_file()
                )

                data = {"asset": asset, "files": files}
                for file in files:
                    publish_cached_file(staging / file, entry / file)

                metadata = staging / "manifest.json"
                metadata.write_text(json.dumps(data))
                publish_cached_file(metadata, entry / "manifest.json")

            encoded += 1
        else:
            hits += 1

        for file in data["files"]:
            publish_cached_file(entry / file, output / file)

        if data["asset"] is not None:
            manifest["/" + relative_path.as_posix()] = data["asset"]

    print(f"Images: {hits} reused, {encoded} encoded.")
    return manifest


def picture_markup(asset, attrs, sizes):
    def srcset(candidates):
        return ", ".join(f"{url} {width}w" for url, width in candidates)

    formats = asset["formats"]
    sources = [
        f'<source type="image/{format_name}" srcset="{srcset(formats[format_name])}" sizes="{escape(sizes, quote=True)}">'
        for format_name in ("avif", "webp")
        if formats[format_name]
    ]

    attrs = dict(attrs)
    attrs.update(src=formats["fallback"][0][0], srcset=srcset(formats["fallback"]), sizes=sizes)
    attrs.setdefault("width", str(asset["width"]))
    attrs.setdefault("height", str(asset["height"]))
    attributes = " ".join(
        name if value is None else f'{name}="{escape(value, quote=True)}"'
        for name, value in attrs.items()
    )

    return f"<picture>{''.join(sources)}<img {attributes}></picture>"


class ArticleImages(HTMLParser):
    def __init__(self, html, manifest):
        super().__init__(convert_charrefs=False)
        self.manifest = manifest
        self.in_picture = False
        self.replacements = []
        self.line_starts = [0]
        for line in html.splitlines(keepends=True):
            self.line_starts.append(self.line_starts[-1] + len(line))

        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "picture":
            self.in_picture = True

        if tag != "img" or self.in_picture:
            return

        attrs = dict(attrs)
        url = urlsplit(attrs.get("src") or "")
        if url.scheme or url.netloc or "srcset" in attrs:
            return

        asset = self.manifest.get(unquote(url.path))
        if asset is None:
            return

        attrs.setdefault("loading", "lazy")
        attrs.setdefault("decoding", "async")
        line, column = self.getpos()
        start = self.line_starts[line - 1] + column
        end = start + len(self.get_starttag_text())
        self.replacements.append((start, end, picture_markup(asset, attrs, ARTICLE_SIZES)))

    def handle_endtag(self, tag):
        if tag == "picture":
            self.in_picture = False


def render_article_images(html, manifest):
    replacements = ArticleImages(html, manifest).replacements
    for start, end, markup in reversed(replacements):
        html = html[:start] + markup + html[end:]

    return html
