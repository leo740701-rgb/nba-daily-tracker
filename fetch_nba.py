import csv
import json
import os
import re
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import requests

MODEL_VERSION = "v2.0"

# 時區設定：台灣 (UTC+8) 與 美東 (自動處理冬令/夏令時間)
TW_TZ = timezone(timedelta(hours=8))
try:
    ET_TZ = ZoneInfo("America/New_York")
except ZoneInfoNotFoundError:
    ET_TZ = timezone(timedelta(hours=-5))

NOW_TW = datetime.now(TW_TZ)
NOW_ET = datetime.now(ET_TZ)
NOW_STR = NOW_TW.strftime("%Y-%m-%d %H:%M:%S")
TARGET_DATE_OBJ = NOW_ET.date()
TARGET_DATE_STR = TARGET_DATE_OBJ.strftime("%Y%m%d")
YESTERDAY_DATE_STR = (TARGET_DATE_OBJ - timedelta(days=1)).strftime("%Y%m%d")
TWO_DAYS_AGO_STR = (TARGET_DATE_OBJ - timedelta(days=2)).strftime("%Y%m%d")

HISTORY_PATH = "data/predictions_history.csv"
HISTORY_FIELDS = [
    "game_id", "target_date_us", "date_tw", "matchup",
    "away_id", "away_team", "home_id", "home_team",
    "away_rating", "home_rating", "rating_diff",
    "favored_id", "favored_team", "confidence", "model_version",
    "predicted_at_tw", "status", "away_score", "home_score",
    "actual_winner_id", "actual_winner", "is_correct",
]

TEAM_ALIASES = {
    "76ers": ["sixers", "philly", "philadelphia"],
    "timberwolves": ["wolves", "minny"],
    "trail blazers": ["blazers", "portland"],
    "cavaliers": ["cavs"],
    "mavericks": ["mavs"],
    "warriors": ["dubs", "golden state"],
    "thunder": ["okc"],
    "celtics": ["boston"],
    "lakers": ["los angeles lakers"],
    "clippers": ["la clippers", "los angeles clippers"],
    "knicks": ["new york"],
    "pelicans": ["pels", "new orleans"],
    "bucks": ["milwaukee"],
    "spurs": ["san antonio"],
    "nuggets": ["denver"],
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}


def clamp(val, low, high):
    return max(low, min(high, val))


def parse_float(val, default=None):
    if val is None or val == "":
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def calc_win_pct_from_record(record_str):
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
    if not streak_str:
        return 0.0
    s = str(streak_str).strip()
    if len(s) < 2:
        return 0.0
    direction = s[0].upper()
    try:
        count = int(s[1:])
    except ValueError:
        return 0.0
    bonus = min(count, 5) * 0.04
    if direction == "W":
        return bonus
    if direction == "L":
        return -bonus
    return 0.0


