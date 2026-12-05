from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/desktop-select/scripts'))
import desktop_select  # Load the packaged bridge before its adapters.
import hosted_control as hosted
import learned_tasks as tasks
import python_workflow as flow
import recorded_plan
import review_drafts
import teach_capture


class HostedButtons(unittest.TestCase):
    spec = {'exe': 'Content.exe', 'class_name': 'ContentSurface',
            'branch': {'automation_id': 'Navigation', 'role': 'custom'}}

    def recorded(self):
        raw = dict(id='sample', action='click', hosted_window=deepcopy(self.spec),
                   recognition=dict(target='identified', action='supported', result='manual'),
                   target=dict(kind='element', locator=dict(role='button', automation_id='Run', name='시작')))
        raw = teach_capture.capture_step(raw)
        raw['instruction'] = tasks.compile_instruction(raw, '시작 버튼을 눌러줘')
        return tasks.from_recording('example', 'Frame.exe', 'Example', [raw])

    def test_recording_to_recipe_preserves_explicit_native_scope(self):
        task = self.recorded()
        recipe = recorded_plan.compile_plan(task)['envelope']['recipe']
        self.assertEqual(flow.validate(recipe)['steps'][0]['hosted_window'], self.spec)
        for extra in ({'action': 'set-value', 'value': 'x'}, {'hosted_window': dict(self.spec, exe='../Other.exe')}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                flow.validate(dict(recipe, steps=[dict(recipe['steps'][0], **extra)]))

    def test_project_revision_named_replay_and_registration_keep_the_host(self):
        source = self.recorded()
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / 'tasks'
            tasks.save_task(source, store)
            revision = review_drafts.ReviewStorage('copy', source['exe'], source['window'], store, source=source)
            edits = teach_capture.StepEdits()
            rows = edits.restore_rows(revision.initial_rows())
            edits.store(rows[0], '', '시작 버튼을 클릭해줘')
            revision.save_recording(edits.apply(rows))
            copy = tasks.load_task('copy', store)
            self.assertEqual(copy['steps'][0]['hosted_window'], self.spec)
            self.assertEqual(tasks.load_task('example', store), source)
            with patch.object(desktop_select, 'task_directory', return_value=store):
                recipe = recorded_plan.compile_saved(copy, store)['envelope']['recipe']
                destination = Path(tmp) / 'run-hosted'
                with patch.object(flow, 'run', side_effect=AssertionError('unnecessary observation')):
                    self.assertEqual(flow.register(recipe, destination, source_task=copy)['status'], 'registered')
                registered = json.loads((destination / 'workflow.json').read_text(encoding='utf8'))
                self.assertEqual(registered['steps'][0]['hosted_window'], self.spec)
                for flags in ([], ['--only', '1']):
                    with self.subTest(flags=flags), patch.object(desktop_select, 'worker_receipt',
                            return_value={'status': 'completed_unverified', 'steps': []}) as worker:
                        args = desktop_select.parser().parse_args(['replay', '--task', 'copy', '--exe', 'Frame.exe',
                                                                  '--window', 'Example', *flags])
                        outcome = desktop_select.fast_replay(copy, args, {})
                        self.assertEqual(outcome['execution_engine'], 'saved_python_plan')
                        worker.assert_called_once()
                        self.assertEqual(worker.call_args.kwargs['payload']['recipe']['steps'][0]['hosted_window'],
                                         self.spec)

    def test_provider_replacement_and_native_reparenting_block_original_binding(self):
        frame = Mock(hwnd=11, pid=1)
        content = hosted._Content(frame, 22, 2, ('Content.exe', 'created'), self.spec)
        with (patch.object(hosted, '_native_child', return_value=True) as child,
              patch.object(hosted.win, 'window_class', return_value='ContentSurface'),
              patch.object(hosted.win, '_process_identity', return_value=('Content.exe', 'created')) as identity):
            content.check()
            identity.return_value = ('Content.exe', 'restarted')
            with self.assertRaisesRegex(hosted.win.BridgeError, 'hosted_window_changed'):
                content.check()
            child.return_value = False
            identity.return_value = ('Content.exe', 'created')
            with self.assertRaisesRegex(hosted.win.BridgeError, 'hosted_window_changed'):
                content.check()

    def test_host_container_must_prove_native_identity_and_password_boundary(self):
        frame, uia = Mock(hwnd=11, pid=1), Mock()
        outer, window = Mock(), Mock()
        uia.from_handle.side_effect = lambda h: {11: outer, 22: window}[h]
        uia.pid.return_value = 2
        props = {30020: 22, 30019: None, 30003: 50032}
        window.property.side_effect = props.get
        with (patch.object(hosted, '_native_child', return_value=True),
              patch.object(hosted.lookup, '_raw_parent', return_value=outer),
              patch.object(hosted.lookup, 'ancestry') as ancestry):
            self.assertIs(hosted._envelope(frame, uia, 22, 2), window)
            ancestry.assert_called_once_with(uia, outer, outer, pid=1)
            for unsafe in ({30019: True}, {30003: 50004}, {30043: True}, {30020: 33}):
                with self.subTest(change=unsafe), self.assertRaises(hosted.win.BridgeError):
                    window.property.side_effect = (props | unsafe).get
                    hosted._envelope(frame, uia, 22, 2)

    def test_ambiguous_named_branch_or_foreign_provider_never_supply_target(self):
        frame, uia, window, valid_child, other_child = (Mock() for _ in range(5))
        content = hosted._Content(frame, 22, 2, ('Content.exe', 'created'), self.spec)
        client = hosted._ContentUIA(uia, content)
        uia.pid.return_value = 2
        uia.secure.return_value = False
        uia.same.side_effect = lambda left, right: left is right
        uia.children.return_value = [valid_child, other_child]
        with (patch.object(hosted, '_envelope', return_value=window),
              patch.object(hosted.lookup, '_raw_parent', return_value=window),
              patch.object(hosted, '_identity', return_value=self.spec['branch'])):
            with self.assertRaisesRegex(hosted.win.BridgeError, 'hosted_branch_ambiguous'):
                client.from_handle(22)
            uia.secure.side_effect = lambda item: item is other_child
            self.assertIs(client.from_handle(22), valid_child)
            uia.pid.return_value = 9
            with self.assertRaisesRegex(hosted.win.BridgeError, 'hosted_branch_missing'):
                client.from_handle(22)
