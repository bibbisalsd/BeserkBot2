import base64
import datetime
import hashlib
import hmac
import importlib
import importlib.abc
import importlib.util
import json
import marshal
import os
import platform
import pathlib
import socket
import sys
import urllib.error
import urllib.request
import uuid
import zlib
from types import ModuleType
from typing import Any

_MAGIC = b"BXK1"
_PLUGIN_ROOT = pathlib.Path(__file__).resolve().parent
_PAYLOAD_ROOT = _PLUGIN_ROOT / "brainxark_payload"
_MANIFEST_PATH = _PAYLOAD_ROOT / "manifest.json"
_KEY_PARTS = ('4pUafB2Zxj4', '-Cb0DqW0Zjx', 'kw8jpA_VDR5', '8mWcTH-axA=',)
_KEY = base64.urlsafe_b64decode("".join(_KEY_PARTS).encode("ascii"))
_RUNTIME_LOG = _PLUGIN_ROOT / "brainxark_loader_runtime.log"
_LICENSE_CACHE_PATH = _PLUGIN_ROOT / "brainxark_license_cache.json"
_LICENSE_FILE_PATH = _PLUGIN_ROOT / "brainxark_license.json"

_LICENSE_KEY_ENV = "BRAINXARK_LICENSE_KEY"
_LICENSE_ENDPOINT_ENV = "BRAINXARK_LICENSE_ENDPOINT"
_LICENSE_TIMEOUT_ENV = "BRAINXARK_LICENSE_TIMEOUT_SEC"
_LICENSE_OFFLINE_GRACE_ENV = "BRAINXARK_LICENSE_OFFLINE_GRACE_SEC"
_LICENSE_MACHINE_TAG_ENV = "BRAINXARK_LICENSE_MACHINE_TAG"

_DEFAULT_LICENSE_ENDPOINT = "https://brainxark-site.vercel.app/api/v1/validate"
_DEFAULT_LICENSE_TIMEOUT_SEC = 4.0
_DEFAULT_LICENSE_OFFLINE_GRACE_SEC = 24 * 3600
_LICENSE_CLIENT_VERSION = "brainxark-license-client/1.0"
_LICENSE_PRODUCT = "plugin_BrainXArk"


def _log_loader_event(status: str, detail: str = "") -> None:
    try:
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{timestamp}] status={status} exe={sys.executable} detail={detail}\n"
        with _RUNTIME_LOG.open("a", encoding="utf-8") as handle:
            handle.write(line)
    except Exception:
        pass


class _LicenseError(RuntimeError):
    pass


class _LicenseNetworkError(_LicenseError):
    pass


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _parse_datetime(value: str) -> datetime.datetime:
    cleaned = value.strip()
    if cleaned.endswith("Z"):
        cleaned = f"{cleaned[:-1]}+00:00"
    parsed = datetime.datetime.fromisoformat(cleaned)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed.astimezone(datetime.timezone.utc)


def _license_key_hash(license_key: str) -> str:
    return hashlib.sha256(license_key.encode("utf-8")).hexdigest()


