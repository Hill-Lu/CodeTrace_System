"""Small native Windows integrations; preserve standard error severity symbols."""
import ctypes


def refresh_shell_icon(path):
    shell = ctypes.windll.shell32
    shell.SHChangeNotify.argtypes = [ctypes.c_long, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    shell.SHChangeNotify(0x2000, 0x2005, ctypes.c_wchar_p(str(path)), None)
    shell.SHChangeNotify(0x08000000, 0, None, None)


def show_error(text, title="CodeTrace System"):
    user, kernel = ctypes.windll.user32, ctypes.windll.kernel32
    pointer = ctypes.c_void_p
    kernel.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    kernel.GetModuleHandleW.restype = pointer
    user.LoadImageW.argtypes = [pointer, pointer, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user.LoadImageW.restype = pointer
    icon = user.LoadImageW(kernel.GetModuleHandleW(None), pointer(1), 0, 0, 0, 0x8040)
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t)
    user.CallNextHookEx.argtypes = [pointer, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t]
    user.CallNextHookEx.restype = ctypes.c_ssize_t
    user.SendMessageW.argtypes = [pointer, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    user.SendMessageW.restype = ctypes.c_ssize_t
    def activate(code, window, extra):
        if code == 5 and icon:
            user.SendMessageW(window, 0x80, 0, icon)
            user.SendMessageW(window, 0x80, 1, icon)
        return user.CallNextHookEx(None, code, window, extra)
    callback = callback_type(activate)
    user.SetWindowsHookExW.argtypes = [ctypes.c_int, callback_type, pointer, ctypes.c_ulong]
    user.SetWindowsHookExW.restype = pointer
    user.UnhookWindowsHookEx.argtypes = [pointer]
    hook = user.SetWindowsHookExW(5, callback, None, kernel.GetCurrentThreadId())
    try:
        user.MessageBoxW(None, text, title, 16)
    finally:
        if hook:
            user.UnhookWindowsHookEx(hook)
