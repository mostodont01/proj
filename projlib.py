"""proj without the UI: finding projects, their info, moving them."""
import json, os, re, subprocess, time
from pathlib import Path

HOME = Path(os.environ.get("PROJ_HOME") or Path.home())
ROOT = HOME / "Projects"
CONFIG = HOME / ".config/proj/projects.json"
CLAUDE = HOME / ".claude/projects"
BACKUP = HOME / ".local/state/laptop-backup/state.json"
BACKUP_CFG = HOME / ".config/laptop-backup"
IDEAS = HOME / ".local/share/anna/ideas-remote/copy.json"      # kept by `anna ideas sync`
CATEGORIES = ["robots", "hardware", "apps", "tools", "games", "school", "friends", "archive"]
STATUSES = ["active", "paused", "idea", "done"]


def sh(*cmd, cwd=None):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    except OSError:
        return None
    return r.stdout.strip() if r.returncode == 0 else None


# ------------------------------------------------------------------ project list

def load_config():
    """{"apps/hexcad": {"name": .., "status": .., "about": ..}}; broken files are an error, not {}."""
    return json.loads(CONFIG.read_text()) if CONFIG.exists() else {}


def save_config(cfg):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
    tmp.replace(CONFIG)


class Project:
    def __init__(self, path, info):
        self.path, self.cat, self.key = path, path.parent.name, f"{path.parent.name}/{path.name}"
        self.name = info.get("name") or path.name
        self.status = info.get("status") if info.get("status") in STATUSES else "active"
        self.about = info.get("about", "")
        self.git, self.git_level, self.remote = "…", 0, ""      # level: 0 fine, 1 note, 2 warning
        self.chats = []                                         # (time, title, id, folder), newest first
        self.backup, self.backup_level = "–", 0
        self.ideas = 0

    @property
    def last(self):
        return self.chats[0][0] if self.chats else 0

    @property
    def short(self):
        return str(self.path).replace(str(HOME), "~", 1)


def load_projects():
    cfg = load_config()
    found = []
    for cat in CATEGORIES:
        d = ROOT / cat
        if d.is_dir():
            found += [Project(p, cfg.get(f"{cat}/{p.name}", {})) for p in sorted(d.iterdir())
                      if p.is_dir() and not p.is_symlink() and not p.name.startswith(".")]
    return found


def set_info(key, **values):
    cfg = load_config()
    cfg.setdefault(key, {}).update({k: v for k, v in values.items() if v is not None})
    save_config(cfg)


def find(projects, text):
    """The one project `text` names: exact key / folder / name, else a unique part of one."""
    t = text.lower()
    exact = [p for p in projects if t in (p.key.lower(), p.path.name.lower(), p.name.lower())]
    hits = exact or [p for p in projects if t in p.key.lower() or t in p.name.lower()]
    if len(hits) != 1:
        raise ValueError(f"{'no project' if not hits else 'more than one project'} matches '{text}'"
                         + ("" if not hits else ": " + ", ".join(p.key for p in hits)))
    return hits[0]


# ------------------------------------------------------------------ info

def load_git(p):
    def git(*a):
        return sh("git", "--no-optional-locks", *a, cwd=p.path)
    if not (p.path / ".git").exists():
        p.git, p.git_level = "no git", 1
        return
    p.remote = git("remote", "get-url", "origin") or ""
    if git("rev-parse", "HEAD") is None:
        p.git, p.git_level = "no commits", 2
        return
    bits = []
    if n := len((git("status", "--porcelain") or "").splitlines()):
        bits.append(f"{n} changed")
    if not p.remote:
        bits.append("local only")
    elif n := int(git("rev-list", "--count", "--branches", "--not", "--remotes") or 0):
        bits.append(f"{n} to push")
    p.git, p.git_level = (", ".join(bits), 1) if bits else ("clean", 0)


def load_chats(projects, text=None):
    text = sh("claude-chats", "list", "--all") or "" if text is None else text
    for line in text.splitlines():
        f = line.split("\t")
        if len(f) < 4:
            continue
        folder = os.path.realpath(f[1])          # old paths are links to the new place
        hits = [p for p in projects if folder == str(p.path) or folder.startswith(f"{p.path}/")]
        if hits:
            when = time.mktime(time.strptime(f[0], "%Y-%m-%d %H:%M"))
            hits[0].chats.append((when, f[3], f[2], folder))


def load_backup(projects):
    try:
        state = json.loads(BACKUP.read_text())
    except (OSError, ValueError):
        state = {}
    try:
        local = {os.path.realpath(x) for x in (BACKUP_CFG / "include-local").read_text().split("\n") if x}
    except OSError:
        local = set()
    full, light = state.get("full", 0), state.get("light", 0)
    for p in projects:
        small = light > full and str(p.path) not in local
        t = max(full, light)
        p.backup = ago(t) + (" (small)" if small else "") if t else "never"
        p.backup_level = 2 if not t or time.time() - t > 7 * 86400 else 1 if small else 0


def load_ideas(projects):
    """How many ideas from Anna's notebook name each project."""
    try:
        names = [i.get("project", "").lower() for i in json.loads(IDEAS.read_text())["ideas"]]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return
    for p in projects:
        p.ideas = names.count(p.name.lower())


def ago(t):
    if not t:
        return "–"
    s = time.time() - t
    for unit, name in ((86400 * 7, "w"), (86400, "d"), (3600, "h"), (60, "min")):
        if s >= unit:
            return f"{int(s // unit)} {name} ago"
    return "now"


