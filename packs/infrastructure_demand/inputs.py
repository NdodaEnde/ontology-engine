"""The register's inputs, read from the database: one query for the console
page and the publish action, so the working view and a published version are
built from the same rows.

Ordered on purpose: the register sums floats line by line, and a stable
order keeps the published digest stable for unchanged inputs.
"""

PROJECTS = """
SELECT p.id AS project_id, p.project_ref, p.name, p.stage, p.start_date, p.end_date,
       p.ward_code, p.project_type, m.name AS municipality_name
  FROM idm_project p LEFT JOIN idm_local_municipality m ON m.id = p.municipality_id
 ORDER BY p.project_ref
"""

LINES = """
SELECT l.id AS line_id, d.project_ref, d.file_name, l.file_sha256, l.sheet, l.row_number,
       l.item_no, l.section, l.description, l.raw_description, l.unit_raw,
       l.quantity AS line_quantity, l.rate, l.amount, l.flags AS line_flags,
       c.id AS classification_id, c.category_code, c.category_name, c.unit, c.quantity,
       c.attributes, c.confidence, c.method, c.status, c.needs_review, c.flags
  FROM idm_boq_line l
  JOIN idm_boq_document d ON d.id = l.document_id
  LEFT JOIN idm_line_classification c
         ON c.line_id = l.id AND c.taxonomy_version = %s
 WHERE d.doc_status = 'current'
"""
LINES_ORDER = " ORDER BY d.project_ref, l.file_sha256, l.sheet, l.row_number"

ALLOCATIONS = """
SELECT project_ref, financial_year, amount FROM idm_funding_allocation
 ORDER BY project_ref, financial_year, amount
"""


def read_inputs(cur, taxonomy_version):
    """(projects, lines, allocations) as the cursor's role can see them."""
    projects = cur.execute(PROJECTS).fetchall()
    lines = cur.execute(LINES + LINES_ORDER, (taxonomy_version,)).fetchall()
    allocations = cur.execute(ALLOCATIONS).fetchall()
    return projects, lines, allocations
