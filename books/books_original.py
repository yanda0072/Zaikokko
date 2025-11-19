import requests
import json
from time import sleep
import datetime
import winsound
import sys
import webbrowser
from urllib.request import Request, urlopen

# 楽天ID設定
APP_ID = 1011806004755135288

# 在庫復活したjanを保存する配列
back_in_stock_jan = []

# 楽天ブックスAPIのURL
url = "https://app.rakuten.co.jp/services/api/BooksTotal/Search/20170404"

# jan_list の読み込み
path = 'books_jan_list.txt'
with open(path, 'r', encoding='utf-8') as f:
    jan_list = f.read().split("\n")
    jan_list = [code.strip() for code in jan_list if code.strip()]

# Discord Webhook URL（実際の運用では外部ファイルに分離推奨）
webhook_url = "https://discord.com/api/webhooks/1357235217550544959/jOLO9eLfuac3gv220evofdZwbYV0nbbmI1GzOs_nCQNZ-0caAtoiFfINBzcEEZLHbN_R"

# Chromeブラウザ登録
chrome_path = r'C:\Program Files\Google\Chrome\Application\chrome.exe'
webbrowser.register('chrome', None, webbrowser.BackgroundBrowser(chrome_path))

# アラート音（Windowsのみ）
def alert():
    for _ in range(3):
        winsound.Beep(1760, 200)
        winsound.Beep(2200, 200)

# Discord通知
def post_discord(message: str, webhook_url: str):
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "DiscordBot (private use) Python-urllib",
    }
    data = {"content": message}
    request = Request(webhook_url, data=json.dumps(data).encode(), headers=headers)

    try:
        with urlopen(request) as res:
            if res.getcode() != 204:
                print(f"Discord通知に失敗しました: {res.getcode()}")
    except Exception as e:
        print(f"Discord送信エラー: {e}")

# 楽天API在庫チェック
def detect_updates(jan):
    global jan_list

    payload = {
        "isbnjan": jan,
        "applicationId": APP_ID,
        "availability": 0,
        "outOfStockFlag": 1
    }

    try:
        res = requests.get(url, params=payload, timeout=10)
        res.raise_for_status()
        res = res.json()
    except requests.exceptions.RequestException as e:
        print(f"API接続エラー ({jan}): {e}")
        return
    
    item_data = res["Items"][0]["Item"]
    availability = item_data.get("availability")

    # 在庫があれば実行
    if availability in ("1", "2", "3"):

        if 'Items' in res and isinstance(res['Items'], list) and len(res['Items']) > 0 and 'Item' in res['Items'][0]:
            item_data = res['Items'][0]['Item']
            item_name = item_data.get('title')
            item_price = item_data.get('itemPrice')
            item_url = item_data.get('itemUrl')
            now = datetime.datetime.now()
            now_str = now.strftime('%Y-%m-%d %H:%M:%S')
            formatted_price = f"{item_price:,}"

            print("✅ 在庫復活しました")
            print("🕒 時刻:", now_str)
            print("🛒 商品名:", item_name)
            print("💴 価格:", formatted_price)
            print("🔗 URL:", item_url)
            print("\n")

            # Discord通知
            discord_message = f"✅ 楽天再入荷しました\n🕒 {now_str}\n\n🛒 {item_name}\n💴 {formatted_price}円\n🔗 {item_url}\n\n\u200b\n\u200b\n"
            post_discord(discord_message, webhook_url)

            # アラートを鳴らす
            alert()

            # ブラウザで商品ページを開く
            webbrowser.get('chrome').open(item_url)

            # 在庫復活janを保存
            back_in_stock_jan.append(jan)
            
            # 検出済み商品をリストから削除
            if jan in jan_list:
                jan_list.remove(jan)

# メイン処理ループ
loop_count = 0
while True:
    sleep(5)

    if len(jan_list) == 0:
        print("✅ jan_listが空です。スクリプトを終了します。")
        sys.exit()

    loop_count += 1
    print(f"🔁 楽天ブックス在庫復活チェッカー {loop_count} 回目のループ")

    for jan in jan_list[:]:  # コピーでループ

        if jan in back_in_stock_jan: # 在庫復活したjanは飛ばす
            continue
        
        try:
            detect_updates(jan)
        except Exception as e:
            print(f"⚠️エラー発生（{jan}）: {e}")
        sleep(30)
