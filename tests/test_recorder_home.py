"""Exercise the standalone home's handoff to the normal offline review storage."""
import os
from pathlib import Path
import tempfile
import unittest
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import patch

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
