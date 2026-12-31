#!/usr/bin/env python3
"""Control de teclados Dareu en Windows: bateria, efectos RGB y brillo.

Probado con un Dareu FLEX 75 (TK53N, pid 0202) a traves del receptor 260d:0042.
Solo usa la biblioteca estandar. Basado en dareu-linux. Protocolo: ver README.md.
"""
import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field, replace

from dareu_win import RECEIVER_PID, HidTransport, find_devices

MODELS = {0x0202: "Dareu FLEX 75", 0x0045: "Dareu EK75", 0x0046: "Dareu EK75 Pro",
          0x0101: "Dareu EK75 (TK51G)"}

GET = 0x80
DEVICE, LIGHTING, POWER = 0, 3, 7
WIRELESS_STATUS = 0x20
ATTRIBUTE, EFFECT, BRIGHTNESS = 1, 2, 3
# Unicas escrituras permitidas. Otras son peligrosas: LIGHTING/4 (color por
# tecla) deja colgado el receptor hasta reconectarlo.
WRITES = {(LIGHTING, EFFECT), (LIGHTING, BRIGHTNESS)}
KEYS = 1  # zona de luz de las teclas

# id: (nombre, admite velocidad, maximo de colores)
EFFECTS = {
    0: ("apagado", False, 0), 1: ("fijo", False, 1), 2: ("respiracion", True, 5),
    3: ("neon", True, 0), 4: ("reactivo", True, 1), 5: ("onda", True, 1),
    6: ("gotas", False, 1), 7: ("reunion", False, 1), 8: ("ondulacion", False, 1),
    9: ("luz-corredora", True, 1), 10: ("rotacion", True, 1), 11: ("estrellas", True, 2),
    12: ("calor", False, 1), 19: ("vuelta", True, 1), 20: ("onda-arcoiris", True, 1),
    21: ("onda-luz", True, 1), 22: ("corriente", True, 1), 24: ("reactivo-area", True, 1),
    25: ("reactivo-linea", True, 1), 26: ("cascada", True, 1), 27: ("escaner", True, 1),
    28: ("latido", True, 1), 29: ("fluxay", True, 1), 30: ("corazon", False, 1),
    31: ("luna", False, 1), 32: ("estrella", False, 1),
}


class DareuError(Exception):
    pass


@dataclass
class Effect:
    effect: int
    speed: int = 0
    colors: list = field(default_factory=list)  # [(r, g, b)]; vacio = arcoiris
    flag: int = 0

    @property
    def name(self):
        return EFFECTS.get(self.effect, (f"efecto-{self.effect}",))[0]


def parse_color(text):
    if not re.fullmatch(r"#?[0-9a-fA-F]{6}", text):
        raise DareuError(f"color no valido: {text!r} (usa RRGGBB, p. ej. ff8000)")
    return tuple(bytes.fromhex(text.lstrip("#")))


def hex_color(rgb):
    return "#%02x%02x%02x" % tuple(rgb)


