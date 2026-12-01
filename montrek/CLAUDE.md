# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Montrek is a Django-based data management platform following a **data warehouse hub-satellite architecture**. It supports report generation, async task processing, REST API, optional OIDC auth, and LLM integrations.

- The working directory for all Django commands is `montrek/` (this directory). The Makefile, `.env`, `docker-compose.yml`, `pyproject.toml`, `.pre-commit-config.yaml` and `CONTRIBUTION_CRITERIA.md` live one level up, in the project root (`../`).
- `mt_*` directories inside `montrek/` are **instance apps in repositories of their own**, built on the framework. Run git, commits and pull requests inside the `mt_*` directory, not in montrek; each has its own CI. Their names may be confidential (see Comments).

## Architecture

### Layers: view → manager → repository / module

A request flows through the layers in one direction:

- **Views** handle the HTTP side: forms, redirects, templates, permissions. They call a manager (`self.manager`, or another manager they create), never a repository directly, and show the manager's `messages` with `show_messages()`.
- **Managers** hold the business logic: rules, state changes, transactions, and calls into other managers (e.g. `MailingManager`). They read and write through repositories and use modules for computations. They report to the user through `self.messages` (`MontrekMessage*`), not `django.contrib.messages`, and never touch the HTTP request.
- **Repositories** hold every query (see below).
- **Modules** (`modules/`) are self-contained helpers for a manager or a view: formatting, parsing, comparisons, file handling. They get their data passed in. They import no managers, repositories or views, and have no transactions or messages. A module that needs to read or write the database is a manager.

Dependencies only point down the list: a manager never imports a view, and a module imports none of the layers above it. When a manager needs something only the view layer has (e.g. saving a form through a view), the view passes it in as a callable. A circular import between the layers is a sign that something sits in the wrong one.

### Model Architecture (Hub-Satellite)

All domain models inherit from abstract base classes in `baseclasses/models.py`:

- **`MontrekHubABC`** (`TimeStampMixin` + `StateMixin` + `UserMixin`): the identity of a domain object, with timestamps, state validity period (`state_date_start`/`state_date_end`) and the `created_by` user. Mutable attributes never go on the hub.
- **Satellites** hold the attributes, linked to the hub via `HubForeignKey`; every change is a new version. `MontrekSatelliteABC` for static attributes, `MontrekTimeSeriesSatelliteABC` for values per value date, `MontrekTypeSatelliteABC` for type tables. Each satellite declares `identifier_fields`, the fields that identify a version's object (e.g. `["hub_entity_id"]`).
- **Links** between hubs: `MontrekOneToOneLinkABC`, `MontrekOneToManyLinkABC`, `MontrekManyToManyLinkABC` — never a bare `ForeignKey` from hub to hub.
- Temporal validity is `StateMixin`'s `state_date_start`/`state_date_end`, never ad-hoc `valid_from`/`is_active` fields. `AlertMixin` adds `alert_level`/`alert_message`.

### Repositories & Query Pipeline

Domain queries are built by **repositories** (`*/repositories/*.py`), preferably through the annotation pipeline. Direct ORM calls are the exception and also live in repositories (see Conventions). Pipeline: `MontrekRepository.set_annotations()` registers fields (`add_satellite_fields_annotations`, `add_linked_satellites_field_annotations`, `add_linked_hub_id`, or `annotator.add_annotation(name, SomeSubqueryBuilder(...))`) → `Annotator` collects them → `QueryBuilder.build_queryset()` applies them.

