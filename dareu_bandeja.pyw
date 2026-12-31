"""Icono de bateria y luces para teclados Dareu junto al reloj de Windows.

Doble clic para abrirlo. Solo cambia las luces cuando se elige algo en el menu.
"""
import ctypes as C
import os
import sys
import threading
import time
import winreg
from ctypes import wintypes as W

from dareu import EFFECTS, DareuError, Keyboard, log_battery, next_effect

# Si el teclado sigue en 2.4G, Windows no nota el cable: hay que preguntar a menudo
INTERVAL = 60   # segundos
PLUGGED = 5     # con el cable puesto, para ver pronto que se quita
LOW = 20        # porcentaje del aviso
HOVER = 10      # antiguedad minima para releer al pasar el raton
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "DareuBateria"

WM_DESTROY, WM_CLOSE, WM_TIMER = 0x02, 0x10, 0x113
# Al enchufar o quitar el cable el teclado tarda unos 8 s en cambiar de modo, y
# mientras tanto puede no responder: se lee varias veces
PLUG_READS, PLUG_WAIT = 8, 2

WM_MOUSEMOVE, WM_LBUTTONUP, WM_RBUTTONUP = 0x200, 0x202, 0x205
WM_DEVICECHANGE = 0x219
WM_TRAY, WM_RESULT = 0x8001, 0x8002
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 1, 2, 4, 16
MF_GRAYED, MF_CHECKED, MF_SEPARATOR = 1, 8, 0x800
MF_POPUP = 0x10

EFFECT_IDS = {v[0]: k for k, v in EFFECTS.items()}
ACCENTS = {"respiracion": "respiración", "reunion": "reunión", "ondulacion": "ondulación",
           "rotacion": "rotación", "onda-arcoiris": "onda arcoíris", "escaner": "escáner",
           "reactivo-area": "reactivo por área", "reactivo-linea": "reactivo por línea",
           "corazon": "corazón"}
COLORS = [("Blanco", "ffffff"), ("Rojo", "ff0000"), ("Naranja", "ff8000"), ("Amarillo", "ffff00"),
          ("Verde", "00ff00"), ("Cian", "00ffff"), ("Azul", "0000ff"), ("Morado", "8000ff"),
          ("Rosa", "ff0080")]
LEVELS = (100, 80, 60, 40, 20, 0)
CHARGING = (16, 124, 16)  # fondo del icono mientras carga
WAKE_LEVEL = 60  # brillo al elegir un efecto con la luz apagada

