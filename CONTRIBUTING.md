# Contributing

Contributions are welcome!

## 1. Discuss first

1.1. Open an [issue](https://github.com/opengisch/QFieldCloud/issues) describing your idea and agree on the details with the QFieldCloud developers before writing code.
Not every idea is accepted, so this saves you from writing a PR that won't be merged.

1.2. Open follow-up discussions in a new issue that references the original one.

## 2. Prepare your branch

2.1. Keep it small and focused, based on the latest `master` (or on the branch it targets, in the rare cases it isn't `master`).

2.2. Make sure it passes the pre-commit checks, see [Code style](DEVELOPMENT.md#code-style).

## 3. Open the pull request

3.1. Reference the issue and describe the change in detail.

3.2. For UI/UX changes, add before and after screenshots.

3.3. Start the PR title with a prefix, see [PR title prefixes](#pr-title-prefixes).

3.4. Mark it as a [draft](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/changing-the-stage-of-a-pull-request#converting-a-pull-request-to-a-draft) if it isn't ready, to get early feedback.
A draft must still check out without breaking the stack, and its feature must be testable locally, even if it doesn't work fully yet.

### PR title prefixes

Release changelogs are generated from PR titles, so start them with a prefix, e.g. `feat: Add button for...`.
Prefixes are only required in PR titles, not in commits, and scopes such as `feat(projects)` are optional. Common prefixes:

- `feat`: new functionality or capability
- `fix`: fixing broken behaviour
- `refactor`: code change without behaviour change
- `tests`: adding or changing tests only
- `docs`: documentation only
- `deps`: any version bump, third-party or our own
- `ci`: CI pipelines and jobs
- `tooling`: developer tooling outside CI, e.g. lint and formatter config, pre-commit, scripts, `.gitignore`, editor config
