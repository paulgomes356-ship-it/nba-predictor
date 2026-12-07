import streamlit as st
import gspread
from google.oauth2.service_account import Credentials
import pandas as pd
import json
import pytz
import datetime
import extra_streamlit_components as stx
import io
import re
import requests


@st.cache_data(ttl=86400)
def get_top_scorers():
    try:
        url = "https://www.basketball-reference.com/leagues/NBA_2027_per_game.html"
        headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        }
        resp = requests.get(url, headers=headers, timeout=15)
        resp.raise_for_status()

        df = pd.read_html(io.StringIO(resp.text))[0]
        df = df[df['Player'] != 'Player']
        df = df.drop_duplicates(subset='Player')
        df['PTS'] = pd.to_numeric(df['PTS'], errors='coerce')
        top_5 = df.dropna(subset=['PTS']).sort_values(by='PTS', ascending=False).head(5)

        return ", ".join(top_5['Player'].tolist())
    except Exception:
        return "Giannis Antetokounmpo, Shai Gilgeous-Alexander, Luka Doncic, Nikola Jokic, Jayson Tatum"


# --- Page Configuration ---
st.set_page_config(page_title="PG's NBA Predictor", page_icon="🏀", layout="wide")
st.markdown("""
<style>
    /* 1. Import Fonts */
    @import url('https://cdn.jsdelivr.net/npm/@fontsource/redaction-50/index.css');
    @import url('https://fonts.googleapis.com/css2?family=Saira:wght@300;400;500;600;700&display=swap');

    /* 2. Global Colors */
    html, body, [class*="css"], .stApp {
        background-color: #F8F9FA !important; 
        color: #111111 !important; 
    }

    /* 3. Force Saira on standard text (Alerts, Labels, Metrics, Buttons, Paragraphs) */
    p, label, li, .stAlert, input, button, .stMetricValue, .stMetricLabel {
        font-family: 'Saira', sans-serif !important;
    }

    /* 4. Force Redaction 50 strictly on Headers and Main Title */
    h1, h2, h3, h4, h5, h6, .main-title, .main-title * {
        font-family: 'Redaction 50', serif !important;
        color: #111111 !important; 
        letter-spacing: 0.5px;
    }

    /* 5. The Main Title */
    .main-title {
        text-align: center;
        border-bottom: 2px solid #FF5722;
        padding-bottom: 15px;
        margin-bottom: 30px;
        text-shadow: none !important;
    }

    /* 6. Crisp White Cards */
    [data-testid="stVerticalBlock"] > div > div {
        background: #FFFFFF !important;
        border: 1px solid #EBEBEB !important;
        border-top: 3px solid #FF5722 !important;
        border-radius: 6px !important;
        box-shadow: 0 4px 16px rgba(0, 0, 0, 0.04) !important;
        padding: 15px !important;
    }

    /* 7. Custom HTML Tables */
    .custom-table {
        width: 100%;
        border-collapse: collapse;
        font-family: 'Saira', sans-serif !important; 
        font-size: 15px;
    }
    .custom-table th {
        background-color: #FF5722;
        color: #FFFFFF !important;
        font-family: 'Redaction 50', serif !important; 
        font-weight: 500;
        text-align: left;
        padding: 12px;
        border: 1px solid #EBEBEB;
    }
    .custom-table td {
        padding: 10px 12px;
        border: 1px solid #EBEBEB;
        color: #111111;
    }
    .custom-table tr:nth-child(even) {
        background-color: #FDFDFD;
    }

    /* 8. Subtle Dividers */
    hr {
        border-top: 1px solid #EBEBEB !important;
        margin: 1.5em 0 !important;
    }
</style>

<h1 class="main-title">🏀 HoopPix</h1>
""", unsafe_allow_html=True)

# --- Initialize Cookie Manager ---
if "cookie_manager" not in st.session_state:
    st.session_state["cookie_manager"] = stx.CookieManager(key="cookies")
cookie_manager = st.session_state["cookie_manager"]


