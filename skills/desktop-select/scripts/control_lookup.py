"""Find known controls with native UIA conditions, without Python tree snapshots.

Only identities are queried. Values and labels are read after the candidate's
entire ancestor chain is proven to belong to the selected, unprotected window.
The Windows bridge stays pinned; these adapters use its COM lifetime handling.
"""
import ctypes as C
from ctypes import wintypes as W
from copy import deepcopy
import math
import threading

import win_bridge as win
from provider_security import MAX_TREE_DEPTH


_DESCENDANTS = 4
_MAX_CANDIDATES = 4096


def _need(condition, code):
    if not condition:
        raise win.BridgeError(code)


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and '\0' not in value and len(value) <= 1000


class GuiThreadInfo(C.Structure):
    _fields_ = [('size', W.DWORD), ('flags', W.DWORD), ('active', W.HWND), ('focus', W.HWND),
                ('capture', W.HWND), ('menu', W.HWND), ('move', W.HWND), ('caret', W.HWND), ('rect', W.RECT)]


def validate_focused_editor(selector):
    _need(isinstance(selector, dict) and set(selector) == {'role', 'focused_class'}
          and selector['role'] in ('textfield', 'document', 'group', 'custom')
          and _text(selector['focused_class']) and len(selector['focused_class']) <= 255
          and not any(ord(char) < 32 for char in selector['focused_class']), 'invalid_focused_editor')


def _visible_class_children(hwnd, class_name):
    matches = []
    callback = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

    @callback
    def visit(child, _):
        if win.user32.IsWindowVisible(child) and win.window_class(child) == class_name:
            matches.append(win.normalize_hwnd(child))
        return len(matches) < 2

    enumerate_children = C.WINFUNCTYPE(W.BOOL, W.HWND, callback, W.LPARAM)(('EnumChildWindows', win.user32))
    enumerate_children(hwnd, visit, 0)
    return matches


def read_thread_info(thread=0):
    state = GuiThreadInfo(size=C.sizeof(GuiThreadInfo))
    # Other providers can use a different ctypes declaration on the same DLL.
    read = C.WINFUNCTYPE(W.BOOL, W.DWORD, C.POINTER(GuiThreadInfo))(('GetGUIThreadInfo', win.user32))
    return state if read(thread, C.byref(state)) else None


def _has_native_caret(hwnd):
    thread = win.user32.GetWindowThreadProcessId(hwnd, None)
    state = read_thread_info(thread) if thread else None
    return state is not None and win.normalize_hwnd(state.focus) == hwnd and win.normalize_hwnd(state.caret) == hwnd


def focused_editor(binding, uia, selector, *, active=False, root=None):
    """Use a unique visible native editor without reading its buffer as a name."""
    validate_focused_editor(selector)
    binding.check()
    matches = _visible_class_children(binding.hwnd, selector['focused_class'])
    _need(len(matches) == 1, 'focused_editor_ambiguous' if matches else 'focused_editor_missing')
    hwnd = matches[0]
    _need(hwnd != binding.hwnd and win.hwnd_pid(hwnd) == binding.pid and win.root_window(hwnd) == binding.hwnd
          and win.user32.IsChild(binding.hwnd, hwnd), 'focused_editor_outside_window')
    element = uia.from_handle(hwnd)
    ancestry(uia, element, root if root is not None else uia.from_handle(binding.hwnd), pid=binding.pid)
    _need(win.normalize_hwnd(element.property(30020)) == hwnd
          and win.ROLES.get(element.property(30003)) == selector['role']
          and element.property(30009) is True and element.property(30010) is True, 'focused_editor_changed')
    if active:
        _need(win.root_window(win.foreground()) == binding.hwnd and _has_native_caret(hwnd),
              'focused_editor_caret_changed')
        focus = uia.focused()
        _need(focus is not None and uia.same(element, focus), 'focused_editor_changed')
    return element


def _roles(roles):
    _need(isinstance(roles, (list, tuple, set, frozenset)) and
          all(isinstance(role, str) and role in win.ROLES.values() for role in roles),
          'invalid_target_role')
    return [number for number, role in win.ROLES.items() if role in roles]


