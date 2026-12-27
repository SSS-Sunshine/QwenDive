"""Bounded input gestures. Each batch owns and releases its own inputs."""
import time


GESTURES = {
    "key_down", "key_up", "key_hold", "mouse_down", "mouse_up", "mouse_hold",
    "mouse_move_relative", "drag", "release_all",
}


def integer(action, field, low, high, default=None):
    value = action.get(field, default)
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{field} must be an integer in [{low}, {high}]")
    return value


class Gestures:
    def __init__(self, abort, corner, foreground, keys, keyboard, mouse, move, absolute):
        self.abort = abort
        self.corner = corner
        self.foreground = foreground
        self.keys = keys
        self.keyboard = keyboard
        self.mouse = mouse
        self.move = move
        self.absolute = absolute
        self.window = None
        self.held = {}
        self.deadline = None

    def check(self):
        if self.abort.is_set() or self.corner():
            raise RuntimeError("已急停")
        if self.window is None:
            self.window = self.foreground()
        if not self.window or self.foreground() != self.window:
            raise RuntimeError("前台窗口已切换，已停止输入")
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise TimeoutError("按住时间超过 6 秒")

    def pause(self, seconds):
        end = time.monotonic() + seconds
        while True:
            self.check()
            remaining = end - time.monotonic()
            if remaining <= 0:
                return
            self.abort.wait(min(remaining, 0.015))

    def release(self, token):
        if token not in self.held:
            raise ValueError(f"Input not held: {token}")
        self.held[token](token[1], True)
        del self.held[token]
        if not self.held:
            self.deadline = None

    def release_all(self):
        errors = []
        for token in reversed(list(self.held)):
            try:
                self.release(token)
            except Exception as exc:
                errors.append(str(exc))
        if errors:
            raise RuntimeError("释放输入失败: " + ", ".join(errors))

    def press(self, token):
        if token in self.held:
            raise ValueError(f"Input already held: {token}")
        self.check()
        send = self.keyboard if token[0] == "key" else self.mouse
        send(token[1], False)
        self.held[token] = send
        if self.deadline is None:
            self.deadline = time.monotonic() + 6

    def run(self, act, a):
        if act == "release_all":
            self.release_all()
            return
        self.check()
        if act in ("mouse_move_relative", "drag"):
            drag = act == "drag"
            ms = integer(a, "duration_ms", 1, 5000, 350 if drag else 100)
            if drag:
                x, y, tx, ty = (integer(a, k, 0, 1000) for k in ("x", "y", "x2", "y2"))
                token = ("mouse", "left")
                if token in self.held:
                    raise ValueError("Left button already held")
                self.absolute(x, y)
                self.press(token)
            else:
                dx = integer(a, "dx", -5000, 5000)
                dy = integer(a, "dy", -5000, 5000)
                prev_x = prev_y = 0
            start = time.monotonic()
            steps = (ms + 9) // 10
            for i in range(1, steps + 1):
                ratio = i / steps
                self.pause(start + ms * ratio / 1000 - time.monotonic())
                if drag:
                    self.absolute(round(x + (tx - x) * ratio), round(y + (ty - y) * ratio))
                else:
                    nx, ny = round(dx * ratio), round(dy * ratio)
                    if (nx, ny) != (prev_x, prev_y):
                        self.move(nx - prev_x, ny - prev_y)
                    prev_x, prev_y = nx, ny
            if drag:
                self.release(token)
            return

        kind, mode = act.split("_")
        if kind == "key":
            key = str(a.get("key", "")).lower()
            if key not in self.keys:
                raise ValueError(f"Unknown key: {key}")
            token = (kind, self.keys[key])
        else:
            button = a.get("button", "left")
            if button not in ("left", "right"):
                raise ValueError("Expected left or right mouse button")
            token = (kind, button)
        if mode == "up":
            self.release(token)
            return
        if mode == "hold":
            ms = integer(a, "duration_ms", 1, 5000)
        self.press(token)
        if mode == "hold":
            self.pause(ms / 1000)
            self.release(token)
