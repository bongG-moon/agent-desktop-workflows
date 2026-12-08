"""On-demand, click-through marker for the recorder. No playback or capture."""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
import queue
import threading
import tkinter as tk

import learned_tasks as tasks
import win_bridge as win
from row_vision import _window_rect


class PreviewError(ValueError):
    pass


def _point(owner, step, rect):
    x, y, width, height = rect
    anchor = tasks.recorded_window_point(step)
    if anchor:
        if (width, height) != (anchor['width'], anchor['height']):
            raise PreviewError('창 크기가 달라졌습니다. 녹화 당시 크기로 맞춘 뒤 다시 확인하세요.')
        return x + anchor['x'], y + anchor['y']
    # Older recordings can have a table or control offset without a window offset.
    raw = step.get('saved', step)
    position = tasks.taught_position(raw)
    if position:
        import control_lookup
        import result_cell
        with win.UIA() as uia:
            table = control_lookup.resolve(owner, uia, position['selector'])
            return result_cell.position_at_coordinate(owner, uia, table, position['result_point'])
    spec = raw.get('visual') or raw.get('visual_hint') or {}
    if isinstance(spec, dict) and spec.get('surface') == 'uia-control-point':
        import visual_target
        return tuple(visual_target.observe(owner, spec)['point'])
    ratios = raw.get('menu_window_point')
    if (isinstance(ratios, list) and len(ratios) == 2
            and all(type(v) in (int, float) and 0 <= v < 1 for v in ratios)):
        return x + round(width * ratios[0]), y + round(height * ratios[1])
    raise PreviewError('창 안에서의 위치가 기록되지 않아 현재 화면에 표시할 수 없습니다.')


def _lookup(owner, step, rect, result):
    # Legacy control/table offsets may need an MTA UIA session. No Tk references
    # or exception tracebacks should cross the worker boundary.
    try:
        result.put(_point(owner, step, rect))
    except PreviewError as error:
        result.put(str(error))
    except (OSError, ValueError, win.BridgeError):
        result.put('녹화한 영역을 찾을 수 없습니다. 작업 창의 내용과 크기를 확인하세요.')


def _marker(root, point):
    """Use a color-keyed overlay with a transparent center and no input surface."""
    window = tk.Toplevel(root)
    try:
        window.withdraw()
        window.overrideredirect(True)
        key = '#010203'
        window.attributes('-transparentcolor', key, '-topmost', True)
        scale = root.winfo_fpixels('1i') / 96
        radius, stroke = round(17 * scale), max(2, round(3 * scale))
        half = radius + 3 * stroke
        size = 2 * half + 1
        canvas = tk.Canvas(window, width=size, height=size, bg=key, highlightthickness=0, bd=0)
        canvas.pack()
        for color, line in (('white', stroke + max(2, round(2 * scale))), ('#ED3E31', stroke)):
            canvas.create_oval(half-radius, half-radius, half+radius, half+radius,
                               outline=color, width=line)
        canvas.create_oval(half-stroke, half-stroke, half+stroke, half+stroke,
                           fill='#ED3E31', outline='white', width=max(1, round(scale)))
        window.update_idletasks()
        hwnd = win.root_window(window.winfo_id())
        get = win._sig(win.user32, 'GetWindowLongW', W.LONG, W.HWND, C.c_int)
        put = win._sig(win.user32, 'SetWindowLongW', W.LONG, W.HWND, C.c_int, W.LONG)
        position = win._sig(win.user32, 'SetWindowPos', W.BOOL, W.HWND, W.HWND, C.c_int, C.c_int,
                            C.c_int, C.c_int, W.UINT)
        flags = 0x08000000 | 0x80000 | 0x20  # NOACTIVATE | LAYERED | TRANSPARENT
        put(hwnd, -20, get(hwnd, -20) | flags)
        if get(hwnd, -20) & flags != flags:
            raise OSError('overlay_style_unavailable')
        window.deiconify()
        window.update_idletasks()
        # Native signed coordinates also work on monitors left of the primary display.
        if not position(hwnd, -1, point[0]-half, point[1]-half, size, size, 0x0010):
            raise OSError('overlay_position_unavailable')
        return window
    except Exception:
        window.destroy()
        raise


class Preview:
    """One marker per editor. Timers exist only while the marker is visible."""
    def __init__(self, root):
        self.root = root
        self.marker = self.timer = self.alpha = None

    def close(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.marker is not None:
            self.marker.destroy()
            self.marker = None
        if self.alpha is not None:
            self.root.attributes('-alpha', self.alpha)
            self.alpha = None

    def show(self, owner, step, notice):
        self.close()
        rect = _window_rect(owner)
        if tasks.recorded_window_point(step):
            self._display(owner, rect, _point(owner, step, rect))
            return

        result = queue.SimpleQueue()
        threading.Thread(target=_lookup, args=(owner, step, rect, result), daemon=True).start()

        def poll(attempts):
            self.timer = None
            try:
                point = result.get_nowait()
            except queue.Empty:
                if attempts:
                    self.timer = self.root.after(30, poll, attempts - 1)
                else:
                    notice('위치를 확인하지 못했습니다. 작업 창의 응답을 확인하세요.')
                return
            if isinstance(point, str):
                notice(point)
                return
            try:
                self._display(owner, rect, point)
            except PreviewError as error:
                notice(str(error))
            except (OSError, win.BridgeError, tk.TclError):
                notice('작업 창이 바뀌어 표시를 중단했습니다.')

        poll(60)

    def _display(self, owner, rect, point):
        x, y, width, height = rect
        if not (x <= point[0] < x + width and y <= point[1] < y + height):
            raise PreviewError('녹화 위치가 현재 창 밖에 있습니다.')

        def hit():
            return win.root_window(win.window_from_point(*point))

        def visible():
            return hit() == owner.hwnd and _window_rect(owner) == rect

        try:
            if hit() == win.root_window(self.root.winfo_id()):
                # Reveal the target beneath this editor without activating another app.
                self.alpha = self.root.attributes('-alpha')
                self.root.attributes('-alpha', 0)
                self.root.update_idletasks()
            if not visible():
                raise PreviewError('위치가 가려졌습니다. 작업 창이 보이도록 한 뒤 다시 확인하세요.')
            self.marker = _marker(self.root, point)
            if not visible():
                raise PreviewError('작업 창이 바뀌어 표시를 중단했습니다.')
            def check(remaining):
                self.timer = None
                try:
                    if remaining and visible():
                        self.timer = self.root.after(100, check, remaining - 1)
                        return
                except (OSError, win.BridgeError):
                    pass
                self.close()
            self.timer = self.root.after(100, check, 19)
        except Exception:
            self.close()
            raise
