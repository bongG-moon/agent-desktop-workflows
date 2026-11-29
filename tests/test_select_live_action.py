"""Exercise option ownership, delivery classification and single-dispatch behavior."""
from pathlib import Path
from contextlib import contextmanager
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'skills/desktop-select/scripts'), str(ROOT / 'scripts')]
import live_action as live
import win_bridge as win


class Element:
    def __init__(self, role, parent=None, actions=(), **properties):
        self.props = {30002: 42, 30003: role, 30010: True, 30019: False, 30022: False,
                      **{int(k): v for k, v in properties.items()}}
        self.parent, self.actions, self.children = parent, list(actions), []
        self.rect = {'x': 15, 'y': 10, 'width': 30, 'height': 10}
        if parent:
            parent.children.append(self)

    def property(self, key):
        return self.props.get(key)

    def element_property(self, key):
        return self.props.get(key)


class Binding:
    pid, hwnd = 42, 1

    def __init__(self):
        self.windows = [1]

    def check(self):
        pass

    def scoped_windows(self):
        return self.windows


class LiveActionTests(unittest.TestCase):
    def setUp(self):
        self.binding = Binding()
        self.root = Element(50032)
        self.combo = Element(50003, self.root, ['Expand', 'SetValue'],
                             **{'30070': 0, '30043': True, '30045': 'old'})
        self.windows = {1: self.root}
        self.uia = object.__new__(win.UIA)
        self.uia.from_handle = self.windows.get
        self.uia.children = lambda e: iter(e.children)
        self.uia.parent = lambda e: e.parent
        self.uia.same = lambda a, b: a is not None and a is b
        self.uia.actions = lambda e: list(e.actions)
        self.uia.bounds = lambda e: e.rect
        self.calls = []
        self.after = lambda item, op, arg: None
        for attr in ('OPEN_SECONDS', 'READBACK_SECONDS', 'VALUE_SETTLE_SECONDS'):
            p = patch.object(live, attr, 0)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(live, '_call', self.call)
        p.start()
        self.addCleanup(p.stop)

    def call(self, item, op, arg, guard, dispatching):
        guard()
        dispatching(op)
        self.calls.append((item, op, arg))
        self.after(item, op, arg)

    def option(self, parent, value, *, owner=None, visible=True, bounds=True):
        item = Element(50007, parent, ['Select'], **{
            '30005': '[Editor] ValueListItem 1', '30036': True, '30043': True,
            '30045': value, '30022': not visible, '30080': owner or self.combo,
        })
        if not bounds:
            item.rect = {'width': 0, 'height': 0}
        return item

    def run_action(self, action='select', value='wanted', *, item=None, guard=lambda: None):
        item = item or self.combo
        return live.execute(self.binding, self.uia, item, {'role': win.ROLES[item.property(30003)]},
                            action, value, still_valid=guard)

    def test_hidden_cached_row_and_detached_popup_with_internal_names(self):
        self.combo.actions = ['Expand']
        stale = self.option(self.combo, 'wanted', visible=False, bounds=False)
        self.combo.props[30022] = True  # Real FX can report the parent offscreen.
        Element(50004, self.combo)  # Its live editor remains visible inside its rectangle.
        other_combo = Element(50003, self.root, ['Expand'])
        def apply(item, op, arg):
            if op == 'Expand':
                self.combo.props[30070] = 1
                popup = self.windows[2] = Element(50032)
                self.binding.windows.append(2)
                self.option(popup, 'wanted', owner=other_combo)
                self.live_row = self.option(popup, 'wanted')
            else:
                self.assertIs(item, self.live_row)
                self.assertIsNot(item, stale)
                self.combo.props[30045] = 'wanted'
        self.after = apply
        self.assertEqual(self.run_action()['status'], 'verified')
        self.assertEqual([op for _, op, _ in self.calls], ['Expand', 'Select'])

    def test_only_hidden_rows_can_prove_domain_for_setvalue_but_not_select(self):
        self.combo.actions = ['SetValue']
        self.option(self.combo, 'wanted', visible=True, bounds=False)
        self.after = lambda item, op, arg: self.combo.props.update({30045: arg})
        result = self.run_action()
        self.assertEqual(result['status'], 'verified')
        self.assertEqual(self.calls, [(self.combo, 'SetValue', 'wanted')])

    def test_repeated_visible_options_do_not_pick_first(self):
        self.combo.actions = ['Expand']
        for _ in range(2):
            self.option(self.combo, 'wanted')
        result = self.run_action()
        self.assertEqual((result['diagnostic'], result['input_dispatched']), ('combo_option_ambiguous', False))

    def test_unrelated_option_does_not_supply_literal_write_value_or_readback(self):
        nested = Element(50003, self.combo, ['SetValue'])
        self.option(nested, 'wanted', owner=nested)
        self.option(self.combo, 'wanted', owner=nested)
        self.combo.actions = ['SetValue']
        result = self.run_action()
        self.assertEqual(result['status'], 'mismatch')
        self.assertEqual(self.calls, [(self.combo, 'SetValue', 'wanted')])

    def test_uncertain_select_does_not_retry_setvalue(self):
        self.combo.actions = ['Expand']
        self.option(self.combo, 'wanted')
        def fail(*args):
            raise win.BridgeError('hresult_error')
        self.after = fail
        result = self.run_action()
        self.assertEqual((result['status'], result['input_dispatched']), ('uncertain', None))
        self.assertEqual([op for _, op, _ in self.calls], ['Select'])

    def test_obscure_and_rejected_writes_report_different_results(self):
        self.combo.actions = ['SetValue']
        self.option(self.combo, 'wanted', visible=False)
        self.assertEqual(self.run_action()['status'], 'mismatch')
        self.combo.props[30045] = ''
        self.assertEqual(self.run_action()['status'], 'delivered_unverified')
        self.assertEqual(len(self.calls), 2)

    def test_new_popup_unrecognized_reports_prior_expand_and_no_second_input(self):
        self.combo.actions = ['Expand']
        result = self.run_action()
        self.assertEqual((result['status'], result['input_dispatched'], result['expanded']), ('blocked', True, True))
        self.assertEqual([op for _, op, _ in self.calls], ['Expand'])

    def test_last_guard_blocks_changed_target_after_reading_domain(self):
        self.option(self.combo, 'wanted')
        attempts = []
        def guard():
            attempts.append(1)
            if len(attempts) == 2:
                raise ValueError('target_changed')
        self.assertEqual(self.run_action(guard=guard)['diagnostic'], 'target_changed')
        self.assertFalse(self.calls)

    def test_fresh_literal_selector_is_rechecked_before_write_and_readback(self):
        checks = []
        self.after = lambda item, op, arg: self.combo.props.update({30045: arg})

        def execute(check):
            return live.execute(self.binding, self.uia, self.combo, {'role': 'combobox'},
                                'select', 'N', just_resolved=True, still_valid=check)

        def changed():
            raise ValueError('target_changed')

        blocked = execute(changed)
        self.assertEqual((blocked['diagnostic'], blocked['input_dispatched']), ('target_changed', False))
        self.assertEqual(self.calls, [])
        verified = execute(lambda: checks.append(len(self.calls)))
        self.assertEqual(verified['status'], 'verified')
        self.assertEqual(self.calls, [(self.combo, 'SetValue', 'N')])
        self.assertEqual(checks, [0, 1])

    def test_menu_invoke_has_no_business_result_and_choose_rejects_offscreen_item(self):
        menu = Element(50011, self.root, ['Click'])
        self.assertEqual(self.run_action('invoke', None, item=menu)['status'], 'delivered_unverified')
        item = Element(50024, self.root, ['Select'], **{'30022': True})
        self.assertEqual(self.run_action('choose', None, item=item)['diagnostic'], 'target_offscreen')
        self.assertEqual(len(self.calls), 1)

    def test_default_uia_uses_input_lease_and_no_autofocus_client_can_run_concurrently(self):
        trace = []

        @contextmanager
        def lease():
            trace.append('enter')
            try:
                yield
            finally:
                trace.append('leave')

        self.after = lambda item, op, arg: trace.append(op)
        item = Element(50000, self.root, ['Click'])
        with patch.object(live.coordination, 'desktop_input', lease):
            self.assertTrue(self.run_action('invoke', None, item=item)['input_dispatched'])
            self.uia._desktop_select_no_autofocus = True
            self.assertTrue(self.run_action('invoke', None, item=item)['input_dispatched'])
        self.assertEqual(trace, ['enter', 'Invoke', 'leave', 'Invoke'])

    def test_tree_expand_and_tab_choose_verify_current_state(self):
        tree = Element(50024, self.root, ['Expand'], **{'30070': 0})
        tab = Element(50019, self.root, ['Select'], **{'30079': False})
        self.after = lambda e, op, _: e.props.update({30070: 1} if op == 'Expand' else {30079: True})
        self.assertEqual(self.run_action('expand', None, item=tree)['status'], 'verified')
        self.assertEqual(self.run_action('choose', None, item=tab)['status'], 'verified')

    def test_writable_combo_uses_literal_not_option_name_translation(self):
        self.combo.actions = ['SetValue']
        item = self.option(self.combo, 'CODE', visible=False)
        item.props[30005] = 'Readable name'
        inventory = live.option_inventory(self.binding, self.uia, self.combo)
        self.assertEqual(inventory, {'options': [{'value': 'CODE', 'name': 'Readable name'}], 'truncated': False})
        self.after = lambda item, op, arg: self.combo.props.update({30045: arg})
        self.assertEqual(self.run_action(value='Readable name')['status'], 'verified')
        self.assertEqual(self.calls, [(self.combo, 'SetValue', 'Readable name')])

    def test_code_also_used_as_name_for_another_option_is_ambiguous(self):
        self.combo.actions = ['Expand']
        self.option(self.combo, 'A').props[30005] = 'B'
        self.option(self.combo, 'B').props[30005] = 'Beta'
        self.assertEqual(self.run_action(value='B')['diagnostic'], 'combo_option_ambiguous')
        self.assertFalse(self.calls)

    def test_detached_virtual_selection_is_not_a_precondition_for_expansion(self):
        self.combo.actions = ['Expand']
        self.combo.props[30037] = True
        stale = Element(50007)
        self.combo.selected_items = lambda: [stale] if self.combo.property(30070) == 0 else []
        secure = self.uia.secure
        def check_security(element):
            if element is stale:
                raise win.BridgeError('accessibility_unavailable')
            return secure(element)
        self.uia.secure = check_security
        real_scan = live._options
        def scan(*args):
            if self.combo.property(30070) == 0:
                raise win.BridgeError('element_disappeared')
            return real_scan(*args)
        def apply(item, operation, value):
            if operation == 'Expand':
                self.combo.props[30070] = 1
                self.option(self.combo, 'wanted')
            else:
                self.combo.props[30045] = 'wanted'
        self.after = apply
        with patch.object(live, '_options', scan):
            self.assertEqual(self.run_action()['status'], 'verified')
        self.assertEqual([op for _, op, _ in self.calls], ['Expand', 'Select'])

    def test_offscreen_zero_size_combo_or_outside_window_does_not_receive_input(self):
        self.combo.props[30022] = True
        self.option(self.combo, 'wanted')
        for x,width in ((1, 0), (400, 40)):
            self.combo.rect.update(x=x, width=width)
            self.assertEqual(self.run_action()['diagnostic'], 'target_offscreen')
            self.assertFalse(self.calls)

    def test_large_read_only_inventory_marks_truncation(self):
        for index in range(130):
            self.option(self.combo, str(index))
        inventory = live.option_inventory(self.binding, self.uia, self.combo)
        self.assertTrue(inventory['truncated'])
        self.assertEqual(len(inventory['options']), 128)
        self.assertFalse(self.calls)

    def test_foreign_selected_child_does_not_verify_or_expose_its_value(self):
        self.combo.props[30045] = ''
        self.combo.actions = ['SetValue']
        other = Element(50003, self.root, ['SetValue'])
        item = self.option(self.combo, 'wanted', owner=other)
        item.props[30079] = True
        with patch.object(self.uia, '_selected_option_observation',
                          side_effect=AssertionError('must not read the foreign value')):
            result = live.combo_readback(self.binding, self.uia, self.combo)
            self.assertEqual((result['value'], result['value_evidence']['status']), (None, 'unavailable'))
            result = self.run_action()
        self.assertEqual(result['status'], 'delivered_unverified')
        self.assertEqual(self.calls, [(self.combo, 'SetValue', 'wanted')])

    def test_hidden_combo_with_old_overlapping_rectangle_cannot_write(self):
        self.combo.props[30022] = True
        self.combo.actions = ['SetValue']
        self.option(self.combo, 'wanted', visible=False)
        Element(50004, self.combo, **{'30022': True})
        result = self.run_action()
        self.assertEqual(result['diagnostic'], 'target_offscreen')
        self.assertFalse(self.calls)

    def test_writable_combo_does_not_need_option_provider_value(self):
        self.combo.actions = ['SetValue']
        item = self.option(self.combo, '', visible=False)
        result = self.run_action(value=item.props[30005])
        self.assertEqual(result['status'], 'mismatch')
        self.assertEqual(self.calls, [(self.combo, 'SetValue', item.props[30005])])

    def test_visible_named_option_with_proved_owner_selects_and_reads_back(self):
        self.combo.actions = ['Expand']
        self.combo.props[30045] = ''
        row = self.option(self.combo, '')
        row.props[30005] = 'Visible option'
        self.after = lambda item, *_: row.props.update({30079: True})
        result = self.run_action(value='Visible option')
        self.assertEqual(result['status'], 'verified')
        self.assertEqual(self.calls, [(row, 'Select', None)])

    def test_writable_combo_ignores_broken_expand_and_empty_option_inventory(self):
        self.combo.props[30045] = ''
        editors = [Element(50004, self.combo, **{'30043': True, '30045': ''}) for _ in range(2)]
        def apply(item, operation, value):
            self.assertEqual(operation, 'SetValue')
            self.combo.props[30045] = value
            for editor in editors:
                editor.props[30045] = value
        self.after = apply
        with patch.object(live, '_options', side_effect=AssertionError('option scan forbidden')), \
                patch.object(live, 'combo_readback', wraps=live.combo_readback) as readback:
            result = self.run_action(value='N')
        self.assertEqual(result['status'], 'verified')
        self.assertEqual(self.calls, [(self.combo, 'SetValue', 'N')])
        readback.assert_called_once()
        self.assertFalse(result['expanded'])

    def test_os_error_after_literal_write_is_uncertain_and_never_expands(self):
        def failed(*args):
            raise OSError('provider failed after method entry')
        self.after = failed
        result = self.run_action(value='N')
        self.assertEqual((result['status'], result['input_dispatched']), ('uncertain', None))
        self.assertEqual(self.calls, [(self.combo, 'SetValue', 'N')])

    def test_verified_existing_selection_sends_no_setter(self):
        self.combo.props.update({30045: '', 30037: True})
        current = self.option(self.combo, 'N')
        current.props[30079] = True
        self.combo.selected_items = lambda: [current]
        result = self.run_action(value='N')
        self.assertEqual((result['diagnostic'], result['input_dispatched']), ('value_already_selected', False))
        self.assertEqual(self.calls, [])

    def test_synchronous_write_never_sleeps_and_delayed_write_waits_only_once(self):
        self.after = lambda item, op, arg: item.props.update({30045: arg})
        with patch.object(live, 'VALUE_SETTLE_SECONDS', .35), patch.object(live.time, 'sleep') as wait:
            result = self.run_action(value='N')
            self.assertEqual(result['status'], 'verified')
            wait.assert_not_called()
            self.after = lambda *args: None
            wait.side_effect = lambda delay: self.combo.props.update({30045: 'P'})
            result = self.run_action(value='P')
            self.assertEqual(result['status'], 'verified')
            wait.assert_called_once()
        self.assertEqual(self.calls, [(self.combo, 'SetValue', 'N'), (self.combo, 'SetValue', 'P')])

    def test_readback_error_after_returned_write_keeps_delivered_without_retry(self):
        with patch.object(live, 'combo_readback', side_effect=OSError('reader failed')):
            result = self.run_action(value='N')
        self.assertEqual((result['status'], result['input_dispatched']), ('delivered_unverified', True))
        self.assertEqual(self.calls, [(self.combo, 'SetValue', 'N')])

    def test_delayed_value_returns_when_observed_within_original_settle_budget(self):
        for ready_after, expected_wait in ((.04, .05), (.12, .15), (.3, .35)):
            with self.subTest(ready_after=ready_after):
                self.combo.props[30045] = 'old'
                self.calls.clear()
                clock, waits = [0.0], []
                def sleep(seconds):
                    self.assertGreater(seconds, 0)
                    waits.append(seconds)
                    clock[0] += seconds
                    if clock[0] >= ready_after:
                        self.combo.props[30045] = 'N'
                with patch.object(live, 'VALUE_SETTLE_SECONDS', .35), \
                     patch.object(live.time, 'monotonic', side_effect=lambda: clock[0]), \
                     patch.object(live.time, 'sleep', side_effect=sleep):
                    result = self.run_action(value='N')
                self.assertEqual(result['status'], 'verified')
                self.assertAlmostEqual(sum(waits), expected_wait)
                self.assertLessEqual(len(waits), 3)
                self.assertEqual(self.calls, [(self.combo, 'SetValue', 'N')])

    def test_value_settling_remains_bounded_and_never_rewrites_unknown_or_wrong_value(self):
        for observed, expected in (('old', 'mismatch'), (None, 'delivered_unverified')):
            with self.subTest(observed=observed):
                self.combo.props[30045] = observed
                self.calls.clear()
                clock, waits = [0.0], []
                def sleep(seconds):
                    waits.append(seconds)
                    clock[0] += seconds
                with patch.object(live, 'VALUE_SETTLE_SECONDS', .35), \
                     patch.object(live.time, 'monotonic', side_effect=lambda: clock[0]), \
                     patch.object(live.time, 'sleep', side_effect=sleep):
                    result = self.run_action(value='N')
                self.assertEqual(result['status'], expected)
                self.assertAlmostEqual(sum(waits), .35)
                self.assertLessEqual(len(waits), 3)
                self.assertEqual(self.calls, [(self.combo, 'SetValue', 'N')])

    def test_settling_stops_if_the_target_changes_after_delivery(self):
        def changed(_seconds):
            self.combo.parent = Element(50032)
        with patch.object(live, 'VALUE_SETTLE_SECONDS', .35), \
             patch.object(live.time, 'sleep', side_effect=changed) as wait:
            result = self.run_action(value='N')
        self.assertEqual((result['status'], result['input_dispatched']), ('delivered_unverified', True))
        self.assertEqual(self.calls, [(self.combo, 'SetValue', 'N')])
        wait.assert_called_once()

    def test_slow_readback_guard_leaves_no_additional_settle_wait(self):
        clock = [0.0]
        def guard():
            if self.calls:
                clock[0] += .5
        with patch.object(live, 'VALUE_SETTLE_SECONDS', .35), \
             patch.object(live.time, 'monotonic', side_effect=lambda: clock[0]), \
             patch.object(live.time, 'sleep') as wait:
            result = self.run_action(value='N', guard=guard)
        self.assertEqual(result['status'], 'mismatch')
        self.assertEqual(self.calls, [(self.combo, 'SetValue', 'N')])
        wait.assert_not_called()

    def test_replaced_target_after_write_is_not_verified_or_retried(self):
        checks = []
        def guard():
            checks.append(True)
            if len(checks) == 3:
                raise win.BridgeError('target_changed')
        self.after = lambda item, op, arg: self.combo.props.update({30045: arg})
        with patch.object(live, 'combo_readback', wraps=live.combo_readback) as readback:
            result = self.run_action(value='N', guard=guard)
        self.assertEqual((result['status'], result['input_dispatched']), ('delivered_unverified', True))
        self.assertEqual(result['diagnostic'], 'current_state_unavailable')
        self.assertEqual(self.calls, [(self.combo, 'SetValue', 'N')])
        readback.assert_not_called()


if __name__ == '__main__':
    unittest.main()
