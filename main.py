# -*- coding: utf-8 -*-
"""أرشيف عربي - واجهة عربية منظمة لـ Internet Archive (عبر الـ API الرسمي المفتوح)."""
import hashlib, json, os, re, subprocess, sys, threading, time, urllib.parse, webbrowser
from pathlib import Path
import requests
import customtkinter as ctk
from tkinter import messagebox

VERSION = "1.0.0"
UA = f"ArabicArchiveFrontend/{VERSION} (+https://github.com/YOUR_USER/arabic-archive)"
CFG_DIR = Path(os.environ.get("APPDATA", Path.home())) / "ArabicArchive"
CFG_FILE = CFG_DIR / "config.json"
DEFAULT_CFG = {
    "vt_key": "", "ai_provider": "rules",
    "ollama_url": "http://localhost:11434", "ollama_model": "qwen2.5:3b",
    "api_base": "https://api.openai.com/v1", "api_key": "", "api_model": "gpt-4o-mini",
    "download_dir": str(Path.home() / "Downloads" / "ArabicArchive"),
}
ADV = "https://archive.org/advancedsearch.php"
VT = "https://www.virustotal.com/api/v3"
FIELDS = ["identifier", "title", "creator", "date", "downloads", "mediatype", "language"]
SCAN_EXT = {".exe", ".msi", ".apk", ".xapk", ".apks", ".zip", ".rar", ".7z", ".iso", ".dll",
            ".bat", ".cmd", ".jar", ".scr", ".cab", ".msix", ".ps1", ".vbs"}

# عدّل استعلامات الأقسام من هنا لو حبيت تضبطها
CATEGORIES = {
    "all": ("🏠 الكل", "(mediatype:texts OR mediatype:movies OR mediatype:audio OR mediatype:software)"),
    "arabic": ("🇪🇬 عربي", "(language:Arabic OR language:ara)"),
    "other": ("🌍 إنجليزي ولغات أخرى",
              "mediatype:(texts OR audio OR movies OR software) AND NOT (language:Arabic OR language:ara)"),
    "video": ("🎬 فيديوهات", "mediatype:movies"),
    "exe": ("💻 برامج EXE",
            'mediatype:software AND (subject:windows OR format:"Windows Executable" OR format:EXE)'),
    "apk": ("📱 تطبيقات APK", "mediatype:software AND (subject:android OR subject:apk)"),
}
SORTS = {
    "الأكثر صلة": "", "الأحدث إصداراً": "date desc", "الأقدم إصداراً": "date asc",
    "الأحدث إضافة": "addeddate desc", "الأكثر تحميلاً": "downloads desc", "أبجدي": "titleSorter asc",
}
AI_SORT = {"relevance": "الأكثر صلة", "newest": "الأحدث إصداراً", "oldest": "الأقدم إصداراً",
           "added": "الأحدث إضافة", "downloads": "الأكثر تحميلاً", "alpha": "أبجدي"}
MEDIA = {"movies": "🎬 فيديو", "software": "💾 برنامج", "texts": "📚 نصوص", "audio": "🎧 صوت"}

# ---------- المساعد: قواعد مدمجة (بدون أي موديل) ----------
CAT_RULES = [("video", r"فيديو|فيلم|افلام|أفلام|مسلسل|مسلسلات|كرتون|video|movie"),
             ("apk", r"apk|اندرويد|أندرويد|android|موبايل|تطبيق|تطبيقات"),
             ("exe", r"exe|ويندوز|windows|برنامج|برامج|setup|لعبة|العاب|ألعاب"),
             ("arabic", r"عربي|بالعربي|عربية|arabic")]
SORT_RULES = [("newest", r"احدث|أحدث|جديد|newest|latest"), ("oldest", r"اقدم|أقدم|قديم"),
              ("downloads", r"مشهور|popular|الاكثر تحميل|الأكثر تحميل")]
STOP = set("عايز عاوز عايزه ادور دورلي دور هات هاتلي لي لو سمحت عن على في من اللي ال ده دي دا يا ممكن "
           "الاكثر الأكثر تحميل تحميلا ابحث لاقي القي اعرف".split())
