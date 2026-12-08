"""Browse the local recorder store and open its existing editors without a chat host."""
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
import uuid

import learned_tasks as tasks
import recorder_theme
import review_drafts


def step_preview(doc):
    caption = recorder_theme.step_captions()
    if doc.get('kind') == review_drafts.KIND:
        return [caption(row['step'], row['form']['text']) for row in doc['rows']]
    return [caption(step, review_drafts.saved_form(step)['text']) for step in doc['steps']]


def run_editor(name=None):
    import desktop_select as app

    if name is None:
        return app.record_application(None)
    # Inspect the document again in the editor process: it may have been promoted
    # from draft to saved between preview and opening. Never edit a saved original.
    draft = tasks.read_document(name).get('kind') == review_drafts.KIND
    args = app.parser().parse_args(['review', '--task=' + name] + ([] if draft else ['--edit']))
    return app.run(args)


def editor_child(name):
    # Only this small receipt is returned to the home. Intermediate recorder
    # readiness events belong to the chat launcher; markers are unnecessary here.
    try:
        with open(os.devnull, 'w', encoding='utf8') as sink, contextlib.redirect_stdout(sink):
            result = run_editor(name)
        task = result.get('task') or {}
        receipt = {'status': result['status'], 'name': task.get('display_name') or task.get('name'),
                   'diagnostic': result.get('diagnostic')}
    except Exception as exc:
        receipt = {'status': 'blocked', 'diagnostic': getattr(exc, 'code', type(exc).__name__)}
    print(json.dumps(receipt), flush=True)


def playback_args(name, parent):
    """Prepare the same plan and input policy used by the official trial runner."""
    import input_policy
    import python_workflow
    import recorded_plan
    from recovery import _fingerprint

    doc = tasks.load_task(name)
    plan = recorded_plan.compile_saved(doc)
    if 'envelope' not in plan:
        raise tasks.TaskError(plan.get('diagnostic', 'recording_requires_review'))
    recipe = plan['envelope']['recipe']
    args = ['try-recording', '--task=' + name, '--summary', '--trial-id', uuid.uuid4().hex,
            '--expected-plan', _fingerprint(plan['envelope'])]
    _, missing = python_workflow.values_for(recipe, {})
    for field in missing:
        value = simpledialog.askstring('재생할 값', field, parent=parent)
        if value is None:
            return None
        args.append('--set=' + field + '=' + value)
    if input_policy.profile(recipe['steps'])['physical_input_required']:
        title = tasks.display_name(name)
        if not messagebox.askyesno('실제 입력 허용',
                f'“{title}”을 재생하는 동안 마우스 또는 키보드를 사용합니다.\n이번 재생에 허용할까요?',
                parent=parent, default=messagebox.NO):
            return None
        args.append('--allow-physical')
    return args


def playback_message(receipt):
    status = receipt.get('status')
    if status == 'verified':
        return '재생을 마쳤습니다. 실행 결과를 확인했습니다.'
    if status == 'completed_unverified' and not receipt.get('stopped_at'):
        return '녹화 동작을 전달했습니다. 결과는 작업 창에서 확인하세요.'
    number = receipt.get('source_stopped_at') or receipt.get('stopped_at') or receipt.get('step_number')
    place = f'{number}단계에서 ' if number else ''
    reason = receipt.get('diagnostic') or status or '실행 결과를 받지 못했습니다'
    return f'{place}재생이 멈췄습니다 ({reason}). 작업 창의 현재 상태를 확인하세요.'


