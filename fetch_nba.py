import csv
import json
import os
from datetime import datetime, timezone, timedelta
import requests

# 台灣時間 (UTC+8)
TW_TZ = timezone(timedelta(hours=8))
NOW_TW = datetime.now(TW_TZ)
NOW_STR = NOW_TW.strftime("%Y-%m-%d %H:%M:%S")
# 台灣下午執行時，美東為同一天；美東當天晚上即為「台灣隔天早上」的比賽
TARGET_DATE_STR = NOW_TW.strftime("%Y%m%d")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}


def calc_win_pct_from_record(record_str):
    """將 '8-2' 這類戰績字串計算成勝率百分比，例如 ('80.0%', 0.8)"""
    if not record_str or "-" not in record_str:
        return "N/A", 0.5
    try:
        w, l = record_str.strip().split("-", 1)
        wins = int(w)
        losses = int(l)
        total = wins + losses
        if total == 0:
            return "0.0%", 0.5
        pct = wins / total
        return f"{pct * 100:.1f}%", pct
    except ValueError:
        return "N/A", 0.5


def parse_streak_score(streak_str):
    """將 'W3' 或 'L2' 轉成氣勢分數（每連勝1場 +0.02，上限 ±0.10）"""
    if not streak_str:
        return 0.0
    s = streak_str.strip()
    if len(s) < 2:
        return 0.0
    direction = s[0].upper()
    try:
        count = int(s[1:])
    except ValueError:
        return 0.0
    bonus = min(count, 5) * 0.02
    if direction == "W":
        return bonus
    if direction == "L":
        return -bonus
    return 0.0


def analyze_matchup(away_name, away_info, home_name, home_info):
    """綜合整體勝率、近10場勝率、主客場優勢、連勝敗產出分析"""
    a_win = away_info.get("win_pct_num", 0.5)
    h_win = home_info.get("win_pct_num", 0.5)

    a_l10 = away_info.get("last_10_win_pct_num", 0.5)
    h_l10 = home_info.get("last_10_win_pct_num", 0.5)

    _, a_road_num = calc_win_pct_from_record(away_info.get("road", ""))
    _, h_home_num = calc_win_pct_from_record(home_info.get("home", ""))

    a_streak_str = away_info.get("streak", "N/A")
    h_streak_str = home_info.get("streak", "N/A")
    a_streak_score = parse_streak_score(a_streak_str)
    h_streak_score = parse_streak_score(h_streak_str)

    # 綜合戰力評分（整體35% / 近10場40% / 主客場15% / 連勝敗10%）
    away_score = (a_win * 35) + (a_l10 * 40) + (a_road_num * 15) + ((0.5 + a_streak_score) * 10)
    home_score = (h_win * 35) + (h_l10 * 40) + (h_home_num * 15) + ((0.5 + h_streak_score) * 10)

    diff = round(home_score - away_score, 1)
    abs_diff = round(abs(diff), 1)

    if abs_diff >= 8.0:
        confidence = "大幅優勢"
    elif abs_diff >= 3.5:
        confidence = "小幅優勢"
    else:
        confidence = "五五波"

    if diff > 0:
        favored = home_name
        result_text = f"看好主隊【{home_name}】（{confidence}，評分差 +{diff}）"
    elif diff < 0:
        favored = away_name
        result_text = f"看好客隊【{away_name}】（{confidence}，評分差 +{abs_diff}）"
    else:
        favored = "平手"
        result_text = "兩隊數據完全接近（五五波）"

    points = []
    if h_win > a_win + 0.05:
        points.append(f"整體戰績{home_name}較佳({home_info.get('win_pct','N/A')} vs {away_info.get('win_pct','N/A')})")
    elif a_win > h_win + 0.05:
        points.append(f"整體戰績{away_name}較佳({away_info.get('win_pct','N/A')} vs {home_info.get('win_pct','N/A')})")

    if h_l10 > a_l10 + 0.1:
        points.append(f"近況{home_name}較火熱(近10場 {home_info.get('last_10','N/A')} vs {away_info.get('last_10','N/A')})")
    elif a_l10 > h_l10 + 0.1:
        points.append(f"近況{away_name}較火熱(近10場 {away_info.get('last_10','N/A')} vs {home_info.get('last_10','N/A')})")

    if h_home_num >= 0.6 and a_road_num <= 0.45:
        points.append(f"主客場差距明顯({home_name}主場 {home_info.get('home','N/A')}、{away_name}客場 {away_info.get('road','N/A')})")
    elif a_road_num >= 0.6 and h_home_num <= 0.45:
        points.append(f"客隊踢館能力強({away_name}客場 {away_info.get('road','N/A')}、{home_name}主場 {home_info.get('home','N/A')})")

    if not points:
        points.append("雙方整體與近10場數據相近，建議多留意臨場傷兵名單")

    points.append(f"連勝敗：{away_name} {a_streak_str} / {home_name} {h_streak_str}")

    return {
        "away_rating": round(away_score, 1),
        "home_rating": round(home_score, 1),
        "favored_team": favored,
        "confidence": confidence,
        "key_comparison": "；".join(points),
        "analysis_result": result_text,
    }


def fetch_teams_standings():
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
            win_pct_num = 0.5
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


def fetch_upcoming_games(teams_lookup, date_str):
    """抓指定日期 (YYYYMMDD) 的賽程並自動執行兩隊分析"""
    url = f"
