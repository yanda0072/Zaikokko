##### 次やること #########
## Chatworkの関数つくる
## load_config()　この関数がなにか調べる　⇨ disocord設定読み込み

##### これからやること ########
## 在庫復活した商品の再通知防止フィルターを作る　⇨　つくった
## print関数の文章をログファイルに書き込む　⇨ 作った
## 各関数のエラーや動作ごとに正しく動作してるかチェックできるようログに書きだす機能（最大10000行保存、最新が一番上）　⇨　作った
## discordのwebhook urlがあればdiscordにChatworkの設定ファイルがあればChatworkに両方あれば両方に通知を飛ばすようにする

# -*- coding: utf-8 -*-
"""
楽天市場 在庫復活チェッカー（PyInstaller対応・外部ファイル読込 + 先頭追記ログ）

▼ 読み込む外部ファイル（exe と同じフォルダ）
- APP_ID.txt            … 楽天アプリID（数字のみ1行）
- itemcode_list.txt     … 監視する itemCode を1行1つ
- config.json           … （任意）{"webhook_url": "https://discord.com/api/webhooks/..."} を格納
- CHATWORK_APIKEY.txt   … Chatwork APIキー（1行）
- CHATWORK_ROOMID.txt   … Chatwork ルームID（1行）
- COOLDOWN_MINUTES.txt  … 再通知クールダウン（分）。なければ60
- AFFILIATEID.txt       … 楽天アフィリエイトID。空/無しは送信しない

▼ 使い方
pyinstaller main.py --onefile --name "rakuten_watcher"

▼ フォルダ構成（例）
/dist
  ├─ rakuten_watcher.exe
  ├─ APP_ID.txt
  ├─ itemcode_list.txt
  ├─ CHATWORK_APIKEY.txt
  ├─ CHATWORK_ROOMID.txt
  ├─ COOLDOWN_MINUTES.txt
  ├─ AFFILIATEID.txt
  └─ config.json   （任意）
"""

import os
import sys
import json
import datetime
from time import sleep
from urllib.request import Request, urlopen
import requests

# =========================
# ログ設定（最新が先頭 / 最大行数維持）
# =========================
MAX_LOG_LINES = 10000
LOG_FILE_NAME = "watcher.log"

def resource_path(filename: str) -> str:
    """exe化後は exe のあるフォルダ、それ以外はカレントを基準に解決"""
    if getattr(sys, "frozen", False):  # PyInstaller 実行
        return os.path.join(os.path.dirname(sys.executable), filename)
    return os.path.join(os.path.abspath("."), filename)

def _log_prepend_line(line: str, log_name: str = LOG_FILE_NAME) -> None:
    """ログファイルの先頭に1行追記し、最大行数を超えたら切り詰める（最新が一番上）"""
    try:
        path = resource_path(log_name)
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                existing = f.readlines()
            # 先頭から MAX_LOG_LINES-1 行だけ残す（新規1行 + 既存MAX-1=MAXに収める）
            if len(existing) >= MAX_LOG_LINES:
                existing = existing[:MAX_LOG_LINES - 1]
        else:
            existing = []
        with open(path, "w", encoding="utf-8") as f:
            f.write(line.rstrip("\n") + "\n")
            f.writelines(existing)
    except Exception as _e:
        print(f"[LOGGING_FAIL] {type(_e).__name__}: {_e}")

def _ts() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def log(message: str, level: str = "INFO") -> None:
    """コンソール出力 + ログファイル先頭に追記（最新が上）"""
    prefix = f"[{_ts()}][{level}] "
    text = prefix + message
    print(text)
    _log_prepend_line(text)

def log_exc(e: Exception, context: str = "") -> None:
    """例外をトレース付きでログ（先頭に）"""
    import traceback
    header = f"[{_ts()}][ERROR] {context} {type(e).__name__}: {e}".strip()
    tb = "".join(traceback.format_exc())
    print(header)
    print(tb)
    _log_prepend_line("-" * 80)
    _log_prepend_line(tb.rstrip("\n"))
    _log_prepend_line(header)

