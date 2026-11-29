"""Bind explicitly recorded top-level windows over one workflow run."""
from collections import defaultdict
import re
import time


OPEN_TIMEOUT = 30


def window_cookie(bridge, hwnd, *, create=False):
    """A window property disappears on destruction, even if Windows reuses its HWND."""
    from ctypes import wintypes as W
    import secrets
    key = 'DesktopSelect.DetailContinuation.v1'
    get = bridge._sig(bridge.user32, 'GetPropW', W.HANDLE, W.HWND, W.LPCWSTR)
    current = get(hwnd, key)
    if not current and create:
        put = bridge._sig(bridge.user32, 'SetPropW', W.BOOL, W.HWND, W.LPCWSTR, W.HANDLE)
        value = secrets.randbits(31) + 1
        current = get(hwnd, key) if put(hwnd, key, value) else None
    return int(current or 0)


class ContextError(ValueError):
    def __init__(self, code, *, step_number=None):
        super().__init__(code)
        self.code = code
        self.step_number = step_number
        self.input_dispatched = False


def validate_context(spec):
    if not isinstance(spec, dict):
        raise ContextError('invalid_window_context')
    exe, title = spec.get('exe'), spec.get('title')
    if (not isinstance(exe, str) or not exe or exe != exe.strip() or len(exe) > 200
            or not exe.casefold().endswith('.exe') or re.search(r'[<>:"/\\|?*\x00-\x1f]', exe)
            or not isinstance(title, str) or not title.strip() or len(title) > 1024
            or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in title)):
        raise ContextError('invalid_window_context')
    if set(spec) == {'exe', 'title', 'mode'} and spec['mode'] == 'existing':
        return spec
    if (set(spec) - {'related', 'owned', 'timeout'} == {'exe', 'title', 'after_step'} and type(spec['after_step']) is int
            and spec['after_step'] > 0 and all(spec.get(k, True) is True for k in ('related', 'owned'))
            and ('timeout' not in spec or type(spec['timeout']) in (float, int) and 0 <= spec['timeout'] <= 30)):
        return spec
    raise ContextError('invalid_window_context')


def validate_sequence(steps, *, allow_unbound_double=False):
    from learned_tasks import same_result_double
    for number, step in enumerate(steps, 1):
        if isinstance(step, dict) and 'window_context' in step:
            spec = validate_context(step['window_context'])
            source = spec.get('after_step')
            if source is not None:
                origin = steps[source-1] if source < number else None
                if (not isinstance(origin, dict) or origin.get('action') in ('wait', 'verify-file', 'read-value', 'verify-value')
                        or (origin.get('action') == 'manual' and not (allow_unbound_double and
                            (origin.get('reason') == 'double_click_needs_review' or
                             (source >= 2 and same_result_double(origin, steps[source-2])))))):
                    raise ContextError('invalid_window_origin_step', step_number=number)


def _key(spec):
    return (spec['exe'].casefold(), spec['title'], spec.get('after_step'),
            spec.get('related', False), spec.get('owned', False))


def effect_scopes(steps, active):
    """A single-step test still observes the window its recorded gesture should open."""
    numbers = set(active)
    openers = {n for n in numbers if steps[n-1]['action'] in ('row-open', 'double-click-result', 'press-key') or
               (steps[n-1]['action'] == 'visual-click' and steps[n-1]['visual'].get('gesture') == 'double-click')}
    if openers:
        numbers.update(n for n, step in enumerate(steps, 1)
                       if step.get('window_context', {}).get('after_step') in openers)
    return sorted(numbers)


def _identity(row):
    return row['hwnd'], row['pid'], row['process_started_utc_ticks']


