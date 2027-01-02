"""Vishwam Updates: posts new official counselling notices (PDF) to a Telegram group.
Secrets come only from the environment: BOT_TOKEN, CHAT_ID. Never write them here."""
import hashlib, json, os, re, socket, ssl, sys, time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urldefrag, urljoin, urlparse
import xml.etree.ElementTree as ET

import requests
from requests.adapters import HTTPAdapter
from bs4 import BeautifulSoup

# (name, page, filter). filter=True: the site also carries unrelated notices,
# so only NEET / MBBS / BDS / AYUSH type titles are posted.
# Every site is watched for PDFs and for form/result/schedule links that are not PDFs.
# Optional 4th value: "text" = also watch notices written as plain text, "follow" = also open the
# site's own NEET / AYUSH pages.
SITES = [
    ("MCC (All India MBBS/BDS)", "https://mcc.nic.in/document-category/current-events/", False),
    ("AACCC UG (AYUSH)", "https://aaccc.gov.in/news-events-ug/", False),
    ("AACCC (AYUSH)", "https://aaccc.gov.in/", False, "text"),
    ("MCC UG News", "https://mcc.nic.in/ug-medical-counselling/", False, "text"),
    ("MCC PG News", "https://mcc.nic.in/pg-medical-counselling/", False, "text"),
    ("AACCC PG (AIAPGET)", "https://aaccc.gov.in/news-events-pg/", False),
    ("NBEMS NEET PG", "https://natboard.edu.in/viewnbeexam?exam=neetpg", False, "text"),
    ("NTA NEET UG", "https://neet.nta.nic.in/", False, "text"),
    ("NTA (NEET and AIAPGET)", "https://nta.ac.in/NoticeBoardArchive", "neet"),
    ("Maharashtra CET Cell", "https://cet.maharashtra.gov.in/notices/", True),
    ("Maharashtra CET Home", "https://cet.maharashtra.gov.in/", True, "follow"),
    ("Maharashtra NEET UG Portal", "https://medical2026.mahacet.org/", False),
    ("Karnataka KEA", "https://cetonline.karnataka.gov.in/kea/", True, "follow"),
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
    ("Kerala", "https://cee.kerala.gov.in", True, "follow"),
    ("Madhya Pradesh", "https://dme.mponline.gov.in", True, "follow text"),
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
    ("Uttar Pradesh", "https://upneet.gov.in/", True, "text"),
    ("Uttar Pradesh AYUSH", "https://upayushcounseling.upsdc.gov.in/defaultUG.aspx", True, "text"),
    ("Uttarakhand", "https://hnbumu.ac.in", True),
    ("West Bengal", "https://wbmcc.nic.in", True),
]
# Some official sites (Karnataka, UP AYUSH, Rajasthan...) refuse servers outside India, so
# two medical admission news sites are watched as well. They are always labelled as news.
NEWS = " - NEWS (not official)"
SITES += [
    ("Edufever" + NEWS, "https://www.edufever.com/feed/", "news"),
    ("Medical Dialogues" + NEWS,
     "https://medicaldialogues.in/news/education/medical-admissions", "news"),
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
TOPIC = re.compile(r"neet|aiapget|\bdnb\b|mbbs|bams|bhms|\bb\.?p\.?t\b|physiotherap|ayush|ayurved|hom(o|oe)opath|medical|"
                   r"counsel|stray|mop.?up|allotment|seat.?matrix|merit.?list|ug.?med", re.I)
DULL = re.compile(r"^(view|download|click here|read more|pdf|here|new|open|english|hindi)?"
                  r"[\s\d.()\[\]kmb:-]*$", re.I)
ACTION = re.compile(r"regist|deadline|last date|cut-?off|percentile|appl(y|ication)|admit card|city (intimation|allot)|result|score ?card|"
                    r"answer key|correction|bulletin|exam(ination)? (date|schedule|cent)|time ?table|date ?sheet|postpone|extend|re-?exam|omr|notice|schedule|merit|stray|"
                    r"seat matrix|allotment|round", re.I)
# Only MBBS, BAMS, BHMS and physiotherapy, UG and PG, are wanted. A title that names only other
# courses is dropped; one that names both, or no course at all, is kept.
WANT = re.compile(r"mbbs|aiapget|\bm\.?d\b|\bm\.?s\b|\bdnb\b|bams|bhms|ayurved|hom(o|oe)opath|physiotherap|\bb\.?p\.?t\b", re.I)
OTHER = re.compile(r"nursing|\bb\.?d\.?s\b|\bm\.?d\.?s\b|dental|bums|unani|bsms|siddha|bnys|naturopath|"
                   r"paramedic|allied health|veterinary|b\.?v\.?sc|pharm|baslp|optometry|radiolog|"
                   r"\bgnm\b|\banm\b|d\.?m\.?l\.?t", re.I)
INNER = re.compile(r"neet|ayush|medical|counsell?ing|keam|/(pgm|pga|mdh|dnbmbbs)20", re.I)
MARK = "#t="                      # marks an item that is not a PDF


class TelegramError(Exception): pass


class OldTLS(HTTPAdapter):
    """Some government servers need older TLS settings. Certificates are still checked."""
    def __init__(self, extra=None):
        self.extra = extra
        super().__init__()

    def init_poolmanager(self, *a, **k):
        ctx = ssl.create_default_context()
        # The chain must still end at a trusted root, whatever extra link we add.
        ctx.verify_flags &= ~getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0)
        if self.extra:
            ctx.load_verify_locations(cadata=self.extra)
        ctx.set_ciphers("DEFAULT@SECLEVEL=1")
        ctx.options |= getattr(ssl, "OP_LEGACY_SERVER_CONNECT", 0x4)
        return super().init_poolmanager(*a, ssl_context=ctx, **k)


