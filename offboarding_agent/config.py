"""Business constants for offboarding. Change a rule here, in one place."""

import os

COMPANY_DOMAIN = "@example.com"

SYSTEMS = ("entra_id", "teams", "outlook", "sharepoint", "vpn", "github", "admin_portal", "laptop")
ACTIONS = ("disable", "delete", "transfer", "wipe", "retain")

# The company identity must always be disabled: it is the master key to everything else.
IDENTITY_SYSTEM = "entra_id"

# Laptops can only be wiped or kept (for example, kept for a legal hold).
LAPTOP_ACTIONS = frozenset({"wipe", "retain"})

# Steps a human must approve before they run.
IRREVERSIBLE_ACTIONS = frozenset({"delete", "wipe"})  # cannot be undone
DATA_MOVING_ACTIONS = frozenset({"transfer"})  # moves someone's data to another person
PRIVILEGED_SYSTEMS = frozenset({"github", "admin_portal"})  # sensitive, any action needs review

DIRECTORY_BASE_URL = os.environ.get("DIRECTORY_BASE_URL", "https://directory.example.com/v1")
