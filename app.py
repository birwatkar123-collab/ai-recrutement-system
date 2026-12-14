#!/usr/bin/env python3
"""
AI Recruitment System — standalone, dependency-light (Python stdlib only).

Candidate emails in -> heuristic/AI-style profiling of email + CV text ->
structured candidate database (SQLite) -> smart follow-up asking only for
missing, relevant details (never employee-ID / hire-date / termination-date
template questions) -> HR posts a vacancy with parameters -> ranked matches
with score, reasons and gaps.

Run:
    python3 app.py demo
    python3 app.py serve --port 8000
    python3 app.py intake examples/sample_candidate_email.txt
    python3 app.py list
    python3 app.py vacancy --title "Senior Physiotherapist" --profession Physiotherapist \
        --min-years 5 --specialty MSK --location Muscat --licence-country Oman
    python3 app.py match 1
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

DEFAULT_DB = "recruitment.db"

PROFESSIONS = [
    "Physiotherapist", "Occupational Therapist", "Speech Therapist",
    "Registered Nurse", "Nurse", "Doctor", "Physician", "Radiographer",
    "Pharmacist", "Dietitian", "Psychologist", "Clinical Specialist",
    "Medical Science Liaison", "Respiratory Therapist", "Lab Technician",
]
SPECIALTIES = {
    "MSK": ["msk", "musculoskeletal", "orthopaedic", "orthopedic"],
    "Neurological": ["neurological", "neurology", "stroke", "neurorehabilitation"],
    "Paediatric": ["paediatric", "pediatric", "children"],
    "Geriatric": ["geriatric", "elderly", "older person"],
    "Sports": ["sports", "sport medicine", "sports medicine"],
    "Cardiorespiratory": ["cardiorespiratory", "cardiac", "respiratory"],
    "Manual Therapy": ["manual therapy"],
    "Post-surgical": ["post-surgical", "post surgical", "post-operative", "post operative"],
    "Home Care": ["home care", "home-based", "homecare"],
    "Rehabilitation": ["rehabilitation", "rehab"],
}
LANGUAGES = ["English", "Arabic", "Hindi", "Marathi", "Malayalam", "Urdu",
             "Tamil", "Telugu", "Bengali", "French", "Spanish", "Tagalog"]
LOCATIONS = ["Muscat", "Dubai", "Abu Dhabi", "Sharjah", "Doha", "Riyadh",
             "Jeddah", "Kuwait City", "Manama", "Mumbai", "Navi Mumbai",
             "Delhi", "Bengaluru", "Chennai", "Hyderabad", "Pune", "Sohar",
             "Salalah", "Al Ain", "London", "Dublin"]
COUNTRIES = ["Oman", "UAE", "United Arab Emirates", "Qatar", "Saudi Arabia",
             "Kuwait", "Bahrain", "India", "UK", "United Kingdom", "Ireland"]

REQUIRED_FIELDS = [
    ("name", "your full name"),
    ("email", "your email address"),
    ("phone", "your phone / WhatsApp number"),
    ("profession", "your profession"),
    ("years_experience", "your total years of experience"),
    ("licence_country", "which country your professional licence is from"),
    ("licence_status", "whether your licence is currently valid"),
    ("location", "your current city / location"),
    ("relocation", "whether you are willing to relocate"),
    ("notice_period", "your notice period / earliest joining date"),
    ("languages", "languages you can work in"),
]

# Words that must never appear in a candidate follow-up. External candidates
# are not employees; asking these was the failure mode that inspired this system.
FORBIDDEN_FOLLOWUP_TERMS = ["employee id", "hire date", "termination date",
                            "service start date", "national id"]


# ---------------------------------------------------------------- profiling
def _first(patterns, text, flags=re.I):
    for p in patterns:
        m = re.search(p, text, flags)
        if m:
            return m.group(1).strip(" .,:;")
    return None


def parse_candidate(email_text: str, cv_text: str = "") -> dict:
    """Profile a candidate from an application email plus optional CV text."""
    text = (email_text or "") + "\n" + (cv_text or "")
    low = text.lower()

    email_m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)
    email = email_m.group(0) if email_m else None

    phone_m = re.search(r"\+\d{1,3}[\s-]?\d[\d\s-]{6,}\d", text)
    phone = re.sub(r"\s+", " ", phone_m.group(0)).strip() if phone_m else None

    name = _first([
        r"(?:my name is|i am|this is)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,3})",
        r"(?:regards|thanks|thank you|sincerely)[,\s]+\n?\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,3})",
        r"^name\s*:\s*(.+)$",
    ], text, flags=re.I | re.M)
    if name and name.lower() in ("a physiotherapist", "writing", "interested"):
        name = None

    profession = next((p for p in PROFESSIONS if p.lower() in low), None)
    # Prefer the longest/most specific match (e.g. Registered Nurse over Nurse).
    matches = [p for p in PROFESSIONS if p.lower() in low]
    if matches:
        profession = max(matches, key=len)

    specialties = [label for label, keys in SPECIALTIES.items()
                   if any(k in low for k in keys)]

    years = None
    ym = re.search(r"(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:experience|clinical|practice)", low)
    if not ym:
        ym = re.search(r"experience\s*(?:of|:)?\s*(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)", low)
    if ym:
        years = float(ym.group(1))
        years = int(years) if years == int(years) else years

    licence_country = None
    for c in COUNTRIES:
        if re.search(rf"\b{re.escape(c)}\b[^.\n]{{0,40}}\b(?:licence|license|moh|dha|dataflow)\b", text, re.I) or \
           re.search(rf"\b(?:licence|license|moh|dha)\b[^.\n]{{0,40}}\b{re.escape(c)}\b", text, re.I):
            licence_country = "UAE" if c == "United Arab Emirates" else c
            break
    if not licence_country and ("moh licence" in low or "moh license" in low):
        # Oman MOH is the common Gulf phrasing; only infer with Oman context.
        if "oman" in low or "muscat" in low:
            licence_country = "Oman"

    licence_status = None
    if re.search(r"(valid|active|current)[^.\n]{0,30}(licence|license)", low) or \
       re.search(r"(licence|license)[^.\n]{0,30}(valid|active|current|until|valid until)", low):
        licence_status = "valid"
    elif re.search(r"(expired|not renewed|lapsed)[^.\n]{0,30}(licence|license)", low) or \
            re.search(r"(licence|license)[^.\n]{0,30}(expired|lapsed)", low):
        licence_status = "expired"
    elif "licence" in low or "license" in low:
        licence_status = "mentioned"

    expiry = _first([r"(?:valid until|expires?(?: on)?|expiry(?: date)?[:\s]+)\s*"
                     r"(\d{1,2}[\s/-](?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s/-]\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})"], text)

    location = _first([r"(?:based in|located in|currently in|residing in|location\s*:)\s*([A-Z][A-Za-z ]+?)(?:,|\.|$|\n)"], text, flags=re.I | re.M)
    if location:
        location = location.strip()
        # Normalise to a known place if contained in the captured phrase.
        known = next((loc for loc in LOCATIONS if loc.lower() in location.lower()), None)
        location = known or location
    if not location:
        location = next((loc for loc in LOCATIONS if loc.lower() in low), None)

    relocation = None
    if re.search(r"(willing to relocate|open to relocation|can relocate|ready to relocate)", low):
        relocation = True
    elif re.search(r"(not willing to relocate|cannot relocate|no relocation)", low):
        relocation = False

    notice = _first([
        r"notice period\s*(?:is|:)?\s*([^\n.,;]+)",
        r"(?:available to join|can join|joining)\s*(?:in|within|from)?\s*([^\n.,;]+)",
        r"(\d+\s*(?:days?|weeks?|months?)\s+notice)",
        r"(immediate(?:ly)?\s*(?:joiner|available)?)",
    ], text)

    languages = [lang for lang in LANGUAGES if re.search(rf"\b{lang}\b", text, re.I)]

    return {
        "name": name, "email": email, "phone": phone,
        "profession": profession, "specialties": specialties,
        "years_experience": years,
        "licence_country": licence_country, "licence_status": licence_status,
        "licence_expiry": expiry, "location": location,
        "relocation": relocation, "notice_period": notice,
        "languages": languages, "status": "New",
        "raw_text": text.strip(),
    }


def missing_fields(profile: dict) -> list[str]:
    missing = []
    for field, _label in REQUIRED_FIELDS:
        value = profile.get(field)
        if value is None or value == "" or value == []:
            missing.append(field)
    return missing


def followup_draft(profile: dict) -> str:
    """Draft a reply asking ONLY for missing, relevant candidate details."""
    missing = missing_fields(profile)
    first = (profile.get("name") or "there").split()[0]
    if not missing:
        body = (f"Dear {first},\n\nThank you for your application. We have your "
                f"details and our HR team will review your profile against "
                f"suitable vacancies and contact you if there is a match.\n\n"
                f"Kind regards,\nRecruitment Team")
    else:
        labels = dict(REQUIRED_FIELDS)
        bullets = "\n".join(f"- {labels[f]}" for f in missing)
        body = (f"Dear {first},\n\nThank you for your application. To complete "
                f"your candidate profile, could you please share:\n\n{bullets}\n\n"
                f"Once we have these, we can match you against suitable "
                f"vacancies.\n\nKind regards,\nRecruitment Team")
    assert not any(t in body.lower() for t in FORBIDDEN_FOLLOWUP_TERMS), \
        "follow-up must never ask employee-template questions"
    return body


# ------------------------------------------------------------------ database
def connect(db_path: str = DEFAULT_DB) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS candidates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT, email TEXT UNIQUE, phone TEXT, profession TEXT,
            specialties TEXT, years_experience REAL, licence_country TEXT,
            licence_status TEXT, licence_expiry TEXT, location TEXT,
            relocation INTEGER, notice_period TEXT, languages TEXT,
            status TEXT DEFAULT 'New', raw_text TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS vacancies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT, profession TEXT, min_years REAL, specialty TEXT,
            location TEXT, licence_country TEXT, languages TEXT,
            keywords TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
    """)
    return conn


