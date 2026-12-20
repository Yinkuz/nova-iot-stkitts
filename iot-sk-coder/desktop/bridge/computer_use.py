"""
NOVA computer use — model-agnostic desktop control.

Works with ANY OpenRouter / OpenAI-compatible model that supports function
calling. Nothing here is tied to a vendor-specific "computer use" API:

  • Perception   — a downscaled screenshot (JPEG) of the primary display.
                   On Windows the foreground window's interactive controls
                   are read through UI Automation and drawn on the image as
                   numbered marks ("set-of-marks"), so even small or text-only
                   models can act by mark number instead of guessing pixels.
                   A coordinate ruler is drawn on the edges as a fallback.
  • Action       — mouse / keyboard via Win32 SendInput (no extra packages);
                   macOS / Linux fall back to pyautogui when it is installed.
  • Safety       — nothing happens until the user approves a written plan
                   (computer_begin). A STOP button / global Esc ends the
                   session instantly. Passwords and payment-card numbers are
                   never typed. Each approved session has an action budget.
"""
from __future__ import annotations

import base64
import io
import os
import re
import subprocess
import sys
import threading
import time
import uuid

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

MAX_SHOT_W        = 1366      # screenshot width sent to the model
MAX_MARKS         = 70        # cap on UI-Automation marks per screenshot
ACTIONS_PER_GRANT = 80        # action budget for one approved session
APPROVAL_TIMEOUT  = 300       # seconds the approval card waits for the user

# ── DPI awareness: make screenshot pixels == input coordinates ───────────────
if IS_WIN:
    import ctypes
    from ctypes import wintypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)      # per-monitor v2
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


# ══════════════════════════════════════════════════════════════════════════════
# Session + safety gate
# ══════════════════════════════════════════════════════════════════════════════

class _Session:
    def __init__(self) -> None:
        self.lock    = threading.Lock()
        self.stop_ev = threading.Event()
        self._reset()

    def _reset(self) -> None:
        self.active   = False
        self.goal     = ""
        self.plan: list[str] = []
        self.actions  = 0
        self.scale    = 1.0           # screen px per screenshot px
        self.shot_wh  = (0, 0)
        self.marks: dict[int, tuple[int, int, str]] = {}   # id → (sx, sy, label) in SCREEN px
        self.pending: dict | None = None                     # approval request

    # called from the HTTP thread (/computer/approve)
    def answer(self, req_id: str, approved: bool) -> bool:
        with self.lock:
            p = self.pending
            if not p or p["id"] != req_id:
                return False
            p["approved"] = bool(approved)
            p["event"].set()
            return True

    # called from the HTTP thread (/computer/stop) or the Esc hotkey
    def stop(self) -> None:
        self.stop_ev.set()
        with self.lock:
            if self.pending:
                self.pending["approved"] = False
                self.pending["event"].set()
            self.active = False

    def status(self) -> dict:
        return {
            "active":    self.active,
            "goal":      self.goal,
            "actions":   self.actions,
            "budget":    ACTIONS_PER_GRANT,
            "pending":   bool(self.pending),
            "supported": supported()[0],
        }


SESSION = _Session()


def supported() -> tuple[bool, str]:
    if IS_WIN:
        return True, ""
    try:
        import pyautogui  # noqa: F401
        return True, ""
    except Exception:
        return False, "Computer use on this OS needs pyautogui:  pip install pyautogui"


# ══════════════════════════════════════════════════════════════════════════════
# Screen capture + set-of-marks
# ══════════════════════════════════════════════════════════════════════════════

def _screen_size() -> tuple[int, int]:
    if IS_WIN:
        u = ctypes.windll.user32
        return u.GetSystemMetrics(0), u.GetSystemMetrics(1)
    import pyautogui
    w, h = pyautogui.size()
    return int(w), int(h)


_INTERACTIVE = {
    "ButtonControl", "EditControl", "MenuItemControl", "ListItemControl",
    "TabItemControl", "HyperlinkControl", "CheckBoxControl", "ComboBoxControl",
    "TreeItemControl", "RadioButtonControl", "DataItemControl", "SplitButtonControl",
    "MenuBarControl", "DocumentControl", "SliderControl", "SpinnerControl",
}


