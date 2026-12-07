# Legacy connector filters

`DSXCONNECTOR_FILTER` is the legacy connector-level file filter. Its syntax is inspired by rsync, but its evaluation is **not rsync's ordered first-match behavior**. The implementation groups includes and excludes: any matching exclusion wins, regardless of its position; when includes are supplied, a file must also match an inclusion.

For v2 asset discovery, use [deployment discovery filters](../dsx-connect-2/deployment/connectors/discovery-filters.md). For files in a protected asset, use [protection-profile filters](../dsx-connect-2/operations/protection-filters.md) with a compatible control-plane/connector image. Those fields use ordered rules and have different roots; do not copy a legacy filter into them without reviewing its meaning.

- `?`, `*`, and `**` provide the legacy matcher's path/glob syntax.
- `-` / `--exclude` mark exclusions; `+` / `--include` mark inclusions.
- Tokens can be comma- or space-separated; quote tokens containing spaces.
- Bare directory names select/prune subtrees; glob behavior is implemented by the legacy matcher and is not a complete rsync implementation.
- Use positive patterns alone to select a subset. Do not add a catch-all exclusion to an allowlist: it excludes the included files too.

Examples (paths are relative to `DSXCONNECTOR_ASSET`):

| Filter                                             | Description                                                                                                               |
|----------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------|
| ""                                                 | All files recursively (no filter)                                                                                         |
| "*"                                                | Only top‑level files (no recursion)                                                                                       |
| "prefix/**"                                        | Everything under `prefix/` (common for “prefix” scoping)                                                                  |
| "sub1"                                             | Files within subtree `sub1` (recurse into subtrees)                                                                       |
| "sub1/*"                                           | Files directly under `sub1` (no recursion)                                                                                |
| "sub1/sub2"                                        | Files within subtree `sub1/sub2` (recurse)                                                                                |
| "*.zip,*.docx"                                     | All files with .zip and .docx extensions                                                                                  |
| "-tmp --exclude cache"                             | Exclude `tmp` and `cache` directories                                                                                     |
| "sub1 -tmp --exclude sub2"                         | Include `sub1` subtree but exclude `tmp` and `sub2`. Same as `+sub1/** -tmp --exclude sub2` or `--include sub1 -tmp -sub2` |
| "'scan here' -'not here' --exclude 'not here either'" | Quoted tokens for names with spaces                                                                                       |
| "+**/*.pdf, -tmp/**"                               | Keep PDFs anywhere but drop anything under a `tmp/` folder.                                                               |