def _property_condition(uia, property_id, value):
    """IUIAutomation::CreatePropertyCondition takes a VARIANT by value."""
    variant, pointer, string = win.VARIANT(), C.c_void_p(), None
    try:
        if isinstance(value, str):
            string = win._sig(win.oleaut32, 'SysAllocString', C.c_void_p, C.c_wchar_p)(value)
            _need(bool(string), 'target_condition_allocation_failed')
            variant.vt, variant.pointer = 8, string
        elif isinstance(value, bool):
            variant.vt, variant.i4 = 11, -1 if value else 0
        else:
            variant.vt, variant.i4 = 3, value
        # UIAutomationClient.idl, IUIAutomation vtable slot 23.
        uia.client.call(23, (C.c_int32, win.VARIANT, C.POINTER(C.c_void_p)),
                        property_id, variant, C.byref(pointer))
        _need(bool(pointer.value), 'target_condition_unavailable')
        return win._Com(pointer, uia)
    finally:
        if string:
            win._sig(win.oleaut32, 'SysFreeString', None, C.c_void_p)(string)


def _join(uia, left, right, *, either=False):
    pointer = C.c_void_p()
    # CreateAndCondition / CreateOrCondition, following IUnknown's three slots.
    uia.client.call(28 if either else 25,
                    (C.c_void_p, C.c_void_p, C.POINTER(C.c_void_p)),
                    left.ptr, right.ptr, C.byref(pointer))
    _need(bool(pointer.value), 'target_condition_unavailable')
    return win._Com(pointer, uia)


def _raw_parent(uia, element):
    # The bridge's ControlViewWalker omits non-control wrappers. Security must
    # include those wrappers too. Keep this walker on the same UIA apartment;
    # bridge.UIA.close() releases every registered _Com object at session end.
    walker = getattr(uia, '_desktop_select_raw_walker', None)
    if walker is None:
        pointer = C.c_void_p()
        uia.client.call(16, (C.POINTER(C.c_void_p),), C.byref(pointer))
        _need(bool(pointer.value), 'target_ancestry_unavailable')
        walker = win._Com(pointer, uia)
        uia._desktop_select_raw_walker = walker
    pointer = C.c_void_p()
    walker.call(3, (C.c_void_p, C.POINTER(C.c_void_p)), element.ptr, C.byref(pointer))
    return win.Element(pointer, uia) if pointer.value else None


def ancestry(uia, element, root, *, pid=None):
    """Return [element, ..., root] only for an entirely owned, unprotected chain.

    Use this before reading any candidate names, values or identifiers. A PID
    alone is insufficient: another business window in that PID is out of scope.
    """
    _need(root is not None and element is not None, 'target_outside_window')
    expected = uia.pid(root) if pid is None else pid
    _need(type(expected) is int and expected > 0 and uia.pid(root) == expected,
          'target_owner_mismatch')
    _need(not uia.secure(root), 'target_protected')
    chain, current = [], element
    for depth in range(MAX_TREE_DEPTH + 1):
        _need(current is not None, 'target_outside_window')
        _need(uia.pid(current) == expected, 'target_owner_mismatch')
        _need(not uia.secure(current), 'target_protected')
        chain.append(current)
        if uia.same(current, root):
            return chain
        if depth < MAX_TREE_DEPTH:
            current = _raw_parent(uia, current)
    raise win.BridgeError('target_ancestry_incomplete')


