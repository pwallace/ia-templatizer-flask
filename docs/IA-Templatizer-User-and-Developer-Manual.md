# IA Templatizer — User & Developer Manual

## Overview

**IA Templatizer** is a web application for batch-generating metadata CSV files for Internet Archive ingest workflows. It applies a user-defined metadata template (JSON) to an input CSV, filling in missing fields, generating standardized identifiers, expanding repeatable fields, and validating metadata. The output is a CSV formatted for compatibility with the Internet Archive command-line tool and Python library.

The tool supports two processing modes, selected by your template and options:

- **Standard mode:** Apply a JSON template to a pre-formatted CSV (a file listing or manually prepared metadata sheet).
- **MODS pipeline mode:** Remap and reformat a MODS-derived CSV (exported from CONTENTdm) using a column-mapping definition embedded in the template, with optional compound-object flattening.

Both modes use the same web form and template system.

---

## Starting the App

From the project directory:

```bash
pip install -r requirements.txt
python app.py
```

Open **http://localhost:5000** in your browser. The app runs locally — no data is sent to any external service.

---

## Using the Web Form

The form has three sections: **Template**, **Input**, and **Options**.

### Template

Select a built-in template from the dropdown (these are the `.json` files in the `templates/` folder), or upload a custom `.json` file. You must supply one or the other.

When you select a built-in template, the Options fields are automatically pre-filled from that template's embedded `"options"` section. If the template sets `"flatten": true`, the Flatten checkbox is checked. Custom uploaded templates do not trigger this pre-fill.

### Input

Upload your source CSV file. This is either:
- A manually prepared file listing (standard mode).
- A MODS-derived export from CONTENTdm (MODS pipeline mode).

### Options

| Field | Default | Description |
|---|---|---|
| **Multi-value delimiter** | `\|@\|` | The string used to separate multiple values within a single cell. Change this if your source CSV uses a different separator. |
| **Type column** | `type` | Column name that identifies the row type. Used only when "Flatten compound objects" is checked. |
| **Flatten compound objects** | off | Check when your source CSV has compound-object structure: one item row followed by child `GraphicalPage` rows. |
| **Advanced options** | — | Click to expand. Contains page type value, images column, and sequence column — rarely need changing from defaults. |
| **Expand directories** | off | When the `file` column contains a directory path, generate one row per file in that directory. |

**Advanced options** (inside the expandable panel):

| Field | Default | Description |
|---|---|---|
| Page type value | `GraphicalPage` | Value in the Type column that marks a child page row. |
| Images column | `images` | Column containing the image/file path. |
| Sequence column | `sequence_id` | Column with the page sequence number (used to sort child pages during flattening). |

Options set in the form always override values embedded in the template's `"options"` section.

---

## Results Page

After processing, the results page shows:

- A processing log: input row count, mapping source, output row count, and column count.
- Any warnings generated during processing (invalid date formats, unrecognised rights statement URLs, missing mapping columns, etc.).

Click **↓ Download** to save the output CSV. The result is removed from the server after download. Use **← Process another file** to return to the form.

---

## Template Formats

IA Templatizer supports two template JSON formats, detected automatically.

### Flat Format

All keys are IA metadata fields and control fields at the top level. Best for standard mode with file listings.

```json
{
  "identifier-prefix": "hamilton",
  "mediatype": "image",
  "collection": ["hamilton"],
  "creator": "Hamilton College",
  "rights-statement": "http://rightsstatements.org/vocab/NKC/1.0/",
  "subject": ["Hamilton College", "Photographs"],
  "notes": "Digitized by LITS Digital Collections, Hamilton College"
}
```

### Combined Format

Wraps defaults, column mapping, and runtime options in three named sections. Recommended for MODS pipelines — the template becomes self-contained, with no separate mapping file or form option overrides needed.

```json
{
  "defaults": {
    "mediatype": "texts",
    "collection": ["hamilton"],
    "rights-statement": "http://rightsstatements.org/vocab/NKC/1.0/",
    "subject": ["Hamilton College", "Communal societies"],
    "notes": "Digitized by LITS Digital Collections, Hamilton College"
  },
  "mapping": {
    "mods_identifier_local": "identifier",
    "files": "file",
    "mods_titleinfo_title": "title",
    "mods_origininfo_dateissued": "date",
    "date_full": "!date",
    "mods_subject_topic": "subject",
    "mods_accesscondition_use_and_reproduction": "rights-statement"
  },
  "options": {
    "flatten": false,
    "images_col": "files",
    "delimiter": "|@|"
  }
}
```