def add_candidate(conn, profile: dict) -> int:
    cur = conn.execute(
        """INSERT INTO candidates (name,email,phone,profession,specialties,
           years_experience,licence_country,licence_status,licence_expiry,
           location,relocation,notice_period,languages,status,raw_text)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(email) DO UPDATE SET
             name=excluded.name, phone=excluded.phone,
             profession=excluded.profession, specialties=excluded.specialties,
             years_experience=excluded.years_experience,
             licence_country=excluded.licence_country,
             licence_status=excluded.licence_status,
             licence_expiry=excluded.licence_expiry,
             location=excluded.location, relocation=excluded.relocation,
             notice_period=excluded.notice_period, languages=excluded.languages,
             raw_text=excluded.raw_text""",
        (profile.get("name"), profile.get("email"), profile.get("phone"),
         profile.get("profession"), json.dumps(profile.get("specialties", [])),
         profile.get("years_experience"), profile.get("licence_country"),
         profile.get("licence_status"), profile.get("licence_expiry"),
         profile.get("location"),
         None if profile.get("relocation") is None else int(profile["relocation"]),
         profile.get("notice_period"), json.dumps(profile.get("languages", [])),
         profile.get("status", "New"), profile.get("raw_text", "")))
    conn.commit()
    if cur.lastrowid:
        return cur.lastrowid
    row = conn.execute("SELECT id FROM candidates WHERE email=?",
                       (profile.get("email"),)).fetchone()
    return row["id"] if row else 0