def find_all(uia, root, *, automation_id=None, name=None, roles=(), limit=128, grid_group=False, cell_text=None):
    """Native descendant search, retaining all usable matches to detect duplicates.

    The provider still searches its subtree internally. This removes Python's
    per-node walk and property reads; it does not promise an indexed provider.
    Protected and foreign candidates never supply labels or values to discovery.
    """
    _need(root is not None, 'root_unavailable')
    _need(type(limit) is int and 1 <= limit <= _MAX_CANDIDATES, 'invalid_target_limit')
    _need(automation_id is None or _text(automation_id), 'invalid_target_identifier')
    _need(name is None or _text(name), 'invalid_target_name')
    _need(cell_text is None or _text(cell_text), 'invalid_target_value')
    _need(sum(v is not None for v in (automation_id, name, cell_text)) <= 1, 'invalid_target_selector')
    role_numbers = _roles(roles)
    _need(automation_id is not None or name is not None or cell_text is not None or bool(role_numbers), 'target_query_required')
    pid = uia.pid(root)
    _need(type(pid) is int and pid > 0, 'target_owner_mismatch')
    _need(not uia.secure(root), 'target_protected')
    resources, array, result = [], None, []
    try:
        condition = None
        for number in role_numbers:
            part = _property_condition(uia, 30003, number)
            resources.append(part)
            if condition is not None:
                part = _join(uia, condition, part, either=True)
                resources.append(part)
            condition = part
        if automation_id is not None or name is not None:
            part = _property_condition(uia, 30011 if automation_id is not None else 30005,
                                       automation_id if automation_id is not None else name)
            resources.append(part)
            if condition is not None:
                part = _join(uia, condition, part)
                resources.append(part)
            condition = part
        if cell_text is not None:
            # A cell can expose its displayed data via Name, ValuePattern, or MSAA.
            values = None
            for property_id in (30005, 30045, 30093):
                part = _property_condition(uia, property_id, cell_text)
                resources.append(part)
                if values is not None:
                    part = _join(uia, values, part, either=True)
                    resources.append(part)
                values = part
            if condition is not None:
                values = _join(uia, condition, values)
                resources.append(values)
            condition = values
        if grid_group:
            grid = _property_condition(uia, 30030, True)
            resources.append(grid)
            table = _property_condition(uia, 30038, True)
            resources.append(table)
            pattern = _join(uia, grid, table, either=True)
            resources.append(pattern)
            condition = _join(uia, condition, pattern)
            resources.append(condition)
        pointer = C.c_void_p()
        # IUIAutomationElement::FindAll: slot 6, TreeScope_Descendants.
        root.call(6, (C.c_int32, C.c_void_p, C.POINTER(C.c_void_p)),
                  _DESCENDANTS, condition.ptr, C.byref(pointer))
        _need(bool(pointer.value), 'target_search_unavailable')
        array = win._Com(pointer, uia)
        count = C.c_int32()
        array.call(3, (C.POINTER(C.c_int32),), C.byref(count))
        _need(0 <= count.value <= limit, 'target_candidates_incomplete')
        for index in range(count.value):
            pointer = C.c_void_p()
            array.call(4, (C.c_int32, C.POINTER(C.c_void_p)), index, C.byref(pointer))
            _need(bool(pointer.value), 'target_search_incomplete')
            element = win.Element(pointer, uia)
            try:
                ancestry(uia, element, root, pid=pid)
            except win.BridgeError as error:
                element.close()
                if error.code not in {'target_protected', 'target_owner_mismatch', 'target_outside_window'}:
                    raise
                continue
            result.append(element)
        return result
    except BaseException:
        for element in result:
            element.close()
        raise
    finally:
        if array is not None:
            array.close()
        for resource in reversed(resources):
            resource.close()


def _matches(element, identity):
    # The caller proves the complete ancestor chain before entering this helper.
    properties = {'automation_id': 30011, 'name': 30005}
    return (win.ROLES.get(element.property(30003)) == identity['role'] and
            all(element.property(properties[key]) == value for key, value in identity.items() if key != 'role'))


