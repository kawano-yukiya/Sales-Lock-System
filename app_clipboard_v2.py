#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
営業内容自動要約ツール
Whisperで音声文字起こしを行い、Gemini APIで要約するアプリ
PyQt5版
"""

import sys
import json
import os
import tempfile
import numpy as np

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QTextEdit, QLabel, QGroupBox, QMessageBox, QStatusBar,
    QDialog, QDialogButtonBox, QPlainTextEdit, QLineEdit, QFormLayout,
    QShortcut, QMenuBar, QMenu, QAction, QSystemTrayIcon
)
from PyQt5.QtCore import Qt, QThread, pyqtSignal, QTimer, QEvent, QObject
from PyQt5.QtGui import QFont, QTextCursor, QKeySequence


class ShortcutLineEdit(QLineEdit):
    """ショートカットキーを入力するためのLineEdit"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setPlaceholderText("クリックしてキーを押してください")

    def keyPressEvent(self, event):
        """キー押下時にショートカットを記録"""
        key = event.key()
        modifiers = event.modifiers()

        # 修飾キーのみの場合は無視
        if key in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta):
            return

        # ショートカット文字列を構築
        parts = []
        if modifiers & Qt.ControlModifier:
            parts.append("Ctrl")
        if modifiers & Qt.ShiftModifier:
            parts.append("Shift")
        if modifiers & Qt.AltModifier:
            parts.append("Alt")
        if modifiers & Qt.MetaModifier:
            parts.append("Cmd")

        # キー名を取得
        key_text = QKeySequence(key).toString()
        if key_text:
            parts.append(key_text)

        if parts:
            self.setText("+".join(parts))

    def focusInEvent(self, event):
        """フォーカス時にスタイル変更（薄い半透明の黄色）"""
        super().focusInEvent(event)
        self.setStyleSheet("background-color: rgba(255, 255, 200, 0.5);")

    def focusOutEvent(self, event):
        """フォーカス外れた時にスタイル戻す"""
        super().focusOutEvent(event)
        self.setStyleSheet("")


# グローバル変数：アクティブなウィンドウを管理
active_window = None

# サードパーティライブラリ
try:
    import requests
except ImportError:
    requests = None

# 音声録音
try:
    import sounddevice as sd
    from scipy.io import wavfile
    SOUNDDEVICE_AVAILABLE = True
except ImportError:
    sd = None
    wavfile = None
    SOUNDDEVICE_AVAILABLE = False

# Whisper音声認識（mlx-whisper優先）
try:
    import mlx_whisper
    WHISPER_AVAILABLE = True
    WHISPER_TYPE = "mlx"
    print("mlx-whisper を使用（Apple Silicon最適化）")
except ImportError:
    mlx_whisper = None
    try:
        import whisper
        WHISPER_AVAILABLE = True
        WHISPER_TYPE = "standard"
        print("標準whisperを使用")
    except ImportError:
        whisper = None
        WHISPER_AVAILABLE = False
        WHISPER_TYPE = None


# 固定APIキー
GEMINI_API_KEY = "AIzaSyBltkwIJkhZ7KQdT3ROuSx-GkzC4wmYb88"

# デフォルト設定
DEFAULT_PROMPT = "以下のテキストを簡潔に要約してください。要点を箇条書きでまとめてください。"
DEFAULT_START_SHORTCUT = "Ctrl+Shift+S"
DEFAULT_STOP_SHORTCUT = "Ctrl+Shift+X"

# 設定ファイル
CONFIG_FILE = os.path.expanduser("~/.aquavoice_summarizer_config.json")


def load_config():
    """設定を読み込む"""
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except:
            pass
    return {
        "prompt": DEFAULT_PROMPT,
        "start_shortcut": DEFAULT_START_SHORTCUT,
        "stop_shortcut": DEFAULT_STOP_SHORTCUT
    }


