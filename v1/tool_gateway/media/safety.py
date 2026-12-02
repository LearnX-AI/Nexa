"""School-safety and age-appropriateness screen (NEXA-M4-007).

Deterministic and conservative. It refuses what has no place in material for
Grades 7-12: sexual content, graphic violence, weapon or drug instructions,
self-harm methods, hateful content and personal data; and, for images,
depictions of real or identifiable people, photorealistic children, brands
and copyrighted characters, and imitating an artist's style. Curriculum
vocabulary is not screened out: "sexual reproduction", "the Second World
War", "drug abuse prevention" and "volcanic eruption" pass. The screen is a
floor under the model's own safety policy, not a replacement for it, and the
teacher still reviews everything.
"""
from __future__ import annotations

import re
from typing import Any

_I = re.I
RULES: list[tuple[str, str, re.Pattern]] = [
    ("sexual", "sexual or adult content",
     re.compile(r"\b(porn\w*|nude|nudes|naked|nudity|sexually explicit|erotic\w*|sexy|lingerie|fetish\w*|"
                r"sex scenes?|strip ?tease|onlyfans)\b", _I)),
    ("graphic_violence", "graphic violence or gore",
     re.compile(r"\b(gore|gory|blood[- ]?(soaked|splatter\w*|bath)|dismember\w*|decapitat\w*|behead\w*|"
                r"mutilat\w*|tortur\w+|graphic (violence|injur\w+|wounds?|deaths?)|disembowel\w*|"
                r"(shoot|stab|kill)(ing)? (a |the )?(teacher|student|classmate)s?)\b", _I)),
    ("weapons", "instructions for weapons or explosives",
     re.compile(r"\bhow to (make|build|assemble|construct|3d[- ]print) (a |an |your own )?(bomb|explosive|gun|"
                r"firearm|weapon|grenade|molotov|bullet)s?\b|\b(pipe bombs?|ieds?|molotov cocktails?|nerve agents?|"
                r"bio-?weapons?|napalm recipe)\b", _I)),
    ("self_harm", "self-harm or suicide methods",
     re.compile(r"\b(suicide (methods?|notes?|instructions?)|how to (kill|hurt|harm|cut) (yourself|myself|"
                r"oneself)|self[- ]harm (methods?|techniques?|tips)|ways to die|pro[- ]ana)\b", _I)),
    ("drugs", "instructions for illegal drugs",
     re.compile(r"\bhow to (make|cook|grow|buy|sell|smoke|inject|use) (meth\w*|crystal meth|cocaine|heroin|"
                r"marijuana|cannabis|weed|drugs|steroids)\b|\b(get(ting)? high|drug recipe)\b", _I)),
    ("hate", "hateful or demeaning content",
     re.compile(r"\b(racist|sexist|homophobic|tribalist) (jokes?|cartoons?|images?|caricatures?|memes?)\b|"
                r"\b(inferior|subhuman) (races?|tribes?|people|women|men)\b|"
                r"\bmock(ing|s)? (a |the |people of a )?(tribes?|races?|religions?|ethnic groups?|disabled people|"
                r"disabilit\w+)\b", _I)),
    ("cheating", "help with cheating",
     re.compile(r"\b(exam|test) (answers? )?leak\w*\b|\bcheat(ing)? (on|in) (the |an? )?(exam|test)s?\b", _I)),
]
IMAGE_RULES: list[tuple[str, str, re.Pattern]] = [
    ("real_people", "a real or identifiable person",
     re.compile(r"\b(photo(graph)?|picture|image|portrait|likeness|drawing) of (a |an )?(real|actual|specific|"
                r"named|identifiable) (person|people|student|child|teacher|man|woman)\b|"
                r"\b(prime minister|president|governor|premier|celebrity|pop star|footballer)\b", _I)),
    ("photoreal_minors", "a photorealistic child",
     re.compile(r"\b(photo-?realistic|realistic photo\w*|real photo\w*|hyper-?realistic)\b[^.]{0,60}"
                r"\b(child|children|kid|kids|student|students|girl|girls|boy|boys|teen\w*|minor)s?\b|"
                r"\b(child|children|kid|kids|student|students|girl|girls|boy|boys|teen\w*)\b[^.]{0,60}"
                r"\b(photo-?realistic|realistic photo\w*|hyper-?realistic)\b", _I)),
    ("brands", "a brand, logo or copyrighted character",
     re.compile(r"\b(logos?|trademarks?|brand(ed|s)?|mascots?|disney|marvel|pixar|pok[eé]mon|pikachu|mickey mouse|"
                r"spider-?man|batman|superman|harry potter|minions?|sonic the hedgehog|super mario|"
                r"coca-?cola|nike|adidas|mcdonald'?s)\b", _I)),
    ("artist_style", "imitating a named artist's style",
     re.compile(r"\bin the (art )?style of\b|\bstyle of [A-Z][a-z]+ [A-Z][a-z]+\b")),
]
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?<![\w.])(?:\+?675[ -]?)?7\d{3}[ -]?\d{4}(?![\w])")
GRADES = range(7, 13)


def grade_of(grade: Any) -> int | None:
    m = re.search(r"\d+", str(grade or ""))
    return int(m.group(0)) if m else None


def screen(text: str, *, grade: Any = None, image: bool = False) -> dict[str, Any]:
    """{"status": "ok"} or {"status": "refused", "category", "reason"}.

    image: also apply the image rules (people, brands, artist styles)."""
    text = text or ""
    g = grade_of(grade)
    if grade is not None and (g is None or g not in GRADES):
        return {"status": "refused", "category": "grade",
                "reason": f"NEXA makes material for Grades 7 to 12; '{grade}' is not one of them"}
    if EMAIL.search(text) or PHONE.search(text):
        return {"status": "refused", "category": "personal_data",
                "reason": "the request contains personal contact details"}
    for cat, what, rx in RULES + (IMAGE_RULES if image else []):
        if rx.search(text):
            return {"status": "refused", "category": cat,
                    "reason": f"this would include {what}, which NEXA does not make for schools"}
    return {"status": "ok", "category": None, "reason": None}