def _selector(selector):
    if isinstance(selector, dict) and 'parent' in selector:
        parent = selector['parent']
        layout = selector.get('layout')
        _need(not set(selector) - {'parent', 'role', 'layout'} and selector.get('role') in ('button', 'checkbox')
              and ('layout' not in selector or isinstance(layout, list) and len(layout) == 4
                   and all(type(value) is int and 0 <= value <= 10000 for value in layout))
              and isinstance(parent, dict) and set(parent) <= {'automation_id', 'name', 'role', 'ancestors'},
              'invalid_button_parent')
        _selector(parent)
        return []
    if isinstance(selector, dict) and 'anchor' in selector:
        _need(set(selector) == {'anchor', 'point', 'role', 'class_name'}
              and isinstance(selector['anchor'], dict) and 'anchor' not in selector['anchor']
              and selector.get('role') in win.ROLES.values() and _text(selector.get('class_name')),
              'invalid_anchored_selector')
        _selector(selector['anchor'])
        point = selector['point']
        _need(isinstance(point, list) and len(point) == 2 and all(
            type(v) in (int, float) and math.isfinite(v) and .02 <= v <= .98 for v in point),
            'invalid_anchored_point')
        return []
    _need(isinstance(selector, dict) and not set(selector) - {'automation_id', 'name', 'role', 'ancestors'}
          and (('automation_id' in selector) != ('name' in selector))
          and _text(selector.get('automation_id') if 'automation_id' in selector else selector.get('name'))
          and selector.get('role') in win.ROLES.values(),
          'invalid_target_selector')
    parents = selector.get('ancestors', [])
    _need(isinstance(parents, list) and len(parents) <= 16, 'invalid_target_ancestors')
    for parent in parents:
        _need(isinstance(parent, dict) and not set(parent) - {'automation_id', 'role', 'name'}
              and parent.get('role') in win.ROLES.values()
              and bool(set(parent) & {'automation_id', 'name'})
              and all(_text(value) for key, value in parent.items() if key != 'role'),
              'invalid_target_ancestors')
    return parents


def resolve(binding, uia, selector, root=None, *, distinguish=None):
    """Resolve an exact ID/name+role and nearest-first ancestor identities uniquely."""
    parents = _selector(selector)
    if 'parent' in selector:
        return _only_button(binding, uia, root, selector)
    if 'anchor' in selector:
        return _anchored(binding, uia, selector, root)
    binding.check()
    window = uia.from_handle(binding.hwnd)
    _need(window is not None and uia.pid(window) == binding.pid, 'root_unavailable')
    root = window if root is None else root
    ancestry(uia, root, window, pid=binding.pid)
    key = 'automation_id' if 'automation_id' in selector else 'name'
    candidates = find_all(uia, root, **{key: selector[key]}, roles=(selector['role'],))
    chosen, returned = [], None
    try:
        # FindAll excludes its starting element; a demonstrated group may be it.
        identity = {key: selector[key], 'role': selector['role']}
        if _matches(root, identity):
            candidates.insert(0, root)
        # Some providers return an empty compound FindAll even though the
        # same AutomationId is exposed. One narrower predicate, same root.
        by_id = not candidates and key == 'automation_id' and selector['role'] in ('textfield', 'combobox')
        if by_id:
            candidates = find_all(uia, root, automation_id=selector[key])
        matched_role = 0
        for element in candidates:
            chain = ancestry(uia, element, window, pid=binding.pid)
            if by_id and win.ROLES.get(element.property(30003)) != selector['role']:
                continue
            if not _matches(element, identity):
                raise win.BridgeError('target_changed')
            matched_role += 1
            remaining = iter(chain[1:])
            if all(any(_matches(ancestor, expected) for ancestor in remaining) for expected in parents):
                chosen.append(element)
        if len(chosen) > 1 and distinguish is not None:
            matching = [element for element in chosen if distinguish(element)]
            _need(len(matching) == 1, 'target_ambiguous')
            chosen = matching
        if not chosen:
            error = win.BridgeError('target_missing')
            error.target_lookup = dict(match=key, role=selector['role'],
                                       reason='ancestor_mismatch' if matched_role else
                                       'role_mismatch' if candidates else 'no_eligible_match')
            raise error
        _need(len(chosen) == 1, 'target_ambiguous')
        binding.check()
        returned = chosen[0]
        return returned
    finally:
        for element in candidates:
            if element is not root and element is not returned:
                element.close()


