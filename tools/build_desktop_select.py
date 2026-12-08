"""Build the independent source-only Claude Code skill, without a network or compiler."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import zipfile


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / 'skills' / 'desktop-select'
VERSION = json.loads((SKILL / 'runtime-manifest.json').read_text(encoding='utf8'))['version']
FILES = {name: SKILL / name for name in ('SKILL.md', 'Start.cmd', 'assets/recorder.ico',
                                         'scripts/recorder_home.py', 'scripts/recorder_projects.py',
                                         '사용가이드.md', 'references/host-details.md',
                                         'references/recording-recovery.md', 'references/table-export.md',
                                         'references/rows-and-windows.md', 'scripts/desktop_select.py',
                                         'scripts/live_action.py', 'scripts/key_chords.py', 'scripts/targeting.py',
                                         'scripts/teach_capture.py', 'scripts/recorder_theme.py', 'scripts/recorder_menu.py',
                                         'scripts/position_preview.py',
                                         'scripts/learned_tasks.py', 'scripts/review_drafts.py',
                                         'scripts/recorder_launch.py', 'scripts/recorder_targets.py',
                                         'scripts/recording_followup.py', 'scripts/first_trial.py', 'scripts/result_trial.py',
                                         'scripts/trial_menu.py', 'scripts/request_timing.py',
                                         'scripts/local_result_review.py', 'scripts/registered_result.py',
                                         'scripts/recovery.py', 'scripts/live_recovery.py', 'scripts/menu_capture.py',
                                         'scripts/continue_recording.py',
                                         'scripts/row_vision.py', 'scripts/row_teach.py', 'scripts/row_action.py',
                                         'scripts/row_capture.py', 'scripts/row_intent.py', 'scripts/row_target.py',
                                         'scripts/context_teach.py', 'scripts/context_menu.py', 'scripts/result_cell.py',
                                         'scripts/grid_provider.py', 'scripts/result_row_adapter.py',
                                         'scripts/result_menu.py', 'scripts/export_evidence.py',
                                         'scripts/provider_visibility.py', 'scripts/provider_values.py',
                                         'scripts/provider_security.py', 'scripts/input_policy.py', 'scripts/coordination.py',
                                         'scripts/runtime_integrity.py', 'runtime-manifest.json',
                                         'scripts/control_lookup.py', 'scripts/hosted_control.py',
                                         'scripts/python_workflow.py', 'scripts/workflow_repair.py',
                                         'scripts/recorded_plan.py', 'scripts/storage_paths.py',
                                         'scripts/capture_trail.py', 'scripts/capture_windows.py',
                                         'scripts/window_context.py', 'scripts/window_placement.py',
                                         'scripts/visual_target.py', 'scripts/notepad_find.py',
                                         'scripts/toolbar_button.py',
                                         'scripts/grounding.py', 'scripts/compound_plan.py',
                                         'scripts/conditional_action.py', 'scripts/scene_session.py')}
FILES.update({'scripts/win_bridge.py': ROOT / 'scripts/win_bridge.py', 'scripts/recorder.py': ROOT / 'scripts/recorder.py',
              'LICENSE': ROOT / 'LICENSE',
              'NOTICE.txt': SKILL / 'NOTICE.txt'})


def build(destination):
    destination.mkdir(parents=True, exist_ok=True)
    out = destination / f'desktop-select-{VERSION}-windows-x64.zip'
    # Normalize source line endings so builds match across checkouts.
    contents = {name: path.read_bytes() if path.suffix == '.ico' else path.read_bytes().replace(b'\r\n', b'\n')
                for name, path in FILES.items()}
    with zipfile.ZipFile(out, 'w') as archive:
        for name, data in sorted(contents.items()):
            info = zipfile.ZipInfo('desktop-select/' + name)
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(out) as archive:
        if archive.testzip() is not None or any(archive.read('desktop-select/' + name) != data
                                                for name, data in contents.items()):
            raise ValueError('archive_verification_failed')
    guide = destination / f'desktop-select-{VERSION}-guide.md'
    guide.write_bytes(contents['사용가이드.md'])
    digest = sha256(out.read_bytes()).hexdigest()
    out.with_suffix('.zip.sha256').write_text(digest + '  ' + out.name + '\n', encoding='ascii')
    (destination / 'SHA256SUMS.txt').write_bytes(
        f'{digest}  {out.name}\n{sha256(guide.read_bytes()).hexdigest()}  {guide.name}\n'.encode('ascii'))
    print(out)
    print(digest)
    return out


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--out', type=Path, default=ROOT / '.build/desktop-select')
    build(p.parse_args().out)