def _uia_marks(deadline_s: float = 1.6) -> tuple[list[dict], str, bool]:
    """Interactive controls of the foreground window via Windows UI Automation.
    Returns (marks, window_title, focused_is_password). Never raises."""
    if not IS_WIN:
        return [], "", False
    try:
        import uiautomation as auto
    except Exception:
        return [], "", False
    marks: list[dict] = []
    title, pw = "", False
    try:
        with auto.UIAutomationInitializerInThread():
            fg = auto.GetForegroundControl()
            if fg is None:
                return [], "", False
            top = fg.GetTopLevelControl() or fg
            title = (top.Name or "")[:120]
            try:
                foc = auto.GetFocusedControl()
                pw = bool(foc and foc.IsPassword)
            except Exception:
                pw = False
            t0 = time.time()
            seen: set[tuple] = set()
            roots = [(top, MAX_MARKS - 20)]
            try:   # taskbar buttons — lets the agent switch / launch apps by mark
                tray = auto.PaneControl(searchDepth=1, ClassName="Shell_TrayWnd")
                if tray.Exists(0, 0):
                    roots.append((tray, MAX_MARKS))
            except Exception:
                pass
            for root, cap in roots:
                budget_end = t0 + (deadline_s if cap < MAX_MARKS else deadline_s + 0.6)
                for ctrl, _d in auto.WalkControl(root, includeTop=False, maxDepth=14):
                    if time.time() > budget_end or len(marks) >= cap:
                        break
                    _add_mark(ctrl, marks, seen)
    except Exception:
        return marks, title, pw
    return marks, title, pw


def _add_mark(ctrl, marks: list, seen: set) -> None:
    try:
        ctn = ctrl.ControlTypeName
        if ctn not in _INTERACTIVE or ctrl.IsOffscreen:
            return
        r = ctrl.BoundingRectangle
        w, h = r.right - r.left, r.bottom - r.top
        if w < 5 or h < 5 or w > 4000 or h > 3000:
            return
        key = (r.left // 4, r.top // 4, w // 4, h // 4)
        if key in seen:
            return
        seen.add(key)
        name = (ctrl.Name or ctrl.AutomationId or "").strip().replace("\n", " ")[:60]
        marks.append({"kind": ctn.replace("Control", ""), "name": name,
                      "rect": (r.left, r.top, r.right, r.bottom)})
    except Exception:
        return


def _font(size: int):
    from PIL import ImageFont
    for f in ("arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf", "Helvetica.ttc"):
        try:
            return ImageFont.truetype(f, size)
        except Exception:
            continue
    return ImageFont.load_default()


def capture(with_marks: bool = True) -> dict:
    """Grab the primary screen, scale it, draw marks + ruler.
    Returns {data_url, width, height, marks_text, title, password_focused}."""
    from PIL import ImageGrab, ImageDraw
    img = ImageGrab.grab()
    sw, sh = img.size
    scale = max(1.0, sw / MAX_SHOT_W)
    tw, th = int(sw / scale), int(sh / scale)
    if scale > 1.0:
        img = img.resize((tw, th))
    img = img.convert("RGB")
    draw = ImageDraw.Draw(img, "RGBA")

    marks, title, pw = (_uia_marks() if with_marks else ([], "", False))
    SESSION.marks = {}
    lines: list[str] = []
    f_small = _font(11)
    palette = [(255, 59, 48), (0, 122, 255), (52, 199, 89), (255, 149, 0), (175, 82, 222)]
    for i, m in enumerate(marks, start=1):
        l, t, r, b = m["rect"]
        cx, cy = (l + r) // 2, (t + b) // 2
        SESSION.marks[i] = (cx, cy, f'{m["kind"]} "{m["name"]}"')
        x0, y0, x1, y1 = l / scale, t / scale, r / scale, b / scale
        col = palette[i % len(palette)]
        draw.rectangle([x0, y0, x1, y1], outline=col + (230,), width=2)
        tag = str(i)
        tw_, th_ = draw.textbbox((0, 0), tag, font=f_small)[2:]
        draw.rectangle([x0, y0, x0 + tw_ + 4, y0 + th_ + 3], fill=col + (235,))
        draw.text((x0 + 2, y0 + 1), tag, fill=(255, 255, 255), font=f_small)
        lines.append(f'[{i}] {m["kind"]} "{m["name"]}" at ({int(cx / scale)},{int(cy / scale)})')

    # Coordinate ruler (top + left edges) — grounding aid for models that
    # estimate pixel positions themselves.
    for x in range(100, tw, 100):
        draw.line([x, 0, x, 6], fill=(255, 0, 255, 220), width=1)
        draw.text((x + 2, 0), str(x), fill=(255, 0, 255, 230), font=f_small)
    for y in range(100, th, 100):
        draw.line([0, y, 6, y], fill=(255, 0, 255, 220), width=1)
        draw.text((1, y + 1), str(y), fill=(255, 0, 255, 230), font=f_small)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=72, optimize=True)
    SESSION.scale, SESSION.shot_wh = scale, (tw, th)
    return {
        "data_url": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode(),
        "width": tw, "height": th,
        "marks_text": "\n".join(lines),
        "title": title,
        "password_focused": pw,
    }


