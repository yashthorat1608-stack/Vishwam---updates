"""Vishwam Updates: posts new official counselling notices (PDF) to a Telegram group.
Secrets come only from the environment: BOT_TOKEN, CHAT_ID. Never write them here."""
import json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urldefrag, urljoin, urlparse
import requests
from bs4 import BeautifulSoup

# (name, page, filter). filter=True: the site also carries unrelated notices,
# so only NEET / MBBS / BDS / AYUSH type titles are posted.
SITES = [
    ("MCC (All India MBBS/BDS)", "https://mcc.nic.in/document-category/current-events/", False),
    ("AACCC UG (AYUSH)", "https://aaccc.gov.in/news-events-ug/", False),
    ("AACCC (AYUSH)", "https://aaccc.gov.in/", False),
    ("NTA NEET UG", "https://neet.nta.nic.in/", False),
    ("Maharashtra CET Cell", "https://cetcell.mahacet.org/notices/", True),
    ("Karnataka KEA", "https://cetonline.karnataka.gov.in/kea/", True),
    ("Andaman & Nicobar", "https://collegeadmission.andaman.gov.in", True),
    ("Andhra Pradesh", "https://drntr.uhsap.in", True),
    ("Arunachal Pradesh", "https://apdhte.nic.in", True),
    ("Assam", "https://dme.assam.gov.in", True),
    ("Bihar", "https://bceceboard.bihar.gov.in", True),
    ("Chandigarh", "https://gmch.gov.in", True),
    ("Chhattisgarh", "http://www.cgdme.in", True),
    ("Dadra & Nagar Haveli", "https://dnh.gov.in", True),
    ("Delhi (GGSIPU)", "https://ipu.ac.in", True),
    ("Goa", "https://dte.goa.gov.in", True),
    ("Gujarat", "https://www.medadmgujarat.org", True),
    ("Haryana", "https://uhsrugcounselling.com", True),
    ("Haryana AYUSH", "https://skau.ac.in", True),
    ("Himachal Pradesh", "https://amruhp.ac.in", True),
    ("Jammu & Kashmir", "https://jkbopee.gov.in", True),
    ("Jharkhand", "https://jceceb.jharkhand.gov.in", True),
    ("Kerala", "https://cee.kerala.gov.in", True),
    ("Madhya Pradesh", "https://dme.mponline.gov.in", True),
    ("Madhya Pradesh AYUSH", "https://ayush.mponline.gov.in/Portal/Services/AYUSH/UG_STATE/Profile/Instructions.aspx?tab=tab4", True),
    ("Manipur", "http://manipurhealthdirectorate.mn.gov.in", True),
    ("Meghalaya (NEIGRIHMS)", "https://neigrihms.gov.in", True),
    ("Mizoram", "https://highereducation.mizoram.gov.in", True),
    ("Nagaland", "https://nagaland.gov.in", True),
    ("Odisha", "https://ojee.nic.in", True),
    ("Puducherry", "https://centacpuducherry.in", True),
    ("Punjab", "https://bfuhs.ac.in", True),
    ("Rajasthan", "https://rajugneet.gov.in", True),
    ("Sikkim", "https://sikkimhrdd.org", True),
    ("Tamil Nadu", "https://tnmedicalselection.org", True),
    ("Telangana", "https://knruhs.telangana.gov.in", True),
    ("Tripura", "https://dme.tripura.gov.in", True),
    ("Uttar Pradesh", "https://upneet.gov.in/NewandNotification.aspx", True),
    ("Uttar Pradesh AYUSH", "https://upayushcounseling.upsdc.gov.in/defaultUG.aspx", True),
    ("Uttarakhand", "https://hnbumu.ac.in", True),
    ("West Bengal", "https://wbmcc.nic.in", True),
]

