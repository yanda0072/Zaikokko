##### 次やること #########
## Chatworkの関数つくる　⇨ 作った
## load_config()　この関数がなにか調べる　⇨ disocord設定読み込み

##### これからやること ########
## 在庫復活した商品の再通知防止フィルターを作る　⇨　つくった
## print関数の文章をログファイルに書き込む　⇨ 作った
## 各関数のエラーや動作ごとに正しく動作してるかチェックできるようログに書きだす機能（最大10000行保存、最新が一番上）　⇨　作った
## discordのwebhook urlがあればdiscordにChatworkの設定ファイルがあればChatworkに両方あれば両方に通知を飛ばすようにする ⇨ 作った
## クールダウンをアプリ再起動後も継続する　⇨ つくった
## 各設定ファイルをconfigディレクトリにする ⇨　移動した
## 設定ファイルがchatworkだけ、discordだけの時の動作確認　⇨　やった
## クールダウンのstate.json内が監視対象から外したアイテムが削除されてるか見る　⇨　確認済
## 各設定ファイルに改行ありなしで動作確認


# -*- coding: utf-8 -*-
"""
楽天市場 在庫復活チェッカー（PyInstaller対応・外部ファイル読込 + 先頭追記ログ + クールダウン永続化）
※ 肥大化防止は「監視対象にない itemcode を state.json から削除」のみ

▼ 読み込む外部ファイル
- （exe と同階層: カレント）
  - itemcode_list.txt        … 監視する itemCode を1行1つ
- （exe と同階層の /config 配下）
  - APP_ID.txt               … 楽天アプリID（数字のみ1行）
  - DISCORD_WEBHOOK_URL.txt  … Discord Webhook URL（1行、未設/空はスキップ）
  - CHATWORK_APIKEY.txt      … Chatwork APIキー（1行、未設/空はスキップ）
  - CHATWORK_ROOMID.txt      … Chatwork ルームID（1行、未設/空はスキップ）
  - COOLDOWN_MINUTES.txt     … 再通知クールダウン（分）。無ければ60
  - AFFILIATEID.txt          … 楽天アフィリエイトID（空/無しは付与しない）
  - state.json               … （自動生成）クールダウンの永続化ファイル

▼ 使い方（例）
pyinstaller main.py --onefile --name "rakuten_watcher"
"""

import os
import sys
import json
import datetime
from json import JSONDecodeError
from time import sleep
from urllib.request import Request, urlopen
import tempfile

import requests

# =========================
# ログ設定（最新が先頭 / 最大行数維持）
# =========================
MAX_LOG_LINES = 10000
LOG_FILE_NAME = "watcher.log"

# =========================
# パス解決（PyInstaller対応）
# =========================
CONFIG_DIR_NAME = "config"

def _base_dir() -> str:
    if getattr(sys, "frozen", False):  # PyInstaller 実行
        return os.path.dirname(sys.executable)
    return os.path.abspath(".")

def resource_path(filename: str) -> str:
    return os.path.join(_base_dir(), filename)

def config_dir_path() -> str:
    path = os.path.join(_base_dir(), CONFIG_DIR_NAME)
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        pass
    return path

def config_path(filename: str) -> str:
    return os.path.join(config_dir_path(), filename)

# =========================
# ロギング
# =========================
def _log_prepend_line(line: str, log_name: str = LOG_FILE_NAME) -> None:
    try:
        path = resource_path(log_name)
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                existing = f.readlines()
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
    text = f"[{_ts()}][{level}] {message}"
    print(text)
    _log_prepend_line(text)

def log_exc(e: Exception, context: str = "") -> None:
    import traceback
    header = f"[{_ts()}][ERROR] {context} {type(e).__name__}: {e}".strip()
    tb = "".join(traceback.format_exc())
    print(header)
    print(tb)
    _log_prepend_line("-" * 80)
    _log_prepend_line(tb.rstrip("\n"))
    _log_prepend_line(header)

# =========================
# 状態保存（クールダウン永続化 + 肥大化抑止：監視外のみ削除）
# =========================
STATE_FILE_NAME = "state.json"
PRUNE_EVERY_LOOPS = 200   # 周期クリーンの間隔（ループ数）

