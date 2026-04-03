"""
ia-templatizer.py

-------------------------------------------------------------------------------
DESCRIPTION
-------------------------------------------------------------------------------
CLI entry point for the ia-templatizer pipeline.  All processing logic lives
in codebase/processor.py; this module handles argument parsing and feeds the
resolved parameters to run_templatizer().

-------------------------------------------------------------------------------
USAGE
-------------------------------------------------------------------------------
    python ia-templatizer.py [flags] <template_path> <csv_path> <output_path>

Example:
    python ia-templatizer.py --expand-directories template.json input.csv output.csv

    # MODS compound-object source with column remapping:
    python ia-templatizer.py --flatten --mapping mapping.csv template.json mods.csv output.csv

    # Combined template (mapping + options embedded in the JSON):
    python ia-templatizer.py template.json mods.csv output.csv

    # Combined template with a CLI override:
    python ia-templatizer.py --flatten template.json mods.csv output.csv

Flags / Named options:
  --flatten              Flatten compound objects before processing.
  --expand-directories   Expand directory file paths into individual rows.
  --mapping FILE         Column-mapping CSV (overrides embedded mapping).
  --delimiter STR        Multi-value delimiter (default: "|@|").
  --type-col COL         Column identifying row type (default: "type").
  --page-type VAL        Type value for child/page rows (default: "GraphicalPage").
  --images-col COL       Column with image file path (default: "images").
  --sequence-col COL     Column with page sequence number (default: "sequence_id").
-------------------------------------------------------------------------------
"""

import sys
import os

# Import modules from codebase directory
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "codebase"))
from template import load_template
from processor import run_templatizer

def main():
    if len(sys.argv) < 4:
        print("Usage: python ia-templatizer.py [flags] <template_path> <csv_path> <output_path>")
        sys.exit(1)

    template_path = sys.argv[-3]
    csv_path      = sys.argv[-2]
    output_path   = sys.argv[-1]
    raw_args      = sys.argv[1:-3]

    # Parse named options/flags; None = not explicitly set on CLI
    mapping_path  = None
    delimiter     = None
    do_flatten    = None
    type_col      = None
    page_type     = None
    images_col    = None
    file_columns  = None
    sequence_col  = None
    drop_child_pages = None   # None means "defer to template / default"
    expand_dirs   = False
    flags         = []

    i = 0
    while i < len(raw_args):
        arg = raw_args[i]
        if arg == "--mapping":
            i += 1
            if i >= len(raw_args):
                print(f"Error: '{arg}' requires a value."); sys.exit(1)
            mapping_path = raw_args[i]
        elif arg == "--delimiter":
            i += 1
            if i >= len(raw_args):
                print(f"Error: '{arg}' requires a value."); sys.exit(1)
            delimiter = raw_args[i]
        elif arg == "--type-col":
            i += 1
            if i >= len(raw_args):
                print(f"Error: '{arg}' requires a value."); sys.exit(1)
            type_col = raw_args[i]
        elif arg == "--page-type":
            i += 1
            if i >= len(raw_args):
                print(f"Error: '{arg}' requires a value."); sys.exit(1)
            page_type = raw_args[i]
        elif arg == "--images-col":
            i += 1
            if i >= len(raw_args):
                print(f"Error: '{arg}' requires a value."); sys.exit(1)
            images_col = raw_args[i]
        elif arg == "--file-columns":
            i += 1
            if i >= len(raw_args):
                print(f"Error: '{arg}' requires a value."); sys.exit(1)
            file_columns = [s.strip() for s in raw_args[i].split(',') if s.strip()]
        elif arg == "--sequence-col":
            i += 1
            if i >= len(raw_args):
                print(f"Error: '{arg}' requires a value."); sys.exit(1)
            sequence_col = raw_args[i]
        elif arg == "--flatten":
            do_flatten = True
            flags.append(arg)
        elif arg == "--drop-child-pages":
            drop_child_pages = True
            flags.append(arg)
        elif arg == "--keep-child-pages":
            drop_child_pages = False
            flags.append(arg)
        elif arg in ("--expand-directories", "-E"):
            expand_dirs = True
            flags.append(arg)
        else:
            flags.append(arg)
        i += 1

    allowed_flags = {"--expand-directories", "-E", "--flatten", "--drop-child-pages", "--keep-child-pages"}
    for flag in flags:
        if flag not in allowed_flags:
            print(f"Error: Unknown flag '{flag}'")
            print(
                f"Allowed flags/options: {', '.join(sorted(allowed_flags))}, "
                "--mapping FILE, --delimiter STR, --type-col COL, --page-type VAL, "
                "--file-columns COLS, --images-col COL, --sequence-col COL"
            )
            sys.exit(1)

    # Resolve embedded_options as defaults for any unset params.  processor.py
    # also does this internally, but we need it here to auto-enable flatten.
    _, _, embedded_options = load_template(template_path)
    eo = embedded_options or {}
    if do_flatten   is None: do_flatten   = eo.get("flatten",      False)
    if delimiter    is None: delimiter    = eo.get("delimiter",    "|@|")
    if type_col     is None: type_col     = eo.get("type_col",     "type")
    if page_type    is None: page_type    = eo.get("page_type",    "GraphicalPage")
    if images_col   is None: images_col   = eo.get("images_col",   "images")
    if file_columns is None and "file_columns" in eo:
        file_columns = eo["file_columns"]
    if sequence_col is None: sequence_col = eo.get("sequence_col", "sequence_id")
    # drop_child_pages: CLI explicit value takes priority; else defer to processor
    # (which will read the template value and default to True if absent).

    log = run_templatizer(
        template_path=template_path,
        csv_path=csv_path,
        output_path=output_path,
        mapping_path=mapping_path,
        delimiter=delimiter,
        do_flatten=do_flatten,
        expand_dirs=expand_dirs,
        type_col=type_col,
        page_type=page_type,
        images_col=images_col,
        file_columns=file_columns,
        sequence_col=sequence_col,
        drop_child_pages=drop_child_pages,
    )
    for line in log:
        print(line)
    print(f"Output written to '{output_path}'")


if __name__ == "__main__":
    main()

# End of ia-templatizer.py
