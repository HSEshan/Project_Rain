# Building Rain with coding agents

Rain is built by one person working with coding agents, mostly Claude Code, with OpenAI's Codex as a second pair of hands.
This page is about the setup: what the agents are told, what they may do, and how their work is checked.

## The idea

An agent is fast and forgets everything between sessions. So what it needs to know lives in the repository, close to the
code it is about, and what it must not get wrong is checked by something other than the agent.

## What is where

| | |
|---|---|
| [`AGENTS.md`](../AGENTS.md) | The first file any agent reads. Short on purpose: where to look, the hard rules, what "done" means |
| [`.claude/rules/`](../.claude/rules) | One file per area. Each lists the paths it belongs to, so only the rules for the files being changed are loaded |
| [`.claude/skills/`](../.claude/skills) | Step-by-step procedures: a schema change, a deploy, testing a call |
| [`.claude/agents/reviewer.md`](../.claude/agents/reviewer.md) | A reviewer that starts without the author's assumptions and can only read |
| [`.claude/settings.json`](../.claude/settings.json) | Limits the tool enforces: pushing asks first, force-pushing and reading secrets are refused |
| [`architecture.md`](architecture.md) | How the system works and why |

Loading rules by path matters more than it looks. One long guide costs attention on every task, and most of it is about
something else.

## How a change is made

1. **A plan first**, for anything larger than a fix: the goal, what is out of scope, the steps, and how each will be verified.
   The owner decides; the agent proposes.
2. **One step at a time**, each of which leaves the live site working. A schema change that breaks the old code ships in two
   releases: first add the new way, later remove the old one.
3. **Tests that have been seen to fail.** A regression test counts only after it failed on the broken code.
4. **Review by someone else.** The reviewer agent gets the plan and the diff, not the conversation. Well-defined pieces go to
   Codex in a separate worktree. Its report is treated as a claim: the diff is read and the tests are run again.
5. **CI decides.** Unit tests, a full stack end to end, a small load test, and a comparison of the API with the types the
   frontend uses. The production images are built only after all of that passes.
6. **The owner approves each deploy.** The release script backs up first, checks the server before it changes anything, replaces one
   service at a time, and stops at the first surprise.

## Mistakes that became rules

| What happened | What changed |
|---|---|
| A test covered a bug and passed on the broken code too, because it could not create the conditions | A regression test must be seen failing first |
| Code broken on purpose, to watch a test fail, was committed and pushed. CI stopped it before a deploy | Break a copy, and read the diff of the source before committing |
| Three separate bugs lost messages silently, all from background tasks nobody waited for | No detached tasks: await it, or use a task group |
| A two-tab call test played a loud tone into the owner's headphones | Synthetic microphones are silent, and test tabs are deafened |
| A flag in the production Dockerfile never ran, because compose overrode the command | The command is written in exactly one place |
| Calls sent directly between browsers never worked across real networks | Calls go through a media server, and agents are told not to reopen it |
| A schema change generated while the image held old models came out empty | The migration skill starts with rebuilding |
| Guides went out of date when files were renamed | A test checks that every file they name exists |

The last one shows the preferred direction. A sentence in a guide is a request; a test, a lint rule or a permission is not.

## Measured, not assumed

Agents are good at sounding sure, so performance claims need a number, and the same test before and after. To get
realistic ones, load tests use simulated users that sign in, chat and join calls, and check that every message arrives
once and in order. That is how several real problems were found, such as a database query that
grew slower with every message ever sent. Results are in the
[load test notes](../backend/tests/load/README.md) and the [README](../README.md#measured).

## What stays private

Server addresses, deploy scripts, day-to-day status and open security work are not in this repository. An agent without them
is told to ask.
