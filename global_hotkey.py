#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
グローバルホットキー実装モジュール
- Windows/macOS両対応
- pynput + OS標準APIのみ使用
- 外部ソフト不要
"""

import sys
import os
import platform
import subprocess
import atexit
from threading import Thread, Event

# pynputのインポート
try:
    from pynput import keyboard
    PYNPUT_AVAILABLE = True
except ImportError:
    PYNPUT_AVAILABLE = False
    print("警告: pynputがインストールされていません")
    print("インストール: pip install pynput")

# OS判定
IS_WINDOWS = platform.system() == "Windows"
IS_MACOS = platform.system() == "Darwin"


# ============================================================
# macOS アクセシビリティ権限チェック
# ============================================================

def check_macos_accessibility_permission():
    """
    macOSのアクセシビリティ権限をチェック
    権限がない場合は設定画面を開く
    """
    if not IS_MACOS:
        return True

    try:
        import objc
        from Foundation import NSDictionary

        # ApplicationServicesフレームワークをロード
        AS = objc.loadBundle(
            'ApplicationServices',
            globals(),
            '/System/Library/Frameworks/ApplicationServices.framework'
        )

        # AXIsProcessTrustedWithOptions関数を取得
        objc.loadBundleFunctions(
            AS, globals(),
            [('AXIsProcessTrustedWithOptions', b'Z@')]
        )
        objc.loadBundleVariables(
            AS, globals(),
            [('kAXTrustedCheckOptionPrompt', b'@')]
        )

        # 権限チェック（プロンプト表示なし）
        options = NSDictionary.dictionaryWithObject_forKey_(
            False, kAXTrustedCheckOptionPrompt
        )
        trusted = AXIsProcessTrustedWithOptions(options)

        if not trusted:
            print("=" * 50)
            print("アクセシビリティ権限が必要です")
            print("=" * 50)
            print("設定画面を開きます...")

            # 設定画面を開く
            subprocess.run([
                'open',
                'x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility'
            ])

            print("")
            print("手順:")
            print("1. 左下の鍵アイコンをクリックしてロック解除")
            print("2. このアプリ（Python/ターミナル）にチェックを入れる")
            print("3. アプリを再起動")
            print("")
            return False

        return True

    except Exception as e:
        print(f"権限チェックエラー: {e}")
        # エラーの場合は続行を試みる
        return True


def check_macos_input_monitoring_permission():
    """
    macOSの入力監視権限をチェック
    権限がない場合は設定画面を開く
    """
    if not IS_MACOS:
        return True

    # 入力監視権限は直接チェックできないため、
    # pynputリスナーを起動してテストする
    try:
        test_result = {"detected": False}

        def on_press(key):
            test_result["detected"] = True
            return False  # リスナーを停止

        listener = keyboard.Listener(on_press=on_press)
        listener.start()

        # 短時間待機（この間にユーザーがキーを押す必要はない）
        import time
        time.sleep(0.1)

        # リスナーが生存していれば権限がある可能性が高い
        is_alive = listener.is_alive()
        listener.stop()

        if not is_alive:
            print("=" * 50)
            print("入力監視権限が必要です")
            print("=" * 50)
            subprocess.run([
                'open',
                'x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent'
            ])
            print("設定画面で権限を付与後、アプリを再起動してください")
            return False

        return True

    except Exception as e:
        print(f"入力監視権限チェックエラー: {e}")
        return True


# ============================================================
# ウィンドウ操作
# ============================================================

def activate_window_windows(window_title=None, process_name=None):
    """
    Windowsでウィンドウを最前面に表示
    """
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32

        # ウィンドウハンドルを取得
        if window_title:
            hwnd = user32.FindWindowW(None, window_title)
        else:
            hwnd = user32.GetForegroundWindow()

        if hwnd:
            # 最小化されていたら復元
            SW_RESTORE = 9
            user32.ShowWindow(hwnd, SW_RESTORE)

            # 最前面に表示
            user32.SetForegroundWindow(hwnd)
            return True

    except Exception as e:
        print(f"ウィンドウ操作エラー (Windows): {e}")

    return False


def activate_window_macos(app_name=None, window_title=None):
    """
    macOSでウィンドウを最前面に表示（AppleScript使用）
    """
    try:
        if app_name:
            script = f'''
            tell application "{app_name}"
                activate
                if (count of windows) > 0 then
                    set index of window 1 to 1
                end if
            end tell
            '''
        else:
            # 現在のPythonプロセスをアクティブ化
            script = '''
            tell application "System Events"
                set frontmost of the first process whose unix id is %d to true
            end tell
            ''' % os.getpid()

        subprocess.run(['osascript', '-e', script], capture_output=True)
        return True

    except Exception as e:
        print(f"ウィンドウ操作エラー (macOS): {e}")

    return False


def activate_window(app_name=None, window_title=None):
    """
    OS共通のウィンドウアクティブ化関数
    """
    if IS_WINDOWS:
        return activate_window_windows(window_title)
    elif IS_MACOS:
        return activate_window_macos(app_name, window_title)
    return False


# ============================================================
# グローバルホットキーリスナー
# ============================================================

class GlobalHotkey:
    """
    グローバルホットキーを監視し、コールバックを実行するクラス
    """

    def __init__(self):
        self.listener = None
        self.hotkeys = {}  # {frozenset: callback}
        self.pressed_keys = set()
        self.running = False
        self._stop_event = Event()

        # 終了時にリスナーを解放
        atexit.register(self.stop)

    def add_hotkey(self, keys, callback):
        """
        ホットキーを登録

        Args:
            keys: キーのリスト（例: ['ctrl', 'shift', 'a']）
            callback: ホットキー押下時に呼ばれる関数
        """
        key_set = self._parse_keys(keys)
        self.hotkeys[key_set] = callback
        print(f"ホットキー登録: {'+'.join(keys)}")

    def _parse_keys(self, keys):
        """キー文字列をpynputキーオブジェクトに変換"""
        parsed = set()

        for key in keys:
            k = key.lower()
            if k in ('ctrl', 'control'):
                parsed.add('ctrl')
            elif k == 'shift':
                parsed.add('shift')
            elif k in ('alt', 'option'):
                parsed.add('alt')
            elif k in ('cmd', 'command', 'meta', 'win'):
                parsed.add('cmd')
            else:
                parsed.add(k)

        return frozenset(parsed)

    def _normalize_key(self, key):
        """pynputキーを正規化された文字列に変換"""
        try:
            # 修飾キー
            if key == keyboard.Key.ctrl or key == keyboard.Key.ctrl_l or key == keyboard.Key.ctrl_r:
                return 'ctrl'
            elif key == keyboard.Key.shift or key == keyboard.Key.shift_l or key == keyboard.Key.shift_r:
                return 'shift'
            elif key == keyboard.Key.alt or key == keyboard.Key.alt_l or key == keyboard.Key.alt_r:
                return 'alt'
            elif key == keyboard.Key.cmd or key == keyboard.Key.cmd_l or key == keyboard.Key.cmd_r:
                return 'cmd'
            # 文字キー
            elif hasattr(key, 'char') and key.char:
                return key.char.lower()
        except AttributeError:
            pass

        return None

    def _on_press(self, key):
        """キー押下ハンドラ"""
        normalized = self._normalize_key(key)
        if normalized:
            self.pressed_keys.add(normalized)

            # 登録されたホットキーをチェック
            current_keys = frozenset(self.pressed_keys)
            for hotkey_set, callback in self.hotkeys.items():
                if hotkey_set == current_keys:
                    # ホットキーが一致
                    try:
                        callback()
                    except Exception as e:
                        print(f"コールバックエラー: {e}")

    def _on_release(self, key):
        """キーリリースハンドラ"""
        normalized = self._normalize_key(key)
        if normalized:
            self.pressed_keys.discard(normalized)

    def start(self):
        """ホットキー監視を開始"""
        if not PYNPUT_AVAILABLE:
            print("エラー: pynputが利用できません")
            return False

        # macOSの権限チェック
        if IS_MACOS:
            if not check_macos_accessibility_permission():
                return False

        try:
            self.running = True
            self._stop_event.clear()

            self.listener = keyboard.Listener(
                on_press=self._on_press,
                on_release=self._on_release
            )
            self.listener.start()

            print("グローバルホットキー監視を開始しました")
            return True

        except Exception as e:
            print(f"リスナー開始エラー: {e}")
            return False

    def stop(self):
        """ホットキー監視を停止"""
        self.running = False
        self._stop_event.set()

        if self.listener:
            try:
                self.listener.stop()
                self.listener = None
                print("グローバルホットキー監視を停止しました")
            except:
                pass

    def wait(self):
        """監視が停止するまで待機"""
        self._stop_event.wait()


# ============================================================
# 使用例・テスト
# ============================================================

def main():
    """テスト用メイン関数"""

    print("=" * 50)
    print("グローバルホットキー テスト")
    print("=" * 50)
    print(f"OS: {platform.system()}")
    print("")

    # macOSの権限チェック
    if IS_MACOS:
        if not check_macos_accessibility_permission():
            print("権限を付与後、再度実行してください")
            return

    # ホットキーマネージャーを作成
    hotkey_manager = GlobalHotkey()

    # ホットキーを登録
    # Ctrl+Alt+S で開始
    def on_start():
        print(">>> Ctrl+Alt+S が押されました！")
        activate_window(app_name="Python")

    # Ctrl+Alt+T で停止
    def on_stop():
        print(">>> Ctrl+Alt+T が押されました！")
        print("終了します...")
        hotkey_manager.stop()

    hotkey_manager.add_hotkey(['ctrl', 'alt', 's'], on_start)
    hotkey_manager.add_hotkey(['ctrl', 'alt', 't'], on_stop)

    # 監視開始
    if hotkey_manager.start():
        print("")
        print("ホットキーを押してください:")
        print("  Ctrl+Alt+S : テスト動作")
        print("  Ctrl+Alt+T : 終了")
        print("")

        # 終了まで待機
        hotkey_manager.wait()

    print("終了しました")


if __name__ == "__main__":
    main()