def _candidate_row(row) -> dict:
    d = dict(row)
    d["specialties"] = json.loads(d.get("specialties") or "[]")
    d["languages"] = json.loads(d.get("languages") or "[]")
    d["relocation"] = None if d.get("relocation") is None else bool(d["relocation"])
    return d


def list_candidates(conn) -> list[dict]:
    return [_candidate_row(r) for r in
            conn.execute("SELECT * FROM candidates ORDER BY id")]


def update_candidate_status(conn, candidate_id: int, status: str) -> bool:
    allowed = {"New", "Shortlisted", "Interview", "Hired", "Rejected"}
    if status not in allowed:
        raise ValueError(f"status must be one of {sorted(allowed)}")
    cur = conn.execute("UPDATE candidates SET status=? WHERE id=?",
                       (status, candidate_id))
    conn.commit()
    return cur.rowcount > 0


def add_vacancy(conn, vacancy: dict) -> int:
    cur = conn.execute(
        """INSERT INTO vacancies (title,profession,min_years,specialty,
           location,licence_country,languages,keywords) VALUES (?,?,?,?,?,?,?,?)""",
        (vacancy.get("title"), vacancy.get("profession"),
         vacancy.get("min_years"), vacancy.get("specialty"),
         vacancy.get("location"), vacancy.get("licence_country"),
         json.dumps(vacancy.get("languages", [])),
         json.dumps(vacancy.get("keywords", []))))
    conn.commit()
    return cur.lastrowid


