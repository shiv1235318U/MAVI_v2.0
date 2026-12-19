"""Local stand-ins for YouTube / Instagram / WhatsApp Web used by the browser integration tests.

IMPORTANT: these fixtures follow the DOM structure that MAVI's selectors assume. They prove MAVI's logic (state
checks, confirmations, verification, error handling) works in a real Chromium - they do NOT prove the real sites
still use these selectors. Live-site behaviour must be checked on the user's PC."""
import json
import re
from urllib.parse import parse_qs, unquote, urlparse

VIDEOS = [
    ("AAAAAAAAAAA", "Resident Evil 4 Gameplay Part 9", "Techno Gamerz", "1.2M views", "2 days ago"),
    ("BBBBBBBBBBB", "Resident Evil Village Full Game", "Other Channel", "900K views", "1 year ago"),
    ("CCCCCCCCCCC", "Resident Evil 4 Gameplay Part 8", "Techno Gamerz", "1.5M views", "9 days ago"),
    ("DDDDDDDDDDD", "Python Tutorial for Beginners", "Code Academy", "3M views", "2 years ago"),
]

WATCH_JS = """<script>
const c = document.createElement('canvas'); c.width = 64; c.height = 36; const g = c.getContext('2d');
setInterval(() => { g.fillStyle = '#' + Math.floor(Math.random()*0xffffff).toString(16).padStart(6,'0'); g.fillRect(0,0,64,36); }, 50);
const v = document.getElementById('v'); v.muted = true; v.srcObject = c.captureStream(20); v.play().catch(()=>{});
</script>"""

PROFILES = {"technogamerz": "Techno Gamerz", "techno.gamerz.fan": "Techno Gamerz Fan Page", "rahul": "Rahul Sharma",
            "locked.dm": "No DM Person"}


