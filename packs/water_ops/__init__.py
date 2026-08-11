"""Water / wastewater operations vertical pack — pure declaration + domain
validators/functions.

Knows nothing about migrations, RLS, audit, or the LLM bridge — it plugs into
the core engine unchanged, exactly like the healthcare pack. The defensible
assets live here: the determinand resolver (messy lab export text -> canonical
determinand code) and the discharge-limits table (General Authorisation /
works-licence limits enforced in the write path). Named for the domain, not the
client — built for the ERWAT pilot, reusable by any water utility.
"""