# --- Connect to Google Sheets (Cached) ---
@st.cache_resource
def init_connection():
    scopes = ['https://www.googleapis.com/auth/spreadsheets', 'https://www.googleapis.com/auth/drive']
    cred_dict = json.loads(st.secrets["google_credentials"])
    credentials = Credentials.from_service_account_info(cred_dict, scopes=scopes)
    client = gspread.authorize(credentials)
    return client.open_by_key('1mbmggxfDbYmZ_siQB5tym2gWTLUlOIhOjB3Vfcegkzo')


spreadsheet = init_connection()


# --- Fetch Data (Cached to prevent API rate limits) ---
@st.cache_data(ttl=60)  # Refreshes data every 60 seconds max
def fetch_sheet_data(sheet_name):
    return spreadsheet.worksheet(sheet_name).get_all_records()


raw_data = fetch_sheet_data('Raw_Data')
ledger_data = fetch_sheet_data('Model_Ledger')
df_today = pd.DataFrame(raw_data) if raw_data else pd.DataFrame()
df_ledger = pd.DataFrame(ledger_data) if ledger_data else pd.DataFrame()
try:
    nightly_news_data = fetch_sheet_data('Nightly_News')
    df_nightly_news = pd.DataFrame(nightly_news_data) if nightly_news_data else pd.DataFrame()
except Exception:
    df_nightly_news = pd.DataFrame()

# --- Create Navigation Tabs ---
tab1, tab2, tab3 = st.tabs(["📊 Dashboard", "📈 Selected Stats", "🏆 Picks & Leaderboard"])

# ==========================================
# TAB 1: THE EXCEL DASHBOARD CLONE
# ==========================================
with tab1:
    st.subheader("Tonight's Slate & PG Projections")
    st.markdown("### 🏆 HoopPix Scoring System")
    st.info("""
- **+100 Points:** Correct Game Prediction
- **+50 Points (Contrarian Bonus):** Pick a winner that less than 30% of the community chose.
- **+50 Points (Prop Pick):** Correctly guess the night's top scorer.
- **+25 Points (Loyalty Bonus):** Awarded automatically for every 5 days you submit picks! 
            """)

    if not df_today.empty:
        df_dash = df_today[['Game', 'Projected Winner']].copy()

        total_pg = df_today['home_pg_score'] + df_today['visitor_pg_score']
        winner_pg = df_today[['home_pg_score', 'visitor_pg_score']].max(axis=1)
        # Calculate realistic % Certainty using a margin-based smoothing formula
        margin = abs(df_today['home_pg_score'] - df_today['visitor_pg_score'])
        # Base 50% chance + up to 45% extra certainty based on the size of the margin
        df_dash['% Certainty'] = (50 + (margin / (margin + 100)) * 45).round(2).astype(str) + '%'

        st.markdown(df_dash.to_html(index=False, escape=False, classes="custom-table"), unsafe_allow_html=True)

        col1, col2 = st.columns(2)

        has_graded_games = False
        if not df_ledger.empty and 'Correct' in df_ledger.columns:
            graded_games = df_ledger[df_ledger['Correct'].isin(['TRUE', 'FALSE', True, False])]

            if not graded_games.empty:
                has_graded_games = True

                # 1. Tally the graded games from the cloud ledger
                ledger_wins = sum(graded_games['Correct'].astype(str).str.upper() == 'TRUE')
                ledger_losses = len(graded_games) - ledger_wins

                # 2. Add the manual Excel record (5 wins, 4 losses)
                all_time_wins = ledger_wins + 5
                all_time_losses = ledger_losses + 4

                # 3. Calculate new Win Percentage
                total_all_time_games = all_time_wins + all_time_losses
                all_time_pct = round((all_time_wins / total_all_time_games) * 100, 1) if total_all_time_games > 0 else 0

                last_date = graded_games['Date'].max()
                last_night_games = graded_games[graded_games['Date'] == last_date]
                ln_wins = sum(last_night_games['Correct'].astype(str).str.upper() == 'TRUE')
                ln_losses = len(last_night_games) - ln_wins

                with col1:
                    st.metric("Our Table's Record Last Night", f"{ln_wins}-{ln_losses}")
                with col2:
                    st.metric("Our Table's Record All Time", f"{all_time_wins}-{all_time_losses} ({all_time_pct}%)")

        if not has_graded_games:
            st.markdown("*Record will calculate after the first slate is graded tomorrow morning.*")

        # 1. Fetch the messages from Google Sheets
        editor_msg = "Welcome to the predictor! Check back tomorrow for updates."
        deadline_msg = "PICK SUBMISSIONS WILL BE DUE BEFORE THE GAME STARTS"

        try:
            # Row 1: Deadline info
            base_deadline = spreadsheet.worksheet('Editor_Note').acell('A1').value
            cutoff_time = spreadsheet.worksheet('Editor_Note').acell('B1').value
            deadline_msg = f"{base_deadline} ({cutoff_time} EST)"

            # Row 2: Editor's Note
            editor_msg = spreadsheet.worksheet('Editor_Note').acell('A2').value
        except Exception:
            pass

        # 2. Clean text cards (no empty divider boxes)
        st.markdown(f"**Editor's Note:** {editor_msg}")
        st.markdown(f"*{deadline_msg}*")

        # 3. Unified Nightly News Card (no brackets, no date)
        with st.container():
            st.subheader("🗞️ Nightly News")
            if not df_nightly_news.empty:
                for _, item in df_nightly_news.iterrows():
                    category = str(item.get("Category", "")).strip()
                    headline = str(item.get("Headline", "")).strip()
                    details = str(item.get("Details", "")).strip()

                    # Strip "(YYYY-MM-DD)" date from the details text
                    clean_details = re.sub(r"\(\d{4}-\d{2}-\d{2}\)\s*", "", details).strip()
                    label_prefix = f"{category}: " if category else ""

                    st.markdown(f"**{label_prefix}{headline}** — {clean_details}")
            else:
                st.caption(
                    "No major milestones, 7+ game win streaks, or one-possession finishes logged from last night.")

