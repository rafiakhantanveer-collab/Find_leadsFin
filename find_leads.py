"""
LEAD FINDER (runs on GitHub)
1. Reads your Settings from your Google Sheet (through your secret link)
2. Asks Groq to search the web for new leads
3. Turns the research into a clean list
4. Asks Groq to draft a short outreach email for each lead
5. Sends the leads and drafts back to your Sheet
Secrets it needs (set in GitHub: Settings > Secrets and variables > Actions):
SHEET_URL your Apps Script Web app URL (ends in /exec)
SHEET_SECRET the secret you saved in Script Properties
GROQ_API_KEY your Groq key (starts with gsk_)
"""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
import requests
SHEET_URL = os.environ.get("SHEET_URL", "").strip()
SHEET_SECRET = os.environ.get("SHEET_SECRET", "").strip()
GROQ_KEY = os.environ.get("GROQ_API_KEY", "").strip()
MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-20b")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
PKT = timezone(timedelta(hours=5))
def stop(message):
"""Print a clear error and end the run."""
print("ERROR: " + message)
sys.exit(1)
# ---------------------------------------------------------------
# 1. Talk to your Google Sheet
# ---------------------------------------------------------------
def get_settings():
"""Reads your Settings and the companies you already have."""
r = requests.get(SHEET_URL, params={"secret": SHEET_SECRET}, timeout=60)
if r.status_code != 200: Densight Labs · AI Workflow Workshop · Page 5
stop(f"Sheet link returned {r.status_code}. Check SHEET_URL.")
try:
data = r.json()
except ValueError:
stop("Sheet link did not return data. Check that SHEET_URL ends in /exec "
"and that Who has access is set to Anyone.")
if not data.get("ok"):
stop("Sheet refused the request: " + str(data.get("error")) + ". Check SHEET_SECRET.")
return data.get("settings", {}), data.get("companies", [])
def send_to_sheet(leads):
"""Adds the leads to your Leads tab."""
r = requests.post(SHEET_URL, json={"secret": SHEET_SECRET, "leads": leads}, timeout=60)
try:
data = r.json()
except ValueError:
stop(f"Sheet did not accept the leads (status {r.status_code}).")
if not data.get("ok"):
stop("Sheet refused the leads: " + str(data.get("error")))
return data.get("added", 0)
# ---------------------------------------------------------------
# 2. Talk to Groq
# ---------------------------------------------------------------
def ask_groq(system, user, search=False, max_tokens=1500):
"""Sends one request to Groq and returns the text of the answer."""
body = {
"model": MODEL,
"messages": [
{"role": "system", "content": system},
{"role": "user", "content": user},
],
"temperature": 0.3,
"max_completion_tokens": 4000 if search else max_tokens,
}
if search:
body["tools"] = [{"type": "browser_search"}]
body["tool_choice"] = "required"
body["reasoning_effort"] = "low"
headers = {"Authorization": "Bearer " + GROQ_KEY}
for attempt in range(5):
r = requests.post(GROQ_URL, json=body, headers=headers, timeout=180)
if r.status_code == 429:
print("Groq says: " + r.text[:300])
if "tokens per day" in r.text:
stop("Groq's free DAILY limit is used up for this model. "
"Wait until tomorrow, switch GROQ_MODEL to another model, or add billing in Groq.")
try:
wait = float(r.headers.get("retry-after", 30))
except ValueError:
wait = 30
wait = min(max(wait, 15), 65)
print(f"Waiting {int(wait)} seconds (try {attempt + 1} of 5)...")
time.sleep(wait)
continue
if r.status_code != 200:
stop(f"Groq error {r.status_code}: {r.text[:300]}")
return r.json()["choices"][0]["message"].get("content") or ""
stop("Groq is still busy after 5 tries. Wait a few minutes and run again.")
def pull_json(text, opener):
"""Finds the first valid JSON list [..] or object {..} inside the AI reply."""
decoder = json.JSONDecoder()
pos = text.find(opener)
while pos != -1: Densight Labs · AI Workflow Workshop · Page 6
try:
value, _ = decoder.raw_decode(text[pos:])
return value
except ValueError:
pos = text.find(opener, pos + 1)
return None
# ---------------------------------------------------------------
# 3. Find leads
# ---------------------------------------------------------------
def find_leads(settings, companies):
context = str(settings.get("Lead context", "")).strip()
if not context:
stop('Fill in "Lead context" in your Settings tab.')
location = str(settings.get("Location", "") or "anywhere").strip()
try:
count = min(int(settings.get("How many leads") or 3), 5)
except ValueError:
count = 3
skip = ""
if companies:
skip = "Do NOT include these companies, I already have them: " + ", ".join(companies) + "\n"
user = (
f"Find {count} leads that match this description:\n{context}\n\n"
f"Location: {location}\n{skip}"
)
# Step 1: search the web and write plain notes
print(f"Searching the web for {count} leads...")
notes = ask_groq(
"You are a careful B2B lead researcher. Use browser search to find REAL people or businesses. "
"Only use contact details publicly listed on an official website, directory or professional profile. "
"Never guess or invent an email, phone number or link. Write plain notes, one lead per paragraph, "
"with: name, role, company, email, phone, LinkedIn, website, location, 2 lines of details, "
"why they fit, and the source URL. Write 'not found' for anything you cannot find.",
user,
search=True,
)
if not notes.strip():
stop("The search returned nothing. Run the workflow again.")
# Step 2: turn the notes into clean JSON (no search)
print("Turning the research into a clean list...")
structured = ask_groq(
"You convert research notes into JSON. Reply with ONLY a JSON array, no other text. "
"Use an empty string for 'not found'. Never add facts that are not in the notes.",
"Convert these notes into a JSON array. Each item must have exactly these keys:\n"
'{"name": "", "role": "", "company": "", "email": "", "phone": "", "linkedin": "", '
'"website": "", "location": "", "details": "", "why_fit": "", "source": ""}\n\n'
"NOTES:\n" + notes,
max_tokens=3000,
)
leads = pull_json(structured, "[")
if not isinstance(leads, list):
print("RAW REPLY (first 800 characters):")
print(structured[:800])
stop("Could not read leads from the AI reply. Run the workflow again.")
# Keep only real entries, and drop companies you already have
have = {c.strip().lower() for c in companies}
fresh = []
for lead in leads:
if not isinstance(lead, dict) or not (lead.get("name") or lead.get("company")): Densight Labs · AI Workflow Workshop · Page 7
continue
company = str(lead.get("company", "")).strip().lower()
if company and company in have:
continue
have.add(company)
fresh.append(lead)
return fresh
# ---------------------------------------------------------------
# 4. Draft an email for each lead
# ---------------------------------------------------------------
def draft_email(lead, settings):
system = (
"You write short, warm, specific outreach emails. Rules: under 120 words, "
"mention one real detail about the lead, make one clear and easy ask, "
"never invent facts about the sender or the lead, no hype words. "
'Reply with ONLY a JSON object: {"subject": "", "body": ""}'
)
user = (
"About me: " + str(settings.get("About me", "")) + "\n"
"What I am looking for: " + str(settings.get("Lead context", "")) + "\n"
"Sign off with: " + str(settings.get("Signature", "")) + "\n\n"
"Write an email to this lead:\n" + json.dumps(lead, ensure_ascii=False)
)
email = pull_json(ask_groq(system, user, max_tokens=1200), "{")
if not isinstance(email, dict):
return "", ""
return str(email.get("subject", "")), str(email.get("body", ""))
# ---------------------------------------------------------------
# Run everything
# ---------------------------------------------------------------
def main():
if not (SHEET_URL and SHEET_SECRET and GROQ_KEY):
stop("Missing a secret. Add SHEET_URL, SHEET_SECRET and GROQ_API_KEY in GitHub.")
settings, companies = get_settings()
print(f"Read your Settings. You already have {len(companies)} companies.")
leads = find_leads(settings, companies)
if not leads:
print("No new leads this time. Try a broader Lead context.")
return
print(f"Found {len(leads)} new lead(s). Drafting emails...")
now = datetime.now(PKT).strftime("%Y-%m-%d %H:%M")
for lead in leads:
subject, body = draft_email(lead, settings)
lead["subject"], lead["draft"] = subject, body
lead["found_at"] = now
lead["status"] = "Draft ready" if body else "New"
print(" - " + str(lead.get("name") or "") + " at " + str(lead.get("company") or ""))
added = send_to_sheet(leads)
print(f"Done: {added} lead(s) added to your Sheet.")
if __name__ == "__main__":
main()
