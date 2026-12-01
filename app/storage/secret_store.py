"""Windows DPAPI 密钥加密存储，零额外依赖并向后兼容历史明文值。"""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import os


DPAPI_PREFIX = "dpapi:v1:"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


def is_protected(value: str) -> bool:
    return isinstance(value, str) and value.startswith(DPAPI_PREFIX)


def _dpapi_available() -> bool:
    return os.name == "nt" and hasattr(ctypes, "windll")


def _blob_from_bytes(raw: bytes) -> tuple[_DataBlob, ctypes.Array]:
    buffer = ctypes.create_string_buffer(raw, len(raw))
    blob = _DataBlob(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)))
    return blob, buffer


def protect_secret(value: str) -> str:
    """使用当前 Windows 用户凭据加密非空密钥；空值或非 Windows 原样返回。"""
    text = str(value or "")
    if not text or is_protected(text) or not _dpapi_available():
        return text
    raw = text.encode("utf-8")
    in_blob, _keep_alive = _blob_from_bytes(raw)
    out_blob = _DataBlob()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "CodeTrace_System",
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise RuntimeError("Windows DPAPI 加密模型密钥失败")
    try:
        encrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)
    return DPAPI_PREFIX + base64.b64encode(encrypted).decode("ascii")


def unprotect_secret(value: str) -> str:
    """解密 DPAPI 密钥；历史明文值直接透传，保证旧数据库平滑升级。"""
    text = str(value or "")
    if not text or not is_protected(text):
        return text
    if not _dpapi_available():
        raise RuntimeError("当前平台不支持解密 Windows DPAPI 密钥")
    try:
        encrypted = base64.b64decode(text[len(DPAPI_PREFIX):], validate=True)
    except Exception as exc:
        raise RuntimeError("已保存的模型密钥密文格式损坏") from exc
    in_blob, _keep_alive = _blob_from_bytes(encrypted)
    out_blob = _DataBlob()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise RuntimeError("Windows DPAPI 解密模型密钥失败")
    try:
        decrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)
    return decrypted.decode("utf-8")
