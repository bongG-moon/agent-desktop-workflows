"""0.4 recording locations remain editable without an observed combo value."""
import copy
from pathlib import Path
import queue
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/desktop-select/scripts'))
import desktop_select as app
import learned_tasks as tasks
import recorded_plan
import review_drafts
import teach_capture as capture
from test_teach_capture import combo


class LocationEditsTests(unittest.TestCase):
    def test_click_location_survives_field_revision_draft_reopen_and_copy_but_not_execution(self):
        notes = capture.CaptureNotes()
        worker = capture._Worker(Mock(hwnd=5), Mock(), notes, queue.Queue(), queue.Queue())
        notes.add(combo())
        worker.recent_click = dict(step_id='one', observation=dict(window=5, node=dict(secure=False, role='combobox')))
        position = dict(x=20, y=45, width=500, height=400)
        worker._remember_double_target(dict(action='click', window=5, scope_proven=True, x=-80, y=0,
                                            recorded_window_point=position))
        notes.add(combo(value='Hybrid'))
        raw, = notes.snapshot()
        self.assertEqual(tasks.recorded_position_text(raw), '화면 (-80, 0)')
        edits = capture.StepEdits()
        edits.store(raw, '', '이 항목을 {Family}로 설정')
        with tempfile.TemporaryDirectory() as tmp:
            storage = review_drafts.ReviewStorage('Sample', 'Demo.exe', 'Demo', Path(tmp))
            storage.save_draft(edits.review_rows([raw]), 'needs_review', 1)
            storage = review_drafts.ReviewStorage('Sample', 'Demo.exe', 'Demo', Path(tmp))
            edits = capture.StepEdits()
            rows = edits.restore_rows(storage.initial_rows())
            storage.save_recording(edits.apply(rows))
            source = tasks.load_task('Sample', Path(tmp))
            edits = capture.StepEdits()
            row, = edits.restore_rows(review_drafts.rows_from_task(source))
            self.assertEqual(tasks.recorded_position_text(row), '화면 (-80, 0)')
            self.assertEqual(tasks.recorded_window_point(row), position)
            self.assertEqual(tasks.recorded_gesture(row), 'click')
            edits.store(row, '선택', '이 항목을 {Type}로 설정')
            copied = tasks.from_recording('Copy', 'Demo.exe', 'Demo', edits.apply([row]))
        tasks._validate(copied)
        self.assertEqual(tasks.recorded_position_text(copied['steps'][0]), '화면 (-80, 0)')
        self.assertEqual(tasks.recorded_window_point(copied['steps'][0]), position)
        self.assertEqual(tasks.recorded_gesture(copied['steps'][0]), 'click')
        self.assertTrue(set(tasks.PRESS_FIELDS).isdisjoint(tasks.summary(copied)['steps'][0]))
        recipe = recorded_plan.compile_plan(copied)['envelope']['recipe']
        self.assertTrue(set(tasks.PRESS_FIELDS).isdisjoint(recipe['steps'][0]))
        self.assertEqual(recipe['steps'][0]['parameter'], 'Type')
        invoke = Mock(return_value=dict(status='verified', input_dispatched=False, effect_verification='matched'))
        tasks.replay(copied, 'Demo.exe', 'Demo', {'Type': 'N'}, invoke)
        self.assertTrue(set(tasks.PRESS_FIELDS).isdisjoint(invoke.call_args.args[0]))

    def test_untrusted_or_protected_press_does_not_record_coordinates(self):
        notes = capture.CaptureNotes()
        worker = capture._Worker(Mock(hwnd=5), Mock(), notes, queue.Queue(), queue.Queue())
        notes.add(combo())
        event = dict(action='click', window=5, scope_proven=True, x=10, y=20)
        for down, secure in ((dict(event, scope_proven=False), False), (event, True),
                             (dict(event, x=True), False), (dict(event, y=2**31), False)):
            worker.recent_click = dict(step_id='one', observation=dict(window=5, node=dict(secure=secure)))
            worker._remember_double_target(down)
            self.assertTrue(set(tasks.PRESS_FIELDS).isdisjoint(notes.snapshot()[0]))
        with self.assertRaisesRegex(tasks.TaskError, 'invalid_recorded_screen_point'):
            tasks._validate_step(dict(tasks.recorded_step(combo()), recorded_screen_point=[0, 'text']), set())
        with self.assertRaisesRegex(tasks.TaskError, 'invalid_recorded_window_point'):
            tasks._validate_step(dict(tasks.recorded_step(combo()), recorded_window_point=dict(
                x=10, y=5, width=10, height=20)), set())
        with self.assertRaisesRegex(tasks.TaskError, 'invalid_recorded_gesture'):
            tasks._validate_step(dict(tasks.recorded_step(combo()), recorded_gesture='arbitrary'), set())

    def test_legacy_gesture_uses_recognition_not_a_free_form_instruction(self):
        for reason, gesture in (('double_click_needs_review', 'double-click'), ('drag_needs_review', 'drag'),
                                ('right_click_requires_menu_teaching', 'right-click'),
                                ('capture_target_unavailable', '')):
            raw = capture.manual(reason)
            raw['description'] = '더블클릭'
            self.assertEqual(tasks.recorded_gesture(raw), gesture)
            self.assertEqual(tasks.recorded_gesture({'action': 'saved-step', 'saved': tasks.recorded_step(raw)}), gesture)
            self.assertIsNone(tasks.recorded_window_point(raw))

    def test_position_sources_are_not_guessed_from_bounding_boxes_or_marker_offsets(self):
        self.assertEqual(tasks.recorded_position_text(dict(action='press-key')), '')
        self.assertEqual(tasks.recorded_position_text(dict(visual={'offset': [5, 6]}, bounds=[1, 2, 3, 4])), '')
        self.assertEqual(tasks.recorded_position_text(dict(menu_window_point=[.1, .25])), '창 기준 (10.00%, 25.00%)')
        visual = dict(surface='uia-control-point', point=[2500, 10000])
        self.assertEqual(tasks.recorded_position_text(dict(visual=visual)), '요소 기준 (25.00%, 100.00%)')

    def test_known_unreadable_combo_keeps_location_for_user_instruction(self):
        raw = combo()
        raw.pop('value')
        raw.update(action='manual', recognition={'target': 'identified', 'action': 'manual',
                   'result': 'manual', 'reason': 'combo_value_unobserved'})
        step = capture.capture_step(raw)
        self.assertEqual((step['id'], step['action']), ('one', 'teach-target'))
        edits = capture.StepEdits()
        edits.store(step, '', '이 항목을 N으로 설정')
        result = tasks.recorded_step(edits.apply([step])[0])
        self.assertEqual((result['target'], result['instruction']['value']), ('comboMode', 'N'))

    def test_peer_metadata_and_point_to_value_revision_keep_explicit_variable(self):
        raw = combo()
        raw.pop('value')
        raw.update(action='teach-target', recognition={'target': 'identified', 'action': 'requires_instruction',
                   'result': 'manual', 'reason': 'combo_choice_unproven'})
        step = capture.capture_step(raw)
        edits = capture.StepEdits()
        edits.store(step, '제품군', '이 항목을 {Family}로 설정')
        changed = capture.capture_step(combo(value='Hybrid'))
        changed['target']['locator'].update(name='temporary provider caption', runtime_id=[1, 20],
                                            bounds={'x': 300, 'y': 400})
        final = tasks.recorded_step(edits.apply([changed])[0])
        self.assertEqual(final['instruction']['parameter'], 'Family')
        self.assertNotIn('value', final)
        self.assertEqual(edits.form(changed)[0], '이 항목을 {Family}로 설정')

    def test_freeform_draft_survives_save_and_can_be_completed_structurally(self):
        step = capture.capture_step(combo())
        edits = capture.StepEdits()
        edits.store(step, '제품군', '실행할 때 요청한 제품군으로')
        self.assertEqual(edits.form(step)[0], '실행할 때 요청한 제품군으로')
        self.assertEqual(edits.alias(step), '제품군')
        saved = tasks.recorded_step(edits.apply([step])[0])
        self.assertEqual(saved['instruction_draft'], '실행할 때 요청한 제품군으로')
        self.assertEqual(saved['target'], 'comboMode')
        edits.store(step, '제품군', '실행할 때 요청한 제품군으로', 'required', 'Family')
        self.assertEqual(edits.apply([step])[0]['instruction']['parameter'], 'Family')
        edits.forget(step['id'])
        self.assertEqual(edits.get(step), {})
        self.assertEqual(edits.alias(step), '')

    def test_explicit_alias_link_binds_screen_name_to_recorded_control(self):
        step = capture.capture_step(combo())
        sentence = 'MES Setup조건을 N으로 설정해줘'
        subject = tasks.instruction_subject(sentence)
        self.assertEqual(subject, 'MES Setup')
        edits = capture.StepEdits()
        edits.store(step, subject, sentence)
        result = tasks.recorded_step(edits.apply([step])[0])
        self.assertEqual(result['target'], 'comboMode')
        self.assertEqual(result['instruction']['value'], 'N')
        self.assertEqual(tasks.instruction_subject('입력받은 변수를 FAMILY조건에 입력해줘'), 'FAMILY')

    def test_drafts_are_valid_sentences_and_do_not_invent_unknown_value(self):
        for raw in (combo(), dict(combo(), action='click', target={'kind': 'element',
                     'locator': {'role': 'button', 'automation_id': 'search'}})):
            step = capture.capture_step(raw)
            draft = capture.default_text(step)
            self.assertIsNotNone(tasks.compile_instruction(step, draft))
        step = combo()
        step.pop('value')
        step.update(action='teach-target', recognition={'target': 'identified', 'action': 'requires_instruction',
                    'result': 'manual', 'reason': 'combo_choice_unproven'})
        draft = capture.default_text(capture.capture_step(step))
        self.assertEqual(draft, '입력받은 변수를 Mode 조건에 입력해줘')
        self.assertEqual(tasks.compile_instruction(capture.capture_step(step), draft)['mode'], 'required')

    def test_clicked_combo_is_immediately_recorded_before_value_readback(self):
        binding, uia = Mock(hwnd=5), Mock()
        notes = capture.CaptureNotes()
        worker = capture._Worker(binding, Mock(), notes, queue.Queue(), queue.Queue())
        worker.uia = uia
        uia.same.return_value = True
        uia.secure.return_value = False
        observed = {'element': object(), 'window': 5, 'node': {'secure': False, 'enabled': True,
                    'role': 'combobox', 'semantic_label': 'Mode', 'locator': combo()['target']['locator']}}
        worker.combo_for = Mock(return_value=observed)

        def watch(*args):
            worker.watched = observed

        with patch.object(capture.recorder.CaptureWorker, 'capture_action', side_effect=watch):
            step_id = worker.capture_action({'action': 'click'}, observed)
        step, = notes.snapshot()
        self.assertEqual((step['id'], step['action']), (step_id, 'teach-target'))
        with patch.object(capture.bridge, '_current_combo', side_effect=AssertionError('no new full tree')):
            self.assertTrue(worker._emit_point())
        self.assertEqual(len(notes.snapshot()), 1)
        self.assertEqual(notes.snapshot()[0]['id'], step_id)

    def test_different_ancestor_does_not_inherit_draft_or_alias(self):
        step = capture.capture_step(combo())
        edits = capture.StepEdits()
        edits.store(step, 'alias', '이 항목을 {Family}로 설정')
        changed = copy.deepcopy(step)
        changed['target']['locator']['ancestors'] = [{'role': 'group', 'automation_id': 'different'}]
        self.assertEqual(edits.alias(changed), '')
        self.assertEqual(edits.apply([changed])[0]['instruction']['mode'], 'fixed')
        self.assertNotIn('parameter', edits.apply([changed])[0]['instruction'])

    def test_recorder_adapter_uses_shared_local_label_resolution(self):
        uia = capture._CaptureUIA.__new__(capture._CaptureUIA)
        uia.binding = Mock()
        with patch.object(app, 'field_label', return_value={'semantic_label': 'Family', 'label_source': 'sibling_geometry'}) as read:
            result = uia.semantic_label('combo', 'root')
        read.assert_called_once_with(uia.binding, uia, 'combo', 'root')
        self.assertEqual(result['semantic_label'], 'Family')


if __name__ == '__main__':
    unittest.main()