def save_config(config):
    """設定を保存"""
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(config, f, ensure_ascii=False, indent=2)


class AudioRecorder:
    """マイクからの音声録音"""

    def __init__(self, sample_rate=16000):
        self.sample_rate = sample_rate
        self.recording = False
        self.audio_data = []

    def start(self):
        """録音開始"""
        if not SOUNDDEVICE_AVAILABLE:
            print("sounddevice is not installed")
            return False

        self.recording = True
        self.audio_data = []

        def callback(indata, frames, time, status):
            if status:
                print(f"録音ステータス: {status}")
            if self.recording:
                self.audio_data.append(indata.copy())

        try:
            self.stream = sd.InputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype='float32',
                callback=callback
            )
            self.stream.start()
            print("録音開始")
            return True
        except Exception as e:
            print(f"録音開始エラー: {e}")
            return False

    def stop(self):
        """録音停止し、一時ファイルに保存"""
        if not self.recording:
            return None

        self.recording = False

        try:
            self.stream.stop()
            self.stream.close()
        except:
            pass

        if not self.audio_data:
            print("録音データなし")
            return None

        # 音声データを結合
        audio = np.concatenate(self.audio_data, axis=0)

        # 一時ファイルに保存
        temp_file = tempfile.NamedTemporaryFile(suffix='.wav', delete=False)
        temp_path = temp_file.name
        temp_file.close()

        # int16に変換して保存
        audio_int16 = (audio * 32767).astype(np.int16)
        wavfile.write(temp_path, self.sample_rate, audio_int16)

        print(f"録音停止: {len(audio)/self.sample_rate:.1f}秒, {temp_path}")
        return temp_path


class WhisperTranscriber(QThread):
    """Whisperで音声認識を行う（mlx-whisper優先）"""
    finished = pyqtSignal(str)
    error = pyqtSignal(str)
    progress = pyqtSignal(str)

    # モデルをクラス変数として保持（再利用のため）
    _model = None
    _model_name = None

    def __init__(self, audio_path, model_name="small"):
        super().__init__()
        self.audio_path = audio_path
        self.model_name = model_name

    def run(self):
        """文字起こしを実行"""
        if not WHISPER_AVAILABLE:
            self.error.emit("Whisperがインストールされていません")
            return

        try:
            self.progress.emit("文字起こし中...")

            if WHISPER_TYPE == "mlx":
                # mlx-whisper を使用（Apple Silicon最適化）
                result = mlx_whisper.transcribe(
                    self.audio_path,
                    path_or_hf_repo=f"mlx-community/whisper-{self.model_name}-mlx",
                    language="ja"
                )
                text = result.get("text", "").strip()
            else:
                # 標準whisperを使用
                if WhisperTranscriber._model is None or WhisperTranscriber._model_name != self.model_name:
                    self.progress.emit("モデルをロード中...")
                    WhisperTranscriber._model = whisper.load_model(self.model_name)
                    WhisperTranscriber._model_name = self.model_name

                result = WhisperTranscriber._model.transcribe(
                    self.audio_path,
                    language="ja",
                    fp16=False
                )
                text = result.get("text", "").strip()

            print(f"文字起こし完了: {len(text)}文字")

            # 一時ファイルを削除
            try:
                os.remove(self.audio_path)
            except:
                pass

            self.finished.emit(text)

        except Exception as e:
            self.error.emit(f"文字起こしエラー: {str(e)}")


class RefineThread(QThread):
    """文字起こし整形処理を別スレッドで実行"""
    finished = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, text, api_key):
        super().__init__()
        self.text = text
        self.api_key = api_key

    def run(self):
        try:
            result = GeminiAPI.refine_transcript(self.text, self.api_key)
            self.finished.emit(result)
        except Exception as e:
            self.error.emit(str(e))


