# Working on Orc

Read [the product decisions](docs/decisions.md) and relevant parts of
[the operations guide](docs/operations.md). Inside an Orc session, use
`orc status` to see other shared work in this project. Ask the user about
conflicting assumptions, especially changes to shared interfaces.

Keep the C++ CLI usable on its own. Orcspace lives in `contrib/orcspace`
and calls the CLI. Put harness-specific launch details in `scripts/agents`.
Record durable decisions in repository Markdown so a new session can find them.

Test with disposable Git repositories and a temporary `ORC_HOME`. On Linux
or WSL, run `ctest --test-dir build --output-on-failure` after building.
For Orcspace also run
`PATH="$PWD/build:$PATH" python3 -B contrib/orcspace/test_orcspace.py -v`.
Report what changed, which checks ran and what remains unverified. Leave
merging to the user unless asked.
