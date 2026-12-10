from datetime import datetime, timedelta

formats = ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%m/%d/%Y", "%m/%d/%Y %H:%M:%S"]

def parse_date_string(date_string: str):
    """
    Used to convert a date string in various formats to a datetime object
    Args:
        date_string: a string in the format of "%Y-%m-%d %H:%M:%S" or "%Y-%m-%d" or "%m/%d/%Y" or "%m/%d/%Y %H:%M:%S"

    Returns: a datetime object

    """
    parsed_date = None
    for format_code in formats:
        try:
            parsed_date = datetime.strptime(date_string, format_code)
            break  # Stop iterating if a valid datetime object is obtained
        except ValueError:
            pass

    if parsed_date is not None:
        return parsed_date
    else:
        raise ValueError(f'{date_string} was not one of the accepted formats: {formats}')

def relative_to_absolute(days_ago: int) -> datetime:
    now = datetime.now()
    return now - timedelta(days=days_ago)
