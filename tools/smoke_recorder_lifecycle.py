"""Exercise picker -> recording start -> review -> save repeatedly on a private Windows fixture."""
import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

from smoke_recorder_startup import compile_fixture, Fixture


def exercise(skill, work, repeats):
    import tkinter as tk
    from tkinter import ttk
    sys.path.insert(0, str(skill / 'scripts'))
    import desktop_select as app
    import recorder_targets

    def descendants(widget):
        for child in widget.winfo_children():
            yield child
            yield from descendants(child)

    factory = tk.Tk
    exe = compile_fixture(work)
    title = 'Desktop Select recorder lifecycle fixture'
    fixture = Fixture(exe, title)
    runs, cleanup_errors = [], []
    def cleanup_error(event):
        cleanup_errors.append(repr(event.exc_value))

    try:
        app.bridge.set_dpi_awareness()
        rows = app.windows(exe.name, only_hwnd=fixture.ready['hwnd'])
        assert len(rows) == 1 and rows[0]['pid'] == fixture.proc.pid
        for index in range(repeats + 1):
            manual = index < repeats
            steps = (['이 창에서 녹화'] if manual else []) + ['시작']
            if not manual or index == 0:
                steps += ['일시정지', '녹화 재개'] * 2
            steps += ['마치고 검토', '초안 저장']
            actions, errors, interpreters = [], [], []
            def create_root():
                root = factory()
                interpreters.append(id(root.tk))
                deadline = time.monotonic() + 10

                def advance():
                    try:
                        if time.monotonic() > deadline:
                            visible = [(w.winfo_class(), w.cget('text')) for w in descendants(root)
                                       if isinstance(w, (ttk.Button, ttk.Label)) and w.winfo_viewable()]
                            raise RuntimeError(f'Timed out waiting for {steps[len(actions)]}: {visible}')
                        action = steps[len(actions)]
                        widgets = list(descendants(root))
                        button = next((w for w in widgets if isinstance(w, ttk.Button)
                                       and w.cget('text') == action and w.winfo_viewable()), None)
                        if button is not None:
                            if action == '녹화 재개':
                                tree = next(w for w in widgets if w.winfo_name() == 'steps')
                                assert not tree.get_children(), 'empty pause created a synthetic step'
                            if action == '이 창에서 녹화':
                                tree = next(w for w in widgets if isinstance(w, ttk.Treeview))
                                item, = tree.get_children()
                                tree.selection_set(item)
                                tree.event_generate('<<TreeviewSelect>>', when='now')
                            if action in ('시작', '마치고 검토', '초안 저장'):
                                entry = next(w for w in widgets if w.winfo_name() == 'recording_name'
                                             and w.winfo_viewable())
                                before, after = {'시작': (name, initial_name), '마치고 검토': (initial_name, during_name),
                                                 '초안 저장': (during_name, final_name)}[action]
                                assert entry.get() == before
                                entry.delete(0, 'end')
                                entry.insert(0, after)
                            actions.append(action)
                            button.invoke()
                        if len(actions) < len(steps):
                            root.after(60, advance)
                    except Exception as error:
                        errors.append(repr(error))
                        root.destroy()
                root.after(60, advance)
                return root

            name = f'Lifecycle fixture {index}'
            initial_name, during_name, final_name = f'새 업무 {index}', f'업무 시연 {index}', f'검토한 업무 {index}'
            with (patch.object(tk, 'Tk', create_root), patch.object(recorder_targets, 'inventory', return_value=rows),
                  patch.object(app, 'task_directory', return_value=work/'tasks'),
                  patch.object(sys, 'unraisablehook', cleanup_error), redirect_stdout(StringIO()) as output):
                receipt = app.record_application(None if manual else title, name)
            assert not cleanup_errors, cleanup_errors
            assert errors == [], errors
            assert len(interpreters) == 1, interpreters
            assert actions == steps and receipt['status'] == 'recorded', (actions, receipt)
            assert receipt['task']['name'] == final_name
            assert (work/'tasks'/(final_name+'.json')).is_file()
            assert not any((work/'tasks'/(other+'.json')).exists() for other in (name, initial_name, during_name))
            events = [json.loads(line)['status'] for line in output.getvalue().splitlines()]
            expected = ['recorder_selection_required', 'recorder_ready'] if manual else ['recorder_ready']
            assert events[:len(expected)] == expected, events
            runs.append(dict(path='picker' if manual else 'direct', actions=actions, interpreters=len(interpreters)))
        assert fixture.command('state')['writes'] == 0
    finally:
        fixture.close()
    print(json.dumps(dict(runs=runs, fixture_writes=0), ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--skill', type=Path, default=Path(__file__).resolve().parents[1]/'skills'/'desktop-select')
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--repeats', type=int, default=5)
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=False)
    exercise(args.skill.resolve(), args.work.resolve(), args.repeats)
