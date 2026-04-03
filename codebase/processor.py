"""
processor.py — Core ia-templatizer processing pipeline.

Provides run_templatizer() which takes all processing parameters directly
and is callable from both the CLI (ia-templatizer.py) and the Flask web app
(app.py).
"""

import os
import re
import warnings
import csv as _csv

from template import load_template
from csvutils import write_output_csv, dedupe_preserve_order
from identifier import generate_identifier
from fields import (
    get_repeatable_fields,
    detect_mediatype,
    normalize_rights_statement_field,
    is_valid_rights_statement,
    is_valid_licenseurl,
)
from expand_directories import write_expanded_csv
from flatten import flatten_compound_objects
from mapping import load_column_mapping, apply_mapping, buckets_to_flat_row


def _is_valid_url(url):
    return bool(re.match(r"^https?://[^\s]+$", url)) if isinstance(url, str) else False


def _validate_metadata_fields(metadata, context="row"):
    rs_val = metadata.get("rights-statement", metadata.get("rightsstatement", ""))
    if rs_val and not is_valid_rights_statement(rs_val):
        warnings.warn(f"Invalid rights-statement URL '{rs_val}' in {context}")
    lic_val = metadata.get("licenseurl", "")
    if lic_val and not is_valid_licenseurl(lic_val):
        warnings.warn(f"Invalid licenseurl '{lic_val}' in {context}")
    incl_val = metadata.get("inclusive-language-statement", "")
    if incl_val and not _is_valid_url(incl_val):
        warnings.warn(
            f"Invalid inclusive-language-statement URL '{incl_val}' in {context}"
        )


