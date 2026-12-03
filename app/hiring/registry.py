"""Every hiring-system connector the console can offer. To add one (SAP SuccessFactors, Oracle, BambooHR, ...),
write app/hiring/<name>.py with a connector class and a SPEC, then add the SPEC here."""

from app.hiring import darwinbox, greythr, keka, practice, workday, zoho_recruit
from app.hiring.base import ConnectorSpec

CONNECTORS: dict[str, ConnectorSpec] = {s.id: s for s in (
    practice.SPEC, keka.SPEC, greythr.SPEC, workday.SPEC, zoho_recruit.SPEC, darwinbox.SPEC,
)}