STATE = os.environ.get("STATE_FILE", "state.json")
API = os.environ.get("TG_API", "https://api.telegram.org")
TOKEN = os.environ.get("BOT_TOKEN", "").strip()
MAX_FILE = 49 * 1024 * 1024      # Telegram bots can upload at most 50 MB
MAX_PER_SITE = 10                # per run; the rest follow in the next run
FAIL_ALERT = 12                  # consecutive failed runs before telling the group
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/130.0 Safari/537.36",
           "Accept-Language": "en-IN,en;q=0.9"}
TOPIC = re.compile(r"neet|mbbs|\bbds\b|bams|bhms|bums|ayush|ayurved|hom(o|oe)opath|medical|"
                   r"counsel|stray|mop.?up|allotment|seat.?matrix|merit.?list|ug.?med", re.I)
DULL = re.compile(r"^(view|download|click here|read more|pdf|here|new|open|english|hindi)?"
                  r"[\s\d.()\[\]kmb:-]*$", re.I)
class TelegramError(Exception): pass


def tg(method, files=None, **data):
    """Errors never include the request URL, because that holds the token."""
    for _ in range(4):
        try:
            r = requests.post(f"{API}/bot{TOKEN}/{method}", data=data, files=files, timeout=120)
            body = r.json()
        except (requests.RequestException, ValueError) as e:
            raise TelegramError(f"{method}: {type(e).__name__}") from None
        if body.get("ok"):
            time.sleep(float(os.environ.get("PAUSE", "3.1")))   # group limit: 20 a minute
            return body["result"]
        wait = body.get("parameters", {}).get("retry_after")
        if not wait:
            raise TelegramError(f"{method}: {body.get('description')}")
        time.sleep(min(int(wait) + 1, 60))
    raise TelegramError(f"{method}: rate limited")


def title_of(a, url):
    text = " ".join(a.get_text(" ", strip=True).split())
    if DULL.match(text):
        box = a.find_parent(["tr", "li", "p"])
        near = " ".join(box.get_text(" ", strip=True).split()) if box else ""
        text = near if near and not DULL.match(near) else (a.get("title") or "")
    if DULL.match(text) or text.lower().startswith("click here"):
        text = unquote(urlparse(url).path.rsplit("/", 1)[-1])
    return text[:300]


def extract(html, page, filtered):
    found = {}
    soup = BeautifulSoup(html, "html.parser")
    base = soup.find("base", href=True)
    root = urljoin(page, base["href"]) if base else page
    for a in soup.find_all("a", href=True):
        try:
            url = urldefrag(urljoin(root, a["href"].strip()))[0]
            p = urlparse(url)
        except ValueError:
            continue
        if p.scheme not in ("http", "https") or ".pdf" not in (p.path + "?" + p.query).lower():
            continue
        title = title_of(a, url)
        if filtered and not TOPIC.search(title + " " + unquote(p.path.rsplit("/", 1)[-1])):
            continue
        found.setdefault(url, title)
    return found


def get_page(site):
    name, page, filtered = site
    error = ""
    for attempt in range(2):
        try:
            r = requests.get(page, headers=HEADERS, timeout=(15, 40))
            r.raise_for_status()
            return name, extract(r.content, r.url, filtered), ""
        except Exception as e:
            error = type(e).__name__
            code = getattr(getattr(e, "response", None), "status_code", None)
            error += f" {code}" if code else ""
            time.sleep(1)
    return name, None, error


def get_pdf(url):
    try:
        with requests.get(url, headers=HEADERS, timeout=(15, 60), stream=True) as r:
            r.raise_for_status()
            data = bytearray()
            for chunk in r.iter_content(65536):
                data += chunk
                if len(data) > MAX_FILE:
                    return None
        return bytes(data) if b"%PDF" in data[:1024] else None
    except requests.RequestException:
        return None


