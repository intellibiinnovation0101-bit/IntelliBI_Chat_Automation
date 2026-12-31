"""Attachments: checking what a file really is, scanning it, and storing it. A file that cannot be scanned is never delivered (it is held back).
File contents are never logged; the person's file name is kept only in the database, never as the name on disk."""
from __future__ import annotations

import glob
import hashlib
import io
import os
import re
import shutil
import subprocess
import time
import uuid
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from .errors import ChatError, now

ALLOWED = {   # extension -> (mime, kind of content check)
    "pdf": ("application/pdf", "pdf"), "png": ("image/png", "png"), "jpg": ("image/jpeg", "jpg"), "jpeg": ("image/jpeg", "jpg"), "gif": ("image/gif", "gif"),
    "webp": ("image/webp", "webp"), "txt": ("text/plain", "text"), "csv": ("text/csv", "text"),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "ooxml"),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "ooxml"),
    "pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", "ooxml"),
    "doc": ("application/msword", "ole"), "xls": ("application/vnd.ms-excel", "ole"), "ppt": ("application/vnd.ms-powerpoint", "ole"),
    "zip": ("application/zip", "zip"),
}
RISKY = {"exe", "dll", "bat", "cmd", "com", "scr", "js", "jse", "vbs", "vbe", "ps1", "psm1", "msi", "msp", "jar", "lnk", "hta", "iso", "img", "reg", "wsf", "sh", "apk",
         "docm", "xlsm", "pptm", "dotm", "xltm", "potm", "html", "htm", "svg", "xml", "py", "php", "cpl", "pif", "gadget", "inf", "vb", "ws", "scf", "url"}
ZIP_ENTRIES, ZIP_TOTAL = 1000, 300 * 1024 * 1024


def clean_name(raw: str) -> str:
    n = os.path.basename(str(raw or "").replace("\\", "/")).strip()
    n = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]", "", n)
    n = re.sub(r"\s+", " ", n).strip(" .")
    if len(n) > 120:
        stem, dot, ext = n.rpartition(".")
        n = (stem[:110] + "." + ext[:8]) if dot else n[:120]
    return n


