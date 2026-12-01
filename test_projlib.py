import json, os, time
import pytest
import projlib as L


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    for n, v in dict(HOME=h, ROOT=h / "Projects", CONFIG=h / ".config/proj/projects.json", CLAUDE=h / ".claude/projects",
                     BACKUP=h / "state.json", BACKUP_CFG=h / ".config/laptop-backup").items():
        monkeypatch.setattr(L, n, v)
    (h / ".claude/projects").mkdir(parents=True)
    (h / ".local/bin").mkdir(parents=True)
    return h


def chat(home, cwd, name=None):
    d = home / ".claude/projects" / (name or L.munge(cwd))
    d.mkdir(exist_ok=True)
    (d / "abc.jsonl").write_text('{"type":"mode"}\n' + json.dumps({"cwd": str(cwd)}, separators=(",", ":")) + "\n")
    return d


def test_rewrite_only_whole_names(home):
    old, new = home / "Programming/robots", home / "Projects/robots"
    r = lambda t: L.rewrite(t, old, new)
    assert r(f"Exec={old}/x ~/Programming/robots/** '~/Programming/robots'.") == \
        f"Exec={new}/x ~/Projects/robots/** '~/Projects/robots'."
    for same in (f"{old}-2/x", f"{old}x", "~/Programming/robots.txt", f"/mnt{old}", "Programming/robots"):
        assert r(same) == same
    assert r("%h/Programming/robots/a $HOME/Programming/robots") == "%h/Projects/robots/a $HOME/Projects/robots"


def test_move_everything(home):
    old, new = home / "Programming/my-app", home / "Projects/apps/app"
    (old / ".venv/bin").mkdir(parents=True)
    tool = old / ".venv/bin/tool"
    tool.write_text(f"#!{old}/.venv/bin/python\n"); tool.chmod(0o755)
    (old / "run.py").write_text("x")
    (home / ".local/bin/app").symlink_to(old / "run.py")
    d = home / ".local/share/applications"; d.mkdir(parents=True)
    (d / "a.desktop").write_text(f"Exec={old}/run.py\nPath={old}\n")
    own, sub = chat(home, old), chat(home, old / "cad")
    other = chat(home, home / "Programming/my-app-2")
    rep = L.move(old, new)
    assert (new / "run.py").exists() and old.is_symlink() and os.readlink(old) == str(new)
    assert os.readlink(home / ".local/bin/app") == str(new / "run.py")
    assert (d / "a.desktop").read_text() == f"Exec={new}/run.py\nPath={new}\n"
    assert (new / ".venv/bin/tool").read_text().startswith(f"#!{new}/") and os.access(new / ".venv/bin/tool", os.X_OK)
    assert not own.exists() and not sub.exists() and other.exists()
    assert (L.CLAUDE / L.munge(new)).exists() and (L.CLAUDE / L.munge(new / "cad")).exists()
    assert len(rep["chats"]) == 2 and not rep["chats_skipped"]


def test_move_refuses(home):
    a, b = home / "a", home / "b"
    a.mkdir(); b.mkdir()
    with pytest.raises(ValueError): L.move(a, b)
    with pytest.raises(ValueError): L.move(home / "nope", home / "c")
    (home / "l").symlink_to(a)
    with pytest.raises(ValueError): L.move(home / "l", home / "c")


def test_existing_chats_are_never_overwritten(home):
    old, new = home / "old", home / "new"
    old.mkdir()
    chat(home, old); chat(home, new)
    rep = L.move(old, new)
    assert len(rep["chats_skipped"]) == 1 and (L.CLAUDE / L.munge(old)).exists()