- **Joined, cheap to filter and sort on**: hub fields (`hub_entity_id`, `created_at`, `created_by`), satellite fields without a `hub_satellite_filter`, and scalar (to-one) linked satellites with plain column filters. Each satellite or link hop is one LEFT JOIN; its fields are plain columns.
- **Still correlated subqueries, expensive to filter and sort on**: satellites with a `hub_satellite_filter`, to-many linked satellites (aggregates, one subquery per field), linked satellites with `cross_satellite_filters`/`value_date_scope_path`/non-column filters, and time-series helpers (sums, previous values, linked hub counts and ids).
- To narrow by a linked hub, use `filter_by_linked_hub()` rather than filtering on a linked annotation or joining the link chain: it reads the hub ids first, which keeps the planner's estimates sane.
- `annotator.remove_annotations((...))` prunes fields a subclass never renders: each subquery-backed field removed is one subquery fewer; a joined satellite disappears once all its fields are removed.
- A builder whose `build()` takes a `queryset` parameter receives the intermediate queryset, to pre-compute values in Python and emit literal `Value()`s (see `montrek_example/repositories/hub_a_repository.py`).
- Check what a query compiles to with `str(qs.query)`: count `SELECT` (subqueries) and `JOIN`.

### Query Performance: SQL vs Python

Do set-based work (filter, sort, paginate, aggregate, join) in SQL — always. But a **display-only, per-row derived value** is often cheaper in Python:

