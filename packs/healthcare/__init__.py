"""Healthcare vertical pack — pure declaration + domain validators/functions.

Knows nothing about migrations, RLS, audit, or the LLM bridge — it plugs into the
core engine unchanged. The defensible assets (the moat) live here: the NAPPI
resolver, the SA ICD-10 MIT edit rules, SA ID validation, and the POPIA
classification of fields. Swap this folder for a transit pack and the same core
runs.
"""