# ══════════════════════════════════════════════════════════════════════════════
# Input — Win32 SendInput (Windows) / pyautogui (elsewhere)
# ══════════════════════════════════════════════════════════════════════════════

if IS_WIN:
    _ULONG_PTR = ctypes.c_size_t

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    _SendInput = ctypes.windll.user32.SendInput
    _SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int)

    def _send(*inputs: "_INPUT") -> None:
        arr = (_INPUT * len(inputs))(*inputs)
        _SendInput(len(inputs), arr, ctypes.sizeof(_INPUT))

    def _mouse(flags: int, data: int = 0) -> "_INPUT":
        i = _INPUT(type=0)
        i.u.mi = _MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0)
        return i

    def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> "_INPUT":
        i = _INPUT(type=1)
        i.u.ki = _KEYBDINPUT(vk, scan, flags, 0, 0)
        return i

_KEYUP, _UNICODE, _EXTENDED = 0x0002, 0x0004, 0x0001

_VK = {
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "cmd": 0x5B,
    "meta": 0x5B, "super": 0x5B, "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B,
    "tab": 0x09, "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28,
    "left": 0x25, "right": 0x27, "space": 0x20, "capslock": 0x14, "printscreen": 0x2C,
    "menu": 0x5D, "apps": 0x5D,
}
_VK.update({f"f{i}": 0x6F + i for i in range(1, 13)})
_EXT_KEYS = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B, 0x5D}


