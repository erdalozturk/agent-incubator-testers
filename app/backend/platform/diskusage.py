"""Read-only allocation measurements for recovery and local checkouts."""

import os
import stat
from pathlib import Path

if os.name == "nt":
    import ctypes as ct
    import msvcrt
    from ctypes import wintypes as wt

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.restype = wt.HANDLE
    create.argtypes = [
        wt.LPCWSTR,
        wt.DWORD,
        wt.DWORD,
        ct.c_void_p,
        wt.DWORD,
        wt.DWORD,
        wt.HANDLE,
    ]
    query = kernel.GetFileInformationByHandleEx
    query.argtypes = [wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD]
    close = kernel.CloseHandle
    close.argtypes = [wt.HANDLE]

    class StandardInfo(ct.Structure):
        _fields_ = [
            ("allocation", ct.c_longlong),
            ("size", ct.c_longlong),
            ("links", wt.DWORD),
            ("pending", ct.c_ubyte),
            ("directory", ct.c_ubyte),
        ]

    # FILE_ID_BOTH_DIR_INFO gives all allocations in one directory query,
    # avoiding one handle per file in large build and package directories.
    class DirectoryInfo(ct.Structure):
        _fields_ = [
            ("next", wt.DWORD),
            ("index", wt.DWORD),
            ("times", ct.c_longlong * 4),
            ("size", ct.c_longlong),
            ("allocation", ct.c_longlong),
            ("attributes", wt.DWORD),
            ("length", wt.DWORD),
            ("ea", wt.DWORD),
            ("short_length", ct.c_byte),
            ("short", ct.c_wchar * 12),
            ("identity", ct.c_ulonglong),
            ("name", ct.c_wchar),
        ]

    def entries(path):
        # FILE_LIST_DIRECTORY, shared access, OPEN_EXISTING, backup semantics
        # and OPEN_REPARSE_POINT. Never traverse a junction.
        handle = create(str(path), 1, 7, None, 3, 0x02200000, None)
        if handle == wt.HANDLE(-1).value:
            raise ct.WinError(ct.get_last_error())
        try:
            buf = ct.create_string_buffer(65536)
            while query(handle, 10, buf, len(buf)):  # FileIdBothDirectoryInfo
                offset = 0
                while True:
                    item = DirectoryInfo.from_buffer(buf, offset)
                    start = offset + DirectoryInfo.name.offset
                    if start + item.length > len(buf):
                        raise OSError("Invalid directory record")
                    name = ct.wstring_at(ct.addressof(buf) + start, item.length // 2)
                    if (
                        name not in (".", "..")
                        and not item.attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    ):
                        yield (
                            name,
                            bool(item.attributes & stat.FILE_ATTRIBUTE_DIRECTORY),
                            item.identity,
                            item.allocation,
                        )
                    if not item.next:
                        break
                    offset += item.next
            error = ct.get_last_error()
            if error not in (2, 18):
                raise ct.WinError(error)
        finally:
            close(handle)
else:

    def entries(path):
        with os.scandir(path) as scan:
            for entry in scan:
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode):
                    yield (
                        entry.name,
                        stat.S_ISDIR(info.st_mode),
                        (info.st_dev, info.st_ino),
                        info.st_blocks * 512,
                    )


def allocation(file):
    """Allocation of a verified, open file. Callers account for shared links."""
    if os.name == "nt":
        info = StandardInfo()
        if not query(
            msvcrt.get_osfhandle(file.fileno()), 1, ct.byref(info), ct.sizeof(info)
        ):
            raise ct.WinError(ct.get_last_error())
        return max(0, info.allocation)
    info = os.fstat(file.fileno())
    return info.st_blocks * 512


def measure(root):
    root = Path(root)
    total = files = 0
    partial = False
    seen = set()
    stack = [root]
    budget = 1_000_000
    if (
        root == root.parent
        or root == Path.home()
        or not root.is_absolute()
        or str(root).startswith(("\\\\", "//"))
        or root.is_symlink()
        or root.resolve() != root
    ):
        return {"bytes": 0, "files": 0, "partial": True}
    while stack:
        folder = stack.pop()
        try:
            rows = list(entries(folder))
            budget -= len(rows) + 1
            if budget < 0:
                partial = True
                break
            if folder != root and any(name.lower() == ".git" for name, *_ in rows):
                continue
            for name, directory, identity, size in rows:
                if name.lower() in {".git", ".janitor-bin"}:
                    continue
                if directory:
                    stack.append(folder / name)
                elif not identity or identity not in seen:
                    seen.add(identity)
                    total += max(0, size)
                    files += 1
        except (OSError, ValueError):
            partial = True
    return {"bytes": total, "files": files, "partial": partial}