u32 = C.WinDLL("user32", use_last_error=True)
g32 = C.WinDLL("gdi32", use_last_error=True)
s32 = C.WinDLL("shell32", use_last_error=True)
k32 = C.WinDLL("kernel32", use_last_error=True)
cd32 = C.WinDLL("comdlg32")
WNDPROC = C.WINFUNCTYPE(C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class WNDCLASS(C.Structure):
    _fields_ = [("style", W.UINT), ("proc", WNDPROC), ("cls_extra", C.c_int), ("wnd_extra", C.c_int),
                ("instance", W.HINSTANCE), ("icon", W.HICON), ("cursor", W.HANDLE),
                ("background", W.HBRUSH), ("menu", W.LPCWSTR), ("name", W.LPCWSTR)]


class NOTIFYICONDATA(C.Structure):
    _fields_ = [("size", W.DWORD), ("hwnd", W.HWND), ("id", W.UINT), ("flags", W.UINT),
                ("message", W.UINT), ("icon", W.HICON), ("tip", W.WCHAR * 128),
                ("state", W.DWORD), ("state_mask", W.DWORD), ("info", W.WCHAR * 256),
                ("version", W.UINT), ("title", W.WCHAR * 64), ("info_flags", W.DWORD),
                ("guid", C.c_ubyte * 16), ("balloon_icon", W.HICON)]


class BITMAPINFO(C.Structure):
    _fields_ = [("size", W.DWORD), ("width", W.LONG), ("height", W.LONG), ("planes", W.WORD),
                ("bits", W.WORD), ("compression", W.DWORD), ("image", W.DWORD), ("xppm", W.LONG),
                ("yppm", W.LONG), ("used", W.DWORD), ("important", W.DWORD), ("colors", W.DWORD * 3)]


class ICONINFO(C.Structure):
    _fields_ = [("is_icon", W.BOOL), ("x", W.DWORD), ("y", W.DWORD), ("mask", W.HBITMAP),
                ("color", W.HBITMAP)]


class CHOOSECOLOR(C.Structure):
    _fields_ = [("size", W.DWORD), ("owner", W.HWND), ("instance", W.HWND), ("rgb", W.DWORD),
                ("custom", C.c_void_p), ("flags", W.DWORD), ("data", W.LPARAM),
                ("hook", C.c_void_p), ("template", W.LPCWSTR)]


def _proto(function, restype, *argtypes):
    function.restype, function.argtypes = restype, argtypes


P = C.c_void_p
_proto(k32.GetModuleHandleW, W.HMODULE, W.LPCWSTR)
_proto(k32.CreateMutexW, W.HANDLE, P, W.BOOL, W.LPCWSTR)
_proto(u32.RegisterClassW, W.ATOM, P)
_proto(u32.CreateWindowExW, W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int,
       C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, P)
_proto(u32.DefWindowProcW, C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
_proto(u32.DestroyWindow, W.BOOL, W.HWND)
_proto(u32.PostMessageW, W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
_proto(u32.GetMessageW, C.c_int, P, W.HWND, W.UINT, W.UINT)
_proto(u32.DispatchMessageW, C.c_ssize_t, P)
_proto(u32.SetTimer, C.c_size_t, W.HWND, C.c_size_t, W.UINT, P)
_proto(u32.SetForegroundWindow, W.BOOL, W.HWND)
_proto(u32.GetCursorPos, W.BOOL, P)
_proto(u32.CreatePopupMenu, W.HMENU)
_proto(u32.AppendMenuW, W.BOOL, W.HMENU, W.UINT, C.c_size_t, W.LPCWSTR)
_proto(u32.TrackPopupMenu, C.c_int, W.HMENU, W.UINT, C.c_int, C.c_int, C.c_int, W.HWND, P)
_proto(u32.DestroyMenu, W.BOOL, W.HMENU)
_proto(u32.CreateIconIndirect, W.HICON, P)
_proto(u32.DestroyIcon, W.BOOL, W.HICON)
_proto(u32.DrawTextW, C.c_int, W.HDC, W.LPCWSTR, C.c_int, P, W.UINT)
_proto(cd32.ChooseColorW, W.BOOL, P)
_proto(s32.Shell_NotifyIconW, W.BOOL, W.DWORD, P)
_proto(g32.CreateCompatibleDC, W.HDC, W.HDC)
_proto(g32.CreateDIBSection, W.HBITMAP, W.HDC, P, W.UINT, P, W.HANDLE, W.DWORD)
_proto(g32.CreateBitmap, W.HBITMAP, C.c_int, C.c_int, W.UINT, W.UINT, P)
_proto(g32.CreateFontW, W.HFONT, *[C.c_int] * 5, *[W.DWORD] * 8, W.LPCWSTR)
_proto(g32.GetTextExtentPoint32W, W.BOOL, W.HDC, W.LPCWSTR, C.c_int, P)
_proto(g32.SelectObject, W.HGDIOBJ, W.HDC, W.HGDIOBJ)
_proto(g32.SetTextColor, W.DWORD, W.HDC, W.DWORD)
_proto(g32.SetBkMode, C.c_int, W.HDC, C.c_int)
_proto(g32.DeleteObject, W.BOOL, W.HGDIOBJ)
_proto(g32.DeleteDC, W.BOOL, W.HDC)


class LowBattery:
    """Avisa una sola vez por descarga, como el indicador de GNOME."""

    def __init__(self):
        self.warned = False

    def check(self, percent, charging):
        if charging or percent is None or percent > LOW:
            self.warned = False
            return False
        first, self.warned = not self.warned, True
        return first


def describe(state, error):
    """Texto al pasar el raton: conserva el ultimo valor si el teclado duerme."""
    if not state:
        return error or "Leyendo…"
    percent = "batería desconocida" if state["bateria"] is None else f"{state['bateria']}%"
    text = f"{state['teclado']}: {percent}{' · cargando' if state['cargando'] else ''}"
    return text + (" (última lectura)" if error else "")


def next_read(state, error):
    return PLUGGED if state and state["cargando"] and not error else INTERVAL


def light_taskbar():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return bool(winreg.QueryValueEx(key, "SystemUsesLightTheme")[0])
    except OSError:
        return False


def icon_color(state, error, light):
    if error or not state or state["bateria"] is None:
        return (110, 110, 110) if light else (150, 150, 150)
    if state["cargando"]:
        return (255, 255, 255)  # sobre fondo verde
    if state["bateria"] <= LOW:
        return (196, 43, 28) if light else (255, 110, 100)
    return (0, 0, 0) if light else (255, 255, 255)


def draw(text, rgb, size, back=None):
    """Pixeles BGRA del icono. GDI no escribe alfa: se dibuja en blanco sobre negro
    y el brillo de cada pixel pasa a ser su opacidad."""
    dc = g32.CreateCompatibleDC(None)
    info = BITMAPINFO(size=40, width=size, height=-size, planes=1, bits=32)
    bits = C.c_void_p()
    bitmap = g32.CreateDIBSection(dc, C.byref(info), 0, C.byref(bits), None, 0)
    old = g32.SelectObject(dc, bitmap), None
    extent = W.SIZE()
    for height in range(size, 5, -1):  # la letra mas grande que quepa a lo ancho
        font = g32.CreateFontW(-height, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 4, 0, "Segoe UI")
        previous = g32.SelectObject(dc, font)
        old = old[0], old[1] or previous
        g32.GetTextExtentPoint32W(dc, text, len(text), C.byref(extent))
        if extent.cx < size:
            break
        g32.SelectObject(dc, old[1])
        g32.DeleteObject(font)
    g32.SetTextColor(dc, 0xFFFFFF)
    g32.SetBkMode(dc, 1)
    # Centrado, en una linea y sin recortar
    u32.DrawTextW(dc, text, -1, C.byref(W.RECT(-size, -size, 2 * size, 2 * size)), 0x1 | 0x4 | 0x20 | 0x100)
    g32.GdiFlush()
    raw = C.string_at(bits, size * size * 4)
    for obj in old:
        g32.SelectObject(dc, obj)
    g32.DeleteObject(font)
    g32.DeleteObject(bitmap)
    g32.DeleteDC(dc)
    alphas = [max(raw[i:i + 3]) for i in range(0, len(raw), 4)]
    r, g, b = rgb
    if not back:
        return b"".join(bytes((b, g, r, a)) for a in alphas)
    return b"".join(bytes([(f * a + k * (255 - a)) // 255 for f, k in zip((b, g, r), back[::-1])] + [255])
                    for a in alphas)


def make_icon(text, rgb, size, back=None):
    color = g32.CreateBitmap(size, size, 1, 32, draw(text, rgb, size, back))
    mask = g32.CreateBitmap(size, size, 1, 1, bytes((size + 15) // 16 * 2 * size))
    icon = u32.CreateIconIndirect(C.byref(ICONINFO(True, 0, 0, mask, color)))
    g32.DeleteObject(color)
    g32.DeleteObject(mask)
    return icon


def autostart_command():
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return f'"{pythonw}" "{os.path.abspath(__file__)}"'


def autostart_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, RUN_NAME)[0] == autostart_command()
    except OSError:
        return False


def set_autostart(enabled):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, autostart_command())
        else:
            winreg.DeleteValue(key, RUN_NAME)


def label(effect):
    return ACCENTS.get(effect, effect.replace("-", " ")).capitalize()


def menu_items(state, error, autostart):
    """Menu como datos: (texto, accion, marcado); accion None = texto gris,
    lista = submenu; un elemento None es un separador."""
    items = [(describe(state, error), None, False)]
    if state and error:
        items.append((error, None, False))
    if state:
        effect, colors, level = state["efecto"], state["colores"], state["brillo"]
        _, has_speed, max_colors = EFFECTS.get(EFFECT_IDS.get(effect), ("", False, 0))
        current = colors[0].lstrip("#") if len(colors) == 1 else None
        rainbow = max_colors and effect != "fijo"
        items += [
            None,
            (f"Efecto: {label(effect)}",
             [(label(e), ("efecto", e), e == effect) for e in state["efectos"]], False),
            ("Color", [(name, ("color", c), c == current) for name, c in COLORS]
             + [None, ("Arcoíris", ("color", "") if rainbow else None, bool(rainbow and not colors)),
                ("Otro…", ("otro", current or "ffffff"), False)], False),
            ("Velocidad", [(name, ("velocidad", v), v == state["velocidad"]) for v, name in
                           ((1, "Lenta"), (2, "Media"), (3, "Rápida"))] if has_speed else None, False),
            (f"Brillo: {level}%" if level else "Brillo: apagado",
             [(f"{v}%" if v else "Apagado", ("brillo", v), v == level) for v in LEVELS], False),
        ]
    return items + [None, ("Actualizar", ("actualizar",), False),
                    ("Iniciar con Windows", ("inicio",), autostart), ("Salir", ("salir",), False)]


def apply(kb, action):
    """Aplica una accion de luz del menu."""
    kind, value = action
    if kind == "brillo":
        return kb.set_brightness(round(value * 255 / 100))
    now = kb.effect()
    if kind == "efecto":
        new = next_effect(now, EFFECT_IDS[value])
    elif kind == "velocidad":
        new = next_effect(now, now.effect, now.colors, value)
    else:
        colors = [tuple(bytes.fromhex(value))] if value else []
        # Un efecto sin color propio (neon) pasa a fijo al elegir uno
        keep = EFFECTS.get(now.effect, ("", False, 0))[2] > 0
        new = next_effect(now, now.effect if keep else 1, colors)
    kb.set_effect(new)
    if not kb.brightness():
        kb.set_brightness(round(WAKE_LEVEL * 255 / 100))


def read_state(action=None):
    with Keyboard.open() as kb:
        if action:
            apply(kb, action)
        return kb.state() | {"efectos": [EFFECTS[e][0] for e in kb.effects()]}


class Tray:
    def __init__(self, read=read_state, log=log_battery):
        self.read, self.log = read, log
        self.state = self.error = self.result = None
        self.busy, self.low = False, LowBattery()
        self.action = self.pending = None
        self.in_menu, self.read_at = False, 0.0
        self.plug_reads = 0  # lecturas pendientes tras un cambio USB
        self.custom = (W.DWORD * 16)(*[0xFFFFFF] * 16)
        self.icon = None
        self.size = u32.GetSystemMetrics(49)  # SM_CXSMICON
        self.proc = WNDPROC(self._message)  # la referencia debe seguir viva
        instance = k32.GetModuleHandleW(None)
        cls = WNDCLASS(proc=self.proc, instance=instance, name="DareuBandeja")
        if not u32.RegisterClassW(C.byref(cls)):
            raise C.WinError(C.get_last_error())
        # Explorer lo difunde al arrancar o reiniciarse: hay que volver a poner el icono
        self.taskbar_created = u32.RegisterWindowMessageW("TaskbarCreated")
        self.hwnd = u32.CreateWindowExW(0, cls.name, "Batería Dareu", 0, 0, 0, 0, 0,
                                        None, None, instance, None)
        if not self.hwnd:
            raise C.WinError(C.get_last_error())
        self._show(NIM_ADD)
        self.refresh()

    def run(self):
        msg = W.MSG()
        while u32.GetMessageW(C.byref(msg), None, 0, 0) > 0:
            u32.DispatchMessageW(C.byref(msg))

    def refresh(self, action=None):
        """Lee el teclado y, si se indica, aplica antes una accion de luz."""
        if self.busy:
            self.pending = action or self.pending
            return
        self.busy, self.action = True, action
        threading.Thread(target=self._read, args=(action,), daemon=True).start()

    def _read(self, action):
        # Fuera del hilo de la ventana: un teclado dormido tarda en dar error
        try:
            state = self.read(action)
            self.result = state, None
        except DareuError as e:
            self.result = None, str(e)
        except Exception as e:
            self.result = None, f"error inesperado: {e}"
        else:
            try:
                self.log(state)
            except OSError:
                pass  # el historial es opcional
        u32.PostMessageW(self.hwnd, WM_RESULT, 0, 0)

    def _finish(self):
        self.busy, self.read_at = False, time.monotonic()
        state, error = self.result
        if error and self.state and self.plug_reads and not self.action:
            return  # cambiando de modo: aun quedan lecturas
        self.error = error
        self.state = state or self.state
        self._show(NIM_MODIFY)
        if state and self.low.check(state["bateria"], state["cargando"]):
            self._notify("Batería baja del teclado", f"Queda un {state['bateria']}%. Conecta el cable.")
        if self.error and self.action:
            self._notify("No se pudo cambiar la luz", self.error)
        if self.pending:
            action, self.pending = self.pending, None
            self.refresh(action)
        u32.SetTimer(self.hwnd, 1, next_read(self.state, self.error) * 1000, None)

    def _data(self, flags):
        return NOTIFYICONDATA(size=C.sizeof(NOTIFYICONDATA), hwnd=self.hwnd, id=1, flags=flags)

    def _show(self, action):
        percent = self.state and self.state["bateria"]
        icon = make_icon("?" if percent is None else str(percent),
                         icon_color(self.state, self.error, light_taskbar()), self.size,
                         CHARGING if self.state and self.state["cargando"] and not self.error else None)
        data = self._data(NIF_MESSAGE | NIF_ICON | NIF_TIP)
        data.message, data.icon, data.tip = WM_TRAY, icon, describe(self.state, self.error)[:127]
        s32.Shell_NotifyIconW(action, C.byref(data))
        if self.icon:
            u32.DestroyIcon(self.icon)
        self.icon = icon

    def _notify(self, title, text):
        data = self._data(NIF_INFO)
        data.title, data.info, data.info_flags = title, text, 2  # NIIF_WARNING
        s32.Shell_NotifyIconW(NIM_MODIFY, C.byref(data))

    def _build(self, items, actions):
        menu = u32.CreatePopupMenu()
        for item in items:
            if item is None:
                u32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
                continue
            text, action, checked = item
            text = text.replace("&", "&&")
            if isinstance(action, list):
                u32.AppendMenuW(menu, MF_POPUP, self._build(action, actions), text)
            else:
                actions.append(action)
                u32.AppendMenuW(menu, (MF_CHECKED if checked else 0) | (0 if action else MF_GRAYED),
                                len(actions), text)
        return menu

    def _menu(self):
        actions = []
        autostart = autostart_enabled()
        menu = self._build(menu_items(self.state, self.error, autostart), actions)
        point = W.POINT()
        u32.GetCursorPos(C.byref(point))
        u32.SetForegroundWindow(self.hwnd)  # sin esto el menu no se cierra al pulsar fuera
        choice = u32.TrackPopupMenu(menu, 0x100 | 0x2, point.x, point.y, 0, self.hwnd, None)
        u32.DestroyMenu(menu)
        if choice:
            self._run_action(actions[choice - 1], autostart)

    def _run_action(self, action, autostart):
        kind = action[0]
        if kind == "actualizar":
            self.refresh()
        elif kind == "inicio":
            try:
                set_autostart(not autostart)
            except OSError as e:
                self._notify("No se pudo cambiar el inicio automático", str(e))
        elif kind == "salir":
            u32.DestroyWindow(self.hwnd)
        elif kind == "otro":
            color = self._choose_color(action[1])
            if color:
                self.refresh(("color", color))
        else:
            self.refresh(action)

    def _choose_color(self, initial):
        # COLORREF guarda los bytes como 0x00BBGGRR
        data = CHOOSECOLOR(size=C.sizeof(CHOOSECOLOR), owner=self.hwnd, flags=0x1 | 0x2,
                           rgb=int.from_bytes(bytes.fromhex(initial), "little"),
                           custom=C.addressof(self.custom))
        if cd32.ChooseColorW(C.byref(data)):
            return data.rgb.to_bytes(4, "little")[:3].hex()

    def _message(self, hwnd, message, wparam, lparam):
        if message == WM_TRAY:
            if lparam in (WM_LBUTTONUP, WM_RBUTTONUP) and not self.in_menu:
                self.in_menu = True
                try:
                    self._menu()
                finally:
                    self.in_menu = False
            elif lparam == WM_MOUSEMOVE and time.monotonic() - self.read_at > HOVER:
                self.refresh()
        elif message == WM_RESULT:
            self._finish()
        elif message == WM_TIMER:
            if wparam == 2:
                self.plug_reads -= 1
                if self.plug_reads <= 0:
                    self.plug_reads = 0
                    u32.KillTimer(hwnd, C.c_size_t(2))
            self.refresh()
        elif message == WM_DEVICECHANGE:
            self.plug_reads = PLUG_READS
            u32.SetTimer(hwnd, 2, PLUG_WAIT * 1000, None)
        elif message == self.taskbar_created:
            self._show(NIM_ADD)
        elif message == WM_DESTROY:
            s32.Shell_NotifyIconW(NIM_DELETE, C.byref(self._data(0)))
            u32.PostQuitMessage(0)
        else:
            return u32.DefWindowProcW(hwnd, message, wparam, lparam)
        return 0


def main():
    mutex = k32.CreateMutexW(None, False, "Local\\dareu-bandeja")
    if not mutex or C.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return
    u32.SetProcessDPIAware()
    Tray().run()


if __name__ == "__main__":
    main()
