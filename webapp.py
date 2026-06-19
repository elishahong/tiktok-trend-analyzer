#!/usr/bin/env python3
"""Local web UI for the TikTok Trend Analyzer — multi-user with Google SSO.

  .venv/bin/python webapp.py        # then open http://localhost:5050
  PORT=5057 .venv/bin/python webapp.py

Auth modes:
  * Google SSO  — set GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET in .env
                  (redirect URI: http://localhost:<port>/auth/google/callback)
  * Local login — available whenever Google SSO is not configured, or when
                  ALLOW_LOCAL_LOGIN=1 is set.
Optionally restrict who may sign in: ALLOWED_EMAILS=a@x.com,b@y.com
"""
import json
import os
import re
import secrets
import subprocess
import sys
import threading
from collections import deque
from datetime import timedelta
from pathlib import Path

import httpx
from dotenv import load_dotenv
from flask import (Flask, Response, jsonify, redirect,
                   render_template_string, request, session)

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

from src import store  # noqa: E402
from src.shop.models import REGIONS  # noqa: E402

store.init()
OUTPUT = ROOT / "output"

app = Flask(__name__)
app.secret_key = store.secret_key()
app.permanent_session_lifetime = timedelta(days=30)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"

# key -> (settings column, env var the pipeline reads)
KEYMAP = {
    "apify_token": "APIFY_TOKEN",
    "tiktok_ms_token": "TIKTOK_MS_TOKEN",
    "anthropic_api_key": "ANTHROPIC_API_KEY",
}

# ----------------------------------------------------------------- auth utils

def google_configured() -> bool:
    return bool(os.environ.get("GOOGLE_CLIENT_ID")
                and os.environ.get("GOOGLE_CLIENT_SECRET"))


def local_login_allowed() -> bool:
    return (not google_configured()
            or os.environ.get("ALLOW_LOCAL_LOGIN") == "1")


def email_allowed(email: str) -> bool:
    allowed = os.environ.get("ALLOWED_EMAILS", "").strip()
    if not allowed:
        return True
    return email.lower() in {e.strip().lower() for e in allowed.split(",")}


def _login_user(user: dict):
    session.permanent = True
    session["uid"] = user["id"]
    _adopt_legacy_reports(user["id"])


def _adopt_legacy_reports(uid: int):
    """Move pre-multi-user reports (output/<slug>) into the first user's space."""
    if uid != 1 or not OUTPUT.exists():
        return
    udir = OUTPUT / "u1"
    for d in list(OUTPUT.iterdir()):
        if (d.is_dir() and not d.name.startswith("u")
                and (d / "report.md").exists()):
            udir.mkdir(exist_ok=True)
            target = udir / d.name
            if not target.exists():
                d.rename(target)


@app.before_request
def guard():
    if request.method == "HEAD":        # health checks / uptime probes
        return "", 200
    p = request.path
    if p.startswith(("/login", "/auth/")) or p == "/favicon.ico":
        return None
    if "uid" not in session or not store.get_user(session["uid"]):
        session.pop("uid", None)
        if p.startswith("/api/"):
            return jsonify(error="auth required"), 401
        return redirect("/login")
    return None


# ----------------------------------------------------------------- auth routes

@app.get("/login")
def login():
    return render_template_string(
        LOGIN_PAGE,
        google_on=google_configured(),
        local_on=local_login_allowed(),
        error=request.args.get("error", ""),
    )


@app.post("/auth/local")
def auth_local():
    if not local_login_allowed():
        return redirect("/login?error=Local+login+is+disabled")
    user = store.upsert_user("local", "local@this-machine", "Local User", "")
    _login_user(user)
    return redirect("/")


