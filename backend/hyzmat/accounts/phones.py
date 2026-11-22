import phonenumbers
from django.conf import settings


def normalize_phone(value: str) -> str:
    regions = settings.HYZMAT_PHONE_REGIONS
    if not regions:
        raise ValueError("No phone regions configured.")
    try:
        number = phonenumbers.parse(value.strip(), regions[0])
    except phonenumbers.NumberParseException:
        raise ValueError("Invalid phone number.") from None
    if number.extension or not any(
        phonenumbers.is_valid_number_for_region(number, region) for region in regions
    ):
        raise ValueError("Invalid phone number.")
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)