def missing_link(host, port):
    """Some servers forget to send the middle certificate. Their own certificate says
    where to download it; browsers do the same."""
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE   # only to read the certificate
    ctx.set_ciphers("DEFAULT@SECLEVEL=1")
    ctx.options |= getattr(ssl, "OP_LEGACY_SERVER_CONNECT", 0x4)
    with socket.create_connection((host, port), timeout=15) as c:
        with ctx.wrap_socket(c, server_hostname=host) as t:
            der = t.getpeercert(True)
    # "CA Issuers" entry: its identifier, then tag 0x86, a length byte and the address.
    m = re.search(rb"\x2b\x06\x01\x05\x05\x07\x30\x02\x86(.)", der, re.S)
    if not m:
        return None
    url = der[m.end():m.end() + m.group(1)[0]].decode("ascii")
    data = requests.get(url, headers=HEADERS, timeout=15).content
    return ssl.PEM_cert_to_DER_cert(data.decode()) if data.startswith(b"-----") else data


def fetch(url, **kw):
    try:
        return requests.get(url, headers=HEADERS, **kw)
    except requests.exceptions.SSLError as e:
        extra = None
        p = urlparse(url)
        if "local issuer" in str(e):
            try:
                extra = missing_link(p.hostname, p.port or 443)
            except (OSError, ValueError) as problem:
                print(f"  no middle certificate for {p.hostname}: {type(problem).__name__}")
        ses = requests.Session()
        ses.mount("https://", OldTLS(extra))
        return ses.get(url, headers=HEADERS, **kw)


def wanted(text, rule):
    if OTHER.search(text) and not WANT.search(text):
        return False
    if rule == "neet":
        return bool(re.search("neet|aiapget", text, re.I))
    return not rule or bool(TOPIC.search(text))


def mark(url, text):
    key = re.sub(r"\W+", " ", text.lower()).strip()
    return url + MARK + hashlib.sha1(key.encode()).hexdigest()[:12]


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


def extract(html, page, rule, opts=""):
    """Returns ({url: title}, number of PDFs on the page before filtering, inner pages)."""
    found, total, inner = {}, 0, []
    soup = BeautifulSoup(html, "html.parser")
    base = soup.find("base", href=True)
    root = urljoin(page, base["href"]) if base else page
    for a in soup.find_all("a", href=True):
        try:
            url = urldefrag(urljoin(root, a["href"].strip()))[0]
            p = urlparse(url)
        except ValueError:
            continue
        if p.scheme not in ("http", "https"):
            continue
        text = " ".join(a.get_text(" ", strip=True).split())
        if ".pdf" not in (p.path + "?" + p.query).lower():
            if len(text) > 11 and ACTION.search(text) and wanted(text, rule):
                found.setdefault(mark(url, text), text[:300])
            if ("follow" in opts and p.hostname == urlparse(page).hostname and url != page
                    and INNER.search(text + " " + p.path) and url not in inner):
                inner.append(url)
            continue
        total += 1
        title = title_of(a, url)
        if wanted(title + " " + unquote(p.path.rsplit("/", 1)[-1]), rule):
            found.setdefault(url, title)
    if "text" in opts:
        for bad in soup(["script", "style", "nav", "footer", "header"]):
            bad.decompose()
        for box in soup.find_all(["li", "td", "p", "span", "div", "marquee"]):
            if box.find(["li", "td", "p", "div", "table"]):
                continue
            # Already covered when the item itself is a PDF or a proper link.
            if any(".pdf" in a["href"].lower() or ACTION.search(a.get_text(" ", strip=True))
                   for a in box.find_all("a", href=True)):
                continue
            text = " ".join(box.get_text(" ", strip=True).split())
            if 25 <= len(text) <= 300 and wanted(text, rule or True) and ACTION.search(text):
                total += 1
                found.setdefault(mark(page, text), text)
    return found, total, inner