- Postgres can't reference a sibling `SELECT` alias, so a Django annotation referencing **other annotations** re-inlines their full SQL — duplicating expensive subqueries already selected as columns. A `CASE` over two expensive annotations can double the query.
- Move such a value to Python **only if** it's never used in `.filter()`/`.order_by()`/`.aggregate()`, its inputs are already-selected columns, and the row set is bounded. Compute it in the table element's `get_value()`.
- When porting SQL→Python, mirror SQL semantics exactly: NULL comparisons (`NOT (x = NULL)` is NULL, not `True`) and rounding mode (Postgres half-away-from-zero vs Python banker's `round()`).
- Verify with `len(str(qs.query))` + `SELECT` count before/after, and `qs.explain(analyze=True)`.

### Views

Views derive from the base views in `baseclasses/views.py`, not from Django's generic views or as function views: `MontrekTemplateView`, `MontrekListView`, `MontrekDetailView`, `MontrekCreateView`, `MontrekUpdateView`, `MontrekDeleteView`, `MontrekRestApiView`, `MontrekDownloadView`, `MontrekRedirectView`; `MontrekReportView` is in `reporting/views.py`. HTMX partials use `MontrekHtmxRowRenderMixin`, `MontrekHtmxRowActionView` and `MontrekInlineFieldEditView`. `MontrekApiViewMixin` adds the REST API.

### Framework Mechanics

What the base classes do for you, and what to know before relying on it:

- **Session data**: managers and repositories are built from a view's `session_data` (`MontrekViewMixin.session_data`): GET/POST parameters, URL kwargs, the Django session, `user_id`, `host_url`, `request_path`. A view narrows it with `view_dependent_session_data()`. The session's date range (`start_date`/`end_date`) and a pinned `reference_date` change what `receive()` returns; a manager for internal lookups gets only the keys it needs (e.g. `{"user_id": ...}`).
- **Writing**: `repository.create_by_dict(data)` creates or updates a hub with its satellites and links; a dict with `hub_entity_id` changes that hub, and an unchanged satellite is not versioned again.
- **View models**: a repository with a view model (`view_model`, `store_in_view_model()`) reads from a materialised table that its writes refresh. Data created by factories bypasses that, so tests call `<Repository>({}).store_in_view_model()` after creating it.
- **Errors**: raise a `MontrekError` (`baseclasses/errors/montrek_user_error.py`) subclass for anything the user should read; `MontrekErrorMiddleware` turns it into a message on the page. `PermissionDenied` goes through `PermissionErrorMiddleware`.
- **Access**: each app's `MontrekAppConfig` sets an `access_policy` (`AccessPolicy.OPEN`/`RESTRICTED`, `baseclasses/access.py`) and `access_permissions` per `AccessKind` (`VIEW`, `CREATE`, `UPDATE`, `DELETE`). A view's `access_kind` picks the permission; an explicit `permission_required` wins. Every new view must end up with a permission; a view that is intentionally public is named as such in the PR description.

### App Discovery

`settings.py` auto-discovers Django apps by recursively scanning `BASE_DIR` for directories containing `apps.py`. Apps do **not** need to be manually registered in `INSTALLED_APPS` — they are picked up automatically via `get_montrek_extension_apps()`. Exception: `TEST_ONLY_APPS` (`montrek_example`, and `baseclasses.testing` / `data_import.testing` with the framework's test models) are installed only under `manage.py test` and `makemigrations`, or with `ADD_TEST_ONLY_APPS` (default `DEBUG`), so their tables stay out of production databases.

URL routing in `montrek/urls.py` similarly auto-discovers and includes each app's `urls.py`; register URLs in the app, not there.

### Async Tasks (Celery)

Long-running work goes to Celery via `@shared_task` in the app's `tasks.py` (auto-discovered), on one of three queues defined in `montrek/celery.py` and `settings.py`. Justify the queue in the PR description.

| Queue              | Purpose                              |
| ------------------ | ------------------------------------ |
| `SEQUENTIAL_QUEUE` | Long-running, must run one at a time |
| `PARALLEL_QUEUE`   | Parallel-safe tasks                  |
| `FAST_QUEUE`       | Short, quick tasks; runs on the parallel worker unless the optional fast worker is enabled (`ENABLE_FAST_WORKER`) |

### App Convention

Apps are organised in packages, with one module per entity (`<prefix>`, snake_case). This is the layout the code generators produce. `montrek_example` is the reference app: when unsure how a framework feature is used, copy the pattern from there.

```
app_name/
├── apps.py                 # MontrekAppConfig with the app's access policy
├── dataclasses/
│   └── <prefix>_types.py           # MontrekTypeEnums (see Conventions)
├── models/
│   ├── __init__.py         # re-exports the models
│   ├── <prefix>_hub_models.py      # hub, hub value date, links
│   └── <prefix>_sat_models.py      # satellites
├── repositories/
│   └── <prefix>_repositories.py    # queries (annotation pipeline, ORM calls)
├── managers/
│   └── <prefix>_managers.py        # business logic, table/report managers
├── modules/                        # self-contained helpers (see Layers)
├── forms/
│   └── <prefix>_forms.py
├── pages/
│   └── <prefix>_pages.py
├── views/
│   ├── __init__.py
│   └── <prefix>_views.py
├── urls/
│   ├── __init__.py         # collects the urlpatterns of the modules
│   └── <prefix>_urls.py
├── tests/
│   ├── factories/
│   │   ├── <prefix>_hub_factories.py
│   │   └── <prefix>_sat_factories.py
│   ├── managers/
│   ├── repositories/
│   └── views/
│       └── test_<prefix>_views.py
└── migrations/
```

File uploads and exports add `<prefix>_registry_*` / `<prefix>_export_registry_*` modules (plus a processor and an upload/export manager in `managers/`) to the same packages. Some older apps still use flat modules (`models.py`, `views.py`, ...); follow the existing layout of the app you work in.

#### Code generation

Prefer the `code_generation` management commands when introducing new montrek structures, and adapt the generated code afterwards rather than writing the boilerplate by hand. Run them from `montrek/`:

| Command | Generates |
| --- | --- |
| `start_montrek_app <name> --access open\|restricted [-p <dir>] [--permissions <dotted.path>]` | a new app with its `MontrekAppConfig` and access policy |
| `generate_table <app_path> <Prefix>` | a full entity: hub + satellite models, repository, managers, pages, forms, views, urls, factories and view tests |
| `generate_link <path_in> <model_in> <path_out> <model_out>` | a `MontrekOneToManyLinkABC` link between two hubs, plus the repository annotation and factory post-generation hook; change the base class if a different cardinality is needed |
| `generate_file_upload <app_path> <Prefix>` | a file upload registry with processor, upload manager, views and tests |
| `generate_file_export <app_path> <Prefix>` | a file export registry with processor, export manager, views and tests |

The building-block commands those wrap (`generate_hub_models`, `generate_repositories`, `generate_views`, ...) can be run individually. By default generated code is appended to existing files; `--replace` overwrites them.

## Conventions

### Django ORM calls belong in repositories

- Before writing any query, check whether the framework mechanics already handle the task (`receive()`, `filter_by_linked_hub()`, `add_linked_satellites_field_annotations()` with `link_satellite_filter`/`cross_satellite_filters`, `create_by_dict()`, ...).
- If a direct Django ORM call (`Model.objects...`) is unavoidable, put it in the matching repository, or create a new repository for it. Never put one in managers, views, forms or modules. No raw SQL and no string-interpolated queries.
- If the framework almost covers the task but needs a workaround or a direct ORM call, raise it as a possible framework enhancement instead of silently working around it.

### Reuse before writing

Existing patterns win over personal preference; new code reads like the code around it. Before writing a helper, check `baseclasses/utils.py`, `baseclasses/fields.py`, `baseclasses/forms.py`, `baseclasses/serializers.py` and `testing/decorators/`.

### Modules are classes

- Write every new module (in `modules/`, or any helper module) as a class named after the module, e.g. `mail_attachments.py` → `MailAttachments`, `storage_cleanup.py` → `StorageCleanup`; no loose module-level functions. State goes into `__init__`; helpers that need none become `@staticmethod`/`@classmethod`.
- A resource that must be released (a temporary copy, an open handle) is a context manager class (`__enter__`/`__exit__`), not a `@contextmanager` function.
- Exceptions: Django's function-based conventions (migrations' `RunPython` functions, function views, signal receivers, template tags), and module-level constants.

### Choices and types are `MontrekTypeEnum`s

- Define a fixed set of values (a state, a kind, a direction, ...) as a `MontrekTypeEnum` (`baseclasses/dataclasses/montrek_type.py`) in a module of the app's `dataclasses/` package (e.g. `dataclasses/<prefix>_types.py`), not as a `TextChoices` nested in a model. Each member is a frozen `MontrekType` dataclass with a `name` and a `color`; subclass `MontrekType` for extra attributes (e.g. `is_final`).
- Model fields take `choices=<Enum>.to_list()`; data and comparisons use `<Enum>.<MEMBER>.value.name`, e.g. `from my_app.dataclasses.my_types import MyState`, then `MyState.OPEN.value.name`. The enum can then be imported on its own, and its colours are ready for table elements.

### Typing, security and suppressions

- Type hints on all new public functions, managers and repository methods.
- No `mark_safe`, `|safe`, `autoescape off`, `eval`, `exec`, `pickle.loads` or `subprocess(shell=True)` on anything a user can influence.
- No `# noqa`, `# type: ignore`, `# nosec` or `djlint:off` without a rule code and a short reason (`# noqa: BLE001 - a mail never fails the request`).
- Never weaken linter configuration (`pyproject.toml`, `.pre-commit-config.yaml`, `.coveragerc`) to make a check pass.

### Migrations

Schema migrations are additive and reversible; destructive operations (removing a field or model, narrowing a type) need agreement first. At most one migration per app per PR, never edit a migration already merged to `main`, and keep data migrations separate from schema migrations and idempotent.

### Comments

- Assume the reader can read Python. Comment only when it adds understanding beyond what the code says: intent, invariants, non-obvious constraints, why an alternative doesn't work.
- Comments describe the current state of the code, never its history. Don't explain what was changed or why it changed; that belongs in the commit message or PR.
- Names from `mt_*` apps (classes, functions, fields) may be confidential. Never mention them in comments or docstrings of framework code (any app that isn't an `mt_*` app); use neutral examples, e.g. from `montrek_example`, instead. Code inside an `mt_*` app may reference its own classes and those of other `mt_*` apps.

## Workflow

### Testing

Don't run the full test suite during development; it is slow, and it always runs before merging. Run only the tests affected by a change: the touched app, or a specific module/class/method. For a change in a shared foundation (e.g. `baseclasses`), also run the tests of the apps that use the changed code most directly. Always pass `--noinput`: a leftover test database otherwise waits for an answer that never comes.

```bash
# from montrek/
python manage.py test <app_name> --noinput
python manage.py test montrek_example.tests.repositories.test_montrek_example_repository.TestCrossSatelliteFilter --noinput
coverage run --rcfile=.coveragerc manage.py test <app_name> --noinput && coverage report -m
```

- Every new or changed view, manager and repository gets a test. View tests use the base test cases in `testing/test_cases/view_test_cases.py` (`MontrekViewTestCase`, `MontrekListViewTestCase`, `MontrekCreateViewTestCase`, `MontrekUpdateViewTestCase`, ...); shared decorators are in `testing/decorators/`.
- Test data comes from Factory Boy factories in `<app>/tests/factories/`. Refresh view models after creating it (see Framework Mechanics).
- Never delete, skip or weaken a test to make the pipeline pass.

### Linting & Formatting

Config is in `../pyproject.toml` and `../.pre-commit-config.yaml`; line length is 88, migrations and settings are excluded. The pre-commit hooks are authoritative: ruff (`--fix`), black (the formatter), djlint (templates), bandit, mypy, gitleaks, plus whitespace/YAML/merge-conflict/debug-statement checks.

```bash
pre-commit run --files <changed files>   # the hooks on what you changed; --all-files touches the whole repo
ruff check <path>                        # lint
mypy <path>                              # type check
```

Code must also pass the SonarQube quality gate (no new blocker or critical issues, no unreviewed security hotspots); `make local-sonarqube-scan` runs a scan locally.

### Before handing over

`../CONTRIBUTION_CRITERIA.md` is the acceptance catalogue for every delivery; its framework-core rule (section 5.4) does not apply to you. Check in particular:

- One issue per PR, and **at most 400 effective lines** (without tests, factories, migrations, comments). Measure with `make contribution-check BASE=<base> SKIP_PRE_COMMIT=true` from the project root; without `SKIP_PRE_COMMIT=true` it runs pre-commit over the whole repository. Plan larger work as several PRs.
- Patch coverage ≥ 85 %, and total coverage does not drop.
- `python manage.py makemigrations --check --dry-run` reports nothing missing.
- No unrelated changes: no opportunistic reformatting or renaming outside the issue.
- New dependencies go into `requirements.in` with a regenerated lockfile, and are listed in the PR description.

### Running the app

All `make` commands run from the project root (`../`); `make help` lists them all.

```bash
make local-init                          # pyenv virtualenv and dependencies
make sync-local-python-env               # after a requirements change
docker compose up db -d                  # only the DB in Docker (DB_HOST=localhost in .env)
python manage.py migrate && python manage.py runserver 8000
make docker-up / docker-down / docker-logs web / docker-django-manage <command>
make docker-db-backup / docker-db-restore
```

## Environment & Authentication

All configuration is via `.env` in the project root; `.env.template` lists every variable. Key ones: `SECRET_KEY`, `DEBUG`, `DB_ENGINE` (postgres/postgres_ext/cloudsqlproxy; Postgres only), `DB_HOST`, `PROJECT_NAME`, `DEPLOY_HOST`.

Authentication is Django's built-in by default, or OIDC with `ENABLE_OIDC=true` + `OIDC_ISSUER_URL` (`user/modules/oidc_provider.py`, via `mozilla-django-oidc`). Rules for code:

- Check `settings.ENABLE_OIDC`, never `ENABLE_KEYCLOAK` (which only also runs a Keycloak with the install).
- With OIDC, Django passwords are refused (no `ModelBackend`, no password views, no `/rest_api/token/`) unless `ALLOW_PASSWORD_LOGIN`; `ALLOW_SIGNUP` gates `/user/signup/`.
- Users are matched to the provider by issuer + subject (`MontrekUser.oidc_issuer`/`oidc_subject`), groups can follow the token's roles (`OIDC_ROLES_CLAIM`), and REST API calls may carry a provider token (`rest_api/modules/provider_access_token.py`). `user/README.md` describes the full behaviour; read it and those modules before changing sign-in, user linking or API authentication.