def get_rest_info(team_id, is_home, played_yesterday_ids, played_two_days_ago_ids):
    tid = str(team_id)
    if tid in played_yesterday_ids:
        if tid in played_two_days_ago_ids:
            return "連3戰（極疲勞）", -5.0
        if is_home:
            return "主場 B2B", -3.0
        return "客場 B2B", -4.0
    if tid in played_two_days_ago_ids:
        return "休 1 天", 0.0
    return "休 2+ 天", 0.0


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
            team_id = str(team.get("id", "")).strip()
            stats_display = {}
            stats_value = {}
            for s in entry.get("stats", []):
                name = s.get("name")
                if not name:
                    continue
                stats_display[name] = str(s.get("displayValue", "")).strip()
                stats_value[name] = s.get("value")

            wins = stats_display.get("wins", "0")
            losses = stats_display.get("losses", "0")
            total_games = parse_float(wins, 0) + parse_float(losses, 0)
            win_pct_raw = stats_display.get("winPercent") or stats_value.get("winPercent")
            streak = stats_display.get("streak", "N/A")
            last_ten = stats_display.get("Last Ten Games", "")
            home_rec = stats_display.get("Home", "")
            road_rec = stats_display.get("Road", "")

            win_pct_num = parse_float(win_pct_raw, 0.5)
            win_pct_str = f"{win_pct_num * 100:.1f}%"

            last_10_pct_str, last_10_pct_num = calc_win_pct_from_record(last_ten)
            home_pct_str, home_pct_num = calc_win_pct_from_record(home_rec)
            road_pct_str, road_pct_num = calc_win_pct_from_record(road_rec)

            avg_pf = parse_float(
                stats_value.get("avgPointsFor", stats_display.get("avgPointsFor"))
            )
            avg_pa = parse_float(
                stats_value.get("avgPointsAgainst", stats_display.get("avgPointsAgainst"))
            )
            if avg_pf is None and total_games > 0:
                pf_total = parse_float(
                    stats_value.get("pointsFor", stats_display.get("pointsFor"))
                )
                if pf_total is not None:
                    avg_pf = pf_total / total_games
            if avg_pa is None and total_games > 0:
                pa_total = parse_float(
                    stats_value.get("pointsAgainst", stats_display.get("pointsAgainst"))
                )
                if pa_total is not None:
                    avg_pa = pa_total / total_games

            diff_raw = parse_float(
                stats_value.get("differential", stats_display.get("differential"))
            )
            if diff_raw is None:
                diff_raw = parse_float(
                    stats_value.get("pointDifferential", stats_display.get("pointDifferential"))
                )

            if avg_pf is not None and avg_pa is not None:
                net_ppg = round(avg_pf - avg_pa, 1)
            elif diff_raw is not None:
                if abs(diff_raw) > 25 and total_games > 0:
                    net_ppg = round(diff_raw / total_games, 1)
                else:
                    net_ppg = round(diff_raw, 1)
            else:
                net_ppg = 0.0

            teams.append({
                "id": team_id,
                "conference": conf_name,
                "name": team.get("displayName", ""),
                "short_name": team.get("name", ""),
                "location": team.get("location", ""),
                "abbreviation": team.get("abbreviation", ""),
                "wins": wins,
                "losses": losses,
                "record": f"{wins}-{losses}",
                "win_pct": win_pct_str,
                "win_pct_num": win_pct_num,
                "last_10": last_ten or "N/A",
                "last_10_win_pct": last_10_pct_str,
                "last_10_win_pct_num": last_10_pct_num,
                "streak": streak or "N/A",
                "home": home_rec or "N/A",
                "home_win_pct": home_pct_str,
                "home_win_pct_num": home_pct_num,
                "road": road_rec or "N/A",
                "road_win_pct": road_pct_str,
                "road_win_pct_num": road_pct_num,
                "avg_pf": round(avg_pf, 1) if avg_pf is not None else None,
                "avg_pa": round(avg_pa, 1) if avg_pa is not None else None,
                "net_ppg": net_ppg,
                "updated_at": NOW_STR,
            })

    teams.sort(
        key=lambda x: (x["last_10_win_pct_num"], x["win_pct_num"], x["net_ppg"]),
        reverse=True,
    )
    return teams


def fetch_scoreboard_raw(date_str):
    url = f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={date_str}"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        return resp.json().get("events", [])
    except Exception as e:
        print(f"警告：抓取 dates={date_str} 賽程失敗 ({e})。")
        return []


def extract_team_ids_from_events(events):
    ids = set()
    for event in events:
        comp = (event.get("competitions") or [{}])[0]
        for c in comp.get("competitors", []):
            tid = str(c.get("team", {}).get("id", "")).strip()
            if tid:
                ids.add(tid)
    return ids


def parse_completed_results(events):
    results = {}
    for event in events:
        game_id = str(event.get("id", "")).strip()
        if not game_id:
            continue
        status_type = event.get("status", {}).get("type", {})
        if not status_type.get("completed", False):
            continue

        comp = (event.get("competitions") or [{}])[0]
        competitors = comp.get("competitors", [])
        if len(competitors) < 2:
            continue

        home = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
        away = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])

        home_id = str(home.get("team", {}).get("id", "")).strip()
        away_id = str(away.get("team", {}).get("id", "")).strip()
        home_name = home.get("team", {}).get("displayName", "")
        away_name = away.get("team", {}).get("displayName", "")
        home_score = str(home.get("score", "")).strip()
        away_score = str(away.get("score", "")).strip()

        winner_id = ""
        winner_name = ""
        if home.get("winner") is True:
            winner_id, winner_name = home_id, home_name
        elif away.get("winner") is True:
            winner_id, winner_name = away_id, away_name
        else:
            hs = parse_float(home_score)
            as_ = parse_float(away_score)
            if hs is not None and as_ is not None and hs != as_:
                if hs > as_:
                    winner_id, winner_name = home_id, home_name
                else:
                    winner_id, winner_name = away_id, away_name

        if not winner_id:
            continue

        results[game_id] = {
            "status": status_type.get("shortDetail", "Final"),
            "away_score": away_score,
            "home_score": home_score,
            "actual_winner_id": winner_id,
            "actual_winner": winner_name,
        }
    return results


