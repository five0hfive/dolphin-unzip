#!/usr/bin/env python3
"""Extract a ZIP to a unique sibling folder, rejecting unsafe entries."""
import copy
import ctypes
import errno
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile

DECOMPRESSION_ERRORS = (EOFError, zipfile.BadZipFile)
try:
    import lzma
except ImportError:
    pass
else:
    DECOMPRESSION_ERRORS += (lzma.LZMAError,)
try:
    import zlib
except ImportError:
    pass
else:
    DECOMPRESSION_ERRORS += (zlib.error,)
try:
    from compression.zstd import ZstdError
except ImportError:
    pass
else:
    DECOMPRESSION_ERRORS += (ZstdError,)


def plan(archive):
    seen={}
    out=[]
    infos=archive.infolist()
    if len(infos)>100_000:
        raise ValueError("This ZIP contains too many entries for this shortcut.")
    for item in infos:
        raw=item.orig_filename
        if not raw or any(c in raw for c in ("\x00","\\",":")) or raw.startswith("/"):
            raise ValueError("ZIP contains an unsafe filename. Nothing was extracted.")
        path=PurePosixPath(raw)
        parts=path.parts
        if (not parts or any(p in (".","..") or p.endswith((" ",".")) or
                len(os.fsencode(p))>255 or any(ord(c)<32 for c in p) for p in parts)):
            raise ValueError("ZIP contains an unsafe path. Nothing was extracted.")
        mode=stat.S_IFMT(item.external_attr>>16)
        if mode not in (0,stat.S_IFREG,stat.S_IFDIR) or (item.flag_bits&1):
            raise ValueError("ZIP contains links, special files, or encrypted entries. Nothing was extracted.")
        is_dir=item.is_dir() or mode==stat.S_IFDIR
        if is_dir and item.file_size:
            raise ValueError("ZIP contains data in a directory entry. Nothing was extracted.")
        for n in range(1,len(parts)+1):
            target=parts[:n]
            key=tuple(p.casefold() for p in target)
            leaf=n==len(parts)
            kind=is_dir if leaf else True
            old=seen.get(key)
            if old and (old[0]!=target or old[1]!=kind or (leaf and old[2] and not kind)):
                raise ValueError("ZIP contains conflicting filenames. Nothing was extracted.")
            seen[key]=(target,kind,leaf or (old and old[2]))
        out.append((item,parts,is_dir))
    if not out:
        raise ValueError("This ZIP is empty.")
    return out


def validate_local_header(source, item):
    """Reject conflicting local-header/central-directory metadata."""
    source.seek(item.header_offset)
    header = source.read(30)
    if len(header) != 30:
        raise ValueError("ZIP contains inconsistent entry metadata. Nothing was extracted.")
    sig, _, flags, method, _, _, crc, packed, unpacked, name_len, extra_len = struct.unpack(
        "<4s5H3I2H", header
    )
    def invalid():
        raise ValueError("ZIP contains inconsistent entry metadata. Nothing was extracted.")
    if sig != b"PK\x03\x04" or method != item.compress_type or (flags ^ item.flag_bits) & 0x49:
        invalid()

    # With a data descriptor, CRC and sizes are stored after the compressed data.
    # Allow either descriptor width, with or without the optional signature.
    if flags & 8:
        source.seek(item.header_offset + 30 + name_len + extra_len + item.compress_size)
        descriptor = source.read(24)
        offsets = (0, 4) if descriptor.startswith(b"PK\x07\x08") else (0,)
        values = (item.CRC, item.compress_size, item.file_size)
        for offset in offsets:
            for fmt in ("<III", "<IQQ"):
                if len(descriptor) - offset >= struct.calcsize(fmt):
                    if struct.unpack_from(fmt, descriptor, offset) == values:
                        return
        invalid()

    # Local ZIP64 sizes are stored in the ZIP64 extra field, in sentinel order.
    if packed == 0xFFFFFFFF or unpacked == 0xFFFFFFFF:
        source.seek(item.header_offset + 30 + name_len)
        extra = source.read(extra_len)
        offset = 0
        while offset + 4 <= len(extra):
            tag, length = struct.unpack_from("<HH", extra, offset)
            offset += 4
            if offset + length > len(extra):
                invalid()
            if tag == 1:
                data = extra[offset:offset + length]
                index = 0
                if unpacked == 0xFFFFFFFF:
                    if len(data) < index + 8:
                        invalid()
                    unpacked = struct.unpack_from("<Q", data, index)[0]
                    index += 8
                if packed == 0xFFFFFFFF:
                    if len(data) < index + 8:
                        invalid()
                    packed = struct.unpack_from("<Q", data, index)[0]
                break
            offset += length
    if (crc, packed, unpacked) != (item.CRC, item.compress_size, item.file_size):
        invalid()


def checked_member(archive, item):
    # ZipExtFile normally stops at the declared uncompressed size, potentially
    # discarding hidden data without detecting the overrun. Request one extra
    # byte while retaining the original CRC, then enforce the original size.
    probe = copy.copy(item)
    probe.file_size += 1
    return archive.open(probe)