def check_file(name: str, data: bytes) -> Tuple[str, str]:
    """Returns (clean name, mime) or raises ChatError. Judges by the real content, not by what the file claims to be."""
    n = clean_name(name)
    if not n or "." not in n:
        raise ChatError("file-type", "That file has no usable name or type.")
    parts = n.lower().split(".")
    ext = parts[-1]
    if ext not in ALLOWED or any(p in RISKY for p in parts[1:]):
        raise ChatError("file-type", "That type of file cannot be sent in chat.")
    if not data:
        raise ChatError("file-empty", "That file is empty.")
    mime, kind = ALLOWED[ext]
    head = data[:16]
    ok = {"pdf": data[:5] == b"%PDF-", "png": head[:8] == b"\x89PNG\r\n\x1a\n", "jpg": head[:3] == b"\xff\xd8\xff", "gif": head[:6] in (b"GIF87a", b"GIF89a"),
          "webp": head[:4] == b"RIFF" and data[8:12] == b"WEBP", "ole": head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"}.get(kind)
    if kind == "text":
        ok = b"\x00" not in data[:8192]
        try:
            data[:65536].decode("utf-8")
        except UnicodeDecodeError:
            try:
                data[:65536].decode("cp1252")
            except UnicodeDecodeError:
                ok = False
    elif kind == "ole":
        ok = bool(ok) and b"V\x00B\x00A\x00" not in data and b"_VBA_PROJECT" not in data   # a legacy file that carries macros is refused
    elif kind in ("ooxml", "zip"):
        ok = _zip_ok(data, kind)
    if not ok:
        raise ChatError("file-content", "The file does not look like the type its name says, or it carries something that is not allowed (macros, programs).")
    return n, mime


def _zip_ok(data: bytes, kind: str) -> bool:
    if data[:4] != b"PK\x03\x04":
        return False
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
        if len(infos) > ZIP_ENTRIES or sum(i.file_size for i in infos) > ZIP_TOTAL:
            return False
        names = [i.filename.lower() for i in infos]
        for i, nm in zip(infos, names):
            if i.flag_bits & 0x1:                                  # encrypted: cannot be scanned
                return False
            if nm.startswith(("/", "../")) or "/../" in nm or ":" in nm.split("/")[0]:
                return False
            if "vbaproject" in nm or nm.endswith((".exe", ".dll", ".bat", ".cmd", ".scr", ".js", ".vbs", ".ps1", ".msi", ".jar", ".lnk", ".hta", ".docm", ".xlsm", ".pptm")):
                return False
            if i.compress_size and i.file_size / max(i.compress_size, 1) > 200:   # a zip bomb
                return False
        if kind == "ooxml":
            return "[content_types].xml" in names
        return True
    except zipfile.BadZipFile:
        return False


class Scanner:
    """Runs a virus scanner on a file. The result is 'clean', 'threat' or 'error' (cannot be scanned: the file is held back)."""

    def __init__(self, command: Optional[List[str]] = None, ok_codes=(0,), threat_codes=(1, 2), timeout: int = 90):
        self.command = list(command or []) or self.detect()
        self.ok, self.threat, self.timeout = set(ok_codes), set(threat_codes), timeout
        if self.command and not command:                        # auto-detected scanner: use its own result codes
            if "mpcmdrun" in self.command[0].lower():
                self.ok, self.threat = {0}, {2}
            elif "clam" in os.path.basename(self.command[0]).lower():
                self.ok, self.threat = {0}, {1}

    @staticmethod
    def detect() -> List[str]:
        for pat in (r"C:\ProgramData\Microsoft\Windows Defender\Platform\*\MpCmdRun.exe", r"C:\Program Files\Windows Defender\MpCmdRun.exe"):
            hits = sorted(glob.glob(pat))
            if hits:
                return [hits[-1], "-Scan", "-ScanType", "3", "-File", "{file}", "-DisableRemediation"]
        for exe in ("clamdscan", "clamscan"):
            p = shutil.which(exe)
            if p:
                return [p, "--no-summary", "{file}"]
        return []

    @property
    def available(self) -> bool:
        return bool(self.command)

    def scan(self, path: str) -> str:
        if not self.command:
            return "error"
        try:
            r = subprocess.run([a.replace("{file}", path) for a in self.command], capture_output=True, timeout=self.timeout, stdin=subprocess.DEVNULL)
        except Exception:
            return "error"
        if r.returncode in self.ok:
            return "clean"
        if r.returncode in self.threat:
            return "threat"
        return "error"


class FilesMixin:
    """Mixed into ChatService. Needs: self.s (store), self.files_dir, self.scanner, self.file_max, self.audit, self.is_member, self.can_post."""

    def init_files(self, files_dir: str, scanner: Scanner, file_max_mb: int, enabled: bool) -> None:
        self.files_dir, self.scanner, self.file_max, self.attach_on = files_dir, scanner, int(file_max_mb) * 1024 * 1024, enabled
        os.makedirs(os.path.join(files_dir, "tmp"), exist_ok=True)

    def file_path(self, fid: str) -> str:
        return os.path.join(self.files_dir, fid[:2], fid)

    def save_upload(self, me: str, conv: str, name: str, data: bytes) -> Dict[str, Any]:
        """Check, scan and store an upload. Raises ChatError with a plain reason when the file is refused or held back."""
        if not self.attach_on:
            raise ChatError("files-off", "Sending files is switched off.")
        if not self.is_member(conv, me) or not self.eligible(me):
            raise ChatError("no-conv", "This conversation is not available.")
        if self.kind_of(conv) != "dm" and not self.can_post(conv, me):
            raise ChatError("read-only", "You cannot post here.")
        if len(data) > self.file_max:
            raise ChatError("file-big", f"Files can be at most {self.file_max // 1048576} MB.")
        n, mime = check_file(name, data)
        fid = uuid.uuid4().hex
        tmp = os.path.join(self.files_dir, "tmp", fid)
        with open(tmp, "wb") as f:
            f.write(data)
        try:
            res = self.scanner.scan(os.path.abspath(tmp))
        except Exception:
            res = "error"
        if res != "clean":
            try:
                os.remove(tmp)
            except OSError:
                pass
            self.audit(me, "file.threat" if res == "threat" else "file.held", conv, f"{len(data)} bytes")
            if res == "threat":
                raise ChatError("file-threat", "The virus scan rejected this file, so it was not sent.")
            raise ChatError("file-held", "This file could not be scanned right now, so it was held back and not sent. Try again later.")
        os.makedirs(os.path.dirname(self.file_path(fid)), exist_ok=True)
        os.replace(tmp, self.file_path(fid))
        h = hashlib.sha256(data).hexdigest()
        self.s.x("INSERT INTO file(id,conv,uploader,name,mime,size,sha256,ts,scan) VALUES(?,?,?,?,?,?,?,?,?)", (fid, conv, me, n, mime, len(data), h, now(), "clean"))
        self.audit(me, "file.upload", conv, f"{len(data)} bytes")
        return {"id": fid, "name": n, "size": len(data), "mime": mime}

    def file_meta(self, fid: str) -> Optional[Dict[str, Any]]:
        r = self.s.one("SELECT id,name,size,mime FROM file WHERE id=?", (fid,))
        return dict(r) if r else None

    def file_for_download(self, me: str, fid: str) -> Optional[Tuple[Dict[str, Any], str]]:
        """The stored file, only for someone who may see the conversation and only while the message still exists (deleted messages stay in protected storage)."""
        r = self.s.one("SELECT f.*, m.del_ts, m.seq FROM file f JOIN msg m ON m.id=f.msg_id WHERE f.id=?", (fid,))
        if not r or r["del_ts"] or not self.is_member(r["conv"], me) or r["seq"] <= self._from(me, r["conv"]):
            return None
        p = self.file_path(fid)
        return (dict(r), p) if os.path.exists(p) else None

    def purge_files(self, cutoff: int) -> Dict[str, int]:
        """Files older than the retention period, and uploads never attached to a message (older than a day)."""
        gone = 0
        for r in self.s.q("SELECT id FROM file WHERE ts<? OR (msg_id=0 AND ts<?)", (cutoff, now() - 86400)):
            try:
                os.remove(self.file_path(r["id"]))
            except OSError:
                pass
            self.s.x("DELETE FROM file WHERE id=?", (r["id"],))
            gone += 1
        return {"files": gone}