def test_list_info_find(home):
    for k in ("apps/hexcad", "apps/hexview", "robots/car", "apps/.hidden"):
        (L.ROOT / k).mkdir(parents=True)
    L.set_info("apps/hexcad", name="HexCAD", status="active", about=None)
    L.set_info("robots/car", status="idea")
    ps = L.load_projects()
    assert [p.key for p in ps] == ["robots/car", "apps/hexcad", "apps/hexview"]
    assert ps[0].status == "idea" and ps[1].name == "HexCAD"
    assert L.find(ps, "hexcad") is ps[1] and L.find(ps, "car") is ps[0]
    for bad in ("hex", "zzz"):
        with pytest.raises(ValueError): L.find(ps, bad)
    L.move(L.ROOT / "apps/hexcad", L.ROOT / "archive/hexcad", link=False)
    assert "archive/hexcad" in L.load_config() and "apps/hexcad" not in L.load_config()


def test_chats_through_old_links_and_backup(home):
    (L.ROOT / "apps/x").mkdir(parents=True)
    (home / "oldx").symlink_to(L.ROOT / "apps/x")
    ps = L.load_projects()
    L.load_chats(ps, f"2026-12-01 10:00\t{home}/oldx\tid1\tTitle\t\n2026-12-01 09:00\t{home}\tid2\tNo\t\n")
    assert [c[2] for c in ps[0].chats] == ["id1"]
    L.load_backup(ps); assert ps[0].backup == "never" and ps[0].backup_level == 2
    L.BACKUP.write_text(json.dumps({"light": time.time() - 7200}))
    L.load_backup(ps); assert ps[0].backup == "2 h ago (small)"
    L.BACKUP_CFG.mkdir(parents=True); (L.BACKUP_CFG / "include-local").write_text(f"{home}/oldx\n")
    L.load_backup(ps); assert ps[0].backup == "2 h ago" and ps[0].backup_level == 0


def test_git_states(home):
    p = L.ROOT / "apps/g"; p.mkdir(parents=True)
    pr = L.load_projects()[0]
    L.load_git(pr); assert pr.git == "no git"
    L.sh("git", "init", "-q", cwd=p); L.load_git(pr); assert pr.git == "no commits" and pr.git_level == 2
    (p / "f").write_text("x"); L.sh("git", "add", ".", cwd=p)
    L.sh("git", "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", "x", cwd=p)
    (p / "g").write_text("x"); L.load_git(pr); assert pr.git == "1 changed, local only"


def test_move_keeps_tag_rules_for_old_chats(home):
    old, new = home / "Projects/apps/x", home / "Projects/archive/x"
    old.mkdir(parents=True)
    rules = home / ".config/claude-chats/rules"; rules.parent.mkdir(parents=True)
    rules.write_text("# c\n~/Projects/apps/x/** tagx\n~ temp\n")
    L.move(old, new)
    assert rules.read_text() == "# c\n~/Projects/archive/x/** tagx\n~ temp\n~/Projects/apps/x/** tagx\n"


def test_git_unpushed(home):
    def git(*a, cwd): assert L.sh("git", "-c", "user.name=a", "-c", "user.email=a@b", *a, cwd=cwd) is not None
    p = L.ROOT / "apps/g"; p.mkdir(parents=True)
    git("init", "-q", "--bare", str(home / "r.git"), cwd=home)
    git("init", "-q", cwd=p); git("remote", "add", "origin", str(home / "r.git"), cwd=p)
    git("commit", "-q", "--allow-empty", "-m", "1", cwd=p); git("push", "-q", "-u", "origin", "HEAD", cwd=p)
    pr = L.load_projects()[0]
    L.load_git(pr); assert pr.git == "clean"
    git("commit", "-q", "--allow-empty", "-m", "2", cwd=p)
    L.load_git(pr); assert pr.git == "1 to push"


def test_ideas_are_counted(home, monkeypatch):
    f = home / "copy.json"
    monkeypatch.setattr(L, "IDEAS", f)
    p = L.Project(home / "Projects/apps/hexcad", {"name": "HexCAD"})
    for broken in (None, "{", "[]", '{"ideas": 3}'):
        if broken: f.write_text(broken)
        L.load_ideas([p])
        assert p.ideas == 0
    f.write_text(json.dumps({"ideas": [{"project": "HexCAD"}, {"project": "hexcad"}, {"project": ""}, {"project": "Other"}]}))
    L.load_ideas([p])
    assert p.ideas == 2