def list_vacancies(conn) -> list[dict]:
    out = []
    for r in conn.execute("SELECT * FROM vacancies ORDER BY id"):
        d = dict(r)
        d["languages"] = json.loads(d.get("languages") or "[]")
        d["keywords"] = json.loads(d.get("keywords") or "[]")
        out.append(d)
    return out


# ------------------------------------------------------------------ matching
def match_candidate(vacancy: dict, candidate: dict) -> dict:
    """Score 0-100 with human-readable reasons and gaps."""
    score, reasons, gaps = 0, [], []

    if vacancy.get("profession"):
        if (candidate.get("profession") or "").lower() == vacancy["profession"].lower():
            score += 25; reasons.append(f"Profession matches: {candidate['profession']}")
        else:
            gaps.append(f"Profession is {candidate.get('profession') or 'unknown'}, "
                        f"vacancy needs {vacancy['profession']}")
    else:
        score += 25

    min_years = vacancy.get("min_years") or 0
    years = candidate.get("years_experience")
    if years is not None and years >= min_years:
        score += 20; reasons.append(f"{years} years experience (needs {min_years}+)")
    elif years is not None:
        score += int(20 * years / min_years) if min_years else 20
        gaps.append(f"Only {years} years experience (needs {min_years}+)")
    else:
        gaps.append("Years of experience unknown")

    if vacancy.get("specialty"):
        specs = [s.lower() for s in candidate.get("specialties", [])]
        if vacancy["specialty"].lower() in specs:
            score += 20; reasons.append(f"Specialty matches: {vacancy['specialty']}")
        else:
            gaps.append(f"No {vacancy['specialty']} specialty on profile")
    else:
        score += 20

    if vacancy.get("location"):
        if (candidate.get("location") or "").lower() == vacancy["location"].lower():
            score += 15; reasons.append(f"Based in {candidate['location']}")
        elif candidate.get("relocation"):
            score += 10; reasons.append(
                f"Based in {candidate.get('location') or 'elsewhere'}, willing to relocate")
        else:
            gaps.append(f"Based in {candidate.get('location') or 'unknown location'}, "
                        f"vacancy in {vacancy['location']}")
    else:
        score += 15

    if vacancy.get("licence_country"):
        if (candidate.get("licence_country") or "").lower() == vacancy["licence_country"].lower() \
                and candidate.get("licence_status") == "valid":
            score += 10; reasons.append(
                f"Valid {candidate['licence_country']} licence"
                + (f" until {candidate['licence_expiry']}" if candidate.get("licence_expiry") else ""))
        elif (candidate.get("licence_country") or "").lower() == vacancy["licence_country"].lower():
            score += 5; gaps.append(
                f"{vacancy['licence_country']} licence status is "
                f"{candidate.get('licence_status') or 'unconfirmed'}")
        else:
            gaps.append(f"No valid {vacancy['licence_country']} licence on profile")
    else:
        score += 10

    wanted = [l.lower() for l in vacancy.get("languages", [])]
    if wanted:
        have = [l.lower() for l in candidate.get("languages", [])]
        hit = [l for l in wanted if l in have]
        score += round(10 * len(hit) / len(wanted))
        if hit:
            reasons.append("Languages: " + ", ".join(hit))
        if len(hit) < len(wanted):
            gaps.append("Missing languages: " +
                        ", ".join(l for l in wanted if l not in have))
    else:
        score += 10

    keywords = [k.lower() for k in vacancy.get("keywords", [])]
    if keywords:
        raw = (candidate.get("raw_text") or "").lower()
        hit = [k for k in keywords if k in raw]
        if hit:
            reasons.append("Keywords found: " + ", ".join(hit))

    return {"candidate_id": candidate.get("id"), "name": candidate.get("name"),
            "score": min(score, 100), "reasons": reasons, "gaps": gaps,
            "candidate": candidate}


