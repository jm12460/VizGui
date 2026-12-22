"""Setup work shared by every interface: the steps of pairing a TV, adding
a share, setting up the server, and so on, with no interface code.

``flow`` defines the step types and a plain driver; each other module holds
the flows and helpers for one area: ``tvpairing`` (TV remote keys),
``airplay``, ``shares`` (network shares), ``phone`` (port, firewall, devices),
``server`` (the background service, other computers' servers, admin codes)
and ``diagnostics``.
"""
from .flow import Ask, Done, Failed, Field, Form, Work, blanks, outcome, run_sync, shown

__all__ = ["Ask", "Done", "Failed", "Field", "Form", "Work", "blanks", "outcome", "run_sync", "shown"]
