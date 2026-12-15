"""Static Sealie pen widths from upstream build_normalized_fonts.py."""
PROFILES = {300: ('Light', 23.5), 400: ('Regular', 30.0),
            500: ('Medium', 36.5), 600: ('SemiBold', 43.0), 700: ('Bold', 49.5)}


def profile(weight):
    return PROFILES[weight]
