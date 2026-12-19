"""Windows execution sandbox for Agent script execution (M3-03).

The host never executes model-generated source. It turns the model's restricted
structured operations into a versioned task document and runs one trusted
runner (``execution_runner.py``) in a separate, low-privilege Python process.
This module owns that process: staging, isolation, resource limits, cancellation
and cleanup.

Isolation levels
----------------
``appcontainer``
    A Windows AppContainer lowbox token with **no capabilities**: the child has
    no network (including loopback), cannot read files outside the explicit
    staging/runtime grants, cannot write the authoritative project and cannot
    create child processes (job ``ActiveProcessLimit=1``). This is the mode the
    product prefers and reports as verified.
``job_limited``
    Only resource confinement (memory/CPU/process-count/wall clock/output) plus
    a scrubbed environment. It is *not* a security boundary; it is used only for
    the trusted runner over host-validated structured data, and the API reports
    ``verified=false`` with explicit warnings.
``unavailable``
    Even the limited child cannot be started (no Python, policy denial). The
    caller must refuse to execute and return a clear diagnostic.

Nothing here raises for ordinary limit/crash failures: they are returned as
``IsolatedRunResult`` with a stable ``diagnostic`` code so the Agent pipeline can
report and recover. A hard programming/environment error raises ``SandboxError``.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

MODE_APPCONTAINER = "appcontainer"
MODE_JOB_ONLY = "job_limited"
MODE_UNAVAILABLE = "unavailable"

_DEFAULT_LIMITS = {
    "wallSeconds": 15.0,
    "cpuSeconds": 8,
    "jobMemoryBytes": 512 * 1024 * 1024,
    "processMemoryBytes": 384 * 1024 * 1024,
    "activeProcesses": 1,
    "maxOutputBytes": 256 * 1024,
    "maxResultBytes": 2 * 1024 * 1024,
    "maxTaskBytes": 4 * 1024 * 1024,
}

_ENV_BLOCKED = re.compile(
    r"(?i)(api[_-]?key|token|secret|password|passwd|credential|auth|cookie|"
    r"session|proxy|private|kaggle|openai|anthropic|azure|aws_|hf_|anac_|"
    r"^ANAE_)")


@dataclass(frozen=True)
class ExecutionLimits:
    wall_seconds: float = 15.0
    cpu_seconds: int = 8
    job_memory_bytes: int = 512 * 1024 * 1024
    process_memory_bytes: int = 384 * 1024 * 1024
    active_processes: int = 1
    max_output_bytes: int = 256 * 1024
    max_result_bytes: int = 2 * 1024 * 1024
    max_task_bytes: int = 4 * 1024 * 1024

    @classmethod
    def from_env(cls) -> "ExecutionLimits":
        def number(name: str, default: float) -> float:
            raw = os.environ.get(name, "").strip()
            if raw == "":
                return default
            try:
                return float(raw)
            except ValueError:
                return default

        def integer(name: str, default: int) -> int:
            return int(number(name, float(default)))

        return cls(
            wall_seconds=max(0.5, number("ANAE_EXECUTION_WALL_SECONDS", 15.0)),
            cpu_seconds=max(1, integer("ANAE_EXECUTION_CPU_SECONDS", 8)),
            job_memory_bytes=max(16, integer("ANAE_EXECUTION_JOB_MEMORY_MB", 512))
            * 1024 * 1024,
            process_memory_bytes=max(
                16, integer("ANAE_EXECUTION_PROCESS_MEMORY_MB", 384)) * 1024 * 1024,
            active_processes=max(1, integer("ANAE_EXECUTION_ACTIVE_PROCESSES", 1)),
            max_output_bytes=max(4096, integer("ANAE_EXECUTION_OUTPUT_BYTES", 256 * 1024)),
            max_result_bytes=int(_DEFAULT_LIMITS["maxResultBytes"]),
            max_task_bytes=int(_DEFAULT_LIMITS["maxTaskBytes"]),
        )

    def to_dict(self) -> dict:
        return {
            "wallSeconds": self.wall_seconds,
            "cpuSeconds": self.cpu_seconds,
            "jobMemoryBytes": self.job_memory_bytes,
            "processMemoryBytes": self.process_memory_bytes,
            "activeProcesses": self.active_processes,
            "maxOutputBytes": self.max_output_bytes,
            "maxResultBytes": self.max_result_bytes,
            "maxTaskBytes": self.max_task_bytes,
        }


def limits_from_env() -> ExecutionLimits:
    return ExecutionLimits.from_env()


@dataclass(frozen=True)
class IsolationInfo:
    mode: str
    verified: bool
    warnings: tuple[str, ...] = ()
    detail: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "verified": self.verified,
            "warnings": list(self.warnings),
            "detail": dict(self.detail),
        }


@dataclass
class IsolatedRunResult:
    ok: bool
    mode: str
    isolation: IsolationInfo
    exit_code: Optional[int] = None
    timed_out: bool = False
    limit_hit: Optional[str] = None
    truncated: bool = False
    stdout: str = ""
    stderr: str = ""
    wall_ms: int = 0
    cpu_ms: int = 0
    peak_memory_bytes: int = 0
    diagnostic: Optional[dict] = None
    cleanup_ok: bool = True
    output_truncated: bool = False

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "mode": self.mode,
            "isolation": self.isolation.to_dict(),
            "exitCode": self.exit_code,
            "timedOut": self.timed_out,
            "limitHit": self.limit_hit,
            "truncated": self.truncated,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "resources": {
                "wallMs": self.wall_ms,
                "cpuMs": self.cpu_ms,
                "peakMemoryBytes": self.peak_memory_bytes,
                "outputBytes": len(self.stdout) + len(self.stderr),
            },
            "diagnostic": self.diagnostic,
            "cleanupOk": self.cleanup_ok,
        }


class SandboxError(Exception):
    def __init__(self, code: str, message: str, detail: Optional[dict] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, **self.detail}


# --------------------------------------------------------------------------
# Win32 layer (ctypes only; no pywin32, no admin rights)
# --------------------------------------------------------------------------


class _SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", wt.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                ("bInheritHandle", wt.BOOL)]


class _STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wt.DWORD), ("lpReserved", ctypes.c_wchar_p),
        ("lpDesktop", ctypes.c_wchar_p), ("lpTitle", ctypes.c_wchar_p),
        ("dwX", wt.DWORD), ("dwY", wt.DWORD), ("dwXSize", wt.DWORD),
        ("dwYSize", wt.DWORD), ("dwXCountChars", wt.DWORD),
        ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
        ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
        ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
        ("hStdInput", wt.HANDLE), ("hStdOutput", wt.HANDLE), ("hStdError", wt.HANDLE),
    ]


class _STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", _STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE),
                ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]


class _SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wt.DWORD)]


class _SECURITY_CAPABILITIES(ctypes.Structure):
    _fields_ = [("AppContainerSid", ctypes.c_void_p),
                ("Capabilities", ctypes.POINTER(_SID_AND_ATTRIBUTES)),
                ("CapabilityCount", wt.DWORD), ("Reserved", wt.DWORD)]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wt.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wt.DWORD), ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong)]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", _IO_COUNTERS), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]


class _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
    _fields_ = [("TotalUserTime", ctypes.c_int64), ("TotalKernelTime", ctypes.c_int64),
                ("ThisPeriodTotalUserTime", ctypes.c_int64),
                ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                ("TotalPageFaultCount", wt.DWORD), ("TotalProcesses", wt.DWORD),
                ("ActiveProcesses", wt.DWORD), ("TotalTerminatedProcesses", wt.DWORD)]


class _Win:
    """Minimal Win32 declarations used by the sandbox (Windows x64)."""

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True) if sys.platform == "win32" else None
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True) if sys.platform == "win32" else None
    userenv = ctypes.WinDLL("userenv", use_last_error=True) if sys.platform == "win32" else None
    ntdll = ctypes.WinDLL("ntdll", use_last_error=True) if sys.platform == "win32" else None

    HANDLE = wt.HANDLE
    DWORD = wt.DWORD
    BOOL = wt.BOOL
    PSID = ctypes.c_void_p
    LPVOID = ctypes.c_void_p

    TOKEN_ALL_ACCESS = 0xF01FF
    SecurityImpersonation = 2
    TokenPrimary = 1
    TokenAppContainerSid = 31

    CREATE_SUSPENDED = 0x00000004
    CREATE_NO_WINDOW = 0x08000000
    CREATE_UNICODE_ENVIRONMENT = 0x00000400
    EXTENDED_STARTUPINFO_PRESENT = 0x00080000
    STARTF_USESTDHANDLES = 0x00000100
    PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009

    WAIT_TIMEOUT = 258
    STILL_ACTIVE = 259

    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
    JOB_OBJECT_BASIC_ACCOUNTING = 1
    JOB_OBJECT_LIMIT_JOB_TIME = 0x00000004
    JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
    JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
    JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000

    HANDLE_FLAG_INHERIT = 0x1

    SECURITY_ATTRIBUTES = _SECURITY_ATTRIBUTES
    STARTUPINFOW = _STARTUPINFOW
    STARTUPINFOEXW = _STARTUPINFOEXW
    PROCESS_INFORMATION = _PROCESS_INFORMATION
    SID_AND_ATTRIBUTES = _SID_AND_ATTRIBUTES
    SECURITY_CAPABILITIES = _SECURITY_CAPABILITIES
    JOBOBJECT_BASIC_LIMIT_INFORMATION = _JOBOBJECT_BASIC_LIMIT_INFORMATION
    IO_COUNTERS = _IO_COUNTERS
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    JOBOBJECT_BASIC_ACCOUNTING_INFORMATION = _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION

    @classmethod
    def available(cls) -> bool:
        return sys.platform == "win32" and cls.kernel32 is not None

    @classmethod
    def last_error(cls) -> int:
        return ctypes.get_last_error()

    @classmethod
    def error_text(cls, code: int) -> str:
        try:
            return ctypes.FormatError(code)
        except Exception:  # pragma: no cover - defensive
            return str(code)

    @classmethod
    def sid_to_string(cls, sid: Any) -> Optional[str]:
        if not sid:
            return None
        out = ctypes.c_wchar_p()
        fn = cls.advapi32.ConvertSidToStringSidW
        fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)]
        fn.restype = wt.BOOL
        return out.value if fn(sid, ctypes.byref(out)) else None

    @classmethod
    def string_to_sid(cls, text: str) -> Any:
        sid = ctypes.c_void_p()
        fn = cls.advapi32.ConvertStringSidToSidW
        fn.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p)]
        fn.restype = wt.BOOL
        if not fn(text, ctypes.byref(sid)):
            raise SandboxError("ISOLATION_TOKEN_UNAVAILABLE",
                               f"could not parse container SID: {cls.error_text(cls.last_error())}")
        return sid

    @classmethod
    def create_profile(cls, name: str) -> tuple[int, Any]:
        sid = ctypes.c_void_p()
        fn = cls.userenv.CreateAppContainerProfile
        fn.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                       ctypes.c_void_p, wt.DWORD, ctypes.POINTER(ctypes.c_void_p)]
        fn.restype = ctypes.c_long
        hr = fn(name, name, "anae-studio-execution", None, 0, ctypes.byref(sid))
        return hr & 0xFFFFFFFF, sid

    @classmethod
    def delete_profile(cls, name: str) -> int:
        fn = cls.userenv.DeleteAppContainerProfile
        fn.argtypes = [ctypes.c_wchar_p]
        fn.restype = ctypes.c_long
        return fn(name) & 0xFFFFFFFF

    @classmethod
    def derive_profile_sid(cls, name: str) -> tuple[int, Any]:
        sid = ctypes.c_void_p()
        fn = cls.userenv.DeriveAppContainerSidFromAppContainerName
        fn.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p)]
        fn.restype = ctypes.c_long
        hr = fn(name, ctypes.byref(sid))
        return hr & 0xFFFFFFFF, (sid if sid else None)

    @classmethod
    def lowbox_token(cls, sid: Any) -> tuple[int, Any]:
        """Create a low-box token for ``sid`` (NtCreateLowBoxToken path)."""
        class OA(ctypes.Structure):
            _fields_ = [("Length", wt.DWORD), ("RootDirectory", ctypes.c_void_p),
                        ("ObjectName", ctypes.c_void_p), ("Attributes", wt.DWORD),
                        ("SecurityDescriptor", ctypes.c_void_p),
                        ("SecurityQoS", ctypes.c_void_p)]

        htoken = wt.HANDLE()
        current = wt.HANDLE()
        open_fn = cls.advapi32.OpenProcessToken
        open_fn.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
        open_fn.restype = wt.BOOL
        if not open_fn(cls.kernel32.GetCurrentProcess(), cls.TOKEN_ALL_ACCESS,
                       ctypes.byref(current)):
            return cls.last_error(), None
        oa = OA(ctypes.sizeof(OA), None, None, 0, None, None)
        fn = cls.ntdll.NtCreateLowBoxToken
        fn.argtypes = [ctypes.POINTER(wt.HANDLE), wt.HANDLE, wt.DWORD, ctypes.c_void_p,
                       ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD,
                       ctypes.c_void_p]
        fn.restype = ctypes.c_long
        status = fn(ctypes.byref(htoken), current, cls.TOKEN_ALL_ACCESS,
                    ctypes.byref(oa), sid, 0, None, 0, None)
        cls.kernel32.CloseHandle(current)
        if status != 0 or not htoken:
            return status & 0xFFFFFFFF, None
        return 0, htoken

    @classmethod
    def make_env_block(cls, env: Mapping[str, str]) -> ctypes.Array:
        entries = [f"{key}={value}" for key, value in env.items()]
        data = ("\0".join(sorted(entries)) + "\0\0").encode("utf-16-le")
        return ctypes.create_string_buffer(data, len(data))

    @classmethod
    def create_pipe(cls, inherit_read: bool = False) -> tuple[int, int]:
        sa = cls.SECURITY_ATTRIBUTES(ctypes.sizeof(cls.SECURITY_ATTRIBUTES), None, True)
        read = wt.HANDLE()
        write = wt.HANDLE()
        fn = cls.kernel32.CreatePipe
        fn.argtypes = [ctypes.POINTER(wt.HANDLE), ctypes.POINTER(wt.HANDLE),
                       ctypes.POINTER(cls.SECURITY_ATTRIBUTES), wt.DWORD]
        fn.restype = wt.BOOL
        if not fn(ctypes.byref(read), ctypes.byref(write), ctypes.byref(sa), 0):
            raise SandboxError("ISOLATION_PIPE_FAILED",
                               f"CreatePipe failed: {cls.error_text(cls.last_error())}")
        # The parent read end must not be inherited by the child.
        setinfo = cls.kernel32.SetHandleInformation
        setinfo.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD]
        setinfo.restype = wt.BOOL
        setinfo(read, cls.HANDLE_FLAG_INHERIT, 0 if not inherit_read else cls.HANDLE_FLAG_INHERIT)
        return int(read.value or 0), int(write.value or 0)

    @classmethod
    def create_job(cls, limits: ExecutionLimits) -> Any:
        fn = cls.kernel32.CreateJobObjectW
        fn.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        fn.restype = wt.HANDLE
        job = fn(None, None)
        if not job:
            raise SandboxError("EXECUTION_JOB_FAILED",
                               f"CreateJobObjectW failed: {cls.error_text(cls.last_error())}")
        info = cls.JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        flags = 0
        info.JobMemoryLimit = limits.job_memory_bytes
        flags |= cls.JOB_OBJECT_LIMIT_JOB_MEMORY
        info.ProcessMemoryLimit = limits.process_memory_bytes
        flags |= cls.JOB_OBJECT_LIMIT_PROCESS_MEMORY
        info.BasicLimitInformation.ActiveProcessLimit = limits.active_processes
        flags |= cls.JOB_OBJECT_LIMIT_ACTIVE_PROCESS
        info.BasicLimitInformation.PerJobUserTimeLimit = int(limits.cpu_seconds * 10_000_000)
        flags |= cls.JOB_OBJECT_LIMIT_JOB_TIME
        flags |= cls.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        info.BasicLimitInformation.LimitFlags = flags
        setinfo = cls.kernel32.SetInformationJobObject
        setinfo.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
        setinfo.restype = wt.BOOL
        if not setinfo(job, cls.JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                       ctypes.byref(info), ctypes.sizeof(info)):
            code = cls.last_error()
            cls.kernel32.CloseHandle(job)
            raise SandboxError("EXECUTION_JOB_FAILED",
                               f"SetInformationJobObject failed: {cls.error_text(code)}")
        return job

    @classmethod
    def job_accounting(cls, job: Any) -> dict:
        info = cls.JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
        fn = cls.kernel32.QueryInformationJobObject
        fn.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD,
                       ctypes.POINTER(wt.DWORD)]
        fn.restype = wt.BOOL
        returned = wt.DWORD(0)
        if not fn(job, cls.JOB_OBJECT_BASIC_ACCOUNTING, ctypes.byref(info),
                  ctypes.sizeof(info), ctypes.byref(returned)):
            return {}
        return {
            "cpuMs": int((info.TotalUserTime + info.TotalKernelTime) / 10_000),
            "activeProcesses": int(info.ActiveProcesses),
        }

    @classmethod
    def job_peak_memory(cls, job: Any) -> int:
        info = cls.JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        fn = cls.kernel32.QueryInformationJobObject
        fn.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD,
                       ctypes.POINTER(wt.DWORD)]
        fn.restype = wt.BOOL
        returned = wt.DWORD(0)
        if not fn(job, cls.JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                  ctypes.byref(info), ctypes.sizeof(info), ctypes.byref(returned)):
            return 0
        return int(info.PeakJobMemoryUsed)

    @classmethod
    def assign_job(cls, job: Any, process: Any) -> bool:
        fn = cls.kernel32.AssignProcessToJobObject
        fn.argtypes = [wt.HANDLE, wt.HANDLE]
        fn.restype = wt.BOOL
        return bool(fn(job, process))

    @classmethod
    def launch(cls, *, command: str, application: Optional[str],
               environment: Mapping[str, str], cwd: str, stdout_handle: int,
               stderr_handle: int, token: Any = None, container_sid: Any = None,
               suspended: bool = True) -> dict:
        """Launch a child with an optional lowbox token, pipes and job-friendly flags."""
        if cls.available() is False:  # pragma: no cover - guarded earlier
            raise SandboxError("ISOLATION_UNAVAILABLE", "Windows process APIs are unavailable")
        attribute_list = None
        if token is not None:
            init = cls.kernel32.InitializeProcThreadAttributeList
            init.argtypes = [ctypes.c_void_p, wt.DWORD, wt.DWORD,
                             ctypes.POINTER(ctypes.c_size_t)]
            init.restype = wt.BOOL
            size = ctypes.c_size_t(0)
            init(None, 1, 0, ctypes.byref(size))
            buffer = ctypes.create_string_buffer(size.value)
            if not init(buffer, 1, 0, ctypes.byref(size)):
                raise SandboxError("ISOLATION_LAUNCH_FAILED",
                                   f"InitializeProcThreadAttributeList failed: "
                                   f"{cls.error_text(cls.last_error())}")
            update = cls.kernel32.UpdateProcThreadAttribute
            update.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.c_size_t,
                               ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
                               ctypes.POINTER(ctypes.c_size_t)]
            update.restype = wt.BOOL
            capabilities = cls.SECURITY_CAPABILITIES(container_sid, None, 0, 0)
            if not update(buffer, 0, cls.PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
                          ctypes.byref(capabilities), ctypes.sizeof(capabilities),
                          None, None):
                raise SandboxError("ISOLATION_LAUNCH_FAILED",
                                   f"UpdateProcThreadAttribute failed: "
                                   f"{cls.error_text(cls.last_error())}")
            attribute_list = buffer
        startup = cls.STARTUPINFOEXW()
        startup.StartupInfo.cb = ctypes.sizeof(cls.STARTUPINFOEXW)
        startup.StartupInfo.dwFlags = cls.STARTF_USESTDHANDLES
        startup.StartupInfo.hStdInput = cls.kernel32.GetStdHandle(-10)
        startup.StartupInfo.hStdOutput = wt.HANDLE(stdout_handle)
        startup.StartupInfo.hStdError = wt.HANDLE(stderr_handle)
        if attribute_list is not None:
            startup.lpAttributeList = ctypes.cast(attribute_list, ctypes.c_void_p)
        env_block = cls.make_env_block(environment)
        flags = (cls.CREATE_UNICODE_ENVIRONMENT | cls.CREATE_NO_WINDOW
                 | (cls.CREATE_SUSPENDED if suspended else 0))
        if attribute_list is not None:
            flags |= cls.EXTENDED_STARTUPINFO_PRESENT
        process_info = cls.PROCESS_INFORMATION()
        command_buffer = ctypes.create_unicode_buffer(command)
        env_pointer = ctypes.cast(env_block, ctypes.c_void_p)
        if token is not None:
            function = cls.advapi32.CreateProcessAsUserW
            function.argtypes = [wt.HANDLE, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                 ctypes.c_void_p, ctypes.c_void_p, wt.BOOL, wt.DWORD,
                                 ctypes.c_void_p, ctypes.c_wchar_p,
                                 ctypes.POINTER(cls.STARTUPINFOEXW),
                                 ctypes.POINTER(cls.PROCESS_INFORMATION)]
            function.restype = wt.BOOL
            launched = function(token, str(application) if application else None,
                                command_buffer, None, None, True, flags, env_pointer,
                                str(cwd), ctypes.byref(startup),
                                ctypes.byref(process_info))
        else:
            plain = cls.STARTUPINFOW()
            plain.cb = ctypes.sizeof(cls.STARTUPINFOW)
            plain.dwFlags = startup.StartupInfo.dwFlags
            plain.hStdInput = startup.StartupInfo.hStdInput
            plain.hStdOutput = startup.StartupInfo.hStdOutput
            plain.hStdError = startup.StartupInfo.hStdError
            function = cls.kernel32.CreateProcessW
            function.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_void_p,
                                 ctypes.c_void_p, wt.BOOL, wt.DWORD, ctypes.c_void_p,
                                 ctypes.c_wchar_p, ctypes.POINTER(cls.STARTUPINFOW),
                                 ctypes.POINTER(cls.PROCESS_INFORMATION)]
            function.restype = wt.BOOL
            launched = function(str(application) if application else None,
                                command_buffer, None, None, True, flags, env_pointer,
                                str(cwd), ctypes.byref(plain),
                                ctypes.byref(process_info))
        if not launched:
            code = cls.last_error()
            raise SandboxError("ISOLATION_LAUNCH_FAILED",
                               f"process launch failed: {cls.error_text(code)}",
                               {"winerror": code})
        return {
            "process": process_info.hProcess,
            "thread": process_info.hThread,
            "pid": int(process_info.dwProcessId),
        }

    @classmethod
    def resume(cls, thread: Any) -> None:
        fn = cls.kernel32.ResumeThread
        fn.argtypes = [wt.HANDLE]
        fn.restype = wt.DWORD
        fn(thread)

    @classmethod
    def terminate_job(cls, job: Any, exit_code: int = 0xC000013A) -> None:
        fn = cls.kernel32.TerminateJobObject
        fn.argtypes = [wt.HANDLE, wt.DWORD]
        fn.restype = wt.BOOL
        fn(job, exit_code)

    @classmethod
    def wait(cls, process: Any, timeout_ms: int) -> int:
        fn = cls.kernel32.WaitForSingleObject
        fn.argtypes = [wt.HANDLE, wt.DWORD]
        fn.restype = wt.DWORD
        return int(fn(process, timeout_ms))

    @classmethod
    def exit_code(cls, process: Any) -> Optional[int]:
        code = wt.DWORD(0)
        fn = cls.kernel32.GetExitCodeProcess
        fn.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
        fn.restype = wt.BOOL
        return int(code.value) if fn(process, ctypes.byref(code)) else None

    @classmethod
    def peek_pipe(cls, handle: int) -> int:
        available = wt.DWORD(0)
        fn = cls.kernel32.PeekNamedPipe
        fn.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD),
                       ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)]
        fn.restype = wt.BOOL
        if not fn(wt.HANDLE(handle), None, 0, None, ctypes.byref(available), None):
            return -1
        return int(available.value)

    @classmethod
    def read_pipe(cls, handle: int, size: int) -> bytes:
        buffer = ctypes.create_string_buffer(max(1, size))
        read = wt.DWORD(0)
        fn = cls.kernel32.ReadFile
        fn.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD),
                       ctypes.c_void_p]
        fn.restype = wt.BOOL
        if not fn(wt.HANDLE(handle), buffer, min(size, len(buffer)),
                  ctypes.byref(read), None):
            return b""
        return buffer.raw[:read.value]

    @classmethod
    def close(cls, handle: Any) -> None:
        if not handle:
            return
        try:
            cls.kernel32.CloseHandle(handle)
        except Exception:  # pragma: no cover - defensive
            pass


def by_status(_status: int) -> bool:  # pragma: no cover - compatibility helper
    return False


# --------------------------------------------------------------------------
# Capability detection and workspace
# --------------------------------------------------------------------------


@dataclass
class _Capability:
    info: IsolationInfo
    container_sid: Optional[str] = None
    profile_name: Optional[str] = None
    appcontainer_ok: bool = False
    runtime_grants: list[str] = field(default_factory=list)
    created_profile: bool = False
    error: Optional[dict] = None


class ExecutionSandbox:
    """Owns isolation capability, staging and one child execution at a time."""

    def __init__(self, *, workspace_root: Path, core_python: Path,
                 catalog_path: Path, runner_path: Path,
                 work_root: Optional[Path] = None,
                 limits: Optional[ExecutionLimits] = None,
                 require_isolation: bool = True,
                 python_executable: Optional[Path] = None) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.core_python = Path(core_python).resolve()
        self.catalog_path = Path(catalog_path).resolve()
        self.runner_path = Path(runner_path).resolve()
        self.work_root = Path(work_root or tempfile.gettempdir()).resolve() / "anae-execution"
        self.limits = limits or ExecutionLimits.from_env()
        # Production always requires a verified AppContainer. Only tests that
        # explicitly construct the sandbox with ``require_isolation=False`` may
        # probe the weaker job-limited mode, and that mode never yields an
        # appliable Agent draft (enforced in ``ExecutionService.run_build``).
        self.require_isolation = require_isolation
        self.python_executable = Path(python_executable) if python_executable else (
            Path(sys.base_prefix) / "python.exe" if sys.platform == "win32" else Path(sys.executable))
        self._capability: Optional[_Capability] = None
        self._lock = threading.RLock()
        self._active: set = set()

    # -- capability -----------------------------------------------------

    def capability(self, *, refresh: bool = False) -> IsolationInfo:
        with self._lock:
            if self._capability is None or refresh:
                self._capability = self._probe()
            return replace(self._capability.info)

    def _probe(self) -> _Capability:
        if not _Win.available():
            info = IsolationInfo(MODE_JOB_ONLY, False,
                                 ("non_windows_host: job limits only",))
            if self.require_isolation:
                return _Capability(IsolationInfo(MODE_UNAVAILABLE, False,
                                                 ("non_windows_host",),
                                                 {"reason": "platform"}),
                                   error={"code": "ISOLATION_APPCONTAINER_UNAVAILABLE",
                                          "message": "AppContainer isolation is only "
                                                     "available on Windows."})
            return _Capability(info)
        if not self.python_executable.is_file():
            return _Capability(
                IsolationInfo(MODE_UNAVAILABLE, False, ("python_missing",),
                              {"python": str(self.python_executable)}),
                error={"code": "ISOLATION_UNAVAILABLE",
                       "message": f"execution interpreter not found: "
                                  f"{self.python_executable}"})
        appc = self._probe_appcontainer()
        if appc.appcontainer_ok:
            return appc
        if self.require_isolation:
            info = appc.info
            return _Capability(
                IsolationInfo(MODE_UNAVAILABLE, False, info.warnings,
                              dict(info.detail)),
                error=appc.error or {
                    "code": "ISOLATION_APPCONTAINER_UNAVAILABLE",
                    "message": "AppContainer isolation is required but unavailable; "
                               "refusing to execute the Agent sound program."})
        # Explicit, reported degradation: resource confinement only.
        return _Capability(
            IsolationInfo(MODE_JOB_ONLY, False,
                          ("network_not_isolated", "file_reads_not_isolated",
                           "file_writes_not_isolated"),
                          {"appcontainerError": (appc.error or {}).get("code")}),
            error=None)

    def _probe_appcontainer(self) -> _Capability:
        name = "anae-studio-execution"
        already_exists = 0x800700B7  # HRESULT_FROM_WIN32(ERROR_ALREADY_EXISTS)
        detail: dict[str, Any] = {}
        sid: Optional[str] = None
        created_here = False

        # Test-only hook: can only force a *stricter* result (rejection), never
        # weaken isolation. Used by HTTP tests for the refusal path.
        if os.environ.get("ANAE_EXECUTION_TEST_FORCE_UNAVAILABLE", "").strip().lower() \
                in ("1", "true", "yes", "on"):
            return _Capability(
                IsolationInfo(MODE_JOB_ONLY, False, ("appcontainer_unavailable",),
                              {"forced": "ANAE_EXECUTION_TEST_FORCE_UNAVAILABLE"}),
                error={"code": "ISOLATION_APPCONTAINER_UNAVAILABLE",
                       "message": "AppContainer was forced unavailable by a test hook."})

        def discard() -> None:
            if sid:
                for path in (Path(sys.base_prefix), self.core_python):
                    try:
                        self._revoke(sid, path)
                    except Exception:  # pragma: no cover - defensive
                        pass
                if self.catalog_path.is_file():
                    self._run_icacls(self.catalog_path, remove=f"*{sid}")
            if created_here:
                try:
                    _Win.delete_profile(name)
                except Exception:  # pragma: no cover - defensive
                    pass

        try:
            hr, sid_ptr = _Win.create_profile(name)
            detail["createProfile"] = {"hr": hex(hr)}
            # A stable profile name keeps one container SID across restarts so
            # runtime read grants do not accumulate a new ACE per run; an
            # existing profile (from a previous run or another live service) is
            # reused rather than treated as a failure.
            created = hr == 0
            created_here = created
            if hr not in (0, already_exists):
                return _Capability(
                    IsolationInfo(MODE_JOB_ONLY, False, ("appcontainer_unavailable",),
                                  detail),
                    error={"code": "ISOLATION_APPCONTAINER_UNAVAILABLE",
                           "message": f"CreateAppContainerProfile failed (0x{hr:08X})."})
            detail["createdProfile"] = created
            sid = _Win.sid_to_string(sid_ptr)
            if not sid:
                derive_hr, derived = _Win.derive_profile_sid(name)
                detail["derive"] = hex(derive_hr)
                sid = _Win.sid_to_string(derived) if derived else None
            detail["containerSid"] = sid
            if not sid:
                discard()
                return _Capability(IsolationInfo(MODE_JOB_ONLY, False,
                                                 ("appcontainer_unavailable",), detail),
                                   error={"code": "ISOLATION_APPCONTAINER_UNAVAILABLE",
                                          "message": "container SID could not be derived."})
            status, token = _Win.lowbox_token(_Win.string_to_sid(sid))
            detail["lowboxStatus"] = hex(status & 0xFFFFFFFF)
            if not token:
                discard()
                return _Capability(
                    IsolationInfo(MODE_JOB_ONLY, False, ("appcontainer_unavailable",),
                                  detail),
                    error={"code": "ISOLATION_APPCONTAINER_UNAVAILABLE",
                           "message": f"lowbox token creation failed "
                                      f"(NTSTATUS 0x{status & 0xFFFFFFFF:08X})."})
            _Win.close(token)
            # A profile with no grants is enough to validate the launch path; the
            # runtime grants are applied lazily on the first real run.
            grants = self._ensure_runtime_grants(sid)
            detail["runtimeGrants"] = grants
            probe_stage = Path(tempfile.mkdtemp(prefix="anae-appc-probe-", dir=self._staging_root()))
            try:
                (probe_stage / "output").mkdir(parents=True, exist_ok=True)
                (probe_stage / "tmp").mkdir(parents=True, exist_ok=True)
                self._grant(sid, probe_stage / "output", "(OI)(CI)(M)")
                self._grant(sid, probe_stage / "tmp", "(OI)(CI)(M)")
                script = "import sys; sys.exit(0)"
                run = self._spawn_and_wait(
                    arguments=[str(self.python_executable), "-I", "-B", "-c", script],
                    stage=probe_stage, sid=sid, limits=replace(self.limits,
                                                               wall_seconds=10.0),
                    cancel_event=None)
                detail["probeExit"] = run.exit_code
                if run.exit_code != 0:
                    discard()
                    return _Capability(
                        IsolationInfo(MODE_JOB_ONLY, False,
                                      ("appcontainer_launch_failed",), detail),
                        error={"code": "ISOLATION_APPCONTAINER_UNAVAILABLE",
                               "message": "AppContainer child could not run Python "
                                          f"(exit {run.exit_code})."})
            finally:
                self._cleanup_stage(probe_stage)
            return _Capability(
                IsolationInfo(MODE_APPCONTAINER, True, (), detail),
                container_sid=sid, profile_name=name, appcontainer_ok=True,
                runtime_grants=grants, created_profile=created)
        except SandboxError as error:
            discard()
            detail["error"] = error.to_dict()
            return _Capability(IsolationInfo(MODE_JOB_ONLY, False,
                                             ("appcontainer_unavailable",), detail),
                               error=error.to_dict())
        except OSError as error:  # pragma: no cover - defensive
            discard()
            detail["error"] = {"code": "ISOLATION_UNAVAILABLE", "message": str(error)}
            return _Capability(IsolationInfo(MODE_JOB_ONLY, False,
                                             ("appcontainer_unavailable",), detail),
                               error={"code": "ISOLATION_UNAVAILABLE",
                                      "message": str(error)})

    # -- grants ---------------------------------------------------------

    @staticmethod
    def _run_icacls(path: Path, grant: Optional[str] = None,
                    remove: Optional[str] = None) -> bool:
        args = ["icacls", str(path)]
        if grant:
            args += ["/grant", grant]
        if remove:
            args += ["/remove", remove]
        try:
            completed = subprocess.run(args, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, timeout=60)
        except (OSError, subprocess.SubprocessError):  # pragma: no cover - defensive
            return False
        return completed.returncode == 0

    def _ensure_runtime_grants(self, sid: str) -> list[str]:
        granted: list[str] = []
        for path in (Path(sys.base_prefix), self.core_python):
            if not path.is_dir():
                continue
            if self._acl_has_sid(path, sid):
                granted.append(str(path))
                continue
            if self._run_icacls(path, f"*{sid}:(OI)(CI)RX"):
                granted.append(str(path))
        if self.catalog_path.is_file() and not self._acl_has_sid(self.catalog_path, sid):
            self._run_icacls(self.catalog_path, f"*{sid}:RX")
        return granted

    @staticmethod
    def _acl_has_sid(path: Path, sid: str) -> bool:
        """Cheap, non-recursive check that the container SID already has an ACE.

        Granting an inheritable ACE on a large tree (the Python installation)
        propagates to every existing child and can take tens of seconds. The
        profile name is stable, so the SID is stable too; when the ACE is already
        present the grant is skipped and subsequent starts are fast.
        """

        try:
            completed = subprocess.run(["icacls", str(path)], capture_output=True,
                                       timeout=30)
        except (OSError, subprocess.SubprocessError):  # pragma: no cover - defensive
            return False
        # icacls writes localized bytes even when Python runs in UTF-8 mode.
        # Only match the ASCII SID of an ACE, never a prefix or a path.
        if completed.returncode or not completed.stdout or not sid:
            return False
        pattern = rb"(?:^|\s)" + re.escape(sid.encode("ascii")) + rb":"
        return re.search(pattern, completed.stdout, re.IGNORECASE) is not None

    def _grant(self, sid: str, path: Path, rights: str) -> None:
        if not self._run_icacls(path, f"*{sid}:{rights}"):
            raise SandboxError("ISOLATION_GRANT_FAILED",
                               f"could not grant execution access to {path}.")

    def _revoke(self, sid: str, path: Path) -> None:
        self._run_icacls(path, remove=f"*{sid}")

    # -- staging --------------------------------------------------------

    def _staging_root(self) -> Path:
        self.work_root.mkdir(parents=True, exist_ok=True)
        return self.work_root

    def _prepare_stage(self, task: Mapping[str, Any]) -> Path:
        stage = Path(tempfile.mkdtemp(prefix="anae-exec-", dir=self._staging_root()))
        for name in ("input", "output", "tmp"):
            (stage / name).mkdir(parents=True, exist_ok=True)
        payload = json.dumps(task, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(payload) > self.limits.max_task_bytes:
            self._cleanup_stage(stage)
            raise SandboxError("EXECUTION_TASK_TOO_LARGE",
                               f"execution task is larger than "
                               f"{self.limits.max_task_bytes} bytes.")
        (stage / "input" / "task.json").write_bytes(payload)
        # The runner lives inside the read-only input grant so the AppContainer
        # child can open it; it is never writable by the child.
        runner = stage / "input" / "execution_runner.py"
        runner.write_bytes(self.runner_path.read_bytes())
        return stage

    def _cleanup_stage(self, stage: Path) -> bool:
        import shutil

        for _ in range(3):
            try:
                shutil.rmtree(stage, ignore_errors=False)
                return True
            except OSError:
                time.sleep(0.05)
        # Fall back to best effort; leftovers are reported by the caller.
        shutil.rmtree(stage, ignore_errors=True)
        return not stage.exists()

    # -- child process --------------------------------------------------

    def _child_environment(self, stage: Path) -> dict[str, str]:
        env: dict[str, str] = {}
        for key, value in os.environ.items():
            if _ENV_BLOCKED.search(key):
                continue
            env[key] = value
        # The environment block must carry per-drive current-directory entries
        # and the profile variables, otherwise CreateProcessAsUser fails with
        # ERROR_ENVVAR_NOT_FOUND (203). Sensitive names stay filtered out.
        for drive in {p.drive for p in (self.python_executable, stage, self.core_python)
                      if p.drive}:
            env[f"={drive}"] = drive + "\\"
        env.update({
            "TEMP": str(stage / "tmp"),
            "TMP": str(stage / "tmp"),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
        })
        return env

    def _spawn_and_wait(self, *, arguments: Sequence[str], stage: Path,
                        sid: Optional[str], limits: ExecutionLimits,
                        cancel_event: Optional[Any]) -> IsolatedRunResult:
        started = time.monotonic()
        stdout_read, stdout_write = _Win.create_pipe()
        stderr_read, stderr_write = _Win.create_pipe()
        job = None
        process = None
        thread = None
        token = None
        try:
            token = _Win.lowbox_token(_Win.string_to_sid(sid))[1] if sid else None
            if sid and not token:
                raise SandboxError("ISOLATION_TOKEN_UNAVAILABLE",
                                   "lowbox token creation failed at runtime.")
            command = subprocess.list2cmdline(list(arguments))
            launched = _Win.launch(
                command=command,
                application=str(arguments[0]),
                environment=self._child_environment(stage),
                cwd=str(stage / "output"),
                stdout_handle=stdout_write,
                stderr_handle=stderr_write,
                token=token,
                container_sid=_Win.string_to_sid(sid) if sid else None,
                suspended=True,
            )
            process = launched["process"]
            thread = launched["thread"]
            job = _Win.create_job(limits)
            if not _Win.assign_job(job, process):
                raise SandboxError("EXECUTION_JOB_FAILED",
                                   "could not assign the execution process to its job.")
            _Win.close(stdout_write)
            stdout_write = 0
            _Win.close(stderr_write)
            stderr_write = 0
            _Win.resume(thread)
            deadline = started + limits.wall_seconds
            stdout_data = bytearray()
            stderr_data = bytearray()
            timed_out = False
            limit_hit: Optional[str] = None
            truncated = False
            exited = False
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    limit_hit = "cancelled"
                    _Win.terminate_job(job)
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    limit_hit = "wall_clock"
                    _Win.terminate_job(job)
                    break
                for handle, sink, name in ((stdout_read, stdout_data, "stdout"),
                                           (stderr_read, stderr_data, "stderr")):
                    available = _Win.peek_pipe(handle)
                    if available < 0:
                        continue
                    if available == 0:
                        continue
                    budget = limits.max_output_bytes - len(stdout_data) - len(stderr_data)
                    if budget <= 0:
                        truncated = True
                        limit_hit = limit_hit or "output"
                        _Win.terminate_job(job)
                        break
                    chunk = _Win.read_pipe(handle, min(available, 8192, budget))
                    if chunk:
                        sink.extend(chunk)
                if limit_hit == "output":
                    break
                if _Win.wait(process, 20) != _Win.WAIT_TIMEOUT:
                    exited = True
                    break
            if not exited and not timed_out and limit_hit is None:
                # Defensive: never leave a child behind if the loop ended oddly.
                _Win.terminate_job(job)
            elif limit_hit is not None:
                _Win.wait(process, 2000)
            # Drain whatever is left after exit/kill, still bounded.
            for handle, sink in ((stdout_read, stdout_data), (stderr_read, stderr_data)):
                while True:
                    available = _Win.peek_pipe(handle)
                    if available <= 0:
                        break
                    budget = limits.max_output_bytes - len(stdout_data) - len(stderr_data)
                    if budget <= 0:
                        truncated = True
                        break
                    chunk = _Win.read_pipe(handle, min(available, 8192, budget))
                    if not chunk:
                        break
                    sink.extend(chunk)
            wall_ms = int((time.monotonic() - started) * 1000)
            exit_code = _Win.exit_code(process)
            accounting = _Win.job_accounting(job) if job else {}
            peak_memory = _Win.job_peak_memory(job) if job else 0
            if exit_code == 0xC0000044:
                limit_hit = limit_hit or "cpu"
            elif exit_code == 0xC000013A and limit_hit is None:
                limit_hit = "terminated"
            diagnostic = None
            if timed_out:
                diagnostic = {"code": "LIMIT_WALL_CLOCK_EXCEEDED",
                              "message": f"execution exceeded {limits.wall_seconds:g}s."}
            elif limit_hit == "cpu":
                diagnostic = {"code": "LIMIT_CPU_EXCEEDED",
                              "message": f"execution exceeded {limits.cpu_seconds}s CPU."}
            elif limit_hit == "output":
                diagnostic = {"code": "LIMIT_OUTPUT_EXCEEDED",
                              "message": "execution output exceeded the allowed size."}
            elif limit_hit == "cancelled":
                diagnostic = {"code": "CANCELLED", "message": "execution was cancelled."}
            elif exit_code != 0:
                diagnostic = {"code": "EXECUTION_CRASHED",
                              "message": f"execution process exited with 0x{exit_code:08X}."
                              if isinstance(exit_code, int) else "execution process crashed."}
            return IsolatedRunResult(
                ok=exit_code == 0 and diagnostic is None,
                mode=MODE_APPCONTAINER if sid else MODE_JOB_ONLY,
                isolation=IsolationInfo(MODE_APPCONTAINER if sid else MODE_JOB_ONLY,
                                        bool(sid)),
                exit_code=exit_code,
                timed_out=timed_out,
                limit_hit=limit_hit,
                truncated=truncated,
                stdout=bytes(stdout_data).decode("utf-8", "replace"),
                stderr=bytes(stderr_data).decode("utf-8", "replace"),
                wall_ms=wall_ms,
                cpu_ms=int(accounting.get("cpuMs") or 0),
                peak_memory_bytes=int(peak_memory or 0),
                diagnostic=diagnostic,
            )
        finally:
            for handle in (stdout_write, stderr_write):
                _Win.close(handle)
            for handle in (stdout_read, stderr_read):
                _Win.close(handle)
            if token is not None:
                _Win.close(token)
            if process is not None:
                _Win.close(process)
            if thread is not None:
                _Win.close(thread)
            if job is not None:
                _Win.close(job)

    # -- public run -----------------------------------------------------

    def run_task(self, task: Mapping[str, Any], *,
                 cancel_event: Optional[Any] = None) -> tuple[IsolatedRunResult, Optional[dict]]:
        """Stage and execute one task; returns (run result, parsed result JSON)."""

        isolation = self.capability()
        if isolation.mode == MODE_UNAVAILABLE:
            error = (self._capability.error if self._capability else None) or {
                "code": "ISOLATION_UNAVAILABLE",
                "message": "execution isolation is unavailable; refusing to run."}
            return IsolatedRunResult(
                ok=False, mode=MODE_UNAVAILABLE, isolation=isolation,
                diagnostic=error), None
        stage = self._prepare_stage(task)
        sid = self._capability.container_sid if isolation.mode == MODE_APPCONTAINER else None
        try:
            if sid:
                for name, rights in (("input", "(OI)(CI)RX"), ("output", "(OI)(CI)(M)"),
                                     ("tmp", "(OI)(CI)(M)")):
                    self._grant(sid, stage / name, rights)
            arguments = [
                str(self.python_executable), "-I", "-B",
                str(stage / "input" / "execution_runner.py"),
                str(stage / "input" / "task.json"),
                str(stage / "output" / "result.json"),
                "--core", str(self.core_python),
                "--catalog", str(self.catalog_path),
                "--max-result-bytes", str(self.limits.max_result_bytes),
            ]
            run = self._spawn_and_wait(arguments=arguments, stage=stage, sid=sid,
                                       limits=self.limits, cancel_event=cancel_event)
            run.isolation = IsolationInfo(
                isolation.mode, isolation.verified, isolation.warnings, isolation.detail)
            result_path = stage / "output" / "result.json"
            parsed: Optional[dict] = None
            if run.ok and result_path.is_file():
                raw = result_path.read_bytes()
                if len(raw) > self.limits.max_result_bytes:
                    run.ok = False
                    run.diagnostic = {"code": "EXECUTION_RESULT_TOO_LARGE",
                                      "message": "execution result exceeded the allowed size."}
                else:
                    try:
                        parsed = json.loads(raw.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        run.ok = False
                        run.diagnostic = {"code": "EXECUTION_RESULT_INVALID",
                                          "message": "execution result is not valid JSON."}
            elif run.ok:
                run.ok = False
                run.diagnostic = {"code": "EXECUTION_RESULT_MISSING",
                                  "message": "execution finished without a result file."}
            cleanup_ok = self._cleanup_stage(stage)
            run.cleanup_ok = cleanup_ok
            if not cleanup_ok:
                run.diagnostic = run.diagnostic or {
                    "code": "CLEANUP_LEFTOVERS",
                    "message": "some execution staging files could not be removed."}
            return run, parsed
        finally:
            if sid:
                for name in ("input", "output", "tmp"):
                    self._revoke(sid, stage / name)

    # -- lifecycle ------------------------------------------------------

    def close(self) -> None:
        """Release the sandbox.

        The AppContainer profile and its read-only Python-runtime grants are
        intentionally kept between service starts: the profile name is stable,
        so the container SID is stable and re-granting a large runtime tree (which
        can take tens of seconds on Windows) only happens once per machine. Set
        ``ANAE_EXECUTION_CLEANUP_PROFILE=1`` for a strict cleanup (tests that
        assert no ACL changes, or uninstall flows).
        """

        capability = self._capability
        self._capability = None
        if capability is None:
            return
        cleanup = os.environ.get("ANAE_EXECUTION_CLEANUP_PROFILE", "0").strip().lower()
        if cleanup not in ("1", "true", "yes", "on"):
            return
        if capability and capability.created_profile and capability.profile_name:
            try:
                _Win.delete_profile(capability.profile_name)
            except Exception:  # pragma: no cover - defensive
                pass
            if capability.container_sid:
                for path in capability.runtime_grants:
                    try:
                        self._revoke(capability.container_sid, Path(path))
                    except Exception:  # pragma: no cover - defensive
                        pass
