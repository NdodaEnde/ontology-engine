"""Object runtime — the read side.

Given an object type's api_name, query / filter / paginate / traverse links via a
uniform surface, driven entirely by the registry (no vertical hardcoded). Every
read runs as the caller's database role (SET LOCAL ROLE), so row-level security
and column-level PII masking are enforced by Postgres, not by the application.
"""