def _load_json_file(path: pathlib.Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _save_json_file(path: pathlib.Path, data: dict[str, Any]) -> None:
    try:
        path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    except Exception:
        pass


def _clear_license_cache() -> None:
    try:
        _LICENSE_CACHE_PATH.unlink(missing_ok=True)
    except Exception:
        pass


def _read_license_key() -> str:
    key = os.getenv(_LICENSE_KEY_ENV, "").strip()
    if key:
        return key

    if _LICENSE_FILE_PATH.is_file():
        raw = _LICENSE_FILE_PATH.read_text(encoding="utf-8").strip()
        if not raw:
            raise _LicenseError(
                f"License file {_LICENSE_FILE_PATH.name} exists but is empty."
            )
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = None

        if isinstance(parsed, dict):
            key = str(parsed.get("license_key", "")).strip()
            if key:
                return key
            raise _LicenseError(
                f"License file {_LICENSE_FILE_PATH.name} does not include a non-empty 'license_key'."
            )

        return raw.splitlines()[0].strip()

    raise _LicenseError(
        "Missing BrainXArk license key. Set BRAINXARK_LICENSE_KEY or create brainxark_license.json."
    )


def _machine_fingerprint() -> str:
    machine_tag = os.getenv(_LICENSE_MACHINE_TAG_ENV, "").strip()
    if machine_tag:
        identity = f"tag:{machine_tag}"
    else:
        identity = json.dumps(
            {
                "hostname": socket.gethostname(),
                "machine": platform.machine(),
                "node": uuid.getnode(),
                "platform": platform.platform(),
                "release": platform.release(),
                "system": platform.system(),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _cache_is_usable(
    cached: dict[str, Any] | None,
    key_hash: str,
    machine_id: str,
    now: datetime.datetime,
) -> bool:
    if not cached:
        return False
    if not bool(cached.get("active")):
        return False
    if cached.get("license_key_hash") != key_hash:
        return False
    if cached.get("machine_id") != machine_id:
        return False

    try:
        validated_at = _parse_datetime(str(cached["validated_at"]))
        expires_at = _parse_datetime(str(cached["expires_at"]))
    except Exception:
        return False

    grace_sec = _env_int(_LICENSE_OFFLINE_GRACE_ENV, _DEFAULT_LICENSE_OFFLINE_GRACE_SEC)
    try:
        grace_sec = int(cached.get("offline_grace_sec", grace_sec))
    except Exception:
        pass
    grace_sec = max(300, grace_sec)

    if now > expires_at:
        return False
    if (now - validated_at).total_seconds() > grace_sec:
        return False
    return True


def _validate_license_online(license_key: str, machine_id: str) -> dict[str, Any]:
    endpoint = os.getenv(_LICENSE_ENDPOINT_ENV, _DEFAULT_LICENSE_ENDPOINT).strip()
    if not endpoint:
        raise _LicenseError("BRAINXARK_LICENSE_ENDPOINT is empty.")

    timeout_sec = _env_float(_LICENSE_TIMEOUT_ENV, _DEFAULT_LICENSE_TIMEOUT_SEC)
    timeout_sec = max(1.0, timeout_sec)

    payload = {
        "license_key": license_key,
        "machine_id": machine_id,
        "plugin": _LICENSE_PRODUCT,
        "client_version": _LICENSE_CLIENT_VERSION,
    }
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    request = urllib.request.Request(
        endpoint,
        data=body,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": _LICENSE_CLIENT_VERSION,
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout_sec) as response:
            status = int(getattr(response, "status", 200))
            response_body = response.read()
    except urllib.error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace").strip()
        if 500 <= exc.code < 600:
            raise _LicenseNetworkError(
                f"License server temporary error ({exc.code})."
            ) from exc
        raise _LicenseError(
            f"License rejected by server ({exc.code}). {details[:200]}"
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise _LicenseNetworkError(f"Could not contact license server: {exc}") from exc

    if status < 200 or status >= 300:
        raise _LicenseNetworkError(f"Unexpected license server response status: {status}")

    try:
        result = json.loads(response_body.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise _LicenseError("License server returned invalid JSON.") from exc
    if not isinstance(result, dict):
        raise _LicenseError("License server response must be a JSON object.")

    if not bool(result.get("active")):
        message = str(result.get("message") or "License is inactive.")
        raise _LicenseError(message)

    expires_at_raw = result.get("expires_at")
    if not isinstance(expires_at_raw, str) or not expires_at_raw.strip():
        raise _LicenseError("License server response missing 'expires_at'.")

    expires_at = _parse_datetime(expires_at_raw)
    now = _utc_now()
    if expires_at <= now:
        raise _LicenseError(f"License expired at {expires_at.isoformat()}.")

    grace_sec = _env_int(_LICENSE_OFFLINE_GRACE_ENV, _DEFAULT_LICENSE_OFFLINE_GRACE_SEC)
    try:
        grace_sec = int(result.get("offline_grace_sec", grace_sec))
    except Exception:
        pass
    grace_sec = max(300, grace_sec)

    return {
        "active": True,
        "expires_at": expires_at.isoformat(),
        "validated_at": now.isoformat(),
        "offline_grace_sec": grace_sec,
        "license_key_hash": _license_key_hash(license_key),
        "machine_id": machine_id,
        "endpoint": endpoint,
    }


def _enforce_license() -> None:
    license_key = _read_license_key()
    machine_id = _machine_fingerprint()
    key_hash = _license_key_hash(license_key)
    now = _utc_now()

    try:
        validated = _validate_license_online(license_key, machine_id)
    except _LicenseNetworkError as network_error:
        cached = _load_json_file(_LICENSE_CACHE_PATH)
        if _cache_is_usable(cached, key_hash, machine_id, now):
            _log_loader_event("license_cache_ok", str(network_error))
            return
        _log_loader_event("license_network_failed", str(network_error))
        raise _LicenseError(
            "Could not reach the license server and no valid offline license cache is available."
        ) from network_error
    except _LicenseError as license_error:
        _clear_license_cache()
        _log_loader_event("license_denied", str(license_error))
        raise

    _save_json_file(_LICENSE_CACHE_PATH, validated)
    _log_loader_event("license_online_ok", f"expires_at={validated['expires_at']}")


def _keystream(length: int, key: bytes, nonce: bytes) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        digest = hashlib.sha256(key + nonce + counter.to_bytes(8, "big")).digest()
        out.extend(digest)
        counter += 1
    return bytes(out[:length])


def _decrypt_payload(payload_path: pathlib.Path) -> Any:
    raw = payload_path.read_bytes()
    if len(raw) < 52 or raw[:4] != _MAGIC:
        raise RuntimeError(f"Invalid payload format: {payload_path.name}")
    nonce = raw[4:20]
    mac = raw[20:52]
    cipher = raw[52:]
    expect_mac = hmac.new(_KEY, nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expect_mac):
        raise RuntimeError(f"Payload MAC check failed: {payload_path.name}")
    stream = _keystream(len(cipher), _KEY, nonce)
    plain = bytes(a ^ b for a, b in zip(cipher, stream))
    return marshal.loads(zlib.decompress(plain))


class _EncryptedLoader(importlib.abc.Loader):
    def __init__(self, fullname: str, payload_path: pathlib.Path, is_package: bool) -> None:
        self.fullname = fullname
        self.payload_path = payload_path
        self.is_package = is_package

    def create_module(self, spec):
        return None

    def exec_module(self, module) -> None:
        code = _decrypt_payload(self.payload_path)
        module.__file__ = str(self.payload_path)
        module.__loader__ = self
        if self.is_package:
            module.__package__ = self.fullname
            module.__path__ = [str(self.payload_path.parent)]
        else:
            module.__package__ = self.fullname.rpartition(".")[0]
        exec(code, module.__dict__)


class _EncryptedFinder(importlib.abc.MetaPathFinder):
    def __init__(self, payload_root: pathlib.Path, manifest: dict[str, dict[str, Any]]) -> None:
        self.payload_root = payload_root
        self.manifest = manifest

    def find_spec(self, fullname, path=None, target=None):
        entry = self.manifest.get(fullname)
        if not entry:
            return None
        is_package = bool(entry.get("is_package", False))
        payload_path = self.payload_root / str(entry["file"])
        loader = _EncryptedLoader(fullname, payload_path, is_package)
        return importlib.util.spec_from_loader(
            fullname,
            loader,
            origin=str(payload_path),
            is_package=is_package,
        )


def _install_encrypted_finder() -> None:
    if not _MANIFEST_PATH.is_file():
        raise RuntimeError(f"Manifest not found: {_MANIFEST_PATH}")
    manifest = json.loads(_MANIFEST_PATH.read_text(encoding="utf-8"))
    for finder in sys.meta_path:
        if isinstance(finder, _EncryptedFinder) and finder.payload_root == _PAYLOAD_ROOT:
            return
    sys.meta_path.insert(0, _EncryptedFinder(_PAYLOAD_ROOT, manifest))


_module: ModuleType
try:
    _enforce_license()
    _install_encrypted_finder()
    _module = importlib.import_module("brainxark.brainxark_core")
    _log_loader_event("import_ok", "brainxark.brainxark_core")
except Exception as package_import_error:
    _log_loader_event("import_failed", repr(package_import_error))
    raise

plugin_BrainXArk: Any = getattr(_module, "plugin_BrainXArk")
_log_loader_event("export_ok", "plugin_BrainXArk")

__all__ = ["plugin_BrainXArk"]
