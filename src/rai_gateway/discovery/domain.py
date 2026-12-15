"""Domain constants for discovery / shadow AI (RAI-WP38)."""

from __future__ import annotations

from enum import StrEnum


class DiscoverySource(StrEnum):
    MANUAL = "MANUAL"
    SDK = "SDK"
    NETWORK = "NETWORK"


class DiscoveryItemStatus(StrEnum):
    DISCOVERED = "DISCOVERED"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    LINKED = "LINKED"
    DISMISSED = "DISMISSED"


class DiscoveryFindingType(StrEnum):
    BYPASS_EGRESS = "BYPASS_EGRESS"
    UNREGISTERED_PROVIDER = "UNREGISTERED_PROVIDER"


class DiscoveryFindingStatus(StrEnum):
    OPEN = "OPEN"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    CLOSED = "CLOSED"


# Coverage limits (hard caps for basic discovery scans)
DEFAULT_MAX_INVENTORY = 100
DEFAULT_MAX_FINDINGS_PER_SCAN = 50
ABSOLUTE_MAX_INVENTORY = 500
ABSOLUTE_MAX_FINDINGS_PER_SCAN = 200
