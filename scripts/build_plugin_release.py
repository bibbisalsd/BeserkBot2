import ast
import base64
import hashlib
import hmac
import json
import marshal
import secrets
import shutil
import zipfile
import zlib
from pathlib import Path
from typing import Any

MAGIC = b"BXK1"

ROOT = Path(__file__).resolve().parent.parent
SOURCE_ROOT = ROOT / "plugin-source" / "brainxark"
LOADER_PATH = ROOT / "plugin-source" / "plugin_brainxark.py"
BUILD_ROOT = ROOT / "build" / "brainxark_release"
PAYLOAD_ROOT = BUILD_ROOT / "brainxark_payload"
RELEASES_ROOT = ROOT / "assets" / "releases"
ZIP_PATH = RELEASES_ROOT / "brainxark_v015.zip"


def _load_key_from_loader() -> bytes:
    module = ast.parse(LOADER_PATH.read_text(encoding="utf-8"))
    for node in module.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "_KEY_PARTS":
                    if not isinstance(node.value, ast.Tuple):
                        raise RuntimeError("Expected _KEY_PARTS tuple in loader.")
                    parts: list[str] = []
                    for element in node.value.elts:
                        if not isinstance(element, ast.Constant) or not isinstance(
                            element.value, str
                        ):
                            raise RuntimeError("Unexpected _KEY_PARTS element type.")
                        parts.append(element.value)
                    return base64.urlsafe_b64decode("".join(parts).encode("ascii"))
    raise RuntimeError("Could not locate _KEY_PARTS in loader.")


def _keystream(length: int, key: bytes, nonce: bytes) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        digest = hashlib.sha256(key + nonce + counter.to_bytes(8, "big")).digest()
        out.extend(digest)
        counter += 1
    return bytes(out[:length])


def _encrypt_code_object(code_obj: Any, key: bytes) -> bytes:
    compressed = zlib.compress(marshal.dumps(code_obj), 9)
    nonce = secrets.token_bytes(16)
    stream = _keystream(len(compressed), key, nonce)
    cipher = bytes(a ^ b for a, b in zip(compressed, stream))
    mac = hmac.new(key, nonce + cipher, hashlib.sha256).digest()
    return MAGIC + nonce + mac + cipher


def _write_readme(path: Path) -> None:
    path.write_text(
        "\n".join(
            [
                "# BrainXArk v0.15",
                "",
                "Licensed plugin package for CarbonBot 2.3.5.",
                "",
                "## Install",
                "1. Extract this zip.",
                "2. Copy plugin_brainxark.py and brainxark_payload/ into CarbonBot/2.3.5/plugins/.",
                "3. Add your key with BRAINXARK_LICENSE_KEY or brainxark_license.json:",
                "",
                "{",
                '  "license_key": "BXA-XXXXXX-XXXXXX-XXXXXX"',
                "}",
                "",
                "4. Launch CarbonBot.",
                "",
                "## License Endpoint",
                "Default endpoint in plugin loader:",
                "https://brainxark-site.vercel.app/api/v1/validate",
                "",
                "You can override with BRAINXARK_LICENSE_ENDPOINT.",
            ]
        ),
        encoding="utf-8",
    )


def build() -> None:
    if not SOURCE_ROOT.is_dir():
        raise RuntimeError(f"Source root missing: {SOURCE_ROOT}")
    if not LOADER_PATH.is_file():
        raise RuntimeError(f"Loader missing: {LOADER_PATH}")

    key = _load_key_from_loader()
    if BUILD_ROOT.exists():
        shutil.rmtree(BUILD_ROOT)
    PAYLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    RELEASES_ROOT.mkdir(parents=True, exist_ok=True)

    manifest: dict[str, dict[str, Any]] = {}

    source_files = sorted(SOURCE_ROOT.glob("*.py"))
    if not source_files:
        raise RuntimeError("No plugin source files found.")

    for source in source_files:
        module_name = source.stem
        source_text = source.read_text(encoding="utf-8")

        if module_name == "__init__":
            output_name = "brainxark.bxk"
            full_name = "brainxark"
            is_package = True
        else:
            output_name = f"brainxark__{module_name}.bxk"
            full_name = f"brainxark.{module_name}"
            is_package = False

        code_obj = compile(source_text, f"brainxark\\{source.name}", "exec")
        encrypted = _encrypt_code_object(code_obj, key)
        (PAYLOAD_ROOT / output_name).write_bytes(encrypted)
        manifest[full_name] = {"file": output_name, "is_package": is_package}

    (PAYLOAD_ROOT / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True),
        encoding="utf-8",
    )

    shutil.copy2(LOADER_PATH, BUILD_ROOT / "plugin_brainxark.py")
    _write_readme(BUILD_ROOT / "README.md")

    with zipfile.ZipFile(ZIP_PATH, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(BUILD_ROOT / "README.md", "README.md")
        archive.write(BUILD_ROOT / "plugin_brainxark.py", "plugin_brainxark.py")
        for payload_file in sorted(PAYLOAD_ROOT.rglob("*")):
            if payload_file.is_file():
                relative = payload_file.relative_to(BUILD_ROOT).as_posix()
                archive.write(payload_file, relative)

    print(f"Built release zip: {ZIP_PATH}")


if __name__ == "__main__":
    build()
