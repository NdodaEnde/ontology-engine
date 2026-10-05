"""Name and place vocabularies for the synthetic COIDA tracing data.

Synthetic data is only useful for proving record linkage if its mess looks like
the Fund's mess. Two properties matter more than size:

  * The spread of languages. Claimants come from every South African language
    group plus migrant workers from Mozambique, Lesotho and Zimbabwe, and the
    matching rules must not quietly assume English spelling.
  * The spelling variants are REAL ones (Shabalala/Tshabalala, Dlamini/Dhlamini,
    Govender/Govinder). Random character noise alone would flatter a string
    matcher, because genuine variants differ in patterned ways a typo does not.

Every name here is a common given name or surname. Combinations are random, so
no record describes a real person. Famous surnames are deliberately left out so
a demo never appears to name a public figure.
"""

# Names are drawn within a group, so a record reads like a real person: a
# Zulu surname with Nguni or Christian given names, an Afrikaans surname with
# Afrikaans given names. Christian given names are shared across the African
# groups because many people carry one beside an African name ("Johannes Thabo").
# `weight` is a rough share of the claimant population, not a census figure.
CHRISTIAN_FEMALE = ["Elizabeth", "Maria", "Johanna", "Martha", "Sarah", "Anna",
                    "Elsie", "Grace", "Joyce", "Gladys", "Precious", "Rebecca"]
CHRISTIAN_MALE = ["Johannes", "Petrus", "Jacob", "Samuel", "David", "Joseph",
                  "Simon", "Elias", "Abram", "Moses", "Paulus", "Lucky"]

NAME_GROUPS = {
    "nguni": {
        "weight": 34, "christian": True,
        "surnames": ["Dlamini", "Nkosi", "Khumalo", "Ndlovu", "Mthembu", "Sithole",
                     "Ngcobo", "Mahlangu", "Mabaso", "Zulu", "Radebe", "Shezi",
                     "Buthelezi", "Mkhize", "Gumede", "Ntuli", "Masilela", "Mnisi"],
        "female": ["Nomvula", "Thandiwe", "Nokuthula", "Zanele", "Busisiwe", "Ntombi",
                   "Sibongile", "Nonhlanhla", "Mbali", "Ayanda", "Nosipho", "Phumzile"],
        "male": ["Sipho", "Themba", "Sibusiso", "Bongani", "Mandla", "Vusi", "Jabulani",
                 "Sizwe", "Thulani", "Andile", "Lwazi"],
    },
    "sotho_tswana": {
        "weight": 28, "christian": True,
        "surnames": ["Mokoena", "Tshabalala", "Molefe", "Mohapi", "Motaung", "Letsoalo",
                     "Mofokeng", "Tau", "Sebola", "Mashaba", "Phiri", "Makhubela"],
        "female": ["Lerato", "Palesa", "Mpho", "Refilwe", "Dineo", "Kgomotso",
                   "Tshepiso", "Mpho"],
        "male": ["Thabo", "Mpho", "Tshepo", "Kagiso", "Lebogang", "Tebogo", "Thabang"],
    },
    "tsonga_venda": {
        "weight": 14, "christian": True,
        "surnames": ["Maluleke", "Baloyi", "Mathebula", "Nkuna", "Chauke", "Ngobeni",
                     "Mabunda", "Netshitenzhe"],
        "female": ["Rudzani", "Tsakani", "Hlamalani", "Ntsako", "Mpho"],
        "male": ["Rudzani", "Khathutshelo", "Hlulani", "Tiyani", "Ntsako"],
    },
    "afrikaans": {
        "weight": 8, "christian": False,
        "surnames": ["Van der Merwe", "Botha", "Pretorius", "Coetzee", "Venter", "Nel"],
        "female": ["Ilse", "Marietjie", "Annelie", "Elsie", "Johanna", "Maria"],
        "male": ["Pieter", "Johan", "Hendrik", "Johannes", "Petrus", "Gert"],
    },
    "indian": {
        "weight": 4, "christian": False,
        "surnames": ["Naidoo", "Pillay", "Govender", "Reddy"],
        "female": ["Anita", "Priya", "Kavitha", "Fatima", "Shanthi"],
        "male": ["Ravi", "Sanjay", "Kevin", "Pravin", "Rajesh"],
    },
}

# Migrant workers hold passports. Their names follow their country.
FOREIGN_GROUPS = {
    "Mozambique": {
        "surnames": ["Machava", "Cossa", "Sitoe", "Mondlane", "Nhantumbo"],
        "female": ["Ana", "Maria", "Ilda", "Rosa"],
        "male": ["Fernando", "Armando", "Joaquim", "Manuel", "Alberto"],
    },
    "Lesotho": {
        "surnames": ["Mohapi", "Mofokeng", "Letsie", "Molapo", "Ramakoae"],
        "female": ["Palesa", "Lineo", "Mamello"],
        "male": ["Thabo", "Tumelo", "Lehlohonolo", "Teboho"],
    },
    "Zimbabwe": {
        "surnames": ["Moyo", "Ncube", "Sibanda", "Dube", "Chikore"],
        "female": ["Tendai", "Rutendo", "Nyasha"],
        "male": ["Tendai", "Tafadzwa", "Farai", "Blessing"],
    },
}

SURNAMES = sorted({s for g in NAME_GROUPS.values() for s in g["surnames"]})

