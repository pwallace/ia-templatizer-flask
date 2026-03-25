# IA Templatizer — Student Programmer Reference

This document covers every file and function in the IA Templatizer codebase. It is intended for student programmers who are maintaining, extending, or debugging the tool. Each entry describes what a module or function does, what it takes in, what it returns, and how it connects to the rest of the application.

For usage instructions and template format documentation, see the [User & Developer Manual](./IA-Templatizer-User-and-Developer-Manual.md).

External references:
- [Flask documentation](https://flask.palletsprojects.com/)
- [Werkzeug `secure_filename`](https://werkzeug.palletsprojects.com/en/latest/utils/#werkzeug.utils.secure_filename)
- [Flask `send_file`](https://flask.palletsprojects.com/en/latest/api/#flask.send_file)

---

## Quick Module Map

| Module | Role |
|---|---|
| `app.py` | Flask web application — routes, file upload handling, result store |
| `codebase/processor.py` | Pipeline orchestrator — `run_templatizer()` coordinates the full processing pipeline |
| `ia-templatizer.py` | Thin CLI wrapper — parses arguments, applies embedded options, calls `run_templatizer()` |
| `codebase/template.py` | Load and validate template JSON |
| `codebase/csvutils.py` | Load/write CSV; whitespace normalization; deduplication |
| `codebase/identifier.py` | Generate unique, sanitized IA identifiers |
| `codebase/fields.py` | Repeatable-field detection, mediatype detection, validation helpers |
| `codebase/flatten.py` | Flatten compound objects from MODS-derived CSVs |
| `codebase/mapping.py` | Remap source columns to IA field names; split multi-value cells |
| `codebase/expand_directories.py` | Expand directory paths into per-file output sheets |

---

## `app.py` — Flask Web Application

`app.py` is the web application entry point. Run it with `python app.py` to start the local development server on port 5000.

It uses the [Flask](https://flask.palletsprojects.com/) micro-framework. Flask maps URL paths to Python functions called **routes**. When a browser sends a request to a route's URL, Flask calls the corresponding function and returns its response.

### In-Memory Result Store

```python
_results = {}   # { uuid_str: {"output": bytes, "log": [str], "warnings": [str]} }
```

Processing results are stored in a module-level dict rather than on disk. This avoids writing temporary files and keeps cleanup simple. The dict is capped at 20 entries (oldest is removed when the limit is reached). Each entry is removed after the user downloads it or starts the server again (in-memory state does not survive restarts).

**Security note:** Result IDs are UUIDs generated with `uuid.uuid4()`. They are unguessable, so one user cannot access another user's result by guessing IDs.

---

### Routes

#### `GET /`

Renders `web/templates/index.html` — the upload form.

Before rendering, scans the `templates/` directory for `*.json` files to build the template dropdown. Uses `os.path.basename()` and strips the `.json` extension for display. Template names are sorted alphabetically.

**Security note:** Template names from the filesystem are displayed verbatim in the HTML dropdown, but they come from a controlled directory (`templates/`), not from user input.

---

#### `POST /process`

Receives the form submission. Steps:

1. **Receive the template.** Either a built-in name from the dropdown (`template_name`) or an uploaded file (`template_file`). If both are present, the uploaded file takes priority. If neither is present, returns a 400 error.

2. **Sanitize filenames.** Uses Werkzeug's [`secure_filename()`](https://werkzeug.palletsprojects.com/en/latest/utils/#werkzeug.utils.secure_filename) before writing any uploaded file to disk. This prevents path traversal attacks (e.g., `../../etc/passwd` as a filename).

3. **Validate template name.** When a built-in template name is selected, the route checks that it exists in the `templates/` directory before using it. This whitelisting prevents path traversal via the dropdown value.

4. **Save files to a temp directory.** Uses Python's `tempfile.mkdtemp()` so all work happens in an isolated directory that does not persist.

5. **Parse options from the form.** Reads `delimiter`, `type_col`, `page_type`, `images_col`, `sequence_col`, `do_flatten` (checkbox), and `expand_dirs` (checkbox) from `request.form`.

6. **Call `run_templatizer()`.** Passes all paths and options. Captures the return value (a list of log strings) and any `warnings` module warnings.

7. **Store the result.** Reads the output CSV as bytes, builds a result dict with `output`, `log`, and `warnings`, stores it under a new UUID in `_results`. Enforces the 20-entry cap.

8. **Redirect to `/result/<result_id>`.**

9. **Cleanup.** Deletes the temp directory with `shutil.rmtree()` whether or not processing succeeded.

**Error handling:** Any exception during processing is caught and rendered as a "Processing error" page. The temp directory is always cleaned up.

---

#### `GET /result/<result_id>`

Looks up `result_id` in `_results`. Returns 404 if not found. Renders `web/templates/result.html` with the log lines and warnings list. Does not remove the result from `_results` (that happens on download).

---

#### `GET /download/<result_id>`

Pops the result from `_results` (removing it). Returns the output CSV as an attachment using Flask's [`send_file()`](https://flask.palletsprojects.com/en/latest/api/#flask.send_file) with `mimetype="text/csv"` and `as_attachment=True`. Returns 404 if the result ID is not found or was already downloaded.

The filename is `ia-templatizer-output.csv` for all downloads.

---

#### `GET /api/template-options/<name>`

Returns the `"options"` section of a built-in template as JSON. Used by the form's JavaScript to pre-populate option fields when a user selects a template from the dropdown.

**Security:** Validates that `name` is a valid filename (no path separators) and that the resulting file exists in `templates/`. Returns 404 for unknown names and 400 for invalid names.

**Returns:**
```json
{
  "flatten": false,
  "images_col": "files",
  "delimiter": "|@|",
  "type_col": "type",
  "page_type": "GraphicalPage",
  "sequence_col": "sequence_id"
}
```

Empty dict `{}` if the template has no `"options"` section.

---

### JavaScript (`web/templates/index.html`)

The form includes a small `<script>` block with one function:

#### `applyOptions(templateName)`

Called when the user selects a built-in template from the dropdown. Fetches `/api/template-options/<name>` and uses the result to pre-populate the form fields:

- `delimiter`, `type_col` — always updated if present in the response.
- `flatten` checkbox — checked/unchecked to match the `"flatten"` value.
- `page_type`, `images_col`, `sequence_col` — updated if present; if any are non-default values, the Advanced options panel is opened automatically.

This means the form is immediately ready to use for a known template — the user just uploads the CSV and clicks Process.

---

## `codebase/processor.py` — Pipeline Orchestrator

`processor.py` contains a single public function, `run_templatizer()`, which encapsulates the full metadata processing pipeline. Both `app.py` (web) and `ia-templatizer.py` (CLI) call this function.

---

### `run_templatizer(template_path, csv_path, output_path, *, mapping_path, delimiter, do_flatten, expand_dirs, type_col, page_type, images_col, sequence_col)`

**Description:** Runs the complete IA Templatizer pipeline from template + input CSV to output CSV.

**Parameters:**
- `template_path` (str) — Path to the template JSON file.
- `csv_path` (str) — Path to the source input CSV.
- `output_path` (str) — Where to write the output CSV.
- `mapping_path` (str or None) — Path to an external mapping CSV. `None` to use the embedded template mapping.
- `delimiter` (str) — Multi-value delimiter to split cell values on.
- `do_flatten` (bool) — Whether to flatten compound objects before processing.
- `expand_dirs` (bool) — Whether to expand directory paths into per-file rows.
- `type_col` (str) — Column identifying row type (for flattening).
- `page_type` (str) — Value in `type_col` that marks a child page row.
- `images_col` (str) — Column with the image/file path.
- `sequence_col` (str) — Column with the page sequence number (for flattening order).

**Returns:** `list[str]` — Log messages produced during processing (input row count, mapping source, output row count, column count). These are the same lines that the CLI prints to stdout.

**How it works:**

The function runs the same pipeline that was previously in `main()` in the old `ia-templatizer.py`:

1. Load template → unpack `(defaults, column_mapping, options)`.
2. Resolve column mapping: external file > embedded mapping > None.
3. Load input CSV.
4. If `do_flatten`: call `flatten_compound_objects()`.
5. If `column_mapping`: call `apply_mapping()` + `buckets_to_flat_row()`.
6. Inject UUID-to-URL `related[0]` for each non-continuation row (if `related-url-base` is set).
7. Main loop per row: expand repeatable fields, fill from template, detect mediatype, validate, strip control fields, generate identifier.
8. Write output CSV.
9. Return log lines.

**Warning capture:** `run_templatizer()` does not suppress warnings — callers are responsible for capturing them if needed. In `app.py`, warnings are captured using Python's `warnings.catch_warnings()` context manager around the call.

---

## `ia-templatizer.py` — CLI Wrapper

The CLI entry point is now a thin wrapper around `run_templatizer()`. It does three things:

1. **Parse `sys.argv`** to extract `<template_path>`, `<csv_path>`, `<output_path>`, and any flag options (`--flatten`, `--expand-directories`, `--mapping`, `--delimiter`, `--type-col`, `--page-type`, `--images-col`, `--sequence-col`).

2. **Apply embedded template options** as fallback values. It loads the template JSON just enough to read the `"options"` section. Any CLI argument that was not explicitly provided is substituted from `embedded_options`. CLI arguments always take priority.

3. **Call `run_templatizer()`** with the resolved arguments, then print each returned log line.

The CLI accepts the same option set as the web form. See the User & Developer Manual for all flag descriptions.

---

## `codebase/template.py`

### `load_template(path)`

**Description:** Loads a template JSON file and returns a 3-tuple. Detects the format automatically.

**Returns:** `(template_dict, column_mapping, options_dict)`

- **Flat format:** Returns `(full_json_dict, None, {})`.
- **Combined format:** Returns `(defaults_dict, canonical_mapping_list, options_dict)`.

The canonical mapping list format is `[(source_col, [ia_fields]), ...]`. This is the same format `apply_mapping()` expects.

---

### `validate_template(template)`

**Description:** Warns on invalid values in the template defaults dict. Does not raise exceptions — uses `warnings.warn()` so processing continues.

**Checks performed:**
- `"subject"` key must be present and must be a list.
- `"mediatype"` must be one of `movies`, `audio`, `texts`, `software`, `image`, `data`, `DETECT`.
- `"rights-statement"` must be a valid `rightsstatements.org/vocab/` URL.
- `"inclusive-description-statement"` must be a valid HTTP(S) URL.
- `"date"` must match the `YYYY`, `YYYY-MM`, or `YYYY-MM-DD` pattern (with `x` for uncertain digits).
- `"licenseurl"` must be a valid `creativecommons.org` URL.
- `"identifier-date"` must be a valid date string or `"TRUE"`.
- `"related-url-base"` must be a valid HTTP(S) URL.
- `"related"` must be a list if present.

---

## `codebase/csvutils.py`

### `load_csv(csv_path)`

**Description:** Loads a CSV file into a list of dicts (one dict per row, keys from header).

**Returns:** `list[dict]`

---

### `write_output_csv(output_path, output_data, fieldnames)`

**Description:** Writes a list of row dicts to a CSV file in the specified column order. Creates parent directories if needed.

**Parameters:**
- `output_path` (str)
- `output_data` (list[dict])
- `fieldnames` (list[str]) — Column names in desired output order.

---

### `dedupe_preserve_order(items)`

**Description:** Removes duplicates from a list while preserving the order of first occurrence.

**Why this matters:** Python's `set()` removes duplicates but does not preserve order. For subject lists, template values should come first; this function achieves deduplication without losing order by using a `seen` set alongside a result list.

---

## `codebase/identifier.py`

### `sanitize_filename(filename)`

**Description:** Replaces spaces with underscores and strips all characters not matching `[A-Za-z0-9\-_]`.

IA identifiers must use only these characters — this function enforces that.

---

### `smart_truncate(identifier, max_length=80)`

**Description:** Truncates an identifier to at most `max_length` characters, preferring to cut at a word boundary (`-_-`, `_-_`, `-`, `_`) rather than mid-token.

IA identifiers have an 80-character limit.

---

### `generate_identifier(row, template, identifier_date, existing_identifiers)`

**Description:** Generates a unique, sanitized IA identifier for a metadata row.

**Used in:** `run_templatizer()` in `processor.py`

**Identifier structure:**
```
{prefix}_{date}_{core}
```
- `prefix` — from `identifier-prefix` (or `identifier_prefix`) in the template.
- `date` — from `identifier_date`, or from the row's `date` field if `identifier_date="TRUE"`.
- `core` — from `identifier-basename` (if set), or the sanitized base name of `file`, or the sanitized existing `identifier`, or `"item"`.

**Collision handling:** If the generated identifier is already in `existing_identifiers`, a timestamp-and-counter suffix is appended (`_{timestamp}-{counter:03d}`).

---

## `codebase/fields.py`

### `get_repeatable_fields(template, non_repeatable_fields)`

Returns field names from the template that are lists and not in `non_repeatable_fields`. These are the fields that get expanded into indexed columns (`field[0]`, `field[1]`, …). The `related` field is also added to this list at runtime whenever `related-url-base` is set.

---

### `detect_mediatype(filepath)`

Infers the IA `mediatype` from a file extension. Called when the template sets `"mediatype": "DETECT"`.

| Extensions | IA mediatype |
|---|---|
| `mp4`, `mov`, `avi`, `mkv` | `movies` |
| `mp3`, `wav`, `flac`, `aac` | `audio` |
| `pdf`, `epub`, `txt`, `doc`, `docx` | `texts` |
| `zip`, `tar`, `gz`, `rar` | `software` |
| `jpg`, `jpeg`, `png`, `gif`, `bmp`, `tiff` | `image` |

Falls back to `mimetypes.guess_type` for other extensions.

---

### `normalize_rights_statement_field(fieldname)`

Normalises `"rightsstatement"`, `"rights_statement"`, and `"rights-statement"` to the canonical `"rights-statement"`.

---

### `is_valid_rights_statement(url)` / `is_valid_licenseurl(url)`

Return `True` for `rightsstatements.org/vocab/` and `creativecommons.org/` URLs respectively.

---

## `codebase/flatten.py`

Handles MODS exports that use the CONTENTdm compound-object format: one item-level row followed by N child `GraphicalPage` rows.

### `flatten_compound_objects(rows, fieldnames, type_col, page_type, images_col, sequence_col)`

**Description:** Transforms item + child-page row blocks into a flattened list for the pipeline.

**Used in:** `run_templatizer()` in `processor.py`

**What it produces:**

For each compound object:
1. The item row gets the first child page's `images_col` value.
2. Each remaining child page becomes a blank continuation row (image path only, other fields blank), in `sequence_col` order.

Orphaned `GraphicalPage` rows (no preceding item row) are dropped. Single-page items (item row with no child pages) are passed through unchanged.

**Why this matters:** Without flattening, each child page would be treated as a separate IA item with empty metadata. After flattening, all pages share one IA identifier.

---

## `codebase/mapping.py`

Translates source CSV column names to IA field-name buckets and splits multi-value cells.

### `load_column_mapping(source)`

Accepts a CSV file path, a dict (from parsed JSON), or a list (passed through). Returns the canonical list form: `[(source_col, [ia_field, ...]), ...]`.

---

### `apply_mapping(rows, column_mapping, images_col, delimiter, source_fieldnames)`

**Description:** Applies the column mapping to all rows. For each row, builds a bucket dict `{ia_field: [values]}`.

**Used in:** `run_templatizer()` in `processor.py`

**Key behaviors:**
- Cell values are split on `delimiter`; each part becomes a separate bucket entry.
- Multiple source columns mapping to the same IA field have their values merged and deduplicated.
- A `!`-prefixed target field name clears the existing bucket before adding new values (override mode).
- Image-only rows (continuation rows) receive the previous item row's identifier and a `"_inherited_identifier": "1"` marker.

**The `!` override — worked example:**
```
"mods_origininfo_dateissued": "date"   ← adds ISO timestamp to date bucket
"date_full": "!date"                    ← clears bucket, then adds human-readable date
```
If `date_full` is empty, the ISO timestamp is kept. If `date_full` has a value, it wins.

---

### `buckets_to_flat_row(buckets, non_repeatable_fields)`

Converts a bucket dict to a flat row dict. Fields in `non_repeatable_fields` keep only their first value. All other bucket fields are emitted as indexed columns: `field[0]`, `field[1]`, ….

---

## `codebase/expand_directories.py`

### `write_expanded_csv(output_path, dir_path, template, row)`

When a `file` cell contains a directory path, generates one metadata row per file in that directory and writes them to a separate output CSV (named with `_{dir_name}` inserted before the extension). Excludes hidden files, subdirectories, and `Thumbs.db`.

**Returns:** `bool` — `True` if expansion succeeded, `False` otherwise.

---

## Internal Markers

| Key | Where set | Meaning |
|---|---|---|
| `_inherited_identifier` | `apply_mapping()` | Marks a blank continuation row so `run_templatizer()` inherits the parent identifier instead of generating a new one. Always stripped before output. |

---

## Data Flow

```
Browser form         ia-templatizer.py (CLI)
      │                       │
      │ POST /process          │ sys.argv
      ▼                       ▼
  app.py                  arg parsing +
  - save uploads to         embedded_options
    tmpdir                  fallback
  - parse form options        │
              │               │
              └───────┬───────┘
                      ▼
              run_templatizer()                 ← codebase/processor.py
                      │
              load_template()                   ← codebase/template.py
                      │
              load input CSV                    ← codebase/csvutils.py
                      │
              [flatten_compound_objects()]       ← codebase/flatten.py (if do_flatten)
                      │
              [apply_mapping()                  ← codebase/mapping.py (if column_mapping)
               buckets_to_flat_row()]
                      │
              UUID-to-URL injection              (if related-url-base set)
                      │
              main loop per row:
               - expand repeatable fields       ← codebase/fields.py
               - fill from template defaults
               - detect mediatype               ← codebase/fields.py
               - validate fields
               - strip control fields
               - generate_identifier()          ← codebase/identifier.py
                      │
              write_output_csv()                ← codebase/csvutils.py
                      │
              return log lines
                      │
              ┌───────┴───────┐
              ▼               ▼
        app.py stores     ia-templatizer.py
        result in         prints log to
        _results dict     stdout
              │
        redirect to
        /result/<id>
```

---

## Adding New Functionality

**New web form field:**
1. Add the HTML input to `web/templates/index.html` in the appropriate Options card position.
2. Read it from `request.form` in the `POST /process` route in `app.py`.
3. Pass it through to `run_templatizer()` (add the parameter to the function signature in `processor.py`).
4. If it has a template `"options"` equivalent, add it to the `applyOptions` JS function and to the `/api/template-options/<name>` response dict.

**New control field:**
1. Add the field name to the `control_fields` set in `processor.py` (and `expand_directories.py` if used there).
2. Implement the logic in the appropriate codebase module.
3. Confirm the field never appears in output rows.

**New validation rule:**
1. Implement in `fields.py` or a new module.
2. Call from the validation section in `processor.py`.

**New repeatable field:**
1. Add it as a list in the template `"defaults"`. `get_repeatable_fields()` picks it up automatically.

**New non-repeatable mapping field:**
- Add the field name to `_non_rep_for_mapping` in `processor.py`.

**Change output column order:**
1. Update `EXTRA_FIELD_ORDER` in `processor.py`.


