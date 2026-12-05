"""Choose the standalone recorder's local library before opening an editor."""
import os
from pathlib import Path
import tempfile

import learned_tasks as tasks


class RecorderProjects:
    def __init__(self):
        local = Path(os.environ.get('LOCALAPPDATA', ''))
        self.settings = (local if local.is_absolute() else Path.home() / 'AppData' / 'Local') / 'DesktopSelect'
        self.preference = self.settings / 'recorder-project.txt'
        self.can_choose = 'DESKTOP_SELECT_TASK_DIR' not in os.environ
        self.project = None
        if not self.can_choose:
            return
        try:
            tasks._directory(self.settings)
            tasks._deny_redirect(self.preference)
            with self.preference.open(encoding='utf-8') as stream:
                self.project = self._project(stream.read(32769))
        except (OSError, ValueError):
            pass  # No usable last project. Show the personal library.
        self._set_store(self.project)

    @staticmethod
    def _project(value):
        path = Path(value)
        if not path.is_absolute() or len(value) > 32768 or any(ord(ch) < 32 for ch in value):
            raise ValueError('invalid_project_folder')
        tasks._directory(path / '.desktop-select' / 'tasks')
        if not path.is_dir():
            raise ValueError('project_folder_unavailable')
        return path

    def _set_store(self, project):
        self.project = project
        store = (project / '.desktop-select' if project else self.settings / 'Recordings') / 'tasks'
        os.environ['DESKTOP_SELECT_TASK_DIR'] = str(store)

    @property
    def connected(self):
        return self.project is not None

    @property
    def label(self):
        if not self.can_choose:
            return os.environ['DESKTOP_SELECT_TASK_DIR']
        return str(self.project) if self.connected else '내 녹화'

    def select(self, directory):
        if not self.can_choose:
            return False
        project = self._project(directory) if directory is not None else None
        tasks._directory(self.settings)
        tasks._deny_redirect(self.preference)
        if project is None:
            self.preference.unlink(missing_ok=True)
        else:
            self.settings.mkdir(parents=True, exist_ok=True)
            stream = tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.settings, delete=False)
            temp = Path(stream.name)
            try:
                with stream:
                    stream.write(str(project))
                temp.replace(self.preference)
            finally:
                temp.unlink(missing_ok=True)
        self._set_store(project)
        return True

    def _switch(self, root, directory):
        from tkinter import messagebox
        try:
            return self.select(directory)
        except (OSError, ValueError):
            messagebox.showerror('녹화 저장 위치', '저장 위치를 변경할 수 없습니다. 접근 가능한 로컬 폴더를 확인하세요.',
                                 parent=root)
            return False

    def choose(self, root):
        from tkinter import filedialog
        folder = filedialog.askdirectory(parent=root, title='녹화를 공유할 프로젝트 폴더 선택',
                                         initialdir=str(self.project or Path.home()), mustexist=True)
        return bool(folder) and self._switch(root, folder)

    def use_personal(self, root):
        return self._switch(root, None)