@app.get("/auth/google")
def auth_google():
    if not google_configured():
        return redirect("/login?error=Google+SSO+not+configured")
    state = secrets.token_urlsafe(24)
    session["oauth_state"] = state
    redirect_uri = request.host_url.rstrip("/") + "/auth/google/callback"
    params = httpx.QueryParams({
        "client_id": os.environ["GOOGLE_CLIENT_ID"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "prompt": "select_account",
    })
    return redirect(f"{GOOGLE_AUTH_URL}?{params}")


@app.get("/auth/google/callback")
def auth_google_callback():
    if request.args.get("state") != session.pop("oauth_state", None):
        return redirect("/login?error=Invalid+OAuth+state")
    code = request.args.get("code")
    if not code:
        return redirect("/login?error=Google+sign-in+was+cancelled")
    redirect_uri = request.host_url.rstrip("/") + "/auth/google/callback"
    try:
        with httpx.Client(timeout=20) as client:
            tok = client.post(GOOGLE_TOKEN_URL, data={
                "code": code,
                "client_id": os.environ["GOOGLE_CLIENT_ID"],
                "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            })
            tok.raise_for_status()
            access_token = tok.json()["access_token"]
            info = client.get(GOOGLE_USERINFO_URL, headers={
                "Authorization": f"Bearer {access_token}"})
            info.raise_for_status()
            profile = info.json()
    except Exception:
        return redirect("/login?error=Google+sign-in+failed")

    email = profile.get("email", "")
    if not profile.get("email_verified", True) or not email:
        return redirect("/login?error=Google+account+has+no+verified+email")
    if not email_allowed(email):
        return redirect("/login?error=This+email+is+not+on+the+allowed+list")

    user = store.upsert_user(profile["sub"], email,
                             profile.get("name", ""),
                             profile.get("picture", ""))
    _login_user(user)
    return redirect("/")


@app.get("/logout")
def logout():
    session.clear()
    return redirect("/login")


# ------------------------------------------------------------------ run state

runs = {}          # uid -> {"running","keyword","exit_code","log"}
runs_lock = threading.Lock()


def run_state(uid: int) -> dict:
    with runs_lock:
        if uid not in runs:
            runs[uid] = {"running": False, "keyword": None,
                         "exit_code": None, "log": deque(maxlen=800)}
        return runs[uid]


def user_dir(uid: int) -> Path:
    return OUTPUT / f"u{uid}"


def user_pipeline_env(uid: int) -> dict:
    """Server env + the user's own API keys layered on top."""
    env = os.environ.copy()
    s = store.get_settings(uid)
    for skey, envvar in KEYMAP.items():
        if s.get(skey):
            env[envvar] = s[skey]
    return env


def _runner(uid: int, cmd, env):
    st = run_state(uid)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True,
                            cwd=str(ROOT), env=env)
    for line in proc.stdout:
        st["log"].append(line.rstrip())
    proc.wait()
    st["exit_code"] = proc.returncode
    st["log"].append(f"[run finished with exit code {proc.returncode}]")
    st["running"] = False


# ------------------------------------------------------------------ run API

@app.post("/api/run")
def api_run():
    uid = session["uid"]
    st = run_state(uid)
    with runs_lock:
        if st["running"]:
            return jsonify(error="You already have a run in progress"), 409
        data = request.get_json(force=True)
        keyword = (data.get("keyword") or "").strip()
        if not keyword:
            return jsonify(error="Keyword required"), 400
        cmd = [sys.executable, "main.py", "run",
               "--keyword", keyword,
               "--count", str(max(1, min(int(data.get("count", 30)), 200))),
               "--top", str(max(1, min(int(data.get("top", 10)), 50))),
               "--provider", data.get("provider", "auto"),
               "--out-dir", str(user_dir(uid))]
        if not data.get("transcribe", True):
            cmd.append("--no-transcribe")
        if not data.get("llm", True):
            cmd.append("--no-llm")
        st["log"].clear()
        st.update(running=True, keyword=keyword, exit_code=None)
        threading.Thread(target=_runner,
                         args=(uid, cmd, user_pipeline_env(uid)),
                         daemon=True).start()
    return jsonify(ok=True)


@app.post("/api/products/run")
def api_products_run():
    uid = session["uid"]
    st = run_state(uid)
    with runs_lock:
        if st["running"]:
            return jsonify(error="You already have a run in progress"), 409
        data = request.get_json(force=True)
        provider = data.get("provider", "tiktok_shop")
        country = (data.get("country") or "US").upper()
        if country not in REGIONS:
            country = "US"
        if provider == "tiktok_shop" and not store.session_connected(uid):
            return jsonify(error="Connect your TikTok account first"), 400
        keyword = (data.get("keyword") or "").strip()
        cmd = [sys.executable, "main.py", "products",
               "--keyword", keyword,
               "--country", country,
               "--count", str(max(5, min(int(data.get("count", 30)), 100))),
               "--provider", provider,
               "--session", str(store.session_path(uid)),
               "--out-dir", str(user_dir(uid))]
        if not data.get("llm", True):
            cmd.append("--no-llm")
        st["log"].clear()
        st.update(running=True, keyword=keyword or f"top sellers ({country})",
                  exit_code=None)
        threading.Thread(target=_runner,
                         args=(uid, cmd, user_pipeline_env(uid)),
                         daemon=True).start()
    return jsonify(ok=True)


@app.get("/api/status")
def api_status():
    st = run_state(session["uid"])
    return jsonify(running=st["running"], keyword=st["keyword"],
                   exit_code=st["exit_code"], log=list(st["log"]))


# -------------------------------------------------- TikTok session (login)

connects = {}      # uid -> {"capturing","exit_code","log"}


def connect_state(uid: int) -> dict:
    with runs_lock:
        if uid not in connects:
            connects[uid] = {"capturing": False, "exit_code": None,
                             "log": deque(maxlen=200)}
        return connects[uid]


def _connect_runner(uid: int, cmd, env):
    cs = connect_state(uid)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True,
                            cwd=str(ROOT), env=env)
    for line in proc.stdout:
        cs["log"].append(line.rstrip())
    proc.wait()
    cs["exit_code"] = proc.returncode
    cs["capturing"] = False


@app.post("/api/tiktok/connect")
def api_tiktok_connect():
    uid = session["uid"]
    cs = connect_state(uid)
    with runs_lock:
        if cs["capturing"]:
            return jsonify(error="A login window is already open"), 409
        region = (request.get_json(silent=True) or {}).get("region", "US").upper()
        if region not in REGIONS:
            region = "US"
        cmd = [sys.executable, "main.py", "connect-tiktok",
               "--session", str(store.session_path(uid)),
               "--region", region]
        cs["log"].clear()
        cs.update(capturing=True, exit_code=None)
        threading.Thread(target=_connect_runner,
                         args=(uid, cmd, os.environ.copy()),
                         daemon=True).start()
    return jsonify(ok=True)


@app.get("/api/tiktok/status")
def api_tiktok_status():
    uid = session["uid"]
    cs = connect_state(uid)
    return jsonify(connected=store.session_connected(uid),
                   capturing=cs["capturing"], exit_code=cs["exit_code"],
                   log=list(cs["log"]))


@app.post("/api/tiktok/disconnect")
def api_tiktok_disconnect():
    store.clear_session(session["uid"])
    return jsonify(ok=True)


@app.get("/api/reports")
def api_reports():
    udir = user_dir(session["uid"])
    reports = []
    if udir.exists():
        for d in udir.iterdir():
            rp = d / "report.md"
            if rp.exists():
                reports.append({"slug": d.name, "mtime": rp.stat().st_mtime})
    reports.sort(key=lambda r: r["mtime"], reverse=True)
    return jsonify(reports)


def _report_path(uid: int, slug: str):
    if not re.fullmatch(r"[a-z0-9-]+", slug):
        return None
    rp = user_dir(uid) / slug / "report.md"
    return rp if rp.exists() else None


@app.get("/api/report/<slug>")
def api_report(slug):
    rp = _report_path(session["uid"], slug)
    if not rp:
        return jsonify(error="not found"), 404
    return jsonify(slug=slug, markdown=rp.read_text())


@app.get("/api/report/<slug>/pdf")
def api_report_pdf(slug):
    rp = _report_path(session["uid"], slug)
    if not rp:
        return jsonify(error="not found"), 404
    from src.pdf_export import report_to_pdf
    try:
        pdf = report_to_pdf(rp.read_text())
    except Exception as e:
        return jsonify(error=f"PDF export failed: {e}"), 500
    return Response(pdf, mimetype="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="tiktok-report-{slug}.pdf"'
    })