def publish_noreplace(source,target):
    # Atomic rename on Linux without replacing an existing destination.
    libc=ctypes.CDLL(None,use_errno=True)
    rename=getattr(libc,"renameat2",None)
    if rename is not None:
        rename.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
        rename.restype=ctypes.c_int
        if not rename(-100,os.fsencode(source),-100,os.fsencode(target),1):
            return
        err=ctypes.get_errno()
        if err not in (errno.EINVAL, errno.EOPNOTSUPP, errno.ENOSYS):
            raise OSError(err,os.strerror(err),str(target))

    # Some libc/runtime and filesystem combinations lack renameat2 support.
    # Reserve a fresh directory, then move in only the verified entries.
    target.mkdir(mode=0o700)
    ident=target.stat()
    moved=[]
    try:
        for child in source.iterdir():
            child.rename(target/child.name)
            moved.append(child.name)
    except BaseException as error:
        try:
            current=target.lstat()
            if (current.st_dev,current.st_ino)==(ident.st_dev,ident.st_ino):
                for name in reversed(moved):
                    (target/name).rename(source/name)
                target.rmdir()
        except OSError:
            pass
        if isinstance(error, FileExistsError):
            # The root was already reserved; this is a move failure inside it,
            # not a reason to retry with another output name.
            raise OSError("Could not publish the extracted files.") from error
        raise


def output_name(parent, stem, suffix):
    """Fit the full name in this filesystem's byte limit."""
    try:
        limit = os.pathconf(parent, "PC_NAME_MAX")
    except (OSError, ValueError):
        limit = 255
    if limit <= 0:
        limit = 255
    available = limit - len(os.fsencode(suffix))
    if available < 1:
        raise OSError("The destination filename limit is too small.")
    # Truncate at a Python character boundary, including UTF-8/surrogateescape.
    while stem and len(os.fsencode(stem)) > available:
        stem = stem[:-1]
    if not stem or stem + suffix in (".", ".."):
        stem = "file"[:available]
    return stem + suffix


def unpack(source):
    source=Path(os.path.abspath(source))
    if not stat.S_ISREG(source.stat().st_mode):
        raise ValueError("Select one local ZIP file.")
    parent=source.parent
    stem=source.stem.rstrip() or "Unzipped"
    with source.open("rb") as source_file, zipfile.ZipFile(source_file) as archive:
        files=plan(archive)
        for item, _, _ in files:
            validate_local_header(source_file, item)
        total=sum(i.file_size for i,_,folder in files if not folder)
        if total + 8*1024**2 > shutil.disk_usage(parent).free:
            raise OSError("Not enough free space to extract this ZIP here.")
        with tempfile.TemporaryDirectory(prefix=".dolphin-unzip-",dir=parent) as tmp:
            stage=Path(tmp)/"files"
            stage.mkdir(mode=0o700)
            for item,parts,folder in files:
                target=stage.joinpath(*parts)
                if folder:
                    try:
                        with checked_member(archive, item) as compressed:
                            if compressed.read(1):
                                raise ValueError("ZIP contains data in a directory entry. Nothing was extracted.")
                    except DECOMPRESSION_ERRORS as err:
                        raise ValueError("ZIP contains damaged compressed data. Nothing was extracted.") from err
                    target.mkdir(parents=True,exist_ok=True)
                    continue
                target.parent.mkdir(parents=True,exist_ok=True)
                count=0
                try:
                    with checked_member(archive,item) as compressed,target.open("xb") as out:
                        while block:=compressed.read(1024**2):
                            count+=len(block)
                            if count>item.file_size:
                                raise ValueError("ZIP expanded beyond its declared size.")
                            out.write(block)
                except DECOMPRESSION_ERRORS as err:
                    raise ValueError("ZIP contains damaged compressed data. Nothing was extracted.") from err
                if count!=item.file_size:
                    raise ValueError("ZIP did not match its declared size.")
            for i in range(1,1000):
                suffix = "" if i == 1 else f" ({i})"
                out = parent / output_name(parent, stem, suffix)
                try:
                    publish_noreplace(stage,out)
                except FileExistsError:
                    continue
                return out
    raise OSError("Too many existing folders with this name.")


def toast(text):
    try:
        subprocess.run(["notify-send","--app-name=Dolphin",
                        "--hint=boolean:suppress-sound:true","Unzip",text],
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5,check=False)
    except (OSError,subprocess.TimeoutExpired):
        pass


if __name__=="__main__":
    os.umask(0o077)
    testing="--print-only" in sys.argv
    try:
        dest=unpack(sys.argv[1])
    except (OSError,ValueError,RuntimeError,zipfile.BadZipFile,IndexError) as err:
        if testing:
            raise
        toast(str(err) if isinstance(err,ValueError) else "Could not safely finish extraction. The ZIP is unchanged.")
        raise SystemExit(1)
    if testing:
        print(dest)
    else:
        toast("Extracted to "+dest.name)
