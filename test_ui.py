"""The real picker in a pseudo-terminal, with a throwaway home folder."""
import fcntl, os, pty, select, struct, subprocess, sys, termios, time
from pathlib import Path

PROJ = Path(__file__).with_name("proj.py")


def run(home, *keys):
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 130, 0, 0))
    r, w = os.pipe()
    env = dict(os.environ, PROJ_HOME=str(home), TERM="xterm-256color", PATH="/usr/bin:/bin")
    p = subprocess.Popen([sys.executable, str(PROJ)], stdin=slave, stdout=w, stderr=slave, env=env,
                         start_new_session=True, preexec_fn=lambda: fcntl.ioctl(2, termios.TIOCSCTTY, 0))
    os.close(slave); os.close(w)

    def drain(t):
        end, out = time.time() + t, b""
        while time.time() < end:
            if select.select([master], [], [], 0.05)[0]:
                try: out += os.read(master, 65536)
                except OSError: break
        return out
    screen = drain(1.5)
    for k in keys:
        os.write(master, k.encode()); screen += drain(0.5)
    p.wait(5)
    return p.returncode, os.read(r, 65536).decode().splitlines(), screen.decode(errors="replace")


def home(tmp_path):
    for k in ("apps/hexcad", "robots/car"):
        (tmp_path / "Projects" / k).mkdir(parents=True)
    return tmp_path


def test_search_and_new_chat(tmp_path):
    h = home(tmp_path)
    code, out, screen = run(h, "hex", "\r", "\r")
    assert code == 0 and out == [f"{h}/Projects/apps/hexcad", "claude"] and "New project" in screen


def test_quit_prints_nothing(tmp_path):
    assert run(home(tmp_path), "\x1b")[:2] == (1, [])


def test_new_project(tmp_path):
    h = home(tmp_path)
    code, out, _ = run(h, "\x0e", "a lamp", "\r")
    assert code == 0 and out[:2] == [f"{h}/Projects", "claude"] and len(out) == 3 and "a lamp" in out[2]


def test_cli(tmp_path):
    h = home(tmp_path)
    def cli(*a):
        return subprocess.run([sys.executable, str(PROJ), *a], capture_output=True, text=True,
                              env=dict(os.environ, PROJ_HOME=str(h)))
    assert cli("set", "apps/hexcad", "--name", "HexCAD", "--status", "done").returncode == 0
    assert cli("set", "apps/nope", "--name", "x").returncode == 1
    assert "HexCAD\tdone" in cli("list").stdout
    assert cli("move", "hexcad", "archive/old-hexcad").returncode == 0
    assert cli("old-hexcad").stdout.strip() == f"{h}/Projects/archive/old-hexcad"
    assert cli("move", "car", "nowhere").returncode == 1


def test_ideas_in_the_panel(tmp_path):
    h = home(tmp_path)
    d = h / ".local/share/anna/ideas-remote"
    d.mkdir(parents=True)
    (d / "copy.json").write_text('{"ideas": [{"project": "hexcad"}, {"project": "hexcad"}, {"project": "hexcad"}]}')
    assert "3 ideas" in run(h, "hex", "\x1b", "\x1b")[2]