# ---------------------------------------------------------------- settings API

def _mask(v: str) -> str:
    if not v:
        return ""
    return "••••••••" + v[-4:] if len(v) > 8 else "••••••••"


@app.get("/api/settings")
def api_settings_get():
    uid = session["uid"]
    s = store.get_settings(uid)
    user = store.get_user(uid)
    out = {"user": {"name": user["name"], "email": user["email"],
                    "picture": user["picture"]},
           "keys": {}}
    for skey, envvar in KEYMAP.items():
        out["keys"][skey] = {
            "set": bool(s.get(skey)),
            "masked": _mask(s.get(skey, "")),
            "env_default": bool(os.environ.get(envvar)),
        }
    return jsonify(out)


@app.post("/api/settings")
def api_settings_post():
    data = request.get_json(force=True) or {}
    updates = {k: data[k] for k in store.SETTING_KEYS if k in data}
    store.save_settings(session["uid"], updates)
    return jsonify(ok=True)


@app.get("/api/me")
def api_me():
    u = store.get_user(session["uid"])
    return jsonify(name=u["name"], email=u["email"], picture=u["picture"])


# ----------------------------------------------------------------------- HTML

LOGIN_PAGE = r"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sign in — TikTok Trend Analyzer</title>
<style>
  :root{--bg:#0e0f13;--panel:#171922;--border:#262a38;--text:#e8eaf2;
        --dim:#8b91a7;--accent:#fe2c55;--accent2:#25f4ee;}
  body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
       background:var(--bg);color:var(--text);
       font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
  .card{background:var(--panel);border:1px solid var(--border);border-radius:16px;
        padding:40px 44px;width:360px;text-align:center}
  h1{font-size:20px;margin:0 0 4px}
  h1 span{color:var(--accent)}
  .sub{color:var(--dim);font-size:12px;margin-bottom:28px}
  .err{background:#3a1622;border:1px solid #7c2440;color:#ff9db4;border-radius:8px;
       padding:8px 12px;font-size:12px;margin-bottom:16px}
  a.gbtn{display:flex;align-items:center;justify-content:center;gap:10px;
       background:#fff;color:#1a1d26;border-radius:8px;padding:11px;
       font-weight:600;text-decoration:none;font-size:14px}
  a.gbtn:hover{background:#eef0f6}
  .or{color:var(--dim);font-size:11px;margin:16px 0}
  button.local{width:100%;padding:11px;border:1px solid var(--border);border-radius:8px;
       background:transparent;color:var(--text);font-size:14px;cursor:pointer}
  button.local:hover{border-color:var(--accent2);color:var(--accent2)}
  .hint{color:var(--dim);font-size:11px;margin-top:22px;text-align:left;line-height:1.7}
  .hint code{background:var(--bg);padding:1px 5px;border-radius:4px;font-size:10px}
</style></head><body>
<div class="card">
  <h1>TikTok <span>Trend</span> Analyzer</h1>
  <div class="sub">sign in to your workspace</div>
  {% if error %}<div class="err">{{ error }}</div>{% endif %}

  {% if google_on %}
  <a class="gbtn" href="/auth/google">
    <svg width="18" height="18" viewBox="0 0 48 48"><path fill="#FFC107" d="M43.6 20.1H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.9 1.2 8 3l5.7-5.7C34 6.1 29.3 4 24 4 13 4 4 13 4 24s9 20 20 20 20-9 20-20c0-1.3-.1-2.6-.4-3.9z"/><path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.9 1.2 8 3l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z"/><path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z"/><path fill="#1976D2" d="M43.6 20.1H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C36.9 39.2 44 34 44 24c0-1.3-.1-2.6-.4-3.9z"/></svg>
    Continue with Google
  </a>
  {% endif %}

  {% if google_on and local_on %}<div class="or">— or —</div>{% endif %}

  {% if local_on %}
  <form method="post" action="/auth/local">
    <button class="local" type="submit">Continue without SSO (this machine)</button>
  </form>
  {% endif %}

  {% if not google_on %}
  <div class="hint">
    <b>Enable Google sign-in:</b><br>
    1. <a href="https://console.cloud.google.com/apis/credentials" target="_blank"
          style="color:var(--accent2)">Google Cloud Console</a> → Create OAuth client ID
       (type: Web application)<br>
    2. Authorized redirect URI:<br><code>http://localhost:5050/auth/google/callback</code>
       (use your port)<br>
    3. Put <code>GOOGLE_CLIENT_ID</code> and <code>GOOGLE_CLIENT_SECRET</code>
       in <code>.env</code> and restart.<br>
    4. Optional: <code>ALLOWED_EMAILS=you@gmail.com,teammate@gmail.com</code>
  </div>
  {% endif %}
</div>
</body></html>"""


PAGE = r"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>TikTok Trend Analyzer</title>
<script src="https://cdn.jsdelivr.net/npm/marked@12/marked.min.js"></script>
<style>
  :root{--bg:#0e0f13;--panel:#171922;--border:#262a38;--text:#e8eaf2;--dim:#8b91a7;
        --accent:#fe2c55;--accent2:#25f4ee;}
  *{box-sizing:border-box}
  body{margin:0;font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
       background:var(--bg);color:var(--text);display:flex;height:100vh;overflow:hidden}
  aside{width:330px;min-width:330px;background:var(--panel);border-right:1px solid var(--border);
        padding:20px;overflow-y:auto}
  main{flex:1;overflow-y:auto;padding:28px 40px}
  h1{font-size:18px;margin:0 0 4px}
  h1 span{color:var(--accent)}
  .sub{color:var(--dim);font-size:12px;margin-bottom:14px}
  .userbar{display:flex;align-items:center;gap:9px;background:var(--bg);
    border:1px solid var(--border);border-radius:10px;padding:8px 10px;margin-bottom:18px}
  .userbar img{width:26px;height:26px;border-radius:50%;background:#333}
  .userbar .who{flex:1;min-width:0}
  .userbar .who b{display:block;font-size:12px;white-space:nowrap;overflow:hidden;
    text-overflow:ellipsis}
  .userbar .who small{color:var(--dim);font-size:10px;display:block;white-space:nowrap;
    overflow:hidden;text-overflow:ellipsis}
  .iconbtn{background:none;border:none;color:var(--dim);font-size:15px;cursor:pointer;
    padding:4px;width:auto;margin:0}
  .iconbtn:hover{color:var(--accent2)}
  label{display:block;font-size:12px;color:var(--dim);margin:12px 0 4px}
  input[type=text],input[type=number],input[type=password],select{width:100%;padding:9px 10px;
    border-radius:8px;border:1px solid var(--border);background:var(--bg);color:var(--text);
    font-size:14px}
  .row{display:flex;gap:10px}
  .row>div{flex:1}
  .checks{margin:14px 0;display:flex;flex-direction:column;gap:6px;font-size:13px}
  .checks label{margin:0;color:var(--text);display:flex;gap:8px;align-items:center}
  button{width:100%;padding:11px;border:0;border-radius:8px;background:var(--accent);
    color:#fff;font-size:14px;font-weight:600;cursor:pointer;margin-top:8px}
  button:disabled{background:#5a2230;color:#caa;cursor:wait}
  #log,#connlog{background:#0a0b0e;border:1px solid var(--border);border-radius:8px;
    padding:10px;font:11px/1.6 ui-monospace,Menlo,monospace;color:#9fe8a0;
    max-height:200px;overflow-y:auto;white-space:pre-wrap;margin-top:14px;display:none}
  h2.side{font-size:12px;text-transform:uppercase;letter-spacing:.08em;color:var(--dim);
    margin:24px 0 8px}
  .report-item{padding:9px 12px;border-radius:8px;cursor:pointer;font-size:13px;
    border:1px solid transparent;margin-bottom:4px}
  .report-item:hover{background:var(--bg)}
  .report-item.active{border-color:var(--accent2);background:var(--bg)}
  .report-item small{display:block;color:var(--dim)}
  #content{max-width:880px}
  #content table{border-collapse:collapse;width:100%;font-size:13px;margin:14px 0}
  #content th,#content td{border:1px solid var(--border);padding:6px 9px;text-align:left}
  #content th{background:var(--panel)}
  #content h1,#content h2{border-bottom:1px solid var(--border);padding-bottom:6px}
  #content h2{color:var(--accent2)}
  #content blockquote{border-left:3px solid var(--accent);margin:8px 0;padding:4px 14px;
    color:var(--dim);background:var(--panel);border-radius:0 8px 8px 0}
  #content a{color:var(--accent2)}
  #content code{background:var(--panel);padding:1px 5px;border-radius:4px}
  .empty{color:var(--dim);margin-top:120px;text-align:center}
  #toolbar{display:none;max-width:880px;margin-bottom:14px;text-align:right}
  #pdfBtn{display:inline-block;width:auto;padding:8px 16px;margin:0;border-radius:8px;
    background:transparent;border:1px solid var(--accent2);color:var(--accent2);
    font-size:13px;font-weight:600;cursor:pointer}
  #pdfBtn:hover{background:var(--accent2);color:#08222b}
  #pdfBtn:disabled{opacity:.5;cursor:wait;background:transparent;color:var(--accent2)}
  /* mode toggle */
  .modes{display:flex;gap:6px;background:var(--bg);border:1px solid var(--border);
    border-radius:10px;padding:4px;margin-bottom:16px}
  .modes button{flex:1;margin:0;padding:8px;border-radius:7px;background:transparent;
    color:var(--dim);font-size:13px;font-weight:600}
  .modes button.on{background:var(--accent);color:#fff}
  /* tiktok connection */
  .conn{background:var(--bg);border:1px solid var(--border);border-radius:10px;
    padding:10px 12px;margin-bottom:6px}
  .conn .st{display:flex;align-items:center;gap:7px;font-size:12px}
  .dot{width:8px;height:8px;border-radius:50%;background:#5a2230}
  .dot.ok{background:#2ecc71}
  .conn small{color:var(--dim);font-size:11px;display:block;margin-top:3px}
  .conn .cbtns{display:flex;gap:8px;margin-top:9px}
  .conn .cbtns button{margin:0;padding:8px;font-size:12px}
  .conn button.sec{background:transparent;border:1px solid var(--border);color:var(--text)}
  .conn button.sec:hover{border-color:var(--accent2);color:var(--accent2)}
  /* settings modal */
  #overlay{display:none;position:fixed;inset:0;background:rgba(5,6,9,.7);z-index:50;
    align-items:center;justify-content:center}
  #overlay.open{display:flex}
  .modal{background:var(--panel);border:1px solid var(--border);border-radius:16px;
    width:460px;max-width:92vw;padding:26px 28px;max-height:88vh;overflow-y:auto}
  .modal h2{margin:0 0 2px;font-size:16px}
  .modal .sub{margin-bottom:18px}
  .keyrow{margin-bottom:14px}
  .keyrow .meta{font-size:11px;color:var(--dim);margin-top:3px}
  .keyrow .meta a{color:var(--accent2);cursor:pointer}
  .modal .actions{display:flex;gap:10px;margin-top:20px}
  .modal .actions button.ghost{background:transparent;border:1px solid var(--border);
    color:var(--dim)}
  .saved{color:#7ee787;font-size:12px;margin-top:10px;display:none}
</style></head><body>
<aside>
  <h1>TikTok <span>Trend</span> Analyzer</h1>
  <div class="sub">scrape &rarr; rank &rarr; transcribe &rarr; replication playbook</div>

  <div class="userbar">
    <img id="uPic" src="" onerror="this.style.visibility='hidden'">
    <div class="who"><b id="uName">…</b><small id="uEmail"></small></div>
    <button class="iconbtn" title="Settings" onclick="openSettings()">⚙</button>
    <button class="iconbtn" title="Sign out" onclick="location.href='/logout'">⎋</button>
  </div>

  <div class="modes">
    <button id="mTrends" class="on" onclick="setMode('trends')">🔥 Trends</button>
    <button id="mProducts" onclick="setMode('products')">🛒 Products</button>
  </div>

  <div id="trendsPanel">
    <label>Keyword</label>
    <input id="keyword" type="text" placeholder='e.g. skincare routine'>
    <div class="row">
      <div><label>Scrape count</label><input id="count" type="number" value="30" min="5" max="200"></div>
      <div><label>Analyze top</label><input id="top" type="number" value="10" min="1" max="50"></div>
    </div>
    <label>Provider</label>
    <select id="provider">
      <option value="auto">auto (apify if configured)</option>
      <option value="apify">apify</option>
      <option value="tiktokapi">tiktokapi (free, fragile)</option>
      <option value="mock">mock (sample data)</option>
    </select>
    <div class="checks">
      <label><input id="transcribe" type="checkbox" checked> Download + transcribe scripts (slower)</label>
      <label><input id="llm" type="checkbox" checked> Claude analysis + playbook</label>
    </div>
    <button id="runBtn" onclick="startRun()">▶ Run analysis</button>
  </div>

  <div id="productsPanel" style="display:none">
    <div class="conn">
      <div class="st"><span class="dot" id="ttDot"></span><span id="ttState">Checking…</span></div>
      <small id="ttHint"></small>
      <div class="cbtns">
        <button id="ttConnect" onclick="connectTikTok()">Connect TikTok</button>
        <button class="sec" id="ttDisc" onclick="disconnectTikTok()" style="display:none">Disconnect</button>
      </div>
    </div>
    <div id="connlog"></div>

    <label>Country / region</label>
    <select id="pCountry"></select>
    <label>Category or keyword <span style="color:var(--dim)">— blank = overall top sellers</span></label>
    <input id="pKeyword" type="text" placeholder="e.g. skincare, kitchen gadgets">
    <div class="row">
      <div><label>Products</label><input id="pCount" type="number" value="30" min="5" max="100"></div>
      <div><label>Source</label>
        <select id="pProvider">
          <option value="tiktok_shop">live (your session)</option>
          <option value="mock">mock (sample)</option>
        </select>
      </div>
    </div>
    <div class="checks">
      <label><input id="pLlm" type="checkbox" checked> Claude product analysis</label>
    </div>
    <button id="prodBtn" onclick="startProducts()">🛒 Find top products</button>
  </div>

  <div id="log"></div>

  <h2 class="side">Reports</h2>
  <div id="reports"></div>
</aside>
<main>
  <div id="toolbar"><button id="pdfBtn" onclick="downloadPdf()">⬇ Download PDF</button></div>
  <div id="content"><div class="empty">Run an analysis or pick a report on the left.</div></div>
</main>

<div id="overlay" onclick="if(event.target===this)closeSettings()">
  <div class="modal">
    <h2>⚙ API Settings</h2>
    <div class="sub">Your personal keys — stored per account, used for your runs only.</div>

    <div class="keyrow">
      <label>Apify token (scraping)</label>
      <input id="k_apify_token" type="password" autocomplete="off">
      <div class="meta" id="m_apify_token"></div>
    </div>
    <div class="keyrow">
      <label>Anthropic API key (analysis)</label>
      <input id="k_anthropic_api_key" type="password" autocomplete="off">
      <div class="meta" id="m_anthropic_api_key"></div>
    </div>
    <div class="keyrow">
      <label>TikTok ms_token (free scraper, optional)</label>
      <input id="k_tiktok_ms_token" type="password" autocomplete="off">
      <div class="meta" id="m_tiktok_ms_token"></div>
    </div>

    <div class="actions">
      <button class="ghost" onclick="closeSettings()">Close</button>
      <button onclick="saveSettings()">Save settings</button>
    </div>
    <div class="saved" id="savedMsg">✓ Saved</div>
  </div>
</div>

<script>
const REGIONS={{ regions_json|safe }};
let polling=null, activeSlug=null, connPoll=null, mode='trends';
const KEYS=['apify_token','anthropic_api_key','tiktok_ms_token'];
const clearKeys=new Set();

function setMode(m){
  mode=m;
  document.getElementById('mTrends').classList.toggle('on',m==='trends');
  document.getElementById('mProducts').classList.toggle('on',m==='products');
  document.getElementById('trendsPanel').style.display=m==='trends'?'':'none';
  document.getElementById('productsPanel').style.display=m==='products'?'':'none';
  if(m==='products') loadTikTokStatus();
}
function populateCountries(){
  const sel=document.getElementById('pCountry');
  sel.innerHTML='';
  for(const [code,label] of REGIONS){
    const o=document.createElement('option');
    o.value=code; o.textContent=label+' ('+code+')';
    sel.appendChild(o);
  }
}
/* ---------------- tiktok session ---------------- */
async function loadTikTokStatus(){
  const s=await (await fetch('/api/tiktok/status')).json();
  const dot=document.getElementById('ttDot');
  const state=document.getElementById('ttState');
  const hint=document.getElementById('ttHint');
  const connectBtn=document.getElementById('ttConnect');
  const discBtn=document.getElementById('ttDisc');
  const clog=document.getElementById('connlog');
  if(s.capturing){
    dot.className='dot'; state.textContent='Waiting for login…';
    hint.textContent='Finish signing in inside the browser window that opened.';
    connectBtn.disabled=true; connectBtn.textContent='⏳ Browser open…';
    discBtn.style.display='none';
    clog.style.display='block'; clog.textContent=(s.log||[]).join('\n');
    clog.scrollTop=clog.scrollHeight;
    if(!connPoll) connPoll=setInterval(loadTikTokStatus,1500);
  }else{
    if(connPoll){clearInterval(connPoll);connPoll=null;}
    connectBtn.disabled=false;
    if(s.connected){
      dot.className='dot ok'; state.textContent='TikTok connected';
      hint.textContent='Your session is saved — product research will use it.';
      connectBtn.textContent='Reconnect'; discBtn.style.display='';
    }else{
      dot.className='dot'; state.textContent='Not connected';
      hint.textContent='Connect once so the scraper can see TikTok Shop as you.';
      connectBtn.textContent='Connect TikTok'; discBtn.style.display='none';
    }
    if(s.exit_code!==null && !s.connected && (s.log||[]).length){
      clog.style.display='block'; clog.textContent=(s.log||[]).join('\n');
    }
  }
}
async function connectTikTok(){
  const region=document.getElementById('pCountry').value||'US';
  const r=await fetch('/api/tiktok/connect',{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify({region})});
  if(!r.ok){alert((await r.json()).error);return}
  loadTikTokStatus();
}
async function disconnectTikTok(){
  if(!confirm('Forget the saved TikTok session on this machine?')) return;
  await fetch('/api/tiktok/disconnect',{method:'POST'});
  document.getElementById('connlog').style.display='none';
  loadTikTokStatus();
}
async function startProducts(){
  const body={keyword:val('pKeyword'),country:document.getElementById('pCountry').value,
    count:+val('pCount'),provider:document.getElementById('pProvider').value,
    llm:chk('pLlm')};
  const r=await fetch('/api/products/run',{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  if(!r.ok){alert((await r.json()).error);return}
  document.getElementById('log').style.display='block';
  setRunning(true); poll();
  polling=setInterval(poll,2000);
}

async function loadMe(){
  const u=await (await fetch('/api/me')).json();
  document.getElementById('uName').textContent=u.name||'Signed in';
  document.getElementById('uEmail').textContent=u.email||'';
  if(u.picture) document.getElementById('uPic').src=u.picture;
}
async function startRun(){
  const body={keyword:val('keyword'),count:+val('count'),top:+val('top'),
    provider:val('provider'),transcribe:chk('transcribe'),llm:chk('llm')};
  if(!body.keyword){alert('Enter a keyword');return}
  const r=await fetch('/api/run',{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  if(!r.ok){alert((await r.json()).error);return}
  document.getElementById('log').style.display='block';
  setRunning(true); poll();
  polling=setInterval(poll,2000);
}
function val(id){return document.getElementById(id).value.trim()}
function chk(id){return document.getElementById(id).checked}
function setRunning(on){
  const b=document.getElementById('runBtn');
  b.disabled=on; b.textContent=on?'⏳ Running…':'▶ Run analysis';
  const pb=document.getElementById('prodBtn');
  pb.disabled=on; pb.textContent=on?'⏳ Running…':'🛒 Find top products';
}
async function poll(){
  const s=await (await fetch('/api/status')).json();
  const log=document.getElementById('log');
  log.textContent=s.log.join('\n'); log.scrollTop=log.scrollHeight;
  if(!s.running){
    setRunning(false);
    if(polling){clearInterval(polling);polling=null;}
    const list=await loadReports();
    if(s.exit_code===0 && list.length) openReport(list[0].slug);
  }
}
async function loadReports(){
  const list=await (await fetch('/api/reports')).json();
  const el=document.getElementById('reports');
  el.innerHTML = list.length? '' : '<div class="sub">No reports yet.</div>';
  for(const r of list){
    const d=document.createElement('div');
    d.className='report-item'+(r.slug===activeSlug?' active':'');
    d.innerHTML=`${r.slug.replace(/-/g,' ')}<small>${new Date(r.mtime*1000).toLocaleString()}</small>`;
    d.onclick=()=>openReport(r.slug);
    el.appendChild(d);
  }
  return list;
}
async function openReport(slug){
  const r=await fetch('/api/report/'+slug);
  if(!r.ok) return;
  const data=await r.json();
  activeSlug=slug;
  document.getElementById('content').innerHTML=marked.parse(data.markdown);
  document.getElementById('toolbar').style.display='block';
  loadReports();
  document.querySelector('main').scrollTop=0;
}
async function downloadPdf(){
  if(!activeSlug) return;
  const btn=document.getElementById('pdfBtn');
  btn.disabled=true; btn.textContent='⏳ Generating PDF…';
  try{
    const r=await fetch('/api/report/'+activeSlug+'/pdf');
    if(!r.ok) throw new Error((await r.json()).error||'export failed');
    const blob=await r.blob();
    const a=document.createElement('a');
    a.href=URL.createObjectURL(blob);
    a.download='tiktok-report-'+activeSlug+'.pdf';
    a.click();
    URL.revokeObjectURL(a.href);
  }catch(e){alert('PDF export failed: '+e.message)}
  btn.disabled=false; btn.textContent='⬇ Download PDF';
}
/* ---------------- settings ---------------- */
async function openSettings(){
  clearKeys.clear();
  const s=await (await fetch('/api/settings')).json();
  for(const k of KEYS){
    const input=document.getElementById('k_'+k);
    const meta=document.getElementById('m_'+k);
    input.value='';
    const info=s.keys[k];
    if(info.set){
      input.placeholder='saved: '+info.masked;
      meta.innerHTML=`using your key &middot; <a onclick="clearKey('${k}')">remove</a>`;
    }else if(info.env_default){
      input.placeholder='using server default (.env)';
      meta.textContent='falls back to the server-wide key';
    }else{
      input.placeholder='not set';
      meta.textContent='no key configured';
    }
  }
  document.getElementById('savedMsg').style.display='none';
  document.getElementById('overlay').classList.add('open');
}
function clearKey(k){
  clearKeys.add(k);
  document.getElementById('k_'+k).value='';
  document.getElementById('k_'+k).placeholder='will be removed on save';
  document.getElementById('m_'+k).textContent='marked for removal';
}
function closeSettings(){document.getElementById('overlay').classList.remove('open')}
async function saveSettings(){
  const body={};
  for(const k of KEYS){
    const v=document.getElementById('k_'+k).value.trim();
    if(v) body[k]=v;
    else if(clearKeys.has(k)) body[k]=null;
  }
  const r=await fetch('/api/settings',{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  if(r.ok){
    document.getElementById('savedMsg').style.display='block';
    setTimeout(openSettings, 600);
  } else alert('Save failed');
}
/* ---------------- init ---------------- */
loadMe(); loadReports(); populateCountries();
fetch('/api/status').then(r=>r.json()).then(s=>{
  if(s.running){document.getElementById('log').style.display='block';
    setRunning(true);polling=setInterval(poll,2000);}
});
</script>
</body></html>"""


@app.get("/")
def index():
    regions = [[code, label] for code, (label, _loc, _sym) in REGIONS.items()]
    return render_template_string(PAGE, regions_json=json.dumps(regions))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5050)),
            debug=False, threaded=True)
