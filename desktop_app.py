import json
import re
import threading
import tkinter as tk
import tkinter.font as tkfont
from calendar import month_name, monthrange
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum
from tkinter import messagebox, ttk
from typing import Any, get_args, get_origin

from bson import ObjectId
from pydantic import BaseModel, ValidationError

from app import MedicationItem, ProcedureItem, Treatment
from db import get_database
from identifiers import (
    PERSON_IDENTIFIERS,
    ensure_person_identifiers,
    next_person_identifier,
    validate_person_references,
)
from models.appointments import Appointment
from models.billing_info import Payment
from models.doctor import Doctor
from models.medical_records import (
    PatientClinicalProfile,
    format_legacy_immunization_history,
)
from models.patient import Patient
from models.prescriptions import Treatment as Prescription


COLORS = {
    "background": "#0B1220",
    "surface": "#111B2B",
    "surface_light": "#172438",
    "surface_hover": "#1D2D43",
    "border": "#24344B",
    "gridline": "#526781",
    "text": "#EFF5FC",
    "muted": "#8FA2B9",
    "input": "#F8FAFC",
    "input_text": "#17243A",
    "input_muted": "#465B75",
    "input_border": "#B5C4D5",
    "green": "#72E0B2",
    "teal": "#67D5D0",
    "blue": "#8CB8FF",
    "purple": "#B8A0FF",
    "red": "#FF8191",
}

NESTED_LIST_INPUT_FIELDS = {
    MedicationItem: (
        "medicine_name",
        "dosage",
        "frequency",
        "duration_days",
        "route",
        "instructions",
    ),
    ProcedureItem: (
        "procedure_name",
        "scheduled_date",
        "performed_date",
        "assigned_staff_ids",
        "anesthesia_type",
        "procedure_notes",
    ),
}


@dataclass(frozen=True)
class Resource:
    key: str
    label: str
    singular: str
    collection: str
    model: type[BaseModel]
    fields: tuple[str, ...]
    search_fields: tuple[str, ...]
    badge: str


RESOURCES = (
    Resource(
        "patients",
        "Patients",
        "Patient",
        "patients",
        Patient,
        ("patient_id", "name", "age", "sex", "phone_number"),
        ("patient_id", "name", "phone_number", "address"),
        "PT",
    ),
    Resource(
        "doctors",
        "Doctors",
        "Doctor",
        "doctors",
        Doctor,
        ("doctor_id", "name", "specialization", "sex", "visiting_time"),
        ("doctor_id", "name", "specialization", "college_name"),
        "DR",
    ),
    Resource(
        "appointments",
        "Appointments",
        "Appointment",
        "appointments",
        Appointment,
        ("patient_id", "doctor_id", "date", "time", "fees"),
        ("patient_id", "doctor_id", "date"),
        "AP",
    ),
    Resource(
        "medical-records",
        "Medical records",
        "Medical record",
        "medical_records",
        PatientClinicalProfile,
        ("patient_id", "blood_group", "chronic_conditions", "height", "weight"),
        ("patient_id", "blood_group", "chronic_conditions"),
        "MR",
    ),
    Resource(
        "prescriptions",
        "Prescriptions",
        "Prescription",
        "prescriptions",
        Prescription,
        ("patient_id", "doctor_id", "medicines", "machines"),
        ("patient_id", "doctor_id", "medicines"),
        "RX",
    ),
    Resource(
        "treatments",
        "Treatments",
        "Treatment",
        "treatments",
        Treatment,
        ("patient_id", "doctor_id", "target_diagnosis", "treatment_type", "treatment_status"),
        ("patient_id", "doctor_id", "target_diagnosis", "treatment_type"),
        "TX",
    ),
    Resource(
        "billing",
        "Billing",
        "Billing record",
        "payments",
        Payment,
        ("patient_id", "doctor_id", "payment_mode", "amount", "status"),
        ("patient_id", "doctor_id", "payment_mode", "status"),
        "$",
    ),
)

RESOURCE_BY_KEY = {resource.key: resource for resource in RESOURCES}


def _unwrap_optional(annotation: Any) -> Any:
    args = get_args(annotation)
    if args and type(None) in args:
        return next((arg for arg in args if arg is not type(None)), str)
    return annotation


def _enum_type(annotation: Any) -> type[Enum] | None:
    resolved = _unwrap_optional(annotation)
    if isinstance(resolved, type) and issubclass(resolved, Enum):
        return resolved
    return None


def format_field_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, Enum):
        return str(value.value)
    if isinstance(value, (date, time, datetime)):
        return value.isoformat()
    if isinstance(value, (list, dict)):
        return json.dumps(value, default=str, ensure_ascii=False, indent=2)
    return str(value)


def format_nested_list_value(item_type: type[BaseModel], values: list[Any]) -> str:
    field_names = NESTED_LIST_INPUT_FIELDS[item_type]
    lines = []
    for item in values:
        data = item.model_dump(mode="python") if isinstance(item, BaseModel) else item
        if not isinstance(data, dict):
            return format_field_value(values)
        parts = []
        for field_name in field_names:
            value = data.get(field_name)
            if isinstance(value, datetime):
                value = value.date().isoformat() if value.time() == time.min else value.isoformat()
            elif isinstance(value, list):
                value = ", ".join(format_field_value(part) for part in value)
            else:
                value = format_field_value(value)
            parts.append(value)
        lines.append(" | ".join(parts))
    return "\n".join(lines)


def format_form_value(field: Any, value: Any, model: type[BaseModel]) -> str:
    if isinstance(value, datetime) and _unwrap_optional(field.annotation) is date:
        value = value.date()
    annotation = _unwrap_optional(field.annotation)
    if annotation is str and isinstance(value, list):
        if any(isinstance(item, dict) for item in value):
            return format_legacy_immunization_history(value)
        return ", ".join(str(item) for item in value)
    if get_origin(annotation) is list and isinstance(value, list):
        item_type = get_args(annotation)[0] if get_args(annotation) else str
        if item_type in NESTED_LIST_INPUT_FIELDS:
            return format_nested_list_value(item_type, value)
        if item_type in (str, int, float, time, date):
            formatted = []
            for item in value:
                if isinstance(item, time):
                    formatted.append(item.strftime("%I:%M %p"))
                else:
                    formatted.append(format_field_value(item))
            return ", ".join(formatted)
    if isinstance(value, time) and _unwrap_optional(field.annotation) is time:
        return value.strftime("%I:%M %p")
    return format_field_value(value)


def parse_time_input(value: str) -> time:
    value = value.strip()
    for time_format in ("%I:%M %p", "%I:%M:%S %p", "%H:%M", "%H:%M:%S", "%H%M%S"):
        try:
            return datetime.strptime(value.upper(), time_format).time()
        except ValueError:
            continue
    raise ValueError("Enter a valid time as HH:MM AM/PM or HH:MM (24-hour).")


def parse_date_input(value: str) -> date:
    value = value.strip()
    for date_format in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(value, date_format).date()
        except ValueError:
            continue
    raise ValueError("Enter a valid date as YYYY-MM-DD or DD/MM/YYYY.")