# ==========================================
# TAB 2: THE DEEP ANALYTICS
# ==========================================
with tab2:
    st.subheader("Selected Stats & Advanced Metrics")
    if not df_today.empty:
        # Safety check: Prevent app crash if the backend script hasn't pushed the new columns yet
        if 'home_heat_emoji' not in df_today.columns:
            df_today['home_heat_emoji'] = "TBD"
            df_today['visitor_heat_emoji'] = "TBD"

        detailed_df = df_today[[
            'Game',
            'home_team_name', 'home_heat_emoji', 'home_win_ratio', 'home_rest_days',
            'home_injured_stars', 'home_injury_impact', 'home_pg_score',
            'visitor_team_name', 'visitor_heat_emoji', 'visitor_win_ratio', 'visitor_rest_days',
            'visitor_injured_stars', 'visitor_injury_impact', 'visitor_pg_score'
        ]].copy()

        detailed_df.rename(columns={
            'home_team_name': 'Home Team',
            'home_heat_emoji': 'Home Heat',
            'home_win_ratio': 'Home Win Ratio',
            'home_rest_days': 'Home Rest',
            'home_injured_stars': 'Home Injuries',
            'home_injury_impact': 'Home Injury Impact',
            'home_pg_score': 'Home PG-Score',
            'visitor_team_name': 'Visitor Team',
            'visitor_heat_emoji': 'Visitor Heat',
            'visitor_win_ratio': 'Visitor Win Ratio',
            'visitor_rest_days': 'Visitor Rest',
            'visitor_injured_stars': 'Visitor Injuries',
            'visitor_injury_impact': 'Visitor Injury Impact',
            'visitor_pg_score': 'Visitor PG-Score'
        }, inplace=True)

        st.markdown(detailed_df.to_html(index=False, escape=False, classes="custom-table"), unsafe_allow_html=True)
    else:
        st.info("Awaiting today's data pipeline execution.")

