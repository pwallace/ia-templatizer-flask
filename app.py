"""
app.py — Flask web interface for ia-templatizer.

Usage:
    python app.py

Then open http://localhost:5000 in your browser.
"""

import io
import os
import sys
import uuid
import tempfile
import warnings

from flask import Flask, flash, jsonify, redirect, render_template, request, send_file, url_for
from werkzeug.utils import secure_filename

# Make codebase/ importable
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "codebase"))
from processor import run_templatizer
from template import load_template

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATES_DIR = os.path.join(BASE_DIR, "templates")   # JSON template files

app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "web", "templates"),
    static_folder=os.path.join(BASE_DIR, "web", "static"),
)
app.secret_key = os.environ.get("SECRET_KEY", os.urandom(32))
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # 50 MB

# In-memory result store: {result_id: {csv_bytes, filename, log, warnings}}
_results: dict = {}
_RESULT_MAX = 20  # keep at most this many results in memory


def _get_available_templates() -> list:
    """Return a sorted list of *.json filenames in the templates directory."""
    try:
        return sorted(f for f in os.listdir(TEMPLATES_DIR) if f.endswith(".json"))
    except OSError:
        return []


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html", templates=_get_available_templates())


@app.route("/process", methods=["POST"])
def process():
    template_file = request.files.get("template_file")
    template_name = request.form.get("template_name", "").strip()
    csv_file = request.files.get("csv_file")
    mapping_file = request.files.get("mapping_file")

    # Validate required inputs
    if not csv_file or not csv_file.filename:
        flash("An input CSV file is required.", "error")
        return redirect(url_for("index"))
    if not (template_file and template_file.filename) and not template_name:
        flash("A template is required (select built-in or upload a custom .json).", "error")
        return redirect(url_for("index"))

    # Options from form
    do_flatten = "flatten" in request.form
    expand_dirs = "expand_dirs" in request.form
    delimiter = request.form.get("delimiter", "") or "|@|"
    type_col = request.form.get("type_col", "") or "type"
    page_type = request.form.get("page_type", "") or "GraphicalPage"
    sequence_col = request.form.get("sequence_col", "") or "sequence_id"
    # file_columns: comma-separated string from the form → list
    _fc_raw = request.form.get("file_columns", "").strip()
    file_columns = [s.strip() for s in _fc_raw.split(",") if s.strip()] if _fc_raw else None
    # drop_child_pages: tri-state checkbox (true/false/absent = defer to template)
    _dcp_raw = request.form.get("drop_child_pages", "")
    if _dcp_raw == "true":
        drop_child_pages = True
    elif _dcp_raw == "false":
        drop_child_pages = False
    else:
        drop_child_pages = None  # let processor.py + template decide

    with tempfile.TemporaryDirectory() as tmpdir:
        # Resolve template path
        if template_file and template_file.filename:
            tpl_name = secure_filename(template_file.filename)
            template_path = os.path.join(tmpdir, tpl_name)
            template_file.save(template_path)
        else:
            # Validate name against whitelist to prevent path traversal
            available = _get_available_templates()
            if template_name not in available:
                flash(f"Unknown template '{template_name}'.", "error")
                return redirect(url_for("index"))
            template_path = os.path.join(TEMPLATES_DIR, template_name)

        # Save input CSV
        csv_name = secure_filename(csv_file.filename)
        csv_path = os.path.join(tmpdir, csv_name)
        csv_file.save(csv_path)

        # Save optional mapping CSV
        mapping_path = None
        if mapping_file and mapping_file.filename:
            map_name = secure_filename(mapping_file.filename)
            mapping_path = os.path.join(tmpdir, map_name)
            mapping_file.save(mapping_path)

        output_path = os.path.join(tmpdir, "output.csv")

        # Load template to apply embedded_options as fallback for the flatten
        # checkbox — if the template requires flatten but JS didn't pre-tick
        # the box (e.g. JS disabled), honour the embedded option.
        try:
            _, _, embedded_options = load_template(template_path)
        except Exception as e:
            flash(f"Could not load template: {e}", "error")
            return redirect(url_for("index"))

        eo = embedded_options or {}
        if not do_flatten and eo.get("flatten"):
            do_flatten = True

        # Run the pipeline
        caught_warnings = []
        log_lines = []
        try:
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                log_lines = run_templatizer(
                    template_path=template_path,
                    csv_path=csv_path,
                    output_path=output_path,
                    mapping_path=mapping_path,
                    delimiter=delimiter,
                    do_flatten=do_flatten,
                    expand_dirs=expand_dirs,
                    type_col=type_col,
                    page_type=page_type,
                    file_columns=file_columns,
                    sequence_col=sequence_col,
                    drop_child_pages=drop_child_pages,
                )
                caught_warnings = [str(warning.message) for warning in w]
        except Exception as e:
            flash(f"Processing error: {e}", "error")
            return redirect(url_for("index"))

        # Read output bytes before tempdir is cleaned up
        with open(output_path, "rb") as fh:
            csv_bytes = fh.read()

    # Store result in memory
    result_id = str(uuid.uuid4())
    stem = os.path.splitext(os.path.basename(csv_file.filename))[0]
    output_filename = f"{stem}_output.csv"

    # Trim result store to avoid unbounded growth
    while len(_results) >= _RESULT_MAX:
        _results.pop(next(iter(_results)))

    _results[result_id] = {
        "csv_bytes": csv_bytes,
        "filename": output_filename,
        "log": log_lines,
        "warnings": caught_warnings,
    }

    return redirect(url_for("result", result_id=result_id))


@app.route("/result/<result_id>")
def result(result_id):
    data = _results.get(result_id)
    if not data:
        flash("Result not found or already downloaded.", "error")
        return redirect(url_for("index"))
    return render_template(
        "result.html",
        result_id=result_id,
        filename=data["filename"],
        log=data["log"],
        warnings=data["warnings"],
    )


@app.route("/download/<result_id>")
def download(result_id):
    data = _results.pop(result_id, None)
    if not data:
        flash("Result not found or already downloaded.", "error")
        return redirect(url_for("index"))
    return send_file(
        io.BytesIO(data["csv_bytes"]),
        mimetype="text/csv",
        as_attachment=True,
        download_name=data["filename"],
    )


@app.route("/help/template")
def help_template():
    return render_template("help_template.html")


@app.route("/help/csv")
def help_csv():
    return render_template("help_csv.html")


@app.route("/api/template-options/<path:name>")
def template_options(name):
    """Return embedded options for a named built-in template (used by JS form pre-population)."""
    available = _get_available_templates()
    if name not in available:
        return jsonify({"error": "Unknown template"}), 404
    template_path = os.path.join(TEMPLATES_DIR, name)
    try:
        _, _, embedded_options = load_template(template_path)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    return jsonify(embedded_options or {})


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)
