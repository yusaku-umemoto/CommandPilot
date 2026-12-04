"""安全な zip の読み取り（Office の箱）。項目の数・展開後の大きさ・暗号化・危ない名前・マクロを先に確かめる。"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile

from .errors import AttachmentError
from .limits import Limits

_DRIVE = re.compile(r"^[A-Za-z]:")
_MACRO_NAMES = ("vbaproject", "vbadata", "macrosheet")
_MACRO_TYPES = (b"macroEnabled", b"vbaProject")


def _bad_name(name: str) -> bool:
    return name.startswith("/") or "\\" in name or "\x00" in name or bool(_DRIVE.match(name)) or ".." in name.split("/")


class SafeZip:
    """検査済みの zip。読み出しは、実際に展開した大きさを数えながら上限で止める。"""

    def __init__(self, data: bytes, limits: Limits) -> None:
        self._limits = limits
        try:
            self._zip = zipfile.ZipFile(io.BytesIO(data))
            infos = self._zip.infolist()
        except (zipfile.BadZipFile, OSError, ValueError, EOFError, NotImplementedError) as exc:
            raise AttachmentError("broken_file", {"reason": "zip"}) from exc
        if len(infos) > limits.zip_max_entries:
            raise AttachmentError("zip_too_many_entries", {"entries": len(infos), "limit": limits.zip_max_entries})
        declared_total = 0
        self._infos: dict[str, zipfile.ZipInfo] = {}
        for info in infos:
            name = info.filename
            if _bad_name(name):
                raise AttachmentError("zip_bad_path")
            if info.flag_bits & 0x1:
                raise AttachmentError("encrypted")
            if info.file_size > limits.zip_max_entry_bytes:
                raise AttachmentError("zip_too_large", {"reason": "entry"})
            declared_total += info.file_size
            if declared_total > limits.zip_max_total_bytes:
                raise AttachmentError("zip_too_large", {"reason": "total"})
            lowered = name.lower()
            if any(mark in lowered for mark in _MACRO_NAMES):
                raise AttachmentError("macro")
            if not name.endswith("/"):
                self._infos[name] = info
        self._read_total = 0
        self._cache: dict[str, bytes] = {}

    @property
    def names(self) -> frozenset[str]:
        return frozenset(self._infos)

    def has(self, name: str) -> bool:
        return name in self._infos

    def read(self, name: str) -> bytes:
        """項目を読む。実際の展開が 1 項目・合計の上限を超えたら zip_too_large。"""
        cached = self._cache.get(name)
        if cached is not None:
            return cached
        info = self._infos.get(name)
        if info is None:
            raise AttachmentError("broken_file", {"reason": "missing_part"})
        limit = self._limits.zip_max_entry_bytes
        try:
            with self._zip.open(info) as handle:
                data = handle.read(limit + 1)
        except (zipfile.BadZipFile, OSError, ValueError, EOFError, NotImplementedError, RuntimeError) as exc:
            if isinstance(exc, RuntimeError) and "encrypt" in str(exc).lower():
                raise AttachmentError("encrypted") from exc
            raise AttachmentError("broken_file", {"reason": "zip_entry"}) from exc
        if len(data) > limit:
            raise AttachmentError("zip_too_large", {"reason": "entry"})
        self._read_total += len(data)
        if self._read_total > self._limits.zip_max_total_bytes:
            raise AttachmentError("zip_too_large", {"reason": "total"})
        self._cache[name] = data
        return data

    def resolve(self, source_part: str, target: str) -> str | None:
        """関係の表の Target を、zip の中の項目の名前にする。zip の外を指す物・無い物は None。"""
        if "\\" in target or "\x00" in target or _DRIVE.match(target):
            return None
        if target.startswith("/"):
            joined = target[1:]
        else:
            joined = posixpath.join(posixpath.dirname(source_part), target)
        parts: list[str] = []
        for piece in joined.split("/"):
            if piece in ("", "."):
                continue
            if piece == "..":
                if not parts:
                    return None
                parts.pop()
            else:
                parts.append(piece)
        name = "/".join(parts)
        return name if name in self._infos else None

    def check_macro_types(self) -> None:
        """内容の種類の表にマクロ付きの印があれば macro。"""
        if self.has("[Content_Types].xml"):
            content_types = self.read("[Content_Types].xml")
            if any(mark in content_types for mark in _MACRO_TYPES):
                raise AttachmentError("macro")

    def close(self) -> None:
        self._zip.close()
