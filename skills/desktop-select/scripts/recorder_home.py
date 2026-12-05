"""Browse the local recorder store and open its existing editors without a chat host."""
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tkinter as tk
from tkinter import ttk

import learned_tasks as tasks
import recorder_theme
import review_drafts


def step_preview(doc):
    if doc.get('kind') == review_drafts.KIND:
        return [row['form']['text'] or row['step']['label'] for row in doc['rows']]
    return [review_drafts.saved_form(step)['text'] or step.get('target') or step['action']
            for step in doc['steps']]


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
        receipt = {'status': result['status'], 'name': (result.get('task') or {}).get('name'),
                   'diagnostic': result.get('diagnostic')}
    except Exception as exc:
        receipt = {'status': 'blocked', 'diagnostic': getattr(exc, 'code', type(exc).__name__)}
    print(json.dumps(receipt), flush=True)


class RecorderHome:
    def __init__(self, root, projects=None):
        self.root = root
        self.projects = projects
        self.child = None
        self.current = None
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
        ttk.Button(left, text='새로 고침', style='Quiet.TButton', command=self.refresh).grid(
            row=2, column=0, sticky='w', pady=(px(10), 0))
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
        self.edit = ttk.Button(right, name='edit_recording', text='녹화 수정', style='Home.Edit.TButton',
                               command=self.edit_selected)
        self.edit.grid(row=4, column=0, sticky='e', pady=(px(10), 0))
        self.notice = ttk.Label(body, style='Muted.TLabel', anchor='w', justify='left', width=1)
        self.notice.pack(fill='x', pady=(px(6), 0))
        self.notice.bind('<Configure>', self.wrap_label)
        self.names.bind('<<TreeviewSelect>>', self.preview)
        self.names.bind('<Return>', self.edit_selected)
        self.names.bind('<Double-1>', self.double_click)
        recorder_theme.fit_window(root, minimum_width=650, minimum_height=410)
        self.refresh()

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
        selected = selected or self.current
        self.current = None
        self.names.delete(*self.names.get_children())
        self.notice.configure(text='')
        try:
            names = tasks.list_tasks()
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
        self.steps.configure(state='normal')
        self.steps.delete('1.0', 'end')
        self.steps.configure(state='disabled')
        self.edit.grid_remove()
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
        self.current = name

    def double_click(self, event):
        row = self.names.identify_row(event.y)
        if row:
            self.names.selection_set(row)
            self.preview()
            self.edit_selected()

    def edit_selected(self, _event=None):
        if self.current:
            self.open_editor(self.current)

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
    root.mainloop()


if __name__ == '__main__':
    if sys.argv[1:2] == ['--editor'] and len(sys.argv) in (2, 3):
        editor_child(sys.argv[2] if len(sys.argv) == 3 else None)
    else:
        main()
