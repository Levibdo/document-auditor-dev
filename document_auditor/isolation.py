"""Linux parser-only syscall restrictions using the system libseccomp.

The listener loads a network filter after binding; the parser additionally
denies subprocess creation. Fail closed. Not a full sandbox.
"""
import ctypes
import errno


def _deny_syscalls(names: tuple[bytes, ...]) -> None:
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_syscall_resolve_name.restype = ctypes.c_int
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    lib.seccomp_rule_add.restype = ctypes.c_int
    lib.seccomp_load.argtypes = [ctypes.c_void_p]
    lib.seccomp_load.restype = ctypes.c_int
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    lib.seccomp_release.restype = None
    allow = 0x7FFF0000
    deny = 0x00050000 | errno.EPERM
    context = lib.seccomp_init(allow)
    if not context:
        raise RuntimeError("syscall filter unavailable")
    try:
        for name in names:
            syscall = lib.seccomp_syscall_resolve_name(name)
            if syscall == -1 or lib.seccomp_rule_add(context, deny, syscall, 0) != 0:
                raise RuntimeError("syscall filter rule unavailable")
        if lib.seccomp_load(context) != 0:
            raise RuntimeError("syscall filter load failed")
    finally:
        lib.seccomp_release(context)

def restrict_listener() -> None:
    """Call after binding and before serving; accepted TCP connections still work.

    Deny new sockets/connect and io_uring. Do not block sendto: TCP sendall
    uses it on accepted connections. No outbound sockets are inherited.
    """
    _deny_syscalls((b"socket", b"socketpair", b"connect", b"io_uring_setup"))


def restrict_worker() -> None:
    """Additional restrictions inherited by the parser before input processing."""
    _deny_syscalls((
        b"socket", b"socketpair", b"connect", b"socketcall", b"sendto",
        b"sendmsg", b"sendmmsg", b"io_uring_setup", b"execve", b"execveat",
        b"fork", b"vfork", b"clone", b"clone3",
    ))