# ==========================================
# TAB 3: COMMUNITY PICKS & LEADERBOARD
# ==========================================
with tab3:
    col_form, col_leaderboard = st.columns([1, 1])

    with col_form:
        st.subheader("Make Your Picks!")

        # --- DYNAMIC CUTOFF TIME ---
        cutoff_str = "19:00"  # Default to 7:00 PM
        try:
            # Pull the dynamic time from cell B1
            val = spreadsheet.worksheet('Editor_Note').acell('B1').value
            if val:
                cutoff_str = val.strip()
        except Exception:
            pass  # Fails gracefully if B1 is empty

        # Parse the string (e.g., "15:30") into hours and minutes
        try:
            cutoff_hour, cutoff_min = map(int, cutoff_str.split(':'))
        except ValueError:
            cutoff_hour, cutoff_min = 19, 0  # Failsafe in case of a typo in the sheet

        eastern = pytz.timezone('US/Eastern')
        now_est = datetime.datetime.now(eastern)
        cutoff_time = now_est.replace(hour=cutoff_hour, minute=cutoff_min, second=0, microsecond=0)

        if now_est > cutoff_time:
            # Format to standard 12-hour time for the error message
            display_time = cutoff_time.strftime('%I:%M %p').lstrip('0')
            st.error(f"🔒 Picks are locked! Today's cutoff was {display_time} EST. Come back tomorrow.")
        elif cookie_manager.get(cookie="submitted_today"):
            st.success("🎉 You've already locked in your picks for today! Come back tomorrow to see the results.")
        else:
            username = st.text_input("Enter your Username:", placeholder="e.g., PG_Hoops_Fan")
            user_email = st.text_input("Email for daily slate & recap (optional):",
                                       placeholder="e.g., hoopsfan@gmail.com")
            with st.form("daily_picks_form"):
                user_selections = {}
                if not df_today.empty:
                    for index, row in df_today.iterrows():
                        game_name = row['Game']
                        home_team = row['home_team_name']
                        away_team = row['visitor_team_name']

                        choice = st.radio(f"**{game_name}**", options=[home_team, away_team], horizontal=True)
                        user_selections[game_name] = choice

                # --- NEW PROP PICK CODE GOES HERE ---
                st.markdown("<hr>", unsafe_allow_html=True)
                top_5_list = get_top_scorers()
                st.markdown("### 🎯 Daily Prop Pick")
                st.write(f"Who will score the most points tonight outside of: **{top_5_list}**?")
                top_scorer_guess = st.text_input("Enter player name:")
                # ------------------------------------

                submitted = st.form_submit_button("Lock in my picks!")

                if submitted:
                    if username.strip() == "":
                        st.error("⚠️ Please enter a username before submitting!")
                    else:
                        user_picks_sheet = spreadsheet.worksheet('User_Picks')
                        today_str = df_today.iloc[0]['date']

                        existing_picks = user_picks_sheet.get_all_records()
                        already_submitted = False

                        if existing_picks:
                            df_existing = pd.DataFrame(existing_picks)
                            today_submissions = df_existing[df_existing['Date'].astype(str) == str(today_str)]
                            existing_users = today_submissions['Username'].astype(str).str.strip().str.lower().tolist()
                            if username.strip().lower() in existing_users:
                                already_submitted = True

                        if already_submitted:
                            st.error(f"⚠️ Hold up! '{username}' has already submitted picks for today.")
                        else:
                            rows_to_append = []
                            for game, pick in user_selections.items():
                                rows_to_append.append(
                                    [today_str, username.strip(), game, pick, "", 0, top_scorer_guess])

                            user_picks_sheet.append_rows(rows_to_append)
                            # --- SAVE SUBSCRIBER EMAIL (IF PROVIDED) ---
                            if user_email.strip() != "" and "@" in user_email:
                                try:
                                    sub_sheet = spreadsheet.worksheet('Subscribers')
                                    existing_subs = sub_sheet.get_all_records()
                                    existing_emails = [str(row['Email']).strip().lower() for row in existing_subs]

                                    if user_email.strip().lower() not in existing_emails:
                                        sub_sheet.append_row([username.strip(), user_email.strip().lower()])
                                except Exception:
                                    pass  # Doesn't break pick submission if Subscribers tab has a hiccup

                            expire_date = datetime.datetime.now() + datetime.timedelta(days=1)
                            cookie_manager.set("submitted_today", "true", expires_at=expire_date)

                            st.success(
                                f"Picks locked in for {username.strip()}! (Refresh to see the tracker in action)")
                            st.balloons()

    with col_leaderboard:
        st.subheader("🏆 Community Leaderboard")
        leaderboard_data = fetch_sheet_data('Leaderboard')
        if leaderboard_data:
            df_leaderboard = pd.DataFrame(leaderboard_data)
            st.markdown(df_leaderboard.to_html(index=False, escape=False, classes="custom-table"),
                        unsafe_allow_html=True)
        else:
            st.info("The leaderboard is currently empty.")