class RecorderHome:
    def __init__(self, root, projects=None):
        self.root = root
        self.projects = projects
        self.child = None
        self.current = None
        self.current_key = None
        root.title('Desktop Select 녹화 관리')
        theme = recorder_theme.configure(root)
        scale = root.winfo_fpixels('1i') / 96

        def px(value):
            return round(value * scale)

        style = ttk.Style(root)
        style.configure('Home.Card.Section.TLabel',
                        font=(theme['font'].actual('family'), theme['text_size'] + 3, 'bold'))
        style.configure('Home.Edit.TButton', foreground=theme['accent'], background=theme['tint'])
        style.map('Home.Edit.TButton', background=[('pressed', theme['bg']), ('active', theme['tint'])])
        style.layout('Library.Steps.Treeview', [('Treeview.treearea', {'sticky': 'nswe'})])

        body = ttk.Frame(root, padding=(px(22), px(16), px(22), px(12)))
        body.pack(fill='both', expand=True)
        head = ttk.Frame(body)
        head.pack(fill='x', pady=(0, px(15)))
        ttk.Label(head, text='녹화 관리', style='Title.TLabel').pack(side='left')
        ttk.Button(head, text='새 녹화', name='new_recording', style='Primary.TButton',
                   command=self.open_editor).pack(side='right')

        if projects is not None:
            location = ttk.Frame(body)
            location.pack(fill='x', pady=(0, px(14)))
            ttk.Label(location, text='저장 위치', style='Muted.TLabel').pack(side='left', padx=(0, px(10)))
            if projects.can_choose:
                connect = ttk.Button(location, text='프로젝트 연결', command=self.connect_project)
                connect.pack(side='right')
                self.personal = ttk.Button(location, text='내 녹화로', style='Quiet.TButton',
                                           command=self.use_personal)
            # Long project paths remain selectable and never displace the preview.
            self.location_text = tk.StringVar(location)
            self.location = tk.Entry(location, textvariable=self.location_text, state='readonly', width=1,
                                     readonlybackground=theme['bg'], foreground=theme['muted'], relief='flat',
                                     borderwidth=0, highlightthickness=1, highlightbackground=theme['bg'],
                                     highlightcolor=theme['accent'], font='TkDefaultFont')
            self.location.pack(side='left', fill='x', expand=True, padx=(0, px(8)))
            self.location.bind('<Configure>', lambda _: self.location.xview_moveto(1))
            self.show_location()

        content = ttk.Frame(body, style='Card.TFrame')
        content.pack(fill='both', expand=True)
        content.columnconfigure(0, weight=2, uniform='panes')
        content.columnconfigure(2, weight=5, uniform='panes')
        content.rowconfigure(0, weight=1)
        left = ttk.Frame(content, padding=(px(14), px(12)), style='Card.TFrame')
        left.grid(row=0, column=0, sticky='nsew')
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)
        self.list_title = ttk.Label(left, text='저장된 녹화', style='Card.Section.TLabel')
        self.list_title.grid(row=0, column=0, columnspan=2, sticky='w', pady=(px(4), px(12)))
        self.names = ttk.Treeview(left, name='recordings', columns=('name',), show='',
                                  selectmode='browse', height=8, style='Library.Steps.Treeview')
        self.names.column('name', width=px(195), minwidth=1)
        self.names.grid(row=1, column=0, sticky='nsew')
        self.add_scrollbar(left, self.names, row=1, column=1)
        name_form = ttk.Frame(left, style='Card.TFrame')
        name_form.grid(row=2, column=0, columnspan=2, sticky='ew', pady=(px(12), 0))
        name_form.columnconfigure(0, weight=1)
        ttk.Label(name_form, text='녹화 이름', style='Card.Muted.TLabel').grid(
            row=0, column=0, columnspan=2, sticky='w', pady=(0, px(4)))
        self.name_value = tk.StringVar(name_form)
        self.name_entry = ttk.Entry(name_form, name='recording_name', width=1, textvariable=self.name_value)
        self.name_entry.grid(row=1, column=0, columnspan=2, sticky='ew')
        self.rename_button = ttk.Button(name_form, name='rename_recording', text='이름 변경', width=0,
                                        style='Home.Edit.TButton', command=self.rename_selected)
        self.rename_button.grid(row=2, column=0, sticky='w', pady=(px(6), 0))
        self.name_value.trace_add('write', self.update_rename_button)
        ttk.Button(name_form, text='새로 고침', width=0, style='Quiet.TButton', command=self.refresh).grid(
            row=2, column=1, sticky='e', pady=(px(6), 0))
        self.name_entry.bind('<Return>', self.rename_selected)
        self.name_entry.bind('<Escape>', self.reset_name)
        self.names.bind('<F2>', self.focus_name)
        ttk.Separator(content, orient='vertical').grid(row=0, column=1, sticky='ns')

        right = ttk.Frame(content, padding=(px(20), px(16)), style='Card.TFrame')
        right.grid(row=0, column=2, sticky='nsew')
        right.columnconfigure(0, weight=1)
        right.rowconfigure(3, weight=1)
        title_row = ttk.Frame(right, style='Card.TFrame')
        title_row.grid(row=0, column=0, sticky='ew')
        title_row.columnconfigure(0, weight=1)
        self.heading = ttk.Label(title_row, style='Home.Card.Section.TLabel', width=1, anchor='w', justify='left')
        self.heading.grid(row=0, column=0, sticky='ew', padx=(0, px(12)))
        self.heading.bind('<Configure>', self.wrap_label)
        self.status = ttk.Label(title_row, style='Badge.TLabel')
        self.status.grid(row=0, column=1, sticky='ne')
        self.context = ttk.Label(right, style='Card.Muted.TLabel', width=1, anchor='w', justify='left')
        self.context.grid(row=1, column=0, sticky='ew', pady=(px(6), px(14)))
        self.context.bind('<Configure>', self.wrap_label)

        self.step_title = ttk.Label(right, style='Card.Section.TLabel')
        self.step_title.grid(row=2, column=0, sticky='w', pady=(px(6), px(6)))
        step_area = ttk.Frame(right, style='Card.TFrame')
        step_area.grid(row=3, column=0, sticky='nsew')
        step_area.columnconfigure(0, weight=1)
        step_area.rowconfigure(0, weight=1)
        # A read-only text surface wraps long instructions without creating a
        # new widget per step. Numbers have their own gutter on wrapped lines.
        gutter = theme['font'].measure('999') + px(14)
        self.steps = tk.Text(step_area, name='step_preview', wrap='word', width=46, height=8,
                             borderwidth=0, highlightthickness=0, relief='flat', cursor='arrow',
                             background=theme['surface'], foreground=theme['ink'], font='TkDefaultFont',
                             tabs=(gutter,), state='disabled')
        self.steps.tag_configure('number', foreground=theme['muted'])
        self.steps.tag_configure('row', lmargin2=gutter, spacing1=px(5), spacing3=px(5))
        self.steps.grid(row=0, column=0, sticky='nsew')
        self.add_scrollbar(step_area, self.steps, row=0, column=1)
        actions = ttk.Frame(right, style='Card.TFrame')
        actions.grid(row=4, column=0, sticky='e', pady=(px(10), 0))
        self.play = ttk.Button(actions, name='play_recording', text='재생', style='Primary.TButton',
                               command=self.play_selected)
        self.play.grid(row=0, column=0, padx=(0, px(10)))
        self.edit = ttk.Button(actions, name='edit_recording', text='녹화 수정', style='Home.Edit.TButton',
                               command=self.edit_selected)
        self.edit.grid(row=0, column=1)
        self.notice = ttk.Label(body, style='Muted.TLabel', anchor='w', justify='left', width=1)
        self.notice.pack(fill='x', pady=(px(6), 0))
        self.notice.bind('<Configure>', self.wrap_label)
        self.names.bind('<<TreeviewSelect>>', self.preview)
        self.names.bind('<Return>', self.edit_selected)
        self.names.bind('<Double-1>', self.double_click)
        recorder_theme.fit_window(root, minimum_width=650, minimum_height=410)
        self.refresh()
        root.bind('<Activate>', self.refresh_on_return, add='+')

    def refresh_on_return(self, event):
        if event.widget is self.root and self.child is None:
            if self.current and self.name_value.get() != self.current:
                return  # Preserve an unfinished name when returning to the library.
            # Include recordings saved by the chat while this library was behind it.
            # Preserve the replay result notice when the user returns to inspect it.
            notice = self.notice.cget('text')
            self.refresh()
            if not self.notice.cget('text'):
                self.notice.configure(text=notice)

    @staticmethod
    def wrap_label(event):
        event.widget.configure(wraplength=max(1, event.width))

    @staticmethod
    def add_scrollbar(parent, widget, *, row, column):
        bar = ttk.Scrollbar(parent, command=widget.yview)
        bar.grid(row=row, column=column, sticky='ns')

        def update(first, last):
            if float(first) <= 0 and float(last) >= 1:
                bar.grid_remove()
            else:
                bar.grid()
            bar.set(first, last)

        widget.configure(yscrollcommand=update)

    def show_location(self):
        self.location_text.set(self.projects.label)
        self.location.xview_moveto(1)
        if self.projects.can_choose:
            if self.projects.connected:
                self.personal.pack(side='right', padx=4)
            else:
                self.personal.pack_forget()

    def connect_project(self):
        if self.projects.choose(self.root):
            self.show_location()
            self.refresh()

    def use_personal(self):
        if self.projects.use_personal(self.root):
            self.show_location()
            self.refresh()

    def refresh(self, selected=None):
        previous_key = self.current_key
        self.current = None
        self.current_key = None
        self.names.delete(*self.names.get_children())
        self.notice.configure(text='')
        try:
            names = tasks.list_tasks()
            if selected is None and previous_key is not None:
                selected = tasks.display_name(previous_key)
        except (ValueError, OSError) as exc:
            self.notice.configure(text=f'저장 목록을 읽지 못했습니다 ({exc}).')
            names = []
        self.list_title.configure(text=f'저장된 녹화 {len(names)}개')
        for name in names:
            self.names.insert('', 'end', iid=name, values=(name,))
        if names:
            selected = selected if selected in names else names[0]
            self.names.selection_set(selected)
            self.names.focus(selected)
            self.names.see(selected)
        else:
            self.preview()

    def preview(self, _event=None):
        chosen = self.names.selection()
        if self.current and chosen == (self.current,):
            return
        self.current = None
        self.current_key = None
        self.name_value.set('')
        self.name_entry.state(['disabled'])
        self.steps.configure(state='normal')
        self.steps.delete('1.0', 'end')
        self.steps.configure(state='disabled')
        self.edit.grid_remove()
        self.play.grid_remove()
        self.step_title.grid_remove()
        self.status.grid_remove()
        if not chosen:
            self.heading.configure(text='저장된 녹화가 없습니다')
            self.context.configure(text='새 녹화를 눌러 첫 작업을 기록하세요.')
            return
        name = chosen[0]
        self.heading.configure(text=name)
        try:
            # The source checkout keeps its verified bridge outside this
            # directory. Import the normal bootstrap before validating selectors.
            import desktop_select
            doc = tasks.load_task(name, allow_review=True)
            lines = step_preview(doc)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            self.context.configure(text=f'이 녹화를 읽지 못했습니다 ({exc}).')
            return
        draft = doc.get('kind') == review_drafts.KIND
        status = '초안' if draft else '저장본'
        if draft and doc.get('step_number'):
            status = f'{doc["step_number"]}단계 확인 필요'
        self.status.configure(text=status)
        self.status.grid()
        self.context.configure(text=f'작업 창    {doc["window"]}')
        self.step_title.configure(text=f'실행 단계 {len(lines)}개')
        self.step_title.grid()
        self.steps.configure(state='normal')
        for number, line in enumerate(lines, 1):
            self.steps.insert('end', f'{number}\t', ('number', 'row'))
            self.steps.insert('end', line + '\n', 'row')
        self.steps.configure(state='disabled')
        self.steps.yview_moveto(0)
        self.edit.configure(text='초안 이어서 수정' if draft else '녹화 수정 (사본)')
        self.edit.grid()
        if not draft:
            self.play.grid()
        self.current = name
        self.current_key = doc['name']
        self.name_value.set(name)
        self.name_entry.state(['!disabled'])

    def update_rename_button(self, *_):
        changed = self.current and self.name_value.get() != self.current
        self.rename_button.state(['!disabled' if changed else 'disabled'])

    def focus_name(self, _event=None):
        if self.current:
            self.name_entry.focus_set()
            self.name_entry.selection_range(0, 'end')
        return 'break'

    def reset_name(self, _event=None):
        self.name_value.set(self.current or '')
        self.notice.configure(text='')
        self.names.focus_set()
        return 'break'

    def rename_selected(self, _event=None):
        if self.current and self.name_value.get() != self.current and self.child is None:
            try:
                name = review_drafts.rename_recording(self.current, self.name_value.get(), expected_key=self.current_key)
            except (ValueError, OSError) as exc:
                self.notice.configure(text=review_drafts.name_error(exc))
                self.name_entry.focus_set()
                return 'break'
            self.refresh(name)
            self.preview()
            self.names.focus_set()
            self.notice.configure(text='녹화 이름을 변경했습니다.')
        return 'break'

    def play_selected(self):
        if not self.current_key or self.child is not None:
            return
        output = None
        try:
            args = playback_args(self.current_key, self.root)
            if args is None:
                return
            script = Path(__file__).with_name('desktop_select.py')
            # Some receipts exceed a Windows pipe buffer. A local temporary file
            # lets the subprocess finish even when the UI thread is busy.
            output = tempfile.TemporaryFile()
            self.root.withdraw()
            self.root.update_idletasks()
            self.child = subprocess.Popen([sys.executable, '-X', 'utf8', '-B', str(script), *args],
                    stdin=subprocess.DEVNULL, stdout=output,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except (OSError, ValueError, RuntimeError) as exc:
            if output is not None:
                output.close()
            self.root.deiconify()
            self.notice.configure(text=f'재생을 시작하지 못했습니다 ({exc}).')
            return
        self.root.after(100, self.play_finished, output)

    def play_finished(self, output):
        if self.child.poll() is None:
            self.root.after(100, self.play_finished, output)
            return
        try:
            output.seek(0)
            receipt = json.load(output)
        except (OSError, ValueError):
            receipt = {}
        finally:
            output.close()
            self.child = None
        self.root.deiconify()
        self.notice.configure(text=playback_message(receipt))

    def double_click(self, event):
        row = self.names.identify_row(event.y)
        if row:
            self.names.selection_set(row)
            self.preview()
            self.edit_selected()

    def edit_selected(self, _event=None):
        if self.current_key:
            self.open_editor(self.current_key)

    def open_editor(self, name=None):
        if self.child is not None:
            return
        # A hidden library is excluded from the recorder's visible window inventory.
        self.root.withdraw()
        self.root.update_idletasks()
        try:
            self.child = subprocess.Popen(
                [sys.executable, '-X', 'utf8', '-B', str(Path(__file__).absolute()), '--editor',
                 *([name] if name is not None else [])],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=None,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except OSError as exc:
            self.root.deiconify()
            self.notice.configure(text=f'녹화창을 열지 못했습니다 ({exc}).')
            return
        self.root.after(180, self.editor_finished)

    def editor_finished(self):
        if self.child.poll() is None:
            self.root.after(180, self.editor_finished)
            return
        data, _ = self.child.communicate()
        self.child = None
        try:
            receipt = json.loads(data)
        except (ValueError, UnicodeError):
            receipt = {}
        self.root.deiconify()
        self.refresh(receipt.get('name'))
        if receipt.get('status') == 'recorded':
            self.notice.configure(text='저장했습니다.')
        elif receipt.get('status') != 'cancelled':
            reason = receipt.get('diagnostic') or '결과를 받지 못했습니다'
            self.notice.configure(text=f'녹화창이 종료되었습니다 ({reason}). 저장 목록을 확인하세요.')


def main():
    # Set awareness before the first HWND, without loading the UIA/capture engine.
    if os.name == 'nt':
        import ctypes
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    root = tk.Tk()
    projects = None
    if os.environ.get('DESKTOP_SELECT_STANDALONE') == '1':
        from recorder_projects import RecorderProjects
        projects = RecorderProjects()
    RecorderHome(root, projects=projects)
    if os.name == 'nt' and projects is None:
        from recorder_launch import mark_library
        # Mapping the native wrapper lets a subsequent chat request reuse this window.
        root.update_idletasks()
        try:
            mark_library(root)
        except (OSError, ValueError):
            pass  # Direct use of the library does not depend on host discovery.
    root.mainloop()


if __name__ == '__main__':
    if sys.argv[1:2] == ['--editor'] and len(sys.argv) in (2, 3):
        editor_child(sys.argv[2] if len(sys.argv) == 3 else None)
    else:
        main()