class Keyboard:
    """Conexion con el teclado. Usar con `with Keyboard.open() as kb:`."""

    def __init__(self, transport, pid):
        self.transport = transport
        self.target, self.pid = 0, pid
        self.wireless = pid == RECEIVER_PID
        if self.wireless:
            p = self._transfer(0, DEVICE, WIRELESS_STATUS | GET, 7)
            for i in range(min(p[0], 5)):
                status, hi, lo = p[1 + 3 * i:4 + 3 * i]
                if status:
                    self.target, self.pid = (i + 1) << 4, hi << 8 | lo
                    break
            else:
                raise DareuError("el receptor no ve ningun teclado: pulsa una tecla "
                                 "y comprueba que este en modo 2.4G")

    @classmethod
    def open(cls):
        devices = find_devices()
        if not devices:
            raise DareuError("no hay ningun teclado ni receptor Dareu conectado")
        error = None
        for path, pid in devices:
            transport = None
            try:
                transport = HidTransport(path)
                return cls(transport, pid)
            except (DareuError, OSError) as e:
                error = error or e
                if transport:
                    transport.close()
        raise error if isinstance(error, DareuError) else DareuError(f"fallo USB: {error}")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.transport.close()

    @property
    def name(self):
        return MODELS.get(self.pid, f"Dareu {self.pid:04x}")

    def _transfer(self, target, cls, cmd, size, profile=0, payload=b""):
        if not cmd & GET and (cls, cmd) not in WRITES:
            raise DareuError(f"escritura no permitida: clase {cls}, comando {cmd}")
        report = bytes([target, size, cls, cmd, profile, 0]) + bytes(payload)
        # El receptor pierde comandos de vez en cuando, sobre todo tras una
        # escritura. Todos son idempotentes, asi que se reenvian.
        try:
            for attempt in range(4):
                time.sleep(0.02 + 0.15 * attempt)
                self.transport.send(report.ljust(64, b"\0"))
                for _ in range(20):  # la respuesta es asincrona
                    time.sleep(0.015)
                    r = self.transport.receive()
                    if r[0] == (target | 2) and r[2] == cls and r[3] == cmd:
                        if not cmd & GET:
                            time.sleep(0.1)  # deja que guarde el cambio
                        return r[6:]
        except OSError as e:
            raise DareuError(f"fallo USB: {e}") from None
        raise DareuError("el teclado no responde (dormido?): pulsa una tecla y reintenta")

    def battery(self):
        """(porcentaje o None, cargando)"""
        status, level, maximum = self._transfer(self.target, POWER, GET, 3)[:3]
        return (min(100, level * 100 // maximum) if maximum else None), status == 1

    def effects(self):
        """Ids de efectos que el firmware admite y esta herramienta conoce."""
        p = self._transfer(self.target, LIGHTING, ATTRIBUTE | GET, 1, 0, [KEYS])
        return [e for e in p[6:6 + p[5]] if e in EFFECTS]

    def effect(self):
        p = self._transfer(self.target, LIGHTING, EFFECT | GET, 1, 1, [KEYS])
        _, effect, flag, speed, n = p[:5]
        return Effect(effect, speed, [tuple(p[5 + 3 * i:8 + 3 * i]) for i in range(min(n, 5))], flag)

    def set_effect(self, e):
        if e.effect not in self.effects():
            raise DareuError(f"este teclado no admite el efecto {e.name!r}")
        _, has_speed, max_colors = EFFECTS[e.effect]
        if len(e.colors) > max_colors:
            raise DareuError(f"{e.name!r} admite como maximo {max_colors} color(es)")
        if e.effect == 1 and not e.colors:
            raise DareuError("'fijo' necesita un color")
        speed = e.speed if has_speed else 0
        if has_speed and speed not in (1, 2, 3):
            raise DareuError("la velocidad va de 1 a 3")
        payload = [KEYS, e.effect, e.flag, speed, len(e.colors)]
        for rgb in e.colors:
            payload += rgb
        self._transfer(self.target, LIGHTING, EFFECT, len(payload), 1, payload)
        now = self.effect()
        if (now.effect, now.colors) != (e.effect, e.colors):
            raise DareuError(f"el teclado no aplico el cambio (informa {now})")

    def brightness(self):
        return self._transfer(self.target, LIGHTING, BRIGHTNESS | GET, 2, 1, [KEYS])[1]

    def set_brightness(self, level):
        """level: 0-255"""
        if not 0 <= level <= 255:
            raise DareuError("brillo fuera de rango")
        self._transfer(self.target, LIGHTING, BRIGHTNESS, 2, 1, [KEYS, level])
        if (now := self.brightness()) != level:
            raise DareuError(f"el teclado no aplico el brillo (informa {now})")

    def state(self):
        percent, charging = self.battery()
        e = self.effect()
        return {"teclado": self.name, "conexion": "2.4G" if self.wireless else "cable",
                "bateria": percent, "cargando": charging, "efecto": e.name,
                "velocidad": e.speed, "colores": [hex_color(c) for c in e.colors],
                "brillo": round(self.brightness() * 100 / 255)}


def log_battery(state):
    """Anota la bateria en un CSV solo cuando cambia. Devuelve la ruta."""
    path = os.path.join(os.environ["LOCALAPPDATA"], "dareu", "bateria.csv")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    percent = "" if state["bateria"] is None else state["bateria"]
    row = f"{percent},{int(state['cargando'])}"
    with open(path, "a+") as f:
        f.seek(0)
        lines = f.read().splitlines()
        if not lines:
            f.write("fecha,porcentaje,cargando\n")
        if not lines or lines[-1].split(",", 1)[1] != row:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')},{row}\n")
    return path


def next_effect(current, effect, colors=None, speed=None):
    """Cambia de efecto conservando color y velocidad cuando es posible."""
    _, has_speed, max_colors = EFFECTS[effect]
    if colors is None:
        colors = current.colors[:max_colors]
        if effect == 1 and not colors:
            colors = [(255, 255, 255)]
    if speed is None:
        speed = current.speed if current.speed in (1, 2, 3) else 2
    return replace(current, effect=effect, colors=colors, speed=speed if has_speed else 0)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="dareu", description="Control de teclados Dareu")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("estado", help="bateria, efecto y brillo (por defecto)")
    p.add_argument("--json", action="store_true")
    p.add_argument("--registrar", action="store_true", help="anota la bateria si cambio")
    sub.add_parser("bateria", help="solo el porcentaje")
    sub.add_parser("efectos", help="lista los efectos que admite el teclado")
    p = sub.add_parser("efecto", help="cambia el efecto")
    p.add_argument("nombre")
    p.add_argument("colores", nargs="*", metavar="RRGGBB")
    p.add_argument("-v", "--velocidad", type=int, choices=(1, 2, 3))
    p.add_argument("--arcoiris", action="store_true", help="multicolor, sin color propio")
    p = sub.add_parser("color", help="color fijo en todo el teclado")
    p.add_argument("color", metavar="RRGGBB")
    p = sub.add_parser("brillo", help="brillo en porcentaje; 0 apaga la luz")
    p.add_argument("porcentaje", type=int, choices=range(101), metavar="0-100")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "efecto":
            ids = {v[0]: k for k, v in EFFECTS.items()}
            if a.nombre not in ids:
                raise DareuError(f"efecto desconocido: {a.nombre!r} (ver 'dareu efectos')")
            if a.arcoiris and a.colores:
                raise DareuError("--arcoiris no se combina con colores")
            colors = [] if a.arcoiris else [parse_color(c) for c in a.colores] or None
        elif a.cmd == "color":
            colors = [parse_color(a.color)]
        with Keyboard.open() as kb:
            if a.cmd == "bateria":
                percent, charging = kb.battery()
                print("desconocida" if percent is None else f"{percent}%", "(cargando)" if charging else "")
            elif a.cmd == "efectos":
                now = kb.effect().effect
                for e in kb.effects():
                    name, speed, n = EFFECTS[e]
                    print("*" if e == now else " ", f"{name:16} colores: {n}  velocidad: {'1-3' if speed else '-'}")
            elif a.cmd == "efecto":
                kb.set_effect(next_effect(kb.effect(), ids[a.nombre], colors, a.velocidad))
            elif a.cmd == "color":
                kb.set_effect(next_effect(kb.effect(), 1, colors))
            elif a.cmd == "brillo":
                kb.set_brightness(round(a.porcentaje * 255 / 100))
            else:
                s = kb.state()
                if getattr(a, "registrar", False):
                    log_battery(s)
                if getattr(a, "json", False):
                    print(json.dumps(s, ensure_ascii=False))
                else:
                    bat = "desconocida" if s["bateria"] is None else f"{s['bateria']}%"
                    print(f"{s['teclado']} ({s['conexion']})")
                    print(f"  bateria  {bat}{' (cargando)' if s['cargando'] else ''}")
                    print(f"  efecto   {s['efecto']}  {' '.join(s['colores']) or 'multicolor'}"
                          + (f"  velocidad {s['velocidad']}" if s["velocidad"] else ""))
                    print(f"  brillo   {s['brillo']}%")
    except DareuError as e:
        sys.exit(f"dareu: {e}")


if __name__ == "__main__":
    main()
