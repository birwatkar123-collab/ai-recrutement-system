# AI Recruitment System

An AI-enabled recruitment system for healthcare hiring, inspired by a real
candidate experience: a candidate emailed a large company's HR mailbox about a
clinical specialist role and received a standard *employee* identity-verification
template (employee ID, hire date, termination date) that did not apply to an
external applicant.

This system fixes that flow.

## How it works

1. **Candidate emails in** — a candidate sends an application email (with CV
   attached) to a dedicated recruitment mailbox.
2. **AI profiles the candidate** — the email and CV are analysed and structured
   into a profile: profession, specialty, years of experience, licence
   country/status, location, relocation willingness, notice period, languages,
   and contact details.
3. **Smart follow-up** — if key details are missing, the system drafts a reply
   asking only for those details. External candidates are never asked employee
   questions.
4. **Candidate database** — profiles are stored in a searchable database with a
   status pipeline: New → Shortlisted → Interview → Hired / Rejected.
5. **Vacancy matching** — HR posts a vacancy with parameters (profession,
   minimum experience, specialty, location, licence, languages, keywords) and
   instantly gets ranked candidate matches with a score, the reasons for the
   match, and any gaps.

## Why healthcare / Gulf hiring

Licence status, DataFlow verification, and location filter out most candidates
early in Gulf healthcare hiring. Structuring those fields at intake means HR
searches on the parameters that actually decide eligibility.

## Status

- Standalone runnable implementation in this repository (`app.py`, Python
  standard library only — no dependencies to install): candidate intake
  profiling, missing-detail reply drafts, SQLite candidate database, vacancy
  matching with ranked scores, CLI and a small web UI.
- Next: connect a real recruitment mailbox for automatic intake.

## Run it

Requires Python 3.10+ only.

```bash
python3 app.py demo                 # profile the sample candidate + match a vacancy
python3 app.py serve --port 8000    # web UI at http://127.0.0.1:8000
python3 app.py intake examples/sample_candidate_email.txt
python3 app.py list
python3 app.py vacancy --title "Senior Physiotherapist" \
    --profession Physiotherapist --min-years 5 --specialty MSK \
    --location Muscat --licence-country Oman --languages English,Arabic
python3 app.py match 1
python3 -m unittest discover -s tests -v
```

The database is a local SQLite file (`recruitment.db` by default, `--db` to
change). The web UI also exposes a JSON API: `POST /api/intake`,
`GET /api/candidates`, `POST /api/vacancies`, `POST /api/match`,
`POST /api/candidates/status`.

## Roadmap

- [ ] Dedicated recruitment mailbox intake (email + CV attachments)
- [ ] CV parsing (PDF/DOCX) alongside email analysis
- [x] Candidate profile database with search and status pipeline
- [x] Vacancy posting with parameter-based ranked matching
- [x] Reply drafts that ask only for missing, relevant details
- [ ] Licence/DataFlow status tracking per candidate

## License

This project is licensed under the MIT License — see the [LICENSE](LICENSE) file for details.

Copyright (c) 2026 Gaurav Birwatkar
