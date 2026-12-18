"""Curated catalogue of generic medicines commonly sold by community pharmacies in
Addis Ababa, with realistic strengths, forms, sales units and retail prices (ETB per
sales unit, late 2026 levels). `pop` is relative popularity (1 = rare, 10 = a
best-seller). Flags: E essential (WHO/EFDA essential medicines list), C controlled.
Weather sensitivity: d = diarrhoeal, r = respiratory, a = allergy.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Variant:
    strength: str
    form: str
    unit: str  # what is sold at the till
    doses: int  # doses per unit (descriptive pack size)
    price_etb: float
    pop: float
    trade_pack: int = 10  # units per wholesale pack
    shelf_months: int = 36


@dataclass(frozen=True)
class Generic:
    name: str
    category: str
    flags: str
    variants: tuple[Variant, ...]
    brands: tuple[str, ...] = ()

    @property
    def essential(self) -> bool:
        return "E" in self.flags

    @property
    def controlled(self) -> bool:
        return "C" in self.flags

    @property
    def weather(self) -> str:
        for code, name in (("d", "diarrhoeal"), ("r", "respiratory"), ("a", "allergy")):
            if code in self.flags:
                return name
        return "none"


def V(
    strength: str,
    form: str,
    unit: str,
    doses: int,
    price: float,
    pop: float,
    pack: int = 10,
    shelf: int = 36,
) -> Variant:
    return Variant(strength, form, unit, doses, price, pop, pack, shelf)


TAB, CAP, SYR, SUSP, INJ = "tablet", "capsule", "syrup", "suspension", "injection"
STRIP, BOT, VIAL, AMP, TUBE, BOX, SACH = (
    "strip",
    "bottle",
    "vial",
    "ampoule",
    "tube",
    "box",
    "sachet",
)

CATALOG: tuple[Generic, ...] = (
    # --- Antibiotics -------------------------------------------------------------
    Generic(
        "Amoxicillin",
        "antibiotic",
        "E",
        (
            V("250 mg", CAP, STRIP, 10, 35, 6),
            V("500 mg", CAP, STRIP, 10, 55, 9),
            V("125 mg/5 ml", SUSP, BOT, 100, 75, 6, 12, 24),
            V("250 mg/5 ml", SUSP, BOT, 100, 95, 5, 12, 24),
        ),
        ("Amoxil",),
    ),
    Generic(
        "Amoxicillin + Clavulanic acid",
        "antibiotic",
        "E",
        (
            V("625 mg", TAB, STRIP, 7, 260, 5, 10),
            V("1 g", TAB, STRIP, 7, 340, 3, 10),
            V("228 mg/5 ml", SUSP, BOT, 70, 290, 3, 10, 24),
        ),
        ("Augmentin",),
    ),
    Generic(
        "Ampicillin",
        "antibiotic",
        "E",
        (V("500 mg", CAP, STRIP, 10, 45, 2), V("500 mg", INJ, VIAL, 1, 30, 2, 50)),
    ),
    Generic(
        "Cloxacillin",
        "antibiotic",
        "E",
        (V("500 mg", CAP, STRIP, 10, 60, 3), V("250 mg/5 ml", SUSP, BOT, 100, 85, 2, 12, 24)),
    ),
    Generic(
        "Ciprofloxacin",
        "antibiotic",
        "Ed",
        (
            V("250 mg", TAB, STRIP, 10, 45, 4),
            V("500 mg", TAB, STRIP, 10, 70, 8),
            V("0.3%", "eye drops", BOT, 1, 85, 3, 10, 24),
        ),
        ("Ciprobid",),
    ),
    Generic("Norfloxacin", "antibiotic", "", (V("400 mg", TAB, STRIP, 10, 60, 3),)),
    Generic(
        "Azithromycin",
        "antibiotic",
        "E",
        (
            V("250 mg", TAB, STRIP, 6, 110, 4),
            V("500 mg", TAB, STRIP, 3, 120, 7),
            V("200 mg/5 ml", SUSP, BOT, 15, 160, 4, 10, 24),
        ),
        ("Zithromax",),
    ),
    Generic(
        "Erythromycin",
        "antibiotic",
        "E",
        (V("250 mg", TAB, STRIP, 10, 70, 2), V("125 mg/5 ml", SUSP, BOT, 100, 95, 2, 12, 24)),
    ),
    Generic("Clarithromycin", "antibiotic", "", (V("500 mg", TAB, STRIP, 10, 260, 2),)),
    Generic("Doxycycline", "antibiotic", "E", (V("100 mg", CAP, STRIP, 10, 40, 6),)),
    Generic(
        "Tetracycline",
        "antibiotic",
        "E",
        (V("250 mg", CAP, STRIP, 10, 30, 2), V("1%", "eye ointment", TUBE, 1, 35, 3, 20)),
    ),
    Generic(
        "Metronidazole",
        "antibiotic",
        "Ed",
        (
            V("250 mg", TAB, STRIP, 10, 25, 7),
            V("500 mg", TAB, STRIP, 10, 35, 6),
            V("200 mg/5 ml", SUSP, BOT, 100, 70, 4, 12, 24),
            V("500 mg/100 ml", INJ, BOT, 1, 85, 2, 20, 24),
        ),
        ("Flagyl",),
    ),
    Generic("Tinidazole", "antibiotic", "d", (V("500 mg", TAB, STRIP, 4, 40, 4),)),
    Generic(
        "Cotrimoxazole",
        "antibiotic",
        "E",
        (
            V("480 mg", TAB, STRIP, 10, 25, 5),
            V("960 mg", TAB, STRIP, 10, 40, 4),
            V("240 mg/5 ml", SUSP, BOT, 100, 60, 4, 12, 24),
        ),
        ("Bactrim",),
    ),
    Generic("Nitrofurantoin", "antibiotic", "E", (V("100 mg", TAB, STRIP, 10, 55, 3),)),
    Generic(
        "Cefalexin",
        "antibiotic",
        "E",
        (
            V("250 mg", CAP, STRIP, 10, 60, 3),
            V("500 mg", CAP, STRIP, 10, 90, 4),
            V("125 mg/5 ml", SUSP, BOT, 100, 110, 3, 12, 24),
        ),
    ),
    Generic("Cefuroxime", "antibiotic", "", (V("500 mg", TAB, STRIP, 10, 320, 3),)),
    Generic(
        "Ceftriaxone",
        "antibiotic",
        "E",
        (V("1 g", INJ, VIAL, 1, 95, 6, 50, 24), V("500 mg", INJ, VIAL, 1, 75, 3, 50, 24)),
    ),
    Generic(
        "Cefixime",
        "antibiotic",
        "",
        (V("200 mg", TAB, STRIP, 10, 210, 3), V("100 mg/5 ml", SUSP, BOT, 60, 190, 2, 10, 24)),
    ),
    Generic(
        "Gentamicin",
        "antibiotic",
        "E",
        (
            V("80 mg/2 ml", INJ, AMP, 1, 20, 3, 100, 36),
            V("0.3%", "eye drops", BOT, 1, 60, 3, 10, 24),
        ),
    ),
    Generic(
        "Benzathine benzylpenicillin", "antibiotic", "E", (V("2.4 MIU", INJ, VIAL, 1, 70, 2, 50),)
    ),
    Generic("Procaine penicillin", "antibiotic", "E", (V("4 MIU", INJ, VIAL, 1, 45, 2, 50),)),
    Generic(
        "Chloramphenicol",
        "antibiotic",
        "E",
        (
            V("0.5%", "eye drops", BOT, 1, 40, 4, 10, 24),
            V("1%", "eye ointment", TUBE, 1, 45, 2, 20),
        ),
    ),
    # --- Antimalarials, anthelmintics, antiprotozoals -----------------------------
    Generic(
        "Artemether + Lumefantrine",
        "antimalarial",
        "E",
        (
            V("20/120 mg", TAB, BOX, 24, 180, 5, 10, 24),
            V("20/120 mg dispersible", TAB, BOX, 6, 90, 3, 10, 24),
        ),
        ("Coartem",),
    ),
    Generic(
        "Chloroquine",
        "antimalarial",
        "E",
        (V("250 mg", TAB, STRIP, 10, 30, 2), V("50 mg/5 ml", SYR, BOT, 60, 55, 1, 12, 24)),
    ),
    Generic("Primaquine", "antimalarial", "E", (V("7.5 mg", TAB, STRIP, 10, 35, 1),)),
    Generic(
        "Quinine",
        "antimalarial",
        "E",
        (V("300 mg", TAB, STRIP, 10, 70, 1), V("600 mg/2 ml", INJ, AMP, 1, 45, 1, 50)),
    ),
    Generic("Artesunate", "antimalarial", "E", (V("60 mg", INJ, VIAL, 1, 210, 1, 20, 24),)),
    Generic(
        "Albendazole",
        "anthelmintic",
        "E",
        (V("400 mg", TAB, STRIP, 1, 15, 7, 100), V("200 mg/5 ml", SUSP, BOT, 10, 35, 4, 24, 24)),
    ),
    Generic(
        "Mebendazole",
        "anthelmintic",
        "E",
        (V("100 mg", TAB, STRIP, 6, 20, 4, 50), V("500 mg", TAB, STRIP, 1, 18, 4, 100)),
    ),
    Generic("Praziquantel", "anthelmintic", "E", (V("600 mg", TAB, STRIP, 4, 75, 2),)),
    Generic("Ivermectin", "anthelmintic", "E", (V("6 mg", TAB, STRIP, 4, 50, 2),)),
    Generic("Diloxanide furoate", "antiprotozoal", "d", (V("500 mg", TAB, STRIP, 10, 60, 2),)),
    Generic("Secnidazole", "antiprotozoal", "d", (V("1 g", TAB, STRIP, 2, 55, 3),)),
    # --- Analgesics, anti-inflammatories -----------------------------------------
    Generic(
        "Paracetamol",
        "analgesic",
        "E",
        (
            V("500 mg", TAB, STRIP, 10, 20, 10, 20),
            V("120 mg/5 ml", SYR, BOT, 100, 55, 7, 12, 24),
            V("250 mg/5 ml", SYR, BOT, 100, 70, 4, 12, 24),
            V("125 mg", "suppository", STRIP, 5, 45, 2, 20, 24),
            V("1 g/100 ml", INJ, BOT, 1, 95, 1, 20, 24),
        ),
        ("Panadol",),
    ),
    Generic(
        "Ibuprofen",
        "analgesic",
        "E",
        (
            V("200 mg", TAB, STRIP, 10, 25, 6),
            V("400 mg", TAB, STRIP, 10, 35, 9),
            V("100 mg/5 ml", SUSP, BOT, 100, 80, 5, 12, 24),
        ),
        ("Brufen",),
    ),
    Generic(
        "Diclofenac",
        "analgesic",
        "",
        (
            V("50 mg", TAB, STRIP, 10, 25, 8),
            V("75 mg/3 ml", INJ, AMP, 1, 15, 5, 100),
            V("1%", "gel", TUBE, 1, 90, 5, 20),
        ),
        ("Voltaren",),
    ),
    Generic(
        "Aspirin",
        "analgesic",
        "E",
        (V("300 mg", TAB, STRIP, 10, 15, 3), V("81 mg", TAB, STRIP, 10, 20, 5, 20)),
    ),
    Generic("Piroxicam", "analgesic", "", (V("20 mg", CAP, STRIP, 10, 30, 3),)),
    Generic("Naproxen", "analgesic", "", (V("500 mg", TAB, STRIP, 10, 55, 3),)),
    Generic("Indomethacin", "analgesic", "", (V("25 mg", CAP, STRIP, 10, 25, 2),)),
    Generic("Mefenamic acid", "analgesic", "", (V("500 mg", TAB, STRIP, 10, 35, 4),)),
    Generic(
        "Tramadol",
        "analgesic",
        "C",
        (V("50 mg", CAP, STRIP, 10, 45, 3), V("100 mg/2 ml", INJ, AMP, 1, 25, 1, 50)),
    ),
    Generic("Paracetamol + Codeine", "analgesic", "C", (V("500/8 mg", TAB, STRIP, 10, 60, 2),)),
    Generic("Pethidine", "analgesic", "EC", (V("100 mg/2 ml", INJ, AMP, 1, 60, 1, 25),)),
    Generic(
        "Hyoscine butylbromide",
        "gastrointestinal",
        "E",
        (V("10 mg", TAB, STRIP, 10, 40, 5), V("20 mg/ml", INJ, AMP, 1, 20, 2, 50)),
    ),
    # --- Cardiovascular ----------------------------------------------------------
    Generic(
        "Amlodipine",
        "antihypertensive",
        "E",
        (V("5 mg", TAB, STRIP, 10, 40, 8, 20), V("10 mg", TAB, STRIP, 10, 55, 6, 20)),
    ),
    Generic("Nifedipine", "antihypertensive", "E", (V("20 mg retard", TAB, STRIP, 10, 35, 5, 20),)),
    Generic(
        "Enalapril",
        "antihypertensive",
        "E",
        (V("5 mg", TAB, STRIP, 10, 30, 5, 20), V("10 mg", TAB, STRIP, 10, 40, 5, 20)),
    ),
    Generic(
        "Lisinopril",
        "antihypertensive",
        "E",
        (V("10 mg", TAB, STRIP, 10, 45, 4, 20), V("20 mg", TAB, STRIP, 10, 60, 3, 20)),
    ),
    Generic(
        "Losartan",
        "antihypertensive",
        "E",
        (V("50 mg", TAB, STRIP, 10, 60, 6, 20), V("100 mg", TAB, STRIP, 10, 85, 3, 20)),
    ),
    Generic(
        "Hydrochlorothiazide", "antihypertensive", "E", (V("25 mg", TAB, STRIP, 10, 20, 6, 20),)
    ),
    Generic(
        "Furosemide",
        "cardiovascular",
        "E",
        (V("40 mg", TAB, STRIP, 10, 20, 5, 20), V("20 mg/2 ml", INJ, AMP, 1, 15, 2, 50)),
    ),
    Generic("Spironolactone", "cardiovascular", "E", (V("25 mg", TAB, STRIP, 10, 50, 3, 20),)),
    Generic(
        "Atenolol",
        "antihypertensive",
        "E",
        (V("50 mg", TAB, STRIP, 10, 25, 5, 20), V("100 mg", TAB, STRIP, 10, 35, 2, 20)),
    ),
    Generic("Propranolol", "cardiovascular", "E", (V("40 mg", TAB, STRIP, 10, 25, 3, 20),)),
    Generic(
        "Carvedilol",
        "cardiovascular",
        "E",
        (V("6.25 mg", TAB, STRIP, 10, 55, 3, 20), V("25 mg", TAB, STRIP, 10, 80, 2, 20)),
    ),
    Generic("Methyldopa", "antihypertensive", "E", (V("250 mg", TAB, STRIP, 10, 40, 4, 20),)),
    Generic(
        "Atorvastatin",
        "cardiovascular",
        "E",
        (V("20 mg", TAB, STRIP, 10, 70, 6, 20), V("40 mg", TAB, STRIP, 10, 95, 3, 20)),
    ),
    Generic("Simvastatin", "cardiovascular", "E", (V("20 mg", TAB, STRIP, 10, 45, 3, 20),)),
    Generic("Digoxin", "cardiovascular", "E", (V("0.25 mg", TAB, STRIP, 10, 30, 2, 20),)),
    Generic("Warfarin", "cardiovascular", "E", (V("5 mg", TAB, STRIP, 10, 45, 2, 20),)),
    Generic("Clopidogrel", "cardiovascular", "E", (V("75 mg", TAB, STRIP, 10, 80, 3, 20),)),
    Generic(
        "Isosorbide dinitrate", "cardiovascular", "E", (V("10 mg", TAB, STRIP, 10, 30, 2, 20),)
    ),
    # --- Diabetes ---------------------------------------------------------------
    Generic(
        "Metformin",
        "antidiabetic",
        "E",
        (
            V("500 mg", TAB, STRIP, 10, 35, 9, 20),
            V("850 mg", TAB, STRIP, 10, 45, 6, 20),
            V("1 g", TAB, STRIP, 10, 55, 4, 20),
        ),
    ),
    Generic("Glibenclamide", "antidiabetic", "E", (V("5 mg", TAB, STRIP, 10, 20, 6, 20),)),
    Generic(
        "Gliclazide",
        "antidiabetic",
        "E",
        (V("80 mg", TAB, STRIP, 10, 45, 4, 20), V("60 mg MR", TAB, STRIP, 10, 85, 3, 20)),
    ),
    Generic("Glimepiride", "antidiabetic", "", (V("2 mg", TAB, STRIP, 10, 55, 4, 20),)),
    Generic(
        "Insulin NPH (isophane)",
        "antidiabetic",
        "E",
        (V("100 IU/ml 10 ml", INJ, VIAL, 1, 760, 5, 10, 24),),
    ),
    Generic(
        "Insulin regular (soluble)",
        "antidiabetic",
        "E",
        (V("100 IU/ml 10 ml", INJ, VIAL, 1, 760, 3, 10, 24),),
    ),
    Generic(
        "Insulin premixed 70/30",
        "antidiabetic",
        "E",
        (
            V("100 IU/ml 10 ml", INJ, VIAL, 1, 820, 4, 10, 24),
            V("100 IU/ml 3 ml pen", INJ, BOX, 5, 2400, 2, 5, 24),
        ),
    ),
    Generic("Sitagliptin", "antidiabetic", "", (V("100 mg", TAB, STRIP, 10, 420, 1, 10),)),
    # --- Respiratory, cough and cold ---------------------------------------------
    Generic(
        "Salbutamol",
        "respiratory",
        "Er",
        (
            V("100 mcg/dose", "inhaler", "inhaler", 200, 220, 6, 10, 24),
            V("4 mg", TAB, STRIP, 10, 20, 4, 20),
            V("2 mg/5 ml", SYR, BOT, 100, 50, 5, 12, 24),
            V("5 mg/ml", "nebuliser solution", BOT, 20, 130, 2, 10, 24),
        ),
        ("Ventolin",),
    ),
    Generic(
        "Beclometasone",
        "respiratory",
        "E",
        (V("100 mcg/dose", "inhaler", "inhaler", 200, 480, 2, 10, 24),),
    ),
    Generic(
        "Budesonide + Formoterol",
        "respiratory",
        "",
        (V("160/4.5 mcg", "inhaler", "inhaler", 120, 1350, 1, 5, 24),),
    ),
    Generic(
        "Aminophylline",
        "respiratory",
        "E",
        (V("100 mg", TAB, STRIP, 10, 20, 2, 20), V("250 mg/10 ml", INJ, AMP, 1, 30, 1, 50)),
    ),
    Generic("Theophylline", "respiratory", "", (V("200 mg SR", TAB, STRIP, 10, 35, 2, 20),)),
    Generic(
        "Montelukast",
        "respiratory",
        "a",
        (V("10 mg", TAB, STRIP, 10, 120, 3), V("4 mg chewable", TAB, STRIP, 10, 95, 2)),
    ),
    Generic(
        "Dextromethorphan", "cough_cold", "r", (V("15 mg/5 ml", SYR, BOT, 100, 90, 6, 12, 24),)
    ),
    Generic("Guaifenesin", "cough_cold", "r", (V("100 mg/5 ml", SYR, BOT, 100, 75, 6, 12, 24),)),
    Generic(
        "Bromhexine",
        "cough_cold",
        "r",
        (V("4 mg/5 ml", SYR, BOT, 100, 70, 5, 12, 24), V("8 mg", TAB, STRIP, 10, 25, 3, 20)),
    ),
    Generic(
        "Ambroxol",
        "cough_cold",
        "r",
        (V("15 mg/5 ml", SYR, BOT, 100, 85, 5, 12, 24), V("30 mg", TAB, STRIP, 10, 30, 3, 20)),
    ),
    Generic(
        "Diphenhydramine compound",
        "cough_cold",
        "r",
        (V("12.5 mg/5 ml", SYR, BOT, 100, 65, 6, 12, 24),),
    ),
    Generic(
        "Codeine linctus", "cough_cold", "Cr", (V("15 mg/5 ml", SYR, BOT, 100, 120, 2, 12, 24),)
    ),
    Generic(
        "Paracetamol + Pseudoephedrine + Chlorphenamine",
        "cough_cold",
        "r",
        (
            V("500/30/2 mg", TAB, STRIP, 10, 40, 8, 20),
            V("syrup", SYR, BOT, 100, 95, 5, 12, 24),
        ),
        ("Coldcap",),
    ),
    Generic(
        "Xylometazoline",
        "cough_cold",
        "r",
        (
            V("0.1%", "nasal drops", BOT, 1, 85, 4, 10, 24),
            V("0.05%", "paediatric nasal drops", BOT, 1, 80, 2, 10, 24),
        ),
    ),
    Generic(
        "Sodium chloride nasal",
        "cough_cold",
        "r",
        (V("0.9%", "nasal drops", BOT, 1, 45, 3, 10, 24),),
    ),
    Generic(
        "Zinc + Vitamin C lozenges",
        "cough_cold",
        "r",
        (V("lozenge", "lozenge", STRIP, 10, 35, 3, 20),),
    ),
    # --- Allergy -----------------------------------------------------------------
    Generic(
        "Cetirizine",
        "antihistamine",
        "a",
        (V("10 mg", TAB, STRIP, 10, 25, 8, 20), V("5 mg/5 ml", SYR, BOT, 60, 60, 4, 12, 24)),
    ),
    Generic(
        "Loratadine",
        "antihistamine",
        "Ea",
        (V("10 mg", TAB, STRIP, 10, 30, 6, 20), V("5 mg/5 ml", SYR, BOT, 60, 70, 3, 12, 24)),
    ),
    Generic(
        "Chlorphenamine",
        "antihistamine",
        "Ea",
        (V("4 mg", TAB, STRIP, 10, 10, 6, 50), V("2 mg/5 ml", SYR, BOT, 100, 40, 3, 12, 24)),
    ),
    Generic(
        "Fexofenadine",
        "antihistamine",
        "a",
        (V("120 mg", TAB, STRIP, 10, 120, 3), V("180 mg", TAB, STRIP, 10, 150, 2)),
    ),
    Generic("Desloratadine", "antihistamine", "a", (V("5 mg", TAB, STRIP, 10, 90, 3),)),
    Generic(
        "Promethazine",
        "antihistamine",
        "Ea",
        (V("25 mg", TAB, STRIP, 10, 20, 3, 20), V("5 mg/5 ml", SYR, BOT, 100, 50, 2, 12, 24)),
    ),
    Generic("Olopatadine", "ophthalmic", "a", (V("0.1%", "eye drops", BOT, 1, 260, 2, 10, 24),)),
    Generic(
        "Ketotifen",
        "ophthalmic",
        "a",
        (V("0.025%", "eye drops", BOT, 1, 190, 2, 10, 24), V("1 mg", TAB, STRIP, 10, 45, 2)),
    ),
    Generic(
        "Hydrocortisone",
        "dermatology",
        "Ea",
        (V("1%", "cream", TUBE, 1, 60, 5, 20), V("100 mg", INJ, VIAL, 1, 65, 2, 20)),
    ),
    Generic(
        "Prednisolone",
        "hormone",
        "E",
        (V("5 mg", TAB, STRIP, 10, 20, 5, 20), V("1%", "eye drops", BOT, 1, 120, 2, 10, 24)),
    ),
    Generic(
        "Dexamethasone",
        "hormone",
        "E",
        (V("0.5 mg", TAB, STRIP, 10, 10, 4, 50), V("4 mg/ml", INJ, AMP, 1, 15, 4, 100)),
    ),
    Generic(
        "Adrenaline (epinephrine)", "emergency", "E", (V("1 mg/ml", INJ, AMP, 1, 30, 2, 50, 24),)
    ),
    # --- Gastrointestinal ----------------------------------------------------------
    Generic(
        "Oral rehydration salts",
        "gastrointestinal",
        "Ed",
        (
            V("low osmolarity 20.5 g", "powder", SACH, 1, 15, 8, 50),
            V("orange flavour", "powder", SACH, 1, 20, 4, 50),
        ),
        ("ORS",),
    ),
    Generic(
        "Zinc sulfate",
        "gastrointestinal",
        "Ed",
        (
            V("20 mg dispersible", TAB, STRIP, 10, 40, 7, 20),
            V("20 mg/5 ml", SYR, BOT, 100, 75, 3, 12, 24),
        ),
    ),
    Generic(
        "ORS + Zinc co-pack",
        "gastrointestinal",
        "Ed",
        (V("2 ORS + 10 zinc", "co-pack", BOX, 1, 75, 4, 20, 24),),
    ),
    Generic("Loperamide", "gastrointestinal", "d", (V("2 mg", CAP, STRIP, 6, 25, 6, 20),)),
    Generic(
        "Bismuth subsalicylate", "gastrointestinal", "d", (V("262 mg", TAB, STRIP, 10, 60, 2),)
    ),
    Generic(
        "Omeprazole",
        "gastrointestinal",
        "E",
        (V("20 mg", CAP, STRIP, 10, 40, 9, 20), V("40 mg", INJ, VIAL, 1, 120, 2, 20, 24)),
    ),
    Generic("Esomeprazole", "gastrointestinal", "", (V("40 mg", TAB, STRIP, 7, 120, 4, 10),)),
    Generic("Pantoprazole", "gastrointestinal", "", (V("40 mg", TAB, STRIP, 10, 90, 4, 10),)),
    Generic("Lansoprazole", "gastrointestinal", "", (V("30 mg", CAP, STRIP, 10, 70, 3, 10),)),
    Generic("Ranitidine", "gastrointestinal", "", (V("150 mg", TAB, STRIP, 10, 30, 2, 20),)),
    Generic("Famotidine", "gastrointestinal", "", (V("40 mg", TAB, STRIP, 10, 45, 3, 20),)),
    Generic(
        "Aluminium hydroxide + Magnesium hydroxide",
        "gastrointestinal",
        "E",
        (
            V("chewable", TAB, STRIP, 10, 20, 7, 20),
            V("suspension", SUSP, BOT, 200, 80, 6, 12, 24),
        ),
        ("Gelusil",),
    ),
    Generic(
        "Sodium alginate + bicarbonate",
        "gastrointestinal",
        "",
        (V("suspension", SUSP, BOT, 200, 220, 3, 12, 24),),
        ("Gaviscon",),
    ),
    Generic(
        "H. pylori kit (omeprazole/amoxicillin/clarithromycin)",
        "gastrointestinal",
        "",
        (V("7-day kit", "kit", BOX, 1, 650, 2, 5, 24),),
    ),
    Generic(
        "Metoclopramide",
        "gastrointestinal",
        "E",
        (V("10 mg", TAB, STRIP, 10, 20, 5, 20), V("10 mg/2 ml", INJ, AMP, 1, 12, 3, 100)),
    ),
    Generic("Domperidone", "gastrointestinal", "", (V("10 mg", TAB, STRIP, 10, 35, 4, 20),)),
    Generic(
        "Ondansetron",
        "gastrointestinal",
        "E",
        (V("4 mg", TAB, STRIP, 10, 90, 3), V("4 mg/2 ml", INJ, AMP, 1, 30, 2, 50)),
    ),
    Generic("Bisacodyl", "gastrointestinal", "E", (V("5 mg", TAB, STRIP, 10, 20, 4, 20),)),
    Generic(
        "Lactulose", "gastrointestinal", "E", (V("3.3 g/5 ml", SYR, BOT, 200, 240, 2, 12, 24),)
    ),
    Generic(
        "Simethicone",
        "gastrointestinal",
        "",
        (V("40 mg/ml drops", "oral drops", BOT, 1, 120, 3, 10, 24),),
    ),
    Generic(
        "Probiotic (Lactobacillus)",
        "gastrointestinal",
        "d",
        (V("capsule", CAP, STRIP, 10, 110, 2, 10, 18),),
    ),
    # --- Vitamins, minerals, nutrition --------------------------------------------
    Generic(
        "Ferrous sulfate + Folic acid",
        "vitamins_nutrition",
        "E",
        (V("200/0.4 mg", TAB, STRIP, 10, 15, 6, 50),),
    ),
    Generic("Folic acid", "vitamins_nutrition", "E", (V("5 mg", TAB, STRIP, 10, 10, 5, 50),)),
    Generic(
        "Ferrous fumarate syrup",
        "vitamins_nutrition",
        "E",
        (V("140 mg/5 ml", SYR, BOT, 100, 70, 3, 12, 24),),
    ),
    Generic(
        "Vitamin B complex",
        "vitamins_nutrition",
        "",
        (V("tablet", TAB, STRIP, 10, 15, 6, 50), V("2 ml", INJ, AMP, 1, 15, 2, 100)),
    ),
    Generic(
        "Vitamin C (ascorbic acid)",
        "vitamins_nutrition",
        "r",
        (
            V("500 mg", TAB, STRIP, 10, 25, 7, 20),
            V("1 g effervescent", TAB, "tube", 20, 140, 4, 10, 24),
        ),
    ),
    Generic(
        "Multivitamin",
        "vitamins_nutrition",
        "",
        (V("tablet", TAB, STRIP, 10, 40, 6, 20), V("syrup", SYR, BOT, 200, 130, 5, 12, 24)),
    ),
    Generic(
        "Multivitamin + minerals (prenatal)",
        "vitamins_nutrition",
        "",
        (V("tablet", TAB, BOX, 30, 260, 3, 10, 24),),
    ),
    Generic(
        "Calcium + Vitamin D3",
        "vitamins_nutrition",
        "",
        (V("600 mg/400 IU", TAB, BOX, 30, 210, 4, 10, 24),),
    ),
    Generic(
        "Vitamin D3",
        "vitamins_nutrition",
        "",
        (V("1000 IU", CAP, STRIP, 10, 60, 3, 20), V("50,000 IU", CAP, STRIP, 4, 120, 2, 10)),
    ),
    Generic("Vitamin A", "vitamins_nutrition", "E", (V("200,000 IU", CAP, STRIP, 10, 40, 1, 20),)),
    Generic("Pyridoxine", "vitamins_nutrition", "E", (V("50 mg", TAB, STRIP, 10, 15, 2, 50),)),
    Generic("Thiamine", "vitamins_nutrition", "E", (V("100 mg", TAB, STRIP, 10, 15, 2, 50),)),
    Generic(
        "Omega-3 fish oil", "vitamins_nutrition", "", (V("1000 mg", CAP, BOX, 30, 320, 2, 10, 24),)
    ),
    Generic("Zinc supplement", "vitamins_nutrition", "", (V("50 mg", TAB, STRIP, 10, 45, 2, 20),)),
    # --- Contraceptives, women's health -------------------------------------------
    Generic(
        "Levonorgestrel + Ethinylestradiol",
        "contraceptive",
        "E",
        (V("0.15/0.03 mg", TAB, "cycle", 28, 45, 6, 50),),
        ("Microgynon",),
    ),
    Generic(
        "Levonorgestrel emergency",
        "contraceptive",
        "E",
        (V("1.5 mg", TAB, STRIP, 1, 80, 6, 20),),
        ("Postinor",),
    ),
    Generic(
        "Medroxyprogesterone acetate",
        "contraceptive",
        "E",
        (V("150 mg/ml", INJ, VIAL, 1, 60, 5, 50),),
        ("Depo-Provera",),
    ),
    Generic("Norethisterone", "hormone", "", (V("5 mg", TAB, STRIP, 10, 60, 3, 20),)),
    Generic("Clomifene", "hormone", "", (V("50 mg", TAB, STRIP, 10, 180, 1, 10),)),
    Generic("Misoprostol", "hormone", "E", (V("200 mcg", TAB, STRIP, 4, 80, 2, 20),)),
    Generic("Oxytocin", "hormone", "E", (V("10 IU/ml", INJ, AMP, 1, 25, 1, 50, 24),)),
    Generic(
        "Clotrimazole vaginal",
        "antifungal",
        "E",
        (
            V("500 mg pessary", "pessary", BOX, 1, 70, 4, 20),
            V("200 mg pessary", "pessary", BOX, 3, 85, 2, 20),
        ),
    ),
    Generic(
        "Metronidazole vaginal",
        "antibiotic",
        "",
        (V("500 mg pessary", "pessary", BOX, 10, 120, 2, 10),),
    ),
    Generic(
        "Condoms (male)", "contraceptive", "", (V("pack of 3", "condom", BOX, 3, 30, 7, 50, 60),)
    ),
    Generic(
        "Pregnancy test strip",
        "diagnostics",
        "",
        (V("hCG strip", "test strip", "test", 1, 30, 6, 50, 24),),
    ),
    # --- Antifungals, dermatology -------------------------------------------------
    Generic(
        "Fluconazole",
        "antifungal",
        "E",
        (V("150 mg", CAP, STRIP, 1, 25, 6, 50), V("50 mg", CAP, STRIP, 7, 60, 2, 20)),
    ),
    Generic("Griseofulvin", "antifungal", "E", (V("500 mg", TAB, STRIP, 10, 70, 3, 20),)),
    Generic(
        "Ketoconazole",
        "antifungal",
        "",
        (
            V("200 mg", TAB, STRIP, 10, 60, 2, 20),
            V("2%", "shampoo", BOT, 1, 180, 3, 10, 24),
            V("2%", "cream", TUBE, 1, 75, 3, 20),
        ),
    ),
    Generic("Clotrimazole", "antifungal", "E", (V("1%", "cream", TUBE, 1, 45, 7, 20),)),
    Generic(
        "Miconazole",
        "antifungal",
        "E",
        (V("2%", "cream", TUBE, 1, 55, 5, 20), V("2%", "oral gel", TUBE, 1, 90, 2, 20)),
    ),
    Generic(
        "Nystatin",
        "antifungal",
        "E",
        (
            V("100,000 IU/ml", "oral drops", BOT, 1, 85, 4, 10, 24),
            V("500,000 IU", TAB, STRIP, 10, 70, 2, 20),
        ),
    ),
    Generic(
        "Terbinafine",
        "antifungal",
        "",
        (V("1%", "cream", TUBE, 1, 110, 3, 20), V("250 mg", TAB, STRIP, 14, 280, 1, 10)),
    ),
    Generic(
        "Whitfield's ointment",
        "dermatology",
        "E",
        (V("benzoic/salicylic", "ointment", "jar", 1, 40, 4, 20),),
    ),
    Generic(
        "Betamethasone",
        "dermatology",
        "E",
        (
            V("0.1%", "cream", TUBE, 1, 55, 5, 20),
            V("0.1% + gentamicin", "cream", TUBE, 1, 80, 4, 20),
        ),
    ),
    Generic("Clobetasol", "dermatology", "", (V("0.05%", "cream", TUBE, 1, 85, 3, 20),)),
    Generic("Mupirocin", "dermatology", "", (V("2%", "ointment", TUBE, 1, 180, 3, 20),)),
    Generic("Fusidic acid", "dermatology", "", (V("2%", "cream", TUBE, 1, 150, 3, 20),)),
    Generic("Silver sulfadiazine", "dermatology", "E", (V("1%", "cream", "jar", 1, 120, 3, 20),)),
    Generic(
        "Permethrin",
        "dermatology",
        "E",
        (V("5%", "cream", TUBE, 1, 95, 3, 20), V("1%", "lotion", BOT, 1, 110, 2, 10, 24)),
    ),
    Generic("Benzyl benzoate", "dermatology", "E", (V("25%", "lotion", BOT, 1, 60, 3, 12, 24),)),
    Generic("Calamine", "dermatology", "a", (V("lotion", "lotion", BOT, 1, 65, 4, 12, 24),)),
    Generic("Zinc oxide", "dermatology", "", (V("15%", "ointment", TUBE, 1, 45, 3, 20),)),
    Generic(
        "Petroleum jelly", "dermatology", "", (V("100 g", "ointment", "jar", 1, 55, 5, 24, 60),)
    ),
    Generic("Benzoyl peroxide", "dermatology", "", (V("5%", "gel", TUBE, 1, 140, 3, 20),)),
    Generic("Tretinoin", "dermatology", "", (V("0.025%", "cream", TUBE, 1, 160, 2, 20),)),
    Generic(
        "Acyclovir",
        "antiviral",
        "E",
        (
            V("400 mg", TAB, STRIP, 10, 70, 3, 20),
            V("5%", "cream", TUBE, 1, 80, 4, 20),
            V("800 mg", TAB, STRIP, 10, 120, 2, 10),
        ),
    ),
    Generic("Povidone-iodine", "antiseptic", "E", (V("10%", "solution", BOT, 1, 85, 5, 12, 36),)),
    Generic(
        "Chlorhexidine",
        "antiseptic",
        "E",
        (
            V("4%", "solution", BOT, 1, 110, 3, 12, 36),
            V("0.2%", "mouthwash", BOT, 1, 130, 3, 12, 24),
        ),
    ),
    Generic("Hydrogen peroxide", "antiseptic", "", (V("6%", "solution", BOT, 1, 40, 3, 12, 24),)),
    Generic("Methylated spirit", "antiseptic", "", (V("70%", "solution", BOT, 1, 60, 5, 12, 36),)),
    # --- Eye and ear -----------------------------------------------------------------
    Generic("Tobramycin", "ophthalmic", "", (V("0.3%", "eye drops", BOT, 1, 120, 3, 10, 24),)),
    Generic(
        "Tobramycin + Dexamethasone",
        "ophthalmic",
        "",
        (V("0.3/0.1%", "eye drops", BOT, 1, 210, 3, 10, 24),),
    ),
    Generic(
        "Artificial tears",
        "ophthalmic",
        "a",
        (V("hypromellose 0.3%", "eye drops", BOT, 1, 140, 3, 10, 24),),
    ),
    Generic("Timolol", "ophthalmic", "E", (V("0.5%", "eye drops", BOT, 1, 150, 2, 10, 24),)),
    Generic(
        "Ciprofloxacin ear", "ophthalmic", "", (V("0.3%", "ear drops", BOT, 1, 95, 3, 10, 24),)
    ),
    # --- Neuro, psychiatric ----------------------------------------------------------
    Generic(
        "Diazepam",
        "neuro_psych",
        "EC",
        (V("5 mg", TAB, STRIP, 10, 15, 3, 50), V("10 mg/2 ml", INJ, AMP, 1, 20, 2, 50)),
    ),
    Generic(
        "Phenobarbital",
        "neuro_psych",
        "EC",
        (V("30 mg", TAB, STRIP, 10, 15, 2, 50), V("100 mg", TAB, STRIP, 10, 20, 2, 50)),
    ),
    Generic("Chlordiazepoxide", "neuro_psych", "C", (V("10 mg", TAB, STRIP, 10, 25, 1, 20),)),
    Generic("Carbamazepine", "neuro_psych", "E", (V("200 mg", TAB, STRIP, 10, 30, 4, 20),)),
    Generic(
        "Sodium valproate",
        "neuro_psych",
        "E",
        (V("200 mg", TAB, STRIP, 10, 60, 2, 20), V("500 mg", TAB, STRIP, 10, 110, 2, 10)),
    ),
    Generic("Phenytoin", "neuro_psych", "E", (V("100 mg", TAB, STRIP, 10, 25, 2, 20),)),
    Generic("Amitriptyline", "neuro_psych", "E", (V("25 mg", TAB, STRIP, 10, 15, 4, 50),)),
    Generic("Fluoxetine", "neuro_psych", "E", (V("20 mg", CAP, STRIP, 10, 35, 3, 20),)),
    Generic("Sertraline", "neuro_psych", "", (V("50 mg", TAB, STRIP, 10, 70, 2, 20),)),
    Generic(
        "Haloperidol",
        "neuro_psych",
        "E",
        (V("5 mg", TAB, STRIP, 10, 20, 2, 50), V("5 mg/ml", INJ, AMP, 1, 25, 1, 50)),
    ),
    Generic("Chlorpromazine", "neuro_psych", "E", (V("100 mg", TAB, STRIP, 10, 20, 2, 50),)),
    Generic("Risperidone", "neuro_psych", "E", (V("2 mg", TAB, STRIP, 10, 60, 2, 20),)),
    Generic("Olanzapine", "neuro_psych", "", (V("10 mg", TAB, STRIP, 10, 90, 1, 20),)),
    Generic("Trihexyphenidyl", "neuro_psych", "E", (V("2 mg", TAB, STRIP, 10, 20, 1, 50),)),
    Generic("Gabapentin", "neuro_psych", "", (V("300 mg", CAP, STRIP, 10, 90, 2, 20),)),
    Generic("Betahistine", "neuro_psych", "", (V("16 mg", TAB, STRIP, 10, 60, 2, 20),)),
    Generic("Flunarizine", "neuro_psych", "", (V("5 mg", CAP, STRIP, 10, 45, 2, 20),)),
    # --- Musculoskeletal, gout, urology, thyroid ------------------------------------
    Generic(
        "Allopurinol",
        "musculoskeletal",
        "E",
        (V("100 mg", TAB, STRIP, 10, 25, 3, 20), V("300 mg", TAB, STRIP, 10, 45, 2, 20)),
    ),
    Generic("Colchicine", "musculoskeletal", "", (V("0.5 mg", TAB, STRIP, 10, 60, 1, 20),)),
    Generic("Methocarbamol", "musculoskeletal", "", (V("750 mg", TAB, STRIP, 10, 55, 2, 20),)),
    Generic("Glucosamine", "musculoskeletal", "", (V("500 mg", CAP, BOX, 30, 290, 1, 10, 24),)),
    Generic("Tamsulosin", "urology", "", (V("0.4 mg", CAP, STRIP, 10, 120, 2, 10),)),
    Generic(
        "Sildenafil",
        "urology",
        "",
        (V("50 mg", TAB, STRIP, 4, 150, 3, 10), V("100 mg", TAB, STRIP, 4, 200, 2, 10)),
    ),
    Generic(
        "Levothyroxine",
        "hormone",
        "E",
        (V("50 mcg", TAB, STRIP, 10, 30, 3, 20), V("100 mcg", TAB, STRIP, 10, 40, 2, 20)),
    ),
    Generic("Carbimazole", "hormone", "", (V("5 mg", TAB, STRIP, 10, 40, 1, 20),)),
    # --- TB/HIV supportive (dispensed at pharmacies under programmes) --------------
    Generic("Isoniazid", "anti_infective", "E", (V("300 mg", TAB, STRIP, 10, 20, 1, 50),)),
    Generic(
        "Cotrimoxazole prophylaxis",
        "anti_infective",
        "E",
        (V("960 mg", TAB, "tin", 100, 220, 1, 10),),
    ),
    # --- Fluids and hospital-adjacent items sold by pharmacies ---------------------
    Generic(
        "Sodium chloride",
        "fluids",
        "E",
        (
            V("0.9% 500 ml", "infusion", BOT, 1, 70, 4, 20, 24),
            V("0.9% 10 ml", INJ, AMP, 1, 8, 3, 100, 36),
        ),
    ),
    Generic(
        "Dextrose",
        "fluids",
        "E",
        (V("5% 500 ml", "infusion", BOT, 1, 75, 3, 20, 24), V("40% 20 ml", INJ, AMP, 1, 25, 2, 50)),
    ),
    Generic("Ringer's lactate", "fluids", "E", (V("500 ml", "infusion", BOT, 1, 80, 3, 20, 24),)),
    Generic("Water for injection", "fluids", "E", (V("10 ml", INJ, AMP, 1, 6, 5, 100),)),
    Generic(
        "Lidocaine",
        "anaesthetic",
        "E",
        (V("2% 20 ml", INJ, VIAL, 1, 40, 3, 50), V("2% gel", "gel", TUBE, 1, 90, 2, 20)),
    ),
    Generic(
        "Tranexamic acid",
        "haematology",
        "E",
        (V("500 mg", TAB, STRIP, 10, 90, 2, 20), V("500 mg/5 ml", INJ, AMP, 1, 40, 2, 50)),
    ),
    Generic(
        "Vitamin K (phytomenadione)", "haematology", "E", (V("10 mg/ml", INJ, AMP, 1, 30, 1, 50),)
    ),
)

# Brand-style alias lookups added for every variant (supplier and POS spellings).
EXTRA_ALIASES = {
    "Paracetamol": ("Acetaminophen", "PCM"),
    "Cotrimoxazole": ("Sulfamethoxazole + Trimethoprim", "SMX-TMP"),
    "Salbutamol": ("Albuterol",),
    "Adrenaline (epinephrine)": ("Epinephrine",),
}
