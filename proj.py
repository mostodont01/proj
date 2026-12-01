#!/usr/bin/env python3
"""proj: pick a project in the terminal.

  proj                         the list (arrows, type to search, Enter; Ctrl+N = new project)
  proj NAME                    go to a project's folder
  proj new [IDEA]              Claude creates a new project in ~/Projects and sorts it
  proj list                    all projects, tab-separated
  proj move NAME GROUP[/NAME]  move / rename a project and fix every path to it
  proj set GROUP/FOLDER [--name N] [--status S] [--about A]

The interactive ones print a folder and a command (one word per line) for the `proj` shell
function in ~/.bashrc, which cd's there and runs it. Your data: ~/.config/proj/projects.json
"""
import argparse, curses, locale, os, shutil, subprocess, sys, textwrap, threading
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import projlib as L

PANEL_X = 96                 # the info panel starts here on wide terminals
NEW = "＋ New project"


def new_prompt(idea):
    idea = " ".join(idea.split())
    return " ".join(f"""I'm starting a new project from `proj`{': ' + idea if idea else '. Ask me what it is.'}
Set it up for me: 1) If something important is unclear, ask me first (briefly).
2) Choose its group, one of the folders in {L.ROOT}: {', '.join(L.CATEGORIES[:-1])}; and a short lowercase folder name
with dashes. Tell me your choice in one line; check that no similar project exists (`command proj list`).
3) Create {L.ROOT}/<group>/<folder> and work only in there: README, git, first commit, and GitHub as my CLAUDE.md says.
Don't publish school or friends' projects, or anything private, without asking.
4) Register it: `command proj set <group>/<folder> --name "..." --status idea|active --about "one line"`.
5) Add it to ~/project-roadmap.md and tag this chat. 6) Then plan the first steps with me; don't build it all at once.
Finish by telling me to open it with `proj`, so later chats start in its folder.""".split())