def prune_state_to_valid_keys(last_notified: dict, valid_keys: set | None) -> dict:
    """
    監視対象に含まれないキーだけを削除して返す。
    他の基準（古さ・件数）は使わない。
    """
    if valid_keys is None:
        return dict(last_notified)
    pruned = {k: v for k, v in last_notified.items() if k in valid_keys}
    removed = len(last_notified) - len(pruned)
    if removed > 0:
        log(f"🧹 state 監視外キーを削除（{removed} 件）", "INFO")
    return pruned

def load_state(filename: str = STATE_FILE_NAME) -> dict:
    """
    /config/state.json を読み込み、{itemcode: datetime} を返す。
    失敗時は空 dict。
    """
    path = config_path(filename)
    if not os.path.exists(path):
        log(f"{filename} が無いため新規状態で開始します。", "INFO")
        return {}

    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)  # {itemcode: epoch_sec}
        result = {}
        if isinstance(raw, dict):
            for itemcode, epoch in raw.items():
                try:
                    result[itemcode] = datetime.datetime.fromtimestamp(int(epoch))
                except Exception:
                    continue
        log(f"✅ 状態を読み込みました（{len(result)} 件）", "INFO")
        return result
    except Exception as e:
        log_exc(e, context=f"{filename} の読み込みに失敗（新規状態で開始）")
        return {}

