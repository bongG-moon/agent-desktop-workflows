"""Preview must not drive a window or interpret offsets as replay instructions."""
from unittest import TestCase
from unittest.mock import Mock, patch

from test_teach_capture import capture
import position_preview as preview


class PositionPreviewTests(TestCase):
    def setUp(self):
        self.owner = Mock(hwnd=15)
        self.root = Mock()
        self.root.attributes.return_value = .85
        self.root.winfo_id.return_value = 90
        self.marker = Mock()
        self.rect = [-400, 90, 630, 500]
        self.step = dict(action='manual', recorded_gesture='drag', recorded_screen_point=[235, 149],
                         recorded_window_point=dict(x=135, y=49, width=630, height=500))
        self.preview = preview.Preview(self.root)
        for obj, key, value in (
                (preview, '_window_rect', Mock(return_value=self.rect)),
                (preview, '_marker', Mock(return_value=self.marker)),
                (preview.win, 'UIA', Mock(side_effect=AssertionError('no UIA for a native offset'))),
                (preview.win, 'root_window', lambda hwnd: hwnd),
                (preview.win, 'window_from_point', Mock(return_value=self.owner.hwnd))):
            p = patch.object(obj, key, value)
            p.start()
            self.addCleanup(p.stop)

    def test_translates_negative_monitor_and_closes_if_window_moves_again(self):
        self.preview.show(self.owner, dict(action='saved-step', saved=self.step), Mock())
        preview._marker.assert_called_once_with(self.root, (-265, 139))
        preview._window_rect.return_value = [-401, 90, 630, 500]
        _, check, count = self.root.after.call_args.args
        check(count)
        self.marker.destroy.assert_called_once()
        self.assertIsNone(self.preview.timer)

    def test_resize_and_external_cover_do_not_show_anything(self):
        with self.assertRaisesRegex(preview.PreviewError, '크기'):
            self.preview.show(self.owner, dict(self.step, recorded_window_point=dict(
                x=135, y=49, width=631, height=500)), Mock())
        preview.win.window_from_point.return_value = 42
        with self.assertRaisesRegex(preview.PreviewError, '가려'):
            self.preview.show(self.owner, self.step, Mock())
        preview._marker.assert_not_called()
        self.root.attributes.assert_not_called()
        self.root.after.assert_not_called()

    def test_editor_opacity_restored_on_error_and_cancel(self):
        preview.win.window_from_point.side_effect = [90, 42, 90, 15, 15]
        with self.assertRaises(preview.PreviewError):
            self.preview.show(self.owner, self.step, Mock())
        self.root.attributes.assert_called_with('-alpha', .85)
        self.preview.show(self.owner, self.step, Mock())
        self.root.attributes.assert_called_with('-alpha', 0)
        self.preview.close()
        self.preview.close()
        self.root.after_cancel.assert_called_once()
        self.marker.destroy.assert_called_once()
        self.root.attributes.assert_called_with('-alpha', .85)

    def test_screen_point_alone_never_guesses_the_live_location(self):
        with self.assertRaises(preview.PreviewError):
            preview._point(self.owner, dict(action='manual', recorded_screen_point=[-265, 139]), self.rect)
        preview._marker.assert_not_called()

    def test_legacy_table_offset_is_resolved_in_worker_without_image_capture(self):
        import threading
        import queue
        import control_lookup
        import result_cell
        output = queue.SimpleQueue()
        spec = dict(selector=dict(automation_id='results', role='group'), result_point=self.step['recorded_window_point'])
        with (patch.object(preview.tasks, 'taught_position', return_value=spec),
              patch.object(preview.win, 'UIA') as uia,
              patch.object(control_lookup, 'resolve', return_value='table'),
              patch.object(result_cell, 'position_at_coordinate', return_value=(-265, 139)) as offset):
            worker = threading.Thread(target=preview._lookup, args=(self.owner, self.step | {'recorded_window_point': None},
                                                                     self.rect, output))
            worker.start()
            worker.join(2)
            self.assertEqual(output.get_nowait(), (-265, 139))
            offset.assert_called_once_with(self.owner, uia.return_value.__enter__.return_value, 'table', spec['result_point'])
        self.assertFalse(self.root.mock_calls)