class SummarizeThread(QThread):
    """要約処理を別スレッドで実行"""
    finished = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, text, api_key, prompt):
        super().__init__()
        self.text = text
        self.api_key = api_key
        self.prompt = prompt

    def run(self):
        try:
            result = GeminiAPI.summarize(self.text, self.api_key, self.prompt)
            self.finished.emit(result)
        except Exception as e:
            self.error.emit(str(e))


class GeminiAPI:
    """Gemini API連携"""

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent"

    # 文字起こし整形用のプロンプト
    REFINE_PROMPT = """以下は音声認識による文字起こしテキストです。
誤認識や不自然な部分を修正し、読みやすく整形してください。

ルール:
- 明らかな誤認識は文脈から推測して修正
- 「えー」「あの」「まあ」などのフィラーは削除
- 句読点を適切に追加
- 意味が通じるように整える
- 内容は変えず、表現を整えるだけ
- 整形したテキストのみを出力（説明不要）

文字起こしテキスト:
"""

    @classmethod
    def _call_api(cls, prompt_text, api_key, max_tokens=2048):
        """API呼び出しの共通処理"""
        if requests is None:
            raise Exception("requestsがインストールされていません")

        if not api_key:
            raise Exception("APIキーが設定されていません")

        url = f"{cls.BASE_URL}?key={api_key}"

        payload = {
            "contents": [{"parts": [{"text": prompt_text}]}],
            "generationConfig": {"temperature": 0.3, "maxOutputTokens": max_tokens}
        }

        response = requests.post(url, json=payload, headers={"Content-Type": "application/json"}, timeout=60)

        if response.status_code != 200:
            error_msg = response.json().get('error', {}).get('message', 'Unknown error')
            raise Exception(f"APIエラー: {error_msg}")

        result = response.json()
        candidates = result.get('candidates', [])
        if not candidates:
            raise Exception("API結果が空でした")

        parts = candidates[0].get('content', {}).get('parts', [])
        if not parts:
            raise Exception("API結果が空でした")

        return parts[0].get('text', '')

    @classmethod
    def refine_transcript(cls, text, api_key):
        """文字起こしテキストを整形"""
        if not text.strip():
            return text

        full_prompt = f"{cls.REFINE_PROMPT}{text}"
        return cls._call_api(full_prompt, api_key, max_tokens=2048)

    @classmethod
    def summarize(cls, text, api_key, prompt):
        """テキストを要約"""
        if not text.strip():
            raise Exception("要約するテキストがありません")

        full_prompt = f"""{prompt}

テキスト:
{text}"""

        return cls._call_api(full_prompt, api_key, max_tokens=1024)