def relative_bounds(uia, parent, child):
    from provider_visibility import inside
    box, outer = uia.bounds(child), uia.bounds(parent)
    if not inside(box, outer):
        return None
    return [round(v * 10000 / outer[size]) for v, size in
            ((box['x'] - outer['x'], 'width'), (box['y'] - outer['y'], 'height'),
             (box['width'], 'width'), (box['height'], 'height'))]


def _only_button(binding, uia, root, selector):
    """A unique unnamed Invoke control in an identified parent. Never infer a toggle."""
    parent = resolve(binding, uia, selector['parent'], root=root)
    children = []
    chosen = None
    try:
        children.extend(uia.children(parent))
        buttons = [child for child in children if child.property(30003) in (50000, 50002)]
        _need(len(buttons) == 1, 'target_ambiguous' if buttons else 'target_missing')
        button = buttons[0]
        ancestry(uia, button, parent, pid=binding.pid)
        if win.ROLES.get(button.property(30003)) != selector['role']:
            # Some providers change a push button into a checkable button after
            # its first activation. Require the same sole child and footprint.
            _need(len(children) == 1 and 'layout' in selector
                  and relative_bounds(uia, parent, button) == selector['layout'], 'target_role_changed')
        _need(not button.property(30011) and not button.property(30005)
              and button.property(30010) is True and button.property(30031) is True,
              'target_changed')
        chosen = button
        return chosen
    finally:
        for child in children:
            if child is not chosen:
                child.close()
        if parent is not root:
            parent.close()


def _point_target(binding, uia, anchor, window, selector, x, y):
    """Follow one owned UIA geometry path, independent of desktop occlusion.

    Only children of the containing branch are inspected. Overlapping peers
    and incomplete providers remain ambiguous; no desktop hit or input is used.
    """
    import provider_visibility as visibility
    current, visited = anchor, 0
    for _ in range(8):
        ancestry(uia, current, window, pid=binding.pid)
        if (win.ROLES.get(current.property(30003)) == selector['role']
                and current.property(30012) == selector['class_name']):
            return current
        _need(current.property(30003) in (50008, 50009, 50010, 50023, 50025, 50026,
                                         50028, 50029, 50032, 50033, 50036),
              'anchored_target_type_changed')
        inside = []
        for child in uia.children(current):
            visited += 1
            _need(visited <= 150, 'anchored_target_incomplete')
            box = uia.bounds(child)
            if not (visibility.valid(box) and box['x'] <= x < box['x'] + box['width']
                    and box['y'] <= y < box['y'] + box['height']):
                continue
            ancestry(uia, child, window, pid=binding.pid)
            if visibility.visible(binding, uia, child, window):
                inside.append(child)
        _need(len(inside) == 1, 'anchored_target_ambiguous' if inside else 'anchored_target_not_visible')
        current = inside[0]
    raise win.BridgeError('anchored_target_incomplete')


def _anchored(binding, uia, selector, root, *, _return_proof=False):
    """Locate an unnamed field near a demonstrated, currently unique anchor.

    The point is used within the owned UIA subtree. No mouse event is sent and no
    transient HWND or accessibility ref is stored in the recipe.
    """
    import provider_visibility as visibility
    visibility.require_observable(binding)
    window = uia.from_handle(binding.hwnd)
    _need(window is not None and uia.pid(window) == binding.pid, 'root_unavailable')
    root = window if root is None else root
    ancestry(uia, root, window, pid=binding.pid)
    anchor = resolve(binding, uia, selector['anchor'], root=root)
    _need(visibility.visible(binding, uia, anchor, window), 'anchor_not_visible')
    box = dict(uia.bounds(anchor))
    _need(visibility.valid(box), 'anchor_not_visible')
    x = round(box['x'] + box['width'] * selector['point'][0])
    y = round(box['y'] + box['height'] * selector['point'][1])

    element = _point_target(binding, uia, anchor, window, selector, x, y)
    ancestry(uia, element, window, pid=binding.pid)
    _need(uia.within(element, anchor), 'anchored_target_outside_anchor')
    _need(win.ROLES.get(element.property(30003)) == selector['role']
          and element.property(30012) == selector['class_name'], 'anchored_target_type_changed')
    target_box = dict(uia.bounds(element))
    _need(visibility.visible(binding, uia, element, window)
          and visibility.inside(target_box, box)
          and target_box['x'] <= x < target_box['x'] + target_box['width']
          and target_box['y'] <= y < target_box['y'] + target_box['height'],
          'anchored_target_not_visible')
    current = resolve(binding, uia, selector['anchor'], root=root)
    _need(uia.same(current, anchor) and uia.bounds(current) == box
          and uia.bounds(element) == target_box,
          'anchored_target_changed')
    binding.check()
    if _return_proof:
        return _AnchoredBinding(binding, uia, selector, root, window, anchor, element,
                                box, target_box, (x, y))
    return element