def match_vacancy(vacancy: dict, candidates: list[dict]) -> list[dict]:
    ranked = [match_candidate(vacancy, c) for c in candidates]
    return sorted(ranked, key=lambda m: m["score"], reverse=True)


# ------------------------------------------------------------------ web UI
INDEX_HTML = """<!doctype html><html><head><meta charset=utf-8>
<title>AI Recruitment System</title>
<style>body{font-family:system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem}
textarea,input,select{width:100%;margin:.3rem 0;padding:.5rem}button{padding:.6rem 1.2rem}
.card{border:1px solid #ccc;border-radius:8px;padding:1rem;margin:.6rem 0}pre{white-space:pre-wrap}</style>
</head><body><h1>AI Recruitment System</h1>
<h2>1. Candidate intake (paste application email + CV text)</h2>
<textarea id=email rows=10 placeholder="Paste candidate email here..."></textarea>
<button onclick=intake()>Analyse &amp; add candidate</button><pre id=intakeOut></pre>
<h2>2. Candidates</h2><button onclick=loadCandidates()>Refresh</button><div id=candidates></div>
<h2>3. Post vacancy &amp; match</h2>
<input id=vTitle placeholder="Title e.g. Senior Physiotherapist">
<input id=vProfession placeholder="Profession e.g. Physiotherapist">
<input id=vYears type=number placeholder="Minimum years">
<input id=vSpecialty placeholder="Specialty e.g. MSK">
<input id=vLocation placeholder="Location e.g. Muscat">
<input id=vLicence placeholder="Licence country e.g. Oman">
<button onclick=match()>Post vacancy &amp; find matches</button><div id=matches></div>
<script>
async function post(u,b){let r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)});return r.json()}
async function intake(){let d=await post('/api/intake',{email:email.value});
 intakeOut.textContent=JSON.stringify(d,null,2);loadCandidates()}
async function loadCandidates(){let d=await (await fetch('/api/candidates')).json();
 candidates.innerHTML=d.map(c=>`<div class=card><b>${c.name||'Unknown'}</b> — ${c.profession||''},
 ${c.years_experience??'?'} yrs, ${c.location||''}, licence ${c.licence_country||'?'} (${c.licence_status||'?'})
 <br>${(c.specialties||[]).join(', ')} | ${(c.languages||[]).join(', ')} | Status: ${c.status}</div>`).join('')||'No candidates yet.'}
async function match(){let v={title:vTitle.value,profession:vProfession.value,min_years:+vYears.value||0,
 specialty:vSpecialty.value,location:vLocation.value,licence_country:vLicence.value,languages:[],keywords:[]};
 let d=await post('/api/match',{vacancy:v});
 matches.innerHTML=d.map(m=>`<div class=card><b>${m.name||'Unknown'} — ${m.score}%</b>
 <br>✓ ${m.reasons.join('<br>✓ ')}${m.gaps.length?'<br>Gap: '+m.gaps.join('<br>Gap: '):''}</div>`).join('')||'No candidates.'}
loadCandidates();
</script></body></html>"""


def make_handler(db_path):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else \
                (body if isinstance(body, str) else json.dumps(body)).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _json(self):
            length = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(length) or b"{}")

        def do_GET(self):
            path = urlparse(self.path).path
            conn = connect(db_path)
            try:
                if path == "/":
                    self._send(200, INDEX_HTML, "text/html; charset=utf-8")
                elif path == "/api/candidates":
                    self._send(200, list_candidates(conn))
                elif path == "/api/vacancies":
                    self._send(200, list_vacancies(conn))
                else:
                    self._send(404, {"error": "not found"})
            finally:
                conn.close()

        def do_POST(self):
            path = urlparse(self.path).path
            conn = connect(db_path)
            try:
                data = self._json()
                if path == "/api/intake":
                    profile = parse_candidate(data.get("email", ""),
                                              data.get("cv", ""))
                    profile["id"] = add_candidate(conn, profile)
                    self._send(201, {"profile": profile,
                                     "missing_fields": missing_fields(profile),
                                     "followup_draft": followup_draft(profile)})
                elif path == "/api/vacancies":
                    vid = add_vacancy(conn, data)
                    self._send(201, {"id": vid})
                elif path == "/api/match":
                    vacancy = data.get("vacancy", data)
                    if data.get("save", True):
                        vacancy["id"] = add_vacancy(conn, vacancy)
                    self._send(200, match_vacancy(vacancy, list_candidates(conn)))
                elif path == "/api/candidates/status":
                    ok = update_candidate_status(conn, data["id"], data["status"])
                    self._send(200 if ok else 404, {"ok": ok})
                else:
                    self._send(404, {"error": "not found"})
            except Exception as exc:  # keep API errors JSON-shaped
                self._send(400, {"error": str(exc)})
            finally:
                conn.close()

        def log_message(self, *args):
            pass
    return Handler


