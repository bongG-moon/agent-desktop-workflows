"""Native query ABI and scope contracts, without sending desktop input."""
from copy import deepcopy
import ctypes as C
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/desktop-select/scripts'))
import desktop_select  # Loads the pinned bridge before importing adapters.
import control_lookup as native
import win_bridge as win


def assign(output, value):
    output._obj.value = value


class Node:
    def __init__(self, uia, identity, role, *, parent=None, pid=7, secure=False, name=''):
        self.uia, self.parent_node = uia, parent
        self.values = {30011: identity, 30003: role, 30002: pid, 30019: secure, 30005: name}
        self.ptr, self.reads, self.closed = C.c_void_p(uia.next()), [], 0
        uia.nodes[self.ptr.value] = self

    def property(self, key):
        self.reads.append(key)
        return self.values.get(key)

    def close(self):
        self.closed += 1

    def call(self, slot, types, scope, condition, output):
        self.uia.queries.append((self, slot, scope, self.uia.handles[condition.value].value))
        if self.uia.query_error:
            raise win.BridgeError(self.uia.query_error)
        rows = self.uia.query_rows
        if rows is None:
            def under(node):
                parent = node.parent_node
                while parent is not None:
                    if parent is self:
                        return True
                    parent = parent.parent_node
                return False
            def matches(node, expression):
                if expression[0] == 'property':
                    return node.values.get(expression[1]) == expression[2]
                a, b = matches(node, expression[1]), matches(node, expression[2])
                return a and b if expression[0] == 'and' else a or b
            rows = [node for node in self.uia.nodes.values() if under(node) and
                    matches(node, self.uia.handles[condition.value].value)]
        assign(output, self.uia.handle('array', rows).ptr.value)


class Handle:
    def __init__(self, uia, kind, value=None):
        self.uia, self.kind, self.value = uia, kind, value
        self.ptr, self.closed = C.c_void_p(uia.next()), 0
        uia.handles[self.ptr.value] = self

    def close(self):
        self.closed += 1

    def call(self, slot, types, *args):
        if self.kind == 'walker':
            assert slot == 3
            parent = self.uia.nodes[args[0].value].parent_node
            assign(args[1], parent.ptr.value if parent else None)
            return
        if self.kind == 'array':
            if slot == 3:
                assign(args[0], len(self.value))
            else:
                assert slot == 4
                assign(args[1], self.value[args[0]].ptr.value)
            return
        assert self.kind == 'client'
        if slot == 16:
            self.uia.raw_walker_requests += 1
            assign(args[0], self.uia.handle('walker').ptr.value)
            return
        self.uia.condition_slots.append(slot)
        if slot == 23:
            key, variant, output = args
            self.uia.condition_types.append(types)
            value = C.wstring_at(variant.pointer) if variant.vt == 8 else variant.i4
            expression = ('property', key, value)
        else:
            assert slot in (25, 28)
            a, b, output = args
            expression = ('and' if slot == 25 else 'or',
                          self.uia.handles[a.value].value, self.uia.handles[b.value].value)
        assign(output, self.uia.handle('condition', expression).ptr.value)


class FakeUIA:
    def __init__(self):
        self.sequence = 0
        self.nodes, self.handles, self.queries = {}, {}, []
        self.condition_slots, self.condition_types, self.buffers, self.freed = [], [], [], []
        self.query_rows, self.query_error = None, None
        self.raw_walker_requests = 0
        self.client = self.handle('client')
        self.root = Node(self, 'Business', 50032)

    def next(self):
        self.sequence += 1
        return self.sequence

    def handle(self, kind, value=None):
        return Handle(self, kind, value)

    def pid(self, node):
        return node.property(30002)

    def secure(self, node):
        return node.property(30019) is not False

    def same(self, a, b):
        return a is b

    def parent(self, node):
        return node.parent_node

    def children(self, node):
        return (item for item in self.nodes.values() if item.parent_node is node)

    def from_handle(self, hwnd):
        return self.root if hwnd == 123 else None

    def allocation(self, dll, name, *types):
        if name == 'SysAllocString':
            def allocate(text):
                buffer = C.create_unicode_buffer(text)
                self.buffers.append(buffer)
                return C.cast(buffer, C.c_void_p).value
            return allocate
        assert name == 'SysFreeString'
        return self.freed.append