class App:
    def __init__(self, projects):
        self.all, self.query, self.sel, self.top = projects, "", 1 if projects else 0, 0
        self.grouped, self.page, self.asel, self.msg = True, None, 0, ""
        self.menu, self.idea, self.result = None, None, None

    # ---------------------------------------------------------------- data
    def visible(self):
        words = self.query.lower().split()
        ps = [p for p in self.all
              if all(w in f"{p.name} {p.short} {p.cat} {p.status} {p.about}".lower() for w in words)]
        ps.sort(key=lambda p: (L.CATEGORIES.index(p.cat) if self.grouped else 0, -p.last, p.name.lower()))
        return ps

    def rows(self):
        """Selectable rows: the New row, then projects."""
        return [NEW, *self.visible()]

    def leave(self, folder, *cmd):
        self.result = [str(folder), *cmd]

    def launch(self, *cmd):
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        self.msg = "opened"

    def actions(self, p):
        a = [("New Claude chat", lambda: self.leave(p.path, "claude"))]
        if p.chats:
            a.append(("Resume last chat", lambda: self.leave(p.chats[0][3], "claude", "--resume", p.chats[0][2])))
        a.append(("Terminal here", lambda: self.leave(p.path)))
        if shutil.which("code"):
            a.append(("Open in VS Code", lambda: self.launch("code", str(p.path))))
        a.append(("Open the folder", lambda: self.launch("xdg-open", str(p.path))))
        if p.git != "no git":
            a.append(("lazygit", lambda: self.leave(p.path, "lazygit")))
        if "github.com" in p.remote:
            url = p.remote.removesuffix(".git").replace("git@github.com:", "https://github.com/")
            a.append(("GitHub page", lambda: self.launch("xdg-open", url)))
        a.append(("Change status…", lambda: self.open_menu(
            "Status", [(s, lambda s=s: self.set_status(p, s)) for s in L.STATUSES])))
        a.append(("Move to another group…", lambda: self.open_menu(
            "Move to", [(c, lambda c=c: self.move(p, c)) for c in L.CATEGORIES if c != p.cat])))
        for t, title, sid, folder in p.chats[:6]:
            a.append(("chat: " + title, lambda sid=sid, folder=folder: self.leave(folder, "claude", "--resume", sid)))
        return a

    def open_menu(self, title, items):
        self.menu = [title, items + [("cancel", lambda: None)], 0]

    def set_status(self, p, s):
        L.set_info(p.key, status=s)
        p.status, self.msg = s, f"status: {s}"

    def move(self, p, cat):
        try:
            rep = L.move(p.path, L.ROOT / cat / p.path.name)
        except (ValueError, OSError) as e:
            self.msg = str(e)
            return
        new = L.Project(L.ROOT / cat / p.path.name, L.load_config().get(f"{cat}/{p.path.name}", {}))
        new.git, new.git_level, new.remote = p.git, p.git_level, p.remote
        new.backup, new.backup_level = p.backup, p.backup_level
        new.chats = [(t, title, i, os.path.realpath(f)) for t, title, i, f in p.chats]
        self.all[self.all.index(p)] = self.page = new
        self.asel = 0
        self.msg = f"moved to {new.short}" + (f" ({len(rep['chats_skipped'])} chat folders left)" if rep["chats_skipped"] else "")

    # ---------------------------------------------------------------- main loop
    def run(self, scr):
        curses.curs_set(0); curses.use_default_colors(); scr.timeout(200)
        rich = curses.COLORS >= 256
        for n, c, b in ((1, 209, 3), (2, 244, 7), (3, 110, 6), (4, 108, 2), (5, 179, 3), (6, 203, 1)):
            curses.init_pair(n, c if rich else b, -1)
        self.c = [0] + [curses.color_pair(n) for n in range(1, 7)]
        self.scr = scr
        while not self.result:
            scr.erase()
            self.h, self.w = scr.getmaxyx()
            if self.idea is not None: self.draw_new()
            elif self.page: self.draw_page()
            else: self.draw_list()
            scr.refresh()
            try:
                k = scr.get_wch()
            except curses.error:
                continue
            if k in ("\r", curses.KEY_ENTER): k = "\n"
            if self.idea is not None: self.key_new(k)
            elif self.menu: self.key_menu(k)
            elif self.page: self.key_page(k)
            elif self.key_list(k) == "quit": return

    def put(self, y, x, s, attr=0):
        if 0 <= y < self.h and x < self.w - 1:
            self.scr.addnstr(y, x, s, self.w - 1 - x, attr)

    def footer(self, s):
        self.put(self.h - 1, 2, s, self.c[2])

    # ---------------------------------------------------------------- list
    def draw_list(self):
        c, sel_rows = self.c, self.rows()
        self.sel = max(0, min(self.sel, len(sel_rows) - 1))
        self.put(1, 2, "Projects", curses.A_BOLD)
        self.put(1, 12, f"{len(sel_rows) - 1} of {len(self.all)}", c[2])
        self.put(3, 2, "⌕ " + (self.query or "type to search"), 0 if self.query else c[2])
        xs = (4, 26, 37, 60, 80)
        for x, t in zip(xs, ("Project", "Status", "Git", "Backup", "Last chat")):
            self.put(5, x, t, c[2])
        rows, prev = [(0, NEW), None], None
        for i, p in enumerate(sel_rows[1:], 1):
            if self.grouped and p.cat != prev:
                if prev: rows.append(None)
                rows.append(p.cat)
                prev = p.cat
            rows.append((i, p))
        body = max(1, self.h - 9)
        cur = next(n for n, r in enumerate(rows) if isinstance(r, tuple) and r[0] == self.sel)
        self.top = max(min(self.top, 0 if self.sel <= 1 else cur), cur - body + 1, 0)
        self.top = min(self.top, max(0, len(rows) - body))
        st = {"active": c[4], "paused": c[5], "idea": c[3], "done": c[2]}
        level = (c[2], c[5], c[6])
        for n, r in enumerate(rows[self.top:self.top + body]):
            y = 6 + n
            if isinstance(r, str):
                self.put(y, 2, r, c[3] | curses.A_BOLD)
            elif r:
                i, p = r
                on = i == self.sel
                hot = c[1] | curses.A_BOLD if on else 0
                if on: self.put(y, 2, "❯", hot)
                if p is NEW:
                    self.put(y, xs[0], NEW, hot or c[2])
                    continue
                self.put(y, xs[0], p.name if len(p.name) < 22 else p.name[:20] + "…", hot)
                self.put(y, xs[1], p.status, st[p.status])
                self.put(y, xs[2], p.git[:22], level[p.git_level])
                self.put(y, xs[3], p.backup, level[p.backup_level])
                self.put(y, xs[4], L.ago(p.last), c[2])
        p = sel_rows[self.sel]
        if p is not NEW:
            if self.w >= PANEL_X + 30: self.draw_panel(p)
            else: self.put(self.h - 2, 2, f"{p.short}   {p.about}", c[2])
        self.footer("↑↓ move   Enter open   Ctrl+N new   Tab " + ("newest first" if self.grouped else "group")
                    + "   Esc " + ("clear search" if self.query else "quit"))

    def draw_panel(self, p):
        c, x, width = self.c, PANEL_X, self.w - PANEL_X - 2
        put = lambda y, *a: y < self.h - 2 and self.put(y, *a)      # keep off the footer
        for y in range(3, self.h - 2):
            put(y, x - 3, "│", c[2])
        put(3, x, p.name, c[1] | curses.A_BOLD)
        put(4, x, f"{p.cat} · {p.status}", c[2])
        y = 6
        for line in textwrap.wrap(p.about, width):
            put(y, x, line); y += 1
        y += bool(p.about)
        for a, b in self.info(p):
            put(y, x, a, c[2])
            for line in textwrap.wrap(b, max(10, width - 9)) or [""]:
                put(y, x + 9, line); y += 1
        room = self.h - 3 - (y + 2)
        if p.chats and room > 0:
            put(y + 1, x, "Recent chats", c[3] | curses.A_BOLD); y += 2
            for t, title, *_ in p.chats[:min(room, 8)]:
                when = L.ago(t)
                n = width - len(when) - 2
                put(y, x, title if len(title) <= n else title[:n - 1] + "…")
                put(y, x + width - len(when), when, c[2]); y += 1

    def info(self, p):
        return [("Folder", p.short), ("Git", p.git), ("GitHub", p.remote.removesuffix(".git").split("github.com/")[-1] or "–"),
                ("Backup", p.backup), ("Chats", str(len(p.chats)))] \
            + ([("Ideas", f"{p.ideas} idea{'s' if p.ideas != 1 else ''}")] if p.ideas else [])

    def key_list(self, k):
        rows = self.rows()
        if k == curses.KEY_UP: self.sel -= 1
        elif k == curses.KEY_DOWN: self.sel += 1
        elif k == curses.KEY_PPAGE: self.sel -= 10
        elif k == curses.KEY_NPAGE: self.sel += 10
        elif k == curses.KEY_HOME: self.sel = 0
        elif k == curses.KEY_END: self.sel = len(rows) - 1
        elif k == "\x0e": self.idea = ""
        elif k in ("\n", curses.KEY_RIGHT):
            if rows[self.sel] is NEW: self.idea = ""
            else: self.page, self.asel, self.msg = rows[self.sel], 0, ""
        elif k == "\t":
            keep = rows[self.sel]
            self.grouped = not self.grouped
            self.sel = self.rows().index(keep)
        elif k == "\x1b":
            if not self.query: return "quit"
            self.search("")
        elif k in (curses.KEY_BACKSPACE, "\x7f", "\b"): self.search(self.query[:-1])
        elif isinstance(k, str) and k.isprintable(): self.search(self.query + k)
        self.sel = max(0, min(self.sel, len(self.rows()) - 1))

    def search(self, text):
        self.query = text
        self.sel = 1 if len(self.rows()) > 1 else 0

    # ---------------------------------------------------------------- project page
    def draw_page(self):
        c, p = self.c, self.page
        self.put(1, 2, p.name, c[1] | curses.A_BOLD)
        self.put(1, 4 + len(p.name), f"{p.cat} · {p.status}", c[2])
        self.put(2, 2, p.about)
        for n, (a, b) in enumerate(self.info(p)):
            self.put(4 + n, 2, a, c[2]); self.put(4 + n, 12, b)
        if self.menu:
            title, items, cur = self.menu
            self.put(10, 2, title, c[3] | curses.A_BOLD)
            self.options(11, [i[0] for i in items], cur)
        else:
            acts = [a[0] for a in self.actions(p)]
            fixed = sum(not a.startswith("chat: ") for a in acts)
            self.options(10, acts[:fixed], self.asel)
            if fixed < len(acts):
                self.put(11 + fixed, 2, "Recent chats", c[3] | curses.A_BOLD)
                self.options(12 + fixed, [a[6:] for a in acts[fixed:]], self.asel - fixed)
                for n, ch in enumerate(p.chats[:6]):
                    self.put(12 + fixed + n, 64, L.ago(ch[0]), c[2])
        if self.msg: self.put(self.h - 3, 2, self.msg, c[5])
        self.footer("↑↓ move   Enter do it   ← / Esc back")

    def options(self, y, labels, cur):
        for n, label in enumerate(labels):
            on = n == cur
            if on: self.put(y + n, 2, "❯", self.c[1] | curses.A_BOLD)
            self.put(y + n, 4, label[:58], self.c[1] | curses.A_BOLD if on else 0)

    def key_page(self, k):
        acts = self.actions(self.page)
        if k == curses.KEY_UP: self.asel = (self.asel - 1) % len(acts)
        elif k == curses.KEY_DOWN: self.asel = (self.asel + 1) % len(acts)
        elif k == "\n":
            self.msg = ""
            acts[self.asel][1]()
        elif k in ("\x1b", curses.KEY_LEFT):
            keep, self.page = self.page, None
            rows = self.rows()
            self.sel = rows.index(keep) if keep in rows else 0

    def key_menu(self, k):
        title, items, cur = self.menu
        if k == curses.KEY_UP: self.menu[2] = (cur - 1) % len(items)
        elif k == curses.KEY_DOWN: self.menu[2] = (cur + 1) % len(items)
        elif k in ("\x1b", curses.KEY_LEFT): self.menu = None
        elif k == "\n":
            self.menu = None
            items[cur][1]()

    # ---------------------------------------------------------------- new project
    def draw_new(self):
        c = self.c
        self.put(1, 2, "New project", c[1] | curses.A_BOLD)
        self.put(3, 2, "What do you want to make? Claude creates it, picks the group and the name.")
        for n, line in enumerate(textwrap.wrap("> " + self.idea + "▏", max(20, self.w - 6))):
            self.put(5 + n, 2, line)
        self.footer("Enter start the chat (empty is fine, Claude asks)   Esc back")

    def key_new(self, k):
        if k == "\x1b": self.idea = None
        elif k == "\n": self.leave(L.ROOT, "claude", new_prompt(self.idea))
        elif k in (curses.KEY_BACKSPACE, "\x7f", "\b"): self.idea = self.idea[:-1]
        elif isinstance(k, str) and k.isprintable(): self.idea += k


