"""Exercise atomic creation, resumption and promotion in an isolated task directory."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/desktop-select/scripts'))
import desktop_select
import learned_tasks as tasks
import recorded_plan
import review_drafts
import teach_capture


class ReviewDraftStorageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.path = self.directory / 'draft.json'
        step = teach_capture.manual('capture_target_unavailable', 'field')
        self.rows = [{'step': step, 'form': {'alias': '조회 조건', 'text': '지정한 값으로 바꿔줘',
                                             'mode': 'required', 'argument': ''}}]

    def editor(self, name='draft'):
        return review_drafts.ReviewStorage(name, 'Demo.exe', '조건', self.directory)

    def fixed_steps(self):
        step = deepcopy(self.rows[0]['step'])
        step['instruction'] = tasks.compile_instruction(step, 'Family 조건을 Hybrid로 설정해줘')
        return [step]

    def create(self, name='draft'):
        return self.editor(name).save_draft(self.rows, 'invalid_instruction_argument', 1)

    def test_saved_review_is_visible_but_cannot_load_as_a_replay_task(self):
        saved = self.create()
        self.assertTrue(saved['draft'])
        self.assertEqual((saved['status'], saved['input_dispatched'], saved['step_number']), ('recorded', False, 1))
        self.assertEqual(tasks.list_tasks(self.directory), ['draft'])
        with self.assertRaisesRegex(tasks.TaskError, 'recording_draft_requires_review'):
            tasks.load_task('draft', self.directory)
        restored = self.editor()
        rows = restored.initial_rows()
        self.assertEqual(rows, self.rows)
        rows[0]['form']['argument'] = '제품군'
        self.assertEqual(restored.initial_rows(), self.rows)
        self.assertEqual(tasks.load_task('draft', self.directory, allow_review=True)['rows'], self.rows)

    def test_retaking_a_parameterized_legacy_field_preserves_its_optional_default(self):
        from test_teach_capture import combo
        original = teach_capture.capture_step(combo('Mode', 'Hybrid'))
        task = tasks.from_recording('Old', 'Demo.exe', '조건', [original])
        task['steps'][0]['parameter'] = '사용자 변수'
        source = review_drafts.rows_from_task(task)[0]['step']
        fresh = teach_capture.capture_step(combo('NewMode', 'N'))
        captured = review_drafts.retain_saved_arguments(source, fresh)
        edited = tasks.recorded_step(captured)
        self.assertEqual((edited['value'], edited['parameter'], edited['target']),
                         ('Hybrid', '사용자 변수', 'comboNewMode'))
        self.assertNotEqual(edited['recorded_effect'], 'matched')

    def test_interrupted_write_or_replace_preserves_original_and_can_retry(self):
        self.create()
        original = self.path.read_bytes()
        editor = self.editor()
        revised = editor.initial_rows()
        revised[0]['form']['text'] += ' 한 번만'
        for function in ('fsync', 'replace'):
            with self.subTest(function=function):
                with patch.object(tasks.os, function, side_effect=OSError('write interrupted')):
                    with self.assertRaisesRegex(tasks.TaskError, 'task_store_unavailable'):
                        editor.save_draft(revised, 'invalid_instruction_argument', 1)
                self.assertEqual(self.path.read_bytes(), original)
                self.assertEqual(list(self.directory.glob('.new-*')), [])
        self.assertTrue(editor.save_draft(revised, 'invalid_instruction_argument', 1)['draft'])
        self.assertEqual(self.editor().initial_rows(), revised)

    def test_two_resumed_editors_cannot_replace_a_newer_draft_or_promoted_task(self):
        for winner_promotes in (False, True):
            with self.subTest(winner_promotes=winner_promotes):
                name = 'promoted' if winner_promotes else 'revised'
                self.create(name)
                winner, stale = self.editor(name), self.editor(name)
                revised = winner.initial_rows()
                revised[0]['form']['alias'] = '편집된 이름'
                if winner_promotes:
                    winner.save_recording(self.fixed_steps())
                else:
                    winner.save_draft(revised, 'invalid_instruction_argument', 1)
                path = self.directory / (name + '.json')
                latest_bytes = path.read_bytes()
                with self.assertRaisesRegex(tasks.TaskError, 'recording_draft_changed'):
                    stale.save_draft(self.rows, 'invalid_instruction_argument', 1)
                with self.assertRaisesRegex(tasks.TaskError, 'recording_draft_changed'):
                    stale.save_recording(self.fixed_steps())
                self.assertEqual(path.read_bytes(), latest_bytes)
                if winner_promotes:
                    with self.assertRaisesRegex(tasks.TaskError, 'task_already_exists'):
                        self.editor(name)
                    self.assertEqual(tasks.load_task(name, self.directory)['steps'][0]['instruction']['value'], 'Hybrid')
                else:
                    self.assertEqual(self.editor(name).initial_rows(), revised)

    def test_racing_first_publication_cannot_clobber_an_existing_name(self):
        winner, late = self.editor(), self.editor()
        winner.save_recording(self.fixed_steps())
        original = self.path.read_bytes()
        with self.assertRaisesRegex(tasks.TaskError, 'task_already_exists'):
            late.save_draft(self.rows, 'invalid_instruction_argument', 1)
        with self.assertRaisesRegex(tasks.TaskError, 'task_already_exists'):
            late.save_recording(self.fixed_steps())
        self.assertEqual(self.path.read_bytes(), original)

    def test_rename_keeps_recording_plan_and_original_key_for_previous_receipts(self):
        store = self.editor()
        store.save_recording(self.fixed_steps())
        original = tasks.load_task('draft', self.directory)
        saved = recorded_plan.get_plan(original, self.directory)
        self.assertEqual(saved['status'], 'saved')
        files = [self.path, recorded_plan.plan_path(original, self.directory)]
        before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in files]
        rename = lambda old, new: review_drafts.rename_recording(old, new, self.directory)
        self.assertEqual(rename('draft', '조건 조회'), '조건 조회')
        self.assertEqual(tasks.list_tasks(self.directory), ['조건 조회'])
        self.assertEqual(tasks.display_name('draft', self.directory), '조건 조회')
        self.assertEqual(tasks.load_task('draft', self.directory), original)
        lookup = tasks.load_task('조건 조회', self.directory)
        self.assertEqual(lookup, original)
        self.assertEqual(recorded_plan.get_plan(lookup, self.directory)['status'], 'loaded')
        self.assertEqual(before, [(p.read_bytes(), p.stat().st_mtime_ns) for p in files])
        self.assertEqual(rename('조건 조회', '조건 조회'), '조건 조회')
        self.assertEqual(rename('조건 조회', 'draft'), 'draft')
        self.assertEqual(tasks.list_tasks(self.directory), ['draft'])
        with self.assertRaisesRegex(tasks.TaskError, 'task_not_found'):
            tasks.load_task('조건 조회', self.directory)

    def test_collision_invalid_name_and_failed_rename_leave_both_recordings_intact(self):
        self.create()
        self.create('다른 녹화')
        rename = lambda old, new: review_drafts.rename_recording(old, new, self.directory)
        rename('draft', '변경한 이름')
        for name, code in (('다른 녹화', 'task_already_exists'), ('', 'invalid_task_name'),
                           ('CON', 'invalid_task_name'), ('bad/name', 'invalid_task_name')):
            with self.subTest(name=name), self.assertRaisesRegex(tasks.TaskError, code):
                rename('변경한 이름', name)
        with self.assertRaisesRegex(tasks.TaskError, 'recording_name_reserved') as error:
            rename('다른 녹화', 'draft')
        self.assertIn('변경한 이름', review_drafts.name_error(error.exception))
        with patch.object(tasks.os, 'replace', side_effect=OSError('interrupted')):
            with self.assertRaisesRegex(tasks.TaskError, 'task_store_unavailable'):
                rename('변경한 이름', '세 번째 이름')
        self.assertEqual(set(tasks.list_tasks(self.directory)), {'변경한 이름', '다른 녹화'})
        self.assertEqual(self.editor('변경한 이름').initial_rows(), self.rows)

    def test_new_capture_and_copy_save_the_chosen_name_and_recheck_late_collisions(self):
        capture = self.editor('자동 이름')
        self.assertEqual(capture.select_name('첫 번째'), '첫 번째')
        capture.select_name('저장할 이름')
        self.assertEqual(capture.save_recording(self.fixed_steps())['task']['name'], '저장할 이름')
        owner = tasks.read_document('저장할 이름', self.directory)
        copy = review_drafts.ReviewStorage('기본 사본', owner['exe'], owner['window'], self.directory, source=owner)
        with self.assertRaisesRegex(tasks.TaskError, 'task_already_exists'):
            copy.select_name('저장할 이름')
        copy.select_name('다른 결과')
        self.create('다른 결과')
        with self.assertRaisesRegex(tasks.TaskError, 'task_already_exists'):
            copy.save_recording(self.fixed_steps())
        copy.select_name('최종 사본')
        self.assertEqual(copy.save_recording(self.fixed_steps())['task']['name'], '최종 사본')
        self.assertEqual(tasks.read_document('저장할 이름', self.directory), owner)
        self.assertEqual(set(tasks.list_tasks(self.directory)), {'저장할 이름', '다른 결과', '최종 사본'})

    def test_renamed_draft_can_save_in_place_or_under_chosen_copy_name(self):
        self.create()
        review_drafts.rename_recording('draft', '다듬을 초안', self.directory)
        original_bytes = self.path.read_bytes()
        draft = self.editor('다듬을 초안')
        self.assertEqual(draft.name, '다듬을 초안')
        draft.select_name('수정한 사본')
        draft.save_draft(self.rows, 'invalid_step_instruction', 1)
        self.assertEqual(self.path.read_bytes(), original_bytes)
        draft.select_name('다듬을 초안')
        draft.save_recording(self.fixed_steps())
        self.assertEqual(set(tasks.list_tasks(self.directory)), {'다듬을 초안', '수정한 사본'})
        self.assertEqual(tasks.load_task('다듬을 초안', self.directory), draft.saved_plan)
        self.assertEqual(self.editor('수정한 사본').initial_rows(), self.rows)

    def test_destination_becoming_a_display_name_after_prompt_cannot_be_overwritten(self):
        pending = self.editor('신규')
        pending.select_name('먼저 선택')
        self.create()
        review_drafts.rename_recording('draft', '먼저 선택', self.directory)
        with self.assertRaisesRegex(tasks.TaskError, 'task_already_exists'):
            pending.save_draft(self.rows, 'invalid_step_instruction', 1)
        self.assertEqual(tasks.list_tasks(self.directory), ['먼저 선택'])
        self.assertEqual(self.editor('먼저 선택').previous['name'], 'draft')

    def test_stale_selection_does_not_rename_the_next_owner_of_a_reused_title(self):
        self.create()
        self.create('두 번째')
        rename = review_drafts.rename_recording
        rename('draft', '목록에서 선택', self.directory)
        editing = self.editor('목록에서 선택')
        rename('목록에서 선택', '영구 이름', self.directory)
        rename('두 번째', '목록에서 선택', self.directory)
        with self.assertRaisesRegex(tasks.TaskError, 'recording_name_changed'):
            rename('목록에서 선택', '엉뚱한 이름', self.directory, expected_key='draft')
        with self.assertRaisesRegex(tasks.TaskError, 'recording_name_changed'):
            editing.save_recording(self.fixed_steps())
        self.assertEqual(tasks.read_document('목록에서 선택', self.directory)['name'], '두 번째')
        self.assertTrue(self.editor('영구 이름').previous['kind'] == review_drafts.KIND)

    def test_malformed_review_and_wrong_window_fail_without_replacing_it(self):
        self.create()
        original = self.path.read_bytes()
        for exe, window in [('Other.exe', '조건'), ('Demo.exe', '다른 창')]:
            with self.subTest(exe=exe, window=window), self.assertRaisesRegex(tasks.TaskError, 'recorded_window_mismatch'):
                review_drafts.ReviewStorage('draft', exe, window, self.directory)
        invalid = deepcopy(self.rows)
        invalid[0]['form']['mode'] = 'invalid'
        for rows, number in ((invalid, 1), (self.rows * 2, 1), (self.rows, 3)):
            with self.assertRaisesRegex(tasks.TaskError, 'invalid_recording_draft'):
                self.editor().save_draft(rows, 'invalid_step_instruction', number)
        self.assertEqual(self.path.read_bytes(), original)
        self.path.write_bytes(original.replace(b'"mode": "required"', b'"mode": "invalid"'))
        malformed = self.path.read_bytes()
        self.assertNotEqual(malformed, original)
        with self.assertRaisesRegex(tasks.TaskError, 'invalid_recording_draft'):
            self.editor()
        self.assertEqual(self.path.read_bytes(), malformed)

    def test_plan_failure_after_promotion_keeps_valid_task_and_successful_save_receipt(self):
        self.create()
        editor = self.editor()

        def accept_correction(owner, *, title, initial_draft, initial_step, save_recording, save_draft, on_ready,
                              locate_window, section, tk_owner, recording_name, select_name, name_label):
            self.assertIsNone(tk_owner)
            self.assertIsNone(section)
            self.assertIsNone(on_ready)
            self.assertEqual(initial_draft, self.rows)
            self.assertEqual(initial_step, editor.previous['step_number'])
            self.assertEqual(recording_name, editor.name)
            self.assertEqual(name_label, '녹화 이름')
            select_name(recording_name)
            return save_recording(self.fixed_steps())

        with (patch.object(teach_capture, 'capture', side_effect=accept_correction),
              patch.object(desktop_select, 'task_directory', return_value=self.directory),
              patch.object(recorded_plan, 'get_plan', side_effect=RuntimeError('plan interrupted'))):
            saved = desktop_select.edit_recording(None, editor)
        self.assertEqual(saved['status'], 'recorded')
        self.assertFalse(saved['input_dispatched'])
        self.assertEqual(saved['execution_plan']['status'], 'unavailable')
        published = tasks.load_task('draft', self.directory)
        self.assertEqual(published, editor.saved_plan)
        self.assertEqual(published['steps'][0]['instruction']['value'], 'Hybrid')