def parse_nested_list_input(value: str, item_type: type[BaseModel]) -> list[dict]:
    field_names = NESTED_LIST_INPUT_FIELDS[item_type]
    parsed = []
    for line_number, line in enumerate(value.splitlines(), start=1):
        if not line.strip():
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) > len(field_names):
            raise ValueError(
                f"Line {line_number} has too many fields for a {item_type.__name__} entry."
            )
        item = {}
        for field_name, part in zip(field_names, parts):
            if not part:
                continue
            field = item_type.model_fields[field_name]
            annotation = _unwrap_optional(field.annotation)
            enum_class = _enum_type(field.annotation)
            if field_name == "assigned_staff_ids":
                item[field_name] = [
                    staff_id.strip()
                    for staff_id in re.split(r"[,;]", part)
                    if staff_id.strip()
                ]
            elif enum_class is not None:
                item[field_name] = next(
                    (
                        option
                        for option in enum_class
                        if str(option.value).casefold() == part.casefold()
                        or option.name.casefold() == part.casefold()
                    ),
                    part,
                )
            elif annotation is datetime:
                try:
                    item[field_name] = datetime.fromisoformat(part)
                except ValueError:
                    item[field_name] = datetime.combine(
                        parse_date_input(part),
                        datetime.min.time(),
                    )
            elif annotation is date:
                item[field_name] = parse_date_input(part)
            else:
                item[field_name] = part
        parsed.append(item)
    return parsed


def shift_month(value: date, offset: int) -> date:
    month_index = value.month - 1 + offset
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    return date(year, month, 1)


def summarize_counts(counts: dict[str, int]) -> dict[str, int]:
    return {
        "patients": counts.get("patients", 0),
        "doctors": counts.get("doctors", 0),
        "total": sum(counts.values()),
    }


def validate_form_data(model: type[BaseModel], values: dict[str, Any]) -> BaseModel:
    cleaned = dict(values)
    for name, field in model.model_fields.items():
        if name not in cleaned or not isinstance(cleaned[name], str):
            continue
        value = cleaned[name].strip()
        if value == "":
            if field.is_required():
                cleaned[name] = value
            elif field.default_factory is not None:
                cleaned[name] = field.default_factory()
            else:
                cleaned[name] = field.default
            continue

        annotation = _unwrap_optional(field.annotation)
        if _enum_type(field.annotation) is not None:
            enum_class = _enum_type(field.annotation)
            assert enum_class is not None
            cleaned[name] = enum_class(value)
        elif get_origin(annotation) is list:
            item_type = get_args(annotation)[0] if get_args(annotation) else str
            try:
                items = json.loads(value)
            except json.JSONDecodeError:
                if item_type in NESTED_LIST_INPUT_FIELDS:
                    items = parse_nested_list_input(value, item_type)
                else:
                    items = [
                        item.strip()
                        for item in re.split(r"[,;\n]", value)
                        if item.strip()
                    ]
            if not isinstance(items, list):
                items = [items]
            if item_type in NESTED_LIST_INPUT_FIELDS:
                cleaned[name] = items
            elif item_type is str:
                items = [str(item) for item in items]
            elif item_type is time:
                items = [
                    item if isinstance(item, time) else parse_time_input(str(item))
                    for item in items
                ]
            elif item_type is date:
                items = [
                    item if isinstance(item, date) else parse_date_input(str(item))
                    for item in items
                ]
            elif item_type is int:
                items = [
                    int(item) if isinstance(item, str) else item
                    for item in items
                ]
            elif item_type is float:
                items = [float(item) for item in items]
            cleaned[name] = items
        elif get_origin(annotation) is dict:
            try:
                cleaned[name] = json.loads(value)
            except json.JSONDecodeError as error:
                raise ValueError(
                    f"{name.replace('_', ' ').capitalize()} must contain valid JSON."
                ) from error
        elif annotation is bool:
            cleaned[name] = value.lower() in ("true", "1", "yes", "on")
        elif annotation is int:
            cleaned[name] = int(value)
        elif annotation is float:
            cleaned[name] = float(value)
        elif annotation is date:
            cleaned[name] = parse_date_input(value)
        elif annotation is time:
            cleaned[name] = parse_time_input(value)
    return model.model_validate(cleaned)


def record_to_mongo(model: BaseModel) -> dict:
    converter = getattr(model, "to_mongo_dict", None)
    if converter is not None:
        return converter()
    return model.model_dump(mode="python")