def _vk_for(name: str) -> int:
    n = name.strip().lower()
    if n in _VK:
        return _VK[n]
    if len(n) == 1 and (n.isalpha() or n.isdigit()):
        return ord(n.upper())
    punct = {";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
             "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE, "plus": 0xBB, "minus": 0xBD}
    if n in punct:
        return punct[n]
    raise ValueError(f"unknown key '{name}'")


def _move(x: int, y: int) -> None:
    if IS_WIN:
        ctypes.windll.user32.SetCursorPos(int(x), int(y))
    else:
        import pyautogui
        pyautogui.moveTo(x, y, duration=0.1)


def _click(x: int, y: int, button: str = "left", count: int = 1) -> None:
    if IS_WIN:
        _move(x, y)
        time.sleep(0.05)
        down, up = {"left": (0x2, 0x4), "right": (0x8, 0x10), "middle": (0x20, 0x40)}[button]
        for _ in range(count):
            _send(_mouse(down), _mouse(up))
            time.sleep(0.06)
    else:
        import pyautogui
        pyautogui.click(x, y, clicks=count, button=button, interval=0.06)


def _drag(x1: int, y1: int, x2: int, y2: int) -> None:
    if IS_WIN:
        _move(x1, y1); time.sleep(0.05)
        _send(_mouse(0x2))
        steps = 18
        for s in range(1, steps + 1):
            _move(x1 + (x2 - x1) * s / steps, y1 + (y2 - y1) * s / steps)
            time.sleep(0.015)
        _send(_mouse(0x4))
    else:
        import pyautogui
        pyautogui.moveTo(x1, y1); pyautogui.dragTo(x2, y2, duration=0.4)


def _scroll(x: int, y: int, direction: str, amount: int) -> None:
    amount = max(1, min(int(amount or 3), 25))
    if IS_WIN:
        _move(x, y); time.sleep(0.03)
        if direction in ("up", "down"):
            delta = 120 * amount * (1 if direction == "up" else -1)
            _send(_mouse(0x0800, delta))
        else:
            delta = 120 * amount * (1 if direction == "right" else -1)
            _send(_mouse(0x1000, delta))
    else:
        import pyautogui
        pyautogui.moveTo(x, y)
        if direction in ("up", "down"):
            pyautogui.scroll(amount * (1 if direction == "up" else -1))
        else:
            pyautogui.hscroll(amount * (1 if direction == "right" else -1))


def _type_text(text: str) -> None:
    if IS_WIN:
        for ch in text:
            if SESSION.stop_ev.is_set():
                raise _Stopped()
            if ch == "\n":
                _send(_key(0x0D), _key(0x0D, 0, _KEYUP))
            elif ch == "\t":
                _send(_key(0x09), _key(0x09, 0, _KEYUP))
            else:
                units = ch.encode("utf-16-le")
                for k in range(0, len(units), 2):
                    code = int.from_bytes(units[k:k + 2], "little")
                    _send(_key(0, code, _UNICODE), _key(0, code, _UNICODE | _KEYUP))
            time.sleep(0.008)
    else:
        import pyautogui
        pyautogui.write(text, interval=0.01)


def _press(combo: str) -> None:
    parts = [p for p in re.split(r"\s*\+\s*", combo.strip()) if p]
    if not parts:
        raise ValueError("empty key combo")
    if IS_WIN:
        vks = [_vk_for(p) for p in parts]
        seq = [_key(v, 0, _EXTENDED if v in _EXT_KEYS else 0) for v in vks]
        seq += [_key(v, 0, _KEYUP | (_EXTENDED if v in _EXT_KEYS else 0)) for v in reversed(vks)]
        _send(*seq)
    else:
        import pyautogui
        names = [{"win": "command", "cmd": "command", "meta": "command", "esc": "escape",
                  "return": "enter", "del": "delete", "control": "ctrl"}.get(p.lower(), p.lower())
                 for p in parts]
        pyautogui.hotkey(*names)


def _launch(app: str) -> str:
    app = app.strip()
    if not app:
        raise ValueError("no app name")
    if IS_WIN:
        try:
            os.startfile(app)                       # notepad, calc, chrome, ms-settings:, paths…
        except OSError:
            subprocess.Popen(["cmd", "/c", "start", "", app], shell=False)
    elif IS_MAC:
        subprocess.Popen(["open", "-a", app])
    else:
        subprocess.Popen([app])
    return f"launched {app}"


# ══════════════════════════════════════════════════════════════════════════════
# Physical-Esc kill switch (Windows low-level keyboard hook)
# ══════════════════════════════════════════════════════════════════════════════
# Esc typed by the USER stops the session; Esc that NOVA itself injects (to
# close a menu) carries LLKHF_INJECTED and is ignored. The key is never
# swallowed, so apps still receive it.

_hook_started = False
_uia_checked  = False


def ensure_uia() -> None:
    """Windows set-of-marks needs the 'uiautomation' package; install it on
    first use (background) the same way the bridge bootstraps 'openai'."""
    global _uia_checked
    if not IS_WIN or _uia_checked:
        return
    _uia_checked = True
    try:
        import uiautomation  # noqa: F401
    except Exception:
        def _install():
            try:
                subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                                "uiautomation"], timeout=180, capture_output=True,
                               creationflags=0x08000000)
            except Exception:
                pass
        threading.Thread(target=_install, daemon=True).start()


def ensure_esc_hook() -> None:
    global _hook_started
    if not IS_WIN or _hook_started:
        return
    _hook_started = True
    threading.Thread(target=_hook_loop, name="nova-esc-hook", daemon=True).start()


