"""Run-unique Scheduler names shared by template and operator tooling."""

OFFSETS = {"first": 30, "final": 150, "observe": 360}


def schedule_name(pin, alias):
    pin.validate()
    if alias not in OFFSETS:
        raise ValueError("invalid_schedule")
    return pin.run_id + "-" + alias


def schedule_alias(pin, name):
    for alias in OFFSETS:
        if name == schedule_name(pin, alias):
            return alias
    raise ValueError("foreign_or_invalid_schedule")
