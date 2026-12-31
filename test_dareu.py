"""Pruebas sin hardware: python -m unittest"""
import os
import tempfile
import unittest
from unittest import mock

import dareu
import dareu_bandeja as tray
from dareu import DareuError, Effect, Keyboard, next_effect


class Fake:
    """Receptor simulado con las respuestas del FLEX 75."""

    def __init__(self, drop=0, paired=True):
        self.drop, self.paired = drop, paired
        self.fx, self.level = [6, 0, 0, 1, 255, 128, 0], 190
        self.sent, self.reply = [], bytes(64)

    def send(self, r):
        assert len(r) == 64
        self.sent.append(r)
        if self.drop:
            self.drop -= 1
            self.reply = bytes(64)
            return
        key, p = (r[2], r[3]), r[6:]
        if key == (0, 0xA0):
            out = [2, int(self.paired), 2, 2, 0, 0, 0]
        elif key == (7, 0x80):
            out = [0, 100, 100, 0]
        elif key == (3, 0x81):
            out = [1, 4, 33, 6, 15, 4, 1, 2, 5, 6]
        else:
            if key == (3, 2):
                self.fx = list(p[1:5 + 3 * p[4]])
            elif key == (3, 3):
                self.level = p[1]
            out = [1] + (self.fx if r[3] & 0x7F == 2 else [self.level])
        self.reply = bytes([r[0] | 2, *r[1:6], *out]).ljust(64, b"\0")

    def receive(self):
        return self.reply

    def close(self):
        pass


@mock.patch.object(dareu.time, "sleep", lambda s: None)
class Tests(unittest.TestCase):
    def kb(self, **kw):
        return Keyboard(Fake(**kw), 0x0042)

    def test_state(self):
        s = self.kb().state()
        self.assertEqual((s["teclado"], s["bateria"], s["efecto"], s["colores"], s["brillo"]),
                         ("Dareu FLEX 75", 100, "gotas", ["#ff8000"], 75))

    def test_set_effect_packet(self):
        kb = self.kb()
        kb.set_effect(Effect(2, 3, [(1, 2, 3), (4, 5, 6)]))
        w = [r for r in kb.transport.sent if not r[3] & 0x80]
        self.assertEqual(w[0][:17], bytes([0x10, 11, 3, 2, 1, 0, 1, 2, 0, 3, 2, 1, 2, 3, 4, 5, 6]))

    def test_retries_dropped_command(self):
        self.assertEqual(self.kb(drop=2).pid, 0x0202)
        with self.assertRaises(DareuError):
            self.kb(drop=99)

    def test_no_keyboard(self):
        with self.assertRaises(DareuError):
            self.kb(paired=False)

    def test_dangerous_write_blocked(self):
        kb = self.kb()
        n = len(kb.transport.sent)
        with self.assertRaises(DareuError):
            kb._transfer(0x10, 3, 4, 9)
        self.assertEqual(len(kb.transport.sent), n)

    def test_invalid_values(self):
        for e in (Effect(28), Effect(1), Effect(2, 9), Effect(6, 0, [(0, 0, 0)] * 2)):
            with self.assertRaises(DareuError):
                self.kb().set_effect(e)
        for c in ("rojo", "#fff", "12345g"):
            with self.assertRaises(DareuError):
                dareu.parse_color(c)

    def test_log_only_changes(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, LOCALAPPDATA=d):
            for level, charging in ((100, True), (100, True), (90, False), (90, False)):
                path = dareu.log_battery({"bateria": level, "cargando": charging})
            with open(path) as f:
                rows = [line.strip().split(",", 1)[1] for line in f]
        self.assertEqual(rows, ["porcentaje,cargando", "100,1", "90,0"])

    def test_next_effect_keeps_color(self):
        self.assertEqual(next_effect(Effect(6, 0, [(1, 2, 3)]), 5), Effect(5, 2, [(1, 2, 3)]))
        self.assertEqual(next_effect(Effect(5, 1, []), 1).colors, [(255, 255, 255)])