def _atomic_write_json(path: str, data: dict) -> None:
    """一時ファイルに書いてから原子置換（壊れにくい保存）"""
    dirpath = os.path.dirname(path)
    os.makedirs(dirpath, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dirpath, prefix=".state_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass

def save_state(last_notified: dict, filename: str = STATE_FILE_NAME) -> None:
    """
    {itemcode: datetime} を {itemcode: epoch_sec} にして /config/state.json へ保存。
    """
    path = config_path(filename)
    try:
        data = {}
        for itemcode, dt in last_notified.items():
            try:
                data[itemcode] = int(dt.timestamp())
            except Exception:
                continue
        _atomic_write_json(path, data)
        log(f"💾 状態を保存しました（{len(data)} 件）", "INFO")
    except Exception as e:
        log_exc(e, context=f"{filename} の保存に失敗")

# =========================
# 外部ファイル読み込み
# =========================
def load_app_id(txt_name: str = "APP_ID.txt") -> int:
    path = config_path(txt_name)
    if not os.path.exists(path):
        log(f"{txt_name} が見つかりません。/config に配置してください。", "ERROR")
        sys.exit(1)
    try:
        with open(path, "r", encoding="utf-8") as f:
            app_id = int(f.read().strip())
            if app_id <= 0:
                raise ValueError("APP_ID は正の整数である必要があります")
            return app_id
    except Exception as e:
        log_exc(e, context=f"{txt_name} の読み込みに失敗しました")
        sys.exit(1)

def load_itemcode_list(txt_name: str = "itemcode_list.txt") -> list:
    path = os.path.join(os.path.abspath("."), txt_name)  # カレント参照
    if not os.path.exists(path):
        log(f"{txt_name} がカレントディレクトリに見つかりません。", "ERROR")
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

def load_text_optional(txt_name: str) -> str:
    path = config_path(txt_name)
    if not os.path.exists(path):
        log(f"{txt_name} が見つかりません。スキップします。", "INFO")
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read().strip()
            if not text:
                log(f"{txt_name} は空です。スキップします。", "INFO")
                return ""
            return text
    except Exception as e:
        log_exc(e, context=f"{txt_name} の読み込みに失敗しました")
        return ""

def load_discord_webhook(txt_name: str = "DISCORD_WEBHOOK_URL.txt") -> str:
    return load_text_optional(txt_name)

def load_chatwork_apikey_optional(txt_name: str = "CHATWORK_APIKEY.txt") -> str:
    return load_text_optional(txt_name)

def load_chatwork_roomid_optional(txt_name: str = "CHATWORK_ROOMID.txt") -> str:
    return load_text_optional(txt_name)

def load_cooldown_minutes(txt_name: str = "COOLDOWN_MINUTES.txt") -> int:
    path = config_path(txt_name)
    default_minutes = 60
    if not os.path.exists(path):
        log(f"{txt_name} が見つかりません。デフォルト {default_minutes} 分を使用します。", "INFO")
        return default_minutes
    try:
        with open(path, "r", encoding="utf-8") as f:
            minutes = int(f.read().strip())
            if minutes <= 0:
                raise ValueError("クールダウンは正の整数である必要があります")
            return minutes
    except Exception as e:
        log_exc(e, context=f"{txt_name} の読み込みに失敗（デフォルト {default_minutes} 分を使用）")
        return default_minutes

def load_affiliate_id(txt_name: str = "AFFILIATEID.txt") -> str:
    path = config_path(txt_name)
    if not os.path.exists(path):
        log("AFFILIATEID.txt が見つかりませんでした。アフィリエイトIDなしで実行します。", "INFO")
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
        # ↑インデント注意（Python はここでズレやすい）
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
# 通知（Discord / Chatwork）
# =========================
def post_discord(message: str, webhook_url: str) -> bool:
    if not webhook_url:
        log("Discord Webhook 未設定のため通知をスキップします。DISCORD_WEBHOOK_URL.txt を設定してください。", "INFO")
        return False
    headers = {"Content-Type": "application/json","User-Agent": "DiscordBot (private use) Python-urllib"}
    data = {"content": message}
    req = Request(webhook_url, data=json.dumps(data).encode(), headers=headers)
    try:
        with urlopen(req) as res:
            code = res.getcode()
            if code == 204:
                log("📤 Discord へ通知送信に成功しました。", "INFO")
                return True
            else:
                log(f"Discord 通知に失敗: HTTP {code}", "WARN")
                return False
    except Exception as e:
        log_exc(e, context="Discord 送信エラー")
        return False

def chatwork(message: str, apikey: str, roomid: str) -> bool:
    if not apikey or not roomid:
        log("Chatwork 設定不十分のため通知をスキップします。", "INFO")
        return False

    def formated_date_time():
        from datetime import datetime
        return datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    date_time = formated_date_time()
    body = f'在庫復活したよ\n{date_time}\n\n{message}'

    URL = 'https://api.chatwork.com/v2'
    url = f'{URL}/rooms/{roomid}/messages'
    headers = {'X-ChatWorkToken': apikey}
    data = {'body': body}

    try:
        resp = requests.post(url, headers=headers, data=data, timeout=15)
        preview = (resp.text or "")[:300].replace("\n", "\\n")
        if resp.ok:
            log(f"📤 Chatwork へ通知送信に成功しました（HTTP {resp.status_code}）", "INFO")
            return True
        else:
            log(f"Chatwork 通知失敗（HTTP {resp.status_code} / {preview}）", "ERROR")
            return False
    except Exception as e:
        log_exc(e, context="Chatwork 送信エラー")
        return False

# =========================
# 楽天API 在庫チェック
# =========================
RAKUTEN_API_URL = "https://app.rakuten.co.jp/services/api/IchibaItem/Search/20220601"

def detect_updates(
    app_id: int,
    itemcode: str,
    itemcode_list: list,     # 未使用（互換のため）
    notified: set,           # 未使用（互換のため）
    webhook_url: str,
    cooldown_minutes: int,
    last_notified: dict,     # dict[itemcode] = datetime.datetime
    affiliate_id: str = "",
    cw_apikey: str = "",
    cw_roomid: str = "",
):
    """指定 itemCode の在庫有無をチェックし、復活ならクールダウンに基づき通知"""
    payload = {"itemCode": itemcode, "applicationId": app_id, "availability": 1}
    if affiliate_id:
        payload["affiliateId"] = affiliate_id

    # API呼び出し+JSON
    try:
        resp = requests.get(RAKUTEN_API_URL, params=payload, timeout=10)
        resp.raise_for_status()
        res_json = resp.json()
    except requests.exceptions.RequestException as e:
        log_exc(e, context=f"API接続エラー ({itemcode})")
        return
    except (ValueError, JSONDecodeError) as e:
        log_exc(e, context=f"API JSON 解析エラー ({itemcode})")
        return

    if not isinstance(res_json, dict):
        log(f"API 応答が想定外形式でした ({itemcode})", "WARN")
        return

    items = res_json.get("Items") or []
    if not isinstance(items, list) or not items:
        return  # 在庫なし

    first = items[0].get("Item") if isinstance(items[0], dict) else None
    if not isinstance(first, dict):
        log(f"API 応答に Item が存在しません ({itemcode})", "WARN")
        return

    item_name = first.get("itemName", "(no name)")
    item_price = first.get("itemPrice", 0)
    item_url = first.get("affiliateUrl") or first.get("itemUrl", "")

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
            log(f"⏳ 再通知クールダウン中（{itemcode}）：残り {mm:02d}:{ss:02d} 　※前回 {last_dt.strftime('%Y-%m-%d %H:%M:%S')}", "INFO")
            return

    # ログ
    log("✅ 在庫復活を検知", "INFO")
    log(f"🕒 時刻: {now_str}", "INFO")
    log(f"🛒 商品名: {item_name}", "INFO")
    log(f"💴 価格: {formatted_price}", "INFO")
    log(f"🔗 URL: {item_url}", "INFO")

    # 通知本文
    notify_msg = (
        f"✅ 楽天 再入荷検知\n"
        f"🕒 {now_str}\n\n"
        f"🛒 {item_name}\n"
        f"💴 {formatted_price} 円\n"
        f"🔗 {item_url}\n\n\u200b\n"
    )

    # 送信
    cw_enabled = bool(cw_apikey and cw_roomid)
    dc_enabled = bool(webhook_url)
    sent_cw = False
    sent_dc = False

    try:
        if cw_enabled:
            sent_cw = chatwork(notify_msg, cw_apikey, cw_roomid)
        else:
            log("Chatwork 設定未完了のため通知をスキップします。", "INFO")
    except Exception as e:
        log_exc(e, context="Chatwork 通知処理中")

    try:
        if dc_enabled:
            sent_dc = post_discord(notify_msg, webhook_url)
        else:
            log("Discord Webhook 未設定のため通知をスキップします。", "INFO")
    except Exception as e:
        log_exc(e, context="Discord 通知処理中")

    cw_status = "OK" if sent_cw else ("SKIP" if not cw_enabled else "ERROR")
    dc_status = "OK" if sent_dc else ("SKIP" if not dc_enabled else "ERROR")
    log(f"📣 通知サマリ: Chatwork={cw_status} / Discord={dc_status}", "INFO")

    # クールダウン開始 + 保存
    last_notified[itemcode] = now
    save_state(last_notified)

# =========================
# メイン処理
# =========================
def main():
    app_id      = load_app_id()
    webhook_url = load_discord_webhook()
    cw_apikey   = load_chatwork_apikey_optional()
    cw_roomid   = load_chatwork_roomid_optional()

    cooldown_minutes = load_cooldown_minutes()
    affiliate_id     = load_affiliate_id()
    itemcode_list    = load_itemcode_list()
    valid_keys = set(itemcode_list)

    # 起動時に状態復元 + 監視外キーだけ削除
    last_notified = load_state()
    last_notified = prune_state_to_valid_keys(last_notified, valid_keys)
    save_state(last_notified)  # 起動直後に反映

    notified = set()  # 互換用（未使用）

    log("🚀 楽天市場 在庫復活チェッカー開始（Ctrl + C で停止）", "INFO")
    log(f"🕒 再通知クールダウン: {cooldown_minutes} 分", "INFO")

    loop_count = 0
    try:
        while True:
            sleep(1.05)

            if not itemcode_list:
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
                        cw_apikey=cw_apikey,
                        cw_roomid=cw_roomid,
                    )
                except KeyboardInterrupt:
                    raise
                except Exception as e:
                    log_exc(e, context=f"想定外エラー（{itemcode}）")
                sleep(1.05)

            # 周期的に「監視外キー」だけクリーン
            if loop_count % PRUNE_EVERY_LOOPS == 0:
                last_notified = prune_state_to_valid_keys(last_notified, valid_keys)
                save_state(last_notified)

    except KeyboardInterrupt:
        log("🛑 中断されました（Ctrl + C）", "WARN")
    finally:
        # 終了時も「監視外キー」だけ削除して保存
        try:
            last_notified = prune_state_to_valid_keys(last_notified, valid_keys)
            save_state(last_notified)
        except Exception:
            pass

    log("👋 終了します。", "INFO")

if __name__ == "__main__":
    main()