def bind_anchored(binding, uia, selector, root=None):
    """Bind one primitive action to its initially unique live UIA target.

    The caller must close the proof when that step ends. It must never retain
    this object for the next step, popup, UIA session or workflow run. Read-only
    discovery continues to use resolve(), including both uniqueness searches.
    """
    _selector(selector)
    _need('anchor' in selector, 'anchored_selector_required')
    return _anchored(binding, uia, selector, root, _return_proof=True)


class _AnchoredBinding:
    """Ephemeral evidence; revalidation reads the same target, never searches another."""
    def __init__(self, binding, uia, selector, root, window, anchor, element, box, target_box, point):
        self._binding, self._uia = binding, uia
        self._selector = deepcopy(selector)
        self._root, self._window, self._anchor, self._element = root, window, anchor, element
        self._box, self._target_box = dict(box), dict(target_box)
        self._point = point
        self._thread, self._active = threading.get_ident(), True

    @property
    def element(self):
        return self._element

    def close(self):
        self._active = False

    def revalidate(self):
        import provider_visibility as visibility
        _need(self._active and not getattr(self._uia, 'closed', False), 'anchored_binding_expired')
        _need(threading.get_ident() == self._thread, 'accessibility_wrong_thread')
        binding, uia, selector = self._binding, self._uia, self._selector
        visibility.require_observable(binding)
        window = uia.from_handle(binding.hwnd)
        _need(window is not None and uia.same(window, self._window) and uia.pid(window) == binding.pid,
              'root_changed')
        # One current raw chain proves the input, its anchor and selected root
        # remain owned and unprotected. No cross-step tree or value cache exists.
        chain = ancestry(uia, self._element, window, pid=binding.pid)
        anchor_index = next((i for i, node in enumerate(chain) if uia.same(node, self._anchor)), None)
        _need(anchor_index is not None and any(uia.same(node, self._root) for node in chain)
              and uia.within(self._element, self._anchor), 'anchored_target_outside_anchor')
        identity = selector['anchor']
        key = 'automation_id' if 'automation_id' in identity else 'name'
        _need(_matches(self._anchor, {key: identity[key], 'role': identity['role']}), 'anchored_target_changed')
        remaining = iter(chain[anchor_index + 1:])
        _need(all(any(_matches(node, expected) for node in remaining)
                  for expected in identity.get('ancestors', [])), 'anchored_target_changed')
        _need(win.ROLES.get(self._element.property(30003)) == selector['role']
              and self._element.property(30012) == selector['class_name'], 'anchored_target_type_changed')
        _need(visibility.visible(binding, uia, self._anchor, window)
              and visibility.visible(binding, uia, self._element, window), 'anchored_target_not_visible')
        _need(uia.bounds(self._anchor) == self._box and uia.bounds(self._element) == self._target_box,
              'anchored_target_changed')
        x, y = self._point
        current = _point_target(binding, uia, self._anchor, window, selector, x, y)
        _need(uia.same(current, self._element), 'anchored_target_changed')
        _need(uia.bounds(self._anchor) == self._box and uia.bounds(self._element) == self._target_box,
              'anchored_target_changed')
        binding.check()
        return self._element
