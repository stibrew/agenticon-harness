# ICON long-horizon harness

Agentic work on the [ICON](https://www.icon-model.org/) climate model that
outlasts a single context window. You describe one task in `solve.json`,
start Claude Code or opencode in the repository, and the harness keeps the
agent on the goal and inside the limits you set: the memory is a lab record
in git, every build and run is registered and verified, and the rules
(allowed write scope, no `sudo`, no `git push`) are enforced by the runtime,
not only written down.

**Documentation: <https://stibrew.github.io/agenticon-harness/>**

> [!WARNING]
> **Use agents at your own risk, and only after you know your system.**
> This harness lets an AI agent run for hours with little supervision: it
> executes shell commands, edits files, builds and runs code, and uses the
> network your machine gives it. The guard rails reduce the damage a
> mistaken agent can do; they are not a sandbox and do not make an agent
> safe on a machine you do not understand. Before a session, know what the
> agent's user account can read, write and reach, run it in a container or
> a dedicated account where you can, and review what it did before you keep
> or push any of it
> ([Least privilege](docs/least-privilege.md)).
> The software is provided as is, without warranty of any kind; see
> [LICENSE](LICENSE).

## Quick start

![From a fresh clone to the first session](docs/demo/harness-demo.gif)

```bash
git clone https://github.com/stibrew/agenticon-harness my-task && cd my-task
./agenticon init          # writes solve.json and lab_record/
$EDITOR solve.json        # the task: goal, definition of done, allowed scope, ICON paths
claude                    # or opencode
```

One clone holds one task. Sessions can be left unattended; commits stay
local and you push.

## Documentation

| | |
|---|---|
| [Getting started](docs/getting-started.md) | Requirements, the task file, what a session leaves behind |
| [How it works](docs/how-it-works.md) | Lab record, session workflow, evidence, loop detection |
| [Skills](docs/skills.md) | What the agent knows how to do, and the limits of that |
| [Least privilege](docs/least-privilege.md) | What the agent may touch, and where your keys go |
| [Security model](docs/security.md) | What the guard covers and what it cannot |
| [solve.json](docs/solve-json.md) | Every field of the task file |

The sources are in [`docs/`](docs/). [`AGENTS.md`](AGENTS.md) holds the
agent's instructions and the command reference.

## Author

Siddhant Tibrewal (<siddhant.tibrewal@mpimet.mpg.de>), Max Planck Institute
for Meteorology.

## License

BSD 3-Clause, see [LICENSE](LICENSE), except for the third-party content
listed in [Credits and licenses](docs/credits.md). This harness is not
affiliated with or endorsed by the ICON partners.
