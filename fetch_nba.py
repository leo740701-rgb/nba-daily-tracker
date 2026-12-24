import csv
import json
import os
from datetime import datetime, timezone, timedelta
import requests

# 台灣時間 (UTC+8)
TW_TZ = timezone(timedelta(hours=8))
NOW_STR = datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M:%S")
TODAY_STR = datetime.now(TW_TZ).strftime("%Y-%m-%d")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}


def calc_win_pct_from_record(record_str):
    """將 '8-2' 這類戰績字串計算成勝率百分比，例如 '80.0%'"""
    if not record_str or "-" not in record_str:
        return "N/A", 0.0
    try:
        w, l = record_str.strip().split("-", 1)
        wins = int(w)
        losses = int(l)
        total = wins + losses
        if total == 0:
            return "0.0%", 0.0
        pct = wins / total
        return f"{pct * 100:.1f}%", pct
    except ValueError:
        return "N/A", 0.0


def fetch_teams_standings():
    """從 ESPN 公開 Standings API 取得 30 支球隊完整戰績、整體勝率與近 10 場勝率"""
    url = "https://site.api.espn.com/apis/v2/sports/basketball/nba/standings"
    resp = requests.get(url, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    data = resp.json()

    teams = []
    for conference in data.get("children", []):
        conf_name = conference.get("name", "")
        entries = conference.get("standings", {}).get("entries", [])
        for entry in entries:
            team = entry.get("team", {})
            stats_map = {
                s.get("name"): s.get("displayValue", "")
                for s in entry.get("stats", [])
            }

            wins = stats_map.get("wins", "0")
            losses = stats_map.get("losses", "0")
            win_pct_raw = stats_map.get("winPercent", "")
            streak = stats_map.get("streak", "")
            last_ten = stats_map.get("Last Ten Games", "")
            home_rec = stats_map.get("Home", "")
            road_rec = stats_map.get("Road", "")

            win_pct_str = win_pct_raw
            win_pct_num = 0.0
            try:
                if win_pct_raw:
                    win_pct_num = float(win_pct_raw)
                    win_pct_str = f"{win_pct_num * 100:.1f}%"
            except ValueError:
                pass

            last_10_pct_str, last_10_pct_num = calc_win_pct_from_record(last_ten)

            teams.append({
                "conference": conf_name,
                "name": team.get("displayName", ""),
                "abbreviation": team.get("abbreviation", ""),
                "wins": wins,
                "losses": losses,
                "win_pct": win_pct_str,
                "win_pct_num": win_pct_num,
                "last_10": last_ten,
                "last_10_win_pct": last_10_pct_str,
                "last_10_win_pct_num": last_10_pct_num,
                "streak": streak,
                "home": home_rec,
                "road": road_rec,
                "updated_at": NOW_STR,
            })

    teams.sort(
        key=lambda x: (x["last_10_win_pct_num"], x["win_pct_num"]),
        reverse=True,
    )
    return teams


def fetch_today_games(teams_lookup):
    """從 ESPN Scoreboard API 抓取當日對戰組合，並自動帶入兩隊勝率與近況"""
    url = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        data = resp.json()

        games = []
        for event in data.get("events", []):
            comp = event.get("competitions", [{}])[0]
            competitors = comp.get("competitors", [])
            if len(competitors) < 2:
                continue

            home = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
            away = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])

            home_abbr = home.get("team", {}).get("abbreviation", "")
            away_abbr = away.get("team", {}).get("abbreviation", "")
            home_info = teams_lookup.get(home_abbr, {})
            away_info = teams_lookup.get(away_abbr, {})

            # 轉成台灣時間
            game_time_tw = event.get("date", "")
            try:
                dt_utc = datetime.fromisoformat(game_time_tw.replace("Z", "+00:00"))
                game_time_tw = dt_utc.astimezone(TW_TZ).strftime("%Y-%m-%d %H:%M")
            except ValueError:
                pass

            status_desc = event.get("status", {}).get("type", {}).get("shortDetail", "")

            games.append({
                "date_tw": game_time_tw,
                "matchup": f"{away.get('team', {}).get('displayName', '')} @ {home.get('team', {}).get('displayName', '')}",
                "away_team": away.get("team", {}).get("displayName", ""),
                "away_win_pct": away_info.get("win_pct", "N/A"),
                "away_last10_pct": away_info.get("last_10_win_pct", "N/A"),
                "away_streak": away_info.get("streak", "N/A"),
                "home_team": home.get("team", {}).get("displayName", ""),
                "home_win_pct": home_info.get("win_pct", "N/A"),
                "home_last10_pct": home_info.get("last_10_win_pct", "N/A"),
                "home_streak": home_info.get("streak", "N/A"),
                "status": status_desc,
                "away_score": away.get("score", ""),
                "home_score": home.get("score", ""),
            })
        return games
    except Exception as e:
        print(f"警告：抓取今日賽程時發生錯誤 ({e})，將略過賽程繼續存檔。")
        return []


def fetch_nba_news(limit=20):
    """從 ESPN JSON News API 取得最新事件與新聞"""
    news_url = f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/news?limit={limit}"
    try:
        resp = requests.get(news_url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        data = resp.json()

        news_list = []
        for item in data.get("articles", [])[:limit]:
            link = item.get("links", {}).get("web", {}).get("href", "")
            news_list.append({
                "title": item.get("headline", "").strip(),
                "link": link,
                "published": item.get("published", "").strip(),
                "description": item.get("description", "").strip(),
            })
        return news_list
    except Exception as e:
        print(f"警告：抓取新聞時發生錯誤 ({e})，將略過新聞繼續存檔。")
        return []


def main():
    os.makedirs("data", exist_ok=True)

    print("正在抓取 NBA 30 隊勝率與近 10 場勝率...")
    teams = fetch_teams_standings()
    teams_lookup = {t["abbreviation"]: t for t in teams}

    print("正在抓取今日對戰組合...")
    today_games = fetch_today_games(teams_lookup)

    print("正在抓取 NBA 最新新聞與事件...")
    news = fetch_nba_news(limit=20)

    # 1. 儲存完整 JSON
    output_json = {
        "updated_at_tw": NOW_STR,
