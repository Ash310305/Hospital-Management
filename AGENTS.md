# Hospital Management Repository Guide

## Introduction

This repository contains a hospital management application with two ways to work
with records: a FastAPI REST API and a Tkinter desktop application. Both use
MongoDB for persistence. The desktop app connects to MongoDB directly and can be
used without starting the API.

## Abstract

The application supports create, read, update, and delete workflows for
patients, doctors, appointments, medical records, prescriptions, treatments,
and billing records. Pydantic models validate input, MongoDB stores the
records, and patient/doctor public identifiers make references easier to use
than MongoDB object IDs.

## Problem Statement

Hospital records need a consistent place to be entered, searched, reviewed, and
updated. The application addresses this by providing:

- REST endpoints for integrations and API clients.
- A searchable desktop interface for staff managing records.
- Validation of record fields and patient/doctor references.
- Sequential public IDs for patients and doctors, while keeping MongoDB `_id`
  values as internal CRUD keys.
- Readable, non-JSON input for common list fields in the desktop forms.

This repository implements record management; it does not define clinical
workflow, authorization, or deployment policies beyond the code and
configuration described here.

## Implementation

### Application surfaces

- **REST API:** `app.py` creates the FastAPI application. Interactive API
  documentation is available at `/docs` while the server is running.
- **Desktop UI:** `desktop_app.py` provides searchable CRUD pages for the seven
  collections. It connects directly to MongoDB.
- **Persistence:** `db.py` loads environment configuration and provides the
  cached PyMongo database connection.
- **Public identifiers:** `identifiers.py` creates sequential patient and
  doctor IDs (`pt-0001`, `doc-0001`, and so on), backfills missing IDs, and
  checks references.
- **Domain schemas:** `models/` contains Pydantic models for appointments,
  billing, doctors, medical records, patients, and prescriptions.

The API collections and their list endpoints are:

| Resource | MongoDB collection | List endpoint |
| --- | --- | --- |
| Patients | `patients` | `/patients` |
| Doctors | `doctors` | `/doctors` |
| Appointments | `appointments` | `/appointments` |
| Medical records | `medical_records` | `/medical-records` |
| Prescriptions | `prescriptions` | `/prescriptions` |
| Treatments | `treatments` | `/treatments` |
| Billing | `payments` | `/billing` |

The API provides create, list, get-by-ID, replace, and delete operations for
these resources. Treatment status also has a dedicated
`PATCH /treatments/{treatment_id}/status` endpoint. List endpoints support a
limit; applicable resources can also be filtered by patient or doctor.

### Desktop tables and forms

`GridTable` in `desktop_app.py` draws the table header, cell backgrounds, and
grid lines directly on Tkinter canvases. It supports row selection and vertical
scrolling. All collection pages use this shared table.

`RecordForm` builds fields from the selected Pydantic model. It converts form
strings into model values, validates the completed model, and presents
validation errors in the form. Simple list fields accept comma-, semicolon-,
or newline-separated values; JSON arrays are also accepted.

Treatment medications and procedures are lists of nested models declared in
`app.py`. In the desktop form, enter one item per line with fields separated by
`|`:

- Medication: `name | dosage | frequency | duration days | route | instructions`
- Procedure: `name | scheduled date | performed date | staff IDs | anesthesia | notes`

For example:

```text
Amoxicillin | 500 mg | twice daily | 7 | Oral | Take with food
```

For procedures, dates may be entered as `YYYY-MM-DD`; staff IDs within their
field may be separated by commas or semicolons. Optional fields can be left
blank. The form also accepts JSON arrays for these nested lists.

Prescription `medicines` and `machines` are plain-text fields. Separate
multiple entries with commas.

### Database configuration

`db.py` reads `MONGODB_URI` and `MONGODB_DATABASE` from the process environment
or `.env`. Defaults are `mongodb://localhost:27017` and
`hospital_management`. The MongoDB client uses Certifi's CA bundle for TLS
verification. `.env.example` contains local defaults and a placeholder for an
Atlas URI; never commit real credentials.

## Methodology

### Local setup and run

Install the packages listed in `requirements.txt`, configure MongoDB, and run
either or both application surfaces:

```powershell
python -m pip install -r requirements.txt
python desktop_app.py
```

To run the API instead:

```powershell
uvicorn app:app --reload
```

The API and desktop app share the same MongoDB configuration. Starting the API
is not required for desktop use.

### Record flow

1. The desktop UI collects form values or the API receives a request body.
2. The relevant Pydantic model validates the values.
3. API and desktop persistence helpers convert model data to MongoDB-compatible
   values where necessary.
4. Create/update operations validate patient and doctor references when those
   fields are present.
5. MongoDB stores the record; list operations serialize `_id` as an `id` for
   responses and table selection.

Treatment API models, including `MedicationItem` and `ProcedureItem`, are
defined in `app.py`. `models/treatment.py` contains a separate, simpler
treatment schema and is not the model currently used by the treatment API or
desktop resource. Check the imports before changing treatment fields so edits
target the active model.

No repository-specific automated test command is documented. For code changes,
run focused validation for the changed behavior and check Python syntax; do not
assume that a successful API startup verifies desktop form behavior.

## Code Explanation

### `app.py`

- Defines the FastAPI application, treatment enums and nested item models.
- Defines `Treatment`, whose `medications` and `procedures` fields contain
  `MedicationItem` and `ProcedureItem` records.
- Provides shared CRUD and MongoDB serialization helpers.
- Declares resource routes for all seven resource types, including treatment
  status updates and doctor-to-patient assignment.

### `desktop_app.py`

- Defines `Resource` metadata and `RESOURCES`, which connect UI pages to
  collections, models, visible columns, and searchable fields.
- Implements value formatting and form parsing, including date/time parsing,
  scalar lists, and the pipe-delimited nested treatment entries.
- Implements date/time pickers and `RecordForm`.
- Implements `GridTable` for bordered, scrollable table rendering.
- Implements `HospitalDesktopApp`, which handles navigation, loading,
  searching, creating, editing, and deleting records.

### `db.py` and `identifiers.py`

- `db.py` loads dotenv settings and caches a PyMongo database connection.
- `identifiers.py` owns patient/doctor ID generation, migration of missing
  public IDs, and validation of patient/doctor references.

### `models/`

- `appointments.py`, `billing_info.py`, `doctor.py`, `medical_records.py`,
  `patient.py`, and `prescriptions.py` define the corresponding Pydantic data
  models and any model-level serialization or validation.
- `treatment.py` is a separate treatment schema; the active API treatment
  schema is in `app.py`.

### Supporting files

- `README.md` contains the user-facing setup and endpoint overview.
- `.env.example` shows the expected MongoDB environment variables.
- `requirements.txt` pins the Python dependencies.

## Conclusion

The API and desktop UI are two interfaces to the same MongoDB-backed hospital
record system. Keep data validation in the active Pydantic models, database
access behind `get_database()`, and shared desktop behavior in the resource
metadata and reusable form/table components. Preserve the distinction between
public patient/doctor IDs and internal MongoDB IDs, and keep credentials out of
tracked files.
