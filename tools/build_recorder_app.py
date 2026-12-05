"""Build the offline Windows recorder from a clean python.org x64 CPython with Tk 8.6."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import zipfile

from build_desktop_select import FILES, ROOT, VERSION


def standard_library(prefix, target):
    # A developer installation can contain credentials, custom site hooks, and
    # unrelated packages. Only ship CPython's named modules and package sources.
    lib = prefix / 'Lib'
    omit = {'ensurepip', 'idlelib', 'test', 'turtledemo', 'venv'}
    with zipfile.ZipFile(target, 'w', compression=zipfile.ZIP_STORED) as archive:
        for name in sorted(sys.stdlib_module_names - omit):
            module = lib / (name + '.py')
            package = lib / name
            if module.is_file():
                archive.write(module, module.name)
            elif (package / '__init__.py').is_file():
                for source in sorted(package.rglob('*.py')):
                    path = source.relative_to(lib)
                    if not {'tests', 'test', '__pycache__'}.intersection(path.parts):
                        archive.write(source, path.as_posix())


def add_runtime(archive, prefix, work):
    stem = f'python{sys.version_info.major}{sys.version_info.minor}'
    library = work / (stem + '.zip')
    standard_library(prefix, library)
    base = 'Desktop Select/runtime/'
    archive.write(library, base + library.name)
    archive.writestr(base + stem + '._pth',
                     f'{library.name}\nDLLs\n.\n../desktop-select/scripts\n'.encode('ascii'))
    for name in ('python.exe', stem + '.dll', 'python3.dll', 'vcruntime140.dll',
                 'vcruntime140_1.dll', 'LICENSE.txt'):
        archive.write(prefix / name, base + name)

    # Bundled CPython is dedicated to the offline recorder. hashlib uses the
    # built-in hash implementations; no SSL, database or test runtime is needed.
    dlls = prefix / 'DLLs'
    native = [p for p in dlls.glob('*.pyd')
              if p.stem in sys.stdlib_module_names and p.stem not in {'_sqlite3', '_ssl', '_hashlib'}]
    native += [dlls / name for name in ('tcl86t.dll', 'tk86t.dll', 'libffi-8.dll')]
    if (dlls / 'zlib1.dll').is_file():
        native.append(dlls / 'zlib1.dll')
    for source in sorted(native):
        archive.write(source, base + 'DLLs/' + source.name)
    for directory in ('tcl8', 'tcl8.6', 'tk8.6'):
        for source in sorted((prefix / 'tcl' / directory).rglob('*')):
            if source.is_file() and 'demos' not in source.relative_to(prefix).parts:
                archive.write(source, base + source.relative_to(prefix).as_posix())


def build(destination):
    if sys.platform != 'win32' or sys.implementation.name != 'cpython' or struct.calcsize('P') != 8:
        raise RuntimeError('Build on Windows with 64-bit python.org CPython and Tk 8.6.')
    prefix = Path(sys.base_prefix)
    if not (prefix / 'tcl/tk8.6/tk.tcl').is_file():
        raise RuntimeError('This builder requires the python.org Tcl/Tk 8.6 component.')
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / f'desktop-select-app-{VERSION}-windows-x64.zip'
    with TemporaryDirectory(dir=destination) as temp:
        work = Path(temp)
        launcher = work / 'Desktop Select.exe'
        info = work / 'AssemblyInfo.cs'
        info.write_text('using System.Reflection;\n'
                        '[assembly: AssemblyProduct("Desktop Select")]\n'
                        f'[assembly: AssemblyVersion("{VERSION}.0")]\n', encoding='utf8')
        compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
        icon = ROOT / 'skills/desktop-select/assets/recorder.ico'
        subprocess.run([str(compiler), '/nologo', '/utf8output', '/codepage:65001', '/target:winexe', '/platform:x64',
                        '/reference:System.Windows.Forms.dll', '/win32icon:' + str(icon),
                        '/out:' + str(launcher), str(ROOT / 'tools/RecorderApp.cs'), str(info)], check=True)
        staged = work / target.name
        with zipfile.ZipFile(staged, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(launcher, 'Desktop Select/' + launcher.name)
            archive.write(FILES['사용가이드.md'], 'Desktop Select/사용가이드.md')
            for name, source in sorted(FILES.items()):
                if name.startswith('references/'):
                    archive.write(source, 'Desktop Select/' + name)
                elif name.startswith(('scripts/', 'assets/')) or name in {'runtime-manifest.json', 'LICENSE', 'NOTICE.txt'}:
                    archive.write(source, 'Desktop Select/desktop-select/' + name)
            add_runtime(archive, prefix, work)
        with zipfile.ZipFile(staged) as archive:
            if archive.testzip() is not None:
                raise ValueError('archive_verification_failed')
        staged.replace(target)
    digest = sha256(target.read_bytes()).hexdigest()
    target.with_suffix('.zip.sha256').write_text(f'{digest}  {target.name}\n', encoding='ascii')
    print(target, digest, sep='\n')
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT / '.build/recorder-app')
    build(parser.parse_args().out.resolve())