def _hook_loop() -> None:
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    user32.CallNextHookEx.restype = ctypes.c_ssize_t
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    def _proc(n_code, w_param, l_param):
        try:
            if n_code == 0 and w_param in (0x0100, 0x0104):          # WM_KEYDOWN / WM_SYSKEYDOWN
                kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if kb.vkCode == 0x1B and not (kb.flags & 0x10) and (SESSION.active or SESSION.pending):
                    SESSION.stop()
        except Exception:
            pass
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    cb = HOOKPROC(_proc)
    globals()["_hook_cb_ref"] = cb                   # keep the callback alive
    if not user32.SetWindowsHookExW(13, cb, kernel32.GetModuleHandleW(None), 0):   # WH_KEYBOARD_LL
        return
    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))


# ══════════════════════════════════════════════════════════════════════════════
# Sensitive-input guard
# ══════════════════════════════════════════════════════════════════════════════

_SENSITIVE_WORDS = re.compile(
    r"pass(word|code|phrase)|\bpin\b|cvv|cvc|security code|card number|"
    r"credit card|debit card|iban|routing number|social security|\bssn\b|2fa|one[- ]time code|otp",
    re.I,
)


def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for d in reversed(digits):
        n = int(d)
        if alt:
            n *= 2
            if n > 9:
                n -= 9
        total += n
        alt = not alt
    return total % 10 == 0


def sensitive_reason(text: str, focus_is_password: bool, context: str) -> str | None:
    if focus_is_password:
        return "the focused field is a password field"
    for run in re.findall(r"(?:\d[ -]?){13,19}", text):
        digits = re.sub(r"\D", "", run)
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            return "the text looks like a payment-card number"
    if _SENSITIVE_WORDS.search(context or ""):
        return f"the active field/window looks sensitive ({_SENSITIVE_WORDS.search(context).group(0)})"
    return None


def _focused_context() -> tuple[bool, str]:
    """(is_password, 'name + window title') of the focused element."""
    if not IS_WIN:
        return False, ""
    try:
        import uiautomation as auto
        with auto.UIAutomationInitializerInThread():
            foc = auto.GetFocusedControl()
            if foc is None:
                return False, ""
            top = foc.GetTopLevelControl()
            ctx = " ".join(filter(None, [foc.Name, foc.AutomationId, getattr(foc, "HelpText", "")]))
            return bool(foc.IsPassword), ctx[:200] + " | " + ((top.Name if top else "") or "")[:120]
    except Exception:
        return False, ""


# ══════════════════════════════════════════════════════════════════════════════
# Tool entry points
# ══════════════════════════════════════════════════════════════════════════════

class _Stopped(Exception):
    pass