### Template Options Reference (`"options"` section)

| Key | Type | Default | Description |
|---|---|---|---|
| `flatten` | boolean | `false` | Flatten compound objects before processing. |
| `images_col` | string | `"images"` | Column containing the image/file path. |
| `sequence_col` | string | `"sequence_id"` | Column with page sequence number (used during flattening). |
| `type_col` | string | `"type"` | Column identifying row type (used during flattening). |
| `page_type` | string | `"GraphicalPage"` | Value in `type_col` that marks a child page row. |
| `delimiter` | string | `"\|@\|"` | Multi-value delimiter in source cells. |

### Control Fields

Control fields appear in `"defaults"` (or at the top level of a flat template). They affect processing behavior but are **never** written to the output CSV.

| Field | Description |
|---|---|
| `identifier-date` / `identifier_date` | Date string (`YYYY`, `YYYY-MM`, `YYYY-MM-DD`, with `x` for uncertain digits) inserted into generated identifiers. Set to `"TRUE"` to use each row's `date` value. |
| `identifier-prefix` / `identifier_prefix` | Prepended to every generated identifier. |
| `identifier-basename` / `identifier_basename` | Replaces the file-derived component of the identifier with a fixed string. |
| `related-url-base` | Base URL used to construct a `related[0]` value for each item row. The UUID from `related-url-col` is appended. Must be a valid `https://` or `http://` URL. Example: `"https://litsdigital.hamilton.edu/do/"`. |
| `related-url-col` | Source column name (after any remapping) containing the UUID to append to `related-url-base`. Defaults to `"node_uuid"`. |

### Repeatable Fields

Any field in `"defaults"` whose value is a **list** is treated as repeatable. The tool expands it into indexed output columns (`subject[0]`, `subject[1]`, …). Template values come first, followed by deduplicated values from the input CSV. This applies to `subject`, `collection`, `source`, `related`, and any other list field.

`related` is also activated automatically when `related-url-base` is set, even if no `"related"` list appears in the template.

---

## MODS Pipeline

Use this mode when your source CSV comes from a CONTENTdm/MODS export, where column names are MODS element paths (e.g., `mods_titleinfo_title`) and multi-value cells use a delimiter.

### Column Mapping

Define how source CSV columns translate to IA field names in the `"mapping"` section:

```json
"mapping": {
  "mods_titleinfo_title": "title",
  "mods_subject_topic": "subject",
  "mods_genre_authority_local": ["genre", "subject"]
}
```

A source column may map to one or two IA fields. Multiple source columns may map to the same IA field — values are merged and deduplicated.

### The `!` Override Prefix

Prefix a target field with `!` to **replace** any previously collected values for that field rather than appending. Use this when a later, more specific source should win:

```json
"mods_origininfo_dateissued": "date",
"date_full": "!date"
```

Here, `mods_origininfo_dateissued` puts a raw ISO timestamp (`1876-03-30T00:00:00Z`) into the `date` bucket. When `date_full` is processed, `!` clears the bucket and replaces it with the human-readable value (`1876-03-30`). The `!` source must appear **after** the field it overrides in the mapping.

### UUID-to-URL `related` Field Derivation

Set `"related-url-base"` in `"defaults"` to automatically generate a `related[0]` URL for each item row:

```json
"defaults": {
  "related-url-base": "https://litsdigital.hamilton.edu/do/",
  ...
}
```

For each non-continuation row, the tool reads the UUID from `related-url-col` (default: `node_uuid`), appends it to the base URL, and places the result at `related[0]`. Any existing `related[n]` values are shifted up (`related[1]`, `related[2]`, …).

To use a different UUID column:

```json
"related-url-base": "https://litsdigital.hamilton.edu/do/",
"related-url-col": "my_uuid_field"
```

### Compound Object Flattening

MODS exports represent compound objects as one item-level row followed by N child `GraphicalPage` rows. With **Flatten compound objects** checked (or `"flatten": true` in the template), the tool:

1. Assigns the first child page's image path to the item row.
2. Converts remaining child pages into blank continuation rows (image path only), in sequence order.