def fetch_injuries():
    url = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
    injuries_map = {}
    status_priority = {
        "Out": 0,
        "Out For Season": 0,
        "Suspended": 0,
        "Doubtful": 1,
        "Questionable": 2,
        "Day-To-Day": 2,
        "Probable": 3,
    }
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        data = resp.json()

        for group in data.get("injuries", []):
            team_obj = group.get("team") or {}
            tid = str(group.get("id") or team_obj.get("id") or "").strip()
            if not tid:
                continue
            parsed_list = []
            for item in group.get("injuries", []):
                athlete = item.get("athlete") or {}
                player = athlete.get("displayName") or athlete.get("shortName") or ""
                if not player:
                    continue
                pos = (athlete.get("position") or {}).get("abbreviation", "")
                raw_status = item.get("status", "")
                if isinstance(raw_status, dict):
                    status = raw_status.get("type") or raw_status.get("description") or "N/A"
                else:
                    status = str(raw_status or "N/A").strip()

                details = item.get("details") or {}
                detail_type = details.get("type", "")
                detail_desc = details.get("detail", "")
                return_date = details.get("returnDate", "")
                short_note = (item.get("shortComment") or "").strip()

                reason_parts = [p for p in [detail_type, detail_desc] if p]
                reason = " - ".join(reason_parts)
                if not reason and short_note:
                    reason = short_note[:60] + ("..." if len(short_note) > 60 else "")

                parsed_list.append({
                    "player": player,
                    "position": pos,
                    "status": status,
                    "reason": reason,
                    "return_date": return_date,
                    "priority": status_priority.get(status, 4),
                })

            parsed_list.sort(key=lambda x: (x["priority"], x["player"]))
            injuries_map[tid] = parsed_list
    except Exception as e:
        print(f"警告：抓取傷兵名單時發生錯誤 ({e})，將略過傷兵欄位繼續執行。")
    return injuries_map


def format_injuries_summary(inj_list, max_items=6):
    if not inj_list:
        return "無傷兵通報"
    shown = inj_list[:max_items]
    parts = []
    for item in shown:
        pos_str = f"({item['position']})" if item["position"] else ""
        reason_str = f"：{item['reason']}" if item["reason"] else ""
        parts.append(f"{item['player']}{pos_str} [{item['status']}]{reason_str}")
    if len(inj_list) > max_items:
        parts.append(f"另 {len(inj_list) - max_items} 名傷兵")
    return "；".join(parts)


