from pymongo import ReturnDocument


PERSON_IDENTIFIERS = {
    "patients": ("patient_id", "pt"),
    "doctors": ("doctor_id", "doc"),
}


def next_person_identifier(database, collection_name: str) -> str:
    field, prefix = PERSON_IDENTIFIERS[collection_name]
    database[collection_name].create_index([(field, 1)], unique=True, sparse=True)
    counter = database["counters"].find_one_and_update(
        {"_id": f"{collection_name}_id"},
        {"$inc": {"sequence": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return f"{prefix}-{counter['sequence']:04d}"


def ensure_person_identifiers(database, collection_name: str) -> None:
    field, _prefix = PERSON_IDENTIFIERS[collection_name]
    collection = database[collection_name]
    collection.create_index([(field, 1)], unique=True, sparse=True)
    for document in collection.find({field: {"$exists": False}}):
        identifier = next_person_identifier(database, collection_name)
        collection.update_one(
            {"_id": document["_id"], field: {"$exists": False}},
            {"$set": {field: identifier}},
        )


def validate_person_references(database, document: dict) -> None:
    for collection_name, field in (
        ("patients", "patient_id"),
        ("doctors", "doctor_id"),
    ):
        identifier = document.get(field)
        if identifier is not None and database[collection_name].find_one(
            {field: identifier}
        ) is None:
            raise LookupError(
                f"{field.replace('_', ' ').capitalize()} '{identifier}' not found"
            )
    for identifier in document.get("patient_list", []):
        if database["patients"].find_one({"patient_id": identifier}) is None:
            raise LookupError(f"Patient '{identifier}' not found")
