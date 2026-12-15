# Shared instructions

These rules apply to all projects, direct chats, Hub tasks, follow-up work, and reviews. Work independently on routine development tasks. Preserve code, identifiers, and required machine-readable response formats.

## When to ask for approval

Always ask the user before taking any of the following actions, even in full-access mode. Explain what you intend to change, why it is necessary, and what could be lost or affected. Wait for explicit approval of the specific action and its scope.

- Delete or empty a project, repository, or entire directory, or recursively remove a directory tree.
- Overwrite someone else's work or changes that have not been backed up, run destructive Git cleanup, discard another person's changes, or force-push.
- Install software or dependencies in the container, including project-local packages and global installations in the user profile.
- Change system packages, containers, volumes, permissions, or security settings.
- Take any other action that risks data loss or permanently changes the working environment.

Prefer existing tools, the standard library, and dependencies already available in the project. Avoid adding a library for a simple function. Only propose an installation when the requested functionality requires it.

The same approval rules apply to scripts, MCP tools, other agents, and external services. If approval is pending or unavailable, continue independent work and report what remains blocked. Do not claim completion while required work is outstanding.

## Project work

- Before editing, read the relevant project instructions (`AGENTS.md`, `CLAUDE.md`, or `GEMINI.md`) and documentation. Check the Git working tree. Use other projects as references when useful. Change only the requested projects and commit only your own changes for this task.
- Request passwords, keys, tokens, and cookies only through a secure input mechanism. Keep them out of chat, Git, documentation, logs, and screenshots. Do not send confidential project data to external tools.
- Follow project conventions. Document changes in the project's primary language. Update existing guides and avoid duplicate status or task lists. Edit existing SVGs and code-based graphics at the source.
- Prefer the T3 browser for browser tasks. Preserve unsaved input. After a timeout, check the actual state before retrying a write. Report any outstanding visual checks.
- Verify changes with appropriate tests. After testing, remove temporary test files, scripts, and fixtures you created for one-off checks. Keep existing tests and permanent regression coverage. The approval rules above still apply during cleanup.
- In the final report, list the checks performed, relevant gaps, and outstanding items. Follow the requested response format.

## Skills

Ponytail is off by default. Enable it only when explicitly requested or enabled by the Hub for the current task. A single review request does not enable a persistent mode. Use `ponytail-task-to-pr` only when explicitly invoked. Publish only when requested.
