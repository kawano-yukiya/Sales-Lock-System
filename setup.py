"""
py2app用のセットアップスクリプト

使い方:
    pip3 install py2app pyautogui requests
    python setup.py py2app
"""

from setuptools import setup

APP = ['app.py']
DATA_FILES = []
OPTIONS = {
    'argv_emulation': False,
    'plist': {
        'CFBundleName': 'AquaVoice Summarizer',
        'CFBundleDisplayName': 'AquaVoice Summarizer',
        'CFBundleIdentifier': 'com.aquavoice.summarizer',
        'CFBundleVersion': '1.0.0',
        'CFBundleShortVersionString': '1.0.0',
        'NSHighResolutionCapable': True,
        'NSAppleEventsUsageDescription': 'キーボードショートカットを送信するために必要です',
    },
    'packages': ['requests'],
    'includes': ['tkinter', 'pyautogui', 'pyscreeze', 'pygetwindow', 'pymsgbox', 'pytweening', 'mouseinfo'],
    'excludes': ['rubicon', 'numpy', 'PIL.ImageQt', 'PyQt5', 'PyQt6', 'PySide2', 'PySide6'],
}

setup(
    app=APP,
    name='AquaVoice Summarizer',
    data_files=DATA_FILES,
    options={'py2app': OPTIONS},
    setup_requires=['py2app'],
)