TRANS = {"ألعاب": "games", "العاب": "games", "لعبة": "game", "برنامج": "software", "برامج": "software",
         "كتاب": "book", "كتب": "books", "فيلم": "film", "افلام": "films", "أفلام": "films",
         "مسلسل": "series", "كرتون": "cartoon", "موسيقى": "music", "اغاني": "songs", "محاكي": "emulator",
         "تعليمي": "education", "اوفيس": "office", "فوتوشوب": "photoshop", "قديمة": "retro"}


def rule_plan(prompt):
    p = prompt.lower()
    cat = next((k for k, rx in CAT_RULES if re.search(rx, p)), "all")
    sort = next((k for k, rx in SORT_RULES if re.search(rx, p)), "relevance")
    allrx = [rx for _, rx in CAT_RULES + SORT_RULES]
    out = []
    for w in re.findall(r"[\w\u0600-\u06FF]+", p):
        if w in STOP or any(re.fullmatch(rx, w) for rx in allrx):
            continue
        out.append(w if cat == "arabic" else TRANS.get(w, w))
    return {"query": " ".join(out[:4]), "category": cat, "sort": sort,
            "reply": f"دورتلك في «{CATEGORIES[cat][0]}»، لو النتايج مش مظبوطة جرّب كلمات تانية 👌"}


AI_SYSTEM = ('You help users search the Internet Archive. Reply with ONLY one JSON object: '
             '{"query":"1-3 keywords, no operators (English, or Arabic if the item is Arabic)",'
             '"category":"all|arabic|other|video|exe|apk","sort":"relevance|newest|oldest|added|downloads|alpha",'
             '"reply":"one short friendly sentence in casual Egyptian Arabic"}')


def llm_plan(cfg, prompt):
    msgs = [{"role": "system", "content": AI_SYSTEM}, {"role": "user", "content": prompt}]
    if cfg["ai_provider"] == "ollama":
        r = requests.post(cfg["ollama_url"].rstrip("/") + "/api/chat", timeout=120, json={
            "model": cfg["ollama_model"], "messages": msgs, "stream": False, "format": "json"})
        r.raise_for_status()
        txt = r.json()["message"]["content"]
    else:
        r = requests.post(cfg["api_base"].rstrip("/") + "/chat/completions", timeout=60,
                          headers={"Authorization": "Bearer " + cfg["api_key"]},
                          json={"model": cfg["api_model"], "messages": msgs, "temperature": 0.2})
        r.raise_for_status()
        txt = r.json()["choices"][0]["message"]["content"]
    try:
        plan = json.loads(txt.strip())
    except ValueError:
        start = txt.find("{")
        if start == -1:
            raise ValueError("رد الموديل مش JSON")
        plan, _ = json.JSONDecoder().raw_decode(txt[start:])
    plan["category"] = plan.get("category") if plan.get("category") in CATEGORIES else "all"
    plan["sort"] = plan.get("sort") if plan.get("sort") in AI_SORT else "relevance"
    plan["query"] = str(plan.get("query", ""))
    return plan


# ---------- شبكة ----------
_lock, _last = threading.Lock(), [0.0]


def http(method, url, **kw):
    with _lock:  # تأخير بسيط عشان منضغطش على سيرفرات archive.org
        wait = 0.4 - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
    h = kw.pop("headers", {})
    h.setdefault("User-Agent", UA)
    kw.setdefault("timeout", 30)
    return requests.request(method, url, headers=h, **kw)


def build_query(cat, text, op="AND"):
    words = re.sub(r'[+\-&|!(){}\[\]^"~*?:\\/]', " ", text).split()
    parts = [CATEGORIES[cat][1]]
    if words:
        parts.append("(" + f" {op} ".join(words) + ")")
    return " AND ".join(parts)


def ia_search(cat, text, sort, page, rows=25, op_hint=None):
    for op in ([op_hint] if op_hint else ["AND", "OR"]):
        params = [("q", build_query(cat, text, op)), ("rows", rows), ("page", page), ("output", "json")]
        params += [("fl[]", f) for f in FIELDS]
        if sort:
            params.append(("sort[]", sort))
        r = http("GET", ADV, params=params)
        r.raise_for_status()
        d = r.json()["response"]
        if d["numFound"] or op == "OR" or op_hint or len(text.split()) < 2:
            return d["numFound"], d["docs"], op