# Real spelling variants seen in South African records: aspirated and
# unaspirated forms, 'h' insertions, Sesotho/Setswana vowel endings, and
# anglicised Indian and Afrikaans spellings. Keyed by the canonical form.
SURNAME_VARIANTS = {
    "Tshabalala": ["Shabalala", "Tshabalal"],
    "Dlamini": ["Dhlamini", "Dlamani"],
    "Ngcobo": ["Ncobo", "Ngcobho"],
    "Mokoena": ["Mokwena", "Mokoana"],
    "Mahlangu": ["Mahlango", "Mahalangu"],
    "Nkosi": ["Nkosie", "Inkosi"],
    "Khumalo": ["Kumalo", "Khumallo"],
    "Ndlovu": ["Ndhlovu", "Ndlovo"],
    "Mthembu": ["Mthembo", "Thembu"],
    "Molefe": ["Molefi", "Molefee"],
    "Mohapi": ["Mohaphi"],
    "Sithole": ["Sitole", "Sitholi"],
    "Mabaso": ["Mabasa"],
    "Maluleke": ["Maluleka", "Muleleke"],
    "Baloyi": ["Baloye", "Balloyi"],
    "Mathebula": ["Mathebule", "Matebula"],
    "Nkuna": ["Nkhuna"],
    "Chauke": ["Tshauke", "Chawuke"],
    "Ngobeni": ["Ngobene"],
    "Mabunda": ["Mavunda"],
    "Netshitenzhe": ["Netshitenze", "Netshitendze"],
    "Motaung": ["Motaong"],
    "Letsoalo": ["Letswalo", "Letsuaalo"],
    "Mkhize": ["Mkize"],
    "Masilela": ["Masilella", "Masilala"],
    "Makhubela": ["Makhubele", "Makubela"],
    "Mofokeng": ["Mofokang"],
    "Van der Merwe": ["Vd Merwe", "Van Der Merwe", "Vandermerwe"],
    "Coetzee": ["Coetsee", "Coetze"],
    "Pretorius": ["Pretoruis"],
    "Naidoo": ["Naido", "Naidu"],
    "Pillay": ["Pillai", "Pilay"],
    "Govender": ["Govinder", "Govander"],
    "Reddy": ["Reddi"],
    "Machava": ["Matsava", "Machaba"],
    "Cossa": ["Khosa", "Cosa"],
    "Sitoe": ["Sithoe"],
    "Mondlane": ["Mundlane"],
}

# Short and familiar forms people give at a counter instead of their ID name.
GIVEN_VARIANTS = {
    "Thabo": ["Tabo"],
    "Sipho": ["Siphu"],
    "Themba": ["Temba"],
    "Sibusiso": ["Sbu", "Sibu"],
    "Thandiwe": ["Thandi"],
    "Nokuthula": ["Thuli", "Nokuthul"],
    "Nonhlanhla": ["Nhlanhla"],
    "Mpho": ["Mpo"],
    "Tshepo": ["Tshepho"],
    "Jabulani": ["Jabu"],
    "Johannes": ["Johan", "Jan"],
    "Petrus": ["Piet"],
    "Elizabeth": ["Lizzy", "Elisabeth"],
    "Johanna": ["Hanna"],
    "Busisiwe": ["Busi"],
    "Phumzile": ["Phumi"],
    "Khathutshelo": ["Khathu"],
    "Lebogang": ["Lebo"],
    "Kgomotso": ["Kgomo"],
}

# Industrial towns where injuries happen, and the labour-sending areas many
# workers return to when they cannot work. A beneficiary who went home is the
# classic tracing case: the claim carries the hostel address, the person is in
# the Eastern Cape, Limpopo or across a border.
WORK_TOWNS = [
    ("Rustenburg", "North West"), ("Emalahleni", "Mpumalanga"),
    ("Secunda", "Mpumalanga"), ("Vanderbijlpark", "Gauteng"),
    ("Germiston", "Gauteng"), ("Boksburg", "Gauteng"), ("Pinetown", "KwaZulu-Natal"),
    ("Richards Bay", "KwaZulu-Natal"), ("Gqeberha", "Eastern Cape"),
    ("Polokwane", "Limpopo"), ("Welkom", "Free State"), ("Sasolburg", "Free State"),
]

HOME_AREAS = [
    ("Mthatha", "Eastern Cape"), ("Lusikisiki", "Eastern Cape"),
    ("Flagstaff", "Eastern Cape"), ("Giyani", "Limpopo"),
    ("Thohoyandou", "Limpopo"), ("Nongoma", "KwaZulu-Natal"),
    ("Mahikeng", "North West"), ("QwaQwa", "Free State"),
    ("Maseru", "Lesotho"), ("Xai-Xai", "Mozambique"), ("Bulawayo", "Zimbabwe"),
]

STREETS = [
    "Hostel Block C", "Main Road", "Church Street", "Section 4", "Extension 7",
    "Stand 112", "Mandela Drive", "Station Road", "Village", "Plot 9",
]

BANKS = ["Capitec", "Standard Bank", "FNB", "Absa", "Nedbank", "TymeBank", "Postbank"]

# Clearly fictional employers. A synthetic claim must never appear to accuse a
# real company of an injury.
EMPLOYERS = [
    "Demo Steel Works (Pty) Ltd", "Sample Logistics CC", "Example Foods (Pty) Ltd",
    "Testline Security Services", "Placeholder Packaging (Pty) Ltd",
    "Fictional Timber Mills", "Mock Cleaning Services", "Sample Labour Brokers (Pty) Ltd",
]
