# Handover

Start with the [README](../README.md) to run the demo and reproduce its checks. The project uses a local virtual environment. Rebuild it from the dependency lock in `requirements.txt` if needed.

| Area | Location |
| --- | --- |
| HTTP routes and app factory | [src/app/api.py](../src/app/api.py) |
| Agent loop, provider and tool registry | [src/agent](../src/agent) |
| Schema and transaction boundaries | [src/storage/sqlite.py](../src/storage/sqlite.py) |
| Evaluation labels and fault fixtures | [evals/cases.py](../evals/cases.py) |
| Unit, persistence and HTTP tests | [tests](../tests) |

To try a new local provider, implement `ModelProvider.decide` as a cancellable async method and pass `Agent(provider)` to `create_app(db_path, agent=...)`. Return a tool call with `kind`, `name` and `arguments`, or a routing action with `kind`, `route` and `confidence`. Keep external side effects out of the provider and reviewer tooling. Use a fresh temporary database when experimenting.

To add a case, set the expected route, reason and ordered tool and status pairs in the fixture before running the harness. Run pytest and regenerate the report after changes to policy, fixtures, tool validation or routes.

The runbook targets one local process with synthetic inputs. The queue provides listing and ticket context. An operator would need a separate workflow to assign and resolve entries. SQLite data lives at `data/ledgerflow.sqlite3` by default. Tests create isolated databases. The project contains no real customer or employer data.