def usable_files(meta):
    out = []
    for f in meta.get("files", []):
        n = f.get("name", "")
        if n.startswith("__ia_") or n.endswith(("_meta.xml", "_files.xml", "_meta.sqlite",
                                                "_archive.torrent", "__ia_thumb.jpg")):
            continue
        out.append(f)
    out.sort(key=lambda f: (f.get("source") != "original", -int(f.get("size", 0) or 0)))
    return out[:60]


def open_folder(p):
    if os.name == "nt":
        os.startfile(p)
    else:
        subprocess.Popen(["xdg-open" if sys.platform.startswith("linux") else "open", str(p)])


def human(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} TB"


def first(v):
    return (v[0] if v else "") if isinstance(v, list) else (v or "")


# ---------- VirusTotal ----------
def vt_scan(path, key, status, cancel=None):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    sha = h.hexdigest()
    H = {"x-apikey": key}
    link = f"https://www.virustotal.com/gui/file/{sha}"
    r = requests.get(f"{VT}/files/{sha}", headers=H, timeout=30)
    if r.status_code in (401, 403):
        raise RuntimeError("مفتاح VirusTotal مش صحيح")
    if r.status_code == 429:
        raise RuntimeError("وصلت للحد الأقصى من طلبات VirusTotal، جرّب بعد دقيقة")
    if r.status_code == 200:
        return {"sha": sha, "link": link, "stats": r.json()["data"]["attributes"]["last_analysis_stats"],
                "note": "الملف كان معروف عند VirusTotal (نتيجة جاهزة)"}
    if r.status_code != 404:
        r.raise_for_status()
    if os.path.getsize(path) > 32 * 1024 * 1024:
        return {"sha": sha, "link": link, "stats": None,
                "note": "الملف أكبر من 32MB ومش معروف عند VirusTotal، مش هينفع يترفع من هنا. افتح اللينك وارفعه يدوي."}
    status("بيترفع على VirusTotal...")
    with open(path, "rb") as f:
        up = requests.post(f"{VT}/files", headers=H, files={"file": (Path(path).name, f)}, timeout=300)
    up.raise_for_status()
    aid = up.json()["data"]["id"]
    for _ in range(30):
        status("بيتحلل... (ممكن ياخد دقيقة أو اتنين)")
        time.sleep(10)
        if cancel and cancel.is_set():
            raise InterruptedError
        a = requests.get(f"{VT}/analyses/{aid}", headers=H, timeout=30).json()["data"]["attributes"]
        if a["status"] == "completed":
            return {"sha": sha, "link": link, "stats": a["stats"], "note": "تم رفع الملف وتحليله"}
    return {"sha": sha, "link": link, "stats": None, "note": "التحليل لسه شغال، افتح اللينك بعد شوية"}


def verdict(stats):
    if not stats:
        return "❔ غير معروف", "#aaaaaa"
    if stats.get("malicious", 0) > 0:
        return "⛔ خطر - فيه محركات اكتشفت تهديد", "#ff5555"
    if stats.get("suspicious", 0) > 0:
        return "⚠️ مشبوه", "#ffb347"
    return "✅ نضيف (حسب المحركات)", "#4cd964"


