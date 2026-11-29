from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field, field_validator


class Treatment(BaseModel):
    doctor_id: str = Field(..., min_length=1, description="ID of the doctor")
    patient_id: str = Field(..., min_length=1, description="ID of the patient")
    medicines: str = Field(
        default="",
        description="Prescribed medicines as plain text",
    )
    machines: str = Field(
        default="",
        description="Medical machines or devices as plain text",
    )

    @field_validator("medicines", "machines", mode="before")
    @classmethod
    def normalize_legacy_values(cls, value):
        """Convert legacy arrays to comma-separated plain text."""
        if isinstance(value, list):
            return ", ".join(str(item) for item in value)
        return value

    def to_mongo_dict(self) -> dict:
        """Convert model to a BSON-compatible dictionary for MongoDB insertion."""
        data = self.model_dump()
        data["updated_at"] = datetime.utcnow()
        return data

    @classmethod
    def from_mongo_dict(cls, doc: dict) -> Optional["Treatment"]:
        """Instantiate a Treatment model from a MongoDB document."""
        if not doc:
            return None
        doc = dict(doc)
        doc.pop("_id", None)
        doc.pop("updated_at", None)
        return cls(**doc)


# Example usage
if __name__ == "__main__":
    sample_treatment = Treatment(
        doctor_id="doc_201",
        patient_id="pat_101",
        medicines="Paracetamol 500mg, Azithromycin 250mg",
        machines="Pulse Oximeter, Nebulizer",
    )

    print("Validated Model:", sample_treatment)
    print("MongoDB Payload:", sample_treatment.to_mongo_dict())