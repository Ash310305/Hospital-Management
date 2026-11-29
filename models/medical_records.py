from datetime import date, datetime
from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field, field_validator


def format_legacy_immunization_history(value: Any) -> Any:
    if not isinstance(value, list):
        return value
    records = []
    for entry in value:
        if not isinstance(entry, dict):
            records.append(str(entry))
            continue
        details = []
        for key, detail in entry.items():
            if isinstance(detail, datetime):
                detail = detail.date() if detail.time() == datetime.min.time() else detail
            if isinstance(detail, date):
                detail = detail.isoformat()
            details.append(f"{key.replace('_', ' ')}: {detail}")
        records.append(", ".join(details))
    return "; ".join(records)


class BloodGroup(str, Enum):
    A_POS = "A+"
    A_NEG = "A-"
    B_POS = "B+"
    B_NEG = "B-"
    AB_POS = "AB+"
    AB_NEG = "AB-"
    O_POS = "O+"
    O_NEG = "O-"


class PatientClinicalProfile(BaseModel):
    patient_id: str = Field(..., min_length=1, description="ID of the patient")
    blood_group: BloodGroup = Field(..., description="Patient blood group")
    chronic_conditions: str = Field(
        default="",
        description="Chronic medical conditions as plain text, separated by commas",
    )
    height: int = Field(..., gt=0, description="Height in centimeters")
    weight: int = Field(..., gt=0, description="Weight in kilograms")
    immunization_history: str = Field(
        default="",
        description="Immunization history as plain text",
    )

    @field_validator("chronic_conditions", mode="before")
    @classmethod
    def normalize_chronic_conditions(cls, value):
        """Convert legacy array values to a plain-text condition string."""
        if isinstance(value, list):
            return ", ".join(str(condition) for condition in value)
        return value

    @field_validator("immunization_history", mode="before")
    @classmethod
    def normalize_immunization_history(cls, value):
        """Convert legacy immunization arrays to readable plain text."""
        return format_legacy_immunization_history(value)

    def to_mongo_dict(self) -> dict:
        """Convert model to a BSON-compatible dictionary for MongoDB insertion."""
        return {
            "patient_id": self.patient_id,
            "blood_group": self.blood_group.value,
            "chronic_conditions": self.chronic_conditions,
            "height": self.height,
            "weight": self.weight,
            "immunization_history": self.immunization_history,
            "updated_at": datetime.now(),
        }

    @classmethod
    def from_mongo_dict(cls, doc: dict) -> Optional["PatientClinicalProfile"]:
        """Instantiate a PatientClinicalProfile model from a MongoDB document."""
        if not doc:
            return None
        parsed = dict(doc)
        parsed.pop("_id", None)
        parsed.pop("updated_at", None)
        return cls(**parsed)


# Example usage
if __name__ == "__main__":
    sample_profile = PatientClinicalProfile(
        patient_id="pat_101",
        blood_group=BloodGroup.O_POS,
        chronic_conditions="Hypertension, Type 2 Diabetes",
        height=175,
        weight=74,
        immunization_history=(
            "Tetanus, 2024-03-10, Booster; Hepatitis B, 2022-07-15, Dose 3"
        ),
    )

    print("Validated Model:", sample_profile)
    print("MongoDB Payload:", sample_profile.to_mongo_dict())