class CalendarPicker(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        initial_date: date | None,
        on_select,
        allow_clear: bool = False,
    ):
        super().__init__(parent)
        self.selected_date = initial_date
        self.visible_month = (initial_date or date.today()).replace(day=1)
        self.on_select = on_select
        self.allow_clear = allow_clear
        self.title("Choose date")
        self.configure(background=COLORS["surface"])
        self.transient(parent)
        self.resizable(False, False)
        self.bind("<Escape>", lambda _event: self.destroy())
        self.bind("<Left>", lambda _event: self._move_selection(-1))
        self.bind("<Right>", lambda _event: self._move_selection(1))
        self.bind("<Up>", lambda _event: self._move_selection(-7))
        self.bind("<Down>", lambda _event: self._move_selection(7))
        self.bind("<Return>", lambda _event: self._choose(self.selected_date) if self.selected_date else None)
        self.grab_set()
        self.calendar_body = tk.Frame(self, bg=COLORS["surface"])
        self.calendar_body.pack(padx=16, pady=14)
        self._render()
        self.update_idletasks()
        self._place_near_parent(parent)

    def _render(self):
        for widget in self.calendar_body.winfo_children():
            widget.destroy()

        navigation = tk.Frame(self.calendar_body, bg=COLORS["surface"])
        navigation.pack(fill="x", pady=(0, 12))
        self._calendar_button(
            navigation, "‹", lambda: self._change_month(-1), width=3
        ).pack(side="left")
        month_var = tk.StringVar(value=month_name[self.visible_month.month])
        month_picker = ttk.Combobox(
            navigation,
            textvariable=month_var,
            values=[month_name[index] for index in range(1, 13)],
            state="readonly",
            width=11,
            style="Light.TCombobox",
        )
        month_picker.pack(side="left", padx=(8, 4))
        month_picker.bind(
            "<<ComboboxSelected>>",
            lambda _event: self._select_month(month_picker.current() + 1),
        )
        year_picker_var = tk.StringVar(value=str(self.visible_month.year))
        year_picker = tk.Spinbox(
            navigation,
            from_=1900,
            to=2100,
            width=6,
            textvariable=year_picker_var,
            command=lambda: self._select_year(year_picker_var.get()),
            bg=COLORS["input"],
            fg=COLORS["input_text"],
            buttonbackground=COLORS["input"],
            insertbackground=COLORS["input_text"],
            selectbackground=COLORS["blue"],
            selectforeground=COLORS["input_text"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["input_border"],
            font=("Helvetica Neue", 10),
        )
        year_picker.pack(side="left", padx=(4, 8), ipady=5)
        year_picker.bind(
            "<Return>",
            lambda _event: self._select_year(year_picker_var.get()),
        )
        self._calendar_button(
            navigation, "›", lambda: self._change_month(1), width=3
        ).pack(side="right")

        grid = tk.Frame(self.calendar_body, bg=COLORS["surface"])
        grid.pack()
        for column, weekday in enumerate(("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")):
            tk.Label(
                grid,
                text=weekday,
                bg=COLORS["surface"],
                fg=COLORS["muted"],
                width=4,
                font=("Helvetica Neue", 9, "bold"),
            ).grid(row=0, column=column, pady=(0, 6))

        first_weekday, day_count = monthrange(self.visible_month.year, self.visible_month.month)
        for day in range(1, day_count + 1):
            position = first_weekday + day - 1
            chosen = date(self.visible_month.year, self.visible_month.month, day)
            is_selected = chosen == self.selected_date
            is_today = chosen == date.today()
            button = self._calendar_button(
                grid,
                str(day),
                lambda selected=chosen: self._choose(selected),
                selected=is_selected,
                today=is_today,
            )
            button.grid(row=position // 7 + 1, column=position % 7, padx=1, pady=1)

        footer = tk.Frame(self.calendar_body, bg=COLORS["surface"])
        footer.pack(fill="x", pady=(10, 0))
        if self.allow_clear:
            self._calendar_button(
                footer,
                "Clear date",
                lambda: self._choose(None),
                foreground=COLORS["red"],
            ).pack(side="left")
        self._calendar_button(
            footer,
            "Today",
            lambda: self._choose(date.today()),
            foreground=COLORS["teal"],
        ).pack(side="right")

    def _calendar_button(
        self,
        parent: tk.Misc,
        text: str,
        command,
        *,
        width: int = 4,
        selected: bool = False,
        today: bool = False,
        foreground: str | None = None,
    ) -> tk.Button:
        background = "#245447" if selected else COLORS["surface_light"]
        if today and not selected:
            background = "#223955"
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg=background,
            fg=foreground or (COLORS["green"] if selected or today else COLORS["text"]),
            activebackground=COLORS["surface_hover"],
            activeforeground=COLORS["text"],
            disabledforeground=COLORS["muted"],
            relief="flat",
            bd=0,
            width=width,
            padx=5,
            pady=6,
            font=("Helvetica Neue", 10, "bold" if selected or today else "normal"),
            cursor="hand2",
            takefocus=True,
        )

    def _change_month(self, offset: int):
        self.visible_month = shift_month(self.visible_month, offset)
        self._render()

    def _select_month(self, month: int):
        self.visible_month = self.visible_month.replace(month=month)
        self._render()

    def _select_year(self, year: str):
        try:
            parsed_year = int(year)
            if not 1 <= parsed_year <= 9999:
                raise ValueError
        except ValueError:
            self.bell()
            self._render()
            return
        self.visible_month = self.visible_month.replace(year=parsed_year)
        self._render()

    def _move_selection(self, days: int):
        current = self.selected_date or date.today()
        self.selected_date = current + timedelta(days=days)
        self.visible_month = self.selected_date.replace(day=1)
        self._render()

    def _place_near_parent(self, parent: tk.Misc):
        x = parent.winfo_rootx() + 90
        y = parent.winfo_rooty() + 100
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        x = min(max(8, x), max(8, screen_width - self.winfo_width() - 8))
        y = min(max(8, y), max(8, screen_height - self.winfo_height() - 8))
        self.geometry(f"+{x}+{y}")
        self.lift()
        self.focus_force()

    def _choose(self, selected: date | None):
        self.on_select(selected)
        self.destroy()


class TimePicker(tk.Toplevel):
    def __init__(self, parent: tk.Misc, initial_time: time | None, on_select):
        super().__init__(parent)
        initial = initial_time or time(9, 0)
        self.on_select = on_select
        self.title("Choose visiting time")
        self.configure(background=COLORS["surface"])
        self.transient(parent)
        self.resizable(False, False)
        self.grab_set()
        self.bind("<Escape>", lambda _event: self.destroy())
        self.bind("<Return>", lambda _event: self._choose())

        body = tk.Frame(
            self,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        body.pack(padx=16, pady=16)
        tk.Label(
            body,
            text="Choose visiting time",
            bg=COLORS["surface"],
            fg=COLORS["text"],
            font=("Helvetica Neue", 15, "bold"),
        ).pack(anchor="w", padx=20, pady=(18, 5))
        tk.Label(
            body,
            text="Select a time using the clock controls.",
            bg=COLORS["surface"],
            fg=COLORS["muted"],
            font=("Helvetica Neue", 10),
        ).pack(anchor="w", padx=20, pady=(0, 16))

        controls = tk.Frame(body, bg=COLORS["surface"])
        controls.pack(padx=20, pady=(0, 18))
        self.hour_var = tk.StringVar(value=str(initial.hour % 12 or 12))
        self.minute_var = tk.StringVar(value=f"{initial.minute:02d}")
        self.period_var = tk.StringVar(value="AM" if initial.hour < 12 else "PM")

        self._clock_label(controls, "HOUR", 0)
        self._clock_label(controls, "MINUTE", 1)
        self._clock_label(controls, "PERIOD", 2)

        hour = tk.Spinbox(
            controls,
            from_=1,
            to=12,
            wrap=True,
            width=4,
            textvariable=self.hour_var,
            bg=COLORS["input"],
            fg=COLORS["input_text"],
            buttonbackground=COLORS["input"],
            insertbackground=COLORS["input_text"],
            selectbackground=COLORS["blue"],
            selectforeground=COLORS["input_text"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["input_border"],
            font=("Helvetica Neue", 17, "bold"),
            justify="center",
        )
        hour.grid(row=1, column=0, padx=(0, 8), ipady=7)
        minute = ttk.Combobox(
            controls,
            textvariable=self.minute_var,
            values=[f"{value:02d}" for value in range(60)],
            state="readonly",
            width=4,
            style="Light.TCombobox",
            font=("Helvetica Neue", 15),
            justify="center",
        )
        minute.grid(row=1, column=1, padx=8, ipady=7)
        period = ttk.Combobox(
            controls,
            textvariable=self.period_var,
            values=("AM", "PM"),
            state="readonly",
            width=5,
            style="Light.TCombobox",
            font=("Helvetica Neue", 13, "bold"),
            justify="center",
        )
        period.grid(row=1, column=2, padx=(8, 0), ipady=7)

        footer = tk.Frame(body, bg=COLORS["surface"])
        footer.pack(fill="x", padx=20, pady=(0, 18))
        ttk.Button(footer, text="Cancel", command=self.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(
            footer,
            text="Use this time",
            style="Accent.TButton",
            command=self._choose,
        ).pack(side="right")
        self.update_idletasks()
        self._place_near_parent(parent)
        hour.focus_set()

    @staticmethod
    def _clock_label(parent: tk.Misc, label: str, column: int):
        tk.Label(
            parent,
            text=label,
            bg=COLORS["surface"],
            fg=COLORS["muted"],
            font=("Helvetica Neue", 8, "bold"),
        ).grid(row=0, column=column, pady=(0, 6))

    def _place_near_parent(self, parent: tk.Misc):
        x = parent.winfo_rootx() + 90
        y = parent.winfo_rooty() + 100
        x = min(max(8, x), max(8, self.winfo_screenwidth() - self.winfo_width() - 8))
        y = min(max(8, y), max(8, self.winfo_screenheight() - self.winfo_height() - 8))
        self.geometry(f"+{x}+{y}")
        self.lift()
        self.focus_force()

    def _choose(self):
        try:
            hour = int(self.hour_var.get())
            minute = int(self.minute_var.get())
            period = self.period_var.get()
            if not 1 <= hour <= 12 or not 0 <= minute <= 59 or period not in ("AM", "PM"):
                raise ValueError
        except ValueError:
            self.bell()
            return

        hour = hour % 12 + (12 if period == "PM" else 0)
        self.on_select(time(hour, minute))
        self.destroy()


class RecordForm(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        resource: Resource,
        record: dict | None = None,
    ):
        super().__init__(parent)
        self.resource = resource
        self.record = record or {}
        self.result: BaseModel | None = None
        self.inputs: dict[str, Any] = {}
        self.title(f"{'Edit' if record else 'New'} {resource.singular}")
        self.configure(background=COLORS["background"])
        self.transient(parent)
        self.grab_set()
        self.geometry("620x760")
        self.minsize(520, 460)
        self._build()

    def _build(self):
        shell = tk.Frame(self, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        shell.pack(fill="both", expand=True, padx=16, pady=16)

        header = tk.Frame(shell, bg=COLORS["surface"])
        header.pack(fill="x", padx=24, pady=(22, 14))
        title = "Edit " + self.resource.singular if self.record else "Create " + self.resource.singular
        tk.Label(
            header,
            text=title,
            bg=COLORS["surface"],
            fg=COLORS["text"],
            font=("Helvetica Neue", 20, "bold"),
        ).pack(anchor="w")
        tk.Label(
            header,
            text="Fields marked with * are required. Dates use YYYY-MM-DD unless noted.",
            bg=COLORS["surface"],
            fg=COLORS["muted"],
            font=("Helvetica Neue", 10),
        ).pack(anchor="w", pady=(5, 0))

        body = tk.Frame(shell, bg=COLORS["surface"])
        body.pack(fill="both", expand=True, padx=24)
        canvas = tk.Canvas(body, bg=COLORS["surface"], highlightthickness=0, borderwidth=0)
        scrollbar = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        fields_frame = tk.Frame(canvas, bg=COLORS["surface"])
        fields_frame.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.create_window((0, 0), window=fields_frame, anchor="nw", tags=("fields",))
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure("fields", width=event.width),
        )

        for name, field in self.resource.model.model_fields.items():
            if name in ("treatment_id", "record_id"):
                continue
            if name in self.record:
                current = self.record[name]
            elif field.default_factory is not None:
                current = field.default_factory()
            elif field.is_required():
                current = ""
            else:
                current = field.default
            self._add_field(fields_frame, name, field, current)

        footer = tk.Frame(shell, bg=COLORS["surface"])
        footer.pack(fill="x", padx=24, pady=20)
        ttk.Button(footer, text="Cancel", command=self.destroy).pack(side="right", padx=(10, 0))
        ttk.Button(footer, text="Save record", style="Accent.TButton", command=self._save).pack(side="right")

    def _add_field(self, parent: tk.Frame, name: str, field: Any, current: Any):
        row = tk.Frame(parent, bg=COLORS["surface"])
        row.pack(fill="x", pady=(0, 15))
        label = name.replace("_", " ").capitalize()
        if field.is_required():
            label += " *"
        tk.Label(
            row,
            text=label,
            bg=COLORS["surface"],
            fg=COLORS["text"],
            font=("Helvetica Neue", 10, "bold"),
        ).pack(anchor="w", pady=(0, 6))

        enum_class = _enum_type(field.annotation)
        base_type = _unwrap_optional(field.annotation)
        if base_type is time:
            control = tk.Frame(row, bg=COLORS["surface"])
            control.pack(fill="x")
            variable = tk.StringVar(
                value=format_form_value(field, current, self.resource.model)
            )
            widget = ttk.Entry(control, textvariable=variable, style="Light.TEntry")
            widget.pack(side="left", fill="x", expand=True, ipady=7)
            tk.Button(
                control,
                text="◷  Choose time",
                command=lambda var=variable: self._open_time_picker(var),
                bg=COLORS["surface_light"],
                fg=COLORS["green"],
                activebackground=COLORS["surface_hover"],
                activeforeground=COLORS["text"],
                relief="flat",
                bd=0,
                padx=12,
                pady=9,
                font=("Helvetica Neue", 9, "bold"),
                cursor="hand2",
            ).pack(side="left", padx=(6, 0))
            self.inputs[name] = variable
            tk.Label(
                row,
                text="Enter HH:MM AM/PM or choose a time.",
                bg=COLORS["surface"],
                fg=COLORS["muted"],
                font=("Helvetica Neue", 9),
            ).pack(anchor="w", pady=(4, 0))
        elif base_type is date:
            control = tk.Frame(row, bg=COLORS["surface"])
            control.pack(fill="x")
            variable = tk.StringVar(
                value=format_form_value(field, current, self.resource.model)
            )
            widget = ttk.Entry(control, textvariable=variable, style="Light.TEntry")
            widget.pack(side="left", fill="x", expand=True, ipady=7)
            calendar_button = tk.Button(
                control,
                text="▦  Choose date",
                command=lambda var=variable, optional=not field.is_required(): self._open_calendar(
                    var, optional
                ),
                bg=COLORS["surface_light"],
                fg=COLORS["green"],
                activebackground=COLORS["surface_hover"],
                activeforeground=COLORS["text"],
                relief="flat",
                bd=0,
                padx=12,
                pady=9,
                font=("Helvetica Neue", 9, "bold"),
                cursor="hand2",
            )
            calendar_button.pack(side="left", padx=(6, 0))
            self.inputs[name] = variable
            tk.Label(
                row,
                text="Enter DD/MM/YYYY or YYYY-MM-DD, or choose a date.",
                bg=COLORS["surface"],
                fg=COLORS["muted"],
                font=("Helvetica Neue", 9),
            ).pack(anchor="w", pady=(4, 0))
        elif enum_class:
            variable = tk.StringVar(value=format_field_value(current))
            widget = ttk.Combobox(
                row,
                textvariable=variable,
                values=[str(option.value) for option in enum_class],
                state="readonly",
                style="Light.TCombobox",
            )
            widget.pack(fill="x")
            self.inputs[name] = variable
        elif base_type is bool:
            variable = tk.BooleanVar(value=bool(current))
            widget = ttk.Checkbutton(row, text="Enabled", variable=variable)
            widget.pack(anchor="w")
            self.inputs[name] = variable
        elif get_origin(base_type) in (list, dict):
            widget = tk.Text(
                row,
                height=4,
                wrap="word",
                bg=COLORS["input"],
                fg=COLORS["input_text"],
                insertbackground=COLORS["input_text"],
                selectbackground=COLORS["blue"],
                selectforeground=COLORS["input_text"],
                relief="flat",
                highlightthickness=1,
                highlightbackground=COLORS["input_border"],
                font=("SF Mono", 10),
                padx=10,
                pady=8,
            )
            widget.pack(fill="x")
            widget.insert(
                "1.0",
                format_form_value(field, current, self.resource.model),
            )
            self.inputs[name] = widget
            item_type = get_args(base_type)[0] if get_args(base_type) else None
            if item_type is MedicationItem:
                hint = (
                    "One medication per line: name | dosage | frequency | days | "
                    "route | instructions."
                )
            elif item_type is ProcedureItem:
                hint = (
                    "One procedure per line: name | scheduled date | performed date | "
                    "staff IDs | anesthesia | notes."
                )
            elif get_origin(base_type) is list:
                hint = "Separate values with commas, semicolons, or new lines."
            else:
                hint = "Enter a valid JSON object."
            tk.Label(
                row,
                text=hint,
                bg=COLORS["surface"],
                fg=COLORS["muted"],
                font=("Helvetica Neue", 9),
            ).pack(anchor="w", pady=(4, 0))
        else:
            variable = tk.StringVar(
                value=format_form_value(field, current, self.resource.model)
            )
            widget = ttk.Entry(row, textvariable=variable, style="Light.TEntry")
            widget.pack(fill="x", ipady=7)
            self.inputs[name] = variable

    def _open_calendar(self, variable: tk.StringVar, allow_clear: bool = False):
        try:
            initial_date = parse_date_input(variable.get()) if variable.get().strip() else None
        except ValueError:
            initial_date = None
        CalendarPicker(
            self,
            initial_date,
            lambda selected: variable.set(selected.isoformat() if selected else ""),
            allow_clear=allow_clear,
        )

    def _open_time_picker(self, variable: tk.StringVar):
        try:
            initial_time = parse_time_input(variable.get()) if variable.get().strip() else None
        except ValueError:
            initial_time = None
        TimePicker(
            self,
            initial_time,
            lambda selected: variable.set(selected.strftime("%I:%M %p")),
        )

    def _save(self):
        values = {}
        for name, widget in self.inputs.items():
            if isinstance(widget, tk.Text):
                values[name] = widget.get("1.0", "end-1c")
            elif isinstance(widget, tk.Variable):
                values[name] = widget.get()
        for name in ("treatment_id", "record_id"):
            if name in self.resource.model.model_fields:
                values[name] = self.record.get(name)
        try:
            self.result = validate_form_data(self.resource.model, values)
        except (ValidationError, ValueError, TypeError, json.JSONDecodeError) as error:
            messagebox.showerror("Check record details", str(error), parent=self)
            return
        self.destroy()


class GridTable(tk.Frame):
    HEADER_HEIGHT = 36
    ROW_HEIGHT = 42

    def __init__(self, parent: tk.Misc, columns: tuple[str, ...]):
        super().__init__(parent, bg=COLORS["surface"])
        self.columns = columns
        self.rows: list[tuple[str, tuple[str, ...]]] = []
        self.selected_id: str | None = None
        self.body_font = tkfont.Font(self, family="Helvetica Neue", size=10)
        self.heading_font = tkfont.Font(
            self,
            family="Helvetica Neue",
            size=9,
            weight="bold",
        )
        self.header_canvas = tk.Canvas(
            self,
            height=self.HEADER_HEIGHT,
            bg=COLORS["surface_light"],
            highlightthickness=0,
            borderwidth=0,
        )
        self.header_canvas.pack(fill="x")
        self.body_canvas = tk.Canvas(
            self,
            bg=COLORS["surface"],
            highlightthickness=0,
            borderwidth=0,
            takefocus=True,
        )
        self.body_canvas.pack(fill="both", expand=True)
        self.header_canvas.bind("<Configure>", self._draw)
        self.body_canvas.bind("<Configure>", self._draw)
        self.body_canvas.bind("<Button-1>", self._select_row)
        self.body_canvas.bind(
            "<MouseWheel>",
            lambda event: self.body_canvas.yview_scroll(
                -int(event.delta / 120),
                "units",
            ),
        )

    def _draw(self, _event=None):
        if not self.columns:
            return

        width = max(self.body_canvas.winfo_width(), self.winfo_width(), 1)
        column_width = width / len(self.columns)
        gridline = COLORS["gridline"]
        self.header_canvas.delete("all")
        for index, column in enumerate(self.columns):
            left = index * column_width
            right = (index + 1) * column_width
            self.header_canvas.create_rectangle(
                left,
                0,
                right,
                self.HEADER_HEIGHT,
                fill=COLORS["surface_light"],
                outline=gridline,
                width=1,
            )
            self.header_canvas.create_text(
                (left + right) / 2,
                self.HEADER_HEIGHT / 2,
                text=column.replace("_", " ").upper(),
                fill=COLORS["muted"],
                font=self.heading_font,
                anchor="center",
            )

        self.body_canvas.delete("all")
        for row_index, (record_id, values) in enumerate(self.rows):
            top = row_index * self.ROW_HEIGHT
            bottom = top + self.ROW_HEIGHT
            fill = "#25443F" if record_id == self.selected_id else COLORS["surface"]
            for column_index in range(len(self.columns)):
                left = column_index * column_width
                right = (column_index + 1) * column_width
                self.body_canvas.create_rectangle(
                    left,
                    top,
                    right,
                    bottom,
                    fill=fill,
                    outline=gridline,
                    width=1,
                )
                text = values[column_index] if column_index < len(values) else ""
                available_width = max(right - left - 20, 1)
                while text and self.body_font.measure(text) > available_width:
                    text = text[:-1]
                if text != values[column_index]:
                    text = text.rstrip() + "…"
                self.body_canvas.create_text(
                    left + 10,
                    (top + bottom) / 2,
                    text=text,
                    fill=COLORS["text"],
                    font=self.body_font,
                    anchor="w",
                )

        visible_height = self.body_canvas.winfo_height()
        content_height = max(len(self.rows) * self.ROW_HEIGHT, visible_height)
        self.body_canvas.configure(
            scrollregion=(0, 0, width, content_height)
        )

    def set_rows(self, rows: list[tuple[str, list[str]]]):
        self.rows = [(record_id, tuple(values)) for record_id, values in rows]
        if self.selected_id not in {record_id for record_id, _values in self.rows}:
            self.selected_id = None
        self._draw()

    def _select_row(self, event):
        row_index = int(self.body_canvas.canvasy(event.y) // self.ROW_HEIGHT)
        self.selected_id = (
            self.rows[row_index][0] if row_index < len(self.rows) else None
        )
        self._draw()

    def selection(self) -> tuple[str, ...]:
        return (self.selected_id,) if self.selected_id is not None else ()

    def yview(self, *args):
        return self.body_canvas.yview(*args)


class HospitalDesktopApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Careflow  |  Hospital management")
        self.root.geometry("1440x900")
        self.root.minsize(1120, 700)
        self.root.configure(bg=COLORS["background"])
        self.current_resource: Resource | None = None
        self.records: list[dict] = []
        self.search_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Connecting to database…")
        self.count_vars: dict[str, tk.StringVar] = {}
        self.dashboard_vars: dict[str, tk.StringVar] = {}
        self._configure_style()
        self._build_shell()
        self._show_overview()

    def _configure_style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            "TButton",
            background=COLORS["surface_light"],
            foreground=COLORS["text"],
            borderwidth=0,
            padding=(14, 9),
            font=("Helvetica Neue", 10, "bold"),
        )
        style.map(
            "TButton",
            background=[("active", COLORS["surface_hover"]), ("disabled", COLORS["surface"])],
            foreground=[("disabled", COLORS["muted"])],
        )
        style.configure(
            "Accent.TButton",
            background="#59C99C",
            foreground="#091A16",
            padding=(14, 10),
            font=("Helvetica Neue", 10, "bold"),
        )
        style.map("Accent.TButton", background=[("active", "#78E0B5")])
        style.configure(
            "Light.TEntry",
            fieldbackground=COLORS["input"],
            foreground=COLORS["input_text"],
            insertcolor=COLORS["input_text"],
            bordercolor=COLORS["input_border"],
            lightcolor=COLORS["input_border"],
            darkcolor=COLORS["input_border"],
            selectbackground=COLORS["blue"],
            selectforeground=COLORS["input_text"],
            borderwidth=0,
            padding=(10, 9),
        )
        style.configure(
            "Light.TCombobox",
            fieldbackground=COLORS["input"],
            background=COLORS["input"],
            foreground=COLORS["input_text"],
            arrowcolor=COLORS["input_text"],
            bordercolor=COLORS["input_border"],
            lightcolor=COLORS["input_border"],
            darkcolor=COLORS["input_border"],
            selectbackground=COLORS["blue"],
            selectforeground=COLORS["input_text"],
            borderwidth=0,
            padding=(8, 8),
        )
        style.map(
            "Light.TCombobox",
            fieldbackground=[
                ("readonly", COLORS["input"]),
                ("focus", COLORS["input"]),
            ],
            foreground=[("readonly", COLORS["input_text"])],
            selectbackground=[("readonly", COLORS["input"])],
            selectforeground=[("readonly", COLORS["input_text"])],
        )
        self.root.option_add("*TCombobox*Listbox.background", COLORS["input"])
        self.root.option_add("*TCombobox*Listbox.foreground", COLORS["input_text"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", COLORS["blue"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", COLORS["input_text"])
        style.configure(
            "Vertical.TScrollbar",
            background=COLORS["surface_light"],
            troughcolor=COLORS["surface"],
            borderwidth=0,
            arrowcolor=COLORS["muted"],
        )
        style.configure(
            "TCheckbutton",
            background=COLORS["surface"],
            foreground=COLORS["text"],
        )
        style.map("TCheckbutton", background=[("active", COLORS["surface"])])

    def _build_shell(self):
        self.shell = tk.Frame(self.root, bg=COLORS["background"])
        self.shell.pack(fill="both", expand=True)
        self.sidebar = tk.Frame(self.shell, bg=COLORS["surface"], width=246)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        brand = tk.Frame(self.sidebar, bg=COLORS["surface"])
        brand.pack(fill="x", padx=22, pady=(25, 30))
        logo = tk.Canvas(brand, width=38, height=38, bg=COLORS["surface"], highlightthickness=0)
        logo.pack(side="left")
        logo.create_oval(3, 3, 35, 35, fill="#204B45", outline="")
        logo.create_text(19, 19, text="+", fill=COLORS["green"], font=("Helvetica Neue", 24, "bold"))
        brand_text = tk.Frame(brand, bg=COLORS["surface"])
        brand_text.pack(side="left", padx=10)
        tk.Label(
            brand_text,
            text="careflow",
            bg=COLORS["surface"],
            fg=COLORS["text"],
            font=("Helvetica Neue", 18, "bold"),
        ).pack(anchor="w")
        tk.Label(
            brand_text,
            text="HOSPITAL MANAGEMENT",
            bg=COLORS["surface"],
            fg=COLORS["muted"],
            font=("Helvetica Neue", 7, "bold"),
        ).pack(anchor="w", pady=(2, 0))

        tk.Label(
            self.sidebar,
            text="WORKSPACE",
            bg=COLORS["surface"],
            fg=COLORS["muted"],
            font=("Helvetica Neue", 8, "bold"),
        ).pack(anchor="w", padx=24, pady=(0, 10))
        self.nav_buttons: dict[str, tk.Button] = {}
        self._add_nav_button("overview", "Overview", "OV", self._show_overview)
        for resource in RESOURCES:
            self._add_nav_button(
                resource.key,
                resource.label,
                resource.badge,
                lambda selected=resource: self.show_resource(selected),
            )

        bottom = tk.Frame(self.sidebar, bg=COLORS["surface"])
        bottom.pack(side="bottom", fill="x", padx=18, pady=18)
        tk.Frame(bottom, bg=COLORS["border"], height=1).pack(fill="x", pady=(0, 14))
        tk.Label(
            bottom,
            text="SECURE DATABASE",
            bg=COLORS["surface"],
            fg=COLORS["muted"],
            font=("Helvetica Neue", 8, "bold"),
        ).pack(anchor="w", padx=5)
        self.connection_dot = tk.Label(
            bottom,
            text="●  Checking connection",
            bg=COLORS["surface"],
            fg=COLORS["teal"],
            font=("Helvetica Neue", 10),
        )
        self.connection_dot.pack(anchor="w", padx=5, pady=(8, 0))

        self.main = tk.Frame(self.shell, bg=COLORS["background"])
        self.main.pack(side="left", fill="both", expand=True)
        self.header = tk.Canvas(
            self.main,
            height=122,
            bg=COLORS["surface"],
            highlightthickness=0,
            borderwidth=0,
        )
        self.header.pack(fill="x")
        self.header.bind("<Configure>", self._draw_aurora)
        self.header_title = self.header.create_text(
            34,
            42,
            anchor="w",
            text="Hospital overview",
            fill=COLORS["text"],
            font=("Helvetica Neue", 24, "bold"),
        )
        self.header_subtitle = self.header.create_text(
            36,
            78,
            anchor="w",
            text="A clear view of your hospital operations.",
            fill="#B7C7D9",
            font=("Helvetica Neue", 11),
        )
        self.content = tk.Frame(self.main, bg=COLORS["background"])
        self.content.pack(fill="both", expand=True, padx=30, pady=(22, 10))
        footer = tk.Frame(self.main, bg=COLORS["background"])
        footer.pack(fill="x", padx=30, pady=(0, 12))
        tk.Label(
            footer,
            textvariable=self.status_var,
            bg=COLORS["background"],
            fg=COLORS["muted"],
            font=("Helvetica Neue", 9),
        ).pack(side="left")
        tk.Label(
            footer,
            text="CARE WITH CLARITY",
            bg=COLORS["background"],
            fg="#50637B",
            font=("Helvetica Neue", 8, "bold"),
        ).pack(side="right")

    def _draw_aurora(self, event):
        self.header.delete("background")
        width = max(event.width, 1)
        height = 122
        stops = (
            (0.0, (17, 27, 43)),
            (0.34, (20, 54, 51)),
            (0.62, (19, 48, 65)),
            (0.84, (43, 36, 67)),
            (1.0, (17, 27, 43)),
        )
        pieces = max(80, min(width // 3, 420))
        for index in range(pieces):
            ratio = index / max(pieces - 1, 1)
            for stop_index in range(len(stops) - 1):
                left, left_color = stops[stop_index]
                right, right_color = stops[stop_index + 1]
                if left <= ratio <= right:
                    blend = (ratio - left) / (right - left)
                    color = tuple(
                        round(a + (b - a) * blend)
                        for a, b in zip(left_color, right_color)
                    )
                    break
            hex_color = "#%02x%02x%02x" % color
            x1 = round(index * width / pieces)
            x2 = round((index + 1) * width / pieces) + 1
            self.header.create_rectangle(
                x1,
                0,
                x2,
                height,
                fill=hex_color,
                outline=hex_color,
                tags=("background",),
            )
        self.header.tag_lower("background")
        self.header.tag_raise(self.header_title)
        self.header.tag_raise(self.header_subtitle)

    def _add_nav_button(self, key: str, label: str, badge: str, command):
        button = tk.Button(
            self.sidebar,
            text=f"  {badge:<3}  {label}",
            command=command,
            anchor="w",
            relief="flat",
            bd=0,
            padx=14,
            pady=11,
            bg=COLORS["surface"],
            fg=COLORS["muted"],
            activebackground=COLORS["surface_hover"],
            activeforeground=COLORS["text"],
            font=("Helvetica Neue", 10, "bold"),
            cursor="hand2",
        )
        button.pack(fill="x", padx=12, pady=2)
        self.nav_buttons[key] = button

    def _set_active_nav(self, key: str):
        for nav_key, button in self.nav_buttons.items():
            active = nav_key == key
            button.configure(
                bg="#1C3437" if active else COLORS["surface"],
                fg=COLORS["green"] if active else COLORS["muted"],
            )

    def _set_header(self, title: str, subtitle: str):
        self.header.itemconfigure(self.header_title, text=title)
        self.header.itemconfigure(self.header_subtitle, text=subtitle)

    def _clear_content(self):
        for widget in self.content.winfo_children():
            widget.destroy()

    def _show_overview(self):
        self.current_resource = None
        self._set_active_nav("overview")
        self._set_header("Hospital overview", "A clear view of your hospital operations.")
        self._clear_content()

        intro = tk.Frame(self.content, bg=COLORS["background"])
        intro.pack(fill="x", pady=(0, 16))
        tk.Label(
            intro,
            text="Your workspace",
            bg=COLORS["background"],
            fg=COLORS["text"],
            font=("Helvetica Neue", 17, "bold"),
        ).pack(anchor="w")
        tk.Label(
            intro,
            text="Choose a collection to view, add, update, and manage records.",
            bg=COLORS["background"],
            fg=COLORS["muted"],
            font=("Helvetica Neue", 10),
        ).pack(anchor="w", pady=(5, 0))

        metrics = tk.Frame(self.content, bg=COLORS["background"])
        metrics.pack(fill="x", pady=(0, 18))
        for column in range(3):
            metrics.grid_columnconfigure(column, weight=1, uniform="metrics")
        for column, (key, label, accent) in enumerate(
            (
                ("patients", "TOTAL PATIENTS", COLORS["green"]),
                ("doctors", "TOTAL DOCTORS", COLORS["blue"]),
                ("total", "TOTAL RECORDS", COLORS["purple"]),
            )
        ):
            metric = tk.Frame(
                metrics,
                bg=COLORS["surface"],
                highlightbackground=COLORS["border"],
                highlightthickness=1,
            )
            metric.grid(row=0, column=column, sticky="nsew", padx=(0, 12))
            self.dashboard_vars[key] = tk.StringVar(value="—")
            tk.Label(
                metric,
                text=label,
                bg=COLORS["surface"],
                fg=COLORS["muted"],
                font=("Helvetica Neue", 9, "bold"),
            ).pack(anchor="w", padx=16, pady=(13, 3))
            tk.Label(
                metric,
                textvariable=self.dashboard_vars[key],
                bg=COLORS["surface"],
                fg=accent,
                font=("Helvetica Neue", 24, "bold"),
            ).pack(anchor="w", padx=16, pady=(0, 12))

        cards = tk.Frame(self.content, bg=COLORS["background"])
        cards.pack(fill="x")
        for column in range(3):
            cards.grid_columnconfigure(column, weight=1, uniform="cards")
        accents = (COLORS["green"], COLORS["blue"], COLORS["purple"], COLORS["teal"])
        for index, resource in enumerate(RESOURCES):
            row, column = divmod(index, 3)
            card = tk.Frame(
                cards,
                bg=COLORS["surface"],
                highlightbackground=COLORS["border"],
                highlightthickness=1,
                cursor="hand2",
            )
            card.grid(row=row, column=column, sticky="nsew", padx=(0, 14), pady=(0, 14))
            card.configure(height=152)
            card.grid_propagate(False)
            accent = accents[index % len(accents)]
            tk.Frame(card, bg=accent, width=3).pack(side="left", fill="y")
            inner = tk.Frame(card, bg=COLORS["surface"])
            inner.pack(fill="both", expand=True, padx=18, pady=15)
            top = tk.Frame(inner, bg=COLORS["surface"])
            top.pack(fill="x")
            tk.Label(
                top,
                text=resource.badge,
                bg=COLORS["surface_light"],
                fg=accent,
                font=("Helvetica Neue", 9, "bold"),
                padx=7,
                pady=5,
            ).pack(side="left")
            count_var = tk.StringVar(value="—")
            self.count_vars[resource.key] = count_var
            tk.Label(
                top,
                textvariable=count_var,
                bg=COLORS["surface"],
                fg=COLORS["text"],
                font=("Helvetica Neue", 14, "bold"),
            ).pack(side="right")
            tk.Label(
                inner,
                text=resource.label,
                bg=COLORS["surface"],
                fg=COLORS["text"],
                font=("Helvetica Neue", 13, "bold"),
            ).pack(anchor="w", pady=(13, 4))
            tk.Label(
                inner,
                text="Open collection  →",
                bg=COLORS["surface"],
                fg=COLORS["muted"],
                font=("Helvetica Neue", 9),
            ).pack(anchor="w")
            self._bind_card(card, resource)

        note = tk.Frame(
            self.content,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        note.pack(fill="x", pady=(4, 0))
        tk.Label(
            note,
            text="DATABASE",
            bg=COLORS["surface"],
            fg=COLORS["teal"],
            font=("Helvetica Neue", 8, "bold"),
        ).pack(anchor="w", padx=16, pady=(14, 3))
        tk.Label(
            note,
            text="Changes are saved directly to your configured MongoDB database.",
            bg=COLORS["surface"],
            fg=COLORS["muted"],
            font=("Helvetica Neue", 10),
        ).pack(anchor="w", padx=16, pady=(0, 14))
        ttk.Button(
            note,
            text="Refresh totals",
            command=self._refresh_counts,
        ).place(relx=1.0, x=-16, y=12, anchor="ne")

        self._refresh_counts()

    def _bind_card(self, widget: tk.Widget, resource: Resource):
        widget.bind(
            "<Button-1>",
            lambda _event, selected=resource: self.show_resource(selected),
        )
        for child in widget.winfo_children():
            self._bind_card(child, resource)

    def show_resource(self, resource: Resource):
        self.current_resource = resource
        self._set_active_nav(resource.key)
        self._set_header(resource.label, f"Manage {resource.label.lower()} in one place.")
        self._clear_content()
        toolbar = tk.Frame(self.content, bg=COLORS["background"])
        toolbar.pack(fill="x", pady=(0, 15))
        search = ttk.Entry(
            toolbar,
            textvariable=self.search_var,
            style="Light.TEntry",
            width=38,
        )
        search.pack(side="left", fill="x", expand=True, ipady=4)
        search.bind("<KeyRelease>", lambda _event: self._render_rows())
        self.search_var.set("")
        ttk.Button(
            toolbar,
            text="↻  Refresh",
            command=self._load_records,
        ).pack(side="left", padx=(10, 8))
        ttk.Button(
            toolbar,
            text="+  New record",
            style="Accent.TButton",
            command=self._new_record,
        ).pack(side="right")

        table_card = tk.Frame(
            self.content,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        table_card.pack(fill="both", expand=True)
        table_header = tk.Frame(table_card, bg=COLORS["surface"])
        table_header.pack(fill="x", padx=18, pady=(16, 11))
        self.table_count = tk.StringVar(value="Loading records…")
        tk.Label(
            table_header,
            text=resource.label,
            bg=COLORS["surface"],
            fg=COLORS["text"],
            font=("Helvetica Neue", 13, "bold"),
        ).pack(side="left")
        tk.Label(
            table_header,
            textvariable=self.table_count,
            bg=COLORS["surface"],
            fg=COLORS["muted"],
            font=("Helvetica Neue", 9),
        ).pack(side="right")

        columns = resource.fields
        self.tree = GridTable(table_card, columns)
        self.tree.pack(side="left", fill="both", expand=True, padx=(14, 0), pady=(0, 12))
        scrollbar = ttk.Scrollbar(table_card, orient="vertical", command=self.tree.yview)
        self.tree.body_canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y", padx=(0, 10), pady=(0, 12))
        self.tree.body_canvas.bind(
            "<Double-1>",
            lambda _event: self._edit_selected(),
        )

        actions = tk.Frame(self.content, bg=COLORS["background"])
        actions.pack(fill="x", pady=(14, 0))
        ttk.Button(actions, text="Edit selected", command=self._edit_selected).pack(side="left")
        ttk.Button(actions, text="Delete selected", command=self._delete_selected).pack(side="left", padx=8)
        tk.Label(
            actions,
            text="Double-click a row to edit",
            bg=COLORS["background"],
            fg=COLORS["muted"],
            font=("Helvetica Neue", 9),
        ).pack(side="right", pady=10)
        self.records = []
        self._load_records()

    def _run_background(self, task, on_success, status_text: str):
        self.status_var.set(status_text)

        def worker():
            try:
                result = task()
            except Exception as error:
                self.root.after(0, lambda exc=error: self._show_error(exc))
                return
            self.root.after(0, lambda value=result: on_success(value))

        threading.Thread(target=worker, daemon=True).start()

    def _show_error(self, error: Exception):
        self.status_var.set("The operation could not be completed.")
        messagebox.showerror(
            "Database operation failed",
            f"{type(error).__name__}: {error}",
            parent=self.root,
        )

    def _refresh_counts(self):
        def fetch_counts():
            database = get_database()
            return {
                resource.key: database[resource.collection].count_documents({})
                for resource in RESOURCES
            }

        def show_counts(counts):
            totals = summarize_counts(counts)
            for key, total in totals.items():
                if key in self.dashboard_vars:
                    self.dashboard_vars[key].set(f"{total:,}")
            for key, count in counts.items():
                if key in self.count_vars:
                    self.count_vars[key].set(str(count))
            self.connection_dot.configure(text="●  Connected to MongoDB", fg=COLORS["green"])
            self.status_var.set("Database connected")

        def show_failure(error: Exception):
            self.connection_dot.configure(text="●  Database unavailable", fg=COLORS["red"])
            self._show_error(error)

        def worker():
            try:
                counts = fetch_counts()
            except Exception as error:
                self.root.after(0, lambda exc=error: show_failure(exc))
                return
            self.root.after(0, lambda: show_counts(counts))

        threading.Thread(target=worker, daemon=True).start()

    def _load_records(self):
        resource = self.current_resource
        if resource is None:
            return

        def fetch():
            database = get_database()
            if resource.collection in PERSON_IDENTIFIERS:
                ensure_person_identifiers(database, resource.collection)
            documents = database[resource.collection].find().limit(500)
            return [self._serialize_document(document) for document in documents]

        def display(records):
            if self.current_resource != resource:
                return
            self.records = records
            self._render_rows()
            self.status_var.set(f"{len(records)} {resource.label.lower()} loaded")

        self._run_background(fetch, display, f"Loading {resource.label.lower()}…")

    @staticmethod
    def _serialize_document(document: dict) -> dict:
        serialized = dict(document)
        if "_id" in serialized:
            serialized["id"] = str(serialized.pop("_id"))
        return serialized

    @staticmethod
    def _display_value(value: Any) -> str:
        text = format_field_value(value).replace("\n", ", ")
        return text if len(text) <= 68 else text[:65] + "…"

    def _render_rows(self):
        if self.current_resource is None or not hasattr(self, "tree"):
            return
        query = self.search_var.get().casefold().strip()
        filtered = [
            record
            for record in self.records
            if not query
            or any(query in str(record.get(field, "")).casefold() for field in self.current_resource.search_fields)
        ]
        rows = []
        for record in filtered:
            values = []
            for field in self.current_resource.fields:
                value = record.get(field)
                model_field = self.current_resource.model.model_fields.get(field)
                if model_field is not None:
                    value = format_form_value(
                        model_field,
                        value,
                        self.current_resource.model,
                    )
                values.append(self._display_value(value))
            rows.append((record["id"], values))
        self.tree.set_rows(rows)
        if hasattr(self, "table_count"):
            self.table_count.set(f"{len(filtered)} records")

    def _selected_record(self) -> dict | None:
        if self.current_resource is None or not hasattr(self, "tree"):
            return None
        selection = self.tree.selection()
        if not selection:
            messagebox.showinfo("Select a record", "Choose a record from the table first.", parent=self.root)
            return None
        record_id = selection[0]
        return next((record for record in self.records if record["id"] == record_id), None)

    def _new_record(self):
        if self.current_resource is None:
            return
        dialog = RecordForm(self.root, self.current_resource)
        self.root.wait_window(dialog)
        if dialog.result is None:
            return
        resource = self.current_resource
        model = dialog.result

        def create():
            database = get_database()
            payload = record_to_mongo(model)
            if any(
                field in payload
                for field in ("patient_id", "doctor_id", "patient_list")
            ):
                for person_collection in PERSON_IDENTIFIERS:
                    ensure_person_identifiers(database, person_collection)
                validate_person_references(database, payload)
            if resource.collection in PERSON_IDENTIFIERS:
                ensure_person_identifiers(database, resource.collection)
                field, _prefix = PERSON_IDENTIFIERS[resource.collection]
                payload[field] = next_person_identifier(database, resource.collection)
            result = database[resource.collection].insert_one(payload)
            public_id = (
                payload.get(PERSON_IDENTIFIERS[resource.collection][0])
                if resource.collection in PERSON_IDENTIFIERS
                else None
            )
            return result.inserted_id, public_id

        def created(_result):
            _record_id, public_id = _result
            identifier = f" ({public_id})" if public_id else ""
            self.status_var.set(f"{resource.singular}{identifier} created")
            self._load_records()
            self._refresh_counts()

        self._run_background(create, created, f"Creating {resource.singular.lower()}…")

    def _edit_selected(self):
        record = self._selected_record()
        if record is None or self.current_resource is None:
            return
        dialog = RecordForm(self.root, self.current_resource, record)
        self.root.wait_window(dialog)
        if dialog.result is None:
            return
        resource = self.current_resource
        model = dialog.result
        record_id = record["id"]

        def update():
            database = get_database()
            payload = record_to_mongo(model)
            if any(
                field in payload
                for field in ("patient_id", "doctor_id", "patient_list")
            ):
                for person_collection in PERSON_IDENTIFIERS:
                    ensure_person_identifiers(database, person_collection)
                validate_person_references(database, payload)
            if resource.collection in PERSON_IDENTIFIERS:
                field, _prefix = PERSON_IDENTIFIERS[resource.collection]
                payload[field] = record[field]
            result = database[resource.collection].replace_one(
                {"_id": ObjectId(record_id)},
                payload,
            )
            if result.matched_count == 0:
                raise LookupError(f"{resource.singular} was not found.")

        def updated(_result):
            self.status_var.set(f"{resource.singular} updated")
            self._load_records()

        self._run_background(update, updated, f"Updating {resource.singular.lower()}…")

    def _delete_selected(self):
        record = self._selected_record()
        if record is None or self.current_resource is None:
            return
        resource = self.current_resource
        if not messagebox.askyesno(
            "Delete record",
            f"Delete this {resource.singular.lower()}? This action cannot be undone.",
            parent=self.root,
        ):
            return
        record_id = record["id"]

        def delete():
            result = get_database()[resource.collection].delete_one(
                {"_id": ObjectId(record_id)}
            )
            if result.deleted_count == 0:
                raise LookupError(f"{resource.singular} was not found.")

        def deleted(_result):
            self.status_var.set(f"{resource.singular} deleted")
            self._load_records()
            self._refresh_counts()

        self._run_background(delete, deleted, f"Deleting {resource.singular.lower()}…")


def main():
    root = tk.Tk()
    HospitalDesktopApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
