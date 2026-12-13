# Versioning

This project follows a versioning pattern similar to [Semantic Versioning](https://semver.org/) (SemVer) for managing releases.

## Table of Contents

- [Versioning](#versioning)
  - [Table of Contents](#table-of-contents)
  - [Format](#format)
    - [Examples](#examples)
  - [Planned Releases](#planned-releases)
  - [What Else Is Versioned](#what-else-is-versioned)
  - [Release Process](#release-process)
    - [Typical Steps](#typical-steps)
  - [Pre-release Versions](#pre-release-versions)
  - [Viewing Tags \& Differences](#viewing-tags--differences)
  - [Questions or Issues?](#questions-or-issues)

## Format

Version numbers follow the structure:

`MAJOR.MINOR.PATCH`

- **MAJOR** – Incompatible changes to the CLI commands and flags, or the environment variables
- **MINOR** – Backward-compatible functionality, pipeline improvements and new features
- **PATCH** – Backward-compatible bug fixes and small improvements

While devpilot is below `1.0.0`, any release may contain breaking changes.

### Examples

| Version | Meaning                          |
| ------- | -------------------------------- |
| `0.1.0` | First public release / early dev |
| `0.1.1` | Bug fix                          |
| `0.2.0` | New non‑breaking feature         |
| `1.0.0` | Official stable release          |
| `1.0.1` | Bug fix after release            |
| `1.1.0` | New feature added                |
| `2.0.0` | Major breaking change            |

## Planned Releases

Each phase of the [development plan](https://github.com/dileepadev/devpilot/issues/1) ends with a tagged release:

| Version  | Milestone              | Phase                                                         |
| -------- | ---------------------- | ------------------------------------------------------------- |
| `v0.1.0` | M1: core agent         | [Phase 1 · Core agent](https://github.com/dileepadev/devpilot/issues/5)          |
| `v0.2.0` | M2: deploy doctor      | [Phase 2 · Deploy doctor](https://github.com/dileepadev/devpilot/issues/11)      |
| `v1.0.0` | M3: tested and published | [Phase 3 · Polish and publish](https://github.com/dileepadev/devpilot/issues/16) |

## Release Process

All notable changes are documented in the [CHANGELOG.md](CHANGELOG.md) file.

### Typical Steps

1. Meet the exit criteria of the phase issue (all `priority: must` sub-issues closed)
2. Run `pytest` on every supported Python version (CI does this), and try the release on a real repository with a real model
3. Update the `CHANGELOG.md` with categorized entries:  
   - **Added**, **Changed**, **Fixed**, **Removed**
4. Bump the `version` in `pyproject.toml` and `devpilot/__init__.py`
5. Open a release PR and squash-merge it (e.g. `chore(release): Release v0.1.0 (refs #5)`)
6. Tag the merge commit on `main`:

   ```bash
   git tag v0.1.0
   git push origin v0.1.0
   ```

7. Create a GitHub release and paste the changelog section:

   ```bash
   gh release create v0.1.0 --title "v0.1.0" --notes-file [release-notes.md]
   ```

## Pre-release Versions

For beta or release candidates, we use suffixes:

- `1.0.0-beta.1` – Beta release
- `1.0.0-rc.1` – Release candidate

These versions are intended for testing and may not be fully stable.

## Viewing Tags & Differences

List all version tags:

```bash
git tag
```

View differences between versions:

```bash
git log v0.1.0..v0.2.0
```

## Questions or Issues?

If you have questions about the versioning strategy or encounter version-related problems, feel free to open an issue on the [GitHub repository](https://github.com/dileepadev/devpilot/issues).
