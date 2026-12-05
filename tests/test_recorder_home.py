"""Exercise the standalone home's handoff to the normal offline review storage."""
import os
from pathlib import Path
import tempfile
import unittest
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_teach_capture import capture, combo
import desktop_select as app
import learned_tasks as tasks
import recorder_home as home
import review_drafts


class RecorderHomeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        environment = patch.dict(os.environ, {'DESKTOP_SELECT_TASK_DIR': temp.name})
        environment.start()
        self.addCleanup(environment.stop)

    def test_edit_existing_without_app_opens_new_copy_and_selects_saved_instruction(self):
        name = '- 설비 조회'
        raw = dict(combo('Mode'), description='현재 상태를 선택')
        plan = tasks.from_recording(name, 'Demo.exe', 'Fixture', [raw])
        tasks.save_task(plan, self.directory)
        with patch.object(app, 'edit_recording') as edit, patch.object(app, 'windows') as scan:
            home.run_editor(name)
        owner, storage = edit.call_args.args
        self.assertIsNone(owner)
        self.assertEqual(storage.source, plan)
        self.assertNotEqual(storage.name, name)
        self.assertEqual(home.step_preview(plan), ['현재 상태를 선택'])
        scan.assert_not_called()
        self.assertEqual(tasks.list_tasks(), [name])

    def test_draft_goes_directly_to_in_place_review_with_saved_sentence(self):
        rows = [dict(step=capture.manual('capture_target_unavailable', 'step1'),
                     form=dict(text='현재 값 읽기', alias='', mode=None, argument=''))]
        review_drafts.ReviewStorage('초안', 'Demo.exe', 'Fixture', self.directory).save_draft(
            rows, 'instruction_target_unavailable', 1)
        with patch.object(app, 'edit_recording') as edit, patch.object(app, 'windows') as scan:
            home.run_editor('초안')
        owner, storage = edit.call_args.args
        self.assertIsNone(owner)
        self.assertEqual(storage.name, '초안')
        self.assertEqual(storage.initial_rows(), rows)
        self.assertEqual(home.step_preview(tasks.read_document('초안')), ['현재 값 읽기'])
        scan.assert_not_called()

    def test_new_recording_uses_the_existing_picker_and_capture(self):
        with patch.object(app, 'record_application', return_value={'status': 'cancelled'}) as record:
            self.assertEqual(home.run_editor(), {'status': 'cancelled'})
        record.assert_called_once_with(None)

    def test_return_from_renamed_draft_selects_its_visible_name(self):
        receipt = {'status': 'recorded', 'task': {'name': '이전 이름', 'display_name': '새 이름'}}
        with patch.object(home, 'run_editor', return_value=receipt), patch('builtins.print') as output:
            home.editor_child('새 이름')
        self.assertEqual(home.json.loads(output.call_args.args[0])['name'], '새 이름')

    def test_play_named_button_starts_one_new_trial_without_a_prompt(self):
        name = '- 조회'
        step = dict(action='open', target='Search', match='automation_id', role='button',
                    command_name='조회', expand=False)
        tasks.save_task(dict(schema=1, name=name, exe='Demo.exe', window='Fixture', steps=[step]), self.directory)
        with patch.object(home.messagebox, 'askyesno') as consent, patch.object(home.simpledialog, 'askstring') as value:
            first = home.playback_args(name, None)
            next_play = home.playback_args(name, None)
        self.assertEqual(first[:4], ['try-recording', '--task=' + name, '--summary', '--trial-id'])
        self.assertNotEqual(first[4], next_play[4])
        consent.assert_not_called()
        value.assert_not_called()

    def test_missing_value_and_physical_consent_apply_only_to_this_play(self):
        plan = dict(envelope=dict(recipe=dict(steps=[
            dict(action='set-value', selector={'role': 'textfield'}, parameter='장비'),
            dict(action='visual-click')])))
        with patch.object(tasks, 'load_task', return_value={}), patch('recorded_plan.compile_saved', return_value=plan), \
                patch.object(home.simpledialog, 'askstring', return_value='-A=2'), \
                patch.object(home.messagebox, 'askyesno', side_effect=[True, False]):
            args = home.playback_args('Test', None)
            self.assertIn('--set=장비=-A=2', args)
            self.assertIn('--allow-physical', args)
            self.assertIsNone(home.playback_args('Test', None))

    def test_delivered_input_is_not_reported_as_a_verified_outcome(self):
        self.assertIn('작업 창에서 확인', home.playback_message({'status': 'completed_unverified'}))
        self.assertIn('2단계', home.playback_message({'status': 'blocked', 'source_stopped_at': 2}))

    def test_return_to_library_refreshes_external_saves_without_losing_replay_notice(self):
        library = Mock(child=None, current=None)
        library.notice.cget.side_effect = ['재생됨', '']
        home.RecorderHome.refresh_on_return(library, SimpleNamespace(widget=library.root))
        library.refresh.assert_called_once_with()
        library.notice.configure.assert_called_once_with(text='재생됨')
        home.RecorderHome.refresh_on_return(library, SimpleNamespace(widget=library.steps))
        library.child = object()
        home.RecorderHome.refresh_on_return(library, SimpleNamespace(widget=library.root))
        library.refresh.assert_called_once()

    def test_switching_store_refreshes_selection_and_full_preview(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.addCleanup(root.destroy)
        personal = self.directory
        project = self.directory / 'project'
        name = '같은 이름'
        for store, text in ((personal, '개인 설명'), (project, '프로젝트 설명')):
            raw = dict(combo('Mode'), description=text)
            tasks.save_task(tasks.from_recording(name, 'Demo.exe', 'Fixture', [raw]), store)
        sources = SimpleNamespace(label='내 녹화', connected=False, can_choose=True)

        def switch(selected):
            sources.connected = selected
            sources.label = '시험 프로젝트' if selected else '내 녹화'
            os.environ['DESKTOP_SELECT_TASK_DIR'] = str(project if selected else personal)
            return True

        sources.choose = lambda _parent: switch(True)
        sources.use_personal = lambda _parent: switch(False)
        library = home.RecorderHome(root, projects=sources)
        root.update()
        self.assertIn('개인 설명', library.steps.get('1.0', 'end'))
        library.connect_project()
        root.update()
        self.assertEqual(library.location.get(), '시험 프로젝트')
        self.assertIn('프로젝트 설명', library.steps.get('1.0', 'end'))
        self.assertEqual(library.current, name)
        library.use_personal()
        root.update()
        self.assertIn('개인 설명', library.steps.get('1.0', 'end'))
        self.assertEqual(library.personal.winfo_manager(), '')
        self.assertEqual(str(library.steps.cget('state')), 'disabled')

    def test_list_name_editor_keeps_invalid_input_and_opens_the_renamed_recording(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.addCleanup(root.destroy)
        original, other, renamed = 'A 조회', 'B 조회', '장비 조회'
        for name in (original, other):
            raw = dict(combo('Mode'), description='현재 상태를 선택')
            tasks.save_task(tasks.from_recording(name, 'Demo.exe', 'Fixture', [raw]), self.directory)
        library = home.RecorderHome(root)
        root.update()
        self.assertEqual(library.name_entry.get(), original)
        self.assertTrue(library.rename_button.instate(['disabled']))
        self.assertTrue(library.names.bind('<F2>'))
        self.assertTrue(library.name_entry.bind('<Return>'))
        self.assertTrue(library.name_entry.bind('<Escape>'))
        library.focus_name()
        self.assertTrue(library.name_entry.selection_present())

        for invalid in (other, 'bad/name'):
            library.name_value.set(invalid)
            library.rename_button.invoke()
            library.refresh_on_return(SimpleNamespace(widget=root))
            self.assertTrue(library.notice.cget('text'))
            self.assertEqual(library.name_entry.get(), invalid)
            self.assertEqual(tasks.list_tasks(), [original, other])
        library.reset_name()
        self.assertEqual(library.name_entry.get(), original)
        self.assertTrue(library.rename_button.instate(['disabled']))

        library.name_value.set(renamed)
        library.rename_button.invoke()
        root.update()
        self.assertEqual(library.names.selection(), (renamed,))
        self.assertEqual(library.heading.cget('text'), renamed)
        self.assertEqual(library.name_entry.get(), renamed)
        self.assertIn('현재 상태를 선택', library.steps.get('1.0', 'end'))
        self.assertEqual(tasks.list_tasks(), [other, renamed])
        with patch.object(library, 'open_editor') as edit, patch.object(home, 'playback_args', return_value=None) as play:
            library.edit.invoke()
            library.play.invoke()
            edit.assert_called_once_with(original)
            play.assert_called_once_with(original, root)

        # Another window renames the previewed document, then gives the old
        # public title to the other recording while our name field is dirty.
        library.name_value.set('작성 중인 이름')
        review_drafts.rename_recording(renamed, '조회 최종')
        review_drafts.rename_recording(other, renamed)
        library.rename_button.invoke()
        self.assertIn('새로 고쳐', library.notice.cget('text'))
        self.assertEqual(library.name_entry.get(), '작성 중인 이름')
        self.assertEqual(tasks.read_document(renamed)['name'], other)
        with patch.object(library, 'open_editor') as edit, patch.object(home, 'playback_args', return_value=None) as play:
            library.edit.invoke()
            library.play.invoke()
            edit.assert_called_once_with(original)
            play.assert_called_once_with(original, root)
        library.refresh()
        root.update()
        self.assertEqual(library.current_key, original)
        self.assertEqual(library.name_entry.get(), '조회 최종')