def run_templatizer(
    template_path,
    csv_path,
    output_path,
    *,
    mapping_path=None,
    delimiter="|@|",
    do_flatten=False,
    expand_dirs=False,
    type_col="type",
    page_type="GraphicalPage",
    images_col="images",
    file_columns=None,
    sequence_col="sequence_id",
    drop_child_pages=None,
):
    """
    Run the ia-templatizer processing pipeline.

    Parameters
    ----------
    template_path : str
        Path to the template JSON file.
    csv_path : str
        Path to the input CSV file.
    output_path : str
        Path to write the output CSV.
    mapping_path : str or None
        Path to an optional column-mapping CSV (overrides embedded mapping).
    delimiter : str
        Multi-value cell delimiter (default "|@|").
    do_flatten : bool
        If True, flatten compound-object rows before processing.
    expand_dirs : bool
        If True, expand directory file paths into individual rows.
    type_col : str
        Column that identifies row type for flattening (default "type").
    page_type : str
        Type value identifying child/page rows (default "GraphicalPage").
    images_col : str or list
        Column(s) holding image/file path (default "images"). Legacy single-column name.
    file_columns : list or None
        Ordered list of candidate file-column names. Takes precedence over
        ``images_col`` when provided.
    sequence_col : str
        Column with page sequence number (default "sequence_id").
    drop_child_pages : bool or None
        When True, drop child page rows and keep only parent item rows
        (Archipelago-style). When False, attach first page image to parent
        and emit continuation rows (legacy MODS behaviour). When None, the
        value from the template ``"options"`` section is used; if that is
        also absent, defaults to True.

    Returns
    -------
    list[str]
        Informational log messages (input row count, mapping info, output row count, etc.).
    """
    log = []

    template, embedded_mapping, embedded_options = load_template(template_path)
    _validate_metadata_fields(template, context="template")

    # Apply embedded options as fallback for any param still at its sentinel value.
    eo = embedded_options or {}
    if delimiter == "|@|" and "delimiter" in eo:
        delimiter = eo["delimiter"]
    if not do_flatten and eo.get("flatten"):
        do_flatten = True
    if type_col == "type" and "type_col" in eo:
        type_col = eo["type_col"]
    if page_type == "GraphicalPage" and "page_type" in eo:
        page_type = eo["page_type"]
    if sequence_col == "sequence_id" and "sequence_col" in eo:
        sequence_col = eo["sequence_col"]
    # file_columns / images_col from embedded options (only when caller didn't pass them)
    if file_columns is None and "file_columns" in eo:
        file_columns = eo["file_columns"]
    if images_col == "images" and "images_col" in eo:
        images_col = eo["images_col"]
    # drop_child_pages: caller value (explicit bool) takes precedence; fall back
    # to template option; then default to True.
    if drop_child_pages is None:
        if "drop_child_pages" in eo:
            drop_child_pages = bool(eo["drop_child_pages"])
        else:
            drop_child_pages = True

    # Normalise to a single list used by both flatten and mapping steps.
    if file_columns:
        final_file_columns = list(file_columns) if not isinstance(file_columns, list) else file_columns
    elif isinstance(images_col, list):
        final_file_columns = images_col
    else:
        final_file_columns = [images_col]

    # Related URL derivation config (from template defaults)
    related_url_base = template.get("related-url-base", "").strip()
    related_url_col = (template.get("related-url-col", "") or "").strip() or "node_uuid"

    # Resolve mapping: explicit path > embedded > none
    if mapping_path:
        column_mapping = load_column_mapping(mapping_path)
        mapping_source = f"'{mapping_path}'"
    elif embedded_mapping is not None:
        column_mapping = embedded_mapping
        mapping_source = "embedded in template"
    else:
        column_mapping = None
        mapping_source = None

    # Load input CSV
    with open(csv_path, newline="", encoding="utf-8") as fh:
        reader = _csv.DictReader(fh)
        raw_fieldnames = list(reader.fieldnames or [])
        raw_rows = list(reader)
    log.append(f"Input rows: {len(raw_rows)}")

    # Step 0a: flatten compound objects
    if do_flatten:
        raw_rows = flatten_compound_objects(
            raw_rows,
            raw_fieldnames,
            type_col=type_col,
            page_type=page_type,
            images_col=final_file_columns,
            sequence_col=sequence_col,
            drop_child_pages=drop_child_pages,
        )
        n_item = sum(1 for r in raw_rows if r.get(type_col, "").strip())
        n_image = len(raw_rows) - n_item
        log.append(
            f"Flattened: {len(raw_rows)} rows "
            f"({n_item} item rows + {n_image} image-only rows)"
        )

    # Step 0b: remap columns
    if column_mapping is not None:
        mapped_src_cols = {src for src, _ in column_mapping}
        for src_col in mapped_src_cols:
            if src_col not in raw_fieldnames:
                log.append(
                    f"WARNING: mapping references '{src_col}' "
                    f"which is not in the input CSV"
                )
        bucket_rows = apply_mapping(
            raw_rows,
            column_mapping,
            images_col=final_file_columns,
            delimiter=delimiter,
            source_fieldnames=raw_fieldnames,
        )
        _non_rep_for_mapping = {
            "identifier", "file", "mediatype", "color", "date", "licenseurl",
            "rights", "rights-statement", "publisher", "summary",
            "ai-note", "ai-summary", "title", "creator", "volume", "year", "issue",
        }
        csv_data = [
            buckets_to_flat_row(b, _non_rep_for_mapping) for b in bucket_rows
        ]
        log.append(f"Mapped cols: remapped {len(raw_rows)} rows via {mapping_source}")
    else:
        csv_data = [
            {k: v.strip() if isinstance(v, str) else v for k, v in row.items()}
            for row in raw_rows
        ]

    # Inject UUID-derived related URL at position 0 of each item row
    if related_url_base:
        for data_row, raw_row in zip(csv_data, raw_rows):
            if data_row.get("_inherited_identifier") == "1":
                continue
            uuid_val = (
                data_row.get(related_url_col, "").strip()
                or raw_row.get(related_url_col, "").strip()
            )
            if uuid_val:
                derived_url = related_url_base.rstrip("/") + "/" + uuid_val
                existing = sorted(
                    [k for k in data_row if re.match(r"^related\[\d+\]$", k)],
                    key=lambda k: int(k.split("[")[1].rstrip("]")),
                    reverse=True,
                )
                for k in existing:
                    n = int(k.split("[")[1].rstrip("]"))
                    data_row[f"related[{n + 1}]"] = data_row.pop(k)
                data_row["related[0]"] = derived_url

    control_fields = {
        "identifier-date", "identifier_prefix", "identifier-prefix",
        "identifier_basename", "related-url-base", "related-url-col",
    }
    non_repeatable_fields = {
        "identifier", "file", "mediatype", "color", "date", "licenseurl", "rights",
        "rights-statement", "publisher", "summary", "ai-note", "ai-summary",
        "title", "volume", "year", "issue",
    }.union(control_fields)

    repeatable_fields = get_repeatable_fields(template, non_repeatable_fields)
    repeatable_field_values = {field: template[field] for field in repeatable_fields}

    if related_url_base and "related" not in repeatable_fields:
        repeatable_fields.append("related")
        repeatable_field_values["related"] = template.get("related", [])

    output_data = []
    existing_identifiers = set()

    def get_repeatable_input(row, field):
        n_keys = sorted(
            [k for k in row.keys() if k.startswith(f"{field}[")],
            key=lambda x: int(x.split("[")[1].split("]")[0]),
        )
        vals = []
        if n_keys:
            for k in n_keys:
                val = row[k]
                if val:
                    vals.append(val.strip() if isinstance(val, str) else val)
            for k in n_keys:
                del row[k]
        else:
            keys = [
                k for k in row.keys()
                if k.lower() == field
                or k.lower() == field + "s"
                or (field == "subject" and k.lower() == "keywords")
            ]
            for k in keys:
                val = row[k]
                if val:
                    if isinstance(val, list):
                        vals.extend(
                            [v.strip() for v in val if isinstance(v, str) and v.strip()]
                        )
                    elif isinstance(val, str):
                        vals.extend([v.strip() for v in val.split(";") if v.strip()])
            for k in keys:
                if k in row:
                    del row[k]
        return vals

    for row in csv_data:
        normalized_row = {}
        inherited_id = False
        for k, v in row.items():
            if k == "_inherited_identifier":
                inherited_id = bool(v)
                continue
            norm_k = normalize_rights_statement_field(k)
            normalized_row[norm_k] = v.strip() if isinstance(v, str) else v
        row = normalized_row

        for field in repeatable_fields:
            template_vals = repeatable_field_values.get(field, [])
            input_vals = get_repeatable_input(row, field)
            all_vals = dedupe_preserve_order(list(template_vals) + input_vals)
            for idx, val in enumerate(all_vals):
                row[f"{field}[{idx}]"] = val

        _validate_metadata_fields(row, context="row")

        file_val = row.get("file", "")
        if expand_dirs and file_val and os.path.isdir(file_val):
            try:
                os.listdir(file_val)
                if write_expanded_csv(output_path, file_val, template, row):
                    continue
            except Exception:
                pass

            new_row = row.copy()
            new_row["mediatype"] = "data"
            for field, value in template.items():
                if field == "identifier" or field in control_fields:
                    continue
                if field not in new_row or not new_row[field]:
                    new_row[field] = value
            for field in repeatable_fields:
                template_vals = repeatable_field_values.get(field, [])
                input_vals = get_repeatable_input(new_row, field)
                all_vals = dedupe_preserve_order(list(template_vals) + input_vals)
                for idx, val in enumerate(all_vals):
                    new_row[f"{field}[{idx}]"] = val
            for field in repeatable_fields:
                if field in new_row and isinstance(new_row[field], list):
                    del new_row[field]
            for field in control_fields:
                if field in new_row:
                    del new_row[field]
            new_row["identifier"] = generate_identifier(
                new_row, template, template.get("identifier-date", ""), existing_identifiers
            )
            output_data.append(new_row)
            continue

        new_row = row.copy()
        for field, value in template.items():
            if field == "identifier" or field in control_fields:
                continue
            if field not in new_row or not new_row[field]:
                new_row[field] = value

        if template.get("mediatype", "").upper() == "DETECT":
            detected_type = detect_mediatype(new_row.get("file", ""))
            if not detected_type or (
                new_row.get("file") and os.path.isdir(new_row["file"])
            ):
                new_row["mediatype"] = "data"
            else:
                new_row["mediatype"] = detected_type

        for field in repeatable_fields:
            template_vals = repeatable_field_values.get(field, [])
            input_vals = get_repeatable_input(new_row, field)
            all_vals = dedupe_preserve_order(list(template_vals) + input_vals)
            for idx, val in enumerate(all_vals):
                new_row[f"{field}[{idx}]"] = val

        for field in repeatable_fields:
            if field in new_row and isinstance(new_row[field], list):
                del new_row[field]

        for field in control_fields:
            if field in new_row:
                del new_row[field]

        identifier_date = template.get("identifier-date", "")
        if inherited_id and new_row.get("identifier"):
            existing_identifiers.add(new_row["identifier"])
        else:
            new_row["identifier"] = generate_identifier(
                new_row, template, identifier_date, existing_identifiers
            )

        output_data.append(new_row)

    # Build output column order
    all_cols = set().union(*(row.keys() for row in output_data))
    all_cols.discard("_inherited_identifier")
    exclude_subject_keys = {"subject", "subjects", "keywords"}
    exclude_collection_keys = {"collection", "collections"}

    collection_n_cols = sorted(
        [col for col in all_cols if col.startswith("collection[")],
        key=lambda x: int(x.split("[")[1].split("]")[0]),
    )
    subject_n_cols = sorted(
        [col for col in all_cols if col.startswith("subject[")],
        key=lambda x: int(x.split("[")[1].split("]")[0]),
    )

    EXTRA_FIELD_ORDER = [
        "rights-statement", "rights", "licenseurl",
        "alternative_title", "subtitle",
        "genre", "contributor", "language", "extent",
        "abstract", "notes", "source", "location",
        "publisher", "summary", "color",
        "related",
        "ai-note", "ai-summary",
        "inclusive-description-statement",
    ]
    _extra_anchor = {f: i for i, f in enumerate(EXTRA_FIELD_ORDER)}

    extra_cols_set = {
        col for col in all_cols
        if col not in {"identifier", "file", "mediatype", "title", "date", "creator", "description"}
        and col not in control_fields
        and col.lower() not in exclude_subject_keys
        and col.lower() not in exclude_collection_keys
        and not col.startswith("subject[")
        and not col.startswith("collection[")
    }

    def _extra_sort_key(col):
        base = col.split("[")[0]
        idx = int(col.split("[")[1].split("]")[0]) if "[" in col else -1
        return (_extra_anchor.get(base, len(EXTRA_FIELD_ORDER)), base, idx)

    extra_cols = sorted(extra_cols_set, key=_extra_sort_key)

    fieldnames = (
        ["identifier", "file", "mediatype"]
        + collection_n_cols
        + ["title", "date", "creator", "description"]
        + subject_n_cols
        + extra_cols
    )

    write_output_csv(output_path, output_data, fieldnames)
    log.append(f"Output rows: {len(output_data)}")
    log.append(f"Output columns: {len(fieldnames)}")
    return log
