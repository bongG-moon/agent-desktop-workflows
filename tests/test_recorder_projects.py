import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills' / 'desktop-select' / 'scripts'))
import learned_tasks as tasks
from recorder_projects import RecorderProjects
from storage_paths import default_store


class StandaloneProjectsTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        env = patch.dict(os.environ, LOCALAPPDATA=str(self.root / 'local'))
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('DESKTOP_SELECT_TASK_DIR', None)

    def test_open_project_and_return_to_personal_library_across_launches(self):
        project = self.root / '업무 폴더'
        project.mkdir()
        current = RecorderProjects()
        personal_store = default_store()
        self.assertFalse(personal_store.exists())
        self.assertTrue(current.select(str(project)))
        self.assertEqual(default_store(), project / '.desktop-select' / 'tasks')
        self.assertEqual(tasks.list_tasks(), [])
        self.assertEqual(list(project.iterdir()), [])
        # A fresh launcher doesn't inherit the previous GUI process's environment.
        del os.environ['DESKTOP_SELECT_TASK_DIR']
        reopened = RecorderProjects()
        self.assertEqual(reopened.label, str(project))
        self.assertTrue(reopened.select(None))
        self.assertEqual(default_store(), personal_store)
        self.assertFalse(reopened.preference.exists())

    def test_invalid_project_does_not_change_active_store_or_setting(self):
        current = RecorderProjects()
        initial = default_store()
        for folder in ('relative', str(self.root / 'missing')):
            with self.assertRaises(ValueError):
                current.select(folder)
        self.assertEqual(default_store(), initial)
        self.assertFalse(current.preference.exists())

    def test_explicit_store_has_priority_over_standalone_settings(self):
        store = self.root / 'existing'
        os.environ['DESKTOP_SELECT_TASK_DIR'] = str(store)
        current = RecorderProjects()
        self.assertFalse(current.can_choose)
        self.assertEqual(current.label, str(store))
        self.assertFalse(current.select(str(self.root)))
        self.assertEqual(default_store(), store)
