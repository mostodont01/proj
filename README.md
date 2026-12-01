# proj

Pick a project in the terminal: every project with its status, Git state, last backup and Claude chats.

`proj` opens the list. Arrows move, typing searches, Tab switches grouped / newest first, Enter opens a project
(new chat, resume a chat, terminal here, lazygit, GitHub, status, move), Ctrl+N starts a new one: Claude creates it and
sorts it into a group. `proj NAME` goes to a folder, `proj move NAME GROUP[/NAME]` moves or renames a project together
with its Claude chats and every path that names it (old path stays as a link). `proj help` lists the rest.

Projects live in `~/Projects/<group>/<folder>`; names and statuses are in `~/.config/proj/projects.json`.
With Anna's `anna ideas connect` set up, the panel also shows how many ideas a project has.
Python standard library only. Chats come from [claude-chats](https://github.com/mostodont01/claude-chats).

## Install

    ln -s "$PWD/proj.py" ~/.local/bin/proj

and this in `~/.bashrc` (a function, so the `cd` happens in your shell):

    proj() {
        case "$1" in list|set|move|help|-h|--help) command proj "$@"; return ;; esac
        local out dir cmd
        out=$(command proj "$@") || return
        { read -r dir; mapfile -t cmd; } <<< "$out"
        cd "$dir" || return
        [ ${#cmd[@]} -eq 0 ] || "${cmd[@]}"
    }

Tests: `uvx pytest`