def interactive():
    """Draw on the terminal even inside $(...); stdout only gets the result."""
    out = os.dup(1)
    tty = os.open("/dev/tty", os.O_RDWR)
    os.dup2(tty, 0); os.dup2(tty, 1)
    os.environ.setdefault("ESCDELAY", "25")
    ps = L.load_projects()
    L.load_chats(ps); L.load_backup(ps); L.load_ideas(ps)
    if anna := shutil.which("anna"):             # refresh the copy for the next time; does nothing offline
        subprocess.Popen([anna, "ideas", "sync", "--max-age", "600"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    for n in range(4):
        threading.Thread(target=lambda n=n: [L.load_git(p) for p in ps[n::4]], daemon=True).start()
    app = App(ps)
    try:
        curses.wrapper(app.run)
    except KeyboardInterrupt:
        return 1
    if not app.result: return 1
    os.write(out, ("\n".join(app.result) + "\n").encode())
    return 0


def main(argv):
    locale.setlocale(locale.LC_ALL, "")
    if not argv: return interactive()
    cmd, args = argv[0], argv[1:]
    try:
        if cmd in ("-h", "--help", "help"): print(__doc__.strip())
        elif cmd == "list":
            ps = L.load_projects()
            L.load_chats(ps); L.load_backup(ps)
            for p in ps:
                L.load_git(p)
                print(p.key, p.name, p.status, p.git, p.backup, L.ago(p.last), sep="\t")
        elif cmd == "new":
            print(L.ROOT, "claude", new_prompt(" ".join(args)), sep="\n")
        elif cmd == "set":
            a = argparse.ArgumentParser(prog="proj set")
            a.add_argument("key"); a.add_argument("--name"); a.add_argument("--about")
            a.add_argument("--status", choices=L.STATUSES)
            o = a.parse_args(args)
            if not any(p.key == o.key for p in L.load_projects()):
                raise ValueError(f"no project folder {L.ROOT}/{o.key}")
            L.set_info(o.key, name=o.name, status=o.status, about=o.about)
        elif cmd == "move":
            if len(args) != 2: raise ValueError("usage: proj move NAME GROUP[/NAME]")
            p = L.find(L.load_projects(), args[0])
            cat, _, name = args[1].partition("/")
            if cat not in L.CATEGORIES or "/" in name: raise ValueError("groups: " + ", ".join(L.CATEGORIES))
            rep = L.move(p.path, L.ROOT / cat / (name or p.path.name))
            print(f"moved to {cat}/{name or p.path.name}; {len(rep['chats'])} chat folders, {len(rep['files'])} files fixed")
            for d in rep["chats_skipped"]: print("chat folder left alone:", d)
        else:
            print(L.find(L.load_projects(), " ".join(argv)).path)
    except ValueError as e:
        print("proj:", e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