# =========================
# 外部ファイル読み込み
# =========================
def load_app_id(txt_name: str = "APP_ID.txt") -> int:
    """APP_ID.txt から楽天APP ID（数値）を取得"""
    path = resource_path(txt_name)
    if not os.path.exists(path):
        log(f"{txt_name} が見つかりません。exe（または .py）と同じフォルダに配置してください。", "ERROR")
        sys.exit(1)
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read().strip()
            app_id = int(content)
            if app_id <= 0:
                raise ValueError("APP_ID は正の整数である必要があります")
            return app_id
    except Exception as e:
        log_exc(e, context=f"{txt_name} の読み込みに失敗しました")
        sys.exit(1)

def load_itemcode_list(txt_name: str = "itemcode_list.txt") -> list:
    """itemcode_list.txt から itemCode 群を取得（空行は無視）"""
    path = resource_path(txt_name)
    if not os.path.exists(path):
        log(f"{txt_name} が見つかりません。exe（または .py）と同じフォルダに配置してください。", "ERROR")
        sys.exit(1)
    try:
        with open(path, "r", encoding="utf-8") as f:
            codes = [line.strip() for line in f if line.strip()]
        if not codes:
            log(f"{txt_name} に有効な itemCode がありません。1行1コードで記載してください。", "ERROR")
            sys.exit(1)
        log(f"✅ {txt_name} を読み込みました（{len(codes)} 件）", "INFO")
        return codes
    except Exception as e:
        log_exc(e, context=f"{txt_name} の読み込みに失敗しました")
        sys.exit(1)

# discordのwebhook_urlを読み込み
def load_discord_webhook(txt_name: str = "DISCORD_WEBHOOK_URL.txt") -> str:
    """DISCORD_WEBHOOK_URL.txt から Discord Webhook URL を取得"""
    path = resource_path(txt_name)
    if not os.path.exists(path):
        log(f"{txt_name} が見つかりません。Discord 通知はスキップされます。", "INFO")
        return ""  # 未設定扱い
    try:
        with open(path, "r", encoding="utf-8") as f:
            url = f.read().strip()
            if not url:
                raise ValueError("Webhook URL が空です")
            return url
    except Exception as e:
        log_exc(e, context=f"{txt_name} の読み込みに失敗しました")
        return ""

def load_config(json_name: str = "config.json") -> dict:
    """config.json から設定を読み込み（なければ空設定）"""
    default = {"webhook_url": ""}
    path = resource_path(json_name)
    if not os.path.exists(path):
        log("config.json が見つかりませんでした。Discord 通知はスキップされます。", "INFO")
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        default.update({k: data.get(k, v) for k, v in default.items()})
        return default
    except Exception as e:
        log_exc(e, context="config.json の読み込みに失敗しました")
        return default

def load_chatwork_apikey(txt_name: str = "CHATWORK_APIKEY.txt") -> str:
    """CHATWORK_APIKEY.txt から Chatwork APIキーを取得"""
    path = resource_path(txt_name)
    if not os.path.exists(path):
        log(f"{txt_name} が見つかりません。exe（または .py）と同じフォルダに配置してください。", "ERROR")
        sys.exit(1)
    try:
        with open(path, "r", encoding="utf-8") as f:
            apikey = f.read().strip()
            if not apikey:
                raise ValueError("APIKEY が空です")
            return apikey
    except Exception as e:
        log_exc(e, context=f"{txt_name} の読み込みに失敗しました")
        sys.exit(1)

def load_chatwork_roomid(txt_name: str = "CHATWORK_ROOMID.txt") -> str:
    """CHATWORK_ROOMID.txt から Chatwork ROOM ID を取得"""
    path = resource_path(txt_name)
    if not os.path.exists(path):
        log(f"{txt_name} が見つかりません。exe（または .py）と同じフォルダに配置してください。", "ERROR")
        sys.exit(1)
    try:
        with open(path, "r", encoding="utf-8") as f:
            roomid = f.read().strip()
            if not roomid:
                raise ValueError("ROOMID が空です")
            return roomid
    except Exception as e:
        log_exc(e, context=f"{txt_name} の読み込みに失敗しました")
        sys.exit(1)