def post(chat, name, title, url):
    caption = f"🔔 {name}\n\n{title}\n\n🔗 {url}"
    pdf = get_pdf(url)
    if pdf:
        fname = re.sub(r"[^\w.-]+", "_", unquote(urlparse(url).path.rsplit("/", 1)[-1])) or "notice"
        fname = fname[-80:] if fname.lower().endswith(".pdf") else fname[:76] + ".pdf"
        try:
            tg("sendDocument", chat_id=chat, caption=caption[:1024],
               files={"document": (fname, pdf, "application/pdf")})
            return
        except TelegramError as e:
            print("  file refused, sending the link:", e)
    tg("sendMessage", chat_id=chat, text=caption[:4000])


def tell_group_id():
    """CHAT_ID is not set yet: post each group's own id inside that group."""
    groups = {}
    for u in tg("getUpdates", timeout=0):
        msg = u.get("message") or u.get("my_chat_member") or {}
        c = msg.get("chat", {})
        if c.get("type") in ("group", "supergroup"):
            groups[c["id"]] = msg.get("migrate_to_chat_id", c["id"])
    for gid in set(groups.values()):
        try:
            tg("sendMessage", chat_id=gid,
               text=f"✅ बॉट जोडला गेला.\nया ग्रुपचा CHAT_ID:\n{gid}\n\nहा आकडा GitHub च्या Secrets मध्ये CHAT_ID नावाने टाका.")
        except TelegramError as e:
            print("could not post the id:", e)
    print("Group id posted in the group." if groups else
          "No group found. Send /id in the group, then run this again.")
    return bool(groups)


def save(state):
    with open(STATE + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(STATE + ".tmp", STATE)


def main():
    if not TOKEN:
        sys.exit("BOT_TOKEN secret is missing.")
    chat = os.environ.get("CHAT_ID", "").strip()
    if not chat:
        sys.exit(0 if tell_group_id() else 1)
    state = {}
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            state = json.load(f)
    first = not state
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(get_page, SITES))
    everywhere = {u for s in state.values() for u in s.get("seen", [])}
    ok, bad, empty, problem = [], [], [], False
    for name, links, error in results:
        s = state.setdefault(name, {"seen": [], "fails": 0, "ready": False})
        if links is None:
            s["fails"] += 1
            bad.append(name)
            print(f"FAIL  {name}: {error}")
            if s["fails"] == FAIL_ALERT and not first:
                try:
                    tg("sendMessage", chat_id=chat, text=f"⚠️ {name} ची वेबसाइट सध्या बॉटला उघडत नाही. ती स्वतः तपासा.")
                except TelegramError as e:
                    print("  alert not sent:", e)
            continue
        s["fails"] = 0
        (ok if links else empty).append(name)
        print(f"{'OK   ' if links else 'EMPTY'} {name}: {len(links)} PDFs")
        if not s["ready"]:
            # Old notices are only remembered. A page with no PDFs is not a baseline.
            if links:
                s["seen"], s["ready"] = list(links), True
                everywhere.update(links)
            continue
        new = [u for u in links if u not in s["seen"]]
        # Pages list the newest first, so post from the bottom up.
        sent = 0
        for u in reversed(new):
            if u not in everywhere:
                if sent >= MAX_PER_SITE:
                    break
                try:
                    post(chat, name, links[u], u)
                    sent += 1
                except TelegramError as e:
                    print("  not sent, will retry next run:", e)
                    problem = True
                    break
            s["seen"].append(u)
            everywhere.add(u)
            save(state)
        # Keep everything still on the page, plus recent history.
        s["seen"] = [u for u in s["seen"][:-1500] if u in links] + s["seen"][-1500:]
    if first:
        text = f"✅ Vishwam Updates सुरू झाला.\n\nनोटीस सापडल्या: {len(ok)} वेबसाइट"
        if empty:
            text += "\n\nउघडल्या, पण PDF सापडली नाही: " + ", ".join(empty)
        if bad:
            text += "\n\nउघडल्या नाहीत: " + ", ".join(bad)
        tg("sendMessage", chat_id=chat, text=(text + "\n\nआता नवीन नोटीस आली की इथे येईल.")[:4000])
    save(state)
    if problem:
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except TelegramError as e:
        sys.exit(f"Telegram error: {e}")
