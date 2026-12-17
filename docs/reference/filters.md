# Filter rules

This is the shared reference for filter syntax and examples. Deployment and operations guides should link here rather than define their own wildcard behavior. The published reference's existing examples describe `DSXCONNECTOR_FILTER`, relative to `DSXCONNECTOR_ASSET`. Protection Profiles also accept bare include selections, including `dsx-connect/*`, as described below. Explicit rsync rule lists remain supported.

## Connector filter shorthand (`DSXCONNECTOR_FILTER`)

Existing deployments retain the syntax documented on this reference page. In that field:

| Filter | Selection |
| --- | --- |
| Empty | All files recursively |
| `*` | Top-level files only |
| `prefix/**` | Files beneath `prefix/`, recursively |
| `sub1` | Files beneath `sub1/`, recursively |
| `sub1/*` | Files directly beneath `sub1/`, without recursion |
| `sub1/sub2` | Files beneath `sub1/sub2/`, recursively |

The shorthand parser accepts comma/space-separated tokens, quoted names, `+pattern` / `-pattern`, and `--include pattern` / `--exclude pattern`. Existing `DSXCONNECTOR_FILTER` values are not migrated or reinterpreted by the profile feature. Its historical shorthand and exclusion-first implementation are independent deployment restrictions; they are not the ordered Protection Profile grammar below.

## Wildcard vocabulary

`?` matches one non-slash character; `*` matches zero or more non-slash characters; `**` can match across slashes. These describe a pattern's match, not a complete include/exclude policy. Selection also depends on the field's syntax, default behavior, rule order, and directory traversal.

## Protection Profile rule lists

Protection Profiles accept the documented bare include selections as well as inline rsync filter rules or filter arguments copied unchanged from an rsync command.

```text
dsx-connect/*
```

This selects only direct files in `dsx-connect`, excludes files in child directories and elsewhere, and permits traversal to the selected folder automatically. `dsx-connect/**` or bare `dsx-connect` selects its files recursively. `*` selects only top-level files. Multiple bare patterns, separated by lines, commas, or spaces (quote names containing spaces), select their union. Bare patterns create an implicit include selection with unmatched files excluded. In a mixed list, put explicit exclusions before bare includes; first match wins. Empty means all files.

With **only explicit rsync rules or filter arguments**, unmatched paths remain included, as in rsync. Adding a bare pattern enables implicit selection for that rule list; it is not equivalent to merely adding `+` while leaving rsync's default inclusion unchanged.

 The connector applies those rules to paths beneath the protected asset; **Test** previews the same selection. Explicit rules use first-match ordering and default inclusion; bare selections provide their own traversal and final exclusion. Excluded parent directories prevent traversal.

### Select one folder recursively

These filter arguments from a filesystem command can be pasted into the profile:

```bash
rsync -avn --include='/dsx-connect/***' --exclude='*' /source/ /destination/
```

Paste the filter arguments:

```text
--include='/dsx-connect/***' --exclude='*'
```

Or use equivalent rule lines:

```text
+ /dsx-connect/***
- *
```

The protected asset supplies the transfer root. Leading `/` anchors a pattern there. `/***` matches the named directory and all its descendants. An inclusion alone does not exclude anything else; the final exclusion creates the allowlist. Bare `dsx-connect/**` is also accepted directly as the documented implicit selection.

### Select direct files only

The connector shorthand `sub1/*` describes direct-file selection in `DSXCONNECTOR_FILTER`. A Protection Profile accepts the same bare `dsx-connect/*` selection directly. Its equivalent explicit rsync rule list at a library root is:

```text
+ /dsx-connect/
+ /dsx-connect/*
- *
```

The first rule permits traversal into the selected folder. The second includes immediate children. The final rule excludes other paths, including files below child directories. An optional `- /dsx-connect/*/` placed before the second rule prunes child directories immediately; it is not required to exclude their files. A `*` wildcard itself never crosses a slash.

### Supported forms

- Rule lines: `+ pattern`, `- pattern`, `include pattern`, `exclude pattern`; `_` may separate a short rule from its pattern.
- Command filter arguments: repeated `--include`, `--exclude`, `--filter`, or `-f`, with separate or attached values and shell quoting preserved. Each argument supplies exactly one pattern/rule; commas are literal pattern characters.
- Wildcards: `*`, `?`, `**`, trailing `/***`, character classes (including POSIX classes), and rsync wildcard escaping.
- Sender-side show/hide rules, receiver-only rules (which do not change the scanned file list), rule-list clearing, and inline include/exclude modifiers `!`, `s`, `r`, `p`, and `x`.
- Blank lines and whole-line comments are ignored. An empty filter selects all otherwise eligible files.

File-selection tests compare the shared matcher with real rsync on synthetic filesystem trees. No rsync command is executed against repository data. Source/destination arguments and transfer options are not part of this field. External merge/rule files, per-directory rule-file loading, CVS expansion, and unsupported modifiers are rejected explicitly; paste their inline rules instead. The absolute-filesystem `/` modifier is not portable across providers; use a leading `/` in the pattern to anchor at the protected asset root. Shell variables and command substitutions are not expanded. This is an inline sender-selection contract, not support for every rsync operation.

### Ordering and traversal

First match wins. To exclude a subfolder from an included tree, put its exclusion first:

```text
- /dsx-connect/tmp/***
+ /dsx-connect/***
- *
```

To select PDFs recursively, keep parent directories traversable:

```text
+ */
+ *.pdf
- *
```

Profile quarantine directories remain a mandatory exclusion outside the editable rsync rules. Deployment restrictions remain a separate additional boundary; neither can be overridden by an inclusion. See [Protection profile filters](../dsx-connect-2/operations/protection-filters.md) for deployment and Test details.

## Other filter settings

A profile cannot broaden the connector's existing `DSXCONNECTOR_FILTER` restriction. [Discovery filters](../dsx-connect-2/deployment/connectors/discovery-filters.md) select assets rather than files and retain their separately documented supported subset.
