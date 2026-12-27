# -*- mode: python ; coding: utf-8 -*-
# Build:  py -m PyInstaller --noconfirm Clickwave.spec

import os, sys
sys.path.insert(0, os.path.join(SPECPATH, 'tools'))
import make_version_info
make_version_info.write()   # version_info.txt always matches clickwave/common.py APP_VERSION


a = Analysis(
    ['clickwave.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('sounds', 'sounds'),
        ('assets/clickwave.ico', 'assets'),
        ('assets/logo_64.png', 'assets'),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'unittest', 'pydoc', '_decimal', 'PySide6.QtNetwork', 'PySide6.QtQml', 'PySide6.QtQuick',
              'PySide6.QtOpenGL', 'PySide6.QtPdf', 'PySide6.QtTest'],
    noarchive=False,
    optimize=0,
)

# Qt ships far more than one window needs. Leaving these out makes the exe smaller and quicker to open.
UNUSED = ('opengl32sw', 'd3dcompiler', 'qt6pdf', 'qt6qml', 'qt6quick', 'qt6network', 'qt6opengl', 'qt6virtualkeyboard',
          'libcrypto', 'libssl', 'translations', 'plugins/tls', 'plugins/networkinformation', 'plugins/platforms/qdirect2d',
          'plugins/platforms/qminimal', 'plugins/platforms/qoffscreen', 'plugins/imageformats/qjpeg',
          'plugins/styles/qmodernwindowsstyle', 'plugins/platforminputcontexts', 'plugins/generic', 'plugins/imageformats/qpdf',
          'plugins/imageformats/qtiff', 'plugins/imageformats/qwebp', 'plugins/imageformats/qicns',
          'plugins/imageformats/qtga', 'plugins/imageformats/qwbmp', 'plugins/imageformats/qgif')


def needed(entry):
    name = entry[0].replace('\\', '/').lower()
    if name.startswith(('libcrypto', 'libssl')):
        return True        # Python's own, for the https update check
    qt = 'pyside6' in name or name.startswith('qt6')
    return not (qt and any(u in name for u in UNUSED))


a.binaries = [e for e in a.binaries if needed(e)]
a.datas = [e for e in a.datas if needed(e)]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Clickwave',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,   # UPX-packed exes trigger far more antivirus false positives
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/clickwave.ico'],
    version='version_info.txt',
)