class Binding:
    pid, hwnd = 7, 123

    def __init__(self, fail_after=None):
        self.calls, self.fail_after = 0, fail_after

    def check(self):
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise win.BridgeError('target_lifetime_changed')


class NativeTargetsTests(unittest.TestCase):
    def setUp(self):
        self.uia, self.binding = FakeUIA(), Binding()
        self.root = self.uia.root
        for target, replacement in (
            ('_Com', lambda pointer, uia: uia.handles[pointer.value]),
            ('Element', lambda pointer, uia: uia.nodes[pointer.value]),
            ('_sig', self.uia.allocation),
        ):
            handle = patch.object(win, target, replacement, create=True)
            handle.start()
            self.addCleanup(handle.stop)

    def node(self, identity='Field', role=50003, **kwargs):
        return Node(self.uia, identity, role, parent=kwargs.pop('parent', self.root), **kwargs)

    def resolve(self, **selector):
        return native.resolve(self.binding, self.uia, dict(automation_id='Field', role='combobox', **selector))

    def assert_closed(self):
        self.assertTrue(all(handle.closed == 1 for handle in self.uia.handles.values()
                            if handle.kind not in ('client', 'walker')))
        self.assertEqual(len(self.uia.buffers), len(self.uia.freed))

    def test_deep_scope_agrees_for_inventory_raw_lookup_and_control_view(self):
        self.uia.basic = lambda element: dict(role='group')
        node = self.root
        for _ in range(128):
            node = self.node('', 50026, parent=node)
        self.assertEqual(len(native.ancestry(self.uia, node, self.root)), 129)
        self.assertTrue(win.UIA.within(self.uia, node, self.root))
        beyond = self.node(parent=node)
        self.assertFalse(win.UIA.within(self.uia, beyond, self.root))
        with self.assertRaisesRegex(win.BridgeError, 'target_ancestry_incomplete'):
            native.ancestry(self.uia, beyond, self.root)
        node.parent_node.values[30019] = True
        with self.assertRaisesRegex(win.BridgeError, 'target_protected'):
            native.ancestry(self.uia, node, self.root)
        self.assertNotIn(node, desktop_select.observe(self.binding, self.uia, identities_only=True)[1])

    def test_query_is_native_descendants_with_variant_by_value_and_role_filter(self):
        wanted, other = self.node(), self.node(role=50000)
        self.assertEqual(native.find_all(self.uia, self.root, automation_id='Field', roles=('combobox',)), [wanted])
        self.assertEqual(self.uia.queries[0][1:3], (6, 4))
        self.assertEqual(self.uia.condition_slots, [23, 23, 25])
        self.assertTrue(all(signature[1] is win.VARIANT for signature in self.uia.condition_types))
        self.assertEqual(other.reads, [])
        self.assert_closed()

    def test_native_editor_requires_one_owned_focused_caret_and_never_reads_its_name(self):
        editor = self.node('', 50033, name='contents of the editor')
        editor.values.update({30020: 456, 30009: True, 30010: True})
        selector = dict(role='group', focused_class='ExampleEditor')
        with (patch.object(native, '_visible_class_children', return_value=[456]) as children,
              patch.object(win, 'hwnd_pid', return_value=self.binding.pid) as pid,
              patch.object(win.user32, 'IsChild', return_value=True),
              patch.object(win, 'root_window', return_value=self.binding.hwnd),
              patch.object(win, 'foreground', return_value=self.binding.hwnd),
              patch.object(self.uia, 'from_handle', return_value=editor),
              patch.object(self.uia, 'focused', return_value=editor, create=True) as focus,
              patch.object(native, '_has_native_caret', return_value=True) as caret):
            def resolve():
                return native.focused_editor(self.binding, self.uia, selector, active=True, root=self.root)

            self.assertIs(resolve(), editor)
            children.return_value = [456, 789]
            with self.assertRaisesRegex(win.BridgeError, 'focused_editor_ambiguous'):
                resolve()
            children.return_value = [456]
            pid.return_value = self.binding.pid + 1
            with self.assertRaisesRegex(win.BridgeError, 'focused_editor_outside_window'):
                resolve()
            pid.return_value = self.binding.pid
            caret.return_value = False
            with self.assertRaisesRegex(win.BridgeError, 'focused_editor_caret_changed'):
                resolve()
            caret.return_value = True
            focus.return_value = self.root
            with self.assertRaisesRegex(win.BridgeError, 'focused_editor_changed'):
                resolve()
            editor.values[30019] = True
            with self.assertRaisesRegex(win.BridgeError, 'target_protected'):
                resolve()
        self.assertTrue({30005, 30045}.isdisjoint(editor.reads))

    def test_recorded_native_editor_is_literal_and_only_available_for_keystrokes(self):
        import python_workflow as flow
        import learned_tasks as tasks
        import recorded_plan

        selector = dict(role='group', focused_class='ExampleEditor')
        raw = dict(id='delete', label='Delete', action='press-key', keys='Delete',
                   recognition=dict(target='identified', action='supported'),
                   target=dict(kind='element', locator=selector))
        task = tasks.from_recording('Edit test', 'Example.exe', 'Example', [raw])
        recipe = recorded_plan.compile_plan(task)['envelope']['recipe']
        self.assertEqual(recipe['steps'][0]['selector'], selector)
        self.assertTrue(flow._literal_recorded_targets(flow.validate(recipe)))
        for invalid in [dict(action='invoke', selector=selector),
                        dict(action='set-value', selector=selector, value='value'),
                        dict(action='press-key', keys='Delete', selector=dict(selector, name='buffer')),
                        dict(action='press-key', keys='Delete', selector=dict(automation_id='items', role='list'))]:
            with self.subTest(step=invalid), self.assertRaises((ValueError, win.BridgeError)):
                flow.validate(dict(recipe, steps=[invalid]))

    def test_only_anonymous_button_of_a_named_parent_preserves_the_demonstrated_press(self):
        import learned_tasks as tasks
        import recorded_plan
        import teach_capture
        parent = self.node('DetailCommands', 50026)
        button = self.node('', 50000, parent=parent)
        button.values.update({30031: True, 30010: True})
        self.node('Elsewhere', 50000)
        selector = dict(parent=dict(role='group', automation_id='DetailCommands'), role='button')
        self.assertIs(native.resolve(self.binding, self.uia, selector, root=self.root), button)
        spec = dict(surface='uia-control-point', selector=selector, point=[4400,3500])
        raw = teach_capture.capture_step(dict(id='demo', label='녹화한 버튼 누르기', action='visual-click', visual=spec))
        text = teach_capture.default_text(raw)
        raw['instruction'] = tasks.compile_instruction(raw, text)
        task = tasks.from_recording('Show details', 'Example.exe', 'Example', [raw])
        self.assertEqual(task['steps'][0]['action'], 'visual-click')
        plan = recorded_plan.compile_plan(task)
        self.assertEqual(plan['envelope']['recipe']['steps'][0]['visual'], spec)
        outer = dict(x=100, y=100, width=80, height=80)
        inner = dict(x=100, y=108, width=80, height=64)
        with patch.object(self.uia, 'bounds', side_effect=lambda el: outer if el is parent else inner, create=True):
            checkbox = dict(selector, role='checkbox', layout=[0,1000,10000,8000])
            self.assertIs(native.resolve(self.binding, self.uia, checkbox, root=self.root), button)
            inner['y'] += 1
            with self.assertRaisesRegex(win.BridgeError, 'target_role_changed'):
                native.resolve(self.binding, self.uia, checkbox, root=self.root)
            button.values.update({30003: 50002, 30031: False, 30041: True})
            with self.assertRaisesRegex(win.BridgeError, 'target_changed'):
                native.resolve(self.binding, self.uia, checkbox, root=self.root)
            button.values.update({30003: 50000, 30031: True})
        button.values[30019] = True
        with self.assertRaises(win.BridgeError):
            native.resolve(self.binding, self.uia, selector, root=self.root)
        button.values.update({30019: False, 30010: False})
        with self.assertRaisesRegex(win.BridgeError, 'target_changed'):
            native.resolve(self.binding, self.uia, selector, root=self.root)
        button.values[30010] = True
        self.node('', 50000, parent=parent)
        with self.assertRaisesRegex(win.BridgeError, 'target_ambiguous'):
            native.resolve(self.binding, self.uia, selector, root=self.root)

    def test_multiple_role_codes_are_or_conditions(self):
        group1, group2, button = self.node('One', 50026), self.node('Two', 50033), self.node('Three', 50000)
        self.assertEqual(native.find_all(self.uia, self.root, roles=('group',)), [group1, group2])
        self.assertIn(28, self.uia.condition_slots)
        self.assertEqual(button.reads, [])
        self.assert_closed()

    def test_recorded_parent_registers_offline_and_replays_a_single_step(self):
        import learned_tasks as tasks
        import python_workflow as flow
        import recorded_plan
        import teach_capture
        selector = dict(role='button', parent=dict(role='group', automation_id='Toolbar'))
        raw = teach_capture.capture_step(dict(id='demo', label='녹화한 버튼 누르기', action='visual-click',
                  visual=dict(surface='uia-control-point', selector=selector, point=[3500,6000])))
        raw['instruction'] = tasks.compile_instruction(raw, teach_capture.default_text(raw))
        source = tasks.from_recording('Open details', 'Example.exe', 'Example', [raw])
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / 'tasks'
            tasks.save_task(source, store)
            with patch.object(desktop_select, 'task_directory', return_value=store):
                recipe = recorded_plan.compile_saved(source, store)['envelope']['recipe']
                with patch.object(flow, 'run', side_effect=AssertionError('unexpected discovery')):
                    saved = flow.register(recipe, Path(tmp) / 'original', source_task=source)
                    self.assertEqual(saved['target_validation'], 'recorded_evidence')
                    changed = deepcopy(recipe)
                    changed['steps'][0]['visual']['selector']['parent']['automation_id'] = 'Other group'
                    destination = Path(tmp) / 'changed'
                    with self.assertRaisesRegex(ValueError, 'recorded_workflow_mismatch'):
                        flow.register(changed, destination, source_task=source)
                    self.assertFalse(destination.exists())
                for flags in ([], ['--only', '1']):
                    with self.subTest(flags=flags), patch.object(desktop_select, 'worker_receipt',
                            return_value=dict(status='completed_unverified', steps=[])) as worker:
                        args = desktop_select.parser().parse_args(['replay', '--task', source['name'],
                                      '--exe', source['exe'], '--window', source['window'], *flags])
                        outcome = desktop_select.fast_replay(source, args, {})
                        self.assertEqual(outcome['execution_engine'], 'saved_python_plan')
                        worker.assert_called_once()
                        self.assertEqual(worker.call_args.kwargs['payload']['recipe']['steps'][0]['visual']['selector'], selector)

    def test_exact_id_match_and_duplicate_ids_are_not_first_match(self):
        wanted = self.node()
        self.node('field')
        self.assertIs(self.resolve(), wanted)
        self.node()
        with self.assertRaisesRegex(win.BridgeError, '^target_ambiguous$'):
            self.resolve()

    def test_missing_target_is_distinct_from_ambiguous(self):
        self.node('Other')
        with self.assertRaisesRegex(win.BridgeError, '^target_missing$') as failure:
            self.resolve()
        self.assertEqual(failure.exception.target_lookup['reason'], 'no_eligible_match')
        self.assert_closed()

    def test_empty_compound_field_query_falls_back_to_one_exact_id_search_in_same_root(self):
        form = self.node('Form', 50026)
        wanted = self.node(parent=form)
        self.node(parent=self.node('Other', 50026))
        self.node(role=50000, parent=form)
        parents = [dict(role='group', automation_id='Form')]
        self.assertIs(self.resolve(ancestors=parents), wanted)
        self.assertEqual(len(self.uia.queries), 1)
        native_search = native.find_all
        def incomplete(uia, root, **kwargs):
            return [] if 'roles' in kwargs else native_search(uia, root, **kwargs)
        with patch.object(native, 'find_all', side_effect=incomplete) as search:
            self.assertIs(self.resolve(ancestors=parents), wanted)
            self.assertEqual(search.call_count, 2)
            search.assert_called_with(self.uia, self.root, automation_id='Field')
            with self.assertRaisesRegex(win.BridgeError, 'target_missing') as failure:
                self.resolve(ancestors=[dict(role='group', automation_id='Elsewhere')])
            self.assertEqual(failure.exception.target_lookup['reason'], 'ancestor_mismatch')
            self.node(parent=form)
            with self.assertRaisesRegex(win.BridgeError, 'target_ambiguous'):
                self.resolve(ancestors=parents)
        self.assert_closed()

    def test_id_search_keeps_role_protection_and_window_boundaries(self):
        self.node(role=50000)
        foreign = self.node(pid=8)
        hidden = self.node(parent=self.node('Private', 50026, secure=True))
        with self.assertRaisesRegex(win.BridgeError, 'target_missing') as failure:
            self.resolve()
        self.assertEqual(failure.exception.target_lookup['reason'], 'role_mismatch')
        for node in (foreign, hidden):
            self.assertFalse({30005, 30011, 30045} & set(node.reads))
        self.assert_closed()

    def test_scoped_root_disambiguates_equal_ids_in_other_groups(self):
        group, other = self.node('Form', 50026), self.node('Other', 50026)
        wanted = self.node(parent=group)
        self.node(parent=other)
        self.assertIs(native.resolve(self.binding, self.uia,
                                    dict(automation_id='Field', role='combobox'), root=group), wanted)

    def test_observation_disambiguates_only_duplicate_fields_inside_the_recorded_scope(self):
        import python_workflow as flow
        group, elsewhere = self.node('Form', 50026), self.node('Elsewhere', 50026)
        first, second = self.node(parent=group), self.node(parent=group)
        unrelated = self.node(parent=elsewhere)
        labels = {first: 'Old note', second: 'Comment', unrelated: 'Comment'}
        selector = dict(automation_id='Field', role='combobox', ancestors=[dict(role='group', automation_id='Form')])
        with patch.object(flow.app, 'field_label', side_effect=lambda b, u, e, r: {'semantic_label': labels[e]}) as label:
            found, _, _ = flow.resolve_step(self.binding, self.uia, self.root, selector, observation_label='Comment')
            self.assertIs(found, second)
            self.assertEqual([call.args[2] for call in label.call_args_list], [first, second])
            labels[first] = 'Comment'
            with self.assertRaisesRegex(win.BridgeError, 'target_ambiguous'):
                flow.resolve_step(self.binding, self.uia, self.root, selector, observation_label='Comment')
            with self.assertRaisesRegex(win.BridgeError, 'target_ambiguous'):
                flow.resolve_step(self.binding, self.uia, self.root, selector, observation_label='Unknown')
            self.uia.query_rows = [second]
            label.reset_mock()
            found, _, _ = flow.resolve_step(self.binding, self.uia, self.root, selector, observation_label='Comment')
            self.assertIs(found, second)
            label.assert_not_called()

    def test_nearest_first_ancestors_support_id_or_name(self):
        form = self.node('Form', 50026)
        group = self.node('Row', 50026, parent=form, name='Conditions')
        wanted = self.node(parent=group)
        self.node(parent=self.node('Elsewhere', 50026))
        self.assertIs(self.resolve(ancestors=[dict(role='group', name='Conditions'),
                                             dict(role='group', automation_id='Form')]), wanted)
        with self.assertRaisesRegex(win.BridgeError, '^target_missing$'):
            self.resolve(ancestors=[dict(role='group', automation_id='Form'),
                                    dict(role='group', name='Conditions')])

    def test_protected_or_unknown_ancestor_skips_candidate_before_identity_reads(self):
        for secure in (True, None):
            parent = self.node('Secret', 50026, secure=secure)
            child = self.node(parent=parent)
            self.uia.query_rows = [child]
            self.assertEqual(native.find_all(self.uia, self.root, roles=('combobox',)), [])
            self.assertFalse({30005, 30011, 30045, 30093} & set(child.reads + parent.reads))
            self.assertEqual(child.closed, 1)

    def test_foreign_pid_or_another_window_is_not_target_scope(self):
        foreign = self.node(pid=8)
        outside = Node(self.uia, 'Field', 50003, parent=Node(self.uia, 'Second', 50032))
        self.uia.query_rows = [foreign, outside]
        self.assertEqual(native.find_all(self.uia, self.root, roles=('combobox',)), [])
        self.assertFalse({30005, 30011} & set(foreign.reads + outside.reads))

    def test_limit_is_checked_before_candidate_metadata_and_handles_are_freed(self):
        a, b = self.node(), self.node()
        with self.assertRaisesRegex(win.BridgeError, '^target_candidates_incomplete$'):
            native.find_all(self.uia, self.root, automation_id='Field', limit=1)
        self.assertEqual((a.reads, b.reads), ([], []))
        self.assert_closed()

    def test_failed_find_closes_conditions_and_bstr(self):
        self.uia.query_error = 'accessibility_unavailable'
        with self.assertRaisesRegex(win.BridgeError, '^accessibility_unavailable$'):
            self.resolve()
        self.assert_closed()

    def test_process_lifetime_is_rechecked_after_search(self):
        wanted = self.node()
        self.binding.fail_after = 1
        with self.assertRaisesRegex(win.BridgeError, '^target_lifetime_changed$'):
            self.resolve()
        self.assertEqual(wanted.closed, 1)

    def test_selected_root_can_itself_be_the_registered_target(self):
        group = self.node('Form', 50026)
        self.assertIs(native.resolve(self.binding, self.uia,
                                    dict(automation_id='Form', role='group'), root=group), group)
        self.assertEqual(group.closed, 0)

    def test_invalid_selectors_do_not_search(self):
        for selector in ({'name': 'Field', 'automation_id': 'Field', 'role': 'combobox'},
                         {'automation_id': 'Field', 'role': 'unknown'},
                         {'automation_id': 'Field', 'role': 'combobox', 'ancestors': [{'name': 'Row'}]},
                         {'automation_id': 'Field', 'role': 'combobox', 'ancestors': [{'role': 'group'}]}):
            with self.assertRaises(win.BridgeError):
                native.resolve(self.binding, self.uia, selector)
        self.assertEqual(self.uia.queries, [])

    def test_no_unbounded_empty_query_and_no_invalid_limit(self):
        for query in ({}, {'roles': ('unknown',)}, {'roles': ('button',), 'limit': True},
                      {'automation_id': '  '}, {'automation_id': 'x\0y'}):
            with self.assertRaises(win.BridgeError):
                native.find_all(self.uia, self.root, **query)
        self.assertEqual(self.uia.queries, [])

    def test_protected_root_never_runs_native_search(self):
        self.root.values[30019] = True
        with self.assertRaisesRegex(win.BridgeError, '^target_protected$'):
            native.find_all(self.uia, self.root, roles=('combobox',))
        self.assertEqual(self.uia.queries, [])

    def test_raw_protected_ancestor_cannot_be_skipped_by_control_walker(self):
        hidden = self.node('PasswordWrapper', 50026, secure=True)
        child = self.node(parent=hidden)
        self.uia.parent = lambda element: self.root
        self.assertEqual(native.find_all(self.uia, self.root, roles=('combobox',)), [])
        self.assertNotIn(30011, hidden.reads)
        self.assertNotIn(30005, child.reads)

    def test_raw_walker_is_reused_only_in_the_same_uia_context(self):
        child = self.node()
        self.assertEqual(native.ancestry(self.uia, child, self.root), [child, self.root])
        self.assertEqual(native.ancestry(self.uia, child, self.root), [child, self.root])
        self.assertEqual(self.uia.raw_walker_requests, 1)


if __name__ == '__main__':
    unittest.main()
