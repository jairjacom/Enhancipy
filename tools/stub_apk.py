"""A minimal APK built at run time, for the tracker's smoke test.

It holds only a binary AndroidManifest.xml (package, version, a <uses-sdk> element and a
<application> element) and no code, so no real app, and nothing copyrighted, is stored in
the repository. The Reseam engine opens it and applies manifest-only patches to it.
"""

from __future__ import annotations

import struct
import zipfile
from pathlib import Path

RES_XML, RES_STRING_POOL, RES_XML_RESOURCE_MAP = 0x0003, 0x0001, 0x0180
START_NS, END_NS, START_EL, END_EL = 0x0100, 0x0101, 0x0102, 0x0103
ANDROID_NS = "http://schemas.android.com/apk/res/android"
TYPE_STRING, TYPE_INT = 0x03, 0x10

# Resource ids of the android: attributes used below (the string pool lists their names first).
_ATTR_IDS = {
    "minSdkVersion": 0x0101020C,
    "targetSdkVersion": 0x01010270,
    "versionCode": 0x0101021B,
    "versionName": 0x0101021C,
    "compileSdkVersion": 0x01010572,
}


def _string_pool(strings: list[str]) -> bytes:
    data, offsets = b"", []
    for s in strings:
        offsets.append(len(data))
        data += struct.pack("<H", len(s)) + s.encode("utf-16-le") + b"\0\0"
    data += b"\0" * (-len(data) % 4)
    header = 28
    start = header + 4 * len(strings)
    head = struct.pack("<HHIIIIII", RES_STRING_POOL, header, start + len(data), len(strings), 0, 0, start, 0)
    return head + b"".join(struct.pack("<I", o) for o in offsets) + data


def _attr(ns: int, name: int, raw: int, kind: int, value: int) -> bytes:
    return struct.pack("<iiiHBBi", ns, name, raw, 8, 0, kind, value)


def _node(kind: int, body: bytes) -> bytes:
    return struct.pack("<HHIii", kind, 16, 16 + len(body), 1, -1) + body


def _element(name: int, attrs: list[bytes]) -> bytes:
    return _node(START_EL, struct.pack("<iiHHHHHH", -1, name, 20, 20, len(attrs), 0, 0, 0) + b"".join(attrs))


def build_manifest(package: str = "com.example.stub", version_code: int = 1, version_name: str = "1.0") -> bytes:
    """The binary XML of a manifest with a ``uses-sdk`` element (min 24, target and compile 34)."""
    strings = [*_ATTR_IDS, "android", ANDROID_NS, "manifest", "package", package, version_name, "application", "uses-sdk"]
    s = {text: i for i, text in enumerate(strings)}
    ns = s[ANDROID_NS]
    resource_map = struct.pack("<HHI", RES_XML_RESOURCE_MAP, 8, 8 + 4 * len(_ATTR_IDS)) + b"".join(
        struct.pack("<I", rid) for rid in _ATTR_IDS.values()
    )
    body = _node(START_NS, struct.pack("<ii", s["android"], ns))
    body += _element(s["manifest"], [
        _attr(-1, s["package"], s[package], TYPE_STRING, s[package]),
        _attr(ns, s["versionCode"], -1, TYPE_INT, version_code),
        _attr(ns, s["versionName"], s[version_name], TYPE_STRING, s[version_name]),
        _attr(ns, s["compileSdkVersion"], -1, TYPE_INT, 34),
    ])
    body += _element(s["uses-sdk"], [
        _attr(ns, s["minSdkVersion"], -1, TYPE_INT, 24),
        _attr(ns, s["targetSdkVersion"], -1, TYPE_INT, 34),
    ])
    body += _node(END_EL, struct.pack("<ii", -1, s["uses-sdk"]))
    body += _element(s["application"], [])
    body += _node(END_EL, struct.pack("<ii", -1, s["application"]))
    body += _node(END_EL, struct.pack("<ii", -1, s["manifest"]))
    body += _node(END_NS, struct.pack("<ii", s["android"], ns))
    chunks = _string_pool(strings) + resource_map + body
    return struct.pack("<HHI", RES_XML, 8, 8 + len(chunks)) + chunks


def write_stub_apk(path: Path, **manifest_args) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("AndroidManifest.xml", build_manifest(**manifest_args))
    return path
