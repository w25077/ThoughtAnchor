from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import struct
from typing import Iterator, List, Optional, Sequence, Tuple

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
MEM_PRIVATE = 0x20000
PAGE_NOACCESS = 0x01
PAGE_GUARD = 0x100
READABLE_PROTECTS = {0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80}


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", wt.LONG),
        ("dwFlags", wt.DWORD),
        ("szExeFile", wt.WCHAR * 260),
    ]


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", wt.DWORD),
        ("PartitionId", wt.WORD),
        ("RegionSize", ctypes.c_size_t),
        ("State", wt.DWORD),
        ("Protect", wt.DWORD),
        ("Type", wt.DWORD),
    ]


k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
k32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
k32.Process32FirstW.restype = wt.BOOL
k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
k32.Process32NextW.restype = wt.BOOL
k32.CloseHandle.argtypes = [wt.HANDLE]
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.OpenProcess.restype = wt.HANDLE
k32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(MEMORY_BASIC_INFORMATION), ctypes.c_size_t]
k32.VirtualQueryEx.restype = ctypes.c_size_t
k32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.ReadProcessMemory.restype = wt.BOOL

psapi.EnumProcessModulesEx.argtypes = [wt.HANDLE, ctypes.POINTER(wt.HMODULE), wt.DWORD, ctypes.POINTER(wt.DWORD), wt.DWORD]
psapi.EnumProcessModulesEx.restype = wt.BOOL
psapi.GetModuleBaseNameW.argtypes = [wt.HANDLE, wt.HMODULE, wt.LPWSTR, wt.DWORD]
psapi.GetModuleBaseNameW.restype = wt.DWORD


def list_process_entries(exe_name: str = "QQ.exe") -> List[Tuple[int, int]]:
    """Return (pid, parent_pid) for processes matching exe_name."""
    target = exe_name.lower()
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == wt.HANDLE(-1).value:
        return []
    entries: List[Tuple[int, int]] = []
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            if pe.szExeFile.lower() == target:
                entries.append((int(pe.th32ProcessID), int(pe.th32ParentProcessID)))
            ok = k32.Process32NextW(snap, ctypes.byref(pe))
    finally:
        k32.CloseHandle(snap)
    return entries


def list_process_ids(exe_name: str = "QQ.exe") -> List[int]:
    return [pid for pid, _ppid in list_process_entries(exe_name)]


class ProcessMemory:
    def __init__(self, pid: int):
        self.pid = int(pid)
        self.handle = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, self.pid)
        if not self.handle:
            raise OSError(f"OpenProcess({pid}) failed: {ctypes.get_last_error()}")

    def close(self) -> None:
        if self.handle:
            k32.CloseHandle(self.handle)
            self.handle = None

    def __enter__(self) -> "ProcessMemory":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def read(self, addr: int, size: int) -> Optional[bytes]:
        if not self.handle or addr <= 0 or size <= 0:
            return None
        buf = ctypes.create_string_buffer(size)
        got = ctypes.c_size_t(0)
        ok = k32.ReadProcessMemory(self.handle, ctypes.c_void_p(addr), buf, size, ctypes.byref(got))
        if not ok or got.value == 0:
            return None
        return buf.raw[: got.value]

    def iter_regions(self, private_only: bool = True) -> Iterator[Tuple[int, int, int, int]]:
        addr = 0
        limit = 0x7FFFFFFFFFFF
        while addr < limit:
            mbi = MEMORY_BASIC_INFORMATION()
            r = k32.VirtualQueryEx(self.handle, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
            if r == 0:
                break
            base = mbi.BaseAddress or 0
            size = int(mbi.RegionSize)
            protect = int(mbi.Protect)
            mtype = int(mbi.Type)
            if (
                mbi.State == MEM_COMMIT
                and (protect & 0xFF) in READABLE_PROTECTS
                and not (protect & PAGE_GUARD)
                and not (protect & PAGE_NOACCESS)
                and (not private_only or mtype == MEM_PRIVATE)
            ):
                yield base, size, protect, mtype
            nxt = base + size
            if nxt <= addr:
                break
            addr = nxt

    def iter_chunks(
        self,
        private_only: bool = True,
        chunk_size: int = 4 * 1024 * 1024,
        overlap: int = 0,
    ) -> Iterator[Tuple[int, bytes]]:
        for base, size, _protect, _mtype in self.iter_regions(private_only=private_only):
            pos = base
            while pos < base + size:
                want = min(chunk_size + overlap, base + size - pos)
                data = self.read(pos, want)
                if data:
                    yield pos, data
                step = min(chunk_size, max(1, base + size - pos))
                pos += step

    def has_module(self, module_name: str) -> bool:
        try:
            arr = (wt.HMODULE * 2048)()
            needed = wt.DWORD()
            ok = psapi.EnumProcessModulesEx(
                self.handle, arr, ctypes.sizeof(arr), ctypes.byref(needed), 0x03
            )
            if not ok:
                return False
            n = int(needed.value) // ctypes.sizeof(wt.HMODULE)
            buf = ctypes.create_unicode_buffer(260)
            target = module_name.lower()
            for i in range(n):
                if psapi.GetModuleBaseNameW(self.handle, arr[i], buf, 260):
                    if buf.value.lower() == target:
                        return True
        except Exception:
            pass
        return False


def search_everywhere(
    pm: ProcessMemory,
    needle: bytes,
    private_only: bool = True,
    overlap: Optional[int] = None,
    max_hits: int = 1000,
) -> List[int]:
    if overlap is None:
        overlap = max(0, len(needle) - 1)
    hits: List[int] = []
    for base, data in pm.iter_chunks(private_only=private_only, overlap=overlap):
        start = 0
        while len(hits) < max_hits:
            idx = data.find(needle, start)
            if idx < 0:
                break
            hits.append(base + idx)
            start = idx + 1
        if len(hits) >= max_hits:
            break
    return hits


def u64_le(values: Sequence[int]) -> bytes:
    return struct.pack("<" + "Q" * len(values), *values)