def load_cooldown_minutes(txt_name: str = "COOLDOWN_MINUTES.txt") -> int:
    """COOLDOWN_MINUTES.txt からクールダウン分数を取得（整数、なければデフォルト60分）"""
    path = resource_path(txt_name)
    default_minutes = 60
    if not os.path.exists(path):
        log(f"{txt_name} が見つかりません。デフォルト {default_minutes} 分を使用します。", "INFO")
        return default_minutes
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read().strip()
            minutes = int(content)
            if minutes <= 0:
                raise ValueError("クールダウンは正の整数である必要があります")
            return minutes
    except Exception as e:
        log_exc(e, context=f"{txt_name} の読み込みに失敗（デフォルト {default_minutes} 分を使用）")
        return default_minutes

def load_affiliate_id(txt_name: str = "AFFILIATEID.txt") -> str:
    """AFFILIATEID.txt から楽天アフィリエイトIDを取得。空や未設定なら空文字"""
    path = resource_path(txt_name)
    if not os.path.exists(path):
        log("AFFILIATEID.txt が見つかりませんでした。アフィリエイトIDなしで実行します。", "INFO")
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            affiliate_id = f.read().strip()
            if affiliate_id:
                log("✅ アフィリエイトIDを読み込みました。", "INFO")
            else:
                log("AFFILIATEID.txt は空でした。アフィリエイトIDなしで実行します。", "INFO")
            return affiliate_id
    except Exception as e:
        log_exc(e, context="AFFILIATEID.txt の読み込みに失敗しました")
        return ""

# =========================
# 通知（Discord）
# =========================
def post_discord(message: str, webhook_url: str) -> None:
    """Discord Webhook へメッセージを送信（未設定ならスキップ）"""
    if not webhook_url:
        log("Discord Webhook 未設定のため通知をスキップします。config.json に webhook_url を設定可。", "INFO")
        return
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "DiscordBot (private use) Python-urllib",
    }
    data = {"content": message}
    req = Request(webhook_url, data=json.dumps(data).encode(), headers=headers)
    try:
        with urlopen(req) as res:
            if res.getcode() != 204:  # 通常は 204 No Content
                log(f"Discord 通知に失敗: HTTP {res.getcode()}", "WARN")
    except Exception as e:
        log_exc(e, context="Discord 送信エラー")

# =========================
# 通知（Chatwork）
# =========================
def chatwork(message: str):
    """Chatwork に通知を送信"""
    APIKEY = load_chatwork_apikey("CHATWORK_APIKEY.txt")
    ROOMID = load_chatwork_roomid("CHATWORK_ROOMID.txt")

    def formated_date_time():
        from datetime import datetime
        return datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    date_time = formated_date_time()
    body = f'在庫復活したよ\n{date_time}\n\n{message}'

    URL = 'https://api.chatwork.com/v2'
    url = f'{URL}/rooms/{ROOMID}/messages'
    headers = {'X-ChatWorkToken': APIKEY}
    data = {'body': body}

    try:
        resp = requests.post(url, headers=headers, data=data, timeout=15)
        level = "INFO" if resp.ok else "ERROR"
        preview = (resp.text or "")[:300].replace("\n", "\\n")
        log(f"Chatwork HTTP {resp.status_code} {preview}", level)
        if not resp.ok:
            log(f"Chatwork 通知失敗（status={resp.status_code}）", "ERROR")
    except Exception as e:
        log_exc(e, context="Chatwork 送信エラー")

# =========================
# 楽天API 在庫チェック
# =========================
RAKUTEN_API_URL = "https://app.rakuten.co.jp/services/api/IchibaItem/Search/20220601"

def detect_updates(
    app_id: int,
    itemcode: str,
    itemcode_list: list,   # 互換のため残すが削除はしない
    notified: set,         # 互換のため残すが使わない
    webhook_url: str,      # Discord併用するなら使う
    cooldown_minutes: int,
    last_notified: dict,   # dict[itemcode] = datetime.datetime
    affiliate_id: str = "",
):
    """指定 itemCode の在庫有無をチェックし、復活ならクールダウンに基づき通知"""
    payload = {
        "itemCode": itemcode,
        "applicationId": app_id,
        "availability": 1,  # 在庫ありのみ
    }
    if affiliate_id:
        payload["affiliateId"] = affiliate_id

    try:
        res = requests.get(RAKUTEN_API_URL, params=payload, timeout=10)
        res.raise_for_status()
        res = res.json()
    except requests.exceptions.RequestException as e:
        log_exc(e, context=f"API接続エラー ({itemcode})")
        return

    if (
        isinstance(res, dict)
        and "Items" in res
        and isinstance(res["Items"], list)
        and len(res["Items"]) > 0
        and "Item" in res["Items"][0]
    ):
        item_data = res["Items"][0]["Item"]
        item_name = item_data.get("itemName", "(no name)")
        item_price = item_data.get("itemPrice", 0)
        # affiliateId 指定時は affiliateUrl が返る。なければ itemUrl。
        item_url = item_data.get("affiliateUrl") or item_data.get("itemUrl", "")

        now = datetime.datetime.now()
        now_str = now.strftime("%Y-%m-%d %H:%M:%S")
        formatted_price = f"{item_price:,}"

        # クールダウン判定
        last_dt = last_notified.get(itemcode)
        if last_dt:
            elapsed_sec = (now - last_dt).total_seconds()
            cooldown_sec = cooldown_minutes * 60
            if elapsed_sec < cooldown_sec:
                remain = int(cooldown_sec - elapsed_sec)
                mm, ss = divmod(remain, 60)
                log(
                    f"⏳ 再通知クールダウン中（{itemcode}）：残り {mm:02d}:{ss:02d} 　※前回 {last_dt.strftime('%Y-%m-%d %H:%M:%S')}",
                    "INFO"
                )
                return

        # 通知
        log("✅ 在庫復活を検知", "INFO")
        log(f"🕒 時刻: {now_str}", "INFO")
        log(f"🛒 商品名: {item_name}", "INFO")
        log(f"💴 価格: {formatted_price}", "INFO")
        log(f"🔗 URL: {item_url}", "INFO")

        try:
            chatwork(
                message=(
                    f"✅ 楽天 再入荷検知\n"
                    f"🕒 {now_str}\n\n"
                    f"🛒 {item_name}\n"
                    f"💴 {formatted_price} 円\n"
                    f"🔗 {item_url}\n\n\u200b\n"
                )
            )
        except Exception as e:
            log_exc(e, context="Chatwork 通知処理中")

        # Discordも使う場合はここで呼ぶ
        # try:
        #     post_discord(
        #         message=(
        #             f"✅ 楽天 再入荷検知\n"
        #             f"🕒 {now_str}\n\n"
        #             f"🛒 {item_name}\n"
        #             f"💴 {formatted_price} 円\n"
        #             f"🔗 {item_url}\n\n\u200b\n"
        #         ),
        #         webhook_url=webhook_url,
        #     )
        # except Exception as e:
        #     log_exc(e, context="Discord 通知処理中")

        # 直近通知時刻を更新（ここからクールダウン開始）
        last_notified[itemcode] = now

# =========================
# メイン処理
# =========================
def main():
    app_id = load_app_id()
    webhook_url = load_discord_webhook()  # ← ここを変更

    cooldown_minutes = load_cooldown_minutes()
    affiliate_id = load_affiliate_id()
    itemcode_list = load_itemcode_list()
    last_notified = {}
    notified = set()  # 互換のため残すが未使用

    log("🚀 楽天市場 在庫復活チェッカー開始（Ctrl + C で停止）", "INFO")
    log(f"🕒 再通知クールダウン: {cooldown_minutes} 分", "INFO")

    loop_count = 0
    try:
        while True:
            sleep(1.05)

            if len(itemcode_list) == 0:
                log("監視対象が空になりました。スクリプトを終了します。", "INFO")
                break

            loop_count += 1
            log(f"🔁 チェックループ {loop_count} 回目（残: {len(itemcode_list)} 件）", "INFO")

            for itemcode in itemcode_list[:]:
                try:
                    detect_updates(
                        app_id=app_id,
                        itemcode=itemcode,
                        itemcode_list=itemcode_list,
                        notified=notified,
                        webhook_url=webhook_url,
                        cooldown_minutes=cooldown_minutes,
                        last_notified=last_notified,
                        affiliate_id=affiliate_id,
                    )
                except KeyboardInterrupt:
                    raise
                except Exception as e:
                    log_exc(e, context=f"想定外エラー（{itemcode}）")
                sleep(1.05)

    except KeyboardInterrupt:
        log("🛑 中断されました（Ctrl + C）", "WARN")

    log("👋 終了します。", "INFO")

if __name__ == "__main__":
    main()
