UDTS XLSX-to-JSON conversion

Install Python 3.10+ and the dependency in requirements.txt.
From this folder, run:
  python3 convert_udts.py "input.xlsx" "output.json"

For UDTS_data_model_schema_v0.1.0.xlsx (merged DataTypes intro, Objects
without Sub-Entity/Comment), pass the matching profile:
  python3 convert_udts.py "../UDTS_data_model_schema_v0.1.0.xlsx" "../0-1-0.json" --profile udts_profile_v0.1.0.json

The converter publishes output.json and output.validation.json. Exit code 0
means success; a nonzero exit code means conversion failed. Schedule this command
in your existing job runner after a completed upload. Supply a unique output path
per input when processing a batch. Concurrent workers must not share output paths.
The original XLSX is never modified or archived automatically.

JSON structure:
  sheets.<sheet name>.records: one object per table row, exact Excel header keys
  sheets.<sheet name>.source_rows: matching Excel row numbers
  sheets.<sheet name>.non_table_rows: introductory text and trailing references
  sheets.<sheet name>.blank_rows: original blank row numbers
  sheets.<sheet name>.date_cells: original date/time type and number format
  sheets.<sheet name>.hyperlinks and cell_notes: preserved annotations

Blank cells become null. Strings are preserved without trimming, splitting,
or executing their contents. Numbers and booleans retain their stored types.
Excel dates become ISO 8601 strings without adding an assumed timezone.
The workbook is a data dictionary: values such as GenericDataType and Nullable
describe the model. They do not dictate the type of the dictionary's own cells.
Example and Default values are preserved, not interpreted as code or rules.
This output is a JSON representation of the dictionary, not a generated JSON Schema.

The profile is explicit: five sheets with their exact original headers. DataTypes
uses row 4 as the header and rows 5-15 for definitions. All other DataTypes text
is preserved as non_table_rows. If a future version changes this layout, update
the profile after review. Other sheets accept additional rows with the same headers.
Merged cells, formulas, Excel errors, changed headers and changed sheet layouts
cause conversion to fail. Conversion does not validate UDTS business semantics.

Each job includes a deterministic ID from source content, profile content and
converter version. Re-running the same inputs produces the same JSON bytes with
the pinned dependency. Publishing each file uses an atomic replacement; the two
files are not a single atomic transaction. Treat a matching validation report
and output hash as the successful processing receipt. Production intake should
wait for completed uploads, quarantine failures, retry transient I/O failures,
and retain source files and validation reports. No scheduler is installed here.
