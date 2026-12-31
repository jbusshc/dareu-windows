"""Acceso HID a teclados Dareu en Windows con ctypes. Lo usa dareu.py.

No necesita driver ni permisos de administrador. Windows separa cada interfaz USB
en colecciones; el canal de control del receptor queda en la de "control del
consumidor" (MI_03), asi que se busca por su feature report y no por su nombre.
"""
import ctypes as C
import re
import uuid
from ctypes import wintypes as W

VID = 0x260D
RECEIVER_PID = 0x0042
REPORT = 65  # Report ID (0) + 64 bytes
HIDP_FEATURE = 2
HIDP_SUCCESS = 0x00110000
HID_GUID = (C.c_ubyte * 16)(*uuid.UUID("4d1e55b2-f16f-11cf-88cb-001111000030").bytes_le)

k32 = C.WinDLL("kernel32", use_last_error=True)
hid = C.WinDLL("hid", use_last_error=True)
cfg = C.WinDLL("cfgmgr32")


def _proto(function, restype, *argtypes):
    function.restype, function.argtypes = restype, argtypes


_proto(k32.CreateFileW, W.HANDLE, W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p, W.DWORD, W.DWORD, W.HANDLE)
_proto(k32.CloseHandle, W.BOOL, W.HANDLE)
_proto(k32.CreateMutexW, W.HANDLE, C.c_void_p, W.BOOL, W.LPCWSTR)
_proto(k32.WaitForSingleObject, W.DWORD, W.HANDLE, W.DWORD)
_proto(k32.ReleaseMutex, W.BOOL, W.HANDLE)
_proto(hid.HidD_GetPreparsedData, W.BOOLEAN, W.HANDLE, C.POINTER(C.c_void_p))
_proto(hid.HidD_FreePreparsedData, W.BOOLEAN, C.c_void_p)
_proto(hid.HidP_GetCaps, C.c_ulong, C.c_void_p, C.c_void_p)
for _f in (hid.HidP_GetSpecificValueCaps, hid.HidP_GetSpecificButtonCaps):
    _proto(_f, C.c_ulong, C.c_int, C.c_ushort, C.c_ushort, C.c_ushort, C.c_void_p,
           C.POINTER(C.c_ushort), C.c_void_p)
for _f in (hid.HidD_SetFeature, hid.HidD_GetFeature):
    _proto(_f, W.BOOLEAN, W.HANDLE, C.c_void_p, W.ULONG)
_proto(cfg.CM_Get_Device_Interface_List_SizeW, C.c_ulong, C.POINTER(C.c_ulong), C.c_void_p,
       W.LPCWSTR, C.c_ulong)
_proto(cfg.CM_Get_Device_Interface_ListW, C.c_ulong, C.c_void_p, W.LPCWSTR, C.c_void_p,
       C.c_ulong, C.c_ulong)


def _open(path):
    # Acceso 0: basta para los feature reports, y Windows reserva para si la
    # lectura de teclados y ratones
    handle = k32.CreateFileW(path, 0, 3, None, 3, 0, None)
    if handle == W.HANDLE(-1).value:
        raise C.WinError(C.get_last_error())
    return handle


def _paths():
    size = C.c_ulong()
    if cfg.CM_Get_Device_Interface_List_SizeW(C.byref(size), HID_GUID, None, 0):
        return []
    buf = C.create_unicode_buffer(size.value)
    if cfg.CM_Get_Device_Interface_ListW(HID_GUID, None, buf, size.value, 0):
        return []
    return [p for p in buf[:].split("\0") if p]


def _is_control(path):
    """Feature report de 64 bytes con usage page 0xFF00, igual que en Linux."""
    try:
        handle = _open(path)
    except OSError:
        return False
    data = C.c_void_p()
    try:
        if not hid.HidD_GetPreparsedData(handle, C.byref(data)):
            return False
        caps = (C.c_ushort * 32)()  # HIDP_CAPS; [4] = FeatureReportByteLength
        if hid.HidP_GetCaps(data, caps) != HIDP_SUCCESS or caps[4] != REPORT:
            return False
        for function in (hid.HidP_GetSpecificValueCaps, hid.HidP_GetSpecificButtonCaps):
            count, found = C.c_ushort(64), C.create_string_buffer(64 * 72)
            if function(HIDP_FEATURE, 0xFF00, 0, 0, found, C.byref(count), data) == HIDP_SUCCESS:
                return True
        return False
    finally:
        if data:
            hid.HidD_FreePreparsedData(data)
        k32.CloseHandle(handle)


def find_devices():
    """Devuelve [(ruta, pid)], con los teclados por cable antes que el receptor."""
    found = []
    for path in _paths():
        m = re.search(rf"vid_{VID:04x}&pid_([0-9a-f]{{4}})", path, re.I)
        if m and _is_control(path):
            found.append((path, int(m[1], 16)))
    return sorted(found, key=lambda d: (d[1] == RECEIVER_PID, d[0]))


class HidTransport:
    def __init__(self, path):
        # Un comando a la vez entre la CLI y el icono
        self.mutex = k32.CreateMutexW(None, False, "Local\\dareu-hid")
        if not self.mutex:
            raise C.WinError(C.get_last_error())
        if k32.WaitForSingleObject(self.mutex, 15000) not in (0, 0x80):  # 0x80: abandonado
            k32.CloseHandle(self.mutex)
            raise OSError("otro programa esta usando el teclado")
        try:
            self.handle = _open(path)
        except OSError:
            self._unlock()
            raise

    def _unlock(self):
        k32.ReleaseMutex(self.mutex)
        k32.CloseHandle(self.mutex)

    def send(self, report):
        if not hid.HidD_SetFeature(self.handle, C.create_string_buffer(b"\0" + report, REPORT), REPORT):
            raise C.WinError(C.get_last_error())

    def receive(self):
        buf = C.create_string_buffer(REPORT)
        if not hid.HidD_GetFeature(self.handle, buf, REPORT):
            raise C.WinError(C.get_last_error())
        return buf.raw[1:]

    def close(self):
        k32.CloseHandle(self.handle)
        self._unlock()
