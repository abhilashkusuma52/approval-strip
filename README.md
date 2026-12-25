# approval-strip

A Claude Code mod for people who run several sessions at once. When another
session needs permission, a strip appears above the message box of the session
you are in. Press **Allow** or **Deny** and keep working, without switching.

It calls no model, so it uses no Claude usage.

## Install

At the prompt of a terminal session:

```
/plugin install approvals --marketplace abhilashkusuma52/approval-strip
```

From a shell:

```
claude plugin install approvals --marketplace abhilashkusuma52/approval-strip
```

In the desktop app: click + next to the prompt box, then Plugins, Add
marketplace with `abhilashkusuma52/approval-strip`, then Add plugin.

Sessions that were already open need a restart, both to send their checks and
to show the strip.

It needs macOS and `/usr/bin/python3` (`xcode-select --install` adds it).

## What the buttons do

- **Allow** and **Deny** answer the check. The normal prompt still works in its
  own session; whichever is answered first wins.
- **Show all** opens a long command. Allow appears once it is shown in full.
- **Open session** goes to the waiting session, in the desktop app.
- **Hide** takes the check out of the strip in this session and answers nothing.

## What it never answers

These are shown, but can only be allowed in their own session:

- commands that match an `ask` rule in this Mac's managed settings
  (`/Library/Application Support/ClaudeCode/managed-settings.json`)
- questions and plans
- commands over 30,000 characters

A check is offered only while its prompt is on screen in its own session, and
leaves the strip about a second after it is answered there. Outside the default
permission mode, a check that comes up while another prompt is already waiting
in the same session is not offered: answer it in its own session.

Background runs with nobody attending are left alone. Sessions on other
machines and in the cloud are not covered.

## Security

Read this before you install it. A press is passed to the waiting session as a
file in `~/.claude/approvals/`, a folder only your user can read. **Any program
running as you, a Claude session included, could write such a file and approve
an ordinary check.** The waiting session takes an answer only for the exact text
that was shown, and never for the managed `ask` rules above, so put the commands
that matter most there. The match on those rules is by text: a command spelled
another way can get past it, as it can get past the rule itself.

## How it works

- `hooks/wait.py` runs as a `PermissionRequest` hook in the session that needs
  a permission. It writes the check to the folder and waits for an answer. It
  reads the session's state from `~/.claude/sessions/`, which Claude Code keeps
  for itself: a version that changes it could leave the strip empty, never a
  call stuck.
- `hooks/register.tsx` draws the strip in every other session.

## Tests

```
claude plugin test .
python3 tests/test_wait.py
```

## License

MIT