TOOL_DEFS = [
    {
        "type": "function",
        "function": {
            "name": "computer_begin",
            "description": (
                "Ask the user for permission to control their computer (mouse, keyboard, screen). "
                "REQUIRED before any 'computer' action. Show a short concrete plan. The user approves "
                "or declines; a STOP button and the Esc key end control instantly. Use computer use only "
                "for desktop apps or tasks that have no better tool (files → read/write tools, websites "
                "→ browser_* tools, shell → run_command)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "goal": {"type": "string", "description": "One sentence: what you will accomplish."},
                    "plan": {"type": "array", "items": {"type": "string"},
                             "description": "3-8 concrete steps, e.g. 'Open Notepad', 'Type the summary', 'Save as report.txt on the Desktop'."},
                    "apps": {"type": "array", "items": {"type": "string"},
                             "description": "Applications you expect to use."},
                },
                "required": ["goal", "plan"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "computer",
            "description": (
                "Control the screen after computer_begin was approved. Every action returns a fresh "
                "screenshot. Prefer targeting a numbered mark (mark=N) from the latest screenshot; "
                "otherwise give x,y in the screenshot's pixel space (ruler on the edges). Actions: "
                "screenshot | click | double_click | right_click | move | drag (to x2,y2 or to_mark) | "
                "type (text) | key (keys like 'ctrl+s', 'enter', 'alt+tab', 'win+r') | scroll "
                "(direction up/down/left/right, amount) | wait (seconds) | launch (app name, e.g. "
                "'notepad', 'calc', 'ms-settings:'). Never type passwords, card numbers or other secrets — "
                "ask the user to do that part."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": [
                        "screenshot", "click", "double_click", "right_click", "move", "drag",
                        "type", "key", "scroll", "wait", "launch"]},
                    "mark":    {"type": "integer", "description": "Numbered mark from the latest screenshot."},
                    "x":       {"type": "integer"},
                    "y":       {"type": "integer"},
                    "x2":      {"type": "integer", "description": "drag end x"},
                    "y2":      {"type": "integer", "description": "drag end y"},
                    "to_mark": {"type": "integer", "description": "drag end mark"},
                    "text":    {"type": "string", "description": "text for type"},
                    "keys":    {"type": "string", "description": "key combo for key"},
                    "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
                    "amount":  {"type": "integer", "description": "scroll notches (default 3)"},
                    "seconds": {"type": "number", "description": "wait time (max 10)"},
                    "app":     {"type": "string", "description": "app to launch"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "computer_end",
            "description": "Finish computer control and hand the screen back to the user. Always call when done.",
            "parameters": {
                "type": "object",
                "properties": {"summary": {"type": "string", "description": "What was done."}},
                "required": ["summary"],
            },
        },
    },
]

TOOL_NAMES = {d["function"]["name"] for d in TOOL_DEFS}


def _shot_result(prefix: str) -> str:
    cap = capture()
    tw, th = cap["width"], cap["height"]
    parts = [prefix.rstrip(),
             f"Screen {tw}x{th} (coordinates are in this space). "
             f"Foreground window: {cap['title'] or '(unknown)'}"]
    if cap["marks_text"]:
        parts.append("Marks (use mark=N):\n" + cap["marks_text"])
    else:
        parts.append("No marks available — use x,y with the edge ruler.")
    parts.append(f"Actions used: {SESSION.actions}/{ACTIONS_PER_GRANT}")
    parts.append("SCREENSHOT_B64:" + cap["data_url"])
    return "\n".join(parts)


def _to_screen(args: dict, mark_key: str = "mark", xk: str = "x", yk: str = "y") -> tuple[int, int]:
    m = args.get(mark_key)
    if m is not None and str(m).strip() != "":
        m = int(m)
        if m not in SESSION.marks:
            raise ValueError(f"mark {m} is not on the latest screenshot — take a new screenshot")
        sx, sy, _ = SESSION.marks[m]
        return sx, sy
    if args.get(xk) is None or args.get(yk) is None:
        raise ValueError(f"give {mark_key} or {xk},{yk}")
    s = SESSION.scale or 1.0
    sw, sh = _screen_size()
    x = int(round(float(args[xk]) * s))
    y = int(round(float(args[yk]) * s))
    return max(0, min(x, sw - 1)), max(0, min(y, sh - 1))


def execute(name: str, args: dict, sse=None) -> str:
    ok, why = supported()
    if not ok:
        return f"✗ {why}"

    if name == "computer_begin":
        return _begin(args, sse)
    if name == "computer_end":
        was = SESSION.active
        SESSION.active = False
        if sse:
            sse({"computer_state": {"active": False}})
        return ("✓ Computer control ended. " + (args.get("summary") or "")) if was else "No active computer session."

    # name == "computer"
    if SESSION.stop_ev.is_set():
        SESSION.active = False
        if sse:
            sse({"computer_state": {"active": False}})
        return "⛔ The user pressed STOP. Computer control has ended — do not retry; report what was done."
    if not SESSION.active:
        return "✗ Not authorised. Call computer_begin with your plan first and wait for the user's approval."
    if SESSION.actions >= ACTIONS_PER_GRANT:
        SESSION.active = False
        if sse:
            sse({"computer_state": {"active": False}})
        return (f"✗ Action budget ({ACTIONS_PER_GRANT}) used up. Call computer_begin again with the "
                "remaining plan if more work is needed.")

    action = (args.get("action") or "").strip().lower()
    SESSION.actions += 1
    try:
        desc = _do(action, args)
    except _Stopped:
        SESSION.active = False
        if sse:
            sse({"computer_state": {"active": False}})
        return "⛔ The user pressed STOP mid-action. Computer control has ended."
    except Exception as e:
        return f"✗ {action} failed: {e}\n" + _shot_result("Current screen:")
    if sse:
        sse({"computer_state": {"active": True, "last": desc, "actions": SESSION.actions}})
    if SESSION.stop_ev.is_set():
        SESSION.active = False
        if sse:
            sse({"computer_state": {"active": False}})
        return f"{desc}\n⛔ The user pressed STOP. Computer control has ended."
    time.sleep(0.55 if action not in ("wait", "screenshot") else 0)
    return _shot_result(f"✓ {desc}")


def _begin(args: dict, sse) -> str:
    goal = (args.get("goal") or "").strip()
    plan = [str(p).strip() for p in (args.get("plan") or []) if str(p).strip()][:12]
    apps = [str(a).strip() for a in (args.get("apps") or []) if str(a).strip()][:8]
    if not goal or not plan:
        return "✗ computer_begin needs a goal and a plan (list of steps)."
    if SESSION.active:
        return "✓ Already approved — continue with the 'computer' tool."
    if sse is None:
        return "✗ Computer use needs the NOVA desktop app (approval UI unavailable)."

    ensure_esc_hook()
    ensure_uia()
    req = {"id": uuid.uuid4().hex[:12], "event": threading.Event(), "approved": False}
    with SESSION.lock:
        SESSION.pending = req
    SESSION.stop_ev.clear()
    sse({"computer_approval": {"id": req["id"], "goal": goal, "plan": plan, "apps": apps,
                               "budget": ACTIONS_PER_GRANT}})
    got = req["event"].wait(APPROVAL_TIMEOUT)
    with SESSION.lock:
        SESSION.pending = None
    if not got or not req["approved"] or SESSION.stop_ev.is_set():
        if sse:
            sse({"computer_state": {"active": False}})
        return ("✗ The user did NOT approve computer control" + ("" if got else " (timed out)") +
                ". Do not control the screen, and do not carry out this task another way (shell commands, "
                "scripts, launching apps) on your own — ask the user how they want to proceed.")
    SESSION.active, SESSION.goal, SESSION.plan, SESSION.actions = True, goal, plan, 0
    sse({"computer_state": {"active": True, "goal": goal, "last": "Approved — starting", "actions": 0}})
    time.sleep(0.8)          # let the NOVA window minimise before the first screenshot
    return _shot_result("✓ Approved by the user. Work through the plan. Call computer_end when finished.")


def _do(action: str, args: dict) -> str:
    if action == "screenshot":
        return "screenshot"
    if action in ("click", "double_click", "right_click"):
        x, y = _to_screen(args)
        _click(x, y, "right" if action == "right_click" else "left", 2 if action == "double_click" else 1)
        tgt = SESSION.marks.get(int(args["mark"]))[2] if args.get("mark") is not None else f"({args.get('x')},{args.get('y')})"
        return f"{action} {tgt}"
    if action == "move":
        x, y = _to_screen(args); _move(x, y)
        return "moved pointer"
    if action == "drag":
        x1, y1 = _to_screen(args)
        x2, y2 = _to_screen(args, "to_mark", "x2", "y2")
        _drag(x1, y1, x2, y2)
        return "dragged"
    if action == "type":
        text = args.get("text") or ""
        if not text:
            raise ValueError("type needs text")
        is_pw, ctx = _focused_context()
        why = sensitive_reason(text, is_pw, ctx)
        if why:
            raise ValueError(f"blocked for safety: {why}. Ask the user to enter this themselves.")
        _type_text(text)
        return f"typed {len(text)} chars"
    if action == "key":
        keys = (args.get("keys") or args.get("text") or "").strip()
        _press(keys)
        return f"pressed {keys}"
    if action == "scroll":
        if args.get("mark") is not None or args.get("x") is not None:
            x, y = _to_screen(args)
        else:
            sw, sh = _screen_size(); x, y = sw // 2, sh // 2
        _scroll(x, y, (args.get("direction") or "down").lower(), args.get("amount") or 3)
        return f"scrolled {args.get('direction') or 'down'}"
    if action == "wait":
        secs = max(0.2, min(float(args.get("seconds") or 1.5), 10.0))
        if SESSION.stop_ev.wait(secs):
            raise _Stopped()
        return f"waited {secs:g}s"
    if action == "launch":
        return _launch(args.get("app") or args.get("text") or "")
    raise ValueError(f"unknown action '{action}'")
