import csv
import json
import os
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
import requests

# 台灣時間 (UTC+8)
TW_TZ = timezone(timedelta(hours=8))
NOW_STR = datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M:%S")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}


def fetch_teams_standings():
    """從 ESPN 公開 API 取得 30 支球隊戰績與基本資訊"""
    url = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams?limit=30"
    resp = requests.get(url, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    data = resp.json()

    teams = []
    for league in data.get("sports", [{}])[0].get("leagues", []):
        for entry in league.get("teams", []):
            team = entry.get("team", {})
            record_items = team.get("record", {}).get("items", [])
            summary = record_items[0].get("summary", "N/A") if record_items else "N/A"
            teams.append({
                "id": team.get("id", ""),
                "name": team.get("displayName", ""),
                "abbreviation": team.get("abbreviation", ""),
                "record": summary,
                "updated_at": NOW_STR,
            })
    return teams


def fetch_nba_news(limit=20):
    """從 ESPN NBA RSS 取得最新事件與新聞"""
    rss_url = "https://www.espn.com/espn/rss/nba/news"
    resp = requests.get(rss_url, headers=HEADERS, timeout=15)
    resp.raise_for_status()

    root = ET.fromstring(resp.content)
    news_list = []
    for item in root.findall("./channel/item")[:limit]:
        news_list.append({
            "title": item.findtext("title", "").strip(),
            "link": item.findtext("link", "").strip(),
            "published": item.findtext("pubDate", "").strip(),
            "description": item.findtext("description", "").strip(),
        })
    return news_list


def main():
    os.makedirs("data", exist_ok=True)

    print("正在抓取 NBA 30 隊資料...")
    teams = fetch_teams_standings()

    print("正在抓取 NBA 最新新聞與事件...")
    news = fetch_nba_news(limit=20)

    # 1. 儲存完整 JSON
    output_json = {
        "updated_at_tw": NOW_STR,
        "team_count": len(teams),
        "teams": teams,
        "latest_news": news,
    }
    with open("data/nba_latest.json", "w", encoding="utf-8") as f:
        json.dump(output_json, f, ensure_ascii=False, indent=2)

    # 2. 另外存一份 CSV 方便用 Excel 或程式讀取
    with open("data/nba_teams.csv", "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=["id", "name", "abbreviation", "record", "updated_at"]
        )
        writer.writeheader()
        writer.writerows(teams)

    print(f"完成！共更新 {len(teams)} 隊、{len(news)} 則新聞。")


if __name__ == "__main__":
    main()