class TrayTests(unittest.TestCase):
    def test_warns_once_per_discharge(self):
        low = tray.LowBattery()
        steps = [(21, False), (20, False), (15, False), (15, True), (18, False), (None, False)]
        self.assertEqual([low.check(*s) for s in steps], [False, True, False, False, True, False])

    def test_describe(self):
        state = {"teclado": "Dareu FLEX 75", "bateria": 81, "cargando": False}
        self.assertEqual(tray.describe(state, None), "Dareu FLEX 75: 81%")
        self.assertIn("última lectura", tray.describe(state, "dormido"))
        self.assertEqual(tray.describe(None, "dormido"), "dormido")

    def state(self, **kw):
        return {"teclado": "Dareu FLEX 75", "bateria": 81, "cargando": False, "efecto": "gotas",
                "colores": ["#ff0000"], "velocidad": 0, "brillo": 60,
                "efectos": ["fijo", "gotas", "neon"]} | kw

    def test_menu(self):
        def sub(items, start):
            return next(i[1] for i in items if i and i[0].startswith(start))
        items = tray.menu_items(self.state(), None, True)
        self.assertEqual([i[1] for i in sub(items, "Efecto") if i[2]], [("efecto", "gotas")])
        self.assertEqual([i[1] for i in sub(items, "Color") if i and i[2]], [("color", "ff0000")])
        self.assertEqual([i[1] for i in sub(items, "Brillo") if i[2]], [("brillo", 60)])
        self.assertIsNone(sub(items, "Velocidad"))
        fixed = tray.menu_items(self.state(efecto="fijo"), None, False)
        self.assertIsNone(sub(sub(fixed, "Color"), "Arco"))
        self.assertNotIn("Color", [i[0] for i in tray.menu_items(None, "dormido", False) if i])

    def test_apply(self):
        kb = Keyboard(Fake(), 0x0042)
        tray.apply(kb, ("color", "0000ff"))  # conserva el efecto
        self.assertEqual((kb.effect().effect, kb.effect().colors), (6, [(0, 0, 255)]))
        tray.apply(kb, ("efecto", "respiracion"))
        tray.apply(kb, ("velocidad", 3))
        self.assertEqual((kb.effect().effect, kb.effect().speed), (2, 3))
        tray.apply(kb, ("brillo", 0))
        self.assertEqual(kb.brightness(), 0)
        tray.apply(kb, ("efecto", "fijo"))  # con la luz apagada, la enciende
        self.assertEqual(kb.brightness(), 153)

    def test_reads_often_while_plugged(self):
        plugged = self.state(cargando=True)
        self.assertEqual(tray.next_read(plugged, None), tray.PLUGGED)
        for state, error in ((self.state(), None), (plugged, "dormido"), (None, "dormido")):
            self.assertEqual(tray.next_read(state, error), tray.INTERVAL)

    def test_charging_icon_is_filled(self):
        plain = tray.draw("81", (255, 255, 255), 16)
        charging = tray.draw("81", (255, 255, 255), 16, tray.CHARGING)
        self.assertIn(0, plain[3::4])
        self.assertEqual(set(charging[3::4]), {255})
        self.assertIn(bytes(tray.CHARGING[::-1]) + b"\xff", [charging[i:i + 4] for i in range(0, 1024, 4)])

    def test_icon_fits(self):
        for text in ("?", "5", "81", "100"):
            for size in (16, 20, 24, 32):
                with self.subTest(text=text, size=size):
                    alpha = tray.draw(text, (255, 255, 255), size)[3::4]
                    self.assertGreater(max(alpha), 200)
                    columns = [max(alpha[x::size]) for x in range(size)]
                    self.assertLess(max(columns[0], columns[-1]), 200)


if __name__ == "__main__":
    unittest.main()
