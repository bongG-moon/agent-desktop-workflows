"""Open the packaged EXE and save an edit with its private Python, using isolated data."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile


def save_edit(store):
    import tkinter as tk
    from tkinter import ttk
    import desktop_select  # Install the same verified bridge as the application.
    import learned_tasks as tasks
    import recorder_home

    folder = Path(sys.executable).resolve().parent.parent
    assert sys.flags.isolated and all(Path(item).resolve().is_relative_to(folder) for item in sys.path)
    name = '시험 녹화'
    source = dict(schema=1, name=name, exe='Fixture.exe', window='테스트', steps=[
        dict(action='open', target='view', role='button', match='automation_id',
             command_name='VIEW', expand=False, instruction=dict(mode='recorded', text='VIEW 버튼을 눌러줘'))])
    tasks.save_task(source, store)
    original = (store / (name + '.json')).read_bytes()
    sentence = 'VIEW 버튼을 클릭해줘'
    copy_name = '매일 조회'

    def walk(widget):
        for child in widget.winfo_children():
            yield child
            yield from walk(child)

    factory = tk.Tk

    def test_root(*args, **kwargs):
        root = factory(*args, **kwargs)

        def edit():
            widgets = list(walk(root))
            name_entry = next(w for w in widgets if w.winfo_name() == 'recording_name')
            name_entry.delete(0, 'end')
            name_entry.insert(0, copy_name)
            entry = next(w for w in widgets if w.winfo_name() == 'instruction')
            entry.delete(0, 'end')
            entry.insert(0, sentence)
            next(w for w in widgets if isinstance(w, ttk.Button) and w.cget('text') == '저장').invoke()

        root.after(250, edit)
        return root

    tk.Tk = test_root
    try:
        result = recorder_home.run_editor(name)
    finally:
        tk.Tk = factory
    assert result['status'] == 'recorded', result
    revised = result['task']['name']
    assert revised == copy_name and recorder_home.step_preview(tasks.load_task(revised)) == [sentence]
    root = tk.Tk()
    try:
        home = recorder_home.RecorderHome(root)
        home.refresh(revised)
        root.update()
        home.name_entry.delete(0, 'end')
        home.name_entry.insert(0, '주간 조회')
        home.rename_button.invoke()
        root.update()
        assert home.current == '주간 조회' and home.names.selection() == ('주간 조회',)
        assert set(tasks.list_tasks(store)) == {name, '주간 조회'}
        assert recorder_home.step_preview(tasks.load_task('주간 조회')) == [sentence]
    finally:
        root.destroy()
    assert (store / (name + '.json')).read_bytes() == original
    print(json.dumps(dict(saved=revised, isolated=True), ensure_ascii=False))


def exercise(archive):
    from smoke_recorder_startup import Native

    native = Native()
    with tempfile.TemporaryDirectory(prefix='Desktop Select 단독 ') as temp:
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(temp)
        app = Path(temp) / 'Desktop Select'
        store = Path(temp) / '시험 녹화'
        env = dict(os.environ, DESKTOP_SELECT_TASK_DIR=str(store), PATH=os.path.join(os.environ['WINDIR'], 'System32'),
                   PYTHONHOME=str(Path(temp) / 'unavailable'), PYTHONPATH=str(Path(temp) / 'unavailable'))
        # The EXE itself must configure Tcl even when the machine points elsewhere.
        env.update(TCL_LIBRARY='unavailable', TK_LIBRARY='unavailable')
        proc = subprocess.Popen([str(app / 'Desktop Select.exe')], env=env)
        try:
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                homes = [w for w in native.windows(native.descendants(proc.pid)) if w['title'] == 'Desktop Select 녹화 관리']
                if homes:
                    native.close(homes[0])
                    break
                time.sleep(.08)
            else:
                raise AssertionError('packaged_home_did_not_open')
            assert proc.wait(timeout=8) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        runtime = app / 'runtime'
        env.update(TCL_LIBRARY=str(runtime / 'tcl/tcl8.6'), TK_LIBRARY=str(runtime / 'tcl/tk8.6'))
        subprocess.run([str(runtime / 'python.exe'), '-X', 'utf8', '-B', str(Path(__file__).resolve()),
                        '--save-edit', str(store)], env=env, cwd=temp, timeout=15, check=True)
        # Exercise the real capture worker and review/save callbacks on a private
        # WinForms fixture using that same bundled runtime and no external packages.
        tools = Path(__file__).resolve().parent
        work = Path(temp) / 'lifecycle'
        work.mkdir()
        lifecycle = ('import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); '
                     'from smoke_recorder_lifecycle import exercise; '
                     'exercise(Path(sys.argv[2]), Path(sys.argv[3]), 1)')
        subprocess.run([str(runtime / 'python.exe'), '-X', 'utf8', '-B', '-c', lifecycle,
                        str(tools), str(app / 'desktop-select'), str(work)], env=env, cwd=temp,
                       timeout=45, check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--zip', type=Path)
    group.add_argument('--save-edit', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.save_edit:
        save_edit(args.save_edit)
    else:
        exercise(args.zip)
