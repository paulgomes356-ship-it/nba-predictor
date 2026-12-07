import gspread
from google.oauth2.service_account import Credentials
from gspread_dataframe import set_with_dataframe, get_as_dataframe
import requests
import io
from datetime import date, timedelta
import pandas as pd
import time
import unicodedata
import smtplib
import ssl
import json
from email.message import EmailMessage
from bs4 import BeautifulSoup


def get_nba_daily_slate():
    print("Starting NBA Slate Updater...")

    API_KEY = "ca9280fb-7eb0-48e3-a33f-7b13192013df"
    url = "https://api.balldontlie.io/v1/games"
    headers = {"Authorization": API_KEY}
    today = date.today()

    # ---------------------------------------------------------
    # 3B. BUILD NIGHTLY NEWS ITEMS
    # ---------------------------------------------------------
    print("Building Nightly News...")
    nightly_news_rows = []
    yesterday = today - timedelta(days=1)
    yesterday_str = yesterday.isoformat()

    bball_headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    }

    # A) One-possession games from yesterday (decided by 1 to 3 points)
    yesterday_games = []
    try:
        y_resp = requests.get(
            url,
            headers=headers,
            params={"dates[]": [yesterday_str], "per_page": 100},
            timeout=15
        )
        yesterday_games = y_resp.json().get("data", [])
    except Exception as e:
        print(f"Yesterday games fetch warning: {e}")

    for g in yesterday_games:
        home_full = g["home_team"]["full_name"]
        away_full = g["visitor_team"]["full_name"]
        home_pts = g.get("home_team_score")
        away_pts = g.get("visitor_team_score")

        if home_pts is not None and away_pts is not None and (home_pts > 0 or away_pts > 0):
            margin = abs(int(home_pts) - int(away_pts))
            if 0 < margin <= 3:
                home_won = int(home_pts) > int(away_pts)
                winner = home_full if home_won else away_full
                loser = away_full if home_won else home_full
                nightly_news_rows.append({
                    "Category": "One-Possession Game",
                    "Headline": f"{winner} edge {loser} by {margin}",
                    "Details": f"Final ({yesterday_str}): {away_full} {away_pts}, {home_full} {home_pts}"
                })

    # B) Active 7+ game winning streaks (refreshes automatically as streak grows)
    streak_dates = [(today - timedelta(days=i)).isoformat() for i in range(1, 26)]
    streak_games = []
    try:
        streak_resp = requests.get(url, headers=headers, params={"dates[]": streak_dates, "per_page": 100}, timeout=15)
        streak_games = streak_resp.json().get("data", [])
    except Exception as e:
        print(f"Streak games fetch warning: {e}")

    team_results_chronological = {}
    seen_game_ids = set()
    for g in streak_games:
        gid = g.get("id")
        if gid in seen_game_ids:
            continue
        seen_game_ids.add(gid)

        g_date = str(g.get("date", ""))[:10]
        home_full = g["home_team"]["full_name"]
        away_full = g["visitor_team"]["full_name"]
        home_pts = g.get("home_team_score")
        away_pts = g.get("visitor_team_score")

        if home_pts is not None and away_pts is not None and (home_pts > 0 or away_pts > 0):
            team_results_chronological.setdefault(home_full, []).append((g_date, int(home_pts) > int(away_pts)))
            team_results_chronological.setdefault(away_full, []).append((g_date, int(away_pts) > int(home_pts)))

    for team_name, games_list in team_results_chronological.items():
        sorted_list = sorted(games_list, key=lambda x: x[0], reverse=True)
        active_streak = 0
        for _, won in sorted_list:
            if won:
                active_streak += 1
            else:
                break
        if active_streak >= 7:
            nightly_news_rows.append({
                "Category": "Win Streak",
                "Headline": f"{active_streak}-Game Win Streak: {team_name}",
                "Details": f"Current consecutive wins through {sorted_list[0][0]}"
            })

    # C) Player milestones from yesterday's box scores (35+ pts, triple-doubles, +10 PPG over average)
    box_links = []
    season_ppg_map = {}

    try:
        per_game_html = requests.get(
            "https://www.basketball-reference.com/leagues/NBA_2027_per_game.html",
            headers=bball_headers,
            timeout=15
        ).text
        per_game_clean = per_game_html.replace("<!--", "").replace("-->", "")
        pg_df = pd.read_html(io.StringIO(per_game_clean))[0]
        if isinstance(pg_df.columns, pd.MultiIndex):
            pg_df.columns = [str(c[-1]).strip() for c in pg_df.columns]
        pg_df = pg_df[pg_df["Player"] != "Player"].drop_duplicates(subset=["Player"])
        pg_df["PTS_avg"] = pd.to_numeric(pg_df["PTS"], errors="coerce")
        season_ppg_map = {
            str(r["Player"]).strip().lower(): float(r["PTS_avg"])
            for _, r in pg_df.iterrows()
            if pd.notna(r["PTS_avg"])
        }
    except Exception as e:
        print(f"Season PPG fetch warning (continuing with 35+ pts & triple-doubles): {e}")

    try:
        box_index_url = (
            f"https://www.basketball-reference.com/boxscores/"
            f"?month={yesterday.month}&day={yesterday.day}&year={yesterday.year}"
        )
        box_index_html = requests.get(box_index_url, headers=bball_headers, timeout=15).text
        soup = BeautifulSoup(box_index_html, "html.parser")
        box_links = sorted({
            "https://www.basketball-reference.com" + a["href"]
            for a in soup.find_all("a", href=True)
            if a["href"].startswith("/boxscores/202") and a["href"].endswith(".html")
        })

        for box_url in box_links:
            try:
                box_html = requests.get(box_url, headers=bball_headers, timeout=15).text
                box_clean = box_html.replace("<!--", "").replace("-->", "")
                tables = pd.read_html(io.StringIO(box_clean))
                for tbl in tables:
                    if isinstance(tbl.columns, pd.MultiIndex):
                        tbl.columns = [str(c[-1]).strip() for c in tbl.columns]
                    else:
                        tbl.columns = [str(c).strip() for c in tbl.columns]

                    cols = list(tbl.columns)
                    # Basic box score tables have MP, PTS, TRB, AST (while advanced tables do not have PTS)
                    if "Player" in cols and "PTS" in cols and "TRB" in cols and "AST" in cols:
                        player_rows = tbl[
                            ~tbl["Player"].astype(str).str.contains("Reserves|Team Totals|Player", case=False,
                                                                    na=False)]
                        for _, prow in player_rows.iterrows():
                            p_name = str(prow["Player"]).strip()
                            pts = pd.to_numeric(prow.get("PTS"), errors="coerce")
                            reb = pd.to_numeric(prow.get("TRB"), errors="coerce")
                            ast = pd.to_numeric(prow.get("AST"), errors="coerce")

                            if pd.isna(pts):
                                continue
                            pts, reb, ast = int(pts), int(reb or 0), int(ast or 0)

                            if pts >= 35:
                                nightly_news_rows.append({
                                    "Category": "35+ Point Game",
                                    "Headline": f"{p_name}: {pts} PTS",
                                    "Details": f"{pts} PTS, {reb} REB, {ast} AST on {yesterday_str}"
                                })

                            if pts >= 10 and reb >= 10 and ast >= 10:
                                nightly_news_rows.append({
                                    "Category": "Triple-Double",
                                    "Headline": f"Triple-Double: {p_name}",
                                    "Details": f"{pts} PTS, {reb} REB, {ast} AST on {yesterday_str}"
                                })

                            avg_pts = season_ppg_map.get(p_name.lower())
                            if avg_pts is not None and (pts - avg_pts) >= 10:
                                diff = round(pts - avg_pts, 1)
                                nightly_news_rows.append({
                                    "Category": "+10 Above PPG",
                                    "Headline": f"{p_name} (+{diff} over PPG)",
                                    "Details": f"Scored {pts} PTS vs {avg_pts:.1f} season PPG on {yesterday_str}"
                                })
                time.sleep(1.5)
            except Exception as inner_e:
                print(f"Skipping box score {box_url}: {inner_e}")
    except Exception as e:
        print(f"Box score loop warning: {e}")

    print(
        f"Yesterday games found: {len(yesterday_games)} | Box links: {len(box_links)} | News rows: {len(nightly_news_rows)}")

    df_nightly_news = pd.DataFrame(
        nightly_news_rows,
        columns=["Category", "Headline", "Details"]
    )

    # ---------------------------------------------------------
    # 1. FETCH PAST 8 DAYS OF GAMES (FOR REST & HEAT CALCULATION)
    # ---------------------------------------------------------
    print("Calculating team rest days and heat metrics...")

    past_dates = [(today - timedelta(days=i)).isoformat() for i in range(0, 8)]

    try:
        past_response = requests.get(url, headers=headers, params={"dates[]": past_dates, "per_page": 100}, timeout=15)
        past_games = past_response.json().get('data', [])

        last_played = {}
        team_last_games = {}

        if past_games:
            past_df = pd.DataFrame(past_games)
            past_df['date'] = pd.to_datetime(past_df['date']).dt.date

            for _, row in past_df.iterrows():
                game_date = row['date']
                home = row['home_team']['name']
                visitor = row['visitor_team']['name']
                home_score = row['home_team_score']
                visitor_score = row['visitor_team_score']

                if home_score > 0 or visitor_score > 0:
                    if home not in last_played or game_date > last_played[home]:
                        last_played[home] = game_date
                    if visitor not in last_played or game_date > last_played[visitor]:
                        last_played[visitor] = game_date

                    if home not in team_last_games: team_last_games[home] = []
                    if visitor not in team_last_games: team_last_games[visitor] = []

                    if home_score > visitor_score:
                        team_last_games[home].append({'date': game_date, 'won': True})
                        team_last_games[visitor].append({'date': game_date, 'won': False})
                    elif visitor_score > home_score:
                        team_last_games[home].append({'date': game_date, 'won': False})
                        team_last_games[visitor].append({'date': game_date, 'won': True})

    except Exception as e:
        print(f"Could not fetch past games: {e}")
        last_played = {}
        team_last_games = {}

    def get_rest_days(nickname):
        if nickname in last_played:
            return (today - last_played[nickname]).days
        return 7

    def get_heat_stats(nickname):
        if nickname not in team_last_games:
            return 0, "❄️"
        sorted_games = sorted(team_last_games[nickname], key=lambda x: x['date'], reverse=True)
        last_3 = sorted_games[:3]
        wins = sum(1 for g in last_3 if g['won'])

        if wins == 3:
            return 3, "🔥🔥🔥"
        elif wins == 2:
            return 2, "🔥🔥"
        elif wins == 1:
            return 1, ""
        else:
            return 0, "❄️"

    # ---------------------------------------------------------
    # 2. FETCH INJURIES & CALCULATE IMPACT SCORES
    # ---------------------------------------------------------
    print("Cross-referencing injuries with Top 100 players...")

    espn_top_100 = ["Nikola Jokić", "Victor Wembanyama", "Shai Gilgeous-Alexander", "Luka Dončić",
                    "Giannis Antetokounmpo", "Jalen Brunson", "Anthony Edwards", "Cade Cunningham", "Jayson Tatum",
                    "Donovan Mitchell", "Stephen Curry", "Kevin Durant", "Devin Booker", "Joel Embiid", "Jaylen Brown",
                    "Tyrese Haliburton", "De'Aaron Fox", "LeBron James", "Damian Lillard", "Kawhi Leonard",
                    "Jamal Murray", "Jimmy Butler", "Cooper Flagg", "Bam Adebayo", "Paul George", "Kyrie Irving",
                    "Deni Avdija", "Zion Williamson", "Domantas Sabonis", "Karl-Anthony Towns", "Tyrese Maxey",
                    "Evan Mobley", "Jalen Duren", "Scottie Barnes", "LaMelo Ball", "Paolo Banchero", "Austin Reaves",
                    "Stephon Castle", "Pascal Siakam", "Anthony Davis", "Jalen Williams", "Brandon Ingram",
                    "Rudy Gobert", "Trae Young", "DeMar DeRozan", "Brandon Miller", "Derrick White",
                    "Kristaps Porzingis", "Bradley Beal", "CJ McCollum", "Julius Randle", "Mikal Bridges",
                    "Desmond Bane", "Jaren Jackson Jr.", "Darius Garland", "Fred VanVleet", "Chet Holmgren",
                    "Alperen Şengün", "Zach LaVine", "Tyler Herro", "Aaron Gordon", "Myles Turner", "OG Anunoby",
                    "Khris Middleton", "Jerami Grant", "Marcus Smart", "Deandre Ayton", "Jarrett Allen", "Kyle Kuzma",
                    "Jordan Poole", "Draymond Green", "Andrew Wiggins", "Brook Lopez", "Jrue Holiday", "Cam Thomas",
                    "Nic Claxton", "Josh Giddey", "Franz Wagner", "Anfernee Simons", "Jalen Green", "Klay Thompson",
                    "D'Angelo Russell", "Michael Porter Jr.", "Collin Sexton", "Tobias Harris", "Bojan Bogdanovic",
                    "Buddy Hield", "Norman Powell", "Malik Monk", "Immanuel Quickley", "Jonas Valanciunas",
                    "Bobby Portis", "Malcolm Brogdon", "Spencer Dinwiddie", "Clint Capela", "Harrison Barnes",
                    "Caleb Wilson", "Jalen Suggs", "RJ Barrett", "Luguentz Dort"]

    def get_star_tier_impact(rank_index):
        if rank_index < 10:  # Top 10 (MVP-caliber)
            return 60
        elif rank_index < 35:  # 11–35 (All-Stars)
            return 35
        elif rank_index < 70:  # 36–70 (High-level starters)
            return 20
        else:  # 71–100 (Key role players)
            return 10

    star_impact_map = {player: get_star_tier_impact(i) for i, player in enumerate(espn_top_100)}

    try:
        injury_html = requests.get("https://www.basketball-reference.com/friv/injuries.fcgi").text
        injuries_df = pd.read_html(io.StringIO(injury_html))[0]

        team_injury_names = {}
        team_injury_impacts = {}

        manually_active = ["Luka Dončić"]

        for _, row in injuries_df.iterrows():
            player_text = str(row['Player'])
            team = str(row['Team'])

            if any(active_player in player_text for active_player in manually_active):
                continue

            description = str(row.get('Description', '')).lower()
            if 'probable' in description or 'available' in description or 'active' in description:
                continue

            for star, impact in star_impact_map.items():
                if star in player_text:
                    if team not in team_injury_names:
                        team_injury_names[team] = []
                        team_injury_impacts[team] = 0
                    team_injury_names[team].append(star)
                    team_injury_impacts[team] += impact

        injured_stars_by_team = {team: ", ".join(stars) for team, stars in team_injury_names.items()}
        impact_by_team = team_injury_impacts

    except Exception as e:
        print(f"Could not fetch injuries: {e}")
        injured_stars_by_team = {}
        impact_by_team = {}

    def get_injured_stars(full_team_name):
        return injured_stars_by_team.get(full_team_name, "None")

    def get_injury_impact(full_team_name):
        return impact_by_team.get(full_team_name, 0)

    # ---------------------------------------------------------
    # 3. BUILD TODAY'S SLATE & CALCULATE PG-SCORE
    # ---------------------------------------------------------
    print("Fetching today's NBA schedule...")
    try:
        response = requests.get(url, headers=headers, params={"dates[]": today.isoformat()}, timeout=15)
        response.raise_for_status()

        games_data = response.json().get('data', [])
        if not games_data:
            print("No games scheduled for today.")
            return None

        df = pd.DataFrame(games_data)

        df['home_team_name'] = df['home_team'].apply(lambda x: x['full_name'])
        df['visitor_team_name'] = df['visitor_team'].apply(lambda x: x['full_name'])
        df['home_team_nickname'] = df['home_team'].apply(lambda x: x['name'])
        df['visitor_team_nickname'] = df['visitor_team'].apply(lambda x: x['name'])

        df['home_rest_days'] = df['home_team_nickname'].apply(get_rest_days) - 1
        df['visitor_rest_days'] = df['visitor_team_nickname'].apply(get_rest_days) - 1

        df['home_injured_stars'] = df['home_team_name'].apply(get_injured_stars)
        df['visitor_injured_stars'] = df['visitor_team_name'].apply(get_injured_stars)

        df['home_injury_impact'] = df['home_team_name'].apply(get_injury_impact)
        df['visitor_injury_impact'] = df['visitor_team_name'].apply(get_injury_impact)

        standings_html = requests.get("https://www.basketball-reference.com/leagues/NBA_2027_standings.html").text
        tables = pd.read_html(io.StringIO(standings_html))
        standings = pd.concat([
            tables[0][['Eastern Conference', 'W/L%']].rename(columns={'Eastern Conference': 'Team'}),
            tables[1][['Western Conference', 'W/L%']].rename(columns={'Western Conference': 'Team'})
        ])

        def get_win_pct(nickname):
            match = standings[standings['Team'].astype(str).str.contains(nickname, case=False, na=False)]
            if not match.empty:
                return match['W/L%'].values[0]
            return 0.01

        df['home_win_pct'] = pd.to_numeric(df['home_team_nickname'].apply(get_win_pct), errors='coerce').fillna(0.01)
        df['visitor_win_pct'] = pd.to_numeric(df['visitor_team_nickname'].apply(get_win_pct), errors='coerce').fillna(
            0.01)
        df['home_win_pct'] = df['home_win_pct'].replace(0, 0.01)
        df['visitor_win_pct'] = df['visitor_win_pct'].replace(0, 0.01)

        df['home_win_ratio'] = df['home_win_pct'] / df['visitor_win_pct']
        df['visitor_win_ratio'] = df['visitor_win_pct'] / df['home_win_pct']

        df[['home_L3_wins', 'home_heat_emoji']] = df.apply(
            lambda row: pd.Series(get_heat_stats(row['home_team_nickname'])), axis=1)
        df[['visitor_L3_wins', 'visitor_heat_emoji']] = df.apply(
            lambda row: pd.Series(get_heat_stats(row['visitor_team_nickname'])), axis=1)

        # Cap rest bonus at 2 days (0 days = +0, 1 day = +8, 2+ days = +16)
        home_rest_bonus = df['home_rest_days'].clip(lower=0, upper=2) * 8
        visitor_rest_bonus = df['visitor_rest_days'].clip(lower=0, upper=2) * 8

        df['home_pg_score'] = (df['home_win_ratio'] * 100) - df['home_injury_impact'] + home_rest_bonus + 15 + (
                    df['home_L3_wins'] * 10)
        df['visitor_pg_score'] = (df['visitor_win_ratio'] * 100) - df['visitor_injury_impact'] + visitor_rest_bonus + (
                    df['visitor_L3_wins'] * 10)

        df['Game'] = df['home_team_name'] + " vs " + df['visitor_team_name']
        df['Projected Winner'] = df.apply(
            lambda row: row['home_team_name'] if row['home_pg_score'] > row['visitor_pg_score'] else row[
                'visitor_team_name'],
            axis=1
        )

        # ---------------------------------------------------------
        # 4. FINAL CLEANUP & EXPORT TO GOOGLE SHEETS CLOUD
        # ---------------------------------------------------------
        df_raw = df[[
            'date', 'Game', 'Projected Winner',
            'home_team_name', 'visitor_team_name',
            'home_win_pct', 'visitor_win_pct',
            'home_win_ratio', 'visitor_win_ratio',
            'home_rest_days', 'visitor_rest_days',
            'home_injured_stars', 'visitor_injured_stars',
            'home_injury_impact', 'visitor_injury_impact',
            'home_L3_wins', 'visitor_L3_wins',
            'home_heat_emoji', 'visitor_heat_emoji',
            'home_pg_score', 'visitor_pg_score'
        ]]

        scopes = ['https://www.googleapis.com/auth/spreadsheets', 'https://www.googleapis.com/auth/drive']
        credentials_path = '/Users/paulgomes/Downloads/nba-predictor-514717-c995f23c647e.json'
        credentials = Credentials.from_service_account_file(credentials_path, scopes=scopes)
        client = gspread.authorize(credentials)

        sheet_id = '1mbmggxfDbYmZ_siQB5tym2gWTLUlOIhOjB3Vfcegkzo'
        spreadsheet = client.open_by_key(sheet_id)

        # --- 1. OVERWRITE RAW DATA ---
        raw_data_sheet = spreadsheet.worksheet('Raw_Data')
        raw_data_sheet.clear()
        set_with_dataframe(raw_data_sheet, df_raw)
        time.sleep(3)
        print("Raw Data successfully pushed to cloud.")

        # --- 1B. OVERWRITE NIGHTLY NEWS ---
        news_sheet = spreadsheet.worksheet('Nightly_News')
        news_sheet.clear()
        set_with_dataframe(news_sheet, df_nightly_news)
        time.sleep(3)
        print("Nightly News successfully pushed to cloud.")

        # --- BUILD GLOBAL RESULTS DICTIONARY ---
        results_dict = {}
        for game in past_games:
            home_team = game['home_team']['full_name']
            visitor_team = game['visitor_team']['full_name']
            home_pts = int(game.get('home_team_score') or 0)
            away_pts = int(game.get('visitor_team_score') or 0)

            # Lock the result to the specific date!
            game_date_str = str(game['date'])[:10]

            if home_pts > 0 or away_pts > 0:
                matchup = f"{home_team} vs {visitor_team}"
                winner = home_team if home_pts > away_pts else visitor_team
                results_dict[(game_date_str, matchup)] = winner

        # --- 2. GRADE PAST LEDGER GAMES ---
        print("Grading Model Ledger...")
        ledger_sheet = spreadsheet.worksheet('Model_Ledger')
        df_ledger = get_as_dataframe(ledger_sheet, evaluate_formulas=True).dropna(how='all')

        if not df_ledger.empty and 'Actual Winner' in df_ledger.columns:
            updates = []
            for index, row in df_ledger.iterrows():
                if pd.isna(row['Actual Winner']) or str(row['Actual Winner']).strip() == "":
                    game_matchup = str(row['Game']).strip()
                    raw_date = str(row['Date'])

                    try:
                        normalized_date = pd.to_datetime(raw_date).strftime('%Y-%m-%d')
                    except:
                        normalized_date = raw_date[:10]

                    actual_winner = results_dict.get((normalized_date, game_matchup))

                    if actual_winner:
                        if str(actual_winner) in str(row['PG Projected Winner']):
                            correct_status = "TRUE"
                        else:
                            correct_status = "FALSE"

                        sheet_row = index + 2
                        updates.append({
                            'range': f'D{sheet_row}:E{sheet_row}',
                            'values': [[actual_winner, correct_status]]
                        })

            if updates:
                ledger_sheet.batch_update(updates)
                time.sleep(3)

        # --- 2b. GRADE COMMUNITY PICKS & CONTRARIAN BONUS ---
        print("Grading community picks...")
        user_picks_sheet = spreadsheet.worksheet('User_Picks')
        df_users = get_as_dataframe(user_picks_sheet, evaluate_formulas=True).dropna(how='all')

        df_users.columns = df_users.columns.str.strip()

        def clean_text(text):
            if not text or pd.isna(text): return ""
            text = str(text).replace("’", "'").replace("‘", "'").strip().upper()
            return "".join(c for c in unicodedata.normalize('NFD', text) if unicodedata.category(c) != 'Mn')

        try:
            c2_value = spreadsheet.worksheet('Editor_Note').acell('C2').value
            if c2_value:
                prop_answer_key = clean_text(c2_value)
                valid_prop_answers = [ans.strip() for ans in prop_answer_key.split(',') if ans.strip()]
            else:
                valid_prop_answers = []
        except:
            valid_prop_answers = []

        if 'Result' not in df_users.columns:
            df_users['Result'] = ""
        if 'Points Earned' not in df_users.columns:
            df_users['Points Earned'] = 0

        if not df_users.empty:
            ungraded_mask = df_users['Result'].astype(str).str.strip().isin(["", "PENDING", "nan", "None"])
            ungraded_picks = df_users[ungraded_mask]

            if not ungraded_picks.empty:
                pick_counts = ungraded_picks.groupby(['Game', 'User Pick']).size()
                total_game_picks = ungraded_picks.groupby('Game').size()

                graded_prop_users = set()

                for idx, row in ungraded_picks.iterrows():
                    game_matchup = str(row['Game']).strip()
                    user_pick = str(row['User Pick']).strip()
                    username = str(row['Username']).strip()
                    raw_date = str(row['Date'])

                    try:
                        normalized_date = pd.to_datetime(raw_date).strftime('%Y-%m-%d')
                    except:
                        normalized_date = raw_date[:10]

                    prop_guess = clean_text(row.get('Top Scorer Guess', ''))

                    # Match perfectly by BOTH Date and Teams
                    actual_winner = results_dict.get((normalized_date, game_matchup))

                    if actual_winner is None:
                        result_str = "PENDING"
                        points = 0
                    else:
                        is_correct = (actual_winner in user_pick)
                        result_str = "WIN" if is_correct else "LOSS"
                        points = 100 if is_correct else 0

                        if is_correct:
                            pct_picked = pick_counts.get((game_matchup, user_pick), 1) / total_game_picks.get(
                                game_matchup, 1)
                            if pct_picked < 0.30:
                                points += 50

                        if valid_prop_answers and (normalized_date, username) not in graded_prop_users:
                            if prop_guess:
                                if any(ans in prop_guess or prop_guess in ans for ans in valid_prop_answers):
                                    points += 50
                                graded_prop_users.add((normalized_date, username))

                    df_users.at[idx, 'Result'] = result_str
                    df_users.at[idx, 'Points Earned'] = points

        # --- 2c. REBUILD THE GLOBAL LEADERBOARD ---
        print("Rebuilding Leaderboard...")
        if not df_users.empty:
            user_picks_sheet.clear()
            set_with_dataframe(user_picks_sheet, df_users.fillna(""))
            time.sleep(3)

            leaderboard = df_users.groupby('Username').agg(
                Total_Wins=('Result', lambda x: (x == 'WIN').sum()),
                Total_Losses=('Result', lambda x: (x == 'LOSS').sum()),
                Total_Points=('Points Earned', 'sum'),
                Days_Played=('Date', 'nunique')
            ).reset_index()

            total_games = leaderboard['Total_Wins'] + leaderboard['Total_Losses']
            leaderboard['Win Percentage'] = (leaderboard['Total_Wins'] / total_games * 100).fillna(0).round(1).astype(
                str) + '%'

            # Loyalty Bonus: +25 for every 5 days played
            leaderboard['Loyalty_Bonus'] = (leaderboard['Days_Played'] // 5) * 25
            leaderboard['Total_Points'] = leaderboard['Total_Points'] + leaderboard['Loyalty_Bonus']

            leaderboard = leaderboard.sort_values(by='Total_Points', ascending=False)
            leaderboard = leaderboard[['Username', 'Total_Wins', 'Total_Losses', 'Win Percentage', 'Total_Points']]
            leaderboard.columns = ['Username', 'Total Wins', 'Total Losses', 'Win Percentage', 'Total Points']

            lb_sheet = spreadsheet.worksheet('Leaderboard')
            lb_sheet.clear()
            set_with_dataframe(lb_sheet, leaderboard)
            time.sleep(3)
            print("Leaderboard successfully pushed to cloud.")
        else:
            print("No user picks detected. Skipping overwrite to protect sheet data.")


        # --- 3. APPEND TODAY'S PREDICTIONS ---
        today_predictions = df_raw[['date', 'Game', 'Projected Winner']].copy()
        today_predictions.rename(columns={'date': 'Date', 'Projected Winner': 'PG Projected Winner'}, inplace=True)
        today_predictions['Actual Winner'] = ""
        today_predictions['Correct'] = ""

        today_str = str(date.today())
        ledger_dates = df_ledger['Date'].astype(str).str[:10].tolist() if not df_ledger.empty else []

        if today_str in ledger_dates:
            print(f"Slate for {today_str} is already in the ledger. Skipping append to prevent duplicates.")
        else:
            ledger_sheet.append_rows(today_predictions.fillna("").values.tolist())
            time.sleep(3)
            print("Ledger successfully updated in the cloud.")

            # Build a quick lookup of each user's current points and rank from the leaderboard
            lb_lookup = {}
            lb_records = spreadsheet.worksheet("Leaderboard").get_all_records()
            for rank_idx, lb_row in enumerate(lb_records, start=1):
                lb_lookup[str(lb_row['Username']).strip().lower()] = {
                    "rank": rank_idx,
                    "points": lb_row['Total Points'],
                    "record": f"{lb_row['Total Wins']}-{lb_row['Total Losses']}"
                }

            # --- 4. SEND DAILY RECAP EMAILS ---
            print("Sending daily emails to subscribers...")
            try:
                with open("email_config.json", "r") as f:
                    email_creds = json.load(f)

                sender_email = email_creds["sender_email"]
                app_password = email_creds["app_password"]

                # 1. Pull today's deadline from Editor_Note cell B1 and format to 12-hour time
                deadline_display = "7:00 PM EST"
                try:
                    raw_cutoff = spreadsheet.worksheet("Editor_Note").acell("B1").value
                    print(f"Raw B1 deadline value: {repr(raw_cutoff)}")
                    if raw_cutoff and str(raw_cutoff).strip():
                        parsed_time = pd.to_datetime(str(raw_cutoff).strip())
                        deadline_display = f"{parsed_time.strftime('%I:%M %p').lstrip('0')} EST"
                except Exception as e:
                    print(f"Failed to parse B1 deadline ({repr(raw_cutoff)}): {e}")

                # 2. Build yesterday's personal recap lookup from User_Picks
                yesterday_str = (date.today() - timedelta(days=1)).isoformat()
                yesterday_lookup = {}
                picks_records = spreadsheet.worksheet("User_Picks").get_all_records()
                if picks_records:
                    df_picks_email = pd.DataFrame(picks_records)
                    if 'Date' in df_picks_email.columns and 'Username' in df_picks_email.columns:
                        df_picks_email['clean_date'] = pd.to_datetime(
                            df_picks_email['Date'], errors='coerce'
                        ).dt.strftime('%Y-%m-%d')
                        df_yest = df_picks_email[df_picks_email['clean_date'] == yesterday_str]

                        for uname, group in df_yest.groupby(df_yest['Username'].astype(str).str.strip().str.lower()):
                            y_wins = (group['Result'].astype(str).str.strip().str.upper() == 'WIN').sum()
                            y_losses = (group['Result'].astype(str).str.strip().str.upper() == 'LOSS').sum()
                            y_pts = pd.to_numeric(group['Points Earned'], errors='coerce').fillna(0).sum()
                            if y_wins + y_losses > 0:
                                yesterday_lookup[uname] = {
                                    "record": f"{y_wins}-{y_losses}",
                                    "points": int(y_pts)
                                }

                # 3. Build overall standings lookup from Leaderboard
                lb_lookup = {}
                lb_records = spreadsheet.worksheet("Leaderboard").get_all_records()
                for rank_idx, lb_row in enumerate(lb_records, start=1):
                    lb_lookup[str(lb_row['Username']).strip().lower()] = {
                        "rank": rank_idx,
                        "points": lb_row['Total Points'],
                        "record": f"{lb_row['Total Wins']}-{lb_row['Total Losses']}"
                    }

                # 4. Send emails to all subscribers
                sub_sheet = spreadsheet.worksheet("Subscribers")
                subscribers = sub_sheet.get_all_records()

                context = ssl.create_default_context()
                with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=context) as server:
                    server.login(sender_email, app_password)

                    for sub in subscribers:
                        sub_name = str(sub.get("Username") or sub.get("Usernames") or "Hoops Fan").strip()
                        sub_email = str(sub.get("Email", "")).strip()
                        if not sub_email or "@" not in sub_email:
                            continue

                        uname_key = sub_name.lower()

                        yest = yesterday_lookup.get(uname_key)
                        if yest:
                            recap_line = f"Last Night's Recap: {yest['record']} (+{yest['points']} pts)"
                        else:
                            recap_line = "Last Night's Recap: No picks submitted yesterday."

                        stats = lb_lookup.get(uname_key)
                        if stats:
                            stats_line = f"Overall Standing: #{stats['rank']} | Record: {stats['record']} | Total Points: {stats['points']}"
                        else:
                            stats_line = "Make your picks today to get on the HoopPix leaderboard!"

                        msg = EmailMessage()
                        msg["Subject"] = f"🏀 HoopPix: Slate Live (Locks at {deadline_display})"
                        msg["From"] = f"HoopPix Daily <{sender_email}>"
                        msg["To"] = sub_email
                        msg.set_content(
                            f"Hey {sub_name},\n\n"
                            f"Last night's games have been graded and today's NBA slate is live!\n\n"
                            f"{recap_line}\n"
                            f"{stats_line}\n"
                            f"Today's Deadline: Picks lock at {deadline_display}\n\n"
                            f"Lock in your picks before tip-off:\n"
                            f"https://hooppix.streamlit.app/\n\n"
                            f"— HoopPix\n"
                            f"(Reply UNSUBSCRIBE anytime to stop receiving daily updates.)"
                        )

                        server.send_message(msg)
                        time.sleep(1)

                print(f"Successfully emailed {len(subscribers)} subscribers.")
            except FileNotFoundError:
                print("email_config.json not found. Skipping daily emails.")
            except Exception as e:
                print(f"Email sending error: {e}")

    except Exception as e:
        print(f"Failed to fetch data: {e}")
        return None


if __name__ == "__main__":
    pd.set_option('display.max_columns', None)
    slate = get_nba_daily_slate()
    if slate is not None:
        print(slate.head())