def serve(db_path=DEFAULT_DB, port=8000):
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(db_path))
    print(f"AI Recruitment System at http://127.0.0.1:{port}")
    server.serve_forever()


# ---------------------------------------------------------------------- CLI
SAMPLE_EMAIL = """Subject: Application for Senior Physiotherapist

Dear HR Team,
My name is Aisha Rahman. I am a physiotherapist with 6 years of experience
in MSK and orthopaedic rehabilitation. I am based in Muscat, Oman and hold a
valid Oman MOH licence valid until 10 Jan 2028. I speak English, Arabic and
Hindi. I am willing to relocate within Oman. My notice period is 30 days.
Email: aisha.rahman@example.com, Phone: +968 9000 1234.
Regards,
Aisha Rahman
"""


def main(argv=None):
    parser = argparse.ArgumentParser(description="AI Recruitment System")
    parser.add_argument("--db", default=DEFAULT_DB)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("demo")
    p = sub.add_parser("intake"); p.add_argument("file")
    sub.add_parser("list")
    p = sub.add_parser("vacancy")
    p.add_argument("--title", required=True); p.add_argument("--profession")
    p.add_argument("--min-years", type=float, default=0)
    p.add_argument("--specialty"); p.add_argument("--location")
    p.add_argument("--licence-country"); p.add_argument("--languages", default="")
    p = sub.add_parser("match"); p.add_argument("vacancy_id", type=int)
    p = sub.add_parser("serve"); p.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    conn = connect(args.db)

    if args.cmd == "demo":
        profile = parse_candidate(SAMPLE_EMAIL)
        profile["id"] = add_candidate(conn, profile)
        print(json.dumps(profile, indent=2))
        print("\nFollow-up draft:\n" + followup_draft(profile))
        vacancy = {"title": "Senior Physiotherapist", "profession": "Physiotherapist",
                   "min_years": 5, "specialty": "MSK", "location": "Muscat",
                   "licence_country": "Oman", "languages": ["English", "Arabic"]}
        vacancy["id"] = add_vacancy(conn, vacancy)
        print("\nMatches:")
        for m in match_vacancy(vacancy, list_candidates(conn)):
            print(f"  {m['name']}: {m['score']}%  reasons={m['reasons']} gaps={m['gaps']}")
    elif args.cmd == "intake":
        profile = parse_candidate(Path(args.file).read_text())
        profile["id"] = add_candidate(conn, profile)
        print(json.dumps({"profile": profile,
                          "missing_fields": missing_fields(profile),
                          "followup_draft": followup_draft(profile)}, indent=2))
    elif args.cmd == "list":
        print(json.dumps(list_candidates(conn), indent=2))
    elif args.cmd == "vacancy":
        vacancy = {"title": args.title, "profession": args.profession,
                   "min_years": args.min_years, "specialty": args.specialty,
                   "location": args.location,
                   "licence_country": args.licence_country,
                   "languages": [l.strip() for l in args.languages.split(",") if l.strip()]}
        print(f"Vacancy id: {add_vacancy(conn, vacancy)}")
    elif args.cmd == "match":
        vacancies = {v["id"]: v for v in list_vacancies(conn)}
        if args.vacancy_id not in vacancies:
            print("Vacancy not found", file=sys.stderr); return 1
        for m in match_vacancy(vacancies[args.vacancy_id], list_candidates(conn)):
            print(f"{m['name']}: {m['score']}%  reasons={m['reasons']} gaps={m['gaps']}")
    elif args.cmd == "serve":
        conn.close(); serve(args.db, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