def headlines(body, page):
    """Admission headlines from an RSS feed or from a page of links."""
    found, total = {}, 0
    if body.lstrip()[:200].lower().startswith((b"<?xml", b"<rss")):
        items = [(i.findtext("title") or "", (i.findtext("link") or "").strip())
                 for i in ET.fromstring(body.strip()).iter("item")]
    else:
        items = [(a.get_text(" ", strip=True), urljoin(page, a["href"]))
                 for a in BeautifulSoup(body, "html.parser").find_all("a", href=True)]
    for title, link in items:
        title = " ".join(title.split())
        if len(title) < 30 or not link.startswith("https://"):
            continue
        total += 1
        if wanted(title, True) and ACTION.search(title):
            found.setdefault(mark(link, title), title[:300])
    return found, total


def get_page(site):
    name, page, rule = site[:3]
    opts = site[3] if len(site) > 3 else ""
    error = ""
    for attempt in range(2):
        try:
            r = fetch(page, timeout=(15, 40))
            r.raise_for_status()
            if rule == "news":
                found, total = headlines(r.content, r.url)
                return name, found, total, ""
            found, total, inner = extract(r.content, r.url, rule, opts)
            for url in inner[:8]:
                try:
                    q = fetch(url, timeout=(15, 40))
                    q.raise_for_status()
                    more, n, _ = extract(q.content, q.url, rule)
                    total += n
                    for u, t in more.items():
                        found.setdefault(u, t)
                except requests.RequestException as e:
                    print(f"  inner page skipped ({name}): {type(e).__name__}")
            return name, found, total, ""
        except Exception as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            error = f"{type(e).__name__} {code or ''} {str(e)[:220]}".strip()
            time.sleep(1)
    return name, None, 0, error


def get_pdf(url):
    try:
        with fetch(url, timeout=(15, 60), stream=True) as r:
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
    is_pdf = MARK not in url
    url = url.split(MARK)[0]
    caption = f"🔔 {name}\n\n{title}\n\n🔗 {url}"
    pdf = get_pdf(url) if is_pdf else None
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
               text=f"✅ Bot connected.\nCHAT_ID of this group:\n{gid}\n\nAdd this number in GitHub Secrets with the name CHAT_ID.")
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
    ok, bad, empty, stopped, problem = [], [], [], [], False
    for name, links, total, error in results:
        s = state.setdefault(name, {"seen": [], "fails": 0, "ready": False})
        if links is None:
            s["fails"] += 1
            s["error"] = error
            bad.append(name)
            print(f"FAIL  {name}: {error}")
            if s["fails"] == FAIL_ALERT and s["ready"]:
                stopped.append(name)
            continue
        s["fails"] = 0
        s.pop("error", None)
        (ok if total or links else empty).append(name)
        print(f"{'OK   ' if total or links else 'EMPTY'} {name}: {len(links)} of {total}")
        if not s["ready"]:
            # Old notices are only remembered. A page with no notices at all is not a
            # baseline, but one with only unrelated notices is.
            if total or links:
                s["seen"], s["ready"], s["marks"] = list(links), True, True
                everywhere.update(links)
            continue
        if not s.get("marks"):
            # This site was watched for PDFs only until now.
            s["seen"] += [u for u in links if MARK in u]
            s["marks"] = True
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
    if stopped:
        try:
            tg("sendMessage", chat_id=chat, text="⚠️ The bot can no longer open these websites. "
               "Please check them yourself:\n" + "\n".join(stopped))
        except TelegramError as e:
            print("  alert not sent:", e)
    if first:
        text = f"✅ Vishwam Updates is now running.\n\nNotices found on: {len(ok)} websites"
        if empty:
            text += "\n\nOpened, but no PDF found: " + ", ".join(empty)
        if bad:
            text += "\n\nCould not open: " + ", ".join(bad)
        tg("sendMessage", chat_id=chat, text=(text + "\n\nNew notices will be posted here automatically.")[:4000])
    save(state)
    if problem:
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except TelegramError as e:
        sys.exit(f"Telegram error: {e}")
