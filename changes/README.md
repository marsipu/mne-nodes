# Changelog fragments

Each change that users or plugin authors notice gets a file of its own here, so that
pull requests do not conflict in `CHANGELOG.md`.

Name it `<pull request number>.<type>.md`, with the type `compatibility`, `added`,
`changed`, `fixed` or `removed`, e.g. `changes/206.fixed.md`. A second entry of the same
type is `206.fixed.1.md`. The file contains the sentence of the entry, without bullet and
link:

```markdown
Closed plots no longer stay in memory during long runs.
```

Files of the same type with the same text become one entry with all their numbers.

Preview the entries with `towncrier build --draft --version Unreleased`. For a release,
see [releasing.md](../development/releasing.md).