class FakeWeb:
    def __init__(self):
        self.logged_in = True
        self.following = set()
        self.sent = []
        self.follow_clicks = 0
        self.wa_logged_in = True
        self.wa_sent = []

    # ---- routing
    def handler(self, route):
        u = urlparse(route.request.url)
        host, path, q = u.netloc, u.path, parse_qs(u.query)
        try:
            if "youtube.com" in host:
                body = self.youtube(path, q)
            elif "instagram.com" in host:
                body = self.instagram(path, q, route.request)
            elif "whatsapp.com" in host:
                body = self.whatsapp(path, q, route.request)
            else:
                return route.abort()
        except Exception as exc:                      # surfaces fixture bugs in test output
            body = f"<html><body>fixture error {exc!r}</body></html>"
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)

    # ---- youtube
    def youtube(self, path, q):
        if path == "/results":
            items = list(VIDEOS)
            term = (q.get("search_query") or [""])[0].lower()
            words = term.split()
            items = [v for v in items if all(w in (v[1] + " " + v[2]).lower() for w in words)] or items[:0]
            if q.get("sp") == ["CAI%3D"] or q.get("sp") == ["CAI="]:
                items = sorted(items, key=lambda v: 0 if "days" in v[4] else 1)
            rows = "".join(
                f'<ytd-video-renderer><a id="video-title" href="/watch?v={i}" title="{t}">{t}</a>'
                f'<ytd-channel-name><a href="/@x">{c}</a></ytd-channel-name>'
                f'<div id="metadata-line"><span>{views}</span><span>{age}</span></div></ytd-video-renderer>'
                for i, t, c, views, age in items)
            return f"<html><head><title>{term} - YouTube</title></head><body>{rows}</body></html>"
        if path == "/watch":
            vid = q["v"][0]
            t, c = next(((v[1], v[2]) for v in VIDEOS if v[0] == vid), ("Unknown", "?"))
            return (f'<html><head><title>{t} - YouTube</title></head><body><div class="html5-video-player">'
                    f'<video id="v" class="html5-main-video"></video></div><div id="owner"><ytd-channel-name id="channel-name">'
                    f'<a>{c}</a></ytd-channel-name></div>{WATCH_JS}</body></html>')
        rows = "".join(f'<ytd-rich-item-renderer><a id="video-title-link" href="/watch?v={i}" title="{t}">{t}</a>'
                       f'<ytd-channel-name><a>{c}</a></ytd-channel-name></ytd-rich-item-renderer>' for i, t, c, _, _ in VIDEOS)
        return f"<html><head><title>YouTube</title></head><body>{rows}</body></html>"

    # ---- instagram
    def instagram(self, path, q, req):
        if path.startswith("/__follow/"):
            self.following.add(path.split("/")[2]); self.follow_clicks += 1
            return "ok"
        if path.startswith("/__unfollow/"):
            self.following.discard(path.split("/")[2]); self.follow_clicks += 1
            return "ok"
        if path == "/__msg":
            self.sent.append(json.loads(req.post_data)["t"] + "|" + json.loads(req.post_data)["u"])
            return "ok"
        if path == "/" or path == "":
            if not self.logged_in:
                return '<html><body><form><input name="username"><input name="password" type="password"></form></body></html>'
            data = json.dumps([{"u": u, "n": n} for u, n in PROFILES.items()])
            return f"""<html><head><title>Instagram</title></head><body>
<a href="/direct/inbox/">Inbox</a>
<a href="#" id="s"><svg aria-label="Search"></svg><span>Search</span></a>
<div id="panel"></div>
<script>
const P = {data};
document.getElementById('s').onclick = () => {{
  document.getElementById('panel').innerHTML = '<input aria-label="Search input"><div id="res"></div>';
  document.querySelector('input').addEventListener('input', e => {{
    const t = e.target.value.toLowerCase().replace(/\\s+/g, '');
    document.getElementById('res').innerHTML = P.filter(p => p.u.replace(/[._]/g,'').includes(t) || p.n.toLowerCase().replace(/\\s+/g,'').includes(t))
       .map(p => '<a role="link" href="/' + p.u + '/"><span>' + p.u + '</span><span>' + p.n + '</span></a>').join('');
  }});
}};
</script></body></html>"""
        m = re.match(r"^/direct/t/([\w.]+)/$", path)
        if m:
            u = m.group(1)
            return f"""<html><head><title>Chat</title></head><body><div id="thread"></div>
<div role="textbox" aria-label="Message" contenteditable="true" style="border:1px solid #000;min-height:20px"></div>
<script>
const b = document.querySelector('[role=textbox]');
b.addEventListener('keydown', e => {{ if (e.key === 'Enter') {{ e.preventDefault(); const t = b.innerText.trim(); if (!t) return;
  const d = document.createElement('div'); d.textContent = t; document.getElementById('thread').appendChild(d); b.innerText = '';
  fetch('/__msg', {{method: 'POST', body: JSON.stringify({{t: t, u: '{u}'}})}}); }} }});
</script></body></html>"""
        if path.startswith("/direct/"):
            return "<html><body>Inbox</body></html>"
        m = re.match(r"^/([\w.]+)/$", path)
        if m and m.group(1) in PROFILES:
            u, n = m.group(1), PROFILES[m.group(1)]
            if not self.logged_in:
                return '<html><body><input name="username"></body></html>'
            state = "Following" if u in self.following else "Follow"
            dm = "" if u == "locked.dm" else '<button id="m">Message</button>'
            return f"""<html><head><title>{n} (@{u}) • Instagram photos and videos</title></head><body>
<header><h2>{u}</h2><button id="f">{state}</button>{dm}</header><div id="dlg"></div>
<script>
const f = document.getElementById('f');
f.onclick = async () => {{
  if (f.textContent === 'Follow') {{ await fetch('/__follow/{u}'); f.textContent = 'Following'; }}
  else if (f.textContent === 'Following') {{
    document.getElementById('dlg').innerHTML = '<div role="dialog"><button id="un">Unfollow</button></div>';
    document.getElementById('un').onclick = async () => {{ await fetch('/__unfollow/{u}'); f.textContent = 'Follow'; document.getElementById('dlg').innerHTML=''; }};
  }}
}};
const m = document.getElementById('m'); if (m) m.onclick = () => {{ location.href = '/direct/t/{u}/'; }};
</script></body></html>"""
        return "<html><head><title>Page Not Found</title></head><body>Sorry, this page isn't available.</body></html>"

    # ---- whatsapp
    def whatsapp(self, path, q, req):
        if path == "/__sent":
            self.wa_sent.append(json.loads(req.post_data)["t"])
            return "ok"
        if not self.wa_logged_in:
            return '<html><body><canvas aria-label="Scan this QR code"></canvas>Use WhatsApp on your phone</body></html>'
        if path == "/send":
            phone = (q.get("phone") or [""])[0]
            if phone.startswith("0000"):
                return "<html><body>Phone number shared via url is invalid.</body></html>"
            text = unquote((q.get("text") or [""])[0])
            return f"""<html><body><div id="chat"></div><footer><div contenteditable="true" id="c">{text}</div></footer>
<script>const c=document.getElementById('c');
c.addEventListener('keydown', e => {{ if (e.key==='Enter') {{ e.preventDefault(); const t=c.innerText.trim(); const d=document.createElement('div'); d.textContent=t;
 document.getElementById('chat').appendChild(d); c.innerText=''; fetch('/__sent',{{method:'POST',body:JSON.stringify({{t:t}})}}); }} }});</script></body></html>"""
        return "<html><body>WhatsApp home</body></html>"
