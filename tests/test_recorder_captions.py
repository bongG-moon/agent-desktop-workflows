"""Editor and recording-library captions never become replay instructions."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/desktop-select/scripts'))
import learned_tasks as tasks
import recorder_home as home
import recorder_theme as theme
import review_drafts


def row(reason, text='', **metadata):
    step = dict(action='manual', label='직접 확인할 단계', recognition=dict(reason=reason), **metadata)
    return dict(step=step, form=dict(text=text))


class RecorderCaptionTests(unittest.TestCase):
    def test_mixed_recorded_gestures_share_numbering_and_leave_edits_untouched(self):
        rows = [
            row('capture_target_unavailable', recorded_gesture='click'),
            row('drag_needs_review', '선택한 내용 복사'),
            row('double_click_needs_review', '녹화한 항목 더블클릭'),
            row('drag_needs_review'),
            row('right_click_requires_menu_teaching'),
            row('recording_step_limit'),
        ]
        doc = dict(kind=review_drafts.KIND, rows=rows)
        before = deepcopy(doc)
        self.assertEqual(home.step_preview(doc), [
            '클릭 #1 — 대상 미인식', '선택한 내용 복사', '더블클릭 #2 — 대상 미인식',
            '드래그 #3 — 대상 미인식', '우클릭 #4 — 대상 미인식', '직접 확인할 단계 #5'])
        self.assertEqual(doc, before)
        self.assertEqual(home.step_preview(dict(doc, rows=rows[1:]))[:2],
                         ['선택한 내용 복사', '더블클릭 #1 — 대상 미인식'])

    def test_saved_and_reopened_manual_steps_match_without_changing_the_task(self):
        plan = dict(name='Demo', exe='Test.exe', window='Window', schema=1, steps=[
            dict(action='manual', reason='drag_needs_review'),
            dict(action='manual', reason='double_click_needs_review', instruction_draft='상품 행 열기'),
            dict(action='manual', reason='double_click_needs_review')])
        before = deepcopy(plan)
        expected = ['드래그 #1 — 대상 미인식', '상품 행 열기', '더블클릭 #2 — 대상 미인식']
        self.assertEqual(home.step_preview(plan), expected)
        draft = dict(kind=review_drafts.KIND, rows=review_drafts.rows_from_task(plan))
        self.assertEqual(home.step_preview(draft), expected)
        self.assertEqual(plan, before)

    def test_known_target_and_edited_steps_skip_gesture_inference(self):
        with patch.object(tasks, 'recorded_gesture', side_effect=AssertionError('unnecessary lookup')):
            caption = theme.step_captions()
            self.assertEqual(caption(dict(action='click', label='조회'), ''), '조회')
            self.assertEqual(caption(row('double_click_needs_review')['step'], '조회 행 열기'), '조회 행 열기')

    def test_sentence_alone_is_not_proof_of_a_gesture(self):
        text = '녹화한 항목 더블클릭'
        caption = theme.step_captions()
        self.assertEqual(caption(row('recording_step_limit')['step'], text), text)
        self.assertEqual(caption(row('recording_step_limit')['step'], ''), '직접 확인할 단계 #1')


if __name__ == '__main__':
    unittest.main()
