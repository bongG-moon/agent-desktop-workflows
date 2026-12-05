"""Bind an accessible command to its demonstrated native child process."""
import ctypes as C
from ctypes import wintypes as W
import re

import win_bridge as win
import control_lookup as lookup


def _need(ok, reason='hosted_window_changed'):
    if not ok:
        raise win.BridgeError(reason)


def valid(spec):
    if not isinstance(spec, dict) or set(spec) not in ({'exe', 'class_name'}, {'exe', 'class_name', 'branch'}):
        return False
    if not (isinstance(spec['exe'], str) and re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]{1,196}\.exe', spec['exe'], re.I)
            and isinstance(spec['class_name'], str)
            and re.fullmatch(r'[^\x00-\x1f]{1,255}', spec['class_name'])):
        return False
    branch = spec.get('branch')
    return 'branch' not in spec or (isinstance(branch, dict) and set(branch) == {'automation_id', 'role'}
            and branch['role'] in win.ROLES.values() and isinstance(branch['automation_id'], str)
            and 0 < len(branch['automation_id']) <= 256 and '\0' not in branch['automation_id'])


def _native_child(frame, hwnd, pid):
    return (hwnd != frame.hwnd and pid != frame.pid and win.hwnd_pid(hwnd) == pid
            and win.root_window(hwnd) == frame.hwnd and win.user32.IsChild(frame.hwnd, hwnd)
            and win.user32.IsWindowVisible(hwnd))


def _envelope(frame, uia, hwnd, pid):
    _need(_native_child(frame, hwnd, pid))
    frame.check()
    outer = uia.from_handle(frame.hwnd)
    child = uia.from_handle(hwnd)
    _need(child is not None and uia.pid(child) == pid and win.normalize_hwnd(child.property(30020)) == hwnd)
    # A structural window can omit IsPassword. Never read text or search
    # through this envelope; its named, explicitly unprotected branch is used.
    password = child.property(30019)
    _need(password is False or (password is None and child.property(30003) == 50032
          and all(child.property(p) in (None, False) for p in (30033, 30040, 30043, 30149))), 'target_protected')
    lookup.ancestry(uia, lookup._raw_parent(uia, child), outer, pid=frame.pid)
    return child


def _identity(uia, element):
    return {'automation_id': element.property(30011), 'role': win.ROLES.get(element.property(30003))}


def observe(frame, uia, event):
    """Only use the actual hook receiver and a fresh, named invokable UIA button."""
    hwnd, x, y = event['hit_window'], event['x'], event['y']
    pid = win.hwnd_pid(hwnd)
    _need(win.window_from_point(x, y) == hwnd)
    envelope = _envelope(frame, uia, hwnd, pid)
    item = uia.from_point(x, y)
    _need(item is not None and uia.pid(item) == pid and not uia.secure(item)
          and item.property(30003) == 50000 and item.property(30010) is True
          and 'Click' in uia.actions(item))
    spec = {'exe': win._process_identity(pid)[0], 'class_name': win.window_class(hwnd)}
    root = envelope
    if uia.secure(envelope):
        cursor = item
        for _ in range(32):
            _need(cursor is not None and uia.pid(cursor) == pid and not uia.secure(cursor))
            parent = lookup._raw_parent(uia, cursor)
            if parent is not None and uia.same(parent, envelope):
                root = cursor
                spec['branch'] = _identity(uia, root)
                break
            cursor = parent
        _need(root is not envelope and root is not item)
    _need(valid(spec))
    lookup.ancestry(uia, item, root, pid=pid)
    _need(uia.within(item, root))  # The command locator walks the control view.
    node = uia.node(item, root)
    _need((node['automation_id'] or node['name']) and not node['offscreen']
          and win.window_from_point(x, y) == hwnd and _native_child(frame, hwnd, pid))
    return dict(node=node, element=item, root=root, window=frame.hwnd, hit_window=hwnd,
                pointer=(x, y), combo=None, hosted_window=spec)


class _Content:
    def __init__(self, frame, hwnd, pid, identity, spec):
        self.frame, self.hwnd, self.pid, self.identity, self.spec = frame, hwnd, pid, identity, spec

    def check(self):
        self.frame.check()
        _need(_native_child(self.frame, self.hwnd, self.pid) and win.window_class(self.hwnd) == self.spec['class_name']
              and win._process_identity(self.pid) == self.identity)

    def scoped_windows(self):
        return [self.hwnd]


class _ContentUIA:
    def __init__(self, uia, content):
        self.uia, self.content = uia, content

    def __getattr__(self, name):
        return getattr(self.uia, name)

    def from_handle(self, hwnd):
        content, uia = self.content, self.uia
        _need(hwnd == content.hwnd)
        native = _envelope(content.frame, uia, hwnd, content.pid)
        key = content.spec.get('branch')
        if key is None:
            _need(not uia.secure(native), 'target_protected')
            return native
        # The recording used the direct raw child. Recheck that same boundary
        # when a provider has been rebuilt or its subtree changed.
        matches = [item for item in uia.children(native) if uia.pid(item) == content.pid
                   and not uia.secure(item) and _identity(uia, item) == key
                   and uia.same(lookup._raw_parent(uia, item), native)]
        _need(len(matches) == 1, 'hosted_branch_ambiguous' if matches else 'hosted_branch_missing')
        return matches[0]


def bind(frame, uia, spec):
    _need(valid(spec), 'invalid_hosted_window')
    frame.check()
    matches = []
    identities = {}
    callback = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

    def visit(hwnd, _):
        if win.window_class(hwnd) == spec['class_name']:
            pid = win.hwnd_pid(hwnd)
            if _native_child(frame, hwnd, pid):
                try:
                    if pid not in identities:
                        identities[pid] = win._process_identity(pid)
                    if identities[pid][0].casefold() == spec['exe'].casefold():
                        matches.append(_Content(frame, hwnd, pid, identities[pid], spec))
                except (win.BridgeError, OSError):
                    # An unreadable candidate could be a second matching host.
                    matches.append(None)
        return len(matches) < 2

    win._sig(win.user32, 'EnumChildWindows', W.BOOL, W.HWND, callback, W.LPARAM)(frame.hwnd, callback(visit), 0)
    _need(len(matches) == 1 and matches[0] is not None, 'hosted_window_ambiguous' if matches else 'hosted_window_missing')
    content = matches[0]
    content.check()
    return content, _ContentUIA(uia, content)