All pages of a compound object share the same IA identifier.

---

## Input CSV Format

The input CSV must have a header row. The `identifier` column is required unless `file` is present (an identifier is derived from the file name).

**Standard example:**
```csv
file,title,date
photos/team1.jpg,"Hamilton College Baseball, 2002",2002-05-01
photos/team2.jpg,"Hamilton College Baseball, 2002",2002-05-01
```

**MODS-derived example:** Column names are MODS element paths; multi-values use `|@|`; compound objects have a `type` column.

### Repeatable Fields in Input

- A column named `subject`, `subjects`, or `keywords` is treated as semicolon-delimited entries for `subject[n]`.
- Pre-indexed columns (`subject[0]`, `subject[1]`, etc.) are used directly.
- The same logic applies to `collection`.

---

## Output CSV Format

The output CSV contains all processed rows with columns in a fixed order:

1. `identifier`
2. `file`
3. `mediatype`
4. `collection[0]`, `collection[1]`, …
5. `title`
6. `date`
7. `creator`
8. `description`
9. `subject[0]`, `subject[1]`, …
10. Extra columns in preferred order: `rights-statement`, `rights`, `licenseurl`, `alternative_title`, `subtitle`, `genre`, `contributor`, `language`, `extent`, `abstract`, `notes`, `source`, `location`, `publisher`, `summary`, `color`, `related[n]`, `ai-note`, `ai-summary`, `inclusive-description-statement` — then any remaining columns alphabetically.

Control fields are never written to output.

---

## Worked Example: American Socialist Newspapers

The *American Socialist* (1876–1879) is a weekly newspaper held at Hamilton College. The source data is a MODS export where each row is one issue.

1. Select **template_oneida-american-socialist.json** from the dropdown.
2. Upload `MODS_Oneida_American_Socialist_ZIPs.csv`.
3. Leave all options at their defaults (the template sets `images_col: files` and `delimiter: |@|` automatically).
4. Click **Process CSV →**.
5. Download the output CSV.

**Key design decisions in this template:**

- `"flatten": false` — no compound objects; each row is a single issue
- `"images_col": "files"` — source CSV uses `files` for file paths (not the default `images`)
- `source` is a fixed list in `defaults` — shelf-locator columns in the MODS export produce inconsistently split values, so the correct values are hardcoded in the template
- `date_full → "!date"` — overrides the raw ISO timestamp from `mods_origininfo_dateissued`
- `creator` is mapped from two source columns; values are merged and deduplicated

---

## Best Practices

- Use the **combined template format** for MODS workflows — it keeps mapping, options, and defaults in one self-contained file.
- Use the **`!` override prefix** for any field where a more specific source should win.
- For uncertain dates, use `x` in place of unknown digits (e.g., `19xx`, `1876-xx`).
- For repeatable fields, always use lists in `"defaults"`.
- Review the warnings on the results page before distributing the output CSV.
- Keep mapping entries in source-column order, with `!` override entries appearing **after** the fields they replace.

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| "A template is required" error | Neither a built-in template nor an upload was supplied | Select a template from the dropdown or upload a `.json` file. |
| "Could not load template" error | Uploaded JSON is malformed or missing required `subject` field | Validate the JSON file and ensure `"subject": []` is present in `"defaults"`. |
| "Processing error" | Input CSV is malformed, or template references a column that doesn't exist | Check the form options match your source CSV; review warnings in the error message. |
| Raw ISO timestamp in `date` output | `date_full` not overriding timestamp | Ensure `date_full` maps to `"!date"` and appears **after** the timestamp column in the mapping. |
| Compound object pages out of sequence | `sequence_col` doesn't match actual column name | Set the Sequence column field under Advanced options. |
| Warning: mapping references a missing column | Source column name typo in template | Compare the mapping key with the exact CSV header. |
| `creator[0]` in output instead of `creator` | `creator` treated as repeatable | This has been fixed in the codebase; if still occurring, check `_non_rep_for_mapping` in `processor.py`. |
| `related[0]` not in output | `related-url-base` not set, or UUID column is empty | Confirm `"related-url-base"` is in `"defaults"` and `node_uuid` (or `related-url-col`) is populated. |
| Result not found after clicking download | Result was already downloaded, or the server was restarted | Re-run the form — results are stored in memory only and cleared after download. |


