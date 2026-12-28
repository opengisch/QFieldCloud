# Contributing

Contributions welcome!


## Before considering a new PR

For the best chance of having your PR merged, you must first communicate your idea(s) and clarify the details with the QFieldCloud developers.

1) Create a dedicated [issue in the QFieldCloud repository](https://github.com/opengisch/QFieldCloud/issues) detailing your suggestion.
2) Engage in the feedback and guidance provided by the development team during their review of your issue.

Discussing it first is crucial. Not every idea is accepted, and these steps will save you the time and energy of creating a PR that wouldn't be merged.

Any new follow-up discussions should be opened in a new issue that references the original.


## Before opening a new PR

- Make sure you prepare a small, focused branch with your changes, properly referencing the source issue and add a detailed description to the PR opening message.
- If the change addresses a UI/UX change, provide a before and after screenshot.
- Your branch should be based on the latest `master` branch.
- In the rare occurrences when it is not based on `master`, please base your PR on the respective branch.
- Make sure your branch passes the pre-commit checks, see [Code style](DEVELOPMENT.md#code-style).


## Pull requests

PR titles are used to generate the release changelogs automatically. To make it easy to see what landed in a given version, start every PR title with a prefix, e.g. `feat: Add button for...` instead of `Add button for...`.

This only applies to PR titles. There is no requirement to:

- use conventional commits for individual commits
- add a scope to the prefix: `feat` is enough, `feat(projects)` is not required. Scopes are not forbidden either, but they have not been defined yet.
- stick to a strict set of prefixes

Suggested prefixes:

- `feat`: new functionality or capability
- `fix`: fixing broken behaviour
- `refactor`: code change without behaviour change
- `tests`: adding or changing tests only
- `docs`: documentation only
- `deps`: any version bump, whether a third-party package or our own application
- `ci`: CI pipelines and jobs
- `tooling`: developer tooling outside CI, such as lint and formatter config, pre-commit, scripts, `.gitignore` and editor config

If your PR is not ready to be merged, please mark it as a [draft PR](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/changing-the-stage-of-a-pull-request#converting-a-pull-request-to-a-draft).

A draft PR can allow QFieldCloud developers to provide you early feedback.
However, make sure a draft PR:

- can be checked-out without breaking the stack;
- the specific feature being developed/modified should be testable locally (does not mean it should work correctly).