def fetch_nba_news(limit=25):
    news_url = f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/news?limit={limit}"
    try:
        resp = requests.get(news_url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        data = resp.json()

        news_list = []
        for item in data.get("articles", [])[:limit]:
            link = item.get("links", {}).get("web", {}).get("href", "")
            cat_team_ids = []
            for cat in item.get("categories", []):
                if cat.get("type") == "team":
                    ctid = str(cat.get("teamId") or (cat.get("team") or {}).get("id") or "").strip()
                    if ctid:
                        cat_team_ids.append(ctid)
            news_list.append({
                "title": item.get("headline", "").strip(),
                "link": link,
                "published": item.get("published", "").strip(),
                "description": item.get("description", "").strip(),
                "team_ids": cat_team_ids,
            })
        return news_list
    except Exception as e:
        print(f"警告：抓取新聞時發生錯誤 ({e})，將略過新聞繼續存檔。")
        return []


def build_team_keywords(team_info, fallback_name=""):
    keywords = set()
    disp = (team_info.get("name") or fallback_name).strip().lower()
    short = team_info.get("short_name", "").strip().lower()
    if disp:
        keywords.add(disp)
    if short:
        keywords.add(short)
        for alias in TEAM_ALIASES.get(short, []):
            keywords.add(alias.lower())
    return keywords


def match_news_for_game(away_id, away_info, away_name, home_id, home_info, home_name, news_list, max_items=3):
    target_ids = {str(away_id), str(home_id)}
    keywords = build_team_keywords(away_info, away_name) | build_team_keywords(home_info, home_name)

    matched = []
    for n in news_list:
        title = n.get("title", "")
        link = n.get("link", "")
        lower_title = title.lower()
        if "game highlights" in lower_title or "/preview?gameid=" in link.lower():
            continue

        is_hit = any(tid in target_ids for tid in n.get("team_ids", []))
        if not is_hit:
            haystack = f"{title} {n.get('description', '')}".lower()
            for kw in keywords:
                if re.search(r"\b" + re.escape(kw) + r"\b", haystack):
                    is_hit = True
                    break
        if is_hit:
            matched.append({"title": title, "link": link})
        if len(matched) >= max_items:
            break
    return matched


def analyze_matchup(
    away_id, away_name, away_info, away_rest_label, away_rest_adj,
    home_id, home_name, home_info, home_rest_label, home_rest_adj,
):
    a_win = away_info.get("win_pct_num", 0.5)
    h_win = home_info.get("win_pct_num", 0.5)

    a_l10 = away_info.get("last_10_win_pct_num", 0.5)
    h_l10 = home_info.get("last_10_win_pct_num", 0.5)

    a_net = away_info.get("net_ppg", 0.0)
    h_net = home_info.get("net_ppg", 0.0)
    a_net_norm = clamp((a_net + 12.0) / 24.0, 0.0, 1.0)
    h_net_norm = clamp((h_net + 12.0) / 24.0, 0.0, 1.0)

    a_road_num = away_info.get("road_win_pct_num", 0.5)
    h_home_num = home_info.get("home_win_pct_num", 0.5)

    a_streak_str = away_info.get("streak", "N/A")
    h_streak_str = home_info.get("streak", "N/A")
    a_streak_score = parse_streak_score(a_streak_str)
    h_streak_score = parse_streak_score(h_streak_str)

    home_court_bonus = 2.0

    away_rating = round(
        (a_win * 30)
        + (a_l10 * 30)
        + (a_net_norm * 15)
        + (a_road_num * 15)
        + ((0.5 + a_streak_score) * 10)
        + away_rest_adj,
        1,
    )
    home_rating = round(
        (h_win * 30)
        + (h_l10 * 30)
        + (h_net_norm * 15)
        + (h_home_num * 15)
        + ((0.5 + h_streak_score) * 10)
        + home_court_bonus
        + home_rest_adj,
        1,
    )

    diff = round(home_rating - away_rating, 1)
    abs_diff = round(abs(diff), 1)

    if abs_diff >= 8.0:
        confidence = "大幅優勢"
    elif abs_diff >= 3.5:
        confidence = "小幅優勢"
    else:
        confidence = "五五波"

    if diff > 0:
        favored_id = str(home_id)
        favored = home_name
        result_text = f"看好主隊【{home_name}】（{confidence}，評分差 +{diff}）"
    elif diff < 0:
        favored_id = str(away_id)
        favored = away_name
        result_text = f"看好客隊【{away_name}】（{confidence}，評分差 +{abs_diff}）"
    else:
        favored_id = "TIE"
        favored = "平手"
        result_text = "兩隊數據完全接近（五五波）"

    points = []
    if h_win > a_win + 0.05:
        points.append(f"整體戰績{home_name}佔優({home_info.get('win_pct','N/A')} vs {away_info.get('win_pct','N/A')})")
    elif a_win > h_win + 0.05:
        points.append(f"整體戰績{away_name}佔優({away_info.get('win_pct','N/A')} vs {home_info.get('win_pct','N/A')})")

    if h_l10 > a_l10 + 0.1:
        points.append(f"近況{home_name}更佳(近10場 {home_info.get('last_10','N/A')} vs {away_info.get('last_10','N/A')})")
    elif a_l10 > h_l10 + 0.1:
        points.append(f"近況{away_name}更佳(近10場 {away_info.get('last_10','N/A')} vs {home_info.get('last_10','N/A')})")

    if h_net - a_net >= 2.5:
        points.append(f"淨勝分{home_name}明顯領先({h_net:+.1f} vs {a_net:+.1f})")
    elif a_net - h_net >= 2.5:
        points.append(f"淨勝分{away_name}明顯領先({a_net:+.1f} vs {h_net:+.1f})")

    if h_home_num >= 0.6 and a_road_num <= 0.45:
        points.append(f"主客場差距明顯({home_name}主場 {home_info.get('home','N/A')}、{away_name}客場 {away_info.get('road','N/A')})")
    elif a_road_num >= 0.6 and h_home_num <= 0.45:
        points.append(f"客隊踢館能力強({away_name}客場 {away_info.get('road','N/A')}、{home_name}主場 {home_info.get('home','N/A')})")

    if away_rest_adj < 0:
        points.append(f"{away_name}體力吃虧（{away_rest_label}，{away_rest_adj:+.1f}）")
    if home_rest_adj < 0:
        points.append(f"{home_name}體力吃虧（{home_rest_label}，{home_rest_adj:+.1f}）")

    if not points:
        points.append("雙方整體戰力與近期狀態接近，關鍵在於傷兵出賽與臨場手感")

    points.append(f"含主場保底 +{home_court_bonus:.1f}")

    return {
        "away_rating": away_rating,
        "home_rating": home_rating,
        "rating_diff": diff,
        "favored_id": favored_id,
        "favored_team": favored,
        "confidence": confidence,
        "key_comparison": "；".join(points),
        "analysis_result": result_text,
    }


def fetch_upcoming_games(
    events, teams_by_id, played_yesterday_ids, played_two_days_ago_ids, injuries_map, news_list
):
    games = []
    for event in events:
        game_id = str(event.get("id", "")).strip()
        comp = (event.get("competitions") or [{}])[0]
        competitors = comp.get("competitors", [])
        if len(competitors) < 2:
            continue

        home = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
        away = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])

        home_team_obj = home.get("team", {})
        away_team_obj = away.get("team", {})
        home_id = str(home_team_obj.get("id", "")).strip()
        away_id = str(away_team_obj.get("id", "")).strip()
        home_name = home_team_obj.get("displayName", "")
        away_name = away_team_obj.get("displayName", "")

        home_info = teams_by_id.get(home_id)
        away_info = teams_by_id.get(away_id)
        if home_info is None:
            print(f"警告：在戰績榜中找不到主隊 team_id={home_id} ({home_name})，暫以預設值 0.5 計算。")
            home_info = {}
        if away_info is None:
            print(f"警告：在戰績榜中找不到客隊 team_id={away_id} ({away_name})，暫以預設值 0.5 計算。")
            away_info = {}

        away_rest_label, away_rest_adj = get_rest_info(
            away_id, False, played_yesterday_ids, played_two_days_ago_ids
        )
        home_rest_label, home_rest_adj = get_rest_info(
            home_id, True, played_yesterday_ids, played_two_days_ago_ids
        )

        game_time_tw = event.get("date", "")
        try:
            dt_utc = datetime.fromisoformat(game_time_tw.replace("Z", "+00:00"))
            game_time_tw = dt_utc.astimezone(TW_TZ).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            pass

        status_type = event.get("status", {}).get("type", {})
        status_state = status_type.get("state", "pre")
        status_desc = status_type.get("shortDetail", "")

        analysis = analyze_matchup(
            away_id, away_name, away_info, away_rest_label, away_rest_adj,
            home_id, home_name, home_info, home_rest_label, home_rest_adj,
        )

        away_inj = injuries_map.get(away_id, [])
        home_inj = injuries_map.get(home_id, [])
        related_news = match_news_for_game(
            away_id, away_info, away_name, home_id, home_info, home_name, news_list
        )

        games.append({
            "game_id": game_id,
            "date_tw": game_time_tw,
            "matchup": f"{away_name} @ {home_name}",
            "away_id": away_id,
            "away_team": away_name,
            "away_record": away_info.get("record", "N/A"),
            "away_win_pct": away_info.get("win_pct", "N/A"),
            "away_last10": away_info.get("last_10", "N/A"),
            "away_last10_pct": away_info.get("last_10_win_pct", "N/A"),
            "away_streak": away_info.get("streak", "N/A"),
            "away_road": away_info.get("road", "N/A"),
            "away_road_pct": away_info.get("road_win_pct", "N/A"),
            "away_avg_pf": away_info.get("avg_pf"),
            "away_avg_pa": away_info.get("avg_pa"),
            "away_net_ppg": away_info.get("net_ppg", 0.0),
            "away_rest": away_rest_label,
            "away_rest_adj": away_rest_adj,
            "away_rating": analysis["away_rating"],
            "away_injuries": format_injuries_summary(away_inj),
            "home_id": home_id,
            "home_team": home_name,
            "home_record": home_info.get("record", "N/A"),
            "home_win_pct": home_info.get("win_pct", "N/A"),
            "home_last10": home_info.get("last_10", "N/A"),
            "home_last10_pct": home_info.get("last_10_win_pct", "N/A"),
            "home_streak": home_info.get("streak", "N/A"),
            "home_home": home_info.get("home", "N/A"),
            "home_home_pct": home_info.get("home_win_pct", "N/A"),
            "home_avg_pf": home_info.get("avg_pf"),
            "home_avg_pa": home_info.get("avg_pa"),
            "home_net_ppg": home_info.get("net_ppg", 0.0),
            "home_rest": home_rest_label,
            "home_rest_adj": home_rest_adj,
            "home_rating": analysis["home_rating"],
            "home_injuries": format_injuries_summary(home_inj),
            "rating_diff": analysis["rating_diff"],
            "favored_id": analysis["favored_id"],
            "favored_team": analysis["favored_team"],
            "confidence": analysis["confidence"],
            "key_comparison": analysis["key_comparison"],
            "analysis_result": analysis["analysis_result"],
            "related_news": related_news,
            "status_state": status_state,
            "status": status_desc,
        })
    return games