# ---------- التطبيق ----------
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.title(f"أرشيف عربي v{VERSION}")
        self.geometry("1120x720")
        self.cfg = dict(DEFAULT_CFG)
        try:
            self.cfg.update(json.loads(CFG_FILE.read_text(encoding="utf-8")))
        except Exception:
            pass
        self.cat, self.page, self.total, self.busy = "all", 1, 0, False
        self.shown_count, self.cards, self.op_hint = 0, [], None
        self.F = ctk.CTkFont(family="Segoe UI", size=14)
        self.build_ui()
        self.set_cat("all", search=False)

    def build_ui(self):
        head = ctk.CTkFrame(self, height=56, corner_radius=0)
        head.pack(fill="x")
        ctk.CTkLabel(head, text="📦 أرشيف عربي", font=ctk.CTkFont(size=22, weight="bold")).pack(side="right", padx=16, pady=10)
        ctk.CTkButton(head, text="⚙️ الإعدادات", width=110, command=self.open_settings).pack(side="left", padx=12)
        side = ctk.CTkFrame(self, width=220, corner_radius=0)
        side.pack(side="right", fill="y")
        self.cat_btns = {}
        for k, (label, _) in CATEGORIES.items():
            b = ctk.CTkButton(side, text=label, anchor="e", height=40, font=self.F, fg_color="transparent",
                              command=lambda k=k: self.set_cat(k))
            b.pack(fill="x", padx=10, pady=3)
            self.cat_btns[k] = b
        main = ctk.CTkFrame(self, fg_color="transparent")
        main.pack(side="left", fill="both", expand=True, padx=10, pady=8)
        # المساعد
        ai = ctk.CTkFrame(main)
        ai.pack(fill="x", pady=(0, 6))
        ctk.CTkButton(ai, text="🤖 اسأل المساعد", width=140, command=self.ask_ai).pack(side="left", padx=8, pady=8)
        self.ai_entry = ctk.CTkEntry(ai, placeholder_text="قوله عايز إيه... مثال: عايز أحدث برامج مونتاج ويندوز", font=self.F)
        self.ai_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.ai_entry.bind("<Return>", lambda e: self.ask_ai())
        self.ai_note = ctk.CTkLabel(main, text="", font=self.F, text_color="#7ab8ff", anchor="e", wraplength=800)
        self.ai_note.pack(fill="x")
        # البحث
        bar = ctk.CTkFrame(main, fg_color="transparent")
        bar.pack(fill="x", pady=6)
        self.sort_var = ctk.StringVar(value="الأكثر صلة")
        ctk.CTkButton(bar, text="🔍 بحث", width=90, command=lambda: self.search(True)).pack(side="left")
        ctk.CTkOptionMenu(bar, values=list(SORTS), variable=self.sort_var, width=160, font=self.F,
                          command=lambda _: self.search(True)).pack(side="left", padx=8)
        self.q_entry = ctk.CTkEntry(bar, placeholder_text="ابحث هنا...", font=self.F)
        self.q_entry.pack(side="right", fill="x", expand=True)
        self.q_entry.bind("<Return>", lambda e: self.search(True))
        for e in (self.ai_entry, self.q_entry):
            try:
                e._entry.configure(justify="right")
            except Exception:
                pass
        self.results = ctk.CTkScrollableFrame(main)
        self.results.pack(fill="both", expand=True)
        foot = ctk.CTkFrame(main, fg_color="transparent")
        foot.pack(fill="x", pady=(6, 0))
        self.more_btn = ctk.CTkButton(foot, text="⬇ تحميل نتايج أكتر", command=lambda: self.search(False))
        self.status = ctk.CTkLabel(foot, text="", font=self.F)
        self.status.pack(side="right")

    def ui(self, fn):
        self.after(0, fn)

    def set_cat(self, k, search=True):
        self.cat = k
        for kk, b in self.cat_btns.items():
            b.configure(fg_color=("#1f6aa5" if kk == k else "transparent"))
        if search:
            self.search(True)

    # ----- البحث -----
    def search(self, reset):
        if self.busy:
            return
        if reset:
            self.page = 1
            for w in self.cards:
                w.destroy()
            self.cards, self.shown_count, self.op_hint = [], 0, None
            target = 1
        else:
            target = self.page + 1
        self.busy = True
        self.more_btn.pack_forget()
        self.status.configure(text="⏳ بيدور...")
        text, sort = self.q_entry.get().strip(), SORTS[self.sort_var.get()]
        cat, page, hint = self.cat, target, self.op_hint

        def work():
            try:
                total, docs, op = ia_search(cat, text, sort, page, op_hint=hint)
                self.ui(lambda: self.show_results(total, docs, op, page))
            except Exception as e:
                self.ui(lambda: self.fail(f"مشكلة في البحث: {e}"))
        threading.Thread(target=work, daemon=True).start()

    def fail(self, msg):
        self.busy = False
        self.status.configure(text="❌ " + msg)
        if self.shown_count and self.shown_count < self.total:
            self.more_btn.pack(side="left")

    def show_results(self, total, docs, op=None, page=1):
        self.busy = False
        self.page = page
        if page == 1:
            self.op_hint = op
        self.total = total
        for d in docs:
            self.add_card(d)
        self.shown_count += len(docs)
        shown = self.shown_count
        if not shown:
            self.status.configure(text="مفيش نتايج، جرّب كلمات تانية أو قسم تاني")
        else:
            self.status.configure(text=f"عرض {shown} من {total:,}")
        if shown < total and docs:
            self.more_btn.pack(side="left")
        elif shown and not docs:
            self.status.configure(text=f"عرض {shown} من {total:,} - مفيش نتايج أكتر")

    def add_card(self, d):
        card = ctk.CTkFrame(self.results, corner_radius=10)
        card.pack(fill="x", padx=6, pady=5)
        self.cards.append(card)
        title = first(d.get("title")) or d["identifier"]
        ctk.CTkLabel(card, text=title, wraplength=640, justify="right", anchor="e",
                     font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold")).pack(fill="x", padx=12, pady=(8, 0))
        meta = " • ".join(x for x in [MEDIA.get(d.get("mediatype"), d.get("mediatype", "")), str(first(d.get("creator")))[:40],
                                      str(first(d.get("date")))[:10], f"⬇ {int(d.get('downloads', 0) or 0):,}"] if x)
        ctk.CTkLabel(card, text=meta, anchor="e", text_color="#9aa0a6", font=self.F).pack(fill="x", padx=12)
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=10, pady=8)
        ctk.CTkButton(row, text="⬇ تحميل", width=100, command=lambda d=d: self.pick_files(d)).pack(side="right", padx=4)
        ctk.CTkButton(row, text="🌐 فتح في الموقع", width=130, fg_color="#444",
                      command=lambda d=d: webbrowser.open("https://archive.org/details/" + d["identifier"])).pack(side="right", padx=4)

    # ----- المساعد -----
    def ask_ai(self):
        prompt = self.ai_entry.get().strip()
        if not prompt or self.busy:
            return
        self.ai_note.configure(text="🤖 بفكر...")

        def work():
            note = ""
            try:
                plan = rule_plan(prompt) if self.cfg["ai_provider"] == "rules" else llm_plan(self.cfg, prompt)
            except Exception as e:
                plan = rule_plan(prompt)
                note = f" (الموديل مردش: {str(e)[:60]}... استخدمت القواعد المدمجة)"
            self.ui(lambda: self.apply_plan(plan, note))
        threading.Thread(target=work, daemon=True).start()

    def apply_plan(self, plan, note):
        self.ai_note.configure(text="🤖 " + str(plan.get("reply", "")) + note)
        self.q_entry.delete(0, "end")
        self.q_entry.insert(0, plan["query"])
        self.sort_var.set(AI_SORT.get(plan["sort"], "الأكثر صلة"))
        self.set_cat(plan["category"] if plan["category"] in CATEGORIES else "all")

    # ----- التحميل -----
    def pick_files(self, d):
        self.status.configure(text="⏳ بيجيب الملفات...")

        def work():
            try:
                meta = http("GET", f"https://archive.org/metadata/{d['identifier']}").json()
                files = usable_files(meta)
                self.ui(lambda: self.show_files(d, files))
            except Exception as e:
                self.ui(lambda: self.fail(f"مقدرتش أجيب الملفات: {e}"))
        threading.Thread(target=work, daemon=True).start()

    def show_files(self, d, files):
        self.status.configure(text="")
        if not files:
            messagebox.showinfo("أرشيف عربي", "مفيش ملفات متاحة للتحميل في العنصر ده (ممكن يكون مقيّد).")
            return
        w = ctk.CTkToplevel(self)
        w.title("اختار الملف")
        w.geometry("680x500")
        w.attributes("-topmost", True)
        ctk.CTkLabel(w, text="🛡️ = هيتفحص على VirusTotal بعد التحميل (لو حاطط المفتاح)", font=self.F).pack(pady=6)
        sc = ctk.CTkScrollableFrame(w)
        sc.pack(fill="both", expand=True, padx=8, pady=8)
        for f in files:
            row = ctk.CTkFrame(sc)
            row.pack(fill="x", pady=3)
            ext = Path(f["name"]).suffix.lower()
            shield = "🛡️ " if ext in SCAN_EXT else ""
            ctk.CTkButton(row, text="⬇", width=44, command=lambda f=f: (w.destroy(), self.download(d, f))).pack(side="left", padx=6, pady=4)
            ctk.CTkLabel(row, text=human(f.get("size")), width=80).pack(side="left")
            ctk.CTkLabel(row, text=shield + f["name"], anchor="e", wraplength=420, justify="right").pack(side="right", padx=8, fill="x", expand=True)

    def download(self, d, f):
        name, ident = f["name"], d["identifier"]
        folder = Path(self.cfg["download_dir"])
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / re.sub(r'[<>:"/\\|?*]', "_", Path(name).name)
        n = 1
        while dest.exists():
            dest = folder / f"{dest.stem}_{n}{dest.suffix}"
            n += 1
        win = ctk.CTkToplevel(self)
        win.title("تحميل")
        win.geometry("460x170")
        win.attributes("-topmost", True)
        lbl = ctk.CTkLabel(win, text=Path(name).name, wraplength=420)
        lbl.pack(pady=(14, 6))
        bar = ctk.CTkProgressBar(win, width=400)
        bar.set(0)
        bar.pack(pady=6)
        info = ctk.CTkLabel(win, text="بيبدأ...")
        info.pack()
        cancel = threading.Event()
        ctk.CTkButton(win, text="إلغاء", fg_color="#a33", command=cancel.set).pack(pady=8)
        win.protocol("WM_DELETE_WINDOW", cancel.set)

        def work():
            try:
                url = f"https://archive.org/download/{urllib.parse.quote(ident)}/{urllib.parse.quote(name, safe='/')}"
                with http("GET", url, stream=True, timeout=60) as r:
                    r.raise_for_status()
                    total = int(r.headers.get("content-length") or f.get("size") or 0)
                    done, t0 = 0, 0.0
                    with open(dest, "wb") as out:
                        for chunk in r.iter_content(256 * 1024):
                            if cancel.is_set():
                                raise InterruptedError
                            out.write(chunk)
                            done += len(chunk)
                            if time.time() - t0 > 0.2:
                                t0 = time.time()
                                p = done / total if total else 0
                                self.ui(lambda p=p, done=done: (bar.set(p), info.configure(text=f"{human(done)} / {human(total)}")))
            except InterruptedError:
                dest.unlink(missing_ok=True)
                self.ui(win.destroy)
                return
            except Exception as e:
                dest.unlink(missing_ok=True)
                self.ui(lambda: (win.destroy(), messagebox.showerror("أرشيف عربي", f"فشل التحميل: {e}")))
                return
            if dest.suffix.lower() not in SCAN_EXT:
                self.ui(lambda: (win.destroy(), messagebox.showinfo("أرشيف عربي", f"✅ اتحمل في:\n{dest}")))
                return
            if not self.cfg["vt_key"]:
                self.ui(lambda: (win.destroy(), messagebox.showwarning(
                    "أرشيف عربي", f"اتحمل في:\n{dest}\n\n⚠️ الملف تنفيذي/مضغوط ومتفحصش لأن مفتاح VirusTotal مش متضاف في الإعدادات.")))
                return
            self.ui(lambda: (bar.configure(mode="indeterminate"), bar.start(), info.configure(text="بيتفحص على VirusTotal...")))
            try:
                rep = vt_scan(dest, self.cfg["vt_key"], lambda s: self.ui(lambda: info.configure(text=s)), cancel)
                self.ui(lambda: (win.destroy(), self.show_report(dest, rep)))
            except InterruptedError:
                self.ui(lambda: (win.destroy(), messagebox.showwarning("أرشيف عربي", f"اتحمل في:\n{dest}\n\n⚠️ الفحص اتلغى، الملف متفحصش.")))
            except Exception as e:
                self.ui(lambda: (win.destroy(), messagebox.showwarning("أرشيف عربي", f"اتحمل في:\n{dest}\n\nبس الفحص فشل: {e}")))
        threading.Thread(target=work, daemon=True).start()

    def show_report(self, path, rep):
        title, color = verdict(rep["stats"])
        s = rep["stats"] or {}
        text = (f"الملف: {path.name}\nSHA-256: {rep['sha']}\n\nالنتيجة: {title}\n"
                f"خطر: {s.get('malicious', 0)} | مشبوه: {s.get('suspicious', 0)} | "
                f"نضيف: {s.get('harmless', 0)} | لم يكتشف: {s.get('undetected', 0)}\n\n"
                f"{rep['note']}\nالتقرير الكامل: {rep['link']}\n")
        try:
            (path.parent / (path.name + ".vt-report.txt")).write_text(text, encoding="utf-8")
        except Exception:
            pass
        w = ctk.CTkToplevel(self)
        w.title("تقرير الفحص - VirusTotal")
        w.geometry("560x420")
        w.attributes("-topmost", True)
        ctk.CTkLabel(w, text=title, text_color=color, font=ctk.CTkFont(size=20, weight="bold")).pack(pady=10)
        box = ctk.CTkTextbox(w, font=self.F)
        box.pack(fill="both", expand=True, padx=10)
        box.insert("1.0", text)
        box.configure(state="disabled")
        row = ctk.CTkFrame(w, fg_color="transparent")
        row.pack(pady=10)
        ctk.CTkButton(row, text="🌐 التقرير الكامل", command=lambda: webbrowser.open(rep["link"])).pack(side="right", padx=5)
        ctk.CTkButton(row, text="📂 فتح الفولدر", fg_color="#444", command=lambda: open_folder(path.parent)).pack(side="right", padx=5)
        if s.get("malicious", 0) > 0:
            def rm():
                path.unlink(missing_ok=True)
                w.destroy()
            ctk.CTkButton(row, text="🗑 احذف الملف", fg_color="#a33", command=rm).pack(side="right", padx=5)

    # ----- الإعدادات -----
    def open_settings(self):
        w = ctk.CTkToplevel(self)
        w.title("الإعدادات")
        w.geometry("520x640")
        w.attributes("-topmost", True)
        labels = {"rules": "قواعد مدمجة (من غير موديل)", "ollama": "Ollama محلي", "openai": "API متوافق مع OpenAI"}
        inv = {v: k for k, v in labels.items()}
        ctk.CTkLabel(w, text="طريقة المساعد الذكي", font=self.F).pack(pady=(14, 2))
        pv = ctk.StringVar(value=labels.get(self.cfg["ai_provider"], labels["rules"]))
        ctk.CTkOptionMenu(w, values=list(labels.values()), variable=pv, width=300).pack()
        ents = {}
        for k, lab, secret in [("vt_key", "مفتاح VirusTotal (مجاني من virustotal.com)", True),
                               ("ollama_url", "رابط Ollama", False), ("ollama_model", "موديل Ollama", False),
                               ("api_base", "رابط الـ API", False), ("api_key", "مفتاح الـ API", True),
                               ("api_model", "اسم موديل الـ API", False), ("download_dir", "فولدر التحميل", False)]:
            ctk.CTkLabel(w, text=lab, font=self.F).pack(pady=(10, 0))
            e = ctk.CTkEntry(w, width=380, show="*" if secret else "")
            e.insert(0, self.cfg.get(k, ""))
            e.pack()
            ents[k] = e

        def save():
            for k, e in ents.items():
                self.cfg[k] = e.get().strip()
            self.cfg["ai_provider"] = inv[pv.get()]
            CFG_DIR.mkdir(parents=True, exist_ok=True)
            CFG_FILE.write_text(json.dumps(self.cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            w.destroy()
        ctk.CTkButton(w, text="💾 حفظ", command=save).pack(pady=18)


if __name__ == "__main__":
    App().mainloop()
