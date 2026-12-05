from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/desktop-select/scripts'))
import desktop_select as app
import grounding
import live_recovery
from test_recorded_plan import recording


class RecoveryCommandsTests(unittest.TestCase):
    def test_scoped_observation_finds_reusable_button_in_deep_region(self):
        def element(key, parent, role, name):
            return dict(path=key, parent_path=parent, role=role, name=name, secure=False,
                        enabled=True, offscreen=False)
        nodes = [element('root', '', 'window', 'Dashboard'),
                 element('content', 'root', 'group', 'Results'),
                 element('side', 'root', 'group', 'Sidebar')]
        parent = 'content'
        for i in range(6):
            path = 'layout' + str(i)
            nodes.append(element(path, parent, 'group', path))
            parent = path
        nodes += [element('a', parent, 'button', 'View'), element('b', 'side', 'button', 'View')]
        with patch.object(app, 'observe', return_value=(nodes, [])) as observe:
            mapping = live_recovery._targets(app, None, None, [('View', 'button', 'Results')])
            observe.assert_called_once()
        scoped, = [field for field in mapping if 'binding_scopes' in field]
        selector = scoped['binding_scopes']['Results']
        self.assertEqual(selector['ancestors'], [dict(role='group', name='Results')])
        self.assertEqual(nodes[app.tasks.locate_target(nodes, selector)[0]]['path'], 'a')

    def test_continue_saved_supplement_preserves_prefix_and_moves_window_source(self):
        base = recording()
        tail = dict(base, name='supplement', steps=[deepcopy(base['steps'][-1]), dict(
            action='open', target='ok', role='button', match='automation_id', expand=False,
            window_context=dict(after_step=1, exe='Form.exe', title='Details'))])
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, 'task_directory', return_value=Path(tmp)), \
                patch.object(app, 'windows') as windows:
            app.tasks.save_task(base, tmp)
            app.tasks.save_task(tail, tmp)
            args = app.parser().parse_args(['continue-recording','--task',base['name'],'--supplement','supplement',
                                            '--from-step','3'])
            result = app.run(args)
            saved = app.tasks.load_task(result['task']['name'], tmp)
            self.assertEqual(saved['steps'][:2], base['steps'][:2])
            self.assertEqual(saved['steps'][3]['window_context']['after_step'], 3)
            self.assertEqual(app.tasks.load_task('supplement', tmp), tail)
            self.assertEqual(app.tasks.load_task(base['name'], tmp), base)
            windows.assert_not_called()

    def test_continue_editor_receives_the_real_replacement_or_append_range(self):
        base = recording()
        count = len(base['steps'])
        with (tempfile.TemporaryDirectory() as tmp, patch.object(app, 'task_directory', return_value=Path(tmp)),
              patch.object(app, 'windows'), patch.object(app, 'pick_window'), patch.object(app.bridge, 'Binding'),
              patch.object(app, 'guard'), patch.object(app, 'edit_recording', return_value={'status':'cancelled'}) as ui):
            app.tasks.save_task(base, tmp)
            for options, first in ((['--from-step', '2'], 2), ([], count + 1)):
                args = app.parser().parse_args(['continue-recording', '--task', base['name'], *options])
                self.assertEqual(app.run(args), {'status':'cancelled'})
                self.assertEqual(ui.call_args.kwargs['section'], (first, count))
            self.assertEqual(app.tasks.load_task(base['name'], tmp), base)

    def test_continuation_editor_names_the_merged_copy(self):
        base = recording()
        with (tempfile.TemporaryDirectory() as tmp, patch.object(app, 'task_directory', return_value=Path(tmp)),
              patch.object(app, 'windows'), patch.object(app, 'pick_window'), patch.object(app.bridge, 'Binding'),
              patch.object(app, 'guard')):
            app.tasks.save_task(base, tmp)

            def finish(_owner, storage, *, copy_destination, **_):
                initial, select_name = copy_destination
                self.assertEqual(initial, base['name'] + ' - 수정본')
                for occupied in (base['name'], storage.name):
                    with self.assertRaisesRegex(app.tasks.TaskError, 'task_already_exists'):
                        select_name(occupied)
                select_name('이어 녹화한 점검')
                tail = dict(base, name=storage.name, steps=base['steps'][:1])
                app.tasks.save_task(tail, tmp)
                return dict(status='recorded', task=app.tasks.summary(tail))

            with patch.object(app, 'edit_recording', side_effect=finish):
                result = app.run(app.parser().parse_args(['continue-recording', '--task', base['name']]))
            name = result['task']['name']
            self.assertEqual(name, '이어 녹화한 점검')
            self.assertEqual(app.tasks.load_task(name, tmp)['steps'], base['steps'] + base['steps'][:1])
            self.assertEqual(app.tasks.load_task(base['name'], tmp), base)

    def test_renamed_source_cannot_be_used_as_its_own_supplement(self):
        base = recording()
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, 'task_directory', return_value=Path(tmp)):
            app.tasks.save_task(base, tmp)
            app.review_drafts.rename_recording(base['name'], '야간 조회', tmp)
            args = app.parser().parse_args(['continue-recording', '--task', '야간 조회', '--supplement', base['name']])
            with self.assertRaisesRegex(app.tasks.TaskError, 'supplement_name_conflict'):
                app.run(args)

    def test_current_image_must_agree_around_pointer_in_same_sized_window(self):
        def png(changed, width=64):
            data = bytearray(width * 64 * 4)
            for x, y in changed:
                data[4*(y*width+x)] = 255
            return grounding._png(width,64,data)
        original = png([])
        self.assertTrue(live_recovery._same_patch(original, png([(1,1)]), [35,35]))
        self.assertFalse(live_recovery._same_patch(original, png([(34,35)]), [35,35]))
        self.assertFalse(live_recovery._same_patch(original, png([],65), [35,35]))
        self.assertFalse(live_recovery._same_patch(original, original, [-1,0]))

    def test_target_first_value_and_variable_preserve_literal_and_kind(self):
        row = recording()['steps'][0]
        readings = [("MES Setup에 'N'을 선택해줘", 'fixed', 'N'),
                    ('MES Setup 조건에 “High Speed”를 설정해줘', 'fixed', 'High Speed'),
                    ('MES Setup에 입력받은 변수를 넣어줘','required','옵션'),
                    ('MES Setup에 {State}를 넣어줘','required','State')]
        for text, mode, argument in readings:
            with self.subTest(text=text):
                spec = app.tasks.compile_instruction(row,text,mode=mode,argument=argument)
                self.assertEqual(spec['text'], text)
                self.assertEqual(spec.get('value', spec.get('parameter')), argument)
        with self.assertRaisesRegex(ValueError, 'instruction_binding_conflict'):
            app.tasks.compile_instruction(row, readings[-1][0], mode='required', argument='Wrong')

    def test_runtime_question_belongs_to_one_assignment_and_preserves_named_variables(self):
        row = recording()['steps'][0]
        prompt = ' (실행할 때 값을 물어봐줘)'
        sample = "MES Setup 조건에 'W'를 입력해줘" + prompt
        spec = app.tasks.compile_instruction(row, sample, mode='required', argument='Status')
        self.assertEqual(spec, dict(mode='required', parameter='Status', text=sample))
        with self.assertRaisesRegex(ValueError, 'instruction_binding_conflict'):
            app.tasks.compile_instruction(row, sample, mode='fixed', argument='W')
        explicit = 'MES Setup에 {State}를 넣어줘' + prompt
        with self.assertRaisesRegex(ValueError, 'instruction_binding_conflict'):
            app.tasks.compile_instruction(row, explicit, mode='required', argument='Other')
        with self.assertRaisesRegex(ValueError, 'instruction_target_mismatch'):
            app.tasks.compile_instruction(row, 'Family에 X 입력' + prompt)
        for note in ('실행 전에 값이 없으면 물어봐줘', '실행 전에 묻지 말고 N을 써'):
            text = "MES Setup에 'N'을 선택해줘 (" + note + ')'
            self.assertEqual(app.tasks.compile_instruction(row, text)['mode'], 'draft')
        # The old editor accepted an explicit fixed binding even with this
        # former free-form note. A saved choice must keep its original meaning.
        saved = dict(row, instruction=dict(mode='fixed', text=sample, value='W'))
        self.assertEqual(app.tasks._check_instruction(saved, saved['instruction']), saved['instruction'])

    def test_runtime_question_can_follow_a_period_or_comma(self):
        row = recording()['steps'][0]
        for suffix in ('. 실행할 때마다 물어봐줘', ', 실행 전에 어떤 값을 넣을지 물어봐줘',
                       '（실행할 때 물어봐줘）'):
            text = 'MES Setup 조건에 N을 입력해줘' + suffix
            self.assertEqual(app.tasks.compile_instruction(row, text), dict(mode='required', parameter='MES Setup', text=text))
        for text in ('MES Setup 조건에 N을 입력해줘 (실행 전에 물어봐줘）',
                     'MES Setup 조건에 N을 입력해줘, 실행 전에 물어봐줘)',
                     'MES Setup 조건에 N을 입력해줘. 실행 전에 Family 값을 물어봐줘',
                     'MES Setup 조건에 N을 입력해줘. 실행 전에 물어보지 말아줘',
                     'MES Setup 조건에 N을 입력해줘. 실행할 때 값이 없으면 물어봐줘',
                     'MES Setup을 N으로 설정하고 Family를 Hybrid로 설정해줘. 실행 전에 물어봐줘'):
            with self.subTest(text=text):
                self.assertEqual(app.tasks.compile_instruction(row, text)['mode'], 'draft')
