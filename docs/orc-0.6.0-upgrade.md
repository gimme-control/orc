# Orc 0.6.0 upgrade

Orcspace previously used a private Orc build while the terminal and server
used an older build without `orc usage`. Both reported version 0.5.0.

- WSL and the server now run the same 0.6.0 build. The release number is
  included in the build revision.
- Orcspace links to `contrib/orcspace/orcspace` and uses the terminal's
  `~/.local/bin/orc`. The private installation was removed.
- Both local workers restarted. The server kept its existing isolated worker
  units. Rerunning `orc init` can change those permissions. See [operations](operations.md#the-server).
- Backups on each machine are in `~/orc-backups/orc-0.6.0-wGdVzgfU/`.

Verified matching builds, database integrity and `orc usage` for both
projects. Orc reported 41 runs and emergence reported 14. All 8 CLI suites,
90 Orcspace tests and 2 optional SSH tests passed.

## Next step

Interactive chats bypass the token collector in `scripts/agent-log.py`.
Historical runs have elapsed time but no recorded token counts.