class SettingsDialog(QDialog):
    """設定ダイアログ"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("設定")
        self.setFixedSize(500, 400)
        # 保存前の状態を記憶
        self.original_config = load_config()
        self.setup_ui()

    def setup_ui(self):
        layout = QVBoxLayout(self)

        # プロンプト設定
        layout.addWidget(QLabel("要約プロンプト:"))
        self.prompt_input = QPlainTextEdit()
        self.prompt_input.setPlainText(self.original_config.get("prompt", DEFAULT_PROMPT))
        self.prompt_input.setMaximumHeight(100)
        layout.addWidget(self.prompt_input)

        # ショートカット設定
        shortcut_group = QGroupBox("ショートカット設定")
        shortcut_layout = QFormLayout(shortcut_group)

        self.start_shortcut_input = ShortcutLineEdit()
        self.start_shortcut_input.setText(self.original_config.get("start_shortcut", DEFAULT_START_SHORTCUT))
        shortcut_layout.addRow("開始:", self.start_shortcut_input)

        self.stop_shortcut_input = ShortcutLineEdit()
        self.stop_shortcut_input.setText(self.original_config.get("stop_shortcut", DEFAULT_STOP_SHORTCUT))
        shortcut_layout.addRow("停止:", self.stop_shortcut_input)

        hint_label = QLabel("※ 入力欄をクリックしてキーを押すと登録されます")
        hint_label.setStyleSheet("color: gray; font-size: 11px;")
        shortcut_layout.addRow(hint_label)

        layout.addWidget(shortcut_group)

        # 一つ前に戻すボタン
        revert_btn = QPushButton("一つ前に戻る")
        revert_btn.clicked.connect(self.revert)
        layout.addWidget(revert_btn)

        layout.addStretch()

        # ボタン
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def revert(self):
        """保存前の状態に戻す"""
        self.prompt_input.setPlainText(self.original_config.get("prompt", DEFAULT_PROMPT))
        self.start_shortcut_input.setText(self.original_config.get("start_shortcut", DEFAULT_START_SHORTCUT))
        self.stop_shortcut_input.setText(self.original_config.get("stop_shortcut", DEFAULT_STOP_SHORTCUT))

    def save(self):
        config = {
            "prompt": self.prompt_input.toPlainText().strip(),
            "start_shortcut": self.start_shortcut_input.text().strip(),
            "stop_shortcut": self.stop_shortcut_input.text().strip()
        }
        save_config(config)
        self.accept()


class MainWindow(QMainWindow):
    """メインウィンドウ"""

    # 全ウィンドウを管理
    all_windows = []

    def __init__(self):
        super().__init__()
        self.is_recording = False
        self.summarize_thread = None
        self.refine_thread = None
        self.audio_recorder = None
        self.whisper_thread = None
        self.start_shortcut = None
        self.stop_shortcut = None
        self.saved_comment = ""

        # このウィンドウをリストに追加
        MainWindow.all_windows.append(self)

        self.setup_ui()
        self.setup_shortcuts()
        self.check_dependencies()

        # このウィンドウをアクティブに設定
        self.make_active()

    def setup_ui(self):
        self.setWindowTitle("営業内容自動要約ツール")
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)

        # 中央ウィジェット
        central = QWidget()
        self.setCentralWidget(central)
        self.main_layout = QVBoxLayout(central)
        self.main_layout.setSpacing(15)
        self.main_layout.setContentsMargins(20, 20, 20, 20)

        # ===== 開始ボタンのみ表示するウィジェット =====
        self.start_widget = QWidget()
        start_layout = QVBoxLayout(self.start_widget)
        start_layout.setContentsMargins(5, 5, 5, 5)
        start_layout.setSpacing(8)

        self.start_label = QLabel("▶ 待機中")
        self.start_label.setFont(QFont("", 12, QFont.Bold))
        self.start_label.setStyleSheet("color: #4CAF50;")
        self.start_label.setAlignment(Qt.AlignCenter)
        start_layout.addWidget(self.start_label)

        self.start_btn_mini = QPushButton("▶ 開始")
        self.start_btn_mini.setStyleSheet("background-color: #4CAF50; color: white; padding: 8px; font-size: 12px;")
        self.start_btn_mini.clicked.connect(self.start_recording)
        start_layout.addWidget(self.start_btn_mini)

        # 設定ボタン（開始ボタンと同じ横幅）
        settings_btn = QPushButton("設定")
        settings_btn.setFixedHeight(25)
        settings_btn.clicked.connect(self.show_settings)
        start_layout.addWidget(settings_btn)

        self.main_layout.addWidget(self.start_widget)

        # ===== 録音中に表示するウィジェット =====
        self.recording_widget = QWidget()
        recording_layout = QVBoxLayout(self.recording_widget)
        recording_layout.setContentsMargins(10, 10, 10, 10)
        recording_layout.setSpacing(10)

        self.recording_label = QLabel("🔴 録音中")
        self.recording_label.setFont(QFont("", 14, QFont.Bold))
        self.recording_label.setStyleSheet("color: red;")
        self.recording_label.setAlignment(Qt.AlignCenter)
        recording_layout.addWidget(self.recording_label)

        self.stop_btn = QPushButton("⏹ 停止")
        self.stop_btn.setStyleSheet("background-color: #f44336; color: white; padding: 10px; font-size: 14px;")
        self.stop_btn.clicked.connect(self.stop_recording)
        recording_layout.addWidget(self.stop_btn)

        # コメント入力エリア
        comment_label = QLabel("コメント:")
        comment_label.setStyleSheet("font-size: 12px; margin-top: 10px;")
        recording_layout.addWidget(comment_label)

        self.comment_input = QTextEdit()
        self.comment_input.setPlaceholderText("追加情報やメモを入力...")
        self.comment_input.setMinimumHeight(80)
        self.comment_input.setStyleSheet("font-size: 12px;")
        recording_layout.addWidget(self.comment_input)

        self.main_layout.addWidget(self.recording_widget)
        self.recording_widget.hide()

        # ===== 通常時に表示するウィジェット（要約結果表示用） =====
        self.normal_widget = QWidget()
        normal_layout = QVBoxLayout(self.normal_widget)
        normal_layout.setContentsMargins(10, 10, 10, 10)
        normal_layout.setSpacing(15)

        # 文字起こしエリア
        transcript_group = QGroupBox("文字起こし結果")
        transcript_layout = QVBoxLayout(transcript_group)

        self.transcript_text = QTextEdit()
        self.transcript_text.setPlaceholderText("ここに文字起こし結果が表示されます...")
        self.transcript_text.setMinimumHeight(80)
        # AquaVoiceからの入力を受け付けるため、読み取り専用にしない
        transcript_layout.addWidget(self.transcript_text)

        normal_layout.addWidget(transcript_group)

        # コメント表示エリア
        comment_display_group = QGroupBox("コメント")
        comment_display_layout = QVBoxLayout(comment_display_group)

        self.comment_display = QTextEdit()
        self.comment_display.setPlaceholderText("コメントなし")
        self.comment_display.setMinimumHeight(60)
        self.comment_display.setMaximumHeight(80)
        self.comment_display.setReadOnly(True)
        comment_display_layout.addWidget(self.comment_display)

        normal_layout.addWidget(comment_display_group)

        # 要約結果エリア
        summary_group = QGroupBox("要約結果")
        summary_layout = QVBoxLayout(summary_group)

        self.summary_text = QTextEdit()
        self.summary_text.setReadOnly(True)
        self.summary_text.setPlaceholderText("ここに要約結果が表示されます...")
        self.summary_text.setMinimumHeight(150)
        summary_layout.addWidget(self.summary_text)

        normal_layout.addWidget(summary_group)

        # ボタンエリア
        button_layout = QHBoxLayout()

        # 新規ウィンドウボタン
        self.new_window_btn = QPushButton("+ 新規")
        self.new_window_btn.setStyleSheet("padding: 10px 15px; font-size: 14px;")
        self.new_window_btn.clicked.connect(self.open_new_window)
        button_layout.addWidget(self.new_window_btn)

        # 要約をコピーボタン
        self.copy_summary_btn = QPushButton("📋 要約をコピー")
        self.copy_summary_btn.setStyleSheet("padding: 10px 20px; font-size: 14px;")
        self.copy_summary_btn.clicked.connect(self.copy_summary)
        button_layout.addWidget(self.copy_summary_btn)

        normal_layout.addLayout(button_layout)

        self.main_layout.addWidget(self.normal_widget)
        self.normal_widget.hide()  # 初期状態では非表示

        # ステータスバー
        self.statusBar = QStatusBar()
        self.setStatusBar(self.statusBar)
        self.statusBar.showMessage("準備完了")
        self.statusBar.hide()  # 初期状態では非表示

        # 初期サイズ（開始ボタンのみ）
        self.resize(150, 150)

        # 右上に配置
        self.move_to_top_right()

    def move_to_top_right(self):
        """ウィンドウを右上に配置（上から10%、右から3%）"""
        screen = QApplication.primaryScreen().geometry()
        x = int(screen.width() * 0.97 - self.width())
        y = int(screen.height() * 0.10)
        self.move(x, y)

    def move_to_right_center(self):
        """ウィンドウを画面右半分の中央に配置（複数ウィンドウ時はずらす）"""
        screen = QApplication.primaryScreen().geometry()
        # 右半分の中央 = 画面の75%の位置（50% + 25%）からウィンドウ幅の半分を引く
        base_x = int(screen.width() * 0.75 - self.width() / 2)
        base_y = int((screen.height() - self.height()) / 2)

        # ウィンドウのインデックスに応じてオフセット（30pxずつずらす）
        window_index = MainWindow.all_windows.index(self) if self in MainWindow.all_windows else 0
        offset = window_index * 30

        x = base_x - offset
        y = base_y + offset
        self.move(x, y)

    def setup_shortcuts(self):
        """ショートカットを設定"""
        config = load_config()

        # 既存のショートカットを削除
        if self.start_shortcut:
            self.start_shortcut.setEnabled(False)
            self.start_shortcut.deleteLater()
        if self.stop_shortcut:
            self.stop_shortcut.setEnabled(False)
            self.stop_shortcut.deleteLater()

        # 新しいショートカットを設定
        start_key = config.get("start_shortcut", DEFAULT_START_SHORTCUT)
        stop_key = config.get("stop_shortcut", DEFAULT_STOP_SHORTCUT)

        try:
            self.start_shortcut = QShortcut(QKeySequence(start_key), self)
            self.start_shortcut.activated.connect(self.on_start_shortcut)
        except:
            pass

        try:
            self.stop_shortcut = QShortcut(QKeySequence(stop_key), self)
            self.stop_shortcut.activated.connect(self.on_stop_shortcut)
        except:
            pass

        # ボタンにショートカット表示
        self.start_btn_mini.setText(f"▶ 開始 ({start_key})")
        self.stop_btn.setText(f"⏹ 停止 ({stop_key})")

    def make_active(self):
        """このウィンドウをアクティブに設定"""
        global active_window
        active_window = self

    def focusInEvent(self, event):
        """フォーカス取得時にアクティブに設定"""
        super().focusInEvent(event)
        self.make_active()

    def create_new_window(self):
        """新規ウィンドウを作成（右上に配置される）"""
        new_win = MainWindow()
        new_win.show()
        new_win.raise_()
        new_win.activateWindow()

    def open_new_window(self):
        """新規ウィンドウを開く（現在のウィンドウは閉じない）"""
        new_win = MainWindow()
        new_win.show()
        new_win.raise_()
        new_win.activateWindow()

    def closeEvent(self, event):
        """ウィンドウが閉じられたとき"""
        # 録音を停止
        if self.audio_recorder:
            try:
                self.audio_recorder.stop()
            except:
                pass
            self.audio_recorder = None

        # リストから削除
        if self in MainWindow.all_windows:
            MainWindow.all_windows.remove(self)

        # アクティブウィンドウだった場合、他のウィンドウをアクティブに
        global active_window
        if active_window == self:
            if MainWindow.all_windows:
                active_window = MainWindow.all_windows[-1]
            else:
                active_window = None

        event.accept()

    def on_start_shortcut(self):
        """開始ショートカットが押された"""
        # アクティブウィンドウのみが反応
        if active_window != self:
            return
        if not self.is_recording:
            self.start_recording()

    def on_stop_shortcut(self):
        """停止ショートカットが押された"""
        # アクティブウィンドウのみが反応
        if active_window != self:
            return
        if self.is_recording:
            self.stop_recording()

    def check_dependencies(self):
        """依存関係をチェック"""
        missing = []
        if requests is None:
            missing.append("requests")
        if not SOUNDDEVICE_AVAILABLE:
            missing.append("sounddevice scipy")
        if not WHISPER_AVAILABLE:
            missing.append("openai-whisper")

        if missing:
            QMessageBox.warning(self, "依存関係", f"以下が未インストール: {', '.join(missing)}\npip3 install {' '.join(missing)}")

    def start_recording(self):
        """録音開始"""
        # AudioRecorderで録音開始
        self.audio_recorder = AudioRecorder()
        if self.audio_recorder.start():
            self.is_recording = True

            # UIを録音モードに切り替え
            self.start_widget.hide()
            self.normal_widget.hide()
            self.recording_widget.show()
            self.resize(280, 320)
            self.statusBar.hide()
            self.move_to_top_right()

            # コメント入力欄をクリア
            self.comment_input.clear()
        else:
            QMessageBox.warning(self, "エラー", "録音の開始に失敗しました\nマイクのアクセス許可を確認してください")

    def stop_recording(self):
        """録音停止"""
        self.is_recording = False

        # コメントを保存
        self.saved_comment = self.comment_input.toPlainText().strip()

        # UIを全体表示モードに切り替え
        self.start_widget.hide()
        self.recording_widget.hide()
        self.normal_widget.show()
        self.resize(500, 550)
        self.statusBar.hide()

        # コメントを表示エリアにコピー
        self.comment_display.setText(self.saved_comment if self.saved_comment else "")

        # 画面右半分の中央に移動
        self.move_to_right_center()

        # テキストエリアを準備
        self.transcript_text.setEnabled(True)
        self.transcript_text.clear()
        self.transcript_text.setPlaceholderText("文字起こし中...")

        # 録音を停止して音声ファイルを取得
        audio_path = None
        if self.audio_recorder:
            audio_path = self.audio_recorder.stop()
            self.audio_recorder = None

        if audio_path:
            # Whisperで文字起こし
            self._start_whisper_transcription(audio_path)
        else:
            self.transcript_text.setPlaceholderText("録音データがありません")

    def _start_whisper_transcription(self, audio_path):
        """Whisperで文字起こしを開始"""
        self.whisper_thread = WhisperTranscriber(audio_path, model_name="small")
        self.whisper_thread.finished.connect(self._on_transcription_complete)
        self.whisper_thread.error.connect(self._on_transcription_error)
        self.whisper_thread.progress.connect(self._on_transcription_progress)
        self.whisper_thread.start()
        print("Whisper文字起こし開始...")

    def _on_transcription_progress(self, message):
        """文字起こし進捗"""
        self.transcript_text.setPlaceholderText(message)

    def _on_transcription_complete(self, text):
        """文字起こし完了 → AI整形を開始"""
        print(f"文字起こし完了: {len(text)}文字")
        self.transcript_text.setPlaceholderText("AI整形中...")
        self.transcript_text.setText(text)

        # AIで文字起こしを整形
        self._start_refine(text)

    def _start_refine(self, text):
        """文字起こしテキストをAIで整形"""
        self.refine_thread = RefineThread(text, GEMINI_API_KEY)
        self.refine_thread.finished.connect(self._on_refine_complete)
        self.refine_thread.error.connect(self._on_refine_error)
        self.refine_thread.start()
        print("AI整形開始...")

    def _on_refine_complete(self, refined_text):
        """AI整形完了"""
        print(f"AI整形完了: {len(refined_text)}文字")
        self.transcript_text.setPlaceholderText("ここに文字起こし結果が表示されます...")
        self.transcript_text.setText(refined_text)

        # 整形完了後は読み取り専用にする
        self.transcript_text.setReadOnly(True)

        # 自動要約を実行
        self._auto_summarize()

    def _on_refine_error(self, error):
        """AI整形エラー（エラー時は元のテキストで続行）"""
        print(f"AI整形エラー: {error}")
        # エラーでも元のテキストで要約を続行
        self.transcript_text.setReadOnly(True)
        self._auto_summarize()

    def _on_transcription_error(self, error):
        """文字起こしエラー"""
        print(f"文字起こしエラー: {error}")
        self.transcript_text.setPlaceholderText(f"エラー: {error}")
        QMessageBox.warning(self, "文字起こしエラー", error)

    def _auto_summarize(self):
        """自動要約を実行"""
        text = self.transcript_text.toPlainText().strip()
        if text:
            # コメントがある場合は文字起こしと合併
            comment = getattr(self, 'saved_comment', '')
            if comment:
                combined_text = f"{text}\n\n【追加コメント・メモ】\n{comment}"
            else:
                combined_text = text
            self.summarize(combined_text)

    def summarize(self, text=None):
        """要約を実行"""
        if text is None:
            text = self.transcript_text.toPlainText().strip()

        if not text:
            return

        config = load_config()
        prompt = config.get("prompt", DEFAULT_PROMPT)

        self.summarize_thread = SummarizeThread(text, GEMINI_API_KEY, prompt)
        self.summarize_thread.finished.connect(self.on_summarize_complete)
        self.summarize_thread.error.connect(self.on_summarize_error)
        self.summarize_thread.start()

    def on_summarize_complete(self, result):
        """要約完了"""
        self.summary_text.setText(result)

    def on_summarize_error(self, error):
        """要約エラー"""
        QMessageBox.critical(self, "エラー", error)

    def copy_summary(self):
        """要約をコピーしてウィンドウを閉じ、新しいウィンドウを開く"""
        text = self.summary_text.toPlainText()
        if not text:
            QMessageBox.warning(self, "警告", "コピーする要約がありません")
            return

        # メインスレッドでクリップボードにコピー
        clipboard = QApplication.clipboard()
        clipboard.setText(text)
        print(f"要約をコピー: {len(text)}文字")

        # 新しいウィンドウを作成
        def _create_new_window():
            new_win = MainWindow()
            new_win.show()
            new_win.raise_()
            new_win.activateWindow()
            self.close()

        QTimer.singleShot(200, _create_new_window)

    def clear_all(self):
        """全てクリア"""
        self.transcript_text.clear()
        self.summary_text.clear()
        self.comment_input.clear()
        self.comment_display.clear()
        self.saved_comment = ""
        self.statusBar.showMessage("クリアしました")

    def update_char_count(self):
        """文字数を更新"""
        count = len(self.transcript_text.toPlainText())
        self.char_count.setText(f"{count} 文字")

    def show_settings(self):
        """設定ダイアログを表示"""
        dialog = SettingsDialog(self)
        if dialog.exec_() == QDialog.Accepted:
            # ショートカットを再設定
            self.setup_shortcuts()


class AppController:
    """アプリケーション全体の管理"""

    def __init__(self, app):
        self.app = app

        # メニューバーを作成（macOS用）
        self.setup_menu_bar()

    def setup_menu_bar(self):
        """メニューバーを設定"""
        # macOSではアプリケーションメニューバーを使用
        menubar = QMenuBar()

        # ファイルメニュー
        file_menu = menubar.addMenu("ファイル")

        new_action = QAction("新規ウィンドウ", menubar)
        new_action.setShortcut("Ctrl+N")
        new_action.triggered.connect(self.create_new_window)
        file_menu.addAction(new_action)

        file_menu.addSeparator()

        quit_action = QAction("終了", menubar)
        quit_action.setShortcut("Ctrl+Q")
        quit_action.triggered.connect(self.app.quit)
        file_menu.addAction(quit_action)

    def create_new_window(self):
        """新規ウィンドウを作成"""
        window = MainWindow()
        window.show()
        window.raise_()
        window.activateWindow()


def main():
    app = QApplication(sys.argv)
    app.setStyle('Fusion')

    # 最後のウィンドウが閉じてもアプリを終了しない
    app.setQuitOnLastWindowClosed(False)

    # アプリコントローラー
    controller = AppController(app)

    window = MainWindow()
    window.show()
    window.raise_()
    window.activateWindow()

    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