def load_history():
    if not os.path.exists(HISTORY_PATH):
        return {}
    rows = {}
    with open(HISTORY_PATH, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            gid = str(row.get("game_id", "")).strip()
            if gid:
                rows[gid] = {k: row.get(k, "") for k in HISTORY_FIELDS}
    return rows


def save_history(history_map):
    ordered = sorted(
        history_map.values(),
        key=lambda r: (r.get("target_date_us", ""), r.get("date_tw", ""), r.get("game_id", "")),
        reverse=True,
    )
    with open(HISTORY_PATH, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=HISTORY_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(ordered)


def update_predictions_history(games, target_date_str, preloaded_results):
    history = load_history()
    completed_lookup = dict(preloaded_results)

    pending_dates = sorted({
        r.get("target_date_us", "")
        for r in history.values()
        if not r.get("actual_winner_id")
        and r.get("target_date_us", "")
        and r.get("target_date_us", "") < target_date_str
        and r.get("target_date_us", "") not in {YESTERDAY_DATE_STR, TWO_DAYS_AGO_STR}
    })[:5]
    for d_str in pending_dates:
        ev = fetch_scoreboard_raw(d_str)
        completed_lookup.update(parse_completed_results(ev))

    newly_graded = []
    for gid, row in history.items():
        if row.get("actual_winner_id"):
            continue
        res = completed_lookup.get(gid)
        if not res:
            continue
        row["status"] = res["status"]
        row["away_score"] = res["away_score"]
        row["home_score"] = res["home_score"]
        row["actual_winner_id"] = res["actual_winner_id"]
        row["actual_winner"] = res["actual_winner"]
        if row.get("favored_id") == "TIE":
            row["is_correct"] = ""
        else:
            row["is_correct"] = "1" if res["actual_winner_id"] == row.get("favored_id") else "0"
        newly_graded.append(row)

    for g in games:
        gid = g["game_id"]
        if not gid:
            continue
        if g["status_state"] != "pre":
            continue
        if gid in history and history[gid].get("actual_winner_id"):
            continue
        history[gid] = {
            "game_id": gid,
            "target_date_us": target_date_str,
            "date_tw": g["date_tw"],
            "matchup": g["matchup"],
            "away_id": g["away_id"],
            "away_team": g["away_team"],
            "home_id": g["home_id"],
            "home_team": g["home_team"],
            "away_rating": g["away_rating"],
            "home_rating": g["home_rating"],
            "rating_diff": g["rating_diff"],
            "favored_id": g["favored_id"],
            "favored_team": g["favored_team"],
            "confidence": g["confidence"],
            "model_version": MODEL_VERSION,
            "predicted_at_tw": NOW_STR,
            "status": g["status"],
            "away_score": "",
            "home_score": "",
            "actual_winner_id": "",
            "actual_winner": "",
            "is_correct": "",
        }

    save_history(history)

    graded = [r for r in history.values() if r.get("is_correct") in ("0", "1")]
    total = len(graded)
    wins = sum(1 for r in graded if r["is_correct"] == "1")
    by_conf = {}
    for conf in ["大幅優勢", "小幅優勢", "五五波"]:
        subset = [r for r in graded if r.get("confidence") == conf]
        s_total = len(subset)
        s_wins = sum(1 for r in subset if r["is_correct"] == "1")
        by_conf[conf] = {
            "total": s_total,
            "correct": s_wins,
            "accuracy_pct": round(s_wins / s_total * 100, 1) if s_total > 0 else None,
        }

    recent_graded = sorted(
        [r for r in graded if r.get("target_date_us") == YESTERDAY_DATE_STR],
        key=lambda r: r.get("date_tw", ""),
    )

    return {
        "total_graded": total,
        "correct": wins,
        "accuracy_pct": round(wins / total * 100, 1) if total > 0 else None,
        "by_confidence": by_conf,
        "yesterday_results": recent_graded,
        "newly_graded_count": len(newly_graded),
    }


def fmt_ppg_pair(avg_pf, avg_pa, net_ppg):
    net_str = f"{net_ppg:+.1f}"
    if avg_pf is not None and avg_pa is not None:
        return f"{net_str}（得 {avg_pf:.1f} / 失 {avg_pa:.1f}）"
    return net_str


def save_markdown_report(games, date_str, backtest_summary):
    lines = [
        f"# NBA 賽前重點分析報告（美東賽程日期：{date_str}）",
        f"> 更新時間（台灣）：{NOW_STR} ｜ 模型版本：{MODEL_VERSION}",
        "> 評分公式：整體勝率 30% + 近10場 30% + 場均淨勝分 15% + 主客場勝率 15% + 連勝敗氣勢 10% + 主場保底 +2.0 + 疲勞修正（主場B2B -3.0 / 客場B2B -4.0 / 連3戰 -5.0）",
        "",
        "## 一、今日對戰分析",
    ]
    if not games:
        lines.extend(["", "目前此日期沒有排定比賽。", ""])
    else:
        for i, g in enumerate(games, 1):
            lines.extend([
                "",
                f"### {i}. {g['matchup']}",
                f"- **開打時間（台灣）**：{g['date_tw']}（{g['status']}）",
                f"- **數據評分**：客隊 {g['away_rating']} vs 主隊 {g['home_rating']}",
                f"- **分析結果**：**{g['analysis_result']}**",
                "",
                "| 項目 | 客：" + g["away_team"] + " | 主：" + g["home_team"] + " |",
                "| --- | --- | --- |",
                f"| 整體戰績 | {g['away_record']} ({g['away_win_pct']}) | {g['home_record']} ({g['home_win_pct']}) |",
                f"| 近 10 場 | {g['away_last10']} ({g['away_last10_pct']}) | {g['home_last10']} ({g['home_last10_pct']}) |",
                f"| 主 / 客場 | 客 {g['away_road']} ({g['away_road_pct']}) | 主 {g['home_home']} ({g['home_home_pct']}) |",
                f"| 場均淨勝分 | {fmt_ppg_pair(g['away_avg_pf'], g['away_avg_pa'], g['away_net_ppg'])} | {fmt_ppg_pair(g['home_avg_pf'], g['home_avg_pa'], g['home_net_ppg'])} |",
                f"| 連勝敗 / 體能 | {g['away_streak']} ｜ {g['away_rest']} | {g['home_streak']} ｜ {g['home_rest']} |",
                "",
                f"- **重點比較**：{g['key_comparison']}",
                "- **傷兵名單**：",
                f"  - {g['away_team']}：{g['away_injuries']}",
                f"  - {g['home_team']}：{g['home_injuries']}",
            ])
            if g["related_news"]:
                lines.append("- **相關新聞**：")
                for n in g["related_news"]:
                    if n["link"]:
                        lines.append(f"  - [{n['title']}]({n['link']})")
                    else:
                        lines.append(f"  - {n['title']}")
            lines.append("")

    lines.extend(["## 二、模型歷史回測統計"])
    total = backtest_summary["total_graded"]
    if total == 0:
        lines.append("- 目前尚無已完成對獎的歷史場次（明天起自動累積並計算命中率）。")
    else:
        acc = backtest_summary["accuracy_pct"]
        lines.append(f"- **累積命中率**：{backtest_summary['correct']} / {total} 場（**{acc:.1f}%**）")
        conf_parts = []
        for conf_name in ["大幅優勢", "小幅優勢", "五五波"]:
            info = backtest_summary["by_confidence"][conf_name]
            if info["total"] > 0:
                conf_parts.append(f"{conf_name} {info['correct']}/{info['total']} ({info['accuracy_pct']:.1f}%)")
            else:
                conf_parts.append(f"{conf_name} 0/0")
        lines.append("- **分級表現**：" + " ｜ ".join(conf_parts))
        if backtest_summary["yesterday_results"]:
            lines.append("- **昨日預測對獎**：")
            for r in backtest_summary["yesterday_results"]:
                mark = "命中" if r["is_correct"] == "1" else "未中"
                lines.append(
                    f"  - [{mark}] {r['matchup']}（比分 {r['away_score']}-{r['home_score']}）｜ "
                    f"預測：{r['favored_team']}（{r['confidence']}）"
                )

    with open("data/nba_analysis.md", "w", encoding="utf-8") as f:
        f.write("\n".join(lines).rstrip() + "\n")


def main():
    os.makedirs("data", exist_ok=True)

    print(f"美東基準日期：{TARGET_DATE_STR}（前一日：{YESTERDAY_DATE_STR}，前二日：{TWO_DAYS_AGO_STR}）")
    print("正在抓取 NBA 30 隊戰績與淨勝分...")
    teams = fetch_teams_standings()
    teams_by_id = {t["id"]: t for t in teams if t["id"]}

    print("正在抓取近三日賽程（供 B2B 偵測與昨日預測回測）...")
    today_events = fetch_scoreboard_raw(TARGET_DATE_STR)
    yesterday_events = fetch_scoreboard_raw(YESTERDAY_DATE_STR)
    two_days_ago_events = fetch_scoreboard_raw(TWO_DAYS_AGO_STR)

    played_yesterday_ids = extract_team_ids_from_events(yesterday_events)
    played_two_days_ago_ids = extract_team_ids_from_events(two_days_ago_events)

    preloaded_results = {}
    preloaded_results.update(parse_completed_results(yesterday_events))
    preloaded_results.update(parse_completed_results(two_days_ago_events))

    print("正在抓取 ESPN 傷兵名單...")
    injuries_map = fetch_injuries()

    print("正在抓取 NBA 最新新聞並準備歸類...")
    news = fetch_nba_news(limit=25)

    print(f"正在執行賽程分析（dates={TARGET_DATE_STR}）...")
    games = fetch_upcoming_games(
        today_events, teams_by_id,
        played_yesterday_ids, played_two_days_ago_ids,
        injuries_map, news,
    )

    print("正在更新歷史預測紀錄與計算回測命中率...")
    backtest_summary = update_predictions_history(games, TARGET_DATE_STR, preloaded_results)

    output_json = {
        "updated_at_tw": NOW_STR,
        "target_date_us": TARGET_DATE_STR,
        "model_version": MODEL_VERSION,
        "team_count": len(teams),
        "games_count": len(games),
        "backtest_summary": backtest_summary,
        "games": games,
        "teams": teams,
        "latest_news": news,
    }
    with open("data/nba_latest.json", "w", encoding="utf-8") as f:
        json.dump(output_json, f, ensure_ascii=False, indent=2)

    csv_fields = [
        "id", "conference", "name", "abbreviation", "wins", "losses",
        "win_pct", "last_10", "last_10_win_pct", "streak",
        "home", "home_win_pct", "road", "road_win_pct",
        "avg_pf", "avg_pa", "net_ppg", "updated_at",
    ]
    with open("data/nba_teams.csv", "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=csv_fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(teams)

    game_fields = [
        "game_id", "date_tw", "matchup", "away_rating", "home_rating", "rating_diff",
        "favored_team", "confidence", "key_comparison", "analysis_result",
        "away_record", "away_win_pct", "away_last10", "away_last10_pct",
        "away_streak", "away_road", "away_net_ppg", "away_rest", "away_injuries",
        "home_record", "home_win_pct", "home_last10", "home_last10_pct",
        "home_streak", "home_home", "home_net_ppg", "home_rest", "home_injuries",
        "status",
    ]
    with open("data/nba_today_games.csv", "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=game_fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(games)

    save_markdown_report(games, TARGET_DATE_STR, backtest_summary)

    print(
        f"完成！共更新 {len(teams)} 隊、{len(games)} 場賽事分析、"
        f"{len(news)} 則新聞；本次新增回測對獎 {backtest_summary['newly_graded_count']} 場。"
    )


if __name__ == "__main__":
    main()