# ------------------------------------------------------------------ moving a project

def munge(path):
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def rewrite(text, old, new):
    """Replace folder `old` by `new` in text, as a full path and as ~/…, but never inside a longer name."""
    for a, b in ((str(old), str(new)), (str(old).replace(str(HOME), "~", 1), str(new).replace(str(HOME), "~", 1)),
                 (str(old).replace(str(HOME), "%h", 1), str(new).replace(str(HOME), "%h", 1)),
                 (str(old).replace(str(HOME), "$HOME", 1), str(new).replace(str(HOME), "$HOME", 1))):
        text = re.sub(r"(?<![\w/~-])" + re.escape(a) + r"(?![\w-]|\.\w)", lambda m: b, text)
    return text


def reference_files(dst):
    """Files outside and inside the project that contain its path (text only)."""
    files = [HOME / ".claude/CLAUDE.md", HOME / "project-roadmap.md", HOME / ".config/claude-chats/rules"]
    for d, pat in ((".local/share/applications", "*.desktop"), (".config/systemd/user", "*.service"),
                   (".config/autostart", "*.desktop"), (".config/laptop-backup", "*"),
                   (".local/share/uv/tools", "*/uv-receipt.toml"),
                   (".local/share/uv/tools", "*/lib/python*/site-packages/*.pth"),
                   (".local/share/uv/tools", "*/lib/python*/site-packages/*.dist-info/direct_url.json")):
        files += (HOME / d).glob(pat)
    for venv in (dst / ".venv", dst / "venv"):
        if venv.is_dir():
            files += [venv / "pyvenv.cfg", *venv.glob("bin/*"), *venv.glob("lib/python*/site-packages/*.pth"),
                      *venv.glob("lib/python*/site-packages/__editable__*.py"),
                      *venv.glob("lib/python*/site-packages/*.dist-info/direct_url.json")]
    return [f for f in files if f.is_file() and not f.is_symlink() and f.name != "password"]


def fix_references(old, new):
    changed = []
    for f in reference_files(new):
        try:
            data = f.read_bytes()
            text = data.decode()
        except (OSError, UnicodeDecodeError):
            continue
        if "\0" in text or (fixed := rewrite(text, old, new)) == text:
            continue
        if f == HOME / ".config/claude-chats/rules":      # older chats keep their old path: keep those rules too
            before, after = text.splitlines(), fixed.splitlines()
            kept = [a for a, b in zip(before, after) if a != b and not a.startswith("#")]
            fixed = fixed.rstrip("\n") + "\n" + "".join(x + "\n" for x in kept)
        f.write_bytes(fixed.encode())            # same inode: keeps the mode
        changed.append(f)
    bin_dir = HOME / ".local/bin"
    for l in bin_dir.iterdir() if bin_dir.is_dir() else ():
        if l.is_symlink() and os.readlink(l).startswith(f"{old}/"):
            target = str(new) + os.readlink(l)[len(str(old)):]
            l.unlink()
            l.symlink_to(target)
            changed.append(l)
    return changed


def chat_cwds(d):
    for f in d.glob("*.jsonl"):
        with f.open("rb") as fh:
            m = re.search(rb'"cwd":"((?:[^"\\]|\\.)*)"', fh.read(400_000))
        if m:
            yield json.loads(b'"' + m[1] + b'"')


def move_chats(old, new):
    """Claude keeps chats in a folder named after the path; rename those of `old` and its subfolders."""
    moved, skipped = [], []
    for d in sorted(CLAUDE.glob(munge(old) + "*")) if CLAUDE.is_dir() else []:
        cwds = list(chat_cwds(d))
        own = [c for c in cwds if munge(c) == d.name and (c == str(old) or c.startswith(f"{old}/"))]
        if own:
            target = CLAUDE / munge(str(new) + own[0][len(str(old)):])
        elif d.name == munge(old) and not cwds:
            target = CLAUDE / munge(new)
        else:
            continue
        if target.exists():
            skipped.append(d)
        else:
            d.rename(target)
            moved.append((d, target))
    return moved, skipped


def claude_inside(path):
    """Process IDs of Claude chats running in `path` (a move would confuse them)."""
    pids = []
    for c in Path("/proc").glob("[0-9]*/comm"):
        try:
            cwd = os.readlink(c.parent / "cwd")
            if c.read_text().strip() == "claude" and (cwd == str(path) or cwd.startswith(f"{path}/")):
                pids.append(int(c.parent.name))
        except OSError:
            pass
    return pids


def move(old, new, link=True):
    """Move a project folder, its chats and every path that names it. Returns a report."""
    old, new = Path(old), Path(new)
    if old.is_symlink() or not old.is_dir():
        raise ValueError(f"{old} is not a project folder")
    if new.exists() or new.is_symlink():
        raise ValueError(f"{new} already exists")
    if pids := claude_inside(old):
        raise ValueError(f"a Claude chat is running in {old} (process {pids[0]}); close it first")
    new.parent.mkdir(parents=True, exist_ok=True)
    os.rename(old, new)                          # same disk: instant, all or nothing
    if link:
        old.symlink_to(new)
    moved, skipped = move_chats(old, new)
    changed = fix_references(old, new)
    cfg = load_config()
    k_old, k_new = (f"{p.parent.name}/{p.name}" for p in (old, new))
    if k_old in cfg and k_old != k_new:
        cfg[k_new] = cfg.pop(k_old)
        save_config(cfg)
    return {"chats": moved, "chats_skipped": skipped, "files": changed}