class WindowRoutes:
    """Snapshot expected windows before the opener and pin their live lifetimes."""
    def __init__(self, steps, owner, title, *, read_only=False, active=None):
        import desktop_select as app
        self.app = app
        self.steps, self.owner, self.title, self.read_only = steps, owner, title, read_only
        self.origins = defaultdict(dict)
        self.baselines, self.outcomes, self.bindings, self.openers = {}, {}, {}, {}
        self.observed_windows = {}
        self.detail_lifetimes = {}
        validate_sequence(steps, allow_unbound_double=True)
        for number in (range(1, len(steps)+1) if active is None else active):
            spec = steps[number-1].get('window_context')
            if spec is None:
                continue
            key = _key(spec)
            if key[0] == owner.exe.casefold() and key[1] == title:
                raise ContextError('window_context_is_main_window')
            source = spec.get('after_step')
            if source is not None:
                self.origins[source].setdefault(key, spec)
            elif key not in self.bindings:
                records = self._rows(spec)
                match = self._match(spec, records)
                if match is None and not read_only:
                    raise ContextError('recorded_existing_window_missing')
                self.bindings[key] = self._bind(match) if match is not None else None

    def _rows(self, spec):
        self.app.guard(self.owner, self.owner, self.title)
        rows = self.app.windows(spec['exe'])
        if self.read_only:
            self.observed_windows[_key(spec)] = rows
        if spec.get('owned'):
            opener = self.openers.get(spec['after_step'])
            if opener is None:
                return []
            return [row for row in rows if row['title'] == spec['title'] and row['pid'] == opener.pid
                    and self.app.bridge.owned(row['hwnd'], opener.hwnd)]
        if spec.get('related') and (opener := self.openers.get(spec['after_step'])) is not None:
            # The opener baseline and later resolution must use the same scope.
            # Same-process windows already satisfy related(); only other process
            # instances need an ownership/descendant lookup before selection.
            from capture_windows import related
            return [row for row in rows if row['title'] != spec['title'] or row['pid'] == opener.pid
                    or related(self.app.bridge.Binding(row), opener)]
        return rows

    def describe_current(self, spec, found):
        """Describe the scoped lookup without another enumeration or reading field values."""
        opener = self.openers.get(spec.get('after_step'), self.owner)
        evidence = dict(expected=spec['title'], state='present' if found is not None else 'unresolved')
        if found is not None:
            evidence['relation'] = ('owned' if self.app.bridge.owned(found.hwnd, opener.hwnd) else
                                    'same_process' if found.pid == opener.pid else
                                    'related' if spec.get('related') else 'recorded_window')
        else:
            evidence['same_process_windows'] = [row['title'] for row in self.observed_windows.get(_key(spec), [])
                                                if row['pid'] == opener.pid and row['hwnd'] != opener.hwnd][:8]
        return evidence

    def matching_windows(self, spec):
        return [row for row in self._rows(spec) if row['title'] == spec['title']]

    @staticmethod
    def _match(spec, records):
        matches = [row for row in records if row['title'] == spec['title']]
        if len(matches) > 1:
            raise ContextError('recorded_window_ambiguous')
        return matches[0] if matches else None

    def _bind(self, row):
        binding = self.app.bridge.Binding(row)
        self.app.guard(binding, binding, row['title'])
        return binding

    def before(self, number, origin_binding=None):
        if number in self.origins:
            self.openers[number] = self.owner if origin_binding is None else origin_binding
        if self.read_only:
            return
        for key, spec in self.origins.get(number, {}).items():
            rows = self._rows(spec)
            exact = self._match(spec, rows)
            opener = self.steps[number-1]
            if exact is not None and (opener.get('action') in ('double-click-result', 'press-key') or
                    (opener.get('action') == 'visual-click' and opener['visual'].get('gesture') == 'double-click')):
                raise ContextError('expected_new_window_already_open')
            self.baselines[key] = ({_identity(row) for row in rows},
                                   _identity(exact) if exact is not None else None)

    def after(self, number, receipt):
        if number in self.origins:
            self.outcomes[number] = receipt

    def existing_for_row(self, number):
        """Check the linked title, process, relationship and original lifetime before skipping a button."""
        specs = self.origins.get(number, {})
        if len(specs) != 1:
            raise ContextError('row_requires_one_linked_window')
        key, spec = next(iter(specs.items()))
        current = self._match(spec,self._rows(spec))
        identity = _identity(current) if current is not None else None
        if not self.read_only and identity != self.baselines[key][1]:
            raise ContextError('recorded_window_lifetime_changed')
        if current is None:
            return False
        self.check(spec,self._bind(current))
        return True

    def check(self, spec, binding):
        row = self._match(spec, self._rows(spec))
        if row is None or _identity(row) != (binding.hwnd, binding.pid, binding.created):
            raise ContextError('recorded_window_lifetime_changed')
        self.app.guard(binding, binding, spec['title'])
        if self.detail_lifetimes:
            opener = self.openers.get(spec.get('after_step'))
            if (not opener or opener.pid != binding.pid or not self.app.bridge.owned(binding.hwnd, opener.hwnd)
                    or any(window_cookie(self.app.bridge, hwnd) != cookie for hwnd, cookie in self.detail_lifetimes.items())):
                raise ContextError('detail_window_lifetime_changed')
        if spec.get('owned'):
            opener = self.openers.get(spec['after_step'])
            if opener is None or binding.pid != opener.pid or not self.app.bridge.owned(binding.hwnd, opener.hwnd):
                raise ContextError('popup_owner_mismatch')
        elif spec.get('related'):
            from capture_windows import related
            opener = self.openers.get(spec['after_step'])
            if opener is None or not related(binding, opener):
                raise ContextError('recorded_window_relationship_changed')

    def resolve(self, spec):
        key = _key(spec)
        if key in self.bindings:
            found = self.bindings[key]
            if found is not None:
                self.check(spec, found)
            return found
        source = spec['after_step']
        if self.read_only and (spec.get('related') or spec.get('owned')) and source not in self.openers:
            # The opener may belong to a deferred or unselected nested scope.
            if self.steps[source-1].get('window_context') is not None:
                return None
            self.openers[source] = self.owner
        outcome = self.outcomes.get(source)
        already_running = False
        if not self.read_only:
            if outcome is None or key not in self.baselines:
                raise ContextError('window_origin_step_not_run')
            if outcome.get('status') not in ('verified', 'delivered_unverified'):
                raise ContextError('window_origin_not_confirmed')
            opener = self.steps[source-1]['action']
            same_demonstrated_row = (opener == 'row-action' or
                                     (opener == 'row-open' and outcome.get('evidence') == 'recorded_row_and_window') or
                                     (opener == 'row-launch' and outcome.get('evidence') == 'recorded_row_hint'))
            already_running = (same_demonstrated_row
                               and outcome.get('status') == 'verified'
                               and outcome.get('input_dispatched') is False
                               and outcome.get('observed_state') == 'after')
            if outcome.get('input_dispatched') is not True and not already_running:
                raise ContextError('window_origin_not_confirmed')
        deadline = time.monotonic() + (0 if self.read_only else spec.get('timeout', OPEN_TIMEOUT))
        while True:
            row = self._match(spec, self._rows(spec))
            if row is not None:
                if not self.read_only:
                    before, previous_exact = self.baselines[key]
                    identity = _identity(row)
                    if identity in before and not (already_running and identity == previous_exact):
                        raise ContextError('expected_new_window_already_open')
                    if already_running and identity != previous_exact:
                        raise ContextError('existing_row_window_not_confirmed')
                found = self._bind(row)
                self.check(spec, found)
                self.bindings[key] = found
                return found
            if self.read_only:
                return None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ContextError('recorded_window_not_open')
            time.sleep(min(.2, remaining))
