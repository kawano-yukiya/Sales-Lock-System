#!/bin/bash
# AquaVoice Summarizer セットアップスクリプト

echo "=== AquaVoice Summarizer セットアップ ==="
echo ""

# Python確認
if ! command -v python3 &> /dev/null; then
    echo "エラー: Python3がインストールされていません"
    exit 1
fi

echo "Python: $(python3 --version)"

# 必要ライブラリインストール
echo ""
echo "ライブラリをインストール中..."
pip3 install -r requirements.txt

echo ""
echo "=== セットアップ完了 ==="
echo ""
echo "起動方法:"
echo "  python3 app_clipboard_v2.py"
echo ""
echo "【macOSの場合】"
echo "初回起動時に「アクセシビリティ」と「入力監視」の権限が必要です。"
echo "設定画面が自動的に開きます。"
