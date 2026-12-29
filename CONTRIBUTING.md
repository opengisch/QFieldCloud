# Contributing

Contributions are welcome!


## 1. Discuss first

1.1. Before writing code, open an [issue](https://github.com/opengisch/QFieldCloud/issues) describing your idea and agree on the details with the QFieldCloud developers.
Not every idea is accepted, so this saves you from writing a PR that won't be merged.

1.2. Open follow-up discussions in a new issue that references the original one.


## 2. Prepare your branch

2.1. Keep it small and focused, based on the latest `master`.

2.2. Make sure it passes the pre-commit checks, see [Code style](DEVELOPMENT.md#code-style).

2.3. Add tests for your change, see [Tests](DEVELOPMENT.md#tests).

2.4. Make small, self-contained commits with descriptive messages, see [Commit messages](#commit-messages).

2.5. Update `README.md` or `DEVELOPMENT.md` when your change affects them.

2.6. To resolve conflicts with `master`, rebase your branch instead of merging `master` into it.


## 3. Open the pull request

3.1. Reference the issue and describe the change in detail, e.g. `Fixes #123` to close the issue on merge.

3.2. For UI/UX changes, add before and after screenshots.

3.3. Start the PR title with a prefix, see [PR title prefixes](#pr-title-prefixes).

3.4. Mark unfinished PRs as [draft](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/changing-the-stage-of-a-pull-request#converting-a-pull-request-to-a-draft). A draft must still check out without breaking the stack and be testable locally.


### PR title prefixes

Release changelogs are generated from PR titles and grouped by their prefix.
Prefixes are required in PR titles, e.g. `fix: ...`, but not in commits. The CI fails if the prefix is missing or unknown.
Scopes, such as `feat(projects)`, are optional.
You should use one of these prefixes:

- `feat`: new functionality or capability
- `fix`: fixing broken behaviour
- `optim`: performance improvement without behaviour change
- `refactor`: code change without behaviour change
- `tests`: adding or changing tests only
- `docs`: documentation only
- `deps`: any version bump, third-party or our own
- `ci`: CI pipelines and jobs
- `tooling`: developer tooling outside CI, e.g. lint and formatter config, pre-commit, scripts, `.gitignore`, editor config


### Commit messages

Give each commit a short, descriptive title and, when needed, a body explaining why, separated by an empty line.

```
❌  avoid: fixes
❌  avoid: changes
❌  avoid: init
❌  avoid: address review
✅ prefer: Fix subscription period overlaps: active_since defaults to now() instead of 'now'
```

Commits may use a prefix in the [conventional commits](https://www.conventionalcommits.org/en/v1.0.0/) style, with the [PR title prefixes](#pr-title-prefixes) as types.
Reviewers may ask you to reword or squash commits before merging.


## 4. During the review

4.1. Address all review comments before pushing new functionality to the PR.

4.2. On non-draft PRs, do not force-push after requesting a review, unless agreed in advance or after an approval, so the reviewer can follow the